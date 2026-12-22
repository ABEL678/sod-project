"""Сервис контракта находки и задачи сверки (S-12, FR-3/FR-5, И1–И4).

Хуки валидатора:
- ``create_review_task`` — перед постановкой задачи (И1, И4, И6–И8):
  действующая (active) выдача точной версии скилла должности, модель из
  карточки должности, инструменты выданы и заявлены, лимиты не превышены;
- ``save_finding`` — перед сохранением находки (И1–И4): агентское действие
  ``create_finding`` разрешено (И1), кандидат статуса вычисляется правилами
  abstention (FR-5), ссылки на сборщика/верификатора разрешаются в реестре
  и указывают на утверждённые версии скиллов (И4).

Сервис не вызывает LLM/MCP, не пишет в ``Issue``/``Document`` и не меняет
статусы замечаний: ``Issue`` у находки — только ссылка на источник.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from institute.domain import findings as finding_rules
from institute.domain import invariants
from institute.domain.findings import FindingDraft, parse_skill_ref
from institute.domain.invariants import TaskSubmission, Violation, ensure_valid
from institute.domain.models import (
    Finding,
    GrantStatus,
    Position,
    ReviewTask,
    ReviewTaskStatus,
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


class FindingReferenceError(ValidationError):
    """Ссылка находки на реестр (должность/скилл/шаг) не разрешается."""


@dataclass(frozen=True)
class _ExecutionRef:
    position: Position | None
    skill: Skill | None
    step: SkillStep | None


_SIDE_LABELS = {'collector': 'сборщик', 'verifier': 'верификатор'}


def _resolve_execution(
    position_code: str,
    skill_ref: str,
    step_id: str,
    *,
    side: str,
) -> _ExecutionRef:
    label = _SIDE_LABELS.get(side, side)
    position = None
    skill = None
    step = None
    position_code = (position_code or '').strip()
    skill_ref = (skill_ref or '').strip()
    step_id = (step_id or '').strip()
    if position_code:
        position = Position.objects.filter(code=position_code).first()
        if position is None:
            raise FindingReferenceError(
                f'{label}: должность {position_code!r} не найдена в реестре.'
            )
    if skill_ref:
        try:
            code, version = parse_skill_ref(skill_ref)
        except ValueError as exc:
            raise FindingReferenceError(f'{label}: {exc}') from exc
        skill = Skill.objects.filter(code=code, version=version).first()
        if skill is None:
            raise FindingReferenceError(
                f'{label}: версия скилла {skill_ref!r} не найдена в реестре.'
            )
    if step_id:
        if skill is None:
            raise FindingReferenceError(
                f'{label}: шаг {step_id!r} указан без версии скилла.'
            )
        step = SkillStep.objects.filter(skill=skill, step_id=step_id).first()
        if step is None:
            raise FindingReferenceError(
                f'{label}: шаг {step_id!r} не найден в скилле {skill_ref!r}.'
            )
    return _ExecutionRef(position=position, skill=skill, step=step)


@transaction.atomic
def create_review_task(
    *,
    position: Position,
    document,
    version,
    skill: Skill,
    issue=None,
    tools=(),
    estimated_cost=Decimal('0'),
    estimated_duration_seconds: int = 0,
    running_tasks: int | None = None,
    max_attempts: int = 3,
) -> ReviewTask:
    """Поставить задачу сверки (S-12: контракт; диспетчер — S-14).

    Задача создаётся только при действующей выдаче точной версии скилла
    должности и в пределах лимитов должности (И6–И8); лимиты копируются в
    задачу на момент постановки (снимки ``cost_limit``/``time_limit_seconds``),
    оценки ``estimated_cost``/``estimated_duration_seconds`` сохраняются в
    задаче и повторно проверяются на старте (``validate_review_task``). ``0``
    в оценке — «неизвестна/не задана»: лимиты всё равно проверяются.

    И8/параллелизм: строка должности блокируется ``SELECT ... FOR UPDATE``
    до подсчёта queued/running-задач, поэтому параллельные постановки для
    одной должности сериализуются и не превышают ``parallel_tasks``.
    ``running_tasks``, переданный явно, используется как есть (для тестов и
    внешнего диспетчера).
    """
    if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or max_attempts < 1:
        raise ValidationError('Лимит попыток должен быть целым числом >= 1.')
    if version.document_id != document.pk:
        raise ValidationError('Версия документа не принадлежит указанному документу.')
    if issue is not None and issue.document_id != document.pk:
        raise ValidationError('Замечание не принадлежит указанному документу.')
    # И8: блокируем должность до подсчёта, чтобы count+create не гонялись.
    locked_position = Position.objects.select_for_update().get(pk=position.pk)
    if running_tasks is None:
        running_tasks = ReviewTask.objects.filter(
            position=locked_position,
            status__in=[ReviewTaskStatus.QUEUED, ReviewTaskStatus.RUNNING],
        ).count()
    grant = (
        SkillGrant.objects.filter(
            position=locked_position, skill=skill, status=GrantStatus.ACTIVE,
        )
        .select_related('skill', 'position')
        .first()
    )
    submission = TaskSubmission(
        position=position_config(locked_position),
        skill=skill_config(skill),
        grant=grant_config(grant) if grant is not None else None,
        model=locked_position.primary_model,
        tools=tuple(tools or ()),
        estimated_cost=estimated_cost,
        estimated_duration_seconds=estimated_duration_seconds,
        running_tasks=running_tasks,
    )
    ensure_valid(invariants.validate_task_submission(submission))
    return ReviewTask.objects.create(
        position=locked_position,
        issue=issue,
        document=document,
        version=version,
        skill=skill,
        status=ReviewTaskStatus.QUEUED,
        attempts=0,
        max_attempts=max_attempts,
        cost_limit=locked_position.task_cost_limit,
        time_limit_seconds=locked_position.task_time_limit_seconds,
        estimated_cost=estimated_cost,
        estimated_duration_seconds=estimated_duration_seconds,
    )


def _task_link_violations(task, collector, verifier, draft) -> list[Violation]:
    """Соответствие находки своей задаче и выдачам (m5): task/issue/refs/grants."""
    violations: list[Violation] = []
    if task.status not in (ReviewTaskStatus.QUEUED, ReviewTaskStatus.RUNNING):
        violations.append(Violation(
            'finding_task_not_open', 'CONFIG',
            f'Задача #{task.pk} в статусе {task.status!r}: находку можно '
            'сохранить только по открытой задаче (queued/running).',
            'task',
        ))
    if task.version_id and task.document_id and task.version.document_id != task.document_id:
        violations.append(Violation(
            'finding_task_document_mismatch', 'CONFIG',
            'Версия документа в задаче не принадлежит документу задачи.', 'task',
        ))
    if task.issue_id and task.document_id and task.issue.document_id != task.document_id:
        violations.append(Violation(
            'finding_task_document_mismatch', 'CONFIG',
            'Замечание задачи не принадлежит документу задачи.', 'task',
        ))

    task_position = task.position
    task_skill = task.skill
    if collector.position is not None:
        if task_position is None or collector.position.pk != task_position.pk:
            violations.append(Violation(
                'finding_task_position_mismatch', 'I4',
                'Должность сборщика не совпадает с должностью задачи (И4).',
                'collector_position',
            ))
    collector_model = (draft.collector_model or '').strip()
    if collector_model and task_position is not None:
        routes = {
            (task_position.primary_model or '').strip(),
            (task_position.fallback_model or '').strip(),
        } - {''}
        if collector_model not in routes:
            violations.append(Violation(
                'collector_model_not_in_position_routes', 'I4',
                f'Модель сборщика {collector_model!r} не назначена в карточке '
                'должности задачи (основная/резерв) (И4).',
                'collector_model',
            ))
    if collector.skill is not None:
        if task_skill is None or collector.skill.pk != task_skill.pk:
            violations.append(Violation(
                'finding_task_skill_mismatch', 'I4',
                'Версия скилла сборщика не совпадает с версией скилла задачи (И4).',
                'collector_skill',
            ))
        if task.position_id and not SkillGrant.objects.filter(
            position_id=task.position_id,
            skill_id=collector.skill.pk,
            status=GrantStatus.ACTIVE,
        ).exists():
            violations.append(Violation(
                'collector_skill_not_granted', 'I6',
                'У должности задачи нет действующей (active) выдачи скилла '
                'сборщика (И6).',
                'collector_skill',
            ))
    if (
        verifier.position is not None
        and verifier.skill is not None
        and not SkillGrant.objects.filter(
            position=verifier.position,
            skill=verifier.skill,
            status=GrantStatus.ACTIVE,
        ).exists()
    ):
        violations.append(Violation(
            'verifier_skill_not_granted', 'I6',
            'У должности верификатора нет действующей (active) выдачи его '
            'версии скилла (И6).',
            'verifier_skill',
        ))
    return violations


@transaction.atomic
def save_finding(*, task: ReviewTask, draft: FindingDraft) -> Finding:
    """Сохранить находку-кандидата (агентский путь; Issue не меняется, И1)."""
    ensure_valid(invariants.validate_agent_action('create_finding'))
    candidate_status = finding_rules.reconcile_candidate(draft)
    ensure_valid(invariants.validate_finding(draft, candidate_status))

    collector = _resolve_execution(
        draft.collector_position, draft.collector_skill, draft.collector_step,
        side='collector',
    )
    verifier = _resolve_execution(
        draft.verifier_position, draft.verifier_skill, draft.verifier_step,
        side='verifier',
    )
    violations: list[Violation] = []
    for field_name, resolved in (
        ('collector_skill', collector), ('verifier_skill', verifier),
    ):
        skill = resolved.skill
        if skill is not None and skill.status != SkillStatus.APPROVED:
            violations.append(Violation(
                'skill_not_approved', 'I4',
                f'Ссылка на неутверждённую версию скилла: '
                f'{skill.code} v{skill.version} (И4).',
                field_name,
            ))
    violations.extend(_task_link_violations(task, collector, verifier, draft))
    ensure_valid(violations)

    citation = draft.citation
    fragment_hash = (citation.fragment_hash or '').strip()
    return Finding.objects.create(
        task=task,
        issue=task.issue,
        candidate_status=candidate_status,
        collector_status=(draft.collector_status or '').strip(),
        verifier_status=(draft.verifier_status or '').strip(),
        quote=citation.quote or '',
        norm_document=(citation.norm_document or '').strip(),
        norm_clause=(citation.norm_clause or '').strip(),
        norm_revision=(citation.norm_revision or '').strip(),
        page_number=citation.page_number,
        section=(citation.section or '').strip(),
        fragment_hash=fragment_hash.lower() if fragment_hash else '',
        ocr_confidence=citation.ocr_confidence,
        conflicts=list(draft.conflicts or ()),
        collector_position=collector.position,
        collector_model=(draft.collector_model or '').strip(),
        collector_skill=collector.skill,
        collector_step=collector.step,
        verifier_position=verifier.position,
        verifier_model=(draft.verifier_model or '').strip(),
        verifier_skill=verifier.skill,
        verifier_step=verifier.step,
        verifier_instruction_ref=(draft.verifier_instruction_ref or '').strip(),
        collector_correlation_id=(draft.collector_correlation_id or '').strip()[:64],
        verifier_correlation_id=(draft.verifier_correlation_id or '').strip()[:64],
        abstention_reason=(draft.abstention_reason or '').strip()[:255],
    )
