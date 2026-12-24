"""Вызов инструментов: ограждения, таймаут, ретраи, наблюдения (миксин движка)."""

from __future__ import annotations

import copy

from ..guardrails import check_tool_call
from ..masking import mask_secrets
from .common import (
    CODE_GUARDRAIL_BLOCKED,
    CODE_NO_MATCHING_EDGE,
    MAX_OBSERVATION_TEXT,
    TRANSIENT_ERROR_CODES,
    _as_text,
    _int,
    _json_safe,
    _ms,
    _Result,
    _safe_text,
    _ToolCall,
    _ToolOutcome,
)
from .outcome import KIND_BUDGET_EXCEEDED, KIND_CONTINUE, KIND_FAILED


class _ToolMixin:
    """Методы движка для вызова инструментов (узел tool и цикл agent)."""

    def _run_tool_node(self, ctx, node, node_t0):
        st = ctx.state
        node_id = node['id']
        data = node.get('data') or {}
        tool_name = str(data.get('tool_name') or '')
        if isinstance(data.get('arguments'), dict):
            arguments = copy.deepcopy(data['arguments'])
        else:
            last = (st.get('vars') or {}).get('last_output')
            arguments = copy.deepcopy(last) if isinstance(last, dict) else {}
        call = self._call_tool(ctx, node_id, tool_name, arguments, data)
        if call.blocked:
            if call.result is not None:
                self._store_tool_result(ctx, node_id, tool_name, call.result)
            self._node_finished(ctx, node_id, 'tool', 'blocked', node_t0)
            return call.outcome
        if ctx.elapsed_ms() >= _int(self.settings.get('timeout_ms'), 60000):
            self._node_finished(ctx, node_id, 'tool', 'budget_exceeded', node_t0)
            return self._budget_result('timeout_ms', node_id=node_id)
        result = call.result
        self._store_tool_result(ctx, node_id, tool_name, result)
        status = 'ok' if result.ok else 'tool_error'
        self._node_finished(ctx, node_id, 'tool', status, node_t0)
        return self._advance(ctx, node)

    def _agent_tool(self, ctx, node, action, node_t0):
        st = ctx.state
        node_id = node['id']
        data = node.get('data') or {}
        tool_name = action.get('tool')
        if not isinstance(tool_name, str) or not tool_name.strip():
            tool_name = ''
        arguments = action.get('arguments')
        if not isinstance(arguments, dict):
            arguments = {}
        allowed = data.get('tools')
        allowed = list(allowed) if isinstance(allowed, (list, tuple)) else []
        if tool_name not in allowed:
            self._store_tool_result(ctx, node_id, tool_name, _ToolOutcome(
                False, None, 'tool_not_allowed',
                'Инструмент не разрешён для узла агента.',
            ))
            return _Result(KIND_CONTINUE)
        call = self._call_tool(ctx, node_id, tool_name, arguments, data)
        if call.blocked:
            if call.result is not None:
                self._store_tool_result(ctx, node_id, tool_name, call.result)
            self._node_finished(ctx, node_id, 'llm', 'blocked', node_t0)
            return call.outcome
        if ctx.elapsed_ms() >= _int(self.settings.get('timeout_ms'), 60000):
            self._node_finished(ctx, node_id, 'llm', 'budget_exceeded', node_t0)
            return self._budget_result('timeout_ms', node_id=node_id)
        self._store_tool_result(ctx, node_id, tool_name, call.result)
        return _Result(KIND_CONTINUE)

    def _store_tool_result(self, ctx, node_id, tool_name, result):
        st = ctx.state
        limit = self.event_text_limit
        record = {
            'node_id': node_id,
            'tool_name': tool_name,
            'ok': bool(result.ok),
            'output': mask_secrets(result.output, max_length=limit) if result.ok else None,
            'error_code': result.error_code or None,
            'error_message': mask_secrets(result.error_message or '', max_length=limit),
            'duration_ms': result.duration_ms,
            'attempts': result.attempts,
        }
        st['tool_results'].append(record)
        observation = {
            'tool': tool_name,
            'ok': bool(result.ok),
            'error_code': (result.error_code or 'tool_error') if not result.ok else None,
            'error_message': result.error_message or '',
        }
        if result.ok:
            observation['output'] = result.output
            st['vars']['last_output'] = _json_safe(result.output)
        else:
            st['vars']['last_output'] = {
                'error_code': observation['error_code'],
                'error_message': observation['error_message'],
            }
        text = _safe_text(_as_text(observation), MAX_OBSERVATION_TEXT)
        st['messages'].append({
            'role': 'user',
            'content': 'Наблюдение инструмента ' + (tool_name or '') + ': ' + text,
        })

    def _tool_flags(self, data, tool_name):
        spec = self.tool_specs.get(tool_name)

        def flag(name):
            if data.get(name):
                return True
            if spec is None:
                return False
            if isinstance(spec, dict):
                return bool(spec.get(name))
            return bool(getattr(spec, name, False))

        return {
            'dangerous': flag('dangerous'),
            'requires_approval': flag('requires_approval'),
            'idempotent': flag('idempotent'),
        }

    def _call_tool(self, ctx, node_id, tool_name, arguments, data):
        st = ctx.state
        flags = self._tool_flags(data, tool_name)
        gates = self._guardrails_for(node_id, 'tool')
        if gates:
            for gid, gdata in gates:
                decision = check_tool_call(tool_name, flags, gdata)
                if not decision.allowed:
                    return _ToolCall(
                        blocked=True,
                        outcome=self._guardrail_result(ctx, node_id, decision, 'tool', gid),
                    )
        else:
            decision = check_tool_call(tool_name, flags, None)
            if not decision.allowed:
                return _ToolCall(
                    blocked=True,
                    outcome=self._guardrail_result(ctx, node_id, decision, 'tool', None),
                )
        retries = _int(data.get('retries'), _int(self.settings.get('retries'), 1))
        max_attempts = 1 + max(0, retries)
        timeout_ms = _int(data.get('timeout_ms'), _int(self.settings.get('timeout_ms'), 60000))
        idempotent = flags['idempotent']
        args_masked = mask_secrets(arguments, max_length=self.event_text_limit)
        attempt = 0
        while True:
            attempt += 1
            ctx.emit('tool.called', node_id, {
                'tool_name': tool_name,
                'arguments': args_masked,
                'attempt': attempt,
            })
            t0 = self._clock()
            if self.tool_call is None:
                raw = _ToolOutcome(
                    False, None, 'tool_unavailable',
                    'Инструмент не подключён к рантайму.',
                )
            else:
                try:
                    raw = self._as_tool_outcome(
                        self.tool_call(tool_name, arguments, timeout_ms),
                    )
                except Exception as exc:
                    raw = self._tool_exception_outcome(exc)
            duration = _ms(self._clock() - t0)
            if not raw.duration_ms:
                raw.duration_ms = duration
            raw.attempts = attempt
            st['budgets']['tool_calls'] = int(st['budgets'].get('tool_calls', 0) or 0) + 1
            if raw.ok:
                blocked = self._check_output_guardrails(ctx, node_id, raw.output)
                if blocked is not None:
                    safe = _ToolOutcome(
                        False, None, CODE_GUARDRAIL_BLOCKED,
                        'Результат инструмента заблокирован ограждением.',
                        duration, attempt,
                    )
                    ctx.emit('tool.result', node_id, self._tool_result_payload(tool_name, safe))
                    return _ToolCall(blocked=True, outcome=blocked, result=safe)
                ctx.emit('tool.result', node_id, self._tool_result_payload(tool_name, raw))
                return _ToolCall(result=raw)
            ctx.emit('tool.result', node_id, self._tool_result_payload(tool_name, raw))
            if not idempotent or not self._is_transient(raw) or attempt >= max_attempts:
                return _ToolCall(result=raw)
            delay = (self.retry_backoff_ms * (2 ** (attempt - 1))) / 1000.0
            if delay > 0:
                ctx.sleep(delay)

    def _as_tool_outcome(self, value):
        if value is None:
            return _ToolOutcome(False, None, 'tool_error', 'Инструмент вернул пустой результат.')
        ok = bool(getattr(value, 'ok', False))
        transient = bool(
            getattr(value, 'transient', False) or getattr(value, 'retryable', False)
        )
        return _ToolOutcome(
            ok=ok,
            output=getattr(value, 'output', None),
            error_code=str(getattr(value, 'error_code', None) or ''),
            error_message=str(getattr(value, 'error_message', '') or ''),
            duration_ms=_int(getattr(value, 'duration_ms', 0)),
            attempts=_int(getattr(value, 'attempts', 1), 1),
            transient=transient,
        )

    def _tool_exception_outcome(self, exc):
        if isinstance(exc, TimeoutError):
            return _ToolOutcome(
                False, None, 'timeout', _safe_text(str(exc) or 'Таймаут инструмента.'), 0, 1, True,
            )
        return _ToolOutcome(False, None, 'tool_error', _safe_text(str(exc)), 0, 1, False)

    def _is_transient(self, outcome):
        if outcome.ok:
            return False
        return bool(outcome.transient) or (outcome.error_code or '') in TRANSIENT_ERROR_CODES

    def _tool_result_payload(self, tool_name, result):
        limit = self.event_text_limit
        return {
            'tool_name': tool_name,
            'ok': bool(result.ok),
            'status': 'ok' if result.ok else 'error',
            'duration_ms': result.duration_ms,
            'attempts': result.attempts,
            'error_code': result.error_code or None,
            'error_message': mask_secrets(result.error_message or '', max_length=limit),
            'output': mask_secrets(result.output, max_length=limit) if result.ok else None,
        }
