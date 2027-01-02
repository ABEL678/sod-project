"""Отчёт диспетчера конвейера ИИ-задач (шаг 4.2, change ``agent-task-conveyor``).

Чистый домен без ORM: сводка по пакету из ``tasks_data`` и ``events_data``.
Структура результата — фиксированные ключи, значения только JSON-типы.
Правило «нет данных → ``None``» (в UI — «неизвестно», не ноль) касается
только ``timings`` и ``lessons.count``; счётчики статусов/ошибок — реальные
числа (0 — честный 0).
"""

from __future__ import annotations

from datetime import datetime

from .states import TASK_STATUSES, TERMINAL_TASK_STATUSES

__all__ = ['build_batch_report']

ERROR_CODE_STATUSES = frozenset({'failed', 'skipped'})
TERMINAL_EVENT_KINDS = frozenset({'completed', 'failed', 'cancelled'})
BATCH_END_EVENT_KINDS = frozenset({'completed', 'stopped'})


def _ms(delta):
    """Тик в миллисекундах (int) из ``timedelta``; отрицательный → None."""
    if delta is None:
        return None
    value = int(round(delta.total_seconds() * 1000))
    return value if value >= 0 else None


def _avg_ms(samples):
    """Среднее по списку непустых миллисекунд; нет данных → None."""
    if not samples:
        return None
    return int(round(sum(samples) / len(samples)))


def _event_time(value):
    """Время события как ``datetime`` (иначе None — битые данные не роняют)."""
    return value if isinstance(value, datetime) else None


def _diff_ms(start, end):
    """Разница ``end - start`` в мс; нет данных или отрицательный → None."""
    if start is None or end is None or end < start:
        return None
    return _ms(end - start)


def build_batch_report(tasks_data, events_data, *, now,
                       lessons_available=False) -> dict:
    """Собрать структуру отчёта диспетчера по пакету.

    ``tasks_data`` — список словарей ``{"id" (необязательно), "status",
    "error_code", "attempts", "verdict"}``; ``events_data`` — список
    ``{"task_id": int|None, "kind": str, "created_at": datetime}``.
    ``now`` — момент сборки (``datetime`` с таймзоной); ``lessons_available``
    — доступна ли модель уроков (``AgentLesson``; пока change
    ``agent-lessons-skill-evolution`` не применён — ``False``, счётчик
    ``lessons.count`` = ``None``).
    """
    tasks = list(tasks_data or ())
    events = list(events_data or ())

    status_counts = {status: 0 for status in TASK_STATUSES}
    error_codes = {}
    for task in tasks:
        status = str(task.get('status') or '')
        if status in status_counts:
            status_counts[status] += 1
        code = task.get('error_code')
        if status in ERROR_CODE_STATUSES and code:
            code = str(code)[:64]
            error_codes[code] = error_codes.get(code, 0) + 1

    attempts_list = [int(task.get('attempts') or 0) for task in tasks]
    retries = {
        'tasks_with_retries': sum(1 for count in attempts_list if count > 1),
        'retry_events': sum(
            1 for event in events if event.get('kind') == 'retry'
        ),
        'max_attempts': max(attempts_list) if attempts_list else 0,
    }

    escalated_task_ids = {
        event.get('task_id') for event in events
        if event.get('kind') == 'escalated'
        and event.get('task_id') is not None
    }
    resolved = 0
    awaiting = 0
    for task in tasks:
        status = task.get('status')
        if status == 'awaiting_human':
            awaiting += 1
        task_id = task.get('id', task.get('task_id'))
        if (
            task_id is not None
            and task_id in escalated_task_ids
            and status in TERMINAL_TASK_STATUSES
        ):
            resolved += 1
    escalations = {
        'total': sum(
            1 for event in events if event.get('kind') == 'escalated'
        ),
        'resolved': resolved,
        'awaiting': awaiting,
    }

    checked = sum(
        1 for task in tasks if str(task.get('verdict') or '') != ''
    )
    verification = {
        'checked': checked,
        'unchecked': len(tasks) - checked,
    }

    lessons = {
        'available': bool(lessons_available),
        'count': 0 if lessons_available else None,
    }

    events_by_task = {}
    batch_created = None
    batch_end = None
    for event in events:
        created_at = _event_time(event.get('created_at'))
        kind = event.get('kind')
        task_id = event.get('task_id')
        if created_at is None:
            continue
        if task_id is None:
            if kind == 'created' and batch_created is None:
                batch_created = created_at
            if kind in BATCH_END_EVENT_KINDS and batch_end is None:
                batch_end = created_at
            continue
        events_by_task.setdefault(task_id, []).append((kind, created_at))

    dispatch_samples = []
    duration_samples = []
    for task_events in events_by_task.values():
        dispatched = [
            ts for kind, ts in task_events if kind == 'dispatched'
        ]
        started = [
            ts for kind, ts in task_events if kind == 'started'
        ]
        finished = [
            ts for kind, ts in task_events if kind in TERMINAL_EVENT_KINDS
        ]
        if dispatched and started:
            value = _diff_ms(min(dispatched), min(started))
            if value is not None:
                dispatch_samples.append(value)
        if started and finished:
            value = _diff_ms(min(started), min(finished))
            if value is not None:
                duration_samples.append(value)

    timings = {
        'avg_dispatch_to_start_ms': _avg_ms(dispatch_samples),
        'avg_task_duration_ms': _avg_ms(duration_samples),
        'batch_duration_ms': _diff_ms(batch_created, batch_end),
    }

    return {
        'generated_at': now.isoformat(),
        'total_tasks': len(tasks),
        'status_counts': status_counts,
        'error_codes': error_codes,
        'retries': retries,
        'escalations': escalations,
        'verification': verification,
        'lessons': lessons,
        'timings': timings,
    }
