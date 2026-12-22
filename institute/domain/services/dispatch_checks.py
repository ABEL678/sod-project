"""Проверки комплектности и порт исполнителя для диспетчера ReviewTask (S-14).

Вынесено из ``dispatcher.py`` (лимит 800 строк на файл). Здесь:
- каноническое множество открытых замечаний и проверка комплектности пары
  «документ + его открытое замечание» (только чтение, без записи в Issue);
- хук S-13 ``validate_review_task`` — актуальный снимок конфигурации из БД
  и ``invariants.validate_task_submission``;
- порт исполнителя шага (заглушка S-14 / ``INSTITUTE_REVIEW_EXECUTOR``) и
  чтение настроек аренды/лимита попыток.

Импорт ``issues.*``/``storage.*`` запрещён архитектурным барьером И1:
только строковые FK и чтение через связи.
"""

from __future__ import annotations

import os
import socket
import uuid

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.utils.module_loading import import_string

from institute.domain import invariants
from institute.domain.invariants import TaskSubmission, Violation
from institute.domain.models import (
    GrantStatus,
    Position,
    ReviewTask,
    ReviewTaskStatus,
    Skill,
    SkillGrant,
)
from institute.domain.services.snapshots import (
    grant_config,
    position_config,
    skill_config,
)

#: Каноническое множество открытых замечаний — то же, что
#: ``storage.domain.outcomes.ACTIVE_ISSUE_STATUSES`` и
#: ``issues.services.ACTIVE_ISSUE_STATUSES``. Локальная константа: импорт
#: ``issues.*``/``storage.*`` в ``institute`` запрещён архитектурным
#: барьером И1 (только строковые FK и чтение через связи).
OPEN_ISSUE_STATUSES = ('NEW', 'IN_PROGRESS', 'REJECTED', 'DISCUSSION')

DEFAULT_LEASE_SECONDS = 900
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_PLACEHOLDER_EXECUTOR = (
    'institute.domain.services.dispatch_checks.placeholder_executor'
)


# --------------------------------------------------------------------------
# Исполнитель (порт S-31a) и настройки
# --------------------------------------------------------------------------

def placeholder_executor(task) -> None:
    """Заглушка исполнителя S-14: шаг скилла не исполняется (это S-31a).

    Успешный возврат переводит задачу в ``done`` — это значит «диспетчер
    завершил попытку», а не «находки собраны». Реальный исполнитель
    подключается настройкой ``INSTITUTE_REVIEW_EXECUTOR``.
    """
    return None


COORDINATOR_EXECUTOR_PATH = 'institute.domain.services.coordinator.coordinator_executor'


def get_executor():
    """Исполнитель шага: ``INSTITUTE_REVIEW_EXECUTOR``, координатор S-31a или заглушка S-14.

    Явный ``INSTITUTE_REVIEW_EXECUTOR`` имеет приоритет. Если он пуст, а
    ``INSTITUTE_COORDINATOR_ENABLED=True`` — возвращается executor
    координатора (``coordinator_executor``); по умолчанию (флаг False) —
    прежняя заглушка S-14 (существующие тесты не меняются).
    """
    raw = getattr(settings, 'INSTITUTE_REVIEW_EXECUTOR', '')
    if isinstance(raw, str) and not raw.strip() and bool(getattr(settings, 'INSTITUTE_COORDINATOR_ENABLED', False)):
        raw = COORDINATOR_EXECUTOR_PATH
    path = (raw.strip() or DEFAULT_PLACEHOLDER_EXECUTOR) if isinstance(raw, str) else raw
    if not isinstance(path, str) or not path:
        raise ImproperlyConfigured(
            'INSTITUTE_REVIEW_EXECUTOR должен быть dotted path к callable.'
        )
    try:
        executor = import_string(path)
    except ImportError as exc:
        raise ImproperlyConfigured(
            f'INSTITUTE_REVIEW_EXECUTOR={path!r}: модуль/атрибут не найден.'
        ) from exc
    if not callable(executor):
        raise ImproperlyConfigured(
            f'INSTITUTE_REVIEW_EXECUTOR={path!r} не является callable.'
        )
    return executor


def _lease_seconds(value=None) -> int:
    if value is None:
        value = getattr(settings, 'INSTITUTE_REVIEW_LEASE_SECONDS', DEFAULT_LEASE_SECONDS)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValidationError('Аренда задачи (lease) должна быть целым числом секунд >= 1.')
    return value


def _default_max_attempts(value=None) -> int:
    if value is None:
        value = getattr(settings, 'INSTITUTE_REVIEW_MAX_ATTEMPTS', DEFAULT_MAX_ATTEMPTS)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValidationError('Лимит попыток (max_attempts) должен быть целым числом >= 1.')
    return value


def _new_worker_id() -> str:
    return f'{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}'[:128]


def _declared_tools(skill) -> tuple[str, ...]:
    """Инструменты задачи — объединение инструментов шагов версии скилла."""
    if skill is None or not skill.pk:
        return ()
    return tuple(sorted({
        (tool or '').strip()
        for step in skill.steps.all()
        for tool in (step.tools or [])
        if (tool or '').strip()
    }))


def _format_violations(violations) -> str:
    return '; '.join(
        f'[{violation.invariant}] {violation.code}: {violation.message}'
        for violation in violations
    )


def _fresh(model_object):
    """Перечитать объект из БД по pk (только чтение; без импорта models)."""
    if model_object is None or not getattr(model_object, 'pk', None):
        return model_object
    return model_object.__class__._base_manager.filter(pk=model_object.pk).first()


# --------------------------------------------------------------------------
# Комплектность и валидатор S-13
# --------------------------------------------------------------------------

def dispatch_target_violations(position, skill) -> list[Violation]:
    """Должность/скилл для постановки: None или несохранённые — машинный код."""
    violations: list[Violation] = []
    if position is None:
        violations.append(Violation(
            'position_missing', 'COMPLETENESS',
            'Должность-исполнитель не указана.', 'position',
        ))
    elif not getattr(position, 'pk', None):
        violations.append(Violation(
            'unsaved', 'COMPLETENESS',
            'Должность-исполнитель не сохранена (нет pk).', 'position',
        ))
    if skill is None:
        violations.append(Violation(
            'skill_missing', 'COMPLETENESS',
            'Версия скилла не указана.', 'skill',
        ))
    elif not getattr(skill, 'pk', None):
        violations.append(Violation(
            'unsaved', 'COMPLETENESS',
            'Версия скилла не сохранена (нет pk).', 'skill',
        ))
    return violations


def collect_completeness_violations(*, document, version, issue) -> list[Violation]:
    """Комплектность пары «документ + его открытое замечание» (S-14).

    Только чтение. Проверяет: документ/проект не удалены, версия
    принадлежит документу и не пуста, замечание открыто (каноническое
    множество ``OPEN_ISSUE_STATUSES``), принадлежит тому же документу,
    проекту и Company, а его версия (если указана) — тому же документу.
    Статус замечания и состояние документа не меняются. Объекты
    перечитываются из БД по pk — проверяется фактическое состояние, а не
    кэш переданных вызывающим объектов.
    """
    violations: list[Violation] = []

    def add(code: str, message: str, field: str = '') -> None:
        violations.append(Violation(code, 'COMPLETENESS', message, field))

    document = _fresh(document)
    version = _fresh(version)
    issue = _fresh(issue)
    if document is None or not document.pk:
        add('document_missing', 'Документ не указан или не сохранён.', 'document')
        return violations
    if document.is_deleted:
        add('document_deleted', f'Документ #{document.pk} удалён — задача не создаётся.', 'document')
    project = document.project if document.project_id else None
    if project is None:
        add('project_missing', 'У документа не найден проект.', 'document')
    elif project.is_deleted:
        add('project_deleted', f'Проект #{project.pk} удалён — задача не создаётся.', 'document')
    if version is None or not version.pk:
        add('version_missing', 'Версия документа не указана или не сохранена.', 'version')
    elif version.document_id != document.pk:
        add('version_document_mismatch', 'Версия не принадлежит указанному документу.', 'version')
    elif not (version.file.name or '').strip():
        add('version_empty', 'У версии документа нет файла (пустая версия).', 'version')
    if issue is None or not issue.pk:
        add(
            'issue_missing',
            'Замечание-источник не указано или не сохранено: нужна пара '
            '«документ + его открытое замечание».',
            'issue',
        )
        return violations
    if issue.document_id != document.pk:
        add('issue_document_mismatch', 'Замечание не принадлежит указанному документу.', 'issue')
    if issue.status not in OPEN_ISSUE_STATUSES:
        add(
            'issue_not_open',
            f'Замечание #{issue.pk} в статусе {issue.status!r} не открыто — задача не создаётся.',
            'issue',
        )
    if issue.version_id:
        issue_version = issue.version
        if issue_version is None:
            add('issue_version_missing', 'Версия замечания недоступна.', 'issue')
        elif issue_version.document_id != document.pk:
            add(
                'issue_version_document_mismatch',
                'Версия замечания принадлежит другому документу.',
                'issue',
            )
    if issue.document_id and project is not None:
        issue_document = issue.document
        if issue_document.project_id != document.project_id:
            add('issue_project_mismatch', 'Замечание относится к другому проекту.', 'issue')
        if (
            issue_document.project.company_id is not None
            and issue_document.project.company_id != project.company_id
        ):
            add('issue_company_mismatch', 'Замечание относится к другой компании.', 'issue')
    return violations


def validate_review_task(
    task: ReviewTask,
    *,
    running_tasks: int | None = None,
    lock_position: bool = False,
    exclude_self: bool = True,
) -> list[Violation]:
    """Хук S-13 перед стартом задачи: конфигурация + И1, И4, И6–И8.

    Собирает актуальный ``TaskSubmission`` из БД (должность, версия скилла,
    действующая выдача, инструменты шагов, актуальные лимиты, сохранённые
    оценки ``task.estimated_cost``/``task.estimated_duration_seconds``) и
    вызывает ``invariants.validate_task_submission``. Оценка ``0`` —
    «неизвестна/не задана»: она не обходит проверку лимитов (наличие и
    положительность лимитов проверяются всегда), но ветки превышения
    срабатывают только для положительной оценки. Дополнительно снимки
    ``task.cost_limit``/``task.time_limit_seconds`` сверяются с текущими
    лимитами должности: снижение лимита ниже снимка — ``cost_limit_exceeded``
    / ``time_limit_exceeded``. ``running_tasks`` по умолчанию — число прочих
    queued/running задач должности (задача сама готовится стать running).
    """
    violations = list(invariants.validate_agent_action('create_review_task'))
    if not task.position_id:
        violations.append(Violation(
            'task_position_missing', 'CONFIG',
            'У задачи не указана должность-исполнитель.', 'position',
        ))
    if not task.skill_id:
        violations.append(Violation(
            'task_skill_missing', 'CONFIG',
            'У задачи не указана версия скилла.', 'skill',
        ))
    if not task.position_id or not task.skill_id:
        return violations
    position_qs = Position.objects.all()
    if lock_position:
        position_qs = position_qs.select_for_update()
    position = position_qs.filter(pk=task.position_id).first()
    if position is None:
        violations.append(Violation(
            'task_position_missing', 'CONFIG',
            f'Должность #{task.position_id} не найдена.', 'position',
        ))
        return violations
    skill = Skill.objects.filter(pk=task.skill_id).first()
    if skill is None:
        violations.append(Violation(
            'task_skill_missing', 'CONFIG',
            f'Версия скилла #{task.skill_id} не найдена.', 'skill',
        ))
        return violations
    grant = (
        SkillGrant.objects.filter(
            position=position, skill=skill, status=GrantStatus.ACTIVE,
        )
        .select_related('skill', 'position')
        .first()
    )
    if running_tasks is None:
        active = ReviewTask.objects.filter(
            position=position,
            status__in=[ReviewTaskStatus.QUEUED, ReviewTaskStatus.RUNNING],
        )
        if exclude_self and task.pk:
            active = active.exclude(pk=task.pk)
        running_tasks = active.count()
    submission = TaskSubmission(
        position=position_config(position),
        skill=skill_config(skill),
        grant=grant_config(grant) if grant is not None else None,
        model=position.primary_model,
        tools=_declared_tools(skill),
        estimated_cost=task.estimated_cost,
        estimated_duration_seconds=task.estimated_duration_seconds,
        running_tasks=running_tasks,
    )
    violations.extend(invariants.validate_task_submission(submission))
    violations.extend(_snapshot_limit_violations(task, position, violations))
    return violations


def _snapshot_limit_violations(task, position, existing) -> list[Violation]:
    """И8 на старте: оценка и снимок лимита задачи против лимитов должности.

    ``validate_task_submission`` уже сравнил оценку с текущими лимитами
    должности. Здесь — снимок ``task.cost_limit``/``task.time_limit_seconds``:
    оценка выше снимка либо должность урезана ниже снимка → нарушение
    (код уже выставленного нарушения не дублируется).
    """
    codes = {violation.code for violation in existing}
    violations: list[Violation] = []
    snapshot_cost = task.cost_limit
    current_cost = position.task_cost_limit
    estimate_cost = task.estimated_cost
    if 'cost_limit_exceeded' not in codes and snapshot_cost is not None and snapshot_cost > 0:
        if estimate_cost is not None and estimate_cost > snapshot_cost:
            violations.append(Violation(
                'cost_limit_exceeded', 'I8',
                f'Оценка стоимости задачи {estimate_cost} превышает снимок '
                f'лимита {snapshot_cost} (И8).',
                'estimated_cost',
            ))
        elif current_cost is not None and 0 < current_cost < snapshot_cost:
            violations.append(Violation(
                'cost_limit_exceeded', 'I8',
                f'Лимит стоимости должности снижен с {snapshot_cost} (снимок '
                f'задачи) до {current_cost} — задача превышает действующий лимит (И8).',
                'task_cost_limit',
            ))
    snapshot_time = task.time_limit_seconds
    current_time = position.task_time_limit_seconds
    estimate_time = task.estimated_duration_seconds
    if 'time_limit_exceeded' not in codes and snapshot_time is not None:
        if estimate_time is not None and estimate_time > snapshot_time:
            violations.append(Violation(
                'time_limit_exceeded', 'I8',
                f'Оценка длительности задачи {estimate_time} с превышает снимок '
                f'лимита {snapshot_time} с (И8).',
                'estimated_duration_seconds',
            ))
        elif (
            isinstance(current_time, int) and not isinstance(current_time, bool)
            and 0 < current_time < snapshot_time
        ):
            violations.append(Violation(
                'time_limit_exceeded', 'I8',
                f'Лимит длительности должности снижен с {snapshot_time} с (снимок '
                f'задачи) до {current_time} с — задача превышает действующий лимит (И8).',
                'task_time_limit_seconds',
            ))
    return violations
