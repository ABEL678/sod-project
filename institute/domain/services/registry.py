"""Сервисный слой реестров института (S-11): должности, скиллы, выдачи, матрица.

Вся валидация — через чистый валидатор ``institute.domain.invariants``:
хуки ``ensure_valid(...)`` вызываются до записи в БД, нарушение — стоп
(``InvariantViolation``) без частичных изменений (``transaction.atomic``).
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from institute.domain import invariants
from institute.domain.invariants import (
    GrantConfig,
    SkillConfig,
    SkillStepConfig,
    ensure_valid,
)
from institute.domain.models import (
    GrantAttestationStatus,
    GrantStatus,
    ImmutableSkillError,
    Position,
    Skill,
    SkillGrant,
    SkillStatus,
    SkillStep,
)
from institute.domain.services.snapshots import (
    grant_config,
    position_config,
    skill_config,
)

POSITION_EDITABLE_FIELDS = frozenset({
    'title', 'department', 'status', 'primary_model', 'fallback_model',
    'propose_artifacts', 'tools', 'task_cost_limit', 'task_time_limit_seconds',
    'parallel_tasks', 'memory_personal', 'memory_department', 'notes',
})

SKILL_DRAFT_EDITABLE_FIELDS = frozenset({
    'title', 'owner', 'description', 'changelog', 'inputs', 'outputs',
    'acceptance_criteria', 'citation_rules', 'abstention_rules',
})

_LIST_FIELDS = frozenset({'inputs', 'outputs', 'acceptance_criteria', 'propose_artifacts', 'tools'})
_DICT_FIELDS = frozenset({'citation_rules', 'abstention_rules'})


def normalize_steps(steps) -> list[dict]:
    """Приводит шаги (dict или SkillStepConfig) к списку нормализованных dict."""
    normalized: list[dict] = []
    for index, raw in enumerate(steps or ()):
        if isinstance(raw, SkillStepConfig):
            data = {
                'step_id': raw.step_id,
                'kind': raw.kind,
                'action': raw.action,
                'prompt_ref': raw.prompt_ref,
                'tools': list(raw.tools),
                'requires_citations': raw.requires_citations,
                'description': '',
                'order': index,
            }
        else:
            data = dict(raw)
            data.setdefault('order', index)
        data['step_id'] = str(data.get('step_id', '') or '')
        data['kind'] = str(data.get('kind', '') or '')
        data['action'] = data.get('action', '') or ''
        data['prompt_ref'] = data.get('prompt_ref', '') or ''
        data['tools'] = list(data.get('tools') or ())
        data['requires_citations'] = bool(data.get('requires_citations', False))
        data['description'] = data.get('description', '') or ''
        data['order'] = int(data.get('order', index))
        normalized.append(data)
    return normalized


def _steps_to_configs(steps: list[dict]) -> tuple[SkillStepConfig, ...]:
    return tuple(
        SkillStepConfig(
            step_id=step['step_id'],
            kind=step['kind'],
            action=step['action'],
            prompt_ref=step['prompt_ref'],
            tools=tuple(step['tools']),
            requires_citations=step['requires_citations'],
        )
        for step in steps
    )


def _create_steps(skill: Skill, steps: list[dict]) -> None:
    for step in steps:
        SkillStep.objects.create(
            skill=skill,
            step_id=step['step_id'],
            order=step['order'],
            kind=step['kind'],
            action=step['action'],
            prompt_ref=step['prompt_ref'],
            tools=step['tools'],
            requires_citations=step['requires_citations'],
            description=step['description'],
        )


# --------------------------------------------------------------------------
# Должности
# --------------------------------------------------------------------------

@transaction.atomic
def create_position(
    *,
    code: str,
    title: str,
    department: str,
    primary_model: str,
    fallback_model: str = '',
    status: str = 'active',
    propose_artifacts=(),
    tools=(),
    task_cost_limit=None,
    task_time_limit_seconds=None,
    parallel_tasks=None,
    memory_personal: bool = False,
    memory_department: str = '',
    notes: str = '',
) -> Position:
    """Создать должность; конфигурация проверяется валидатором И1–И8."""
    position = Position(
        code=(code or '').strip(),
        title=title,
        department=department,
        status=str(status),
        primary_model=primary_model,
        fallback_model=fallback_model or '',
        propose_artifacts=list(propose_artifacts or ()),
        tools=list(tools or ()),
        task_cost_limit=task_cost_limit,
        task_time_limit_seconds=task_time_limit_seconds,
        parallel_tasks=parallel_tasks,
        memory_personal=memory_personal,
        memory_department=memory_department or '',
        notes=notes or '',
    )
    ensure_valid(invariants.validate_position(position_config(position)))
    position.save()
    return position


@transaction.atomic
def update_position(position: Position, **changes) -> Position:
    """Изменить карточку должности (модель — параметр, скиллы не трогаются)."""
    unknown = set(changes) - POSITION_EDITABLE_FIELDS
    if unknown:
        raise ValueError(f'Поля должности не редактируются сервисом: {sorted(unknown)}')
    for name, value in changes.items():
        if name in _LIST_FIELDS:
            value = list(value or ())
        setattr(position, name, value)
    ensure_valid(invariants.validate_position(position_config(position)))
    position.save()
    return position


# --------------------------------------------------------------------------
# Скиллы (версии)
# --------------------------------------------------------------------------

@transaction.atomic
def create_skill_version(
    *,
    code: str,
    title: str,
    owner: str,
    steps,
    version: int | None = None,
    description: str = '',
    changelog: str = '',
    inputs=(),
    outputs=(),
    acceptance_criteria=(),
    citation_rules=None,
    abstention_rules=None,
) -> Skill:
    """Создать новую версию скилла в статусе draft.

    ``version=None`` — следующая версия кода (нельзя, пока последняя версия —
    черновик: правьте черновик). ``version`` явно — для импорта конфигурации.
    Утверждённые версии не изменяются: правка = новая запись (новая версия).
    """
    code = (code or '').strip()
    if not code:
        raise ValueError('Код скилла обязателен.')
    existing = list(Skill.objects.filter(code=code).order_by('version'))
    if version is None:
        if existing and existing[-1].status == SkillStatus.DRAFT:
            raise ValidationError(
                'Черновик последней версии уже существует — правьте его; '
                'новая версия создаётся после утверждения предыдущей.'
            )
        version = (existing[-1].version + 1) if existing else 1
    else:
        version = int(version)
        if version < 1:
            raise ValidationError('Версия скилла должна быть >= 1.')
        if any(row.version == version for row in existing):
            raise ValidationError(f'Версия {code} v{version} уже существует.')
    normalized_steps = normalize_steps(steps)
    config = SkillConfig(
        code=code,
        version=version,
        status=str(SkillStatus.DRAFT),
        owner=owner or '',
        eval_ref='',
        steps=_steps_to_configs(normalized_steps),
    )
    ensure_valid(invariants.validate_skill(config))
    skill = Skill.objects.create(
        code=code,
        version=version,
        title=title,
        status=SkillStatus.DRAFT,
        owner=owner,
        description=description or '',
        changelog=changelog or '',
        eval_ref='',
        inputs=list(inputs or ()),
        outputs=list(outputs or ()),
        acceptance_criteria=list(acceptance_criteria or ()),
        citation_rules=dict(citation_rules or {}),
        abstention_rules=dict(abstention_rules or {}),
    )
    _create_steps(skill, normalized_steps)
    return skill


@transaction.atomic
def update_skill_draft(skill: Skill, *, steps=None, **fields) -> Skill:
    """Правка черновика версии скилла; утверждённая/выведенная — неизменяема."""
    if skill.status != SkillStatus.DRAFT:
        raise ImmutableSkillError(
            'Утверждённую/выведенную версию скилла изменять нельзя — создайте новую версию.'
        )
    unknown = set(fields) - SKILL_DRAFT_EDITABLE_FIELDS
    if unknown:
        raise ValueError(f'Поля черновика скилла не редактируются сервисом: {sorted(unknown)}')
    for name, value in fields.items():
        if name in _LIST_FIELDS:
            value = list(value or ())
        elif name in _DICT_FIELDS:
            value = dict(value or {})
        setattr(skill, name, value)
    normalized_steps = normalize_steps(steps) if steps is not None else None
    step_configs = (
        _steps_to_configs(normalized_steps)
        if normalized_steps is not None
        else skill_config(skill).steps
    )
    config = SkillConfig(
        code=skill.code,
        version=skill.version,
        status=str(skill.status),
        owner=skill.owner or '',
        eval_ref=skill.eval_ref or '',
        steps=step_configs,
    )
    ensure_valid(invariants.validate_skill(config))
    skill.save()
    if normalized_steps is not None:
        skill.steps.all().delete()
        _create_steps(skill, normalized_steps)
    return skill


@transaction.atomic
def approve_skill(skill: Skill, *, eval_ref: str | None = None) -> Skill:
    """Черновик → утверждённая версия. Требует владельца-человека и eval_ref."""
    if skill.status != SkillStatus.DRAFT:
        raise ValidationError('Утвердить можно только черновик версии скилла.')
    from institute.domain import agent_skills as matrix
    from institute.domain import agent_tools

    spec = matrix.SKILL_BY_CODE.get(skill.code)
    if spec is not None:
        step_errors: list[str] = []
        for step in skill.steps.all().order_by('order', 'pk'):
            for message in agent_tools.validate_skill_step_tools(
                spec.positions, step.tools or (),
            ):
                step_errors.append(f'шаг {step.step_id}: {message}')
        if step_errors:
            raise ValidationError('; '.join(step_errors))
    if eval_ref is not None:
        skill.eval_ref = (eval_ref or '').strip()
    skill.status = SkillStatus.APPROVED
    ensure_valid(invariants.validate_skill(skill_config(skill)))
    skill.save()
    return skill


@transaction.atomic
def retire_skill(skill: Skill, *, by: str = '', reason: str = '') -> Skill:
    """Утверждённая → retired; открытые выдачи этой версии отзываются (И6)."""
    if skill.status != SkillStatus.APPROVED:
        raise ValidationError('Вывести из обращения можно только утверждённую версию скилла.')
    now = timezone.now()
    for grant in SkillGrant.objects.filter(
        skill=skill, status__in=[GrantStatus.PENDING, GrantStatus.ACTIVE],
    ):
        grant.status = GrantStatus.REVOKED
        grant.revoked_at = now
        grant.revoked_by = by or 'institute.retire_skill'
        grant.revoke_reason = reason or 'Скилл выведен из обращения.'
        grant.save(update_fields=[
            'status', 'revoked_at', 'revoked_by', 'revoke_reason', 'updated_at',
        ])
    skill.status = SkillStatus.RETIRED
    skill.save()
    return skill


@transaction.atomic
def new_skill_version(skill: Skill, *, changelog: str = '') -> Skill:
    """Создать следующий черновик из существующей версии (шаги копируются)."""
    existing = list(Skill.objects.filter(code=skill.code).order_by('version'))
    if existing and existing[-1].status == SkillStatus.DRAFT:
        raise ValidationError('Черновик последней версии уже существует — правьте его.')
    version = (existing[-1].version + 1) if existing else 1
    steps = [
        {
            'step_id': step.step_id,
            'order': step.order,
            'kind': str(step.kind),
            'action': step.action,
            'prompt_ref': step.prompt_ref,
            'tools': list(step.tools or ()),
            'requires_citations': step.requires_citations,
            'description': step.description,
        }
        for step in skill.steps.all().order_by('order', 'step_id')
    ]
    return create_skill_version(
        code=skill.code,
        title=skill.title,
        owner=skill.owner,
        steps=steps,
        version=version,
        description=skill.description,
        changelog=changelog,
        inputs=skill.inputs,
        outputs=skill.outputs,
        acceptance_criteria=skill.acceptance_criteria,
        citation_rules=skill.citation_rules,
        abstention_rules=skill.abstention_rules,
    )


# --------------------------------------------------------------------------
# Выдачи (SkillGrant)
# --------------------------------------------------------------------------

def _record_grant_event(
    action: str, *, actor, grant: SkillGrant, reason: str = '',
    result: str = '', payload: dict | None = None,
):
    """Записать событие журнала аттестации для действия над выдачей.

    Пишется только когда передан ``actor`` (человек-инициатор): низкоуровневые
    вызовы без актора (фикстуры/сиды, S-35-сервисы, которые пишут своё событие
    сами) поведение не меняют. Журнал append-only — ``attestation_core.record_event``.
    """
    if actor is None:
        return None
    from institute.domain.services import attestation_core as core

    return core.record_event(
        action=action, actor=actor, company_id=core.company_id_for_grant(grant),
        grant=grant, skill_id=grant.skill_id, reason=reason, result=result,
        payload=payload if payload is not None else core.grant_snapshot(grant),
    )


@transaction.atomic
def issue_grant(
    *,
    position: Position,
    skill: Skill,
    granted_by: str,
    owner: str = '',
    status: str = 'pending',
    attested_at=None,
    attested_by: str = '',
    attestation_ref: str = '',
    eval_ref: str = '',
    actor=None,
) -> SkillGrant:
    """Выдать версию скилла должности (pending — допуск закрыт до аттестации).

    ``actor`` (человек-инициатор) → в журнал пишется событие ``grant_issued``
    с актором и компанией должности (PositionEmployment).
    """
    status = str(status)
    if status not in (GrantStatus.PENDING, GrantStatus.ACTIVE):
        raise ValueError('Выдача создаётся только в статусе pending или active.')
    if SkillGrant.objects.filter(position=position, skill=skill).exists():
        raise ValidationError(
            f'Выдача {skill.code} v{skill.version} должности {position.code} уже существует.'
        )
    existing = tuple(
        grant_config(grant)
        for grant in SkillGrant.objects.filter(
            position=position, skill__code=skill.code, status=GrantStatus.ACTIVE,
        ).select_related('skill', 'position')
    )
    grant = SkillGrant(
        position=position,
        skill=skill,
        status=status,
        granted_by=(granted_by or '').strip(),
        owner=(owner or granted_by or '').strip(),
        attested_at=attested_at,
        attested_by=attested_by or '',
        attestation_ref=attestation_ref or '',
        eval_ref=eval_ref or '',
        # S-33: явно выданная действующая выдача — не grandfathering: допуск
        # по-прежнему требует EvalRun PASS на пару «провайдер + модель».
        attestation_status=(
            GrantAttestationStatus.ATTESTED if status == GrantStatus.ACTIVE
            else GrantAttestationStatus.REQUIRED
        ),
    )
    config = GrantConfig(
        position_code=position.code,
        skill_code=skill.code,
        skill_version=skill.version,
        status=status,
        granted_by=grant.granted_by,
        attested_at=attested_at,
        attested_by=grant.attested_by,
        attestation_ref=grant.attestation_ref,
        eval_ref=grant.eval_ref,
    )
    ensure_valid(
        invariants.validate_grant(
            config, skill_config(skill), position_config(position), existing,
        )
    )
    grant.save()
    _record_grant_event(
        'grant_issued', actor=actor, grant=grant, result=str(grant.status),
    )
    return grant


@transaction.atomic
def attest_grant(
    grant: SkillGrant,
    *,
    attested_by: str,
    attestation_ref: str,
    eval_ref: str | None = None,
    attested_at=None,
    actor=None,
    reason: str = '',
) -> SkillGrant:
    """Аттестовать pending-выдачу: active; прежняя active-версия того же кода замещается.

    ``actor`` (человек-инициатор) → в журнал пишутся ``grant_activated`` по
    выданной и ``grant_revoked`` по замещённым выдачам.
    """
    if grant.status != GrantStatus.PENDING:
        raise ValidationError('Аттестовать можно только выдачу в статусе pending.')
    skill = grant.skill
    position = grant.position
    now = attested_at or timezone.now()
    grant.status = GrantStatus.ACTIVE
    grant.attested_at = now
    grant.attested_by = attested_by or ''
    grant.attestation_ref = attestation_ref or ''
    grant.eval_ref = (eval_ref if eval_ref is not None else skill.eval_ref) or ''
    # S-33 (MAJOR-3): новая аттестация выдачи — не grandfathering; baseline
    # (если выдача была grandfathered) сбрасывается, допуск — только по EvalRun.
    grant.attestation_status = GrantAttestationStatus.ATTESTED
    grant.baseline_provider = ''
    grant.baseline_primary_model = ''
    grant.baseline_fallback_model = ''
    others = list(
        SkillGrant.objects.filter(
            position=position, skill__code=skill.code, status=GrantStatus.ACTIVE,
        ).exclude(pk=grant.pk).select_related('skill')
    )
    for other in others:
        other.status = GrantStatus.REVOKED
        other.revoked_at = now
        other.revoked_by = attested_by or ''
        other.revoke_reason = (
            f'Замещена аттестованной версией {skill.code} v{skill.version}.'
        )
        other.save(update_fields=[
            'status', 'revoked_at', 'revoked_by', 'revoke_reason', 'updated_at',
        ])
        _record_grant_event(
            'grant_revoked', actor=actor, grant=other,
            reason=other.revoke_reason, result='revoked',
        )
    config = GrantConfig(
        position_code=position.code,
        skill_code=skill.code,
        skill_version=skill.version,
        status=str(grant.status),
        granted_by=grant.granted_by or '',
        attested_at=grant.attested_at,
        attested_by=grant.attested_by or '',
        attestation_ref=grant.attestation_ref or '',
        eval_ref=grant.eval_ref or '',
    )
    ensure_valid(
        invariants.validate_grant(
            config, skill_config(skill), position_config(position), (),
        )
    )
    grant.save()
    _record_grant_event(
        'grant_activated', actor=actor, grant=grant, reason=reason,
        result='active',
    )
    return grant


@transaction.atomic
def revoke_grant(
    grant: SkillGrant, *, by: str, reason: str = '', actor=None,
) -> SkillGrant:
    """Отозвать pending/active выдачу.

    ``actor`` (человек-инициатор) → в журнал пишется ``grant_revoked``.
    """
    if grant.status not in (GrantStatus.PENDING, GrantStatus.ACTIVE):
        raise ValidationError('Отозвать можно только pending/active выдачу.')
    grant.status = GrantStatus.REVOKED
    grant.revoked_at = timezone.now()
    grant.revoked_by = by or ''
    grant.revoke_reason = reason or ''
    grant.save(update_fields=[
        'status', 'revoked_at', 'revoked_by', 'revoke_reason', 'updated_at',
    ])
    _record_grant_event(
        'grant_revoked', actor=actor, grant=grant, reason=grant.revoke_reason,
        result='revoked',
    )
    return grant


@transaction.atomic
def archive_grant(grant: SkillGrant, *, by: str, reason: str = '') -> SkillGrant:
    """Архивировать выдачу (журнал выдачи сохраняется)."""
    if grant.status == GrantStatus.ARCHIVED:
        raise ValidationError('Выдача уже в архиве.')
    grant.status = GrantStatus.ARCHIVED
    grant.revoked_at = timezone.now()
    grant.revoked_by = by or ''
    grant.revoke_reason = reason or ''
    grant.save(update_fields=[
        'status', 'revoked_at', 'revoked_by', 'revoke_reason', 'updated_at',
    ])
    return grant


# --------------------------------------------------------------------------
# Матрица «должности × инструкции» и проверка конфигурации
# --------------------------------------------------------------------------

def instruction_matrix() -> list[dict]:
    """Матрица «должности × инструкции» из действующих (active) выдач.

    Не хранится вручную: строки — должности с активными выдачами, ячейки —
    ``{код скилла: {'version': N, 'status': 'active'}}``. Выдачи без
    аттестации (pending) в матрицу допусков не входят — ``pending_grants()``.
    """
    rows: dict[str, dict] = {}
    grants = (
        SkillGrant.objects.filter(status=GrantStatus.ACTIVE)
        .select_related('position', 'skill')
        .order_by('position__code', 'skill__code', 'skill__version')
    )
    for grant in grants:
        row = rows.setdefault(
            grant.position.code,
            {
                'position': grant.position.code,
                'title': grant.position.title,
                'skills': {},
            },
        )
        row['skills'][grant.skill.code] = {
            'version': grant.skill.version,
            'status': str(grant.status),
        }
    return list(rows.values())


def pending_grants() -> list[dict]:
    """Выдачи без аттестации (допуск закрыт) — для панели/валидатора."""
    return [
        {
            'position': grant.position.code,
            'skill': grant.skill.code,
            'version': grant.skill.version,
            'status': str(grant.status),
        }
        for grant in SkillGrant.objects.filter(status=GrantStatus.PENDING)
        .select_related('position', 'skill')
        .order_by('position__code', 'skill__code', 'skill__version')
    ]


def validate_institute() -> list[invariants.Violation]:
    """Проверить всю конфигурацию института (должности × скиллы × выдачи)."""
    positions = [position_config(p) for p in Position.objects.all()]
    skills = [
        skill_config(skill)
        for skill in Skill.objects.prefetch_related('steps').all()
    ]
    grants = [
        grant_config(grant)
        for grant in SkillGrant.objects.select_related('skill', 'position').all()
    ]
    return invariants.validate_configuration(
        positions=positions, skills=skills, grants=grants,
    )
