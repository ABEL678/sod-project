"""Ретеншн трасс запусков (волна 8, шаг 8.5).

События (``AgentRunEvent``) и спаны (``AgentTraceSpan``) старше
``AGENT_BUILDER_TRACE_RETENTION_DAYS`` дней (по умолчанию 30) удаляются
периодической задачей ``agent_builder.purge_traces``. Сама запись
``AgentRun`` сохраняется; если после очистки у запуска не осталось ни
событий, ни спанов, ставится пометка ``trace_purged_at`` (момент очистки).
Чужие модели (графы, версии, аудит, ``LLMCallLog``) задача не трогает.

Граница возраста строгая: запись с отметкой времени ровно на отсечке
(``now - retention``) ещё хранится, удаляется только более старая.
"""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from agent_builder.models import AgentRun, AgentRunEvent, AgentTraceSpan

__all__ = [
    'DEFAULT_TRACE_RETENTION_DAYS',
    'retention_days',
    'purge_traces',
]

DEFAULT_TRACE_RETENTION_DAYS = 30


def retention_days():
    """Срок хранения трасс в днях (некорректное/неположительное → 30)."""
    raw = getattr(
        settings, 'AGENT_BUILDER_TRACE_RETENTION_DAYS',
        DEFAULT_TRACE_RETENTION_DAYS,
    )
    try:
        days = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_TRACE_RETENTION_DAYS
    return days if days > 0 else DEFAULT_TRACE_RETENTION_DAYS


def purge_traces(now=None):
    """Удалить устаревшие события и спаны; вернуть счётчики и отсечку.

    * события старше отсечки — по ``created_at``;
    * спаны старше отсечки — по ``started_at`` (у спана нет ``created_at``);
    * запуск, у которого после очистки не осталось ни событий, ни спанов,
      получает ``trace_purged_at = now`` (повторно не перезаписывается);
    * запуск с частично остающейся трассой пометку не получает.

    Выполняется в одной транзакции; повторный вызов идемпотентен.
    """
    now = now or timezone.now()
    cutoff = now - timedelta(days=retention_days())
    with transaction.atomic():
        old_events = AgentRunEvent.objects.filter(created_at__lt=cutoff)
        old_spans = AgentTraceSpan.objects.filter(started_at__lt=cutoff)
        run_ids = set(old_events.values_list('run_id', flat=True).distinct())
        run_ids |= set(old_spans.values_list('run_id', flat=True).distinct())
        events_deleted = old_events.delete()[0]
        spans_deleted = old_spans.delete()[0]
        marked = 0
        if run_ids:
            remaining = set(
                AgentRunEvent.objects.filter(run_id__in=run_ids)
                .values_list('run_id', flat=True).distinct()
            ) | set(
                AgentTraceSpan.objects.filter(run_id__in=run_ids)
                .values_list('run_id', flat=True).distinct()
            )
            cleared = [run_id for run_id in run_ids if run_id not in remaining]
            if cleared:
                marked = AgentRun.objects.filter(
                    pk__in=cleared, trace_purged_at__isnull=True,
                ).update(trace_purged_at=now)
    return {
        'events_deleted': events_deleted,
        'spans_deleted': spans_deleted,
        'runs_marked': marked,
        'cutoff': cutoff.isoformat(),
    }
