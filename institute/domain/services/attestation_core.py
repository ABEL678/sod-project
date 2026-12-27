"""S-35: ядро кадрового контура/аттестации (события, циклы, допуск).

Только S-35a (``EvalRun``/``admission_status``/``verify_eval_run``) решает
PASS/FAIL; сервис не подделывает прогоны и при отсутствии ``eval_ref``,
каталога, порогов или свежего прогона оставляет выдачу заблокированной.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone

from institute.domain import access
from institute.domain import attestation as fsm
from institute.domain.attestation_models import (
    AttestationCycle,
    AttestationEvent,
    PositionEmployment,
)
from institute.domain.models import (
    GrantAttestationStatus,
    GrantStatus,
    Position,
    PositionStatus,
    Skill,
    SkillGrant,
    SkillStatus,
)
from institute.domain.services import registry

logger = logging.getLogger(__name__)

OPEN_GRANT_STATUSES = (
    GrantStatus.PENDING, GrantStatus.ACTIVE, GrantStatus.SUSPENDED,
)


class AttestationBlocked(ValidationError):
    """Аттестация/операция заблокирована (нет PASS S-35a или нарушены права)."""


@dataclass
class AttestationResult:
    grant: SkillGrant
    cycles: list = field(default_factory=list)
    passed: bool = False
    status: str = fsm.CYCLE_BLOCKED
    reasons: list = field(default_factory=list)


def actor_label(actor) -> str:
    if actor is None:
        return ''
    getter = getattr(actor, 'get_username', None)
    if callable(getter):
        return str(getter())[:150]
    return str(getattr(actor, 'username', '') or '')[:150]


def authenticated_actor(actor):
    if actor is not None and getattr(actor, 'is_authenticated', False):
        return actor
    return None


def company_id_of(company) -> int | None:
    if company is None:
        return None
    return getattr(company, 'pk', company)


def employment_for(position) -> PositionEmployment | None:
    if position is None or not getattr(position, 'pk', None):
        return None
    return PositionEmployment.objects.select_related('company', 'owner_user').filter(
        position_id=position.pk,
    ).first()


def company_id_for_position(position) -> int | None:
    employment = employment_for(position)
    return employment.company_id if employment is not None else None


def company_id_for_grant(grant) -> int | None:
    if grant is None or not getattr(grant, 'pk', None):
        return None
    row = PositionEmployment.objects.filter(position_id=grant.position_id).values_list(
        'company_id', flat=True,
    ).first()
    return row


def position_models(position) -> list[str]:
    if position is None:
        return []
    return list(dict.fromkeys(
        value for value in (
            (position.primary_model or '').strip(),
            (position.fallback_model or '').strip(),
        ) if value
    ))


def company_provider(company_id) -> str:
    """Провайдер LLM компании из S-33 (fail-closed: ошибка → пусто)."""
    try:
        from ai_checks.domain.ai_settings import resolve_llm_config

        cfg = resolve_llm_config(company_id)
        return str(getattr(cfg, 'provider', '') or '').strip().lower()
    except Exception as exc:  # noqa: BLE001 — конфигурация недоступна = нет допуска
        logger.warning('S-35: провайдер компании %r не разрешён: %s', company_id, exc)
        return ''


def record_event(
    *, action, actor=None, actor_label_override: str = '', company_id=None,
    position=None, position_id=None, grant=None, grant_id=None,
    skill=None, skill_id=None, cycle=None, eval_run=None,
    reason: str = '', result: str = '', payload=None,
) -> AttestationEvent:
    """Append-only событие: кто/когда/что/причина/результат."""
    label = (actor_label_override or actor_label(actor) or 'system')[:150]
    if grant is not None:
        grant_id = grant.pk
        if position_id is None:
            position_id = grant.position_id
        if skill_id is None:
            skill_id = grant.skill_id
    if position is not None:
        position_id = position.pk
    if skill is not None:
        skill_id = skill.pk
    return AttestationEvent.objects.create(
        company_id=company_id,
        position_id=position_id,
        grant_id=grant_id,
        skill_id=skill_id,
        cycle=cycle,
        eval_run=eval_run,
        actor=authenticated_actor(actor),
        actor_label=label,
        action=str(action)[:48],
        reason=str(reason or ''),
        result=str(result or '')[:255],
        payload=dict(payload or {}),
    )


def grant_snapshot(grant) -> dict:
    return {
        'grant_id': grant.pk,
        'position_id': grant.position_id,
        'skill_id': grant.skill_id,
        'skill_version': getattr(grant.skill, 'version', None),
        'status': str(grant.status),
        'owner': grant.owner,
        'granted_by': grant.granted_by,
        'attested_by': grant.attested_by,
        'attestation_ref': grant.attestation_ref,
        'eval_ref': grant.eval_ref,
        'attestation_status': str(grant.attestation_status),
        'baseline_provider': grant.baseline_provider,
        'baseline_primary_model': grant.baseline_primary_model,
        'baseline_fallback_model': grant.baseline_fallback_model,
        'revoke_reason': grant.revoke_reason,
    }


def _ensure_scope(actor, company_id) -> None:
    if company_id is None:
        raise PermissionDenied('Должность не закреплена за компанией (S-35).')
    access.ensure_attestation_company_access(actor, company_id)


def ensure_position_scope(actor, position) -> int:
    company_id = company_id_for_position(position)
    _ensure_scope(actor, company_id)
    return company_id


def ensure_grant_scope(actor, grant) -> int:
    company_id = company_id_for_grant(grant)
    _ensure_scope(actor, company_id)
    return company_id


def validate_human_owner(label: str, position_codes=()) -> str:
    check = fsm.validate_human_owner(label, position_codes=position_codes)
    if not check.ok:
        raise ValidationError(f'Владелец выдачи/должности обязателен и должен быть человеком: {check.reason}.')
    return check.label


def _cycle_fields(cycle: AttestationCycle, target: str, *, reason='', result=None,
                  eval_run=None) -> None:
    fsm.ensure_transition(cycle.status, target)
    now = timezone.now()
    cycle.status = target
    if target == fsm.CYCLE_IN_PROGRESS and cycle.started_at is None:
        cycle.started_at = now
    if target not in fsm.OPEN_CYCLE_STATUSES:
        cycle.finished_at = now
    if reason:
        cycle.result_reason = str(reason)[:255]
    if result is not None:
        cycle.result = dict(result)
    if eval_run is not None:
        cycle.eval_run = eval_run


def _save_cycle(cycle: AttestationCycle) -> AttestationCycle:
    cycle.save(update_fields=[
        'status', 'started_at', 'finished_at', 'result_reason', 'result',
        'eval_run', 'updated_at',
    ])
    return cycle


def start_cycle(
    grant, *, trigger: str, model_name: str = '', provider: str = '',
    eval_ref: str = '', actor=None, actor_label_override: str = '',
    reason: str = '', idempotency_key: str | None = None,
    require_fresh: bool = False, scheduled_for=None, company_id=None,
) -> tuple[AttestationCycle, bool]:
    """Создать (или вернуть по idempotency_key) цикл аттестации выдачи/модели."""
    if trigger not in fsm.TRIGGERS:
        raise ValidationError(f'Неизвестное основание цикла аттестации: {trigger!r}.')
    model = (model_name or '').strip()
    provider = (provider or '').strip().lower()
    ref = (eval_ref or grant.eval_ref or grant.skill.eval_ref or '').strip()
    if idempotency_key:
        key = str(idempotency_key)[:160]
        existing = AttestationCycle.objects.filter(idempotency_key=key).first()
        if existing is not None:
            if existing.grant_id != grant.pk:
                raise ValidationError(
                    'Ключ идемпотентности уже занят циклом другой выдачи.'
                )
            return existing, False
    else:
        key = f'{trigger}:{grant.pk}:{model}:{uuid.uuid4().hex[:16]}'[:160]
    with transaction.atomic():
        locked = SkillGrant.objects.select_for_update().get(pk=grant.pk)
        last = AttestationCycle.objects.filter(grant=locked).aggregate(m=Max('cycle_no'))['m'] or 0
        cycle = AttestationCycle.objects.create(
            grant=locked, position_id=locked.position_id, skill_id=locked.skill_id,
            trigger=trigger, status=fsm.CYCLE_SCHEDULED, cycle_no=last + 1,
            idempotency_key=key, eval_ref=ref, provider=provider, model_name=model,
            skill_version=locked.skill.version, require_fresh=bool(require_fresh),
            requested_by=(actor_label_override or actor_label(actor) or 'system')[:150],
            reason=str(reason or ''), scheduled_for=scheduled_for,
        )
    record_event(
        action='cycle_scheduled', actor=actor, actor_label_override=actor_label_override,
        company_id=company_id or company_id_for_grant(grant), position_id=grant.position_id,
        grant=grant, skill_id=grant.skill_id, cycle=cycle, reason=reason, result=fsm.CYCLE_SCHEDULED,
        payload={'trigger': trigger, 'model': model, 'provider': provider, 'eval_ref': ref,
                 'cycle_no': cycle.cycle_no},
    )
    return cycle, True


def _all_models_pass(grant, provider: str, catalog_dir) -> tuple[bool, list[str]]:
    from institute.domain.services.eval_harness import admission_status

    models = position_models(grant.position)
    if not models or not provider:
        return False, ['position_models_or_provider_missing']
    reasons: list[str] = []
    for model in models:
        try:
            admission = admission_status(
                grant.eval_ref or grant.skill.eval_ref, skill=grant.skill,
                model=model, provider=provider, catalog_dir=catalog_dir,
            )
        except Exception as exc:  # noqa: BLE001
            reasons.append(f'{model}:attestation_check_failed:{type(exc).__name__}')
            continue
        if not admission.get('allowed'):
            reasons.append(f"{model}:{admission.get('reason') or admission.get('status')}")
    return (not reasons), reasons


def reattestation_block_reason(grant) -> str:
    """Причина запрета реаттестации/активации выдачи (пустая строка — можно).

    Реаттестация относится только к актуальной открытой выдаче. Терминальные
    статусы (``REVOKED``/``ARCHIVED`` и любые не-открытые) не воскрешаются:
    для возврата к предыдущей версии есть отдельный явный ``rollback_grant``.
    Выдача считается вытесненной (``grant_superseded``), если по той же
    должности и коду скилла существует более новая открытая версия.
    """
    if grant.status == GrantStatus.REVOKED:
        return 'grant_revoked'
    if grant.status == GrantStatus.ARCHIVED:
        return 'grant_archived'
    if grant.status not in OPEN_GRANT_STATUSES:
        return f'grant_status_{grant.status}'
    newer_open = SkillGrant.objects.filter(
        position_id=grant.position_id, skill__code=grant.skill.code,
        skill__version__gt=grant.skill.version,
        status__in=OPEN_GRANT_STATUSES,
    ).exclude(pk=grant.pk)
    if newer_open.exists():
        return 'grant_superseded'
    return ''


def _raise_reattestation_blocked(grant, code: str) -> None:
    raise AttestationBlocked(
        f'Реаттестация выдачи #{grant.pk} запрещена ({code}): историческая, '
        'архивная, отозванная или вытесненная выдача не восстанавливается '
        'реаттестацией; откат — только явным rollback_grant к версии с '
        'действующим PASS S-35a.'
    )


def activate_grant(
    grant, *, run=None, actor=None, actor_label_override: str = '',
    reason: str = '', promote_grandfathered: bool = True,
    allow_revoked: bool = False,
) -> SkillGrant:
    """Перевести pending/suspended (или активную attested) выдачу в active.

    Grandfathered-выдача автоматическим PASS не переписывается (S-33 baseline
    сохраняется); только явная реаттестация может заменить baseline.

    Активация не понижает действующую версию: при наличии более новой
    открытой выдачи по той же должности/коду → ``AttestationBlocked`` без
    мутаций. ``REVOKED``-цель допустима только явному откату
    (``allow_revoked=True``); архивная не активируется никогда.
    """
    with transaction.atomic():
        current = SkillGrant.objects.select_for_update().select_related(
            'position', 'skill',
        ).get(pk=grant.pk)
        if current.status not in OPEN_GRANT_STATUSES and not (
            allow_revoked and current.status == GrantStatus.REVOKED
        ):
            _raise_reattestation_blocked(
                current,
                'grant_revoked' if current.status == GrantStatus.REVOKED
                else ('grant_archived' if current.status == GrantStatus.ARCHIVED
                      else f'grant_status_{current.status}'),
            )
        if (
            current.status == GrantStatus.ACTIVE
            and current.attestation_status == GrantAttestationStatus.GRANDFATHERED
            and not promote_grandfathered
        ):
            return current
        if current.skill.status != SkillStatus.APPROVED or not (current.skill.eval_ref or '').strip():
            raise AttestationBlocked('Выдача возможна только на утверждённую версию скилла с eval_ref.')
        ref = (current.eval_ref or current.skill.eval_ref or '').strip()
        if not ref or ref != (current.skill.eval_ref or '').strip():
            raise AttestationBlocked('eval_ref выдачи не совпадает с eval_ref утверждённой версии скилла.')
        if run is not None and getattr(run, 'status', '') != 'pass':
            raise AttestationBlocked('Активация выдачи возможна только по EvalRun PASS S-35a.')
        newer_open = list(
            SkillGrant.objects.select_for_update().select_related('skill').filter(
                position_id=current.position_id, skill__code=current.skill.code,
                skill__version__gt=current.skill.version,
                status__in=OPEN_GRANT_STATUSES,
            ).exclude(pk=current.pk)
        )
        if newer_open:
            _raise_reattestation_blocked(current, 'grant_superseded')
        now = timezone.now()
        label = (actor_label_override or actor_label(actor) or 'system:eval')[:150]
        others = list(
            SkillGrant.objects.select_for_update().filter(
                position_id=current.position_id, skill__code=current.skill.code,
                skill__version__lte=current.skill.version,
                status__in=[GrantStatus.ACTIVE, GrantStatus.SUSPENDED, GrantStatus.PENDING],
            ).exclude(pk=current.pk).select_related('skill')
        )
        for other in others:
            if other.pk == current.pk:
                continue
            other.status = GrantStatus.REVOKED
            other.revoked_at = now
            other.revoked_by = label
            other.revoke_reason = f'Замещена аттестованной версией {current.skill.code} v{current.skill.version}.'
            other.save(update_fields=['status', 'revoked_at', 'revoked_by', 'revoke_reason', 'updated_at'])
            record_event(
                action='grant_revoked', actor=actor, actor_label_override=label,
                company_id=company_id_for_grant(current), position_id=current.position_id,
                grant=other, skill=other.skill, reason=other.revoke_reason,
                result='revoked', payload=grant_snapshot(other),
            )
        current.status = GrantStatus.ACTIVE
        current.attested_at = now
        current.attested_by = label
        current.eval_ref = ref
        current.attestation_ref = f'evalrun:{run.pk}' if run is not None else (current.attestation_ref or f'eval_ref:{ref}')
        current.attestation_status = GrantAttestationStatus.ATTESTED
        current.baseline_provider = ''
        current.baseline_primary_model = ''
        current.baseline_fallback_model = ''
        current.revoked_at = None
        current.revoked_by = ''
        current.revoke_reason = ''
        current.full_clean()
        current.save()
        if current.position.status == PositionStatus.TRAINEE:
            registry.update_position(current.position, status=PositionStatus.ACTIVE)
        record_event(
            action='grant_activated', actor=actor, actor_label_override=label,
            company_id=company_id_for_grant(current), position_id=current.position_id,
            grant=current, skill=current.skill, eval_run=run, reason=reason, result='passed',
            payload=grant_snapshot(current),
        )
    grant.refresh_from_db()
    return grant


def suspend_grant(
    grant, *, reason: str, actor=None, actor_label_override: str = '',
    cycle=None, run=None, expected_statuses=(GrantStatus.ACTIVE,),
) -> SkillGrant:
    """Приостановить active-выдачу (редизайн/регресс/blocked цикл).

    Статус проверяется под ``select_for_update``: по умолчанию допустима только
    active-выдача (иначе ``ValidationError`` — гонка с отзывом/архивацией не
    оставит событие и сброс аттестации на уже не-active выдаче).
    ``evaluate_grant`` передаёт открытые статусы (pending/suspended): выдача
    остаётся в своём статусе, но требует новой аттестации.
    """
    with transaction.atomic():
        current = SkillGrant.objects.select_for_update().select_related(
            'position', 'skill',
        ).get(pk=grant.pk)
        if current.status not in expected_statuses:
            raise ValidationError(
                'Приостановить можно только активную (active) выдачу '
                f'(текущий статус: {current.status}).'
            )
        if current.status == GrantStatus.ACTIVE:
            current.status = GrantStatus.SUSPENDED
        current.attestation_status = GrantAttestationStatus.REQUIRED
        current.baseline_provider = ''
        current.baseline_primary_model = ''
        current.baseline_fallback_model = ''
        current.save(update_fields=[
            'status', 'attestation_status', 'baseline_provider',
            'baseline_primary_model', 'baseline_fallback_model', 'updated_at',
        ])
        label = (actor_label_override or actor_label(actor) or 'system:eval')[:150]
        record_event(
            action='grant_suspended', actor=actor, actor_label_override=label,
            company_id=company_id_for_grant(current), position_id=current.position_id,
            grant=current, skill=current.skill, cycle=cycle, eval_run=run,
            reason=reason, result='blocked', payload=grant_snapshot(current),
        )
    grant.refresh_from_db()
    return grant


def _admission_for_cycle(cycle: AttestationCycle, grant, provider: str, catalog_dir) -> dict:
    from institute.domain.services.eval_harness import admission_status

    ref = cycle.eval_ref or grant.eval_ref or grant.skill.eval_ref
    if not ref:
        return {'allowed': False, 'status': 'blocked', 'reason': 'eval_ref_missing', 'run_id': None}
    if grant.skill.status != SkillStatus.APPROVED:
        return {'allowed': False, 'status': 'blocked', 'reason': 'skill_not_approved', 'run_id': None}
    if (grant.skill.eval_ref or '') != ref:
        return {'allowed': False, 'status': 'blocked', 'reason': 'skill_eval_ref_mismatch', 'run_id': None}
    if not cycle.model_name:
        return {'allowed': False, 'status': 'blocked', 'reason': 'model_missing', 'run_id': None}
    if not provider:
        return {'allowed': False, 'status': 'blocked', 'reason': 'provider_config_invalid', 'run_id': None}
    try:
        return admission_status(
            ref, skill=grant.skill, model=cycle.model_name, provider=provider,
            catalog_dir=catalog_dir,
        )
    except Exception as exc:  # noqa: BLE001 — сбой = отказ (fail-closed)
        logger.warning('S-35: admission_status упал для %s: %s', cycle.model_name, exc)
        return {'allowed': False, 'status': 'blocked',
                'reason': f'attestation_check_failed:{type(exc).__name__}', 'run_id': None}


@transaction.atomic
def evaluate_grant(
    grant, *, trigger: str = fsm.TRIGGER_MANUAL, actor=None,
    actor_label_override: str = '', idempotency_key: str | None = None,
    reason: str = '', require_fresh: bool = False, scheduled_for=None,
    company_id=None, promote_grandfathered: bool = True,
) -> AttestationResult:
    """Оценить выдачу по S-35a (все модели должности) и обновить её состояние."""
    from institute.domain.eval_models import EvalRun
    from institute.domain.services.eval_harness import verify_eval_run

    grant = SkillGrant.objects.select_related('position', 'skill').get(pk=grant.pk)
    block = reattestation_block_reason(grant)
    if block:
        _raise_reattestation_blocked(grant, block)
    company_id = company_id or company_id_for_grant(grant)
    provider = company_provider(company_id)
    catalog_dir = getattr(settings, 'INSTITUTE_EVAL_CATALOG_DIR', '') or None
    models = position_models(grant.position) or ['']
    cycles: list[AttestationCycle] = []
    reasons: list[str] = []
    passed_all = True
    evaluated_any = False
    for model in models:
        key = None
        if idempotency_key:
            key = idempotency_key if len(models) == 1 else f'{idempotency_key}:{model}'[:160]
        cycle, created = start_cycle(
            grant, trigger=trigger, model_name=model, provider=provider,
            eval_ref=grant.eval_ref or grant.skill.eval_ref, actor=actor,
            actor_label_override=actor_label_override, reason=reason,
            idempotency_key=key, require_fresh=require_fresh,
            scheduled_for=scheduled_for, company_id=company_id,
        )
        if not created and cycle.status not in fsm.OPEN_CYCLE_STATUSES:
            cycles.append(cycle)
            if cycle.status != fsm.CYCLE_PASSED:
                passed_all = False
                reasons.append(f'{model or "?"}:{cycle.result_reason or cycle.status}')
            else:
                recheck = _admission_for_cycle(cycle, grant, provider, catalog_dir)
                if not recheck.get('allowed'):
                    passed_all = False
                    reasons.append(
                        f'{model or "?"}:{recheck.get("reason") or recheck.get("status")}'
                    )
            continue
        if cycle.status == fsm.CYCLE_SCHEDULED:
            _cycle_fields(cycle, fsm.CYCLE_IN_PROGRESS)
            _save_cycle(cycle)
            record_event(
                action='cycle_started', actor=actor,
                actor_label_override=actor_label_override, company_id=company_id,
                position_id=grant.position_id, grant=grant, skill=grant.skill,
                cycle=cycle, reason=reason, result=fsm.CYCLE_IN_PROGRESS,
            )
        evaluated_any = True
        admission = _admission_for_cycle(cycle, grant, provider, catalog_dir)
        run = None
        if admission.get('run_id'):
            run = EvalRun.objects.filter(pk=admission['run_id']).first()
            if run is not None:
                run = verify_eval_run(run, catalog_dir=catalog_dir)
                if run.status != 'pass' or not run.access_allowed:
                    admission = {'allowed': False, 'status': str(run.status),
                                 'reason': run.invalid_reason or f'status:{run.status}',
                                 'run_id': run.pk}
        if admission.get('allowed') and require_fresh and run is not None:
            started = cycle.started_at or cycle.created_at
            if started is not None and run.created_at < started:
                admission = {'allowed': False, 'status': 'blocked',
                             'reason': 'stale_eval_run', 'run_id': run.pk}
        target = fsm.red_status_from_admission(admission)
        result_reason = '' if target == fsm.CYCLE_PASSED else str(
            admission.get('reason') or admission.get('status') or 'not_attested',
        )[:255]
        _cycle_fields(
            cycle, target, reason=result_reason,
            result={'admission': admission, 'model': model, 'provider': provider,
                    'eval_ref': cycle.eval_ref, 'run_id': admission.get('run_id')},
            eval_run=run,
        )
        _save_cycle(cycle)
        record_event(
            action='cycle_passed' if target == fsm.CYCLE_PASSED else
                   ('cycle_failed' if target == fsm.CYCLE_FAILED else 'cycle_blocked'),
            actor=actor, actor_label_override=actor_label_override, company_id=company_id,
            position_id=grant.position_id, grant=grant, skill=grant.skill,
            cycle=cycle, eval_run=run, reason=result_reason, result=target,
            payload={'model': model, 'provider': provider, 'eval_ref': cycle.eval_ref},
        )
        cycles.append(cycle)
        if target != fsm.CYCLE_PASSED:
            passed_all = False
            reasons.append(f'{model or "?"}:{result_reason or target}')
    if passed_all and cycles:
        run = cycles[-1].eval_run
        grant = activate_grant(
            grant, run=run, actor=actor, actor_label_override=actor_label_override,
            reason=reason, promote_grandfathered=promote_grandfathered,
        )
        return AttestationResult(grant=grant, cycles=cycles, passed=True,
                                 status=fsm.CYCLE_PASSED, reasons=[])
    if evaluated_any and grant.status in (GrantStatus.ACTIVE, GrantStatus.PENDING):
        grant = suspend_grant(
            grant, reason='; '.join(reasons)[:500] or 'attestation_not_passed',
            actor=actor, actor_label_override=actor_label_override,
            cycle=cycles[-1] if cycles else None,
            run=cycles[-1].eval_run if cycles else None,
            expected_statuses=OPEN_GRANT_STATUSES,
        )
    status = fsm.CYCLE_FAILED if any(c.status == fsm.CYCLE_FAILED for c in cycles) else fsm.CYCLE_BLOCKED
    return AttestationResult(grant=grant, cycles=cycles, passed=False,
                             status=status, reasons=reasons)


@transaction.atomic
def on_eval_run(run) -> None:
    """S-35: после persist EvalRun обновить циклы и состояние выдач/должностей."""
    if run is None or not getattr(run, 'skill_id', None):
        return
    skill = Skill.objects.filter(pk=run.skill_id).first()
    if skill is None:
        return
    catalog_dir = getattr(settings, 'INSTITUTE_EVAL_CATALOG_DIR', '') or None
    run_provider = str(getattr(run, 'provider', '') or '').strip().lower()
    open_cycles = list(
        AttestationCycle.objects.select_for_update().filter(
            skill=skill, eval_ref=run.eval_ref, model_name=run.model_name,
            status__in=fsm.OPEN_CYCLE_STATUSES,
        ).filter(Q(provider='') | Q(provider=run_provider) if run_provider else Q(provider=''))
    )
    target = fsm.CYCLE_PASSED if (run.status == 'pass' and run.access_allowed) else (
        fsm.CYCLE_FAILED if run.status in ('fail', 'degraded') else fsm.CYCLE_BLOCKED
    )
    run_reason = run.invalid_reason or (
        '' if target == fsm.CYCLE_PASSED else f'status:{run.status}'
    )
    # S-35 управляет только должностями, закреплёнными за компанией
    # (PositionEmployment). Legacy S-33 выдачи без кадровой привязки хук не
    # переписывает: их допуск по-прежнему решает gate S-33/S-35a.
    managed_positions = PositionEmployment.objects.values_list('position_id', flat=True)
    for cycle in open_cycles:
        if target == fsm.CYCLE_PASSED and cycle.require_fresh and cycle.started_at and run.created_at < cycle.started_at:
            continue
        if cycle.status == fsm.CYCLE_SCHEDULED:
            _cycle_fields(cycle, fsm.CYCLE_IN_PROGRESS)
        _cycle_fields(
            cycle, target, reason=run_reason,
            result={'admission': {'allowed': target == fsm.CYCLE_PASSED,
                                  'status': str(run.status), 'run_id': run.pk},
                    'model': cycle.model_name, 'provider': cycle.provider,
                    'eval_ref': cycle.eval_ref, 'run_id': run.pk},
            eval_run=run,
        )
        _save_cycle(cycle)
        record_event(
            action='cycle_passed' if target == fsm.CYCLE_PASSED else
                   ('cycle_failed' if target == fsm.CYCLE_FAILED else 'cycle_blocked'),
            actor_label_override='system:eval',
            company_id=company_id_for_grant(cycle.grant), position_id=cycle.position_id,
            grant=cycle.grant, skill=skill, cycle=cycle, eval_run=run,
            reason=run_reason, result=target,
            payload={'model': cycle.model_name, 'provider': cycle.provider,
                     'eval_ref': cycle.eval_ref},
        )
    grants = list(
        SkillGrant.objects.select_for_update().select_related('position', 'skill').filter(
            skill=skill, eval_ref=run.eval_ref,
            status__in=[GrantStatus.PENDING, GrantStatus.SUSPENDED],
            position_id__in=managed_positions,
        )
    )
    for grant in grants:
        if reattestation_block_reason(grant):
            continue
        company_id = company_id_for_grant(grant)
        provider = company_provider(company_id) or run_provider
        ok, _reasons = _all_models_pass(grant, provider, catalog_dir)
        if ok:
            activate_grant(
                grant, run=run, actor_label_override='system:eval',
                reason='S-35a PASS после eval', promote_grandfathered=False,
            )
    if target != fsm.CYCLE_PASSED:
        active = list(
            SkillGrant.objects.select_for_update().select_related('position', 'skill').filter(
                skill=skill, status=GrantStatus.ACTIVE,
                position_id__in=managed_positions,
            )
        )
        for grant in active:
            models = position_models(grant.position)
            if run.model_name not in models:
                continue
            if grant.attestation_status == GrantAttestationStatus.GRANDFATHERED:
                baseline_models = {grant.baseline_primary_model, grant.baseline_fallback_model}
                baseline_models.discard('')
                if run.model_name not in baseline_models:
                    continue
                if run_provider and grant.baseline_provider and run_provider != grant.baseline_provider:
                    continue
            else:
                if run_provider and company_provider(company_id_for_grant(grant)) not in ('', run_provider):
                    continue
            suspend_grant(
                grant, reason=f'eval_{run.status}: {run.invalid_reason or run.eval_ref}',
                actor_label_override='system:eval',
                cycle=open_cycles[0] if open_cycles else None, run=run,
            )
    elif target == fsm.CYCLE_PASSED:
        active = list(
            SkillGrant.objects.select_for_update().select_related('position', 'skill').filter(
                skill=skill, eval_ref=run.eval_ref, status=GrantStatus.ACTIVE,
                attestation_status=GrantAttestationStatus.ATTESTED,
                position_id__in=managed_positions,
            )
        )
        for grant in active:
            company_id = company_id_for_grant(grant)
            provider = company_provider(company_id) or run_provider
            ok, _reasons = _all_models_pass(grant, provider, catalog_dir)
            if ok:
                grant.attested_at = timezone.now()
                grant.attested_by = 'system:eval'
                grant.attestation_ref = f'evalrun:{run.pk}'
                grant.save(update_fields=['attested_at', 'attested_by', 'attestation_ref', 'updated_at'])


def before_execute(*, position, skill, grant, provider: str) -> None:
    """S-35 before execute: сверить grandfathered baseline с текущими provider/model.

    Если компания сменила провайдера или должность — модели, baseline больше
    не действует: он очищается (выдача остаётся в БД, но gate требует PASS
    S-35a на новую связку). Для должностей без S-35 employment (legacy S-33)
    хук ничего не меняет.
    """
    if grant is None or position is None or skill is None:
        return
    if not isinstance(grant, SkillGrant) or not grant.pk:
        return
    company_id = company_id_for_grant(grant)
    if company_id is None:
        return
    with transaction.atomic():
        current = SkillGrant.objects.select_for_update().select_related(
            'position', 'skill',
        ).get(pk=grant.pk)
        if current.attestation_status != GrantAttestationStatus.GRANDFATHERED:
            return
        current_provider = str(provider or '').strip().lower()
        baseline_provider = str(current.baseline_provider or '').strip().lower()
        baseline_models = {current.baseline_primary_model, current.baseline_fallback_model}
        baseline_models.discard('')
        current_models = set(position_models(position))
        provider_changed = bool(current_provider and baseline_provider and current_provider != baseline_provider)
        models_changed = baseline_models != current_models
        if not provider_changed and not models_changed:
            return
        old = grant_snapshot(current)
        current.attestation_status = GrantAttestationStatus.REQUIRED
        current.baseline_provider = ''
        current.baseline_primary_model = ''
        current.baseline_fallback_model = ''
        current.save(update_fields=[
            'attestation_status', 'baseline_provider',
            'baseline_primary_model', 'baseline_fallback_model', 'updated_at',
        ])
        trigger = fsm.TRIGGER_PROVIDER_CHANGE if provider_changed else fsm.TRIGGER_MODEL_CHANGE
        record_event(
            action='baseline_invalidated', actor_label_override='system:gate',
            company_id=company_id, position_id=current.position_id, grant=current,
            skill=current.skill, reason='Смена провайдера/модели: baseline S-33 не действует.',
            result='required', payload={'before': old, 'provider': current_provider,
                                        'models': sorted(current_models)},
        )
        key = f'auto:{trigger}:{current.pk}:{current.skill.version}:{current_provider}:' \
              f'{"|".join(sorted(current_models))}'[:160]
        for model in position_models(position) or ['']:
            start_cycle(
                current, trigger=trigger, model_name=model, provider=current_provider,
                actor_label_override='system:gate',
                reason='Автоматически: смена провайдера/модели после baseline.',
                idempotency_key=(key if len(current_models) <= 1 else f'{key}:{model}')[:160],
                company_id=company_id,
            )
        grant.attestation_status = current.attestation_status
        grant.baseline_provider = ''
        grant.baseline_primary_model = ''
        grant.baseline_fallback_model = ''


def history(grant=None, position=None):
    events = AttestationEvent.objects.all()
    if grant is not None:
        events = events.filter(grant=grant)
    if position is not None:
        events = events.filter(position=position)
    return events.order_by('created_at', 'pk')
