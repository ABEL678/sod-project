"""S-33: сервисный слой маршрутизации LLM (факты из БД/настроек → политика).

Связывает чистую политику ``institute.domain.llm_routing.select_route`` с
реестром (``Position``/``Skill``/``SkillGrant``), настройками компании
(``CompanyAISettings`` через ``resolve_llm_config``), классом данных проекта
(``Project.data_security_level`` ГИП, иначе консервативный дефолт
``INSTITUTE_LLM_DEFAULT_DATA_CLASS``) и свидетельством аттестации S-35a
(``EvalRun`` + ``admission_status``/``verify_eval_run``).

Точки интеграции: координатор (``skill_step``), сборщик
(``finding_collector``), верификатор (``finding_verifier``) — через
``route_for_task``; RAG-ответ, отчёт ГИПа и классификация почты
(``ai_checks``/``mail``) — через ``route_for_plain_call`` +
``ai_checks.domain.llm_journal.complete_routed`` (без скилла/выдачи: аттестация
S-35a к plain-путям не применяется, но РФ-only/класс данных/реестр моделей и
настроенный провайдер проверяются так же строго).

S-33 MAJOR-2: свидетельство S-35a привязано к паре «провайдер + модель».
Новые прогоны ``run_eval`` пишут фактического провайдера в ``EvalRun.provider``
и ``report['identity']['provider']``; прогон другого провайдера не засчитывается.

S-33 MAJOR-3: действовавшие active-выдачи без EvalRun получают baseline
(``SkillGrant.attestation_status='grandfathered'`` +
``baseline_provider``/``baseline_primary_model``/``baseline_fallback_model``,
миграция institute.0014). Пока провайдер и модель совпадают с baseline, выдача
действует без EvalRun; любая смена модели/провайдера требует PASS S-35a на
новую пару. Новые выдачи и выдачи без установленного baseline — только EvalRun.

Любой отказ — ``RouteDenied`` до вызова провайдера: ни сети, ни
LLMCallLog-записи «ok» не возникает; вызывающий путь пишет ручную проверку.

Fallback — только pre-call (недопустимая конфигурация/аттестация/модель).
Сетевая/5xx-ошибка провайдера на резерв не переключается (S-31a at-most-once:
повторный платный вызов запрещён) — ``llm_error``/``provider_unavailable``
→ ручная проверка/инфраструктурный повтор по существующей политике.
"""

from __future__ import annotations

import logging

from django.conf import settings

from institute.domain.llm_routing import (
    DEFAULT_PURPOSES,
    AttestationEvidence,
    DataClass,
    RouteDecision,
    RouteDenied,
    RouteRequest,
    build_registry,
    select_route,
)

logger = logging.getLogger(__name__)

__all__ = [
    'attestation_evidence',
    'company_provider',
    'data_class_for_project',
    'data_class_for_task',
    'load_registry',
    'route_for_plain_call',
    'route_for_task',
]

_GRANDFATHERED = 'grandfathered'
_UNATTESTED = 'unattested'


def load_registry():
    """Реестр из ``settings.AI_LLM_ROUTING_REGISTRY`` (пусто → пустой реестр)."""
    entries = getattr(settings, 'AI_LLM_ROUTING_REGISTRY', None) or []
    purposes = getattr(settings, 'AI_LLM_ROUTING_PURPOSES', None)
    if purposes is None:
        purposes = DEFAULT_PURPOSES
    return build_registry(entries, purposes)


def _default_data_class():
    """Класс данных проекта: светофор ГИП или консервативный дефолт настроек."""
    return getattr(settings, 'INSTITUTE_LLM_DEFAULT_DATA_CLASS', 'red')


def _project_of(task):
    if task is None or not getattr(task, 'document_id', None):
        return None
    try:
        return task.document.project
    except Exception:  # noqa: BLE001 — нет проекта/связи: класс не определён
        return None


def data_class_for_project(project):
    """Класс данных проекта (``Project.data_security_level`` или дефолт).

    В СОД поле ``data_security_level`` не хранится (оно в ГИП); если проект
    его предоставляет (DTO/атрибут с тем же значением green/yellow/red),
    используется явный маппинг ``DataClass.from_gip_level``. Иначе —
    ``INSTITUTE_LLM_DEFAULT_DATA_CLASS`` (по умолчанию ``red``, fail-closed).
    """
    raw = getattr(project, 'data_security_level', None) if project is not None else None
    if raw is None:
        return _default_data_class()
    mapped = DataClass.from_gip_level(raw)
    return mapped if mapped is not None else raw  # неизвестное → deny в select_route


def data_class_for_task(task):
    """Класс данных проекта задачи (``Project.data_security_level`` или дефолт)."""
    return data_class_for_project(_project_of(task))


def _resolve_llm_config(company_id=None):
    """Разрешённая конфигурация LLM компании/системы (fail-closed)."""
    from ai_checks.domain.ai_settings import resolve_llm_config

    try:
        return resolve_llm_config(company_id)
    except Exception as exc:  # noqa: BLE001 — сломанная конфигурация = отказ, не тихий выбор
        raise RouteDenied(
            'provider_config_invalid',
            f'Конфигурация провайдера LLM не разрешена (fail-closed): '
            f'{type(exc).__name__}: {exc}',
            ('provider:config_invalid',),
        ) from exc


def company_provider(company_id) -> str:
    """Провайдер LLM из CompanyAISettings/системной конфигурации (S-01)."""
    cfg = _resolve_llm_config(company_id)
    return str(getattr(cfg, 'provider', '') or '').strip().lower()


def _company_id(task):
    project = _project_of(task)
    return getattr(project, 'company_id', None) if project is not None else None


def _active_grant(position, skill):
    if position is None or skill is None:
        return None
    from institute.domain.models import SkillGrant

    return (
        SkillGrant.objects
        .filter(position=position, skill=skill, status='active')
        .order_by('pk').first()
    )


def _run_provider(run) -> str:
    """Провайдер прогона: колонка EvalRun, иначе identity.provider отчёта."""
    provider = str(getattr(run, 'provider', '') or '').strip().lower()
    if provider:
        return provider
    identity = (run.report or {}).get('identity') or {}
    return str(identity.get('provider') or '').strip().lower()


def _grandfathered_evidence(grant, *, model: str, provider: str):
    """Свидетельство по baseline выдачи (MAJOR-3) или ``None``.

    Действует только для ``attestation_status='grandfathered'`` и только пока
    провайдер и модель совпадают с зафиксированным при миграции baseline.
    Любая смена модели/провайдера сюда не попадает → требуется EvalRun PASS.
    """
    if str(getattr(grant, 'attestation_status', '') or '') != _GRANDFATHERED:
        return None
    baseline_provider = str(getattr(grant, 'baseline_provider', '') or '').strip().lower()
    baseline_models = {
        str(getattr(grant, 'baseline_primary_model', '') or '').strip(),
        str(getattr(grant, 'baseline_fallback_model', '') or '').strip(),
    }
    baseline_models.discard('')
    if provider and baseline_provider == provider and model in baseline_models:
        return AttestationEvidence(
            model=model, attested=True,
            ref=f'grandfathered:{getattr(grant, "pk", "")}',
            reason='', provider=provider, provider_bound=True,
        )
    return None


def attestation_evidence(skill, grant, *, model: str, provider: str, registry,
                         position=None) -> AttestationEvidence:
    """Свидетельство S-35a для модели: EvalRun PASS + целостность + привязка провайдера.

    Проверяется: скилл утверждён; выдача принадлежит этой должности/версии
    скилла (если ``position`` передан), действующая (active) с аттестацией
    (attestation_ref); ``eval_ref`` скилла/выдачи совпадает и не пуст.
    Действующие grandfathered-выдачи (baseline) допускаются без EvalRun, пока
    провайдер и модель совпадают с baseline. Иначе — ``admission_status``
    (последний EvalRun по eval_ref/skill/модели/провайдеру): PASS +
    access_allowed + целая заморозка (``verify_eval_run``; провал/invalid/
    stale/blocked → отказ). Провайдер привязан к модели: прогон обязан нести
    ``provider`` (колонка EvalRun / ``identity.provider``) и он должен совпасть;
    legacy-прогон без провайдера засчитывается только если модель в реестре
    однозначно числится за одним провайдером, иначе ``provider_bound=False``.
    """
    model = (model or '').strip()
    provider = (provider or '').strip().lower()
    from institute.domain.eval_models import EvalRun
    from institute.domain.models import GrantStatus, SkillStatus
    from institute.domain.services.eval_harness import admission_status

    def deny(reason: str) -> AttestationEvidence:
        return AttestationEvidence(model=model, attested=False, reason=reason,
                                   provider=provider)

    if skill is None:
        return deny('skill_missing')
    if skill.status != SkillStatus.APPROVED:
        return deny('skill_not_approved')
    if grant is None:
        return deny('grant_missing')
    if position is not None:
        # MINOR-6: выдача обязана принадлежать той же должности/скиллу.
        grant_position = getattr(grant, 'position_id', None)
        if grant_position is not None and grant_position != getattr(position, 'pk', None):
            return deny('grant_position_mismatch')
        grant_skill = getattr(grant, 'skill_id', None)
        if grant_skill is not None and skill.pk is not None and grant_skill != skill.pk:
            return deny('grant_skill_mismatch')
    if grant.status != GrantStatus.ACTIVE:
        return deny('grant_not_active')
    if not (grant.attestation_ref or '').strip():
        return deny('grant_attestation_missing')
    eval_ref = (grant.eval_ref or '').strip() or (skill.eval_ref or '').strip()
    if not eval_ref:
        return deny('eval_ref_missing')
    if (skill.eval_ref or '').strip() != eval_ref:
        return deny('grant_eval_ref_mismatch')

    grandfathered = _grandfathered_evidence(grant, model=model, provider=provider)
    if grandfathered is not None:
        if (grandfathered.model or '').strip() != model:
            return deny('attestation_model_mismatch')
        if grandfathered.provider and grandfathered.provider != provider:
            return deny('attestation_provider_mismatch')
        return grandfathered

    try:
        catalog_dir = getattr(settings, 'INSTITUTE_EVAL_CATALOG_DIR', '') or None
        status = admission_status(eval_ref, skill=skill, model=model,
                                  provider=provider, catalog_dir=catalog_dir)
    except Exception as exc:  # noqa: BLE001 — сбой проверки = отказ (fail-closed)
        logger.warning('S-33: проверка аттестации S-35a упала для %s: %s', model, exc)
        return deny('attestation_check_failed')
    if not status.get('allowed'):
        reason = str(status.get('reason') or status.get('status') or 'not_attested')
        if str(getattr(grant, 'attestation_status', '') or '') == _UNATTESTED:
            reason = 'grant_unattested'
        return deny(reason[:64])
    run = EvalRun.objects.filter(pk=status.get('run_id')).first()
    if run is None:
        return deny('attestation_run_missing')
    run_provider = _run_provider(run)
    if run_provider:
        if run_provider != provider:
            return deny('attestation_provider_mismatch')
    elif len(registry.model_providers(model)) > 1:
        return deny('attestation_provider_unbound')
    return AttestationEvidence(
        model=model, attested=True, ref=f'evalrun:{run.pk}', reason='',
        provider=provider, provider_bound=True,
    )


def route_for_task(task, *, purpose: str, position, skill, grant=None) -> RouteDecision:
    """Выбрать модель для вызова LLM по задаче института (или отказ).

    ``position`` — должность (primary/fallback), ``skill`` — версия скилла,
    ``grant`` — действующая выдача (если не передана — берётся active-выдача
    этой должности/версии). Аттестация S-35a обязательна для обеих моделей
    (primary и fallback): смена модели/провайдера без действующего EvalRun
    PASS (или без совпадения с baseline grandfathered-выдачи) блокируется до
    вызова провайдера.
    """
    if position is None:
        raise RouteDenied('position_missing', 'Не задана должность исполнения — deny.',
                          ('position:missing',))
    registry = load_registry()
    if grant is None:
        grant = _active_grant(position, skill)
    company_id = _company_id(task)
    provider = company_provider(company_id)
    # S-35: before execute — сверить grandfathered baseline с текущими
    # provider/model и обновить состояние (только для S-35-managed должностей;
    # legacy S-33 фикстуры без PositionEmployment не меняются).
    if grant is not None:
        try:
            from institute.domain.services.attestation import before_execute

            before_execute(position=position, skill=skill, grant=grant, provider=provider)
        except Exception as exc:  # noqa: BLE001 — сбой синхронизации = отказ до вызова
            raise RouteDenied(
                'attestation_sync_failed',
                f'S-35: не удалось обновить состояние аттестации (fail-closed): {exc}',
                ('attestation:sync_failed',),
            ) from exc
    primary_model = (position.primary_model or '').strip()
    fallback_model = (position.fallback_model or '').strip()
    primary_evidence = attestation_evidence(
        skill, grant, model=primary_model, provider=provider, registry=registry,
        position=position,
    )
    fallback_evidence = None
    if fallback_model:
        fallback_evidence = attestation_evidence(
            skill, grant, model=fallback_model, provider=provider, registry=registry,
            position=position,
        )
    request = RouteRequest(
        purpose=purpose,
        data_class=data_class_for_task(task),
        primary_model=primary_model,
        fallback_model=fallback_model,
        provider=provider,
        primary_attestation=primary_evidence,
        fallback_attestation=fallback_evidence,
    )
    decision = select_route(request, registry)
    if decision.via == 'fallback':
        logger.warning(
            'S-33: primary %r отвергнута (%s) — выбран резерв %r (тот же класс %s, '
            'РФ-only, аттестован %s).',
            primary_model, decision.fallback_reason, decision.model,
            decision.data_class.value, decision.attestation_ref or 'n/a',
        )
    return decision


def route_for_plain_call(*, purpose: str, primary_model: str = '', fallback_model: str = '',
                         data_class=None, company_id=None, project=None,
                         provider: str | None = None) -> RouteDecision:
    """S-33: маршрут для путей вне института (RAG/отчёты/почта).

    Без скилла/выдачи: аттестация S-35a не применяется (``require_attestation=False``),
    но класс данных/РФ-only/реестр/выбор модели и настроенный провайдер
    проверяются так же строго. Возвращает решение (``model``/``provider``/``via``)
    либо ``RouteDenied``; вызывающий код обязан передать ``decision.model`` в
    фабрику провайдера и в журнал.

    ``primary_model=''`` — взять модель из настроек компании/системы;
    ``fallback_model=''`` — резерва нет (тихая подмена выбранной модели
    недопустима: неизвестная модель → ``RouteDenied``); резерв передаётся
    явно и проходит те же проверки класса/РФ-only/реестра.
    ``project`` — для класса данных (``Project.data_security_level``, иначе
    консервативный дефолт red). ``provider`` — явное имя провайдера для
    локального контура (почтовая классификация: только ``local-vllm``);
    ``None`` — провайдер из CompanyAISettings/системной конфигурации.
    """
    registry = load_registry()
    cfg = None
    if provider is None:
        cfg = _resolve_llm_config(company_id)
        provider_name = str(getattr(cfg, 'provider', '') or '').strip().lower()
    else:
        provider_name = str(provider or '').strip().lower()
    primary = (primary_model or '').strip()
    if cfg is not None:
        cfg_model = str(getattr(cfg, 'model', '') or '').strip()
        if not primary:
            primary = cfg_model
        elif provider_name != 'gigachat' and cfg_model:
            # openai_compatible игнорирует UI-модель (R10): фактически уходит
            # модель компании — маршрутизируем именно её.
            primary = cfg_model
    fallback = str(fallback_model or '').strip()
    if data_class is None:
        data_class = (
            data_class_for_project(project) if project is not None
            else _default_data_class()
        )
    request = RouteRequest(
        purpose=purpose,
        data_class=data_class,
        primary_model=primary,
        fallback_model=fallback,
        provider=provider_name,
        require_attestation=False,
    )
    return select_route(request, registry)
