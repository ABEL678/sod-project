"""Контекст-хелперы страницы пакета конвейера (шаги 5.1–5.2).

Вынесено из ``views_conveyor.py``, чтобы файл вьюх оставался в лимите 800
строк. Чистые функции подготовки контекста:
* ``batch_tasks_context`` — строки таблицы задач с фильтрами-чипами
  (``?task_status=``, ``?task_kind=``), прогресс-бар и URL partial'а задач;
* ``events_context`` — лента «Повтор сеанса» (последние 50 событий или все
  при ``?events=all``);
* ``BATCH_STATUS_BADGES`` / ``TASK_STATUS_BADGES`` — реэкспорт из
  ``views_conveyor`` для обратной совместимости.
"""

from __future__ import annotations

from urllib.parse import urlencode

from django.urls import reverse

from agent_builder.domain.conveyor import states as conveyor_states
from agent_builder.models import (
    AgentTask,
    AgentTaskBatch,
    AgentTaskEvent,
)

__all__ = [
    'BATCH_STATUS_BADGES',
    'TASK_STATUS_BADGES',
    'EVENTS_PAGE_SIZE',
    'batch_tasks_url',
    'batch_tasks_context',
    'events_context',
]

#: Бейджи статусов пакета (Bootstrap bg-классы, без нового CSS).
BATCH_STATUS_BADGES = {
    AgentTaskBatch.BatchStatus.DRAFT: 'bg-secondary',
    AgentTaskBatch.BatchStatus.RUNNING: 'bg-primary',
    AgentTaskBatch.BatchStatus.PAUSED: 'bg-warning text-dark',
    AgentTaskBatch.BatchStatus.STOPPING: 'bg-warning text-dark',
    AgentTaskBatch.BatchStatus.CANCELLED: 'bg-dark',
    AgentTaskBatch.BatchStatus.COMPLETED: 'bg-success',
}

#: Бейджи статусов задачи конвейера.
TASK_STATUS_BADGES = {
    AgentTask.TaskStatus.PENDING: 'bg-secondary',
    AgentTask.TaskStatus.RUNNING: 'bg-primary',
    AgentTask.TaskStatus.AWAITING_HUMAN: 'bg-warning text-dark',
    AgentTask.TaskStatus.SUCCEEDED: 'bg-success',
    AgentTask.TaskStatus.FAILED: 'bg-danger',
    AgentTask.TaskStatus.CANCELLED: 'bg-dark',
    AgentTask.TaskStatus.SKIPPED: 'bg-light text-dark border',
}

#: Сколько событий «Повтора сеанса» показывать по умолчанию.
EVENTS_PAGE_SIZE = 50

#: Допустимые значения фильтров-чипов.
VALID_TASK_STATUSES = frozenset(AgentTask.TaskStatus.values)
VALID_TASK_KINDS = frozenset(AgentTask.TaskKind.values)


def _clean_filter(value, valid):
    """Значение фильтра-чипа: пустое или неизвестное → '' («Все»)."""
    text = ('' if value is None else str(value)).strip()
    return text if text in valid else ''


def batch_tasks_url(project, batch, *, status='', kind=''):
    """URL partial'а задач с текущими фильтрами (для ``hx-get``)."""
    url = reverse('conveyor:batch_tasks', args=[project.pk, batch.pk])
    params = {}
    if status:
        params['task_status'] = status
    if kind:
        params['task_kind'] = kind
    if params:
        url = f'{url}?{urlencode(params)}'
    return url


def _task_rows(project, batch, *, status='', kind=''):
    """Строки таблицы задач (с применением фильтров) и общее число задач."""
    tasks = list(
        AgentTask.objects.filter(batch=batch)
        .select_related('graph', 'agent_run', 'position', 'skill')
        .order_by('pk')
    )
    all_count = len(tasks)
    if status:
        tasks = [task for task in tasks if task.status == status]
    if kind:
        tasks = [task for task in tasks if task.kind == kind]
    task_rows = []
    for task in tasks:
        can_start = (
            batch.status == AgentTaskBatch.BatchStatus.RUNNING
            and batch.mode == AgentTaskBatch.BatchMode.MANUAL
            and task.status == AgentTask.TaskStatus.PENDING
        )
        run = task.agent_run
        task_rows.append({
            'task': task,
            'status_label': task.get_status_display(),
            'status_badge': TASK_STATUS_BADGES.get(task.status, 'bg-secondary'),
            'kind_label': task.get_kind_display(),
            'run': run,
            'run_url': (
                reverse('agent_builder:run-detail', args=[run.pk])
                if run is not None else ''
            ),
            'show_error_code': (
                task.status in (
                    AgentTask.TaskStatus.SKIPPED,
                    AgentTask.TaskStatus.FAILED,
                )
                and bool(task.error_code)
            ),
            'is_awaiting_human': (
                task.status == AgentTask.TaskStatus.AWAITING_HUMAN
            ),
            'can_start': can_start,
            'start_url': reverse(
                'conveyor:task_start', args=[project.pk, batch.pk, task.pk],
            ),
        })
    return task_rows, all_count


def _progress_percent(done, total):
    """Ширина прогресс-бара в процентах (целое 0..100)."""
    if not total:
        return 0
    return int(round(done / total * 100))


def _chips_url(detail_url, *, status='', kind=''):
    """URL страницы пакета с заданными фильтрами-чипами."""
    params = {}
    if status:
        params['task_status'] = status
    if kind:
        params['task_kind'] = kind
    if params:
        return f'{detail_url}?{urlencode(params)}'
    return detail_url


def _status_chips(detail_url, status_filter, kind_filter):
    """Чипы фильтра по статусу задачи: «Все» + все статусы модели."""
    chips = [{
        'code': '',
        'label': 'Все',
        'url': _chips_url(detail_url, kind=kind_filter),
        'active': not status_filter,
    }]
    for value, label in AgentTask.TaskStatus.choices:
        chips.append({
            'code': value,
            'label': label,
            'url': _chips_url(detail_url, status=value, kind=kind_filter),
            'active': status_filter == value,
        })
    return chips


def _kind_chips(detail_url, status_filter, kind_filter):
    """Чипы фильтра по виду задачи: «Все» + все виды модели."""
    chips = [{
        'code': '',
        'label': 'Все',
        'url': _chips_url(detail_url, status=status_filter),
        'active': not kind_filter,
    }]
    for value, label in AgentTask.TaskKind.choices:
        chips.append({
            'code': value,
            'label': label,
            'url': _chips_url(detail_url, status=status_filter, kind=value),
            'active': kind_filter == value,
        })
    return chips


def batch_tasks_context(project, batch, *, status='', kind=''):
    """Контекст partial'а задач и прогресс-бара (страница пакета и partial)."""
    status_filter = _clean_filter(status, VALID_TASK_STATUSES)
    kind_filter = _clean_filter(kind, VALID_TASK_KINDS)
    task_rows, all_count = _task_rows(
        project, batch, status=status_filter, kind=kind_filter,
    )
    statuses = list(
        AgentTask.objects.filter(batch=batch).values_list('status', flat=True)
    )
    done = sum(
        1 for value in statuses
        if value in conveyor_states.TERMINAL_TASK_STATUSES
    )
    total = all_count
    is_terminal = batch.status in conveyor_states.TERMINAL_BATCH_STATUSES
    filter_params = {}
    if status_filter:
        filter_params['task_status'] = status_filter
    if kind_filter:
        filter_params['task_kind'] = kind_filter
    full_page_url = reverse('conveyor:batch_detail', args=[project.pk, batch.pk])
    if filter_params:
        full_page_url = f'{full_page_url}?{urlencode(filter_params)}'
    return {
        'project': project,
        'batch': batch,
        'task_rows': task_rows,
        'has_any_tasks': total > 0,
        'filtered_count': len(task_rows),
        'done_count': done,
        'total_count': total,
        'progress_percent': _progress_percent(done, total),
        'is_terminal': is_terminal,
        'task_status_filter': status_filter,
        'task_kind_filter': kind_filter,
        'status_chips': _status_chips(
            full_page_url, status_filter, kind_filter,
        ),
        'kind_chips': _kind_chips(
            full_page_url, status_filter, kind_filter,
        ),
        'batch_tasks_url': batch_tasks_url(
            project, batch, status=status_filter, kind=kind_filter,
        ),
        'clear_filters_url': batch_tasks_url(project, batch),
        'full_page_url': full_page_url,
    }


def _event_meta_text(event):
    """Компактный текст ``meta`` для ``retry`` и ``dispatched``-skipped."""
    meta = event.meta if isinstance(event.meta, dict) else {}
    if event.kind == AgentTaskEvent.EventKind.RETRY:
        parts = []
        if meta.get('error_code'):
            parts.append(f'код: {meta["error_code"]}')
        if meta.get('attempt') is not None:
            parts.append(f'попытка: {meta["attempt"]}')
        return ', '.join(parts)
    if (
        event.kind == AgentTaskEvent.EventKind.DISPATCHED
        and meta.get('reason')
    ):
        return f'причина: {meta["reason"]}'
    return ''


def _event_actor_name(event):
    """Актор события: имя пользователя, «Диспетчер» или прочее/«—»."""
    if event.actor is not None:
        return event.actor.get_username()
    if event.actor_label == 'dispatcher':
        return 'Диспетчер'
    return event.actor_label or '—'


def events_context(project, batch, *, show_all=False):
    """Лента «Повтор сеанса» (5.2): события пакета, свежие сверху.

    По умолчанию последние 50; ``show_all`` (``?events=all``) — все события.
    """
    events = list(
        AgentTaskEvent.objects.filter(batch=batch)
        .select_related('actor', 'task', 'run')
        .order_by('-created_at', '-pk')
    )
    total = len(events)
    if not show_all:
        events = events[:EVENTS_PAGE_SIZE]
    rows = []
    for event in events:
        task_cell = '—'
        if event.task is not None:
            title = event.task.title or ''
            task_cell = title if len(title) <= 80 else title[:79] + '…'
        rows.append({
            'event': event,
            'time_label': (
                event.created_at.strftime('%d.%m.%Y %H:%M:%S')
                if event.created_at else ''
            ),
            'kind_label': event.get_kind_display(),
            'actor_name': _event_actor_name(event),
            'task_title': task_cell,
            'run_url': (
                reverse('agent_builder:run-detail', args=[event.run_id])
                if event.run_id else ''
            ),
            'meta_text': _event_meta_text(event),
        })
    return {
        'event_rows': rows,
        'events_total': total,
        'events_shown': len(rows),
        'events_truncated': total > len(rows),
        'events_show_all': show_all,
        'events_all_url': (
            reverse('conveyor:batch_detail', args=[project.pk, batch.pk])
            + '?events=all'
        ),
    }
