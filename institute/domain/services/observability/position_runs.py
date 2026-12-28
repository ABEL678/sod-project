"""Наблюдаемость запусков агентов должностей (волна 4, шаг 4.4).

Только чтение: ``AgentRun`` (должность — снимок ``position_code`` из события
``position.context``; для старых запусков без события — fallback по текущей
привязке ``graph_version__graph__position``), событие ``position.context``
(должность → навыки → prompt_ref → allowlist инструментов), спаны
``AgentTraceSpan`` (LLM/инструмент/ограждение: имена, ids, модель, длительность,
токены — без сырых промптов/ответов/секретов), журнал ``AgentAuditLog`` (только
whitelisted-поля). Стоимость — ``AgentRun.cost_estimate``; если цена не задана
(тариф модели unknown) — честно «неизвестно», не ноль. CSV-выгрузка — по тем же
строкам, чанками с предзагрузкой событий (без N+1) и лимитом ``CSV_MAX_ROWS``.
"""

from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import (
    Avg, Count, DurationField, Exists, ExpressionWrapper, F, OuterRef, Q, Sum,
)
from django.utils import timezone

from agent_builder.models import AgentAuditLog, AgentRun, AgentRunEvent, AgentTraceSpan
from institute.domain import agent_skills as matrix
from institute.domain.position_aliases import position_code_variants

AGENT_RUN_STATUS_LABELS = dict(AgentRun.Status.choices)

POSITION_CONTEXT_EVENT = 'position.context'
COST_UNKNOWN = 'неизвестно'
CSV_CHUNK_SIZE = 500
CSV_MAX_ROWS = 5000
CSV_COLUMNS = (
    'run_id', 'created_at', 'position_code', 'position_title', 'graph',
    'status', 'error_code', 'tokens_in', 'tokens_out', 'cost_estimate',
    'cost_status', 'latency_ms', 'skills', 'prompt_refs', 'tools_allowlist',
    'llm_models',
)


def clean_position_filters(params) -> dict:
    params = params or {}
    position = str(params.get('position') or '').strip()[:64]
    if position not in matrix.POSITION_BY_CODE:
        position = ''
    status = str(params.get('status') or '').strip()
    if status not in AgentRun.Status.values:
        status = ''
    date_from = _parse_date(params.get('date_from'))
    date_to = _parse_date(params.get('date_to'))
    period = str(params.get('period') or '').strip()
    if period not in ('7d', '30d'):
        period = ''
    if period and not date_from:
        date_from = timezone.localdate() - timedelta(days=6 if period == '7d' else 29)
    if date_from and date_to and date_from > date_to:
        date_from, date_to = date_to, date_from
    return {
        'position': position, 'status': status, 'date_from': date_from,
        'date_to': date_to, 'period': period,
    }


def _parse_date(value):
    text = str(value or '').strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def filter_position_runs(qs, filters: dict):
    """Отфильтровать запуски должностей: должность, статус, период.

    Должность — по снимку ``position_code`` из последнего/любого события
    ``position.context``; запуск без события (старый формат) остаётся доступен
    по текущей привязке графа (fallback). Перепривязка/снятие привязки не
    перекрашивают и не скрывают исторические запуски со снимком.
    """
    context_events = AgentRunEvent.objects.filter(
        run_id=OuterRef('pk'), type=POSITION_CONTEXT_EVENT,
    )
    qs = qs.annotate(_has_position_context=Exists(context_events))
    qs = qs.filter(
        Q(_has_position_context=True)
        | Q(graph_version__graph__position__isnull=False)
    )
    position = filters.get('position')
    if position:
        qs = qs.annotate(
            _position_context_match=Exists(
                context_events.filter(payload__position_code=position)
            )
        )
        variants = position_code_variants(position) or (position,)
        qs = qs.filter(
            Q(_position_context_match=True)
            | Q(
                _has_position_context=False,
                graph_version__graph__position__code__in=list(variants),
            )
        )
    if filters.get('status'):
        qs = qs.filter(status=filters['status'])
    if filters.get('date_from'):
        qs = qs.filter(created_at__date__gte=filters['date_from'])
    if filters.get('date_to'):
        qs = qs.filter(created_at__date__lte=filters['date_to'])
    return qs


def _latency_ms(run):
    if not run.started_at or not run.finished_at:
        return None
    return max(0, int((run.finished_at - run.started_at).total_seconds() * 1000))


def _load_context_payloads(run_ids) -> dict:
    """Последние ``position.context`` для набора запусков одним запросом."""
    ids = [run_id for run_id in run_ids if run_id is not None]
    if not ids:
        return {}
    payloads: dict = {}
    rows = (
        AgentRunEvent.objects.filter(
            run_id__in=ids, type=POSITION_CONTEXT_EVENT,
        )
        .order_by('run_id', 'seq')
        .values_list('run_id', 'payload')
    )
    for run_id, payload in rows:
        payloads[run_id] = payload if isinstance(payload, dict) else {}
    return payloads


def _context_payload(run_id, cache: dict):
    if run_id not in cache:
        cache[run_id] = _load_context_payloads([run_id]).get(run_id, {})
    return cache[run_id]


def _safe_context(payload: dict) -> dict:
    """Только безопасные поля position.context (без сырых промптов/ответов)."""
    payload = payload if isinstance(payload, dict) else {}
    skills = []
    prompt_refs = []
    for item in payload.get('skills') or ():
        if not isinstance(item, dict):
            continue
        refs = [str(ref) for ref in (item.get('prompt_refs') or ()) if ref]
        prompt_refs.extend(refs)
        skills.append({
            'code': str(item.get('code') or ''),
            'title': str(item.get('title') or ''),
            'function': str(item.get('function') or ''),
            'discipline': str(item.get('discipline') or ''),
            'skill_version': item.get('skill_version'),
            'grant_id': item.get('grant_id'),
            'prompt_refs': refs,
        })
    return {
        'position_code': str(payload.get('position_code') or ''),
        'position_title': str(payload.get('position_title') or ''),
        'stage': str(payload.get('stage') or ''),
        'section_codes': [str(code) for code in payload.get('section_codes') or ()],
        'disciplines': [str(code) for code in payload.get('disciplines') or ()],
        'skills': skills,
        'skill_codes': [item['code'] for item in skills],
        'prompt_refs': prompt_refs,
        'tools_allowlist': [str(t) for t in payload.get('tools_allowlist') or ()],
        'tools_ignored': [
            {'name': str(item.get('name') or ''), 'reason': str(item.get('reason') or '')}
            for item in payload.get('tools_ignored') or () if isinstance(item, dict)
        ],
        'limits': payload.get('limits') if isinstance(payload.get('limits'), dict) else {},
    }


def _run_row(run, context_cache: dict) -> dict:
    payload = _safe_context(_context_payload(run.pk, context_cache))
    graph = getattr(run.graph_version, 'graph', None) if run.graph_version_id else None
    position = getattr(graph, 'position', None) if graph is not None else None
    return {
        'id': run.pk,
        'created_at': run.created_at,
        'status': run.status,
        'status_label': AGENT_RUN_STATUS_LABELS.get(run.status, run.status),
        'error_code': run.error_code or '',
        'tokens_in': run.tokens_in,
        'tokens_out': run.tokens_out,
        'cost_estimate': run.cost_estimate,
        'cost_display': (
            f'{run.cost_estimate:.4f}' if run.cost_estimate is not None
            else COST_UNKNOWN
        ),
        'cost_status': 'known' if run.cost_estimate is not None else 'unknown',
        'latency_ms': _latency_ms(run),
        'position_code': (
            payload['position_code'] or (position.code if position else '')
        ),
        'position_title': (
            payload['position_title'] or (position.title if position else '')
        ),
        'graph_name': graph.name if graph is not None else '',
        'project_code': run.project.code if run.project_id else '',
        'stage': payload['stage'],
        'skills': payload['skills'],
        'skill_codes': payload['skill_codes'],
        'prompt_refs': payload['prompt_refs'],
        'tools_allowlist': payload['tools_allowlist'],
        'tools_ignored': payload['tools_ignored'],
        'context_recorded': bool(payload['position_code']),
    }


def build_position_runs_page(accessible_qs, raw_filters=None) -> dict:
    """Итоги и строки запусков должностей из доступного компании queryset-а."""
    filters = clean_position_filters(raw_filters)
    qs = filter_position_runs(accessible_qs, filters)
    duration = ExpressionWrapper(
        F('finished_at') - F('started_at'), output_field=DurationField(),
    )
    agg = qs.aggregate(
        total=Count('pk'),
        tokens_in=Sum('tokens_in'),
        tokens_out=Sum('tokens_out'),
        cost_known=Sum('cost_estimate'),
        cost_unknown=Count('pk', filter=Q(cost_estimate__isnull=True)),
        avg_duration=Avg(
            duration, filter=Q(started_at__isnull=False, finished_at__isnull=False),
        ),
    )
    avg_duration = agg.get('avg_duration')
    avg_latency_ms = (
        int(avg_duration.total_seconds() * 1000) if avg_duration is not None else None
    )
    status_rows = []
    for value, label in AgentRun.Status.choices:
        count = qs.filter(status=value).count()
        if count:
            status_rows.append({'status': value, 'label': label, 'count': count})
    known = agg.get('cost_known')
    unknown = agg.get('cost_unknown') or 0
    total = agg.get('total') or 0
    if total == 0:
        cost_status, cost_status_label = 'unknown', 'нет данных'
    elif unknown == 0:
        cost_status, cost_status_label = 'known', 'известна'
    elif known is None:
        cost_status, cost_status_label = 'unknown', 'неизвестна (тариф не задан)'
    else:
        cost_status, cost_status_label = 'partial', 'частично известна'
    return {
        'filters': filters,
        'overview': {
            'total': total,
            'tokens_in': agg.get('tokens_in') or 0,
            'tokens_out': agg.get('tokens_out') or 0,
            'cost_known': known or Decimal('0'),
            'cost_unknown_runs': unknown,
            'cost_status': cost_status,
            'cost_status_label': cost_status_label,
            'avg_latency_ms': avg_latency_ms,
        },
        'status_rows': status_rows,
        'choices': {
            'positions': [
                {'code': item.code, 'title': item.title} for item in matrix.POSITIONS
            ],
            'statuses': [
                {'value': value, 'label': label}
                for value, label in AgentRun.Status.choices
            ],
        },
        'has_filters': bool(
            filters['position'] or filters['status'] or filters['date_from']
            or filters['date_to'] or filters['period']
        ),
        'context_cache': {},
    }


def position_run_rows(qs, context_cache: dict | None = None) -> list[dict]:
    """Строки списка для страницы (<=20 объектов) с безопасным контекстом."""
    runs = list(qs)
    cache = context_cache if context_cache is not None else {}
    missing = [run.pk for run in runs if run.pk not in cache]
    if missing:
        cache.update(_load_context_payloads(missing))
    return [_run_row(run, cache) for run in runs]


def build_position_run_detail(run, context_cache=None) -> dict:
    """Детальная трасса запуска: должность → навыки → промпты → инструменты."""
    cache = context_cache if context_cache is not None else {}
    row = _run_row(run, cache)
    context = _safe_context(_context_payload(run.pk, cache))
    spans = [
        {
            'kind': span.kind,
            'node_id': span.node_id,
            'name': span.name,
            'status': span.status,
            'model': span.model,
            'duration_ms': span.duration_ms,
            'tokens_in': span.tokens_in,
            'tokens_out': span.tokens_out,
        }
        for span in AgentTraceSpan.objects.filter(run_id=run.pk)
        .order_by('started_at', 'pk')
    ]
    audit = []
    for entry in AgentAuditLog.objects.filter(run_id=run.pk).order_by('created_at', 'pk'):
        details = entry.details if isinstance(entry.details, dict) else {}
        safe = {}
        if entry.action in ('position.tools_granted',):
            safe = {
                'allowed_tools': list(details.get('allowed_tools') or ()),
                'ignored_tools': [
                    {'name': str(item.get('name') or ''), 'reason': str(item.get('reason') or '')}
                    for item in details.get('ignored_tools') or () if isinstance(item, dict)
                ],
            }
        elif entry.action in ('position.tool_denied',):
            safe = {
                'tool_name': str(details.get('tool_name') or ''),
                'node_id': str(details.get('node_id') or ''),
                'reason': str(details.get('reason') or ''),
            }
        audit.append({
            'action': entry.action,
            'created_at': entry.created_at,
            'details': safe,
        })
    return {'run': row, 'context': context, 'spans': spans, 'audit': audit}


def _safe_cell(value) -> str:
    text = '' if value is None else str(value)
    if text[:1] in ('=', '+', '-', '@') and not text.lstrip('-').replace('.', '', 1).isdigit():
        return "'" + text
    return text


def _write_csv_chunk(writer, runs) -> None:
    run_ids = [run.pk for run in runs]
    context_cache = _load_context_payloads(run_ids)
    models_by_run: dict[int, list[str]] = {}
    for run_id, model in (
        AgentTraceSpan.objects.filter(run_id__in=run_ids, kind='llm')
        .exclude(model='')
        .values_list('run_id', 'model')
        .distinct()
    ):
        models_by_run.setdefault(run_id, []).append(model)
    for run in runs:
        row = _run_row(run, context_cache)
        writer.writerow([_safe_cell(value) for value in (
            row['id'],
            run.created_at.isoformat() if run.created_at else '',
            row['position_code'], row['position_title'], row['graph_name'],
            row['status'], row['error_code'], row['tokens_in'], row['tokens_out'],
            '' if row['cost_estimate'] is None else f'{row["cost_estimate"]:.6f}',
            row['cost_status'],
            '' if row['latency_ms'] is None else row['latency_ms'],
            ';'.join(row['skill_codes']), ';'.join(row['prompt_refs']),
            ';'.join(row['tools_allowlist']),
            ';'.join(sorted(models_by_run.get(run.pk, ()))),
        )])


def export_position_runs_csv(accessible_qs, raw_filters=None) -> str:
    """CSV-выгрузка запусков должностей (UTF-8 BOM; без сырых промптов/секретов).

    Читается чанками ``CSV_CHUNK_SIZE`` (iterator), события и LLM-модели
    подгружаются на чанк одним запросом; выгрузка ограничена первыми
    ``CSV_MAX_ROWS`` строками.
    """
    filters = clean_position_filters(raw_filters)
    qs = (
        filter_position_runs(accessible_qs, filters)
        .select_related('graph_version__graph__position', 'project')
        .order_by('-created_at', '-pk')[:CSV_MAX_ROWS]
    )
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator='\r\n')
    writer.writerow(CSV_COLUMNS)
    chunk = []
    for run in qs.iterator(chunk_size=CSV_CHUNK_SIZE):
        chunk.append(run)
        if len(chunk) >= CSV_CHUNK_SIZE:
            _write_csv_chunk(writer, chunk)
            chunk = []
    if chunk:
        _write_csv_chunk(writer, chunk)
    return '\ufeff' + buffer.getvalue()
