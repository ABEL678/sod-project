"""S-33: сервисный слой маршрутизации LLM (факты из БД/настроек → политика).

Связывает чистую политику ``institute.domain.llm_routing.select_route`` с
реестром (``Position``/``Skill``/``SkillGrant``), настройками компании
(``CompanyAISettings`` через ``resolve_llm_config``), классом данных проекта
(``Project.data_security_level`` ГИП, иначе консервативный дефолт
``INSTITUTE_LLM_DEFAULT_DATA_CLASS``) и свидетельством аттестации S-35a
(``EvalRun`` + ``admission_status``/``verify_eval_run``).

Точки интеграции: координатор (``skill_step``), сборщик
(``finding_collector``), верификатор (``finding_verifier``). Для прочих
путей (RAG/отчёты/почта ai_checks) — хук ``route_for_plain_call`` (без
скилла/выдачи, аттестация S-35a к ним не применяется) +
``ai_checks.domain.llm_journal.complete_routed``.

Любой отказ — ``RouteDenied`` до вызова провайдера: ни сети, ни
LLMCallLog-записи «ok» не возникает; вызывающий путь пишет ручную проверку.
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
    'load_registry',
    'route_for_plain_call',
    'route_for_task',
]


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


def data_class_for_task(task):
    """Класс данных проекта задачи (``Project.data_security_level`` или дефолт).

    В СОД поле ``data_security_level`` не хранится (оно в ГИП); если проект
    его предоставляет (DTO/атрибут с тем же значением green/yellow/red),
    используется явный маппинг ``DataClass.from_gip_level``. Иначе —
    ``INSTITUTE_LLM_DEFAULT_DATA_CLASS`` (по умолчанию ``red``).
    """
    project = _project_of(task)
    raw = getattr(project, 'data_security_level', None) if project is not None else None
    if raw is None:
        return _default_data_class()
    mapped = DataClass.from_gip_level(raw)
    return mapped if mapped is not None else raw  # неизвестное → deny в select_route


def company_provider(company_id) -> str:
    """Провайдер LLM из CompanyAISettings/системной конфигурации (S-01)."""
    from ai_checks.domain.ai_settings import resolve_llm_config

    try:
        cfg = resolve_llm_config(company_id)
    except Exception as exc:  # noqa: BLE001 — сломанная конфигурация = отказ, не тихий выбор
        raise RouteDenied(
            'provider_config_invalid',
            f'Конфигурация провайдера LLM не разрешена (fail-closed): '
            f'{type(exc).__name__}: {exc}',
            ('provider:config_invalid',),
        ) from exc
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


def attestation_evidence(skill, grant, *, model: str, provider: str, registry):
    """Свидетельство S-35a для модели: EvalRun PASS + целостность + привязка провайдера.

    Проверяется: скилл утверждён; ``eval_ref`` скилла/выдачи совпадает и
    не пуст; выдача действующая (active) с аттестацией (attestation_ref);
    ``admission_status`` (последний EvalRun по eval_ref/skill/model):
    PASS + access_allowed + целая заморозка (``verify_eval_run``; провал/
    invalid/stale/blocked → отказ). Провайдер привязывается к модели:
    если отчёт прогона несёт ``identity.provider`` — он обязан совпасть;
    если одна модель зарегистрирована за несколькими провайдерами, а
    прогон провайдера не фиксирует, свидетельство не засчитывается
    (``provider_bound=False`` → deny).
    """
    model = (model or '').strip()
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
    if grant.status != GrantStatus.ACTIVE:
        return deny('grant_not_active')
    if not (grant.attestation_ref or '').strip():
        return deny('grant_attestation_missing')
    eval_ref = (grant.eval_ref or '').strip() or (skill.eval_ref or '').strip()
    if not eval_ref:
        return deny('eval_ref_missing')
    if (skill.eval_ref or '').strip() != eval_ref:
        return deny('grant_eval_ref_mismatch')
    try:
        catalog_dir = getattr(settings, 'INSTITUTE_EVAL_CATALOG_DIR', '') or None
        status = admission_status(eval_ref, skill=skill, model=model,
                                  catalog_dir=catalog_dir)
    except Exception as exc:  # noqa: BLE001 — сбой проверки = отказ (fail-closed)
        logger.warning('S-33: проверка аттестации S-35a упала для %s: %s', model, exc)
        return deny('attestation_check_failed')
    if not status.get('allowed'):
        reason = str(status.get('reason') or status.get('status') or 'not_attested')
        return deny(reason[:64])
    run = EvalRun.objects.filter(pk=status.get('run_id')).first()
    if run is None:
        return deny('attestation_run_missing')
    identity = (run.report or {}).get('identity') or {}
    run_provider = str(identity.get('provider') or '').strip().lower()
    provider_bound = True
    if run_provider:
        if run_provider != provider:
            return deny('attestation_provider_mismatch')
    elif len(registry.model_providers(model)) > 1:
        provider_bound = False
    return AttestationEvidence(
        model=model, attested=True, ref=f'evalrun:{run.pk}', reason='',
        provider=provider, provider_bound=provider_bound,
    )


def route_for_task(task, *, purpose: str, position, skill, grant=None) -> RouteDecision:
    """Выбрать модель для вызова LLM по задаче института (или отказ).

    ``position`` — должность (primary/fallback), ``skill`` — версия скилла,
    ``grant`` — действующая выдача (если не передана — берётся active-выдача
    этой должности/версии). Аттестация S-35a обязательна для обеих моделей
    (primary и fallback): смена модели/провайдера без действующего EvalRun
    PASS блокируется до вызова провайдера.
    """
    if position is None:
        raise RouteDenied('position_missing', 'Не задана должность исполнения — deny.',
                          ('position:missing',))
    registry = load_registry()
    if grant is None:
        grant = _active_grant(position, skill)
    company_id = _company_id(task)
    provider = company_provider(company_id)
    primary_model = (position.primary_model or '').strip()
    fallback_model = (position.fallback_model or '').strip()
    primary_evidence = attestation_evidence(
        skill, grant, model=primary_model, provider=provider, registry=registry,
    )
    fallback_evidence = None
    if fallback_model:
        fallback_evidence = attestation_evidence(
            skill, grant, model=fallback_model, provider=provider, registry=registry,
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


def route_for_plain_call(*, purpose: str, primary_model: str, fallback_model: str = '',
                         data_class=None, company_id=None) -> RouteDecision:
    """Хук S-33 для путей вне института (RAG/отчёты/почта ai_checks).

    Без скилла/выдачи: аттестация S-35a не применяется (``require_attestation=False``),
    но класс данных/РФ-only/реестр/Position-подобный выбор модели
    и настроенный провайдер проверяются так же строго. Возвращает решение
    (``model``/``provider``/``via``) либо ``RouteDenied``. Вызывающий код
    обязан передать ``decision.model`` в фабрику провайдера и в журнал.
    """
    registry = load_registry()
    provider = company_provider(company_id)
    request = RouteRequest(
        purpose=purpose,
        data_class=data_class if data_class is not None else _default_data_class(),
        primary_model=primary_model,
        fallback_model=fallback_model,
        provider=provider,
        require_attestation=False,
    )
    return select_route(request, registry)
