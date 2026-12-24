"""LLM-узлы, цикл agent и handoff multi-agent (миксин движка, волна 5A)."""

from __future__ import annotations

import copy
import json
import re
from decimal import Decimal, InvalidOperation

from ..masking import mask_secrets
from .common import (
    AGENT_ACTIONS,
    CODE_INVALID_HANDOFF,
    MASK_LIMIT,
    MISSING,
    _as_text,
    _int,
    _json_safe,
    _lookup,
    _ms,
    _Result,
    _safe_text,
)
from .outcome import KIND_BUDGET_EXCEEDED, KIND_CONTINUE, KIND_FAILED

_PLACEHOLDER_RE = re.compile(r'\{\{\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\}\}')


def _parse_agent_action(text):
    """Разобрать JSON-действие агента; вернуть ``(dict|None, ошибка)``."""
    raw = (text or '').strip()
    if raw.startswith('```'):
        lines = raw.splitlines()
        if lines and lines[0].strip().startswith('```'):
            lines = lines[1:]
        if lines and lines[-1].strip() == '```':
            lines = lines[:-1]
        raw = '\n'.join(lines).strip()
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None, 'LLM вернул не-JSON (ожидается JSON-действие агента).'
    if not isinstance(data, dict):
        return None, 'JSON-действие агента должно быть объектом.'
    action = data.get('action')
    if not isinstance(action, str) or action not in AGENT_ACTIONS:
        return None, "Поле action должно быть 'tool', 'finish' или 'handoff'."
    return data, ''


class _AgentMixin:
    """Методы движка для узлов llm (workflow/agent/multi-agent)."""

    def _render_prompt(self, template, state):
        variables = state.get('vars') or {}

        def replace(match):
            value = _lookup(variables, match.group(1))
            if value is MISSING:
                return match.group(0)
            return _as_text(value)

        return _PLACEHOLDER_RE.sub(replace, template)

    def _user_content(self, data, state, extra=None):
        prompt = self._render_prompt(str(data.get('prompt') or ''), state)
        parts = [prompt]
        state_input = state.get('input')
        if state_input not in (None, {}, ''):
            parts.append('Вход:\n' + _as_text(state_input))
        if extra:
            parts.append(extra)
        return '\n\n'.join(part for part in parts if part)

    def _run_workflow_llm(self, ctx, node, node_t0):
        st = ctx.state
        node_id = node['id']
        data = node.get('data') or {}
        messages = []
        if data.get('system_prompt'):
            messages.append({'role': 'system', 'content': str(data['system_prompt'])})
        user_content = self._user_content(data, st)
        messages.append({'role': 'user', 'content': user_content})
        raw, failure = self._call_llm(ctx, node_id, data, messages, json_mode=False)
        if failure is not None:
            if raw is not None:
                partial_text = getattr(raw, 'text', None)
                st['vars']['last_output'] = '' if partial_text is None else str(partial_text)
            status = 'budget_exceeded' if failure.kind == KIND_BUDGET_EXCEEDED else 'error'
            self._node_finished(ctx, node_id, 'llm', status, node_t0)
            return failure
        text = getattr(raw, 'text', None)
        text = '' if text is None else str(text)
        blocked = self._check_output_guardrails(ctx, node_id, text)
        if blocked is not None:
            self._node_finished(ctx, node_id, 'llm', 'blocked', node_t0)
            return blocked
        st['messages'].append({'role': 'user', 'content': user_content})
        st['messages'].append({'role': 'assistant', 'content': text})
        st['vars']['last_output'] = text
        self._node_finished(ctx, node_id, 'llm', 'ok', node_t0)
        return self._advance(ctx, node)

    def _run_agent_iteration(self, ctx, node, node_t0):
        st = ctx.state
        node_id = node['id']
        data = node.get('data') or {}
        agent = st.get('agent')
        if not isinstance(agent, dict) or agent.get('node_id') != node_id:
            st['agent'] = {'node_id': node_id, 'iterations': 0}
            handoff = (st.get('vars') or {}).pop('handoff', None)
            extra = None
            if isinstance(handoff, dict):
                extra = (
                    f'Передано от {handoff.get("from")} по порту {handoff.get("port")}:\n'
                    + _as_text(handoff.get('payload'))
                )
            st['messages'].append({
                'role': 'user',
                'content': self._user_content(data, st, extra),
            })
            agent = st['agent']
        max_steps = _int(self.settings.get('max_steps'), 20)
        if int(st.get('steps', 0)) >= max_steps:
            self._node_finished(ctx, node_id, 'llm', 'budget_exceeded', node_t0)
            return self._budget_result('max_steps', node_id=node_id)
        st['steps'] = int(st.get('steps', 0)) + 1
        agent['iterations'] = int(agent.get('iterations', 0)) + 1
        messages = copy.deepcopy(st['messages'])
        raw, failure = self._call_llm(ctx, node_id, data, messages, json_mode=True)
        if failure is not None:
            if raw is not None:
                partial_text = getattr(raw, 'text', None)
                partial_text = '' if partial_text is None else str(partial_text)
                st['messages'].append({'role': 'assistant', 'content': partial_text})
                st['vars']['last_output'] = partial_text
            status = 'budget_exceeded' if failure.kind == KIND_BUDGET_EXCEEDED else 'error'
            self._node_finished(ctx, node_id, 'llm', status, node_t0)
            return failure
        text = getattr(raw, 'text', None)
        text = '' if text is None else str(text)
        blocked = self._check_output_guardrails(ctx, node_id, text)
        if blocked is not None:
            self._node_finished(ctx, node_id, 'llm', 'blocked', node_t0)
            return blocked
        st['messages'].append({'role': 'assistant', 'content': text})
        action, error = _parse_agent_action(text)
        if error:
            self._node_finished(ctx, node_id, 'llm', 'error', node_t0)
            return _Result(
                KIND_FAILED, 'invalid_agent_output', error, {'node_id': node_id},
            )
        name = action.get('action')
        if name == 'finish':
            answer = action.get('answer')
            if answer is None:
                answer = action.get('text')
            st['vars']['answer'] = _json_safe(answer)
            st['vars']['last_output'] = _json_safe(answer)
            st['agent'] = None
            self._node_finished(ctx, node_id, 'llm', 'ok', node_t0, {'action': 'finish'})
            return self._advance(ctx, node, allow_finish=True)
        if name == 'handoff':
            return self._agent_handoff(ctx, node, action, node_t0)
        return self._agent_tool(ctx, node, action, node_t0)

    def _agent_handoff(self, ctx, node, action, node_t0):
        st = ctx.state
        node_id = node['id']
        data = node.get('data') or {}
        target = action.get('target')
        if not isinstance(target, str) or not target.strip():
            target = action.get('to')
        if not isinstance(target, str) or not target.strip():
            target = ''
        port = action.get('port')
        if port is not None and not isinstance(port, str):
            port = str(port)
        payload = action.get('payload')
        if payload is None:
            payload = action.get('data')

        def invalid(message):
            self._node_finished(ctx, node_id, 'llm', 'error', node_t0, {'action': 'handoff'})
            return _Result(
                KIND_FAILED, CODE_INVALID_HANDOFF, message,
                {'node_id': node_id, 'target': target, 'port': port},
            )

        if self.mode != 'multi-agent':
            return invalid(
                'Передача управления (handoff) допустима только в режиме multi-agent.',
            )
        if not target or target not in self.nodes:
            return invalid('Получатель handoff не указан или отсутствует в графе.')
        if not self._declared_handoff_ok(data, target, port):
            return invalid(
                f'Передача управления узлу {target!r} не объявлена в портах handoff.',
            )
        max_handoffs = _int(self.settings.get('max_handoffs'), 5)
        if len(st.get('handoffs') or []) >= max_handoffs:
            self._node_finished(ctx, node_id, 'llm', 'budget_exceeded', node_t0,
                                {'action': 'handoff'})
            return self._budget_result('max_handoffs', node_id=node_id)
        record = {
            'from': node_id,
            'to': target,
            'port': port,
            'payload': mask_secrets(payload, max_length=MASK_LIMIT),
            'step': st.get('steps', 0),
        }
        st['handoffs'].append(record)
        st['vars']['handoff'] = {
            'from': node_id,
            'port': port,
            'payload': _json_safe(payload),
        }
        st['vars']['last_output'] = _json_safe(payload)
        st['agent'] = None
        st['current_node'] = target
        self._node_finished(ctx, node_id, 'llm', 'ok', node_t0, {'action': 'handoff'})
        ctx.emit('handoff', node_id, copy.deepcopy(record))
        return _Result(KIND_CONTINUE)

    def _declared_handoff_ok(self, data, target, port):
        handoffs = data.get('handoffs')
        if not isinstance(handoffs, (list, tuple)):
            return False
        for item in handoffs:
            if isinstance(item, str):
                item = {'target': item}
            if not isinstance(item, dict):
                continue
            item_target = item.get('target') or item.get('to')
            if item_target != target:
                continue
            item_port = item.get('port')
            if item_port is None or port is None or item_port == port:
                return True
        return False

    def _call_llm(self, ctx, node_id, data, messages, *, json_mode):
        st = ctx.state
        if self.llm_call is None:
            return None, _Result(
                KIND_FAILED, 'llm_not_configured',
                'LLM-вызов не подключён к рантайму.', {'node_id': node_id},
            )
        model = data.get('model') or ''
        t0 = self._clock()
        try:
            raw = self.llm_call(messages, model=model, json_mode=json_mode)
        except Exception as exc:  # ошибки адаптера: AIConfigError/LLMProviderError
            code = getattr(exc, 'code', None) or 'llm_error'
            return None, _Result(
                KIND_FAILED, str(code), _safe_text(str(exc)), {'node_id': node_id},
            )
        duration = _ms(self._clock() - t0)
        prompt_tokens = max(0, _int(getattr(raw, 'prompt_tokens', 0)))
        completion_tokens = max(0, _int(getattr(raw, 'completion_tokens', 0)))
        total = prompt_tokens + completion_tokens
        budgets = st['budgets']
        budgets['tokens_in'] = int(budgets.get('tokens_in', 0) or 0) + prompt_tokens
        budgets['tokens_out'] = int(budgets.get('tokens_out', 0) or 0) + completion_tokens
        budgets['tokens'] = int(budgets.get('tokens', 0) or 0) + total
        budgets['llm_calls'] = int(budgets.get('llm_calls', 0) or 0) + 1
        node_tokens = budgets.setdefault('node_tokens', {})
        node_tokens[node_id] = int(node_tokens.get(node_id, 0) or 0) + total
        cost_raw = getattr(raw, 'cost_estimate', None)
        cost_str = None
        if cost_raw is not None:
            try:
                cost_dec = Decimal(str(cost_raw))
            except (InvalidOperation, ValueError, TypeError):
                cost_dec = None
            if cost_dec is not None and cost_dec.is_finite():
                cost_str = str(cost_dec)
                current = Decimal(budgets['cost']) if budgets.get('cost') else Decimal('0')
                budgets['cost'] = str(current + cost_dec)
        ctx.emit('token.usage', node_id, {
            'model': getattr(raw, 'model', None) or model or '',
            'prompt_tokens': prompt_tokens,
            'completion_tokens': completion_tokens,
            'total_tokens': total,
            'cost_estimate': cost_str,
            'duration_ms': duration,
        })
        graph_max_tokens = _int(self.settings.get('max_tokens'), 100000)
        node_max_tokens = _int(data.get('max_tokens'), graph_max_tokens)
        overflow = None
        if int(budgets['tokens']) > graph_max_tokens:
            overflow = self._budget_result('max_tokens', node_id=node_id)
        elif int(node_tokens[node_id]) > node_max_tokens:
            overflow = self._budget_result(
                'max_tokens', node_id=node_id,
                message=f'Исчерпан лимит max_tokens узла {node_id!r}.',
            )
        elif self.settings.get('max_cost') is not None and budgets.get('cost') is not None:
            try:
                over_cost = Decimal(budgets['cost']) > Decimal(str(self.settings['max_cost']))
            except (InvalidOperation, ValueError):
                over_cost = False
            if over_cost:
                overflow = self._budget_result('max_cost', node_id=node_id)
        if overflow is None and ctx.elapsed_ms() >= _int(self.settings.get('timeout_ms'), 60000):
            overflow = self._budget_result('timeout_ms', node_id=node_id)
        return raw, overflow
