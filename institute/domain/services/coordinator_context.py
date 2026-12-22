"""Контекст шага скилла для координатора (S-31a): только выдача и разрешённые входы.

Вынесено из coordinator.py (лимит 800 строк). Неизвестный/невыданный шаг,
отозванная выдача, неутверждённая версия — deny (CoordinatorDenied).
"""

from __future__ import annotations

from institute.domain import invariants
from institute.domain.coordinator_models import SkillRun, SkillRunStep
from institute.domain.models import (
    GrantStatus,
    Position,
    ReviewTask,
    Skill,
    SkillGrant,
    SkillStatus,
    SkillStep,
)
from institute.domain.services.snapshots import position_config


class CoordinatorDenied(Exception):
    """Отказ координатора: шаг/скилл/выдача/контекст не разрешены (deny)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message



# --------------------------------------------------------------------------
# Контекст шага: только из выданной версии скилла и разрешённых входов
# --------------------------------------------------------------------------

def _declared_input_names(skill: Skill) -> set[str]:
    names: set[str] = set()
    for entry in skill.inputs or []:
        if isinstance(entry, str) and entry.strip():
            names.add(entry.strip())
        elif isinstance(entry, dict):
            name = entry.get('name') or entry.get('code') or entry.get('key')
            if isinstance(name, str) and name.strip():
                names.add(name.strip())
    return names


def _allowed_inputs(skill: Skill, task: ReviewTask) -> dict:
    bindings = {
        'task_id': task.pk,
        'document_id': task.document_id,
        'version_id': task.version_id,
    }
    if task.issue_id:
        bindings['issue_id'] = task.issue_id
    declared = _declared_input_names(skill)
    return {name: value for name, value in bindings.items() if name in declared}


def _fresh_execution_state(run: SkillRun) -> tuple[SkillRun, SkillGrant, Skill, SkillStep]:
    """Перечитать из БД прогон, выдачу, версию скилла и шаг; deny при нарушении."""
    run = SkillRun.objects.select_related('task').filter(pk=run.pk).first()
    if run is None:
        raise CoordinatorDenied('run_missing', 'Прогон не найден.')
    grant = (
        SkillGrant.objects.select_related('skill', 'position')
        .filter(pk=run.grant_id).first()
    )
    if grant is None or grant.status != GrantStatus.ACTIVE:
        raise CoordinatorDenied(
            'grant_not_active',
            f'Выдача #{run.grant_id} не действует (статус {getattr(grant, "status", "нет")!r}) — исполнение запрещено (И6).',
        )
    skill = Skill.objects.filter(pk=run.skill_id).first()
    if skill is None or skill.status != SkillStatus.APPROVED:
        raise CoordinatorDenied(
            'skill_not_approved',
            f'Версия скилла #{run.skill_id} не утверждена — исполнение запрещено (И6).',
        )
    if grant.skill_id != skill.pk or grant.skill.code != skill.code or grant.skill.version != skill.version:
        raise CoordinatorDenied('grant_skill_mismatch', 'Выдача относится к другой версии скилла (И6).')
    if grant.position_id != run.position_id:
        raise CoordinatorDenied('grant_position_mismatch', 'Выдача принадлежит другой должности (И6).')
    position = Position.objects.filter(pk=run.position_id).first()
    if position is None or position.status != 'active':
        raise CoordinatorDenied('position_not_active', 'Должность не активна — исполнение запрещено.')
    task = run.task
    if task.skill_id != skill.pk or task.position_id != position.pk:
        raise CoordinatorDenied('task_grant_mismatch', 'Задача не соответствует выданной версии скилла/должности.')
    return run, grant, skill, position


def build_step_context(run: SkillRun, step_id: str) -> dict:
    """Собрать контекст шага только из выдачи и разрешённых входов.

    Неизвестный/невыданный шаг (нет в утверждённой версии скилла или в
    снимке шагов прогона), отозванная выдача, неутверждённая версия —
    ``CoordinatorDenied``. Произвольные ключи контекста не принимаются.
    """
    run, grant, skill, position = _fresh_execution_state(run)
    step_id = (step_id or '').strip()
    if not step_id:
        raise CoordinatorDenied('step_missing', 'Не указан шаг скилла.')
    step = SkillStep.objects.filter(skill=skill, step_id=step_id).first()
    if step is None:
        raise CoordinatorDenied(
            'unknown_step',
            f'Шаг {step_id!r} не входит в выданную версию скилла {skill.code} v{skill.version} — deny.',
        )
    run_step = SkillRunStep.objects.filter(run=run, step_id=step_id).first()
    if run_step is None or run_step.skill_step_id != step.pk:
        raise CoordinatorDenied('step_not_in_run', f'Шаг {step_id!r} не входит в снимок шагов прогона — deny.')
    # Инструменты шага — только явно выданные должности (И7); по умолчанию deny.
    position_snapshot = position_config(position)
    for tool in step.tools or ():
        tool_violations = invariants.validate_tool_call(
            invariants.ToolCall(tool=tool), position_snapshot,
        )
        if tool_violations:
            raise CoordinatorDenied(
                'tool_not_granted',
                f'Инструмент {tool!r} шага {step_id!r} не выдан должности {position.code!r} — deny (И7).',
            )
    task = run.task
    inputs = _allowed_inputs(skill, task)
    return {
        'correlation_id': run.correlation_id,
        'run_id': run.pk,
        'task_id': task.pk,
        'position_code': position.code,
        'model': (position.primary_model or '').strip(),
        'skill': {'code': skill.code, 'version': skill.version},
        'step': {
            'step_id': step.step_id,
            'kind': step.kind,
            'action': step.action or '',
            'prompt_ref': step.prompt_ref or '',
            'description': step.description or '',
            'requires_citations': bool(step.requires_citations),
            'tools': tuple(step.tools or ()),
        },
        'inputs': inputs,
    }
