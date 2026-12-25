"""Чтение запусков, курсорная выдача событий и трасса (волна 6, шаги 6.3–6.4).

Только чтение: изоляция компаний (чужой запуск → ``RunNotFoundError`` 404),
порционная выдача событий ``seq > after_seq`` без пропусков/дублей,
маскирование метаданных трассы и payload событий на чтении (defense-in-depth;
запись уже маскируется в ``services/spans.py``). Тексты промптов/ответов LLM
не хранятся и не отдаются.
"""

from __future__ import annotations

from agent_builder.domain.masking import mask_secrets
from agent_builder.domain.runtime import ACTIVE_STATUSES
from agent_builder.models import AgentRun, AgentRunEvent, AgentTraceSpan

from .errors import RunNotFoundError

__all__ = [
    'DEFAULT_EVENT_LIMIT',
    'MAX_EVENT_LIMIT',
    'get_run',
    'list_runs',
    'read_events',
    'trace_payload',
]

DEFAULT_EVENT_LIMIT = 100
MAX_EVENT_LIMIT = 500
META_TEXT_LIMIT = 1000


def _int_id(value):
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _iso(value):
    return value.isoformat() if value is not None else None


def get_run(company, run_id):
    """Запуск компании по id; чужой/несуществующий → 404 без раскрытия."""
    if getattr(company, 'pk', None) is None:
        raise RunNotFoundError('Запуск не найден.')
    pk = _int_id(run_id)
    run = None
    if pk is not None:
        run = (
            AgentRun.objects.filter(pk=pk, company_id=company.pk)
            .select_related('graph_version__graph', 'project', 'created_by')
            .first()
        )
    if run is None:
        raise RunNotFoundError('Запуск не найден.')
    return run


def list_runs(company, *, status=None, graph_id=None):
    """Запуски компании (новые сверху) с опциональными фильтрами."""
    queryset = AgentRun.objects.filter(company=company).select_related(
        'graph_version__graph', 'project', 'created_by',
    )
    if status:
        queryset = queryset.filter(status=status)
    if graph_id is not None:
        queryset = queryset.filter(graph_version__graph_id=graph_id)
    return queryset.order_by('-created_at', '-id')


def event_dict(event):
    """Сериализуемое событие: seq, type, payload (маскирован), created_at."""
    return {
        'seq': event.seq,
        'type': event.type,
        'payload': mask_secrets(event.payload or {}, max_length=META_TEXT_LIMIT),
        'created_at': _iso(event.created_at),
    }


def read_events(run, after_seq=0, limit=DEFAULT_EVENT_LIMIT):
    """Порция событий ``seq > after_seq`` по возрастанию seq.

    Возвращает ``{events, next_after_seq, has_more}``; ``has_more`` — есть ли
    ещё события после порции. Повтор с тем же курсором идемпотентен.
    """
    queryset = AgentRunEvent.objects.filter(run_id=run.pk, seq__gt=after_seq)
    rows = list(queryset.order_by('seq')[: limit + 1])
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_after_seq = rows[-1].seq if rows else after_seq
    return {
        'events': [event_dict(row) for row in rows],
        'next_after_seq': next_after_seq,
        'has_more': has_more,
    }


def _span_dict(span):
    return {
        'id': span.pk,
        'parent_id': span.parent_id,
        'node_id': span.node_id,
        'kind': span.kind,
        'name': span.name,
        'status': span.status,
        'started_at': _iso(span.started_at),
        'ended_at': _iso(span.ended_at),
        'duration_ms': span.duration_ms,
        'model': span.model,
        'tokens_in': span.tokens_in,
        'tokens_out': span.tokens_out,
        'meta': mask_secrets(span.meta or {}, max_length=META_TEXT_LIMIT),
    }


def _duration_ms(run):
    if run.started_at is None:
        return None
    end = run.finished_at
    if end is None:
        from django.utils import timezone

        end = timezone.now()
    return max(int((end - run.started_at).total_seconds() * 1000), 0)


def trace_payload(run):
    """Детальная трасса запуска: спаны, события и итог (маскированные метаданные)."""
    spans = list(
        AgentTraceSpan.objects.filter(run_id=run.pk).order_by('started_at', 'id'),
    )
    events = list(AgentRunEvent.objects.filter(run_id=run.pk).order_by('seq'))
    version = run.graph_version
    duration_ms = _duration_ms(run)
    cost = float(run.cost_estimate) if run.cost_estimate is not None else None
    return {
        'run': {
            'id': run.pk,
            'status': run.status,
            'is_terminal': run.status not in ACTIVE_STATUSES,
            'graph_id': version.graph_id if version is not None else None,
            'graph_version': version.version if version is not None else None,
            'project': run.project_id,
            'created_by': run.created_by.username if run.created_by_id else None,
            'error_code': run.error_code,
            'error_message': run.error_message,
            'tokens_in': run.tokens_in,
            'tokens_out': run.tokens_out,
            'cost_estimate': cost,
            'trace_purged_at': _iso(run.trace_purged_at),
            'cancel_requested': run.cancel_requested,
            'created_at': _iso(run.created_at),
            'started_at': _iso(run.started_at),
            'finished_at': _iso(run.finished_at),
        },
        'spans': [_span_dict(span) for span in spans],
        'events': [event_dict(event) for event in events],
        'summary': {
            'tokens_in': run.tokens_in,
            'tokens_out': run.tokens_out,
            'duration_ms': duration_ms,
            'cost_estimate': cost,
            'spans_count': len(spans),
            'events_count': len(events),
        },
    }
