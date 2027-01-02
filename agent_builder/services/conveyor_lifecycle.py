"""Жизненный цикл пакета конвейера ИИ-задач (задача 0 аудита Шага 4).

Механический перенос из ``services/conveyor.py`` без изменения логики:
стоп-кран (``stop_batch``), пауза/резюм (``pause_batch``/``resume_batch``),
отчёт диспетчера (``store_batch_report``), уведомления об эскалации
(``_escalation_recipients``/``_notify_escalation``) и помощник сверки
``_sync_task_if_terminable``. Публичный фасад — ``services/conveyor.py``:
все существующие импорты ``agent_builder.services.conveyor`` продолжают
работать без правок.
"""

from __future__ import annotations

import logging

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from agent_builder.domain.conveyor import (
    reporting,
    states,
)
from agent_builder.models import (
    AgentTask,
    AgentTaskBatch,
    AgentTaskEvent,
)
from storage.domain.models import (
    DocumentVersion,
    SectionAssignment,
)

from .conveyor import (
    ACTIVE_RUN_STATUSES,
    DISPATCH_MODES,
    SYNC_TASK_STATUSES,
    TERMINAL_BATCH_STATUSES,
    _enqueue_dispatch_tick,
    _sync_one_task,
    sync_batch_tasks,
)
from .errors import InvalidRunStateError, RunServiceError
from .runs import cancel_run

__all__ = [
    'stop_batch',
    'pause_batch',
    'resume_batch',
    'store_batch_report',
]

logger = logging.getLogger(__name__)


def _escalation_recipients(task):
    """Получатели уведомления об эскалации (без дублей по ``user.pk``).

    Базовый получатель — ГИП проекта (или автор пакета ``created_by``, если
    ГИП не назначен). Дополнительно — руководитель группы раздела задачи
    (``SectionAssignment``): для якоря-раздела это ``batch.section``, для
    комплекта/цикла — раздел документа из
    ``task.input_ref['document_version_id']`` (только в пределах проекта).
    """
    batch = task.batch
    project = batch.project
    recipients = []
    seen = set()

    def add(user):
        if user is None or user.pk in seen:
            return
        seen.add(user.pk)
        recipients.append(user)

    add(project.gip or batch.created_by)
    section_ids = set()
    if batch.section_id:
        section_ids.add(batch.section_id)
    input_ref = task.input_ref if isinstance(task.input_ref, dict) else {}
    version_id = input_ref.get('document_version_id')
    if version_id is not None:
        section_ids.update(
            DocumentVersion.objects.filter(
                pk=version_id, document__project_id=project.pk,
            ).values_list('document__section_id', flat=True)
        )
    if section_ids:
        assignments = (
            SectionAssignment.objects.filter(
                project=project, section_id__in=section_ids,
            )
            .select_related('user')
            .order_by('pk')
        )
        for assignment in assignments:
            add(assignment.user)
    return recipients


def _notify_escalation(task, run):
    """Уведомления колокольчика об эскалации (задача ждёт решения человека).

    Использует существующий серверный API уведомлений
    ``issues.notify.create_notification`` (Волна 3, модель
    ``issues.Notification``); новый канал не заводится. Получатели (без
    дублей — ГИП может быть и руководителем раздела): ГИП проекта (или
    автор пакета, если ГИП не назначен) и руководитель группы раздела
    задачи (``SectionAssignment``). Ошибка уведомления не ломает сверку.
    """
    try:
        from issues.notify import create_notification

        batch = task.batch
        project = batch.project
        recipients = _escalation_recipients(task)
        if not recipients:
            return
        url = ''
        if run is not None:
            url = reverse('agent_builder:run-detail', args=[run.pk])
        run_label = f' #{run.pk}' if run is not None else ''
        message = (
            f'Задача конвейера «{task.title[:120]}» ждёт решения человека '
            f'(запуск{run_label}).'
        )
        for recipient in recipients:
            try:
                create_notification(
                    recipient=recipient,
                    actor=None,
                    verb='status_changed',
                    project=project,
                    message=message,
                    url=url,
                )
            except Exception as exc:  # уведомления не роняют основной сценарий
                logger.warning(
                    'конвейер: не удалось создать уведомление об эскалации '
                    'задачи %s для пользователя %s: %s',
                    getattr(task, 'pk', None),
                    getattr(recipient, 'pk', None), exc,
                )
    except Exception as exc:  # уведомления не роняют основной сценарий
        logger.warning(
            'конвейер: не удалось создать уведомление об эскалации задачи %s: %s',
            getattr(task, 'pk', None), exc,
        )


def _sync_task_if_terminable(task):
    """Сверить одну задачу, если её статус допускает сверку с запуском."""
    if task.status in SYNC_TASK_STATUSES:
        _sync_one_task(task)


def stop_batch(batch, user):
    """Идемпотентный стоп-кран пакета (шаг 4.1).

    Терминальный пакет (``cancelled``/``completed``) → no-op без событий.
    ``draft`` → сразу ``draft → cancelled`` (запусков нет), событие
    ``stopped``, ``stopped_by``/``stopped_at``. ``running``/``paused`` → под
    блокировкой пакета: ``→ stopping``, свежая сверка (доехавшие сами задачи
    сохраняют свой итог), затем по перечитанным заново задачам: активный
    запуск гасится существующим ``cancel_run`` (гонка ``run_terminal`` —
    сначала сверка задачи), задача → ``cancelled`` + событие ``cancelled``;
    затем пакет ``stopping → cancelled`` + событие ``stopped``. События —
    с ``actor=user`` (человеческий акт).
    """
    with transaction.atomic():
        locked = (
            AgentTaskBatch.objects.select_for_update()
            .select_related('project', 'company')
            .get(pk=batch.pk)
        )
        if locked.status in TERMINAL_BATCH_STATUSES:
            return locked
        now = timezone.now()
        if locked.status == AgentTaskBatch.BatchStatus.DRAFT:
            states.ensure_transition('batch', locked.status, 'cancelled')
            locked.status = AgentTaskBatch.BatchStatus.CANCELLED
            locked.stopped_by = user
            locked.stopped_at = now
            locked.save(allow_status_change=True)
            AgentTaskEvent.objects.create(
                batch=locked,
                task=None,
                kind=AgentTaskEvent.EventKind.STOPPED,
                actor=user,
            )
            return locked
        states.ensure_transition('batch', locked.status, 'stopping')
        locked.status = AgentTaskBatch.BatchStatus.STOPPING
        locked.save(allow_status_change=True)
        sync_batch_tasks(locked)
        task_ids = list(
            AgentTask.objects.filter(batch=locked)
            .order_by('pk')
            .values_list('pk', flat=True)
        )
        for task_id in task_ids:
            task = (
                AgentTask.objects.select_for_update(of=('self',))
                .select_related('batch', 'agent_run', 'batch__project')
                .get(pk=task_id)
            )
            if task.status in states.TERMINAL_TASK_STATUSES:
                continue
            run = task.agent_run
            if run is not None:
                run.refresh_from_db()
                if run.status in ACTIVE_RUN_STATUSES:
                    try:
                        cancel_run(run.pk, actor=user)
                    except (InvalidRunStateError, RunServiceError) as exc:
                        if getattr(exc, 'code', '') != 'run_terminal':
                            raise
                        _sync_task_if_terminable(task)
                else:
                    # Запуск завершился сам (гонка): сверить итог задачи.
                    _sync_task_if_terminable(task)
            task.refresh_from_db()
            if task.status in states.TERMINAL_TASK_STATUSES:
                continue
            states.ensure_transition('task', task.status, 'cancelled')
            task.status = AgentTask.TaskStatus.CANCELLED
            task.save(allow_status_change=True)
            AgentTaskEvent.objects.create(
                batch=locked,
                task=task,
                kind=AgentTaskEvent.EventKind.CANCELLED,
                actor=user,
            )
        states.ensure_transition('batch', locked.status, 'cancelled')
        locked.status = AgentTaskBatch.BatchStatus.CANCELLED
        locked.stopped_by = user
        locked.stopped_at = now
        locked.save(allow_status_change=True)
        AgentTaskEvent.objects.create(
            batch=locked,
            task=None,
            kind=AgentTaskEvent.EventKind.STOPPED,
            actor=user,
        )
    return locked


def pause_batch(batch, user):
    """Пауза пакета: ``running → paused`` + событие ``paused`` (actor=user).

    Не-``running`` → ``ValidationError`` ``invalid_transition`` от статусной
    машины (как в ``start_batch``).
    """
    with transaction.atomic():
        locked = (
            AgentTaskBatch.objects.select_for_update()
            .select_related('project', 'company')
            .get(pk=batch.pk)
        )
        states.ensure_transition('batch', locked.status, 'paused')
        locked.status = AgentTaskBatch.BatchStatus.PAUSED
        locked.save(allow_status_change=True)
        AgentTaskEvent.objects.create(
            batch=locked,
            task=None,
            kind=AgentTaskEvent.EventKind.PAUSED,
            actor=user,
        )
    return locked


def resume_batch(batch, user):
    """Резюм пакета: ``paused → running`` + событие ``resumed`` (actor=user).

    Затем ``sync_batch_tasks``: если во время паузы все задачи доехали до
    терминальных — пакет завершается ``completed`` здесь же (с автосборкой
    отчёта). Если режим ``semi``/``auto`` и пакет всё ещё ``running`` —
    после коммита ставится тик диспетчера.
    """
    with transaction.atomic():
        locked = (
            AgentTaskBatch.objects.select_for_update()
            .select_related('project', 'company')
            .get(pk=batch.pk)
        )
        states.ensure_transition('batch', locked.status, 'running')
        locked.status = AgentTaskBatch.BatchStatus.RUNNING
        locked.save(allow_status_change=True)
        AgentTaskEvent.objects.create(
            batch=locked,
            task=None,
            kind=AgentTaskEvent.EventKind.RESUMED,
            actor=user,
        )
        sync_batch_tasks(locked)
        if (
            locked.status == AgentTaskBatch.BatchStatus.RUNNING
            and locked.mode in DISPATCH_MODES
        ):
            transaction.on_commit(_enqueue_dispatch_tick)
    return locked


def store_batch_report(batch, *, user=None):
    """Собрать и сохранить отчёт диспетчера в ``batch.report`` (шаг 4.2).

    ``tasks_data``/``events_data`` — плоские значения из БД (без промптов и
    секретов); уроки (``AgentLesson``) пока недоступны — change
    ``agent-lessons-skill-evolution`` не применён → ``lessons.available=False``,
    ``lessons.count=None``. Событие ``report_built``: ``actor=user`` для
    кнопки; ``actor=None``, ``actor_label='dispatcher'`` для автосборки.
    Повторная сборка перезаписывает снимок (история — в событиях).
    """
    tasks_data = list(
        AgentTask.objects.filter(batch=batch).values(
            'id', 'status', 'error_code', 'attempts', 'verdict',
        )
    )
    events_data = list(
        AgentTaskEvent.objects.filter(batch=batch).values(
            'task_id', 'kind', 'created_at',
        )
    )
    try:
        from institute.domain.models import AgentLesson  # noqa: F401
    except ImportError:
        lessons_available = False
    else:
        lessons_available = True
    report = reporting.build_batch_report(
        tasks_data, events_data, now=timezone.now(),
        lessons_available=lessons_available,
    )
    with transaction.atomic():
        batch.report = report
        batch.save(update_fields=['report'])
        AgentTaskEvent.objects.create(
            batch=batch,
            task=None,
            kind=AgentTaskEvent.EventKind.REPORT_BUILT,
            actor=user if user is not None else None,
            actor_label='' if user is not None else 'dispatcher',
        )
    return report
