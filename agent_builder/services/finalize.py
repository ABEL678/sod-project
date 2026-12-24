"""Терминальное завершение запуска и событие ``run.finished`` (шаги 5.7–5.9).

Хелперы вызываются под блокировкой строки запуска (``select_for_update``)
внутри ``transaction.atomic()``: доменный переход статуса, обновление полей и
чекпоинта, запись события ``run.finished`` с монотонным ``seq``.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.utils import timezone

from agent_builder.domain.runtime import TERMINAL_STATUSES, transition

from .events import append_events

__all__ = ['finalize_run', 'finished_payload', 'decimal_or_none']

_TERMINAL = frozenset(TERMINAL_STATUSES)


def decimal_or_none(value):
    """Десятичная строка/число → ``Decimal`` (``None`` для пустого/битого значения)."""
    if value is None or value == '':
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return result if result.is_finite() else None


def finished_payload(state, *, status, error_code='', extra=None, fallback=None):
    """Безопасная нагрузка ``run.finished`` (та же форма, что эмитит рантайм)."""
    fallback = fallback or {}
    state = state if isinstance(state, dict) else {}
    budgets = state.get('budgets') or {}
    tokens_in = max(int(budgets.get('tokens_in', fallback.get('tokens_in', 0)) or 0), 0)
    tokens_out = max(int(budgets.get('tokens_out', fallback.get('tokens_out', 0)) or 0), 0)
    cost = budgets.get('cost', fallback.get('cost'))
    payload = {
        'status': status,
        'duration_ms': max(int(budgets.get('elapsed_ms', 0) or 0), 0),
        'tokens_in': tokens_in,
        'tokens_out': tokens_out,
        'total_tokens': tokens_in + tokens_out,
        'cost_estimate': str(cost) if cost not in (None, '') else None,
        'error_code': error_code or '',
        'steps': int(state.get('steps', 0) or 0),
    }
    if extra:
        payload.update(extra)
    return payload


def finalize_run(run, *, target, error_code='', error_message='', now=None,
                 extra_payload=None, mark_cancel=False):
    """Перевести активный запуск в терминальный статус и записать ``run.finished``.

    Возвращает ``True``, если запуск завершён; ``False`` — если он уже был
    терминальным (повторный вызов — no-op без дубля ``run.finished``).
    """
    if run.status in _TERMINAL:
        return False
    now = now or timezone.now()
    if run.status != target:
        run.status = transition(run.status, target)
    state = dict(run.state) if isinstance(run.state, dict) else {}
    if state:
        state['status'] = run.status
        state['error_code'] = error_code or ''
        state['error_message'] = error_message or ''
    fallback = {
        'tokens_in': run.tokens_in,
        'tokens_out': run.tokens_out,
        'cost': str(run.cost_estimate) if run.cost_estimate is not None else None,
    }
    payload = finished_payload(
        state, status=run.status, error_code=error_code,
        extra=extra_payload, fallback=fallback,
    )
    append_events(run.pk, [{
        'type': 'run.finished', 'node_id': None, 'payload': payload,
    }])
    run.state = state
    run.error_code = (error_code or '')[:64]
    run.error_message = error_message or ''
    if mark_cancel:
        run.cancel_requested = True
    run.heartbeat_at = now
    if run.finished_at is None:
        run.finished_at = now
    run.save(update_fields=[
        'status', 'state', 'error_code', 'error_message', 'cancel_requested',
        'finished_at', 'heartbeat_at',
    ])
    return True
