"""Спаны ``AgentTraceSpan`` по событиям шага (шаг 5.11, волна 8 шаги 8.2–8.3).

Спаны пишутся в той же транзакции, что события и чекпоинт шага. Тексты
промптов и ответы LLM не сохраняются (только модель/токены/длительность);
метаданные инструментов, ограждений и человека маскируются ``mask_secrets``
и ограничиваются по длине.

Иерархия: спан узла (``kind='node'``) открывается событием ``node.started``
и закрывается ``node.finished`` (статус, длительность, ``ended_at``). Если
узел работает в несколько шагов (цикл agent: LLM-вызовы и инструменты разных
шагов до ``node.finished``), его спан остаётся открытым между шагами, и все
LLM/инструментальные спаны этих шагов вкладываются в него как в родителя.
Узел, который не завершился к паузе (human-in-the-loop), остаётся открытым
спаном с ``ended_at=None``. Спаны LLM, инструментов, ограждений и человека —
дети спана своего узла.
"""

from __future__ import annotations

from datetime import timedelta

from agent_builder.domain.masking import mask_secrets
from agent_builder.models import AgentTraceSpan

__all__ = ['record_step_spans']

META_TEXT_LIMIT = 1000


def _int(value):
    try:
        return max(int(value or 0), 0)
    except (TypeError, ValueError):
        return 0


def _status(raw):
    return 'ok' if str(raw or 'ok') == 'ok' else 'error'


def _safe(value):
    return mask_secrets(value, max_length=META_TEXT_LIMIT)


def _latest_node_span(run, node_id):
    return (
        AgentTraceSpan.objects.filter(
            run=run, node_id=node_id[:120], kind='node', parent__isnull=True,
        ).order_by('-pk').first()
    )


def _open_step_node_span(run, node_id):
    """Открытый (не закрытый) спан узла из предыдущего шага, если есть."""
    return (
        AgentTraceSpan.objects.filter(
            run=run, node_id=node_id[:120], kind='node',
            parent__isnull=True, ended_at__isnull=True,
        ).order_by('-pk').first()
    )


def record_step_spans(run, events, now):
    """Создать/закрыть спаны по событиям шага; вернуть список затронутых."""
    events = [item for item in (events or ()) if isinstance(item, dict)]
    created = []
    node_spans = {}
    parent_cache = {}
    node_finished = []
    tool_args = {}
    llm_spanned = set()

    def _parent(node_id):
        if node_id in node_spans:
            return node_spans[node_id]
        if node_id in parent_cache:
            return parent_cache[node_id]
        previous = _latest_node_span(run, node_id)
        parent_cache[node_id] = previous
        return previous

    for event in events:
        etype = event.get('type')
        node_id = str(event.get('node_id') or '')
        payload = event.get('payload') or {}
        if etype == 'node.started':
            ntype = str(payload.get('node_type') or '')
            span = AgentTraceSpan.objects.create(
                run=run, parent=None, node_id=node_id[:120], kind='node',
                name=(ntype or node_id or 'node')[:255], status='ok',
                started_at=now, ended_at=None, duration_ms=None,
                meta={'node_type': ntype, 'node_status': ''},
            )
            node_spans[node_id] = span
            parent_cache[node_id] = span
            created.append(span)
        elif etype == 'node.finished':
            duration = _int(payload.get('duration_ms'))
            ntype = str(payload.get('node_type') or '')
            status = _status(payload.get('status'))
            node_status = str(payload.get('status') or '')
            span = node_spans.get(node_id)
            if span is None:
                span = _open_step_node_span(run, node_id)
            if span is None:
                span = AgentTraceSpan.objects.create(
                    run=run, parent=None, node_id=node_id[:120], kind='node',
                    name=(ntype or node_id or 'node')[:255], status=status,
                    started_at=now - timedelta(milliseconds=duration),
                    ended_at=now, duration_ms=duration,
                    meta={'node_type': ntype, 'node_status': node_status},
                )
                created.append(span)
            else:
                previous_meta = span.meta if isinstance(span.meta, dict) else {}
                span.status = status
                span.ended_at = now
                span.duration_ms = duration
                span.meta = {
                    'node_type': ntype or str(previous_meta.get('node_type') or ''),
                    'node_status': node_status,
                }
                span.save(update_fields=['status', 'ended_at', 'duration_ms', 'meta'])
            node_spans[node_id] = span
            parent_cache[node_id] = span
            node_finished.append((node_id, payload, duration))
        elif etype == 'tool.called':
            tool_args[node_id] = payload.get('arguments')
        elif etype == 'tool.result':
            duration = _int(payload.get('duration_ms'))
            span = AgentTraceSpan.objects.create(
                run=run, parent=_parent(node_id), node_id=node_id[:120],
                kind='tool', name=str(payload.get('tool_name') or 'tool')[:255],
                status='ok' if payload.get('ok') else 'error',
                started_at=now - timedelta(milliseconds=duration), ended_at=now,
                duration_ms=duration,
                meta=_safe({
                    'tool_name': payload.get('tool_name'),
                    'attempts': payload.get('attempts'),
                    'error_code': payload.get('error_code'),
                    'error_message': payload.get('error_message'),
                    'arguments': tool_args.get(node_id),
                    'output': payload.get('output'),
                }),
            )
            created.append(span)
        elif etype == 'token.usage':
            duration = _int(payload.get('duration_ms'))
            span = AgentTraceSpan.objects.create(
                run=run, parent=_parent(node_id), node_id=node_id[:120],
                kind='llm', name='llm', status='ok',
                started_at=now - timedelta(milliseconds=duration), ended_at=now,
                duration_ms=duration,
                model=str(payload.get('model') or '')[:100],
                tokens_in=_int(payload.get('prompt_tokens')),
                tokens_out=_int(payload.get('completion_tokens')),
                meta=_safe({
                    'cost_estimate': payload.get('cost_estimate'),
                    'total_tokens': payload.get('total_tokens'),
                }),
            )
            llm_spanned.add(node_id)
            created.append(span)
        elif etype == 'guardrail.triggered':
            span = AgentTraceSpan.objects.create(
                run=run, parent=_parent(node_id), node_id=node_id[:120],
                kind='guardrail', name='guardrail', status='error',
                started_at=now, ended_at=now, duration_ms=0,
                meta=_safe({
                    'rule': payload.get('rule'),
                    'stage': payload.get('stage'),
                    'code': payload.get('code'),
                    'reason': payload.get('reason'),
                    'guardrail_node_id': payload.get('guardrail_node_id'),
                }),
            )
            created.append(span)
        elif etype == 'human.requested':
            span = AgentTraceSpan.objects.create(
                run=run, parent=_parent(node_id), node_id=node_id[:120],
                kind='human', name='human.requested', status='ok',
                started_at=now, ended_at=now, duration_ms=0,
                meta=_safe({
                    'message': payload.get('message'),
                    'options': payload.get('options'),
                }),
            )
            created.append(span)
    for node_id, payload, duration in node_finished:
        if payload.get('node_type') != 'llm' or node_id in llm_spanned:
            continue
        # LLM-узел завершился ошибкой/лимитом без token.usage — спан-ошибка.
        span = AgentTraceSpan.objects.create(
            run=run, parent=node_spans.get(node_id), node_id=node_id[:120],
            kind='llm', name='llm', status='error',
            started_at=now - timedelta(milliseconds=duration), ended_at=now,
            duration_ms=duration, meta={'error': True},
        )
        created.append(span)
    return created
