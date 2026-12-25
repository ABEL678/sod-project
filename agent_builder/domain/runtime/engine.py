"""Пошаговый детерминированный движок графа (волна 5A, шаги 5.2–5.6).

Чистый домен (только stdlib): движок не пишет в БД, не ходит в сеть и не
импортирует Django/ORM/Celery. Всё внешнее внедряется вызывающей стороной
(волна 5B):

* ``llm_call(messages, *, model, json_mode) -> LLMCallResult-подобный``
  (атрибуты ``text``, ``model``, ``prompt_tokens``, ``completion_tokens``,
  ``cost_estimate``; ошибка — исключение с необязательным ``.code``);
* ``tool_call(name, arguments, timeout_ms) -> ToolResult-подобный``
  (``ok``, ``output``, ``error_code``, ``error_message``, ``duration_ms``;
  опционально ``transient``/``retryable``; исключение ``TimeoutError`` —
  транзиентный сбой);
* ``clock() -> float`` (секунды; по умолчанию ``time.monotonic``) и
  ``sleep(seconds)`` (по умолчанию ``time.sleep``; в тестах — без пауз);
* ``tool_specs`` — необязательный словарь ``имя -> объект/dict`` с флагами
  ``idempotent``, ``dangerous``, ``requires_approval`` (флаги узла графа
  объединяются по ИЛИ с флагами спецификации).

Жизненный цикл: ``engine.start(input) -> state`` (статус ``queued`` →
``running``, ``current_node = start``); далее драйвер вызывает
``engine.step(state) -> StepOutcome`` до ``kind != 'continue'``. Движок
возвращает новое состояние (входное не изменяется) и события шага; после
каждого шага драйвер сохраняет чекпоинт (``state_to_json``).

Разделение по модулям: ``common.py`` (константы/хелперы), ``statuses.py``
(машина статусов), ``conditions.py`` (условия router), ``state.py``
(чекпоинт), ``outcome.py`` (StepOutcome), ``agent.py`` (LLM/agent/handoff),
``tooling.py`` (вызов инструментов), ``engine.py`` (этот класс).
"""

from __future__ import annotations

import copy
import time

from ..graph_schema import GraphSchemaError, normalize_graph
from ..guardrails import check_input, check_output
from ..masking import DEFAULT_MAX_LENGTH as MASKING_MAX_LENGTH, mask_secrets
from .agent import _AgentMixin
from .common import (
    AGENT_ACTIONS,
    AGENT_PROTOCOL_VERSION,
    CODE_BUDGET_EXCEEDED,
    CODE_GUARDRAIL_BLOCKED,
    CODE_NO_MATCHING_EDGE,
    DEFAULT_RETRY_BACKOFF_MS,
    HUMAN_DECISIONS,
    TRANSIENT_ERROR_CODES,
    WORKFLOW_COUNTED_TYPES,
    GraphRuntimeError,
    _as_text,
    _int,
    _json_safe,
    _Result,
    _StepContext,
)
from .context import ExecutionContext
from .conditions import ConditionError, evaluate_condition
from .outcome import (
    KIND_BUDGET_EXCEEDED,
    KIND_CONTINUE,
    KIND_FAILED,
    KIND_FINISHED,
    KIND_GUARDRAIL_BLOCKED,
    KIND_PAUSED_HUMAN,
    STATUS_BY_KIND,
    StepOutcome,
)
from .state import initial_state, restore_state
from .statuses import STATUS_RUNNING, InvalidTransition, transition
from .tooling import _ToolMixin

__all__ = [
    'RuntimeEngine',
    'GraphRuntimeError',
    'StepOutcome',
    'DEFAULT_RETRY_BACKOFF_MS',
    'TRANSIENT_ERROR_CODES',
    'AGENT_PROTOCOL_VERSION',
    'AGENT_ACTIONS',
    'apply_human_decision',
    'HUMAN_DECISIONS',
]


def _normalize_decision(decision):
    if isinstance(decision, str):
        decision = {'decision': decision}
    if not isinstance(decision, dict):
        raise ValueError('Решение человека должно быть строкой или словарём.')
    name = decision.get('decision') or decision.get('action')
    if not isinstance(name, str) or name.strip().lower() not in HUMAN_DECISIONS:
        raise ValueError(
            'Неизвестное решение человека: ожидается approve, reject или edit.',
        )
    return name.strip().lower(), decision


def apply_human_decision(state, decision):
    """Применить решение человека к состоянию в ``paused_human`` (чисто).

    ``decision`` — строка ``approve``/``reject``/``edit`` или dict
    ``{"decision": ..., "data": {...}, "actor": "...", "comment": "..."}``.

    * ``approve`` — статус ``paused_human`` → ``running``, ``current_node``
      становится ``pending_human.next_node`` (продолжение со следующего шага),
      данные запроса сохраняются в ``vars['last_output']`` и
      ``vars['human_result_<node>']``;
    * ``edit`` — то же, но данные заменяются ``decision['data']`` (или
      ``decision['edited']``);
    * ``reject`` — статус ``paused_human`` → ``failed``, код
      ``human_rejected``; решение сохраняется в ``human_decisions`` и
      ``output``.

    Возвращает НОВОЕ состояние (входное не изменяется). Следующий шаг —
    ``engine.step(state)`` (для approve/edit). Для не-paused_human состояния —
    :class:`InvalidTransition`; для неизвестного решения — ``ValueError``.
    """
    work = restore_state(state)
    if work.get('status') != 'paused_human':
        raise InvalidTransition(work.get('status'), 'running')
    pending = work.get('pending_human')
    if not isinstance(pending, dict):
        raise ValueError('В состоянии нет ожидающего запроса pending_human.')
    name, payload = _normalize_decision(decision)
    node_id = pending.get('node_id') or ''
    original_data = copy.deepcopy(pending.get('data'))
    if name == 'edit':
        if 'data' in payload:
            edited = copy.deepcopy(payload.get('data'))
        elif 'edited' in payload:
            edited = copy.deepcopy(payload.get('edited'))
        else:
            raise ValueError('Для решения edit нужны данные в decision.data.')
    else:
        edited = original_data
    record = {
        'node_id': node_id,
        'decision': name,
        'data': edited if name != 'reject' else original_data,
        'actor': payload.get('actor') or '',
        'comment': str(payload.get('comment') or ''),
    }
    work.setdefault('human_decisions', []).append(record)
    work['pending_human'] = None
    if name == 'reject':
        work['status'] = transition('paused_human', 'failed')
        work['error_code'] = 'human_rejected'
        work['error_message'] = 'Человек отклонил запрос.'
        work['output'] = {
            'decision': 'reject',
            'data': _json_safe(original_data),
        }
        work['current_node'] = None
        return work
    work['status'] = transition('paused_human', STATUS_RUNNING)
    variables = work.setdefault('vars', {})
    variables[f'human_result_{node_id}'] = copy.deepcopy(edited)
    variables['last_output'] = copy.deepcopy(edited)
    if 'answer' in variables:
        variables['answer'] = copy.deepcopy(edited)
    variables['human_decision'] = name
    work['current_node'] = pending.get('next_node')
    return work


class RuntimeEngine(_AgentMixin, _ToolMixin):
    """Интерпретатор графа: ``start(input)`` + ``step(state) -> StepOutcome``."""

    def __init__(
        self,
        graph_json,
        *,
        llm_call=None,
        tool_call=None,
        clock=None,
        sleep=None,
        tool_specs=None,
        retry_backoff_ms=DEFAULT_RETRY_BACKOFF_MS,
        event_text_limit=MASKING_MAX_LENGTH,
        context=None,
    ):
        try:
            graph = normalize_graph(graph_json)
        except GraphSchemaError as exc:
            raise GraphRuntimeError(exc.code, exc.message) from exc
        self.graph = graph
        self.mode = graph['mode']
        self.settings = graph['settings']
        self.nodes = {node['id']: node for node in graph['nodes']}
        self.edges = graph['edges']
        self.outgoing = {}
        for edge in self.edges:
            self.outgoing.setdefault(edge['source'], []).append(edge)
        starts = [n['id'] for n in graph['nodes'] if n['type'] == 'start']
        if not starts:
            raise GraphRuntimeError('missing_start', 'В графе нет узла start.')
        if len(starts) > 1:
            raise GraphRuntimeError(
                'multiple_start', 'В графе должен быть ровно один узел start.',
            )
        self.start_node = starts[0]
        self.llm_call = llm_call
        self.tool_call = tool_call
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self.tool_specs = tool_specs or {}
        self.retry_backoff_ms = retry_backoff_ms
        self.event_text_limit = event_text_limit
        # Контекст внешнего запуска (К7): от source зависит доступность
        # инструментов; в state-чекпоинт контекст не пишется.
        self.context = context if context is not None else ExecutionContext()
        order = {node['id']: index for index, node in enumerate(graph['nodes'])}
        self._ancestors = {
            node_id: self._compute_ancestors(node_id, order)
            for node_id in self.nodes
        }

    # ------------------------------------------------------------------
    # Публичный API
    # ------------------------------------------------------------------
    def start(self, input=None):
        """Создать начальное состояние и перевести ``queued`` → ``running``."""
        state = initial_state(self.graph, self.start_node, input)
        state['status'] = transition(state['status'], STATUS_RUNNING)
        return state

    def step(self, state):
        """Выполнить одно действие над состоянием; вернуть :class:`StepOutcome`."""
        work = restore_state(state)
        if work.get('status') != STATUS_RUNNING:
            raise InvalidTransition(work.get('status'), STATUS_RUNNING)
        events = []
        t0 = self._clock()
        ctx = _StepContext(self, work, events, t0)
        result = self._run_step(ctx)
        work['budgets']['elapsed_ms'] = int(
            work['budgets'].get('elapsed_ms', 0) or 0,
        ) + int(round(max(0.0, self._clock() - t0) * 1000))
        target_status = STATUS_BY_KIND[result.kind]
        if work['status'] != target_status:
            work['status'] = transition(work['status'], target_status)
        if result.kind == KIND_CONTINUE:
            work['error_code'] = ''
            work['error_message'] = ''
        elif result.kind == KIND_FINISHED:
            work['error_code'] = ''
            work['error_message'] = ''
            if not work.get('output'):
                work['output'] = self._final_output(work)
        else:
            work['error_code'] = result.code
            work['error_message'] = result.message
            if result.kind == KIND_BUDGET_EXCEEDED:
                work['output'] = self._partial_output(work)
        if result.kind not in (KIND_CONTINUE, KIND_PAUSED_HUMAN):
            payload = {
                'status': work['status'],
                'duration_ms': work['budgets']['elapsed_ms'],
                'tokens_in': work['budgets'].get('tokens_in', 0),
                'tokens_out': work['budgets'].get('tokens_out', 0),
                'total_tokens': work['budgets'].get('tokens', 0),
                'cost_estimate': work['budgets'].get('cost'),
                'error_code': result.code or '',
                'steps': work.get('steps', 0),
            }
            for key in ('limit', 'rule', 'stage'):
                if result.details.get(key) is not None:
                    payload[key] = result.details[key]
            ctx.emit('run.finished', None, payload)
        return StepOutcome(
            kind=result.kind,
            state=work,
            events=events,
            code=result.code,
            message=result.message,
            details=dict(result.details),
        )

    # ------------------------------------------------------------------
    # Внутренности шага
    # ------------------------------------------------------------------
    def _run_step(self, ctx):
        st = ctx.state
        if not st.get('started'):
            st['started'] = True
            ctx.emit('run.started', None, {
                'mode': self.mode,
                'graph_id': self.graph.get('id'),
            })
        node_id = st.get('current_node')
        if node_id is None:
            return _Result(KIND_FINISHED)
        node = self.nodes.get(node_id)
        if node is None:
            return _Result(
                KIND_FAILED, 'unknown_node',
                f'Узел {node_id!r} отсутствует в графе.',
                {'node_id': node_id},
            )
        ntype = node['type']
        timeout_ms = _int(self.settings.get('timeout_ms'), 60000)
        if ctx.elapsed_ms() >= timeout_ms:
            return self._budget_result('timeout_ms', node_id=node_id)
        if self.mode == 'workflow' and ntype in WORKFLOW_COUNTED_TYPES:
            max_steps = _int(self.settings.get('max_steps'), 20)
            if int(st.get('steps', 0)) >= max_steps:
                return self._budget_result('max_steps', node_id=node_id)
            st['steps'] = int(st.get('steps', 0)) + 1
        agent_loop = ntype == 'llm' and self.mode in ('agent', 'multi-agent')
        entering = True
        if agent_loop:
            agent = st.get('agent') or {}
            entering = agent.get('node_id') != node_id
        if entering:
            ctx.emit('node.started', node_id, {'node_type': ntype})
        node_t0 = self._clock()
        if ntype == 'start':
            self._node_finished(ctx, node_id, ntype, 'ok', node_t0)
            return self._advance(ctx, node)
        if ntype == 'end':
            return self._run_end(ctx, node, node_t0)
        if ntype == 'router':
            return self._run_router(ctx, node, node_t0)
        if ntype == 'memory':
            return self._run_memory(ctx, node, node_t0)
        if ntype == 'guardrail':
            return self._run_guardrail(ctx, node, node_t0)
        if ntype == 'tool':
            return self._run_tool_node(ctx, node, node_t0)
        if ntype == 'human-in-the-loop':
            return self._run_human(ctx, node)
        if ntype == 'llm':
            if agent_loop:
                return self._run_agent_iteration(ctx, node, node_t0)
            return self._run_workflow_llm(ctx, node, node_t0)
        return _Result(
            KIND_FAILED, 'unknown_node_type',
            f'Узел {node_id!r}: тип {ntype!r} не поддерживается рантаймом.',
            {'node_id': node_id},
        )

    def _compute_ancestors(self, node_id, order):
        reverse = {}
        for edge in self.edges:
            reverse.setdefault(edge['target'], []).append(edge['source'])
        seen = set()
        stack = [node_id]
        while stack:
            current = stack.pop()
            for source in reverse.get(current, ()):
                if source not in seen and source in self.nodes:
                    seen.add(source)
                    stack.append(source)
        return sorted(seen, key=lambda item: order.get(item, 0))

    def _guardrails_for(self, node_id, stage):
        result = []
        for gid in self._ancestors.get(node_id, ()):
            gnode = self.nodes.get(gid)
            if not gnode or gnode['type'] != 'guardrail':
                continue
            gdata = gnode.get('data') or {}
            if (gdata.get('stage') or 'input') == stage:
                result.append((gid, gdata))
        return result

    def _budget_result(self, limit, *, node_id=None, message=None):
        details = {'limit': limit}
        if node_id:
            details['node_id'] = node_id
        return _Result(
            KIND_BUDGET_EXCEEDED, CODE_BUDGET_EXCEEDED,
            message or f'Исчерпан лимит {limit}.', details,
        )

    def _guardrail_result(self, ctx, node_id, decision, stage, guardrail_id):
        payload = {
            'rule': decision.rule,
            'reason': decision.reason,
            'stage': stage,
            'code': decision.code or CODE_GUARDRAIL_BLOCKED,
        }
        if guardrail_id:
            payload['guardrail_node_id'] = guardrail_id
        ctx.emit('guardrail.triggered', node_id, payload)
        details = {'rule': decision.rule, 'stage': stage}
        if guardrail_id:
            details['guardrail_node_id'] = guardrail_id
        return _Result(
            KIND_GUARDRAIL_BLOCKED,
            decision.code or CODE_GUARDRAIL_BLOCKED,
            decision.reason or 'Сработало ограждение.',
            details,
        )

    def _check_output_guardrails(self, ctx, node_id, value):
        text = _as_text(value)
        for gid, gdata in self._guardrails_for(node_id, 'output'):
            decision = check_output(text, gdata)
            if not decision.allowed:
                return self._guardrail_result(ctx, node_id, decision, 'output', gid)
        return None

    def _node_finished(self, ctx, node_id, ntype, status, node_t0, extra=None):
        payload = {
            'node_type': ntype,
            'status': status,
            'duration_ms': int(round(max(0.0, self._clock() - node_t0) * 1000)),
        }
        if extra:
            payload.update(extra)
        ctx.emit('node.finished', node_id, payload)

    def _advance(self, ctx, node, *, allow_finish=False):
        st = ctx.state
        edges = self.outgoing.get(node['id'], [])
        if not edges:
            if allow_finish:
                st['current_node'] = None
                return _Result(KIND_FINISHED)
            return _Result(
                KIND_FAILED, CODE_NO_MATCHING_EDGE,
                f'У узла {node["id"]!r} нет исходящего ребра.',
                {'node_id': node['id']},
            )
        st['current_node'] = edges[0]['target']
        return _Result(KIND_CONTINUE)

    def _final_output(self, state):
        variables = state.get('vars') or {}
        if 'answer' in variables:
            return {'answer': _json_safe(variables['answer'])}
        return {'result': _json_safe(variables.get('last_output'))}

    def _partial_output(self, state):
        variables = state.get('vars') or {}
        return {
            'partial': True,
            'answer': _json_safe(variables.get('answer')),
            'last_output': _json_safe(variables.get('last_output')),
            'tool_results_count': len(state.get('tool_results') or []),
        }

    # ------------------------------------------------------------------
    # Узлы
    # ------------------------------------------------------------------
    def _run_end(self, ctx, node, node_t0):
        st = ctx.state
        st['output'] = self._final_output(st)
        st['current_node'] = None
        self._node_finished(ctx, node['id'], 'end', 'ok', node_t0)
        return _Result(KIND_FINISHED)

    def _run_router(self, ctx, node, node_t0):
        st = ctx.state
        edges = self.outgoing.get(node['id'], [])
        for edge in edges:
            condition = edge.get('condition')
            try:
                matched = evaluate_condition(condition, st.get('vars') or {})
            except ConditionError as exc:
                self._node_finished(ctx, node['id'], 'router', 'error', node_t0)
                return _Result(
                    KIND_FAILED, 'invalid_condition',
                    _as_text(str(exc)),
                    {'node_id': node['id'], 'edge_id': edge.get('id')},
                )
            if matched:
                st['current_node'] = edge['target']
                self._node_finished(ctx, node['id'], 'router', 'ok', node_t0)
                return _Result(KIND_CONTINUE)
        self._node_finished(ctx, node['id'], 'router', 'error', node_t0)
        return _Result(
            KIND_FAILED, CODE_NO_MATCHING_EDGE,
            f'У router {node["id"]!r} нет подходящего исходящего ребра.',
            {'node_id': node['id']},
        )

    def _run_memory(self, ctx, node, node_t0):
        st = ctx.state
        data = node.get('data') or {}
        key = str(data.get('key') or '')
        operation = str(data.get('operation') or 'read')
        memory = st.setdefault('memory', {})
        variables = st.setdefault('vars', {})
        if not key:
            self._node_finished(ctx, node['id'], 'memory', 'error', node_t0)
            return _Result(
                KIND_FAILED, 'missing_memory_key',
                f'У узла memory {node["id"]!r} не задан key.', {'node_id': node['id']},
            )
        if operation in ('write', 'append'):
            value = data['value'] if 'value' in data else variables.get('last_output')
            if operation == 'write':
                memory[key] = _json_safe(value)
            else:
                bucket = memory.get(key)
                if not isinstance(bucket, list):
                    bucket = []
                    memory[key] = bucket
                bucket.append(_json_safe(value))
            variables[f'memory_{key}'] = copy.deepcopy(memory[key])
        else:
            value = _json_safe(memory.get(key))
            variables[key] = value
            variables['last_output'] = copy.deepcopy(value)
        self._node_finished(ctx, node['id'], 'memory', 'ok', node_t0)
        return self._advance(ctx, node)

    def _input_text(self, state):
        data = state.get('input')
        if isinstance(data, str):
            return data
        if isinstance(data, dict):
            for key in ('query', 'text', 'message', 'prompt'):
                value = data.get(key)
                if isinstance(value, str):
                    return value
        return _as_text(data)

    def _run_guardrail(self, ctx, node, node_t0):
        st = ctx.state
        node_id = node['id']
        data = node.get('data') or {}
        stage = str(data.get('stage') or 'input')
        if stage == 'tool':
            # Правила stage='tool' применяются в точке вызова инструмента.
            self._node_finished(ctx, node_id, 'guardrail', 'ok', node_t0)
            return self._advance(ctx, node)
        if stage == 'output':
            decision = check_output(
                _as_text((st.get('vars') or {}).get('last_output')), data,
            )
        else:
            stage = 'input'
            decision = check_input(self._input_text(st), data)
        if not decision.allowed:
            blocked = self._guardrail_result(ctx, node_id, decision, stage, node_id)
            self._node_finished(ctx, node_id, 'guardrail', 'blocked', node_t0)
            return blocked
        self._node_finished(ctx, node_id, 'guardrail', 'ok', node_t0)
        return self._advance(ctx, node)

    def _run_human(self, ctx, node):
        st = ctx.state
        node_id = node['id']
        data = node.get('data') or {}
        variables = st.get('vars') or {}
        edges = self.outgoing.get(node_id, [])
        next_node = edges[0]['target'] if edges else None
        default_data = variables.get('last_output')
        if default_data is None:
            default_data = st.get('input')
        options = data.get('options')
        pending = {
            'node_id': node_id,
            'message': str(data.get('message') or ''),
            'options': list(options) if isinstance(options, (list, tuple)) else [],
            'data': _json_safe(default_data),
            'next_node': next_node,
            'requested_at_step': st.get('steps', 0),
            'approval_timeout_ms': data.get('approval_timeout_ms'),
        }
        st['pending_human'] = pending
        ctx.emit('human.requested', node_id, {
            'message': mask_secrets(
                pending['message'], max_length=MASKING_MAX_LENGTH,
            ),
            'options': pending['options'],
        })
        return _Result(KIND_PAUSED_HUMAN)
