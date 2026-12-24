"""S-35: кадровый контур/аттестация — найм, перевод, архивация, реаттестация,
откат выдачи (поверх S-35a и S-33).

Все операции с людьми-акторами проверяют RBAC ``admin/gip`` (superuser) и
Company-изоляцию через ``PositionEmployment``; системные хуки after eval
вызываются с ``actor=None``. Результат аттестации определяет только S-35a.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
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
from institute.domain.services import attestation_core as core
from institute.domain.services import registry
from institute.domain.services.attestation_core import (
    AttestationBlocked,
    AttestationResult,
    actor_label,
    company_id_of,
    company_provider,
    employment_for,
    ensure_grant_scope,
    ensure_position_scope,
    evaluate_grant,
    grant_snapshot,
    history,
    on_eval_run,
    position_models,
    record_event,
    start_cycle,
    validate_human_owner,
)

__all__ = [
    'AttestationBlocked',
    'AttestationResult',
    'HireResult',
    'archive_grant',
    'archive_position',
    'attestation_history',
    'before_execute',
    'change_position',
    'hire',
    'hire_position',
    'on_eval_run',
    'on_provider_change',
    'reattestate',
    'rollback_grant',
    'run_periodic_reattestation',
    'transfer_skill_version',
]


@dataclass
class HireResult:
    position: Position
    employment: PositionEmployment
    grant: SkillGrant
    cycles: list = field(default_factory=list)
    passed: bool = False
    status: str = fsm.CYCLE_SCHEDULED
    reasons: list = field(default_factory=list)


def before_execute(*, position, skill, grant, provider: str) -> None:
    """S-35-хук перед исполнением (делегирует в ядро; не мутирует legacy S-33)."""
    core.before_execute(position=position, skill=skill, grant=grant, provider=provider)


@transaction.atomic
def hire(
    *,
    actor,
    company,
    owner_user,
    skill: Skill,
    position_code: str,
    title: str = '',
    department: str = '',
    primary_model: str = '',
    fallback_model: str = '',
    propose_artifacts=(),
    tools=(),
    task_cost_limit=None,
    task_time_limit_seconds=None,
    parallel_tasks=None,
    memory_personal: bool = False,
    memory_department: str = '',
    notes: str = '',
    reason: str = '',
    idempotency_key: str | None = None,
) -> HireResult:
    """Найм: должность (trainee) + владелец-человек + pending-выдача + циклы.

    Активная выдача/должность не создаются: допуск откроет только PASS S-35a
    (``run_eval`` → ``on_eval_run``) либо явная ``reattestate``.
    """
    company_id = company_id_of(company)
    if company_id is None:
        raise ValidationError('Для найма обязательна компания.')
    access.ensure_attestation_company_access(actor, company_id)
    if owner_user is None or not getattr(owner_user, 'pk', None) or not getattr(owner_user, 'is_authenticated', False):
        raise ValidationError('Владелец должности/выдачи — обязательный человек-пользователь.')
    code = (position_code or '').strip()
    owner = actor_label(owner_user)
    validate_human_owner(owner, position_codes=(code,))
    if skill is None or skill.status != SkillStatus.APPROVED or not (skill.eval_ref or '').strip():
        raise AttestationBlocked('Найм возможен только на утверждённую версию скилла с eval_ref.')
    if Position.objects.filter(code=code).exists():
        raise ValidationError(f'Должность с кодом {code!r} уже существует.')
    position = registry.create_position(
        code=code, title=title or code, department=department or 'Не указан',
        primary_model=primary_model, fallback_model=fallback_model,
        status=PositionStatus.TRAINEE, propose_artifacts=propose_artifacts,
        tools=tools, task_cost_limit=task_cost_limit,
        task_time_limit_seconds=task_time_limit_seconds,
        parallel_tasks=parallel_tasks, memory_personal=memory_personal,
        memory_department=memory_department, notes=notes,
    )
    employment = PositionEmployment.objects.create(
        position=position, company_id=company_id, owner_user=owner_user,
        hired_by=core.authenticated_actor(actor),
        hired_by_label=(actor_label(actor) or 'system')[:150],
    )
    grant = registry.issue_grant(
        position=position, skill=skill, granted_by=(actor_label(actor) or 'system')[:255],
        owner=owner[:255], status=GrantStatus.PENDING, eval_ref=skill.eval_ref,
    )
    record_event(
        action='hired', actor=actor, company_id=company_id, position=position,
        grant=grant, skill=skill, reason=reason, result='trainee',
        payload={'owner': owner, 'skill': skill.code, 'version': skill.version,
                 'eval_ref': skill.eval_ref, 'grant_id': grant.pk},
    )
    record_event(
        action='grant_issued', actor=actor, company_id=company_id, position=position,
        grant=grant, skill=skill, reason=reason, result='pending',
        payload=grant_snapshot(grant),
    )
    provider = company_provider(company_id)
    cycles = []
    models = position_models(position) or ['']
    for model in models:
        key = None
        if idempotency_key:
            key = idempotency_key if len(models) == 1 else f'{idempotency_key}:{model}'[:160]
        cycle, _created = start_cycle(
            grant, trigger=fsm.TRIGGER_HIRE, model_name=model, provider=provider,
            eval_ref=skill.eval_ref, actor=actor, reason=reason or 'Найм',
            idempotency_key=key, company_id=company_id,
        )
        cycles.append(cycle)
    return HireResult(
        position=position, employment=employment, grant=grant, cycles=cycles,
        passed=False, status=fsm.CYCLE_SCHEDULED, reasons=['awaiting_eval_pass'],
    )


hire_position = hire


def _suspend_if_open(grant, *, reason: str, actor=None, label: str = '') -> SkillGrant:
    if grant.status in (GrantStatus.ACTIVE, GrantStatus.PENDING, GrantStatus.SUSPENDED):
        if grant.status == GrantStatus.ACTIVE:
            grant.status = GrantStatus.SUSPENDED
        grant.attestation_status = GrantAttestationStatus.REQUIRED
        grant.baseline_provider = ''
        grant.baseline_primary_model = ''
        grant.baseline_fallback_model = ''
        grant.save(update_fields=[
            'status', 'attestation_status', 'baseline_provider',
            'baseline_primary_model', 'baseline_fallback_model', 'updated_at',
        ])
        record_event(
            action='grant_suspended', actor=actor, actor_label_override=label,
            company_id=core.company_id_for_grant(grant), position_id=grant.position_id,
            grant=grant, skill_id=grant.skill_id, reason=reason, result='blocked',
            payload=grant_snapshot(grant),
        )
    return grant


@transaction.atomic
def change_position(
    position: Position, *, actor, reason: str = '',
    idempotency_key: str | None = None, **changes,
) -> Position:
    """Перевод/изменение должности: реквизиты или модели (с реаттестацией)."""
    company_id = ensure_position_scope(actor, position)
    allowed = {'title', 'department', 'primary_model', 'fallback_model'}
    unknown = set(changes) - allowed
    if unknown:
        raise ValueError(f'Поля должности не переводятся сервисом: {sorted(unknown)}')
    current = Position.objects.select_for_update().get(pk=position.pk)
    before = {'title': current.title, 'department': current.department,
              'primary_model': current.primary_model, 'fallback_model': current.fallback_model}
    old_models = position_models(current)
    for name, value in changes.items():
        setattr(current, name, value)
    registry.update_position(current, **changes)
    new_models = position_models(current)
    models_changed = set(old_models) != set(new_models)
    if not models_changed:
        record_event(
            action='position_changed', actor=actor, company_id=company_id,
            position=current, skill=None, reason=reason, result='updated',
            payload={'before': before, 'after': {
                'title': current.title, 'department': current.department,
                'primary_model': current.primary_model,
                'fallback_model': current.fallback_model}},
        )
        return current
    provider = company_provider(company_id)
    label = actor_label(actor) or 'admin'
    grants = list(
        SkillGrant.objects.select_for_update().select_related('position', 'skill').filter(
            position=current, status__in=core.OPEN_GRANT_STATUSES,
        ).order_by('pk')
    )
    for grant in grants:
        _suspend_if_open(
            grant, actor=actor, label=label,
            reason=reason or f'Смена модели должности: {old_models} → {new_models}.',
        )
        for model in (new_models or ['']):
            key = None
            if idempotency_key:
                key = f'{idempotency_key}:{grant.pk}:{model}'[:160]
            start_cycle(
                grant, trigger=fsm.TRIGGER_MODEL_CHANGE, model_name=model,
                provider=provider, actor=actor, reason=reason or 'Перевод должности',
                idempotency_key=key, company_id=company_id,
            )
    if current.status == PositionStatus.ACTIVE and grants:
        registry.update_position(current, status=PositionStatus.TRAINEE)
    record_event(
        action='position_transferred', actor=actor, company_id=company_id,
        position=current, reason=reason, result='suspended' if grants else 'updated',
        payload={'before': before, 'after': {
            'primary_model': current.primary_model,
            'fallback_model': current.fallback_model},
            'affected_grants': [g.pk for g in grants]},
    )
    position.refresh_from_db()
    return current


def _ensure_successor_grant(old, new_skill: Skill, *, actor_label_text: str) -> SkillGrant:
    existing = SkillGrant.objects.select_for_update().select_related('position', 'skill').filter(
        position_id=old.position_id, skill=new_skill,
    ).first()
    owner = validate_human_owner(old.owner or old.granted_by, position_codes=(old.position.code,))
    if existing is None:
        return registry.issue_grant(
            position=old.position, skill=new_skill, granted_by=actor_label_text,
            owner=owner[:255], status=GrantStatus.PENDING, eval_ref=new_skill.eval_ref,
        )
    if existing.status in (GrantStatus.REVOKED, GrantStatus.ARCHIVED):
        existing.status = GrantStatus.PENDING
        existing.owner = owner[:255]
        existing.eval_ref = new_skill.eval_ref
        existing.attested_at = None
        existing.attested_by = ''
        existing.attestation_ref = ''
        existing.revoked_at = None
        existing.revoked_by = ''
        existing.revoke_reason = ''
        existing.attestation_status = GrantAttestationStatus.REQUIRED
        existing.baseline_provider = ''
        existing.baseline_primary_model = ''
        existing.baseline_fallback_model = ''
        existing.save()
    return existing


@transaction.atomic
def transfer_skill_version(
    *, actor, skill: Skill, new_skill: Skill | None = None, position=None,
    reason: str = '',
) -> list[AttestationResult]:
    """Перевод всех затронутых выдач на новую версию скилла (с реаттестацией).

    Старые active-выдачи приостанавливаются; новые создаются pending и сразу
    оцениваются по S-35a. Регресс (FAIL/DEGRADED хоть по одной затронутой
    выдаче) блокирует перевод всех: ни одна новая выдача не остаётся active.
    """
    access.ensure_manage_attestation(actor)
    if skill is None or skill.status != SkillStatus.APPROVED:
        raise ValidationError('Переводить можно только утверждённую версию скилла.')
    if new_skill is None:
        new_skill = Skill.objects.filter(
            code=skill.code, status=SkillStatus.APPROVED, version__gt=skill.version,
        ).order_by('version').first()
    if new_skill is None:
        raise ValidationError('Нет утверждённой новой версии скилла для перевода.')
    if new_skill.code != skill.code or new_skill.version <= skill.version:
        raise ValidationError('Новая версия должна быть той же кодовой версией скилла и старше.')
    if new_skill.status != SkillStatus.APPROVED or not (new_skill.eval_ref or '').strip():
        raise AttestationBlocked('Новая версия скилла не утверждена или не имеет eval_ref.')
    qs = SkillGrant.objects.select_related('position', 'skill').filter(
        skill=skill, status__in=core.OPEN_GRANT_STATUSES,
    )
    if position is not None:
        qs = qs.filter(position=position)
    if not actor.is_superuser:
        profile = getattr(actor, 'userprofile', None)
        company_id = getattr(profile, 'company_id', None)
        allowed_positions = PositionEmployment.objects.filter(
            company_id=company_id,
        ).values_list('position_id', flat=True)
        qs = qs.filter(position_id__in=allowed_positions)
    old_grants = list(qs.order_by('position__code', 'pk'))
    if not old_grants:
        raise ValidationError('Нет открытых выдач для перевода на новую версию.')
    label = actor_label(actor) or 'admin'
    results: list[AttestationResult] = []
    for old in old_grants:
        company_id = core.company_id_for_grant(old)
        access.ensure_attestation_company_access(actor, company_id)
        successor = _ensure_successor_grant(old, new_skill, actor_label_text=label)
        if successor.status != GrantStatus.ACTIVE:
            old_refreshed = SkillGrant.objects.select_related('position', 'skill').get(pk=old.pk)
            _suspend_if_open(
                old_refreshed, actor=actor, label=label,
                reason=reason or f'Перевод на {new_skill.code} v{new_skill.version}.',
            )
            record_event(
                action='transfer_requested', actor=actor, company_id=company_id,
                position=old.position, grant=successor, skill=new_skill, reason=reason,
                result='pending', payload={'from_grant': old.pk, 'to_grant': successor.pk,
                                           'from_version': old.skill.version,
                                           'to_version': new_skill.version},
            )
        key = f'transfer:{old.position_id}:{new_skill.pk}:{old.pk}'[:160]
        result = evaluate_grant(
            successor, trigger=fsm.TRIGGER_SKILL_VERSION, actor=actor,
            idempotency_key=key, reason=reason or f'Перевод на v{new_skill.version}.',
        )
        results.append(result)
    if any(not item.passed for item in results):
        for item in results:
            fresh = SkillGrant.objects.select_related('position', 'skill').get(pk=item.grant.pk)
            if fresh.status == GrantStatus.ACTIVE:
                core.suspend_grant(
                    fresh, reason='Регресс новой версии: перевод всех затронутых выдач заблокирован.',
                    actor=actor, actor_label_override=label,
                )
        for item in results:
            item.passed = False
            if item.status == fsm.CYCLE_PASSED:
                item.status = fsm.CYCLE_BLOCKED
                item.reasons.append('regression_blocks_all_transfers')
    return results


@transaction.atomic
def archive_position(position: Position, *, actor, reason: str = '') -> Position:
    """Архивация должности: статус archived, открытые выдачи архивируются."""
    company_id = ensure_position_scope(actor, position)
    current = Position.objects.select_for_update().get(pk=position.pk)
    if current.status == PositionStatus.ARCHIVED:
        raise ValidationError('Должность уже в архиве.')
    label = actor_label(actor) or 'admin'
    grants = list(SkillGrant.objects.select_for_update().select_related('skill', 'position').filter(
        position=current, status__in=core.OPEN_GRANT_STATUSES,
    ))
    for grant in grants:
        before = grant_snapshot(grant)
        registry.archive_grant(grant, by=label, reason=reason or 'Должность в архиве.')
        record_event(
            action='grant_archived', actor=actor, company_id=company_id,
            position=current, grant=grant, skill=grant.skill, reason=reason,
            result='archived', payload={'before': before, 'after': grant_snapshot(grant)},
        )
    registry.update_position(current, status=PositionStatus.ARCHIVED)
    record_event(
        action='position_archived', actor=actor, company_id=company_id,
        position=current, reason=reason, result='archived',
        payload={'archived_grants': [g.pk for g in grants]},
    )
    position.refresh_from_db()
    return current


@transaction.atomic
def archive_grant(grant: SkillGrant, *, actor, reason: str = '') -> SkillGrant:
    company_id = ensure_grant_scope(actor, grant)
    current = SkillGrant.objects.select_for_update().select_related('position', 'skill').get(pk=grant.pk)
    if current.status == GrantStatus.ARCHIVED:
        raise ValidationError('Выдача уже в архиве.')
    before = grant_snapshot(current)
    registry.archive_grant(current, by=actor_label(actor) or 'admin', reason=reason)
    record_event(
        action='grant_archived', actor=actor, company_id=company_id,
        position=current.position, grant=current, skill=current.skill, reason=reason,
        result='archived', payload={'before': before, 'after': grant_snapshot(current)},
    )
    grant.refresh_from_db()
    return current


def reattestate(
    grant: SkillGrant, *, actor=None, trigger: str = fsm.TRIGGER_PERIODIC,
    reason: str = '', idempotency_key: str | None = None,
    require_fresh: bool = False, scheduled_for=None,
) -> AttestationResult:
    """Реаттестация выдачи (регламентная/ручная/после смены)."""
    if actor is not None:
        ensure_grant_scope(actor, grant)
    return evaluate_grant(
        grant, trigger=trigger, actor=actor, idempotency_key=idempotency_key,
        reason=reason, require_fresh=require_fresh, scheduled_for=scheduled_for,
    )


@transaction.atomic
def rollback_grant(
    grant: SkillGrant, *, actor, reason: str = '', target_grant: SkillGrant | None = None,
) -> SkillGrant:
    """Откат выдачи на предыдущую версию скилла (только с действующим PASS).

    Текущая выдача отзывается/остаётся заблокированной, целевая возвращается
    в active только если S-35a подтверждает её PASS на всех моделях должности
    у текущего провайдера компании; иначе — ``AttestationBlocked`` без мутаций.
    """
    from institute.domain.eval_models import EvalRun
    from institute.domain.services.eval_harness import admission_status

    ensure_grant_scope(actor, grant)
    current = SkillGrant.objects.select_for_update().select_related('position', 'skill').get(pk=grant.pk)
    if target_grant is None:
        target = SkillGrant.objects.select_related('position', 'skill').filter(
            position_id=current.position_id, skill__code=current.skill.code,
            skill__version__lt=current.skill.version,
            status__in=[GrantStatus.ACTIVE, GrantStatus.SUSPENDED, GrantStatus.PENDING, GrantStatus.REVOKED],
        ).order_by('-skill__version', '-pk').first()
    else:
        target = SkillGrant.objects.select_related('position', 'skill').filter(pk=target_grant.pk).first()
    if target is None:
        raise AttestationBlocked('Цель отката не найдена (предыдущая выдача отсутствует).')
    if (
        target.position_id != current.position_id
        or target.skill.code != current.skill.code
        or target.skill.version >= current.skill.version
    ):
        raise AttestationBlocked('Откат возможен только на предыдущую версию того же скилла/должности.')
    if target.status == GrantStatus.ARCHIVED:
        raise AttestationBlocked('Архивная выдача не восстанавливается откатом.')
    company_id = core.company_id_for_grant(target)
    provider = company_provider(company_id)
    catalog_dir = getattr(settings, 'INSTITUTE_EVAL_CATALOG_DIR', '') or None
    ok, why = core._all_models_pass(target, provider, catalog_dir)
    if not ok:
        raise AttestationBlocked('Откат заблокирован: у целевой версии нет действующего PASS S-35a: ' + '; '.join(why))
    primary = (target.position.primary_model or '').strip()
    admission = admission_status(
        target.eval_ref or target.skill.eval_ref, skill=target.skill, model=primary,
        provider=provider, catalog_dir=catalog_dir,
    )
    if not admission.get('allowed') or not admission.get('run_id'):
        raise AttestationBlocked('Откат заблокирован: admission_status не подтвердил PASS.')
    run = EvalRun.objects.filter(pk=admission['run_id']).first()
    if run is None:
        raise AttestationBlocked('Откат заблокирован: EvalRun не найден.')
    label = actor_label(actor) or 'admin'
    rollback_reason = reason or f'Откат на {target.skill.code} v{target.skill.version}.'
    before_current = grant_snapshot(current)
    if current.status in core.OPEN_GRANT_STATUSES:
        current.status = GrantStatus.REVOKED
        current.revoked_at = timezone.now()
        current.revoked_by = label
        current.revoke_reason = rollback_reason
        current.save(update_fields=['status', 'revoked_at', 'revoked_by', 'revoke_reason', 'updated_at'])
        for cycle in AttestationCycle.objects.select_for_update().filter(grant=current, status=fsm.CYCLE_PASSED):
            core._cycle_fields(cycle, fsm.CYCLE_ROLLED_BACK, reason=current.revoke_reason)
            core._save_cycle(cycle)
    restored = core.activate_grant(
        target, run=run, actor=actor, actor_label_override=label,
        reason=rollback_reason, allow_revoked=True,
    )
    fresh_current = SkillGrant.objects.filter(pk=current.pk).first()
    if fresh_current is not None and fresh_current.status == GrantStatus.REVOKED:
        fresh_current.revoke_reason = rollback_reason
        fresh_current.save(update_fields=['revoke_reason', 'updated_at'])
        current = fresh_current
    record_event(
        action='rollback', actor=actor, company_id=company_id,
        position=restored.position, grant=restored, skill=restored.skill,
        eval_run=run, reason=reason or current.revoke_reason, result='active',
        payload={'from_grant': current.pk, 'from_status': before_current['status'],
                 'target_grant': restored.pk, 'target_version': restored.skill.version,
                 'revoked_current': True},
    )
    return restored


def run_periodic_reattestation(
    *, period_days: int | None = None, now=None, actor=None, company_id=None,
    require_fresh: bool = True, reason: str = '',
) -> list[AttestationResult]:
    """Регламентное реаттестование просроченных active-выдач (идемпотентно по периоду)."""
    if period_days is None:
        period_days = int(getattr(settings, 'INSTITUTE_ATTESTATION_PERIOD_DAYS', 90) or 90)
    if period_days < 1:
        raise ValueError('period_days должен быть >= 1.')
    if actor is not None:
        access.ensure_manage_attestation(actor)
        if not actor.is_superuser:
            profile = getattr(actor, 'userprofile', None)
            actor_company_id = getattr(profile, 'company_id', None)
            if company_id is None:
                company_id = actor_company_id
            access.ensure_attestation_company_access(actor, company_id)
    now = now or timezone.now()
    due_before = now - timedelta(days=period_days)
    qs = SkillGrant.objects.select_related('position', 'skill').filter(status=GrantStatus.ACTIVE)
    if company_id is not None:
        qs = qs.filter(position_id__in=PositionEmployment.objects.filter(
            company_id=company_id,
        ).values_list('position_id', flat=True))
        if actor is not None:
            access.ensure_attestation_company_access(actor, company_id)
    results: list[AttestationResult] = []
    for grant in qs.order_by('pk'):
        # Просроченная регламентная реаттестация — только для актуальной
        # active-выдачи: вытесненную более новой версией не воскрешаем.
        if core.reattestation_block_reason(grant):
            continue
        last_pass = AttestationCycle.objects.filter(
            grant=grant, status=fsm.CYCLE_PASSED,
        ).order_by('-finished_at', '-pk').first()
        anchors = [
            value for value in (
                last_pass.finished_at if last_pass is not None else None,
                grant.attested_at, grant.granted_at,
            ) if value is not None
        ]
        anchor = max(anchors) if anchors else None
        if anchor is not None and anchor > due_before:
            continue
        period_key = (anchor + timedelta(days=period_days)).date().isoformat() if anchor else now.date().isoformat()
        key = f'periodic:{grant.pk}:{period_key}'
        results.append(evaluate_grant(
            grant, trigger=fsm.TRIGGER_PERIODIC, actor=actor, idempotency_key=key,
            require_fresh=require_fresh, scheduled_for=now,
            reason=reason or f'Регламентное реаттестование ({period_days} дн.).',
        ))
    return results


@transaction.atomic
def on_provider_change(
    *, actor, company, new_provider: str, reason: str = '',
) -> list[AttestationCycle]:
    """Явная реакция S-35 на смену провайдера компании: приостановить и реаттестовать."""
    company_id = company_id_of(company)
    access.ensure_attestation_company_access(actor, company_id)
    new_provider = (new_provider or '').strip().lower()
    if not new_provider:
        raise ValidationError('Не указан новый провайдер.')
    label = actor_label(actor) or 'admin'
    grants = list(
        SkillGrant.objects.select_for_update().select_related('position', 'skill').filter(
            position_id__in=PositionEmployment.objects.filter(
                company_id=company_id,
            ).values_list('position_id', flat=True),
            status__in=core.OPEN_GRANT_STATUSES,
        ).order_by('pk')
    )
    cycles: list[AttestationCycle] = []
    for grant in grants:
        _suspend_if_open(
            grant, actor=actor, label=label,
            reason=reason or f'Смена провайдера компании на {new_provider}.',
        )
        for model in (position_models(grant.position) or ['']):
            key = f'provider:{company_id}:{grant.pk}:{new_provider}:{grant.skill.version}:{model}'[:160]
            cycle, _created = start_cycle(
                grant, trigger=fsm.TRIGGER_PROVIDER_CHANGE, model_name=model,
                provider=new_provider, actor=actor,
                reason=reason or f'Смена провайдера на {new_provider}.',
                idempotency_key=key, company_id=company_id,
            )
            cycles.append(cycle)
    record_event(
        action='provider_changed', actor=actor, company_id=company_id, reason=reason,
        result='reattestation_required', payload={'new_provider': new_provider,
                                                   'grant_ids': [g.pk for g in grants]},
    )
    return cycles


def attestation_history(*, grant=None, position=None):
    return history(grant=grant, position=position)
