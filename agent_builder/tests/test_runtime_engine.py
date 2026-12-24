"""Волна 5A: движок — workflow/router (5.3), agent (5.4), handoff (5.5),
лимиты/ретраи/события (5.6). Без БД и сети: fake-LLM и fake-инструменты.
"""

import json
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from agent_builder.domain.runtime import RuntimeEngine
from agent_builder.ports.tool import ToolResult
from agent_builder.tests.runtime_helpers import (
    FakeClock,
    FakeLLM,
    FakeTool,
    event_types,
    events_of,
    graph_agent,
    graph_router,
    graph_tool,
    graph_workflow_llm,
    run_all,
    start_engine,
)


class WorkflowRouterTests(SimpleTestCase):
    def test_router_picks_matching_edge_score_09(self):
        engine, state = start_engine(graph_router(), {'score': 0.9})
        outcome = engine.step(state)  # start
        self.assertEqual(outcome.kind, 'continue')
        outcome = engine.step(outcome.state)  # router
        self.assertEqual(outcome.kind, 'continue')
        self.assertEqual(outcome.state['current_node'], 'high')
        outcome = engine.step(outcome.state)  # end
        self.assertEqual(outcome.kind, 'finished')
        self.assertEqual(outcome.state['status'], 'succeeded')
        self.assertEqual(event_types(outcome.events),
                         ['node.started', 'node.finished', 'run.finished'])

    def test_router_without_default_fails_no_matching_edge(self):
        edges = [
            {'id': 'e1', 'source': 'start', 'target': 'router'},
            {'id': 'e2', 'source': 'router', 'target': 'high',
             'condition': 'score > 0.8'},
        ]
        engine, state = start_engine(graph_router(edges=edges), {'score': 0.5})
        outcome, events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'failed')
        self.assertEqual(final['status'], 'failed')
        self.assertEqual(final['error_code'], 'no_matching_edge')
        self.assertEqual(outcome.code, 'no_matching_edge')
        self.assertEqual(final['current_node'], 'router')
        run_finished = events_of(events, 'run.finished')
        self.assertEqual(len(run_finished), 1)
        self.assertEqual(run_finished[0]['payload']['status'], 'failed')
        self.assertEqual(run_finished[0]['payload']['error_code'], 'no_matching_edge')

    def test_router_first_matching_edge_in_declaration_order(self):
        graph = graph_router()
        graph['edges'] = [
            {'id': 'e1', 'source': 'start', 'target': 'router'},
            {'id': 'e2', 'source': 'router', 'target': 'low',
             'condition': 'score > 0.5'},
            {'id': 'e3', 'source': 'router', 'target': 'high',
             'condition': 'score > 0.8'},
        ]
        engine, state = start_engine(graph, {'score': 0.9})
        outcome = engine.step(engine.step(state).state)
        self.assertEqual(outcome.state['current_node'], 'low')

    def test_router_default_only_matches_last(self):
        engine, state = start_engine(graph_router(), {'score': 0.1})
        outcome = engine.step(engine.step(state).state)
        self.assertEqual(outcome.state['current_node'], 'low')

    def test_router_invalid_condition_fails(self):
        graph = graph_router(edges=[
            {'id': 'e1', 'source': 'start', 'target': 'router'},
            {'id': 'e2', 'source': 'router', 'target': 'high',
             'condition': 'score >'},
        ])
        engine, state = start_engine(graph, {'score': 0.9})
        outcome, _events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'failed')
        self.assertEqual(final['error_code'], 'invalid_condition')

    def test_workflow_llm_single_edge_and_output(self):
        clock = FakeClock()
        llm = FakeLLM(['Здравствуйте!'], clock=clock)
        engine, state = start_engine(
            graph_workflow_llm(), {'name': 'Иван'}, llm_call=llm, clock=clock,
        )
        outcome, events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'finished')
        self.assertEqual(final['status'], 'succeeded')
        self.assertEqual(final['output'], {'result': 'Здравствуйте!'})
        self.assertEqual(final['vars']['last_output'], 'Здравствуйте!')
        self.assertEqual(len(llm.calls), 1)
        self.assertEqual(llm.calls[0]['model'], 'm-1')
        self.assertFalse(llm.calls[0]['json_mode'])
        user_text = llm.calls[0]['messages'][-1]['content']
        self.assertIn('Привет, Иван', user_text)
        self.assertEqual(event_types(events), [
            'run.started',
            'node.started', 'node.finished',      # start
            'node.started', 'token.usage', 'node.finished',  # llm
            'node.started', 'node.finished',      # end
            'run.finished',
        ])

    def test_workflow_llm_error_fails_with_adapter_code(self):
        class AIConfigError(Exception):
            code = 'ai_config_error'
        engine, state = start_engine(
            graph_workflow_llm(), {'name': 'x'}, llm_call=FakeLLM([AIConfigError('нет ключа')]),
        )
        outcome, _events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'failed')
        self.assertEqual(final['error_code'], 'ai_config_error')
        self.assertEqual(final['status'], 'failed')

    def test_llm_not_configured(self):
        engine, state = start_engine(graph_workflow_llm(), {'name': 'x'})
        outcome, _events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'failed')
        self.assertEqual(final['error_code'], 'llm_not_configured')


class AgentModeTests(SimpleTestCase):
    def test_agent_calls_tool_and_finishes_via_end(self):
        clock = FakeClock()
        llm = FakeLLM([
            json.dumps({'action': 'tool', 'tool': 'search',
                        'arguments': {'query': 'регламент'}}),
            json.dumps({'action': 'finish', 'answer': 'Готово: 1 источник'}),
        ], clock=clock)
        tool = FakeTool([ToolResult.success({'hits': ['a']})], clock=clock)
        engine, state = start_engine(
            graph_agent(settings={'max_steps': 5}), {'query': 'регламент'},
            llm_call=llm, tool_call=tool, clock=clock,
        )
        outcome, events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'finished')
        self.assertEqual(final['status'], 'succeeded')
        self.assertEqual(final['output'], {'answer': 'Готово: 1 источник'})
        self.assertEqual(final['steps'], 2)
        self.assertEqual(len(tool.calls), 1)
        self.assertEqual(tool.calls[0]['name'], 'search')
        self.assertEqual(tool.calls[0]['arguments'], {'query': 'регламент'})
        self.assertEqual(len(llm.calls), 2)
        self.assertTrue(all(call['json_mode'] for call in llm.calls))
        # наблюдение инструмента попало в контекст второго вызова LLM
        second_messages = llm.calls[1]['messages']
        self.assertTrue(any('Наблюдение инструмента search' in m['content']
                            and '"hits"' in m['content'] for m in second_messages))
        self.assertEqual(final['tool_results'][0]['tool_name'], 'search')
        self.assertTrue(final['tool_results'][0]['ok'])
        types = event_types(events)
        self.assertIn('tool.called', types)
        self.assertIn('tool.result', types)
        self.assertEqual(types.count('node.started'), 3)  # start + agent (init) + end
        self.assertEqual(types[-1], 'run.finished')
        agent_started = [e for e in events_of(events, 'node.started')
                         if e['node_id'] == 'agent']
        self.assertEqual(len(agent_started), 1)
        agent_finished = [e for e in events_of(events, 'node.finished')
                          if e['node_id'] == 'agent']
        self.assertEqual(len(agent_finished), 1)
        self.assertEqual(agent_finished[0]['payload']['action'], 'finish')
        self.assertEqual(len(llm.calls), 2)
        self.assertEqual(final['steps'], 2)

    def test_agent_max_steps_budget_exceeded_with_partial_result(self):
        clock = FakeClock()
        tool_action = json.dumps({'action': 'tool', 'tool': 'search',
                                  'arguments': {'query': 'q'}})
        llm = FakeLLM([tool_action, tool_action, tool_action], clock=clock)
        tool = FakeTool([ToolResult.success({'n': 1}), ToolResult.success({'n': 2})],
                        clock=clock)
        engine, state = start_engine(
            graph_agent(settings={'max_steps': 2}), {'query': 'q'},
            llm_call=llm, tool_call=tool, clock=clock,
        )
        outcome, events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'budget_exceeded')
        self.assertEqual(final['status'], 'budget_exceeded')
        self.assertEqual(final['error_code'], 'budget_exceeded')
        self.assertEqual(outcome.details.get('limit'), 'max_steps')
        self.assertEqual(len(llm.calls), 2)
        self.assertEqual(len(tool.calls), 2)
        self.assertTrue(final['output'].get('partial'))
        self.assertEqual(final['output']['tool_results_count'], 2)
        self.assertEqual(final['output']['last_output'], {'n': 2})
        self.assertEqual(final['steps'], 2)
        run_finished = events_of(events, 'run.finished')[0]['payload']
        self.assertEqual(run_finished['limit'], 'max_steps')
        self.assertEqual(run_finished['total_tokens'], 30)

    def test_agent_tool_not_in_allowed_list_returns_observation(self):
        clock = FakeClock()
        llm = FakeLLM([
            json.dumps({'action': 'tool', 'tool': 'danger',
                        'arguments': {}}),
            json.dumps({'action': 'finish', 'answer': 'ok'}),
        ], clock=clock)
        tool = FakeTool([], clock=clock)
        engine, state = start_engine(
            graph_agent(tools=('search',), settings={'max_steps': 5}), {},
            llm_call=llm, tool_call=tool, clock=clock,
        )
        outcome, events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'finished')
        self.assertEqual(tool.calls, [])
        self.assertEqual(event_types(events).count('tool.called'), 0)
        self.assertEqual(final['tool_results'][0]['error_code'], 'tool_not_allowed')
        self.assertTrue(any('tool_not_allowed' in m['content']
                            for m in final['messages']))

    def test_agent_invalid_json_action_fails(self):
        clock = FakeClock()
        llm = FakeLLM(['не json'], clock=clock)
        engine, state = start_engine(
            graph_agent(), {}, llm_call=llm, tool_call=FakeTool([]), clock=clock,
        )
        outcome, _events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'failed')
        self.assertEqual(final['error_code'], 'invalid_agent_output')

    def test_agent_tool_error_returned_to_graph_not_fatal(self):
        clock = FakeClock()
        llm = FakeLLM([
            json.dumps({'action': 'tool', 'tool': 'search',
                        'arguments': {'query': 'q'}}),
            json.dumps({'action': 'finish', 'answer': 'не удалось, но завершено'}),
        ], clock=clock)
        tool = FakeTool([ToolResult.failure('http_error', 'HTTP 500')], clock=clock)
        engine, state = start_engine(
            graph_agent(settings={'max_steps': 4}), {},
            llm_call=llm, tool_call=tool, clock=clock,
        )
        outcome, events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'finished')
        self.assertEqual(final['status'], 'succeeded')
        self.assertEqual(final['tool_results'][0]['error_code'], 'http_error')
        observation = [m['content'] for m in final['messages']
                       if 'Наблюдение инструмента search' in m['content']][0]
        self.assertIn('http_error', observation)
        self.assertIn('"ok": false', observation)


class HandoffTests(SimpleTestCase):
    def _graph(self, max_handoffs=5):
        graph = graph_agent(
            tools=(), mode='multi-agent', settings={'max_handoffs': max_handoffs},
            handoffs=[{'target': 'writer', 'port': 'result'}],
        )
        graph['nodes'].insert(2, {
            'id': 'writer', 'type': 'llm',
            'data': {'model': 'm-1', 'prompt': 'Ты писатель.', 'tools': [],
                     'handoffs': [{'target': 'agent', 'port': 'draft'}]},
        })
        graph['edges'] = [
            {'id': 'e1', 'source': 'start', 'target': 'agent'},
            {'id': 'e2', 'source': 'agent', 'target': 'end'},
            {'id': 'e3', 'source': 'writer', 'target': 'end'},
        ]
        return graph

    def test_valid_handoff_to_declared_port(self):
        clock = FakeClock()
        llm = FakeLLM([
            json.dumps({'action': 'handoff', 'target': 'writer', 'port': 'result',
                        'payload': {'findings': ['факт']}}),
            json.dumps({'action': 'finish', 'answer': 'Отчёт готов'}),
        ], clock=clock)
        engine, state = start_engine(self._graph(), {'task': 't'},
                                     llm_call=llm, tool_call=FakeTool([]), clock=clock)
        outcome, events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'finished')
        self.assertEqual(final['status'], 'succeeded')
        self.assertEqual(len(final['handoffs']), 1)
        record = final['handoffs'][0]
        self.assertEqual(record['from'], 'agent')
        self.assertEqual(record['to'], 'writer')
        self.assertEqual(record['port'], 'result')
        self.assertEqual(record['payload'], {'findings': ['факт']})
        handoff_events = events_of(events, 'handoff')
        self.assertEqual(len(handoff_events), 1)
        self.assertEqual(handoff_events[0]['payload']['to'], 'writer')
        self.assertIn(handoff_events[0]['payload']['payload'],
                      ({'findings': ['факт']},))
        # получатель получил полезную нагрузку в контексте
        writer_call = llm.calls[1]
        joined = '\n'.join(m['content'] for m in writer_call['messages'])
        self.assertIn('Передано от agent', joined)
        self.assertIn('факт', joined)
        writer_started = [e for e in events_of(events, 'node.started')
                          if e['node_id'] == 'writer']
        self.assertEqual(len(writer_started), 1)
        self.assertEqual(final['output'], {'answer': 'Отчёт готов'})

    def test_invalid_handoff_undeclared_target_no_receiver_call(self):
        clock = FakeClock()
        llm = FakeLLM([
            json.dumps({'action': 'handoff', 'target': 'outsider', 'port': 'x',
                        'payload': {}}),
        ], clock=clock)
        engine, state = start_engine(self._graph(), {},
                                     llm_call=llm, tool_call=FakeTool([]), clock=clock)
        outcome, events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'failed')
        self.assertEqual(final['error_code'], 'invalid_handoff')
        self.assertEqual(len(llm.calls), 1)
        self.assertEqual(final['handoffs'], [])
        self.assertEqual(final['messages'][-1]['role'], 'assistant')
        node_started = [e['node_id'] for e in events_of(events, 'node.started')]
        self.assertNotIn('writer', node_started)

    def test_invalid_handoff_wrong_port(self):
        clock = FakeClock()
        llm = FakeLLM([
            json.dumps({'action': 'handoff', 'target': 'writer', 'port': 'other',
                        'payload': {}}),
        ], clock=clock)
        engine, state = start_engine(self._graph(), {},
                                     llm_call=llm, tool_call=FakeTool([]), clock=clock)
        outcome, _events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'failed')
        self.assertEqual(final['error_code'], 'invalid_handoff')
        self.assertEqual(len(llm.calls), 1)

    def test_max_handoffs_exceeded(self):
        clock = FakeClock()
        llm = FakeLLM([
            json.dumps({'action': 'handoff', 'target': 'writer', 'port': 'result',
                        'payload': {}}),
            json.dumps({'action': 'handoff', 'target': 'agent', 'port': 'draft',
                        'payload': {}}),
        ], clock=clock)
        engine, state = start_engine(self._graph(max_handoffs=1), {},
                                     llm_call=llm, tool_call=FakeTool([]), clock=clock)
        outcome, events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'budget_exceeded')
        self.assertEqual(outcome.details.get('limit'), 'max_handoffs')
        self.assertEqual(final['status'], 'budget_exceeded')
        self.assertEqual(len(llm.calls), 2)
        self.assertEqual(len(final['handoffs']), 1)
        self.assertEqual(events_of(events, 'run.finished')[0]['payload']['limit'],
                         'max_handoffs')

    def test_handoff_in_workflow_mode_is_invalid(self):
        clock = FakeClock()
        llm = FakeLLM([
            json.dumps({'action': 'handoff', 'target': 'writer', 'port': 'result',
                        'payload': {}}),
        ], clock=clock)
        engine, state = start_engine(graph_agent(tools=(), mode='agent'), {},
                                     llm_call=llm, tool_call=FakeTool([]), clock=clock)
        outcome, _events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'failed')
        self.assertEqual(final['error_code'], 'invalid_handoff')


class LimitsTests(SimpleTestCase):
    def test_graph_timeout_ms_exceeded(self):
        clock = FakeClock()
        llm = FakeLLM(['ответ'], clock=clock, latency_ms=150)
        engine, state = start_engine(
            graph_workflow_llm(settings={'timeout_ms': 100}), {'name': 'x'},
            llm_call=llm, clock=clock,
        )
        outcome, events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'budget_exceeded')
        self.assertEqual(outcome.details.get('limit'), 'timeout_ms')
        self.assertEqual(final['status'], 'budget_exceeded')
        self.assertEqual(final['error_code'], 'budget_exceeded')
        self.assertTrue(final['output'].get('partial'))
        self.assertEqual(final['output']['last_output'], 'ответ')
        finished = events_of(events, 'run.finished')[0]['payload']
        self.assertEqual(finished['limit'], 'timeout_ms')
        self.assertGreaterEqual(finished['duration_ms'], 100)

    def test_max_tokens_exceeded(self):
        clock = FakeClock()
        llm = FakeLLM(['ответ'], clock=clock, tokens=(8, 5))
        engine, state = start_engine(
            graph_workflow_llm(settings={'max_tokens': 10}), {'name': 'x'},
            llm_call=llm, clock=clock,
        )
        outcome, events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'budget_exceeded')
        self.assertEqual(outcome.details.get('limit'), 'max_tokens')
        self.assertEqual(final['budgets']['tokens'], 13)
        usage = events_of(events, 'token.usage')[0]['payload']
        self.assertEqual(usage['prompt_tokens'], 8)
        self.assertEqual(usage['completion_tokens'], 5)
        self.assertEqual(usage['total_tokens'], 13)
        self.assertEqual(events_of(events, 'run.finished')[0]['payload']['total_tokens'], 13)

    def test_node_max_tokens_override(self):
        clock = FakeClock()
        llm = FakeLLM(['ответ'], clock=clock, tokens=(8, 5))
        graph = graph_workflow_llm(settings={'max_tokens': 100},
                                   llm_data={'max_tokens': 5})
        engine, state = start_engine(graph, {'name': 'x'}, llm_call=llm, clock=clock)
        outcome, _events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'budget_exceeded')
        self.assertEqual(outcome.details.get('limit'), 'max_tokens')
        self.assertEqual(outcome.details.get('node_id'), 'llm')
        self.assertIn('max_tokens', outcome.message)

    def test_max_cost_exceeded(self):
        clock = FakeClock()
        llm = FakeLLM(['ответ'], clock=clock, cost=Decimal('0.02'))
        engine, state = start_engine(
            graph_workflow_llm(settings={'max_cost': 0.01}), {'name': 'x'},
            llm_call=llm, clock=clock,
        )
        outcome, events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'budget_exceeded')
        self.assertEqual(outcome.details.get('limit'), 'max_cost')
        self.assertEqual(final['budgets']['cost'], '0.02')
        self.assertEqual(events_of(events, 'run.finished')[0]['payload']['cost_estimate'],
                         '0.02')

    def test_cost_none_is_not_counted_and_does_not_exceed(self):
        clock = FakeClock()
        llm = FakeLLM(['ответ'], clock=clock, cost=None)
        engine, state = start_engine(
            graph_workflow_llm(settings={'max_cost': 0.01}), {'name': 'x'},
            llm_call=llm, clock=clock,
        )
        outcome, _events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'finished')
        self.assertIsNone(final['budgets']['cost'])
        self.assertEqual(final['output'], {'result': 'ответ'})

    def test_tokens_sum_equals_sum_of_llm_calls(self):
        clock = FakeClock()
        llm = FakeLLM(['{"action": "finish", "answer": "a"}'], clock=clock, tokens=(3, 4))
        llm2 = FakeLLM(['{"action": "tool", "tool": "search", "arguments": {}}',
                        '{"action": "finish", "answer": "b"}'], clock=clock, tokens=(5, 6))
        tool = FakeTool([ToolResult.success({'ok': 1})], clock=clock)
        engine, state = start_engine(
            graph_agent(settings={'max_steps': 5}), {},
            llm_call=llm2, tool_call=tool, clock=clock,
        )
        outcome, events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'finished')
        usage_events = [e['payload'] for e in events_of(events, 'token.usage')]
        self.assertEqual(len(usage_events), 2)
        self.assertEqual(sum(u['total_tokens'] for u in usage_events), 22)
        self.assertEqual(final['budgets']['tokens'], 22)
        self.assertEqual(final['budgets']['tokens_in'], 10)
        self.assertEqual(final['budgets']['tokens_out'], 12)
        self.assertEqual(final['budgets']['llm_calls'], 2)
        finished = events_of(events, 'run.finished')[0]['payload']
        self.assertEqual(finished['total_tokens'], 22)
        # другой движок на одном ответе — не влияет
        engine2, state2 = start_engine(graph_workflow_llm(), {'name': 'x'},
                                       llm_call=llm, clock=clock)
        outcome2, events2, final2 = run_all(engine2, state2)
        self.assertEqual(outcome2.kind, 'finished')
        self.assertEqual(final2['budgets']['tokens'], 7)


class RetryTests(SimpleTestCase):
    def test_idempotent_tool_retries_with_backoff_and_attempts_in_trace(self):
        clock = FakeClock()
        sleeps = []
        tool = FakeTool([
            ToolResult.failure('timeout', 'таймаут 1'),
            ToolResult.failure('timeout', 'таймаут 2'),
            ToolResult.success({'value': 42}),
        ], clock=clock)
        engine, state = start_engine(
            graph_tool(tool_data={'idempotent': True, 'retries': 2}),
            {'q': 1}, tool_call=tool, sleep=sleeps.append, clock=clock,
        )
        outcome, events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'finished')
        self.assertEqual(len(tool.calls), 3)
        self.assertEqual(sleeps, [0.1, 0.2])
        called = events_of(events, 'tool.called')
        self.assertEqual([e['payload']['attempt'] for e in called], [1, 2, 3])
        results = events_of(events, 'tool.result')
        self.assertEqual([r['payload']['attempts'] for r in results], [1, 2, 3])
        self.assertEqual([r['payload']['ok'] for r in results], [False, False, True])
        self.assertEqual(final['tool_results'][0]['attempts'], 3)
        self.assertTrue(final['tool_results'][0]['ok'])
        self.assertEqual(final['output'], {'result': {'value': 42}})
        self.assertEqual(final['budgets']['tool_calls'], 3)

    def test_non_idempotent_tool_is_not_retried(self):
        clock = FakeClock()
        sleeps = []
        tool = FakeTool([
            ToolResult.failure('timeout', 'таймаут 1'),
            ToolResult.success({'value': 1}),
        ], clock=clock)
        engine, state = start_engine(
            graph_tool(tool_data={'idempotent': False, 'retries': 2}),
            {}, tool_call=tool, sleep=sleeps.append, clock=clock,
        )
        outcome, events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'finished')
        self.assertEqual(len(tool.calls), 1)
        self.assertEqual(sleeps, [])
        self.assertEqual(len(events_of(events, 'tool.called')), 1)
        self.assertEqual(final['tool_results'][0]['error_code'], 'timeout')
        self.assertFalse(final['tool_results'][0]['ok'])
        self.assertEqual(final['vars']['last_output']['error_code'], 'timeout')

    def test_idempotent_non_transient_error_not_retried(self):
        clock = FakeClock()
        sleeps = []
        tool = FakeTool([ToolResult.failure('invalid_arguments', 'плохие аргументы')],
                        clock=clock)
        engine, state = start_engine(
            graph_tool(tool_data={'idempotent': True, 'retries': 2}),
            {}, tool_call=tool, sleep=sleeps.append, clock=clock,
        )
        outcome, _events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'finished')
        self.assertEqual(len(tool.calls), 1)
        self.assertEqual(sleeps, [])
        self.assertEqual(final['tool_results'][0]['error_code'], 'invalid_arguments')

    def test_timeout_error_exception_is_transient_for_idempotent(self):
        clock = FakeClock()
        tool = FakeTool([TimeoutError('долго'), ToolResult.success({'ok': True})],
                        clock=clock)
        engine, state = start_engine(
            graph_tool(tool_data={'idempotent': True, 'retries': 1}),
            {}, tool_call=tool, sleep=lambda seconds: None, clock=clock,
        )
        outcome, _events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'finished')
        self.assertEqual(len(tool.calls), 2)
        self.assertTrue(final['tool_results'][0]['ok'])

    def test_transient_flag_on_result_is_respected(self):
        clock = FakeClock()
        transient_failure = SimpleNamespace(
            ok=False, output=None, error_code='upstream_busy',
            error_message='занято', duration_ms=5, transient=True,
        )
        tool = FakeTool([transient_failure, ToolResult.success({'ok': True})], clock=clock)
        engine, state = start_engine(
            graph_tool(tool_data={'idempotent': True, 'retries': 1}),
            {}, tool_call=tool, sleep=lambda seconds: None, clock=clock,
        )
        outcome, _events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'finished')
        self.assertEqual(len(tool.calls), 2)

    def test_tool_node_timeout_ms_passed_to_tool_call(self):
        clock = FakeClock()
        tool = FakeTool([ToolResult.success({'ok': 1})], clock=clock)
        engine, state = start_engine(
            graph_tool(tool_data={'timeout_ms': 777, 'retries': 1}),
            {}, tool_call=tool, clock=clock,
        )
        run_all(engine, state)
        self.assertEqual(tool.calls[0]['timeout_ms'], 777)

    def test_tool_exception_non_timeout_becomes_tool_error(self):
        clock = FakeClock()
        tool = FakeTool([RuntimeError('boom')], clock=clock)
        engine, state = start_engine(
            graph_tool(tool_data={'idempotent': True, 'retries': 2}),
            {}, tool_call=tool, sleep=lambda seconds: None, clock=clock,
        )
        outcome, _events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'finished')
        self.assertEqual(len(tool.calls), 1)
        self.assertEqual(final['tool_results'][0]['error_code'], 'tool_error')


class EventsAndPrivacyTests(SimpleTestCase):
    def test_tool_arguments_and_output_are_masked_and_truncated_in_events(self):
        clock = FakeClock()
        long_text = 'x' * 3000
        tool = FakeTool([
            ToolResult.success({'text': long_text, 'api_key': 'raw-secret-value'}),
        ], clock=clock)
        graph = graph_tool(tool_data={'arguments': {
            'headers': {'Authorization': 'Bearer top-secret-token'},
            'api_key': 'raw-secret-value',
        }}, settings={})
        engine, state = start_engine(graph, {}, tool_call=tool, clock=clock)
        outcome, events, final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'finished')
        called = events_of(events, 'tool.called')[0]['payload']
        self.assertEqual(called['arguments']['headers']['Authorization'], '***')
        self.assertEqual(called['arguments']['api_key'], '***')
        result = events_of(events, 'tool.result')[0]['payload']
        self.assertEqual(result['output']['api_key'], '***')
        self.assertNotIn('raw-secret-value', json.dumps(result, ensure_ascii=False))
        self.assertNotIn('top-secret-token', json.dumps(events, ensure_ascii=False))
        self.assertLessEqual(len(result['output']['text']), 1200)
        self.assertIn('truncated', result['output']['text'])
        self.assertNotIn('raw-secret-value',
                         json.dumps(final['tool_results'], ensure_ascii=False))

    def test_llm_prompt_and_response_texts_absent_from_events(self):
        clock = FakeClock()
        secret_prompt = 'УНИКАЛЬНЫЙ-ПРОМПТ-ВОПРОС'
        secret_answer = 'УНИКАЛЬНЫЙ-ОТВЕТ-МОДЕЛИ'
        llm = FakeLLM([secret_answer], clock=clock)
        engine, state = start_engine(
            graph_workflow_llm(prompt=secret_prompt), {'name': 'x'},
            llm_call=llm, clock=clock,
        )
        outcome, events, _final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'finished')
        blob = json.dumps(events, ensure_ascii=False)
        self.assertNotIn(secret_prompt, blob)
        self.assertNotIn(secret_answer, blob)
        usage = events_of(events, 'token.usage')[0]['payload']
        self.assertEqual(usage['model'], 'm-1')
        self.assertEqual(usage['prompt_tokens'], 10)
        self.assertEqual(usage['completion_tokens'], 5)

    def test_all_required_event_types_present_in_agent_run(self):
        clock = FakeClock()
        llm = FakeLLM([
            json.dumps({'action': 'tool', 'tool': 'search', 'arguments': {'q': 1}}),
            json.dumps({'action': 'finish', 'answer': 'done'}),
        ], clock=clock)
        tool = FakeTool([ToolResult.success({'r': 1})], clock=clock)
        engine, state = start_engine(
            graph_agent(settings={'max_steps': 4}), {},
            llm_call=llm, tool_call=tool, clock=clock,
        )
        outcome, events, _final = run_all(engine, state)
        self.assertEqual(outcome.kind, 'finished')
        types = set(event_types(events))
        for required in ('run.started', 'node.started', 'node.finished',
                         'tool.called', 'tool.result', 'token.usage', 'run.finished'):
            self.assertIn(required, types)
        for event in events:
            self.assertEqual(set(event), {'type', 'node_id', 'payload'})
            json.dumps(event, ensure_ascii=False)
        for event in events_of(events, 'tool.called') + events_of(events, 'tool.result'):
            self.assertEqual(event['payload']['tool_name'], 'search')
        for event in events_of(events, 'node.finished'):
            self.assertIn('duration_ms', event['payload'])
            self.assertIn('status', event['payload'])
        run_finished = events_of(events, 'run.finished')[0]
        self.assertIsNone(run_finished['node_id'])
        self.assertEqual(run_finished['payload']['status'], 'succeeded')
        self.assertEqual(run_finished['payload']['total_tokens'], 30)
        self.assertIn('duration_ms', run_finished['payload'])
