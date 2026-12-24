"""Fake-зависимости и графы для тестов доменного рантайма (волна 5A).

Только stdlib: без БД, сети и реальных пауз.
"""

from types import SimpleNamespace

from agent_builder.domain.runtime import RuntimeEngine


class FakeClock:
    """Управляемые часы: ``now`` в секундах, ``advance(ms)`` двигает время."""

    def __init__(self, start=0.0):
        self.now = float(start)

    def __call__(self):
        return self.now

    def advance(self, ms):
        self.now += ms / 1000.0


class FakeLLM:
    """Очередь ответов LLM; фиксирует вызовы и может двигать часы."""

    def __init__(self, replies, *, clock=None, tokens=(10, 5), cost=None,
                 latency_ms=10, model='fake-model'):
        self.replies = list(replies)
        self.calls = []
        self.clock = clock
        self.tokens = tokens
        self.cost = cost
        self.latency_ms = latency_ms
        self.model = model

    def __call__(self, messages, *, model, json_mode):
        self.calls.append({
            'messages': [dict(item) for item in messages],
            'model': model,
            'json_mode': json_mode,
        })
        if not self.replies:
            raise AssertionError('FakeLLM: очередь ответов исчерпана.')
        reply = self.replies.pop(0)
        if self.clock is not None:
            self.clock.advance(self.latency_ms)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, dict):
            return SimpleNamespace(**reply)
        return SimpleNamespace(
            text=reply,
            model=model or self.model,
            prompt_tokens=self.tokens[0],
            completion_tokens=self.tokens[1],
            latency_ms=self.latency_ms,
            cost_estimate=self.cost,
            cost_status='ok' if self.cost is not None else 'unknown',
        )


class FakeTool:
    """Очередь результатов инструмента; фиксирует вызовы (имя, аргументы, таймаут)."""

    def __init__(self, results, *, clock=None, on_call=None):
        self.results = list(results)
        self.calls = []
        self.clock = clock
        self.on_call = on_call

    def __call__(self, name, arguments, timeout_ms):
        self.calls.append({
            'name': name,
            'arguments': arguments,
            'timeout_ms': timeout_ms,
        })
        if self.on_call is not None:
            self.on_call()
        if not self.results:
            raise AssertionError('FakeTool: очередь результатов исчерпана.')
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def run_all(engine, state, *, max_steps=60):
    """Крутить ``engine.step`` до терминального/паузного исхода.

    Возвращает ``(outcome, events, state)``; события всех шагов склеены.
    """
    events = []
    outcome = None
    current = state
    for _ in range(max_steps):
        outcome = engine.step(current)
        events.extend(outcome.events)
        current = outcome.state
        if outcome.kind != 'continue':
            return outcome, events, current
    raise AssertionError('run_all: превышен предел шагов драйвера.')


def event_types(events):
    return [event['type'] for event in events]


def events_of(events, event_type):
    return [event for event in events if event['type'] == event_type]


def make_engine(graph, **kwargs):
    return RuntimeEngine(graph, **kwargs)


def start_engine(graph, inputs=None, **kwargs):
    engine = make_engine(graph, **kwargs)
    return engine, engine.start(inputs)


def graph_workflow_llm(prompt='Привет, {{name}}', settings=None, llm_data=None):
    data = {'model': 'm-1', 'prompt': prompt}
    if llm_data:
        data.update(llm_data)
    return {
        'schema_version': 1,
        'name': 'workflow-llm',
        'mode': 'workflow',
        'nodes': [
            {'id': 'start', 'type': 'start', 'data': {}},
            {'id': 'llm', 'type': 'llm', 'data': data},
            {'id': 'end', 'type': 'end', 'data': {}},
        ],
        'edges': [
            {'id': 'e1', 'source': 'start', 'target': 'llm'},
            {'id': 'e2', 'source': 'llm', 'target': 'end'},
        ],
        'settings': dict(settings or {}),
    }


def graph_router(edges=None, settings=None):
    if edges is None:
        edges = [
            {'id': 'e1', 'source': 'start', 'target': 'router'},
            {'id': 'e2', 'source': 'router', 'target': 'high',
             'condition': 'score > 0.8'},
            {'id': 'e3', 'source': 'router', 'target': 'low',
             'condition': 'default'},
        ]
    return {
        'schema_version': 1,
        'name': 'router',
        'mode': 'workflow',
        'nodes': [
            {'id': 'start', 'type': 'start', 'data': {}},
            {'id': 'router', 'type': 'router', 'data': {}},
            {'id': 'high', 'type': 'end', 'data': {}},
            {'id': 'low', 'type': 'end', 'data': {}},
        ],
        'edges': edges,
        'settings': dict(settings or {}),
    }


def graph_agent(tools=('search',), settings=None, handoffs=None, mode='agent',
                prompt='Ты агент.'):
    llm_data = {'model': 'm-1', 'prompt': prompt, 'tools': list(tools)}
    if handoffs is not None:
        llm_data['handoffs'] = handoffs
    return {
        'schema_version': 1,
        'name': 'agent',
        'mode': mode,
        'nodes': [
            {'id': 'start', 'type': 'start', 'data': {}},
            {'id': 'agent', 'type': 'llm', 'data': llm_data},
            {'id': 'end', 'type': 'end', 'data': {}},
        ],
        'edges': [
            {'id': 'e1', 'source': 'start', 'target': 'agent'},
            {'id': 'e2', 'source': 'agent', 'target': 'end'},
        ],
        'settings': dict(settings or {}),
    }


def graph_tool(tool_name='calc', tool_data=None, settings=None):
    data = {'tool_name': tool_name, 'input_schema': {'type': 'object'},
            'dangerous': False, 'requires_approval': False, 'idempotent': False}
    if tool_data:
        data.update(tool_data)
    return {
        'schema_version': 1,
        'name': 'tool',
        'mode': 'workflow',
        'nodes': [
            {'id': 'start', 'type': 'start', 'data': {}},
            {'id': 'tool', 'type': 'tool', 'data': data},
            {'id': 'end', 'type': 'end', 'data': {}},
        ],
        'edges': [
            {'id': 'e1', 'source': 'start', 'target': 'tool'},
            {'id': 'e2', 'source': 'tool', 'target': 'end'},
        ],
        'settings': dict(settings or {}),
    }


def graph_guardrail_before_llm(guard_data, settings=None):
    return {
        'schema_version': 1,
        'name': 'guard-llm',
        'mode': 'workflow',
        'nodes': [
            {'id': 'start', 'type': 'start', 'data': {}},
            {'id': 'guard', 'type': 'guardrail', 'data': dict(guard_data)},
            {'id': 'llm', 'type': 'llm',
             'data': {'model': 'm-1', 'prompt': 'Ответь на запрос.'}},
            {'id': 'end', 'type': 'end', 'data': {}},
        ],
        'edges': [
            {'id': 'e1', 'source': 'start', 'target': 'guard'},
            {'id': 'e2', 'source': 'guard', 'target': 'llm'},
            {'id': 'e3', 'source': 'llm', 'target': 'end'},
        ],
        'settings': dict(settings or {}),
    }


def graph_guardrail_output_before_llm(guard_data, settings=None):
    return {
        'schema_version': 1,
        'name': 'out-guard-llm',
        'mode': 'workflow',
        'nodes': [
            {'id': 'start', 'type': 'start', 'data': {}},
            {'id': 'guard', 'type': 'guardrail', 'data': dict(guard_data)},
            {'id': 'llm', 'type': 'llm',
             'data': {'model': 'm-1', 'prompt': 'Ответь на запрос.'}},
            {'id': 'end', 'type': 'end', 'data': {}},
        ],
        'edges': [
            {'id': 'e1', 'source': 'start', 'target': 'guard'},
            {'id': 'e2', 'source': 'guard', 'target': 'llm'},
            {'id': 'e3', 'source': 'llm', 'target': 'end'},
        ],
        'settings': dict(settings or {}),
    }


def graph_guardrail_output_before_tool(guard_data, tool_data=None, settings=None):
    data = {'tool_name': 'calc', 'input_schema': {'type': 'object'}}
    if tool_data:
        data.update(tool_data)
    return {
        'schema_version': 1,
        'name': 'out-guard-tool',
        'mode': 'workflow',
        'nodes': [
            {'id': 'start', 'type': 'start', 'data': {}},
            {'id': 'guard', 'type': 'guardrail', 'data': dict(guard_data)},
            {'id': 'tool', 'type': 'tool', 'data': data},
            {'id': 'end', 'type': 'end', 'data': {}},
        ],
        'edges': [
            {'id': 'e1', 'source': 'start', 'target': 'guard'},
            {'id': 'e2', 'source': 'guard', 'target': 'tool'},
            {'id': 'e3', 'source': 'tool', 'target': 'end'},
        ],
        'settings': dict(settings or {}),
    }


def graph_human(settings=None):
    return {
        'schema_version': 1,
        'name': 'human',
        'mode': 'workflow',
        'nodes': [
            {'id': 'start', 'type': 'start', 'data': {}},
            {'id': 'llm', 'type': 'llm',
             'data': {'model': 'm-1', 'prompt': 'Сделай черновик.'}},
            {'id': 'hitl', 'type': 'human-in-the-loop',
             'data': {'message': 'Подтвердить отправку?',
                      'options': ['approve', 'edit', 'reject']}},
            {'id': 'end', 'type': 'end', 'data': {}},
        ],
        'edges': [
            {'id': 'e1', 'source': 'start', 'target': 'llm'},
            {'id': 'e2', 'source': 'llm', 'target': 'hitl'},
            {'id': 'e3', 'source': 'hitl', 'target': 'end'},
        ],
        'settings': dict(settings or {}),
    }


def graph_memory(nodes_data, settings=None):
    nodes = [{'id': 'start', 'type': 'start', 'data': {}}]
    edges = []
    previous = 'start'
    for index, data in enumerate(nodes_data):
        node_id = f'm{index}'
        nodes.append({'id': node_id, 'type': 'memory', 'data': dict(data)})
        edges.append({'id': f'e{index}', 'source': previous, 'target': node_id})
        previous = node_id
    nodes.append({'id': 'end', 'type': 'end', 'data': {}})
    edges.append({'id': 'elast', 'source': previous, 'target': 'end'})
    return {
        'schema_version': 1, 'name': 'memory', 'mode': 'workflow',
        'nodes': nodes, 'edges': edges, 'settings': dict(settings or {}),
    }
