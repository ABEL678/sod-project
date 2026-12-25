"""Fencing воркеров и heartbeat длинных шагов (исправления MAJOR-1/MAJOR-2 ревью).

Проверяется: повторная доставка при свежем heartbeat — no-op; перехват
``running`` с устаревшим heartbeat выдаёт новый токен; поздний чекпоинт
старого воркера отклоняется без записи событий/спанов/состояния; heartbeat
продлевается в ``llm_call``/``tool_call`` (долгий шаг не становится
``worker_lost``) и не продлевается у отменённого/перехваченного запуска.
Сеть и реальные LLM не используются.
"""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone

from agent_builder.models import AgentRun, AgentRunEvent, AgentTraceSpan
from agent_builder.ports.tool import ToolResult
from agent_builder.services import cancel_run, execute_run, sweep_runs
from agent_builder.services import execution
from agent_builder.tests.graph_helpers import edge, make_graph, node, valid_settings
from agent_builder.tests.runtime_helpers import graph_workflow_llm
from agent_builder.tests.service_helpers import (
    FakeTool,
    ServiceTestBase,
    registry_with,
)


class _Clock:
    """Управляемые часы для patch('django.utils.timezone.now')."""

    def __init__(self, start):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


def graph_two_llm(settings=None):
    return make_graph(
        [
            node('start', 'start'),
            node('llm1', 'llm', model='m-1', prompt='Первый'),
            node('llm2', 'llm', model='m-1', prompt='Второй'),
            node('end', 'end'),
        ],
        [
            edge('e1', 'start', 'llm1'),
            edge('e2', 'llm1', 'llm2'),
            edge('e3', 'llm2', 'end'),
        ],
        settings=valid_settings() if settings is None else settings,
    )


def graph_tool_then_llm():
    return {
        'schema_version': 1, 'name': 'tool-llm', 'mode': 'workflow',
        'nodes': [
            {'id': 'start', 'type': 'start', 'data': {}},
            {'id': 'tool', 'type': 'tool', 'data': {
                'tool_name': 'calc', 'input_schema': {'type': 'object'},
                'dangerous': False, 'requires_approval': False,
                'idempotent': False,
            }},
            {'id': 'llm', 'type': 'llm', 'data': {'model': 'm-1', 'prompt': 'Итог'}},
            {'id': 'end', 'type': 'end', 'data': {}},
        ],
        'edges': [
            {'id': 'e1', 'source': 'start', 'target': 'tool'},
            {'id': 'e2', 'source': 'tool', 'target': 'llm'},
            {'id': 'e3', 'source': 'llm', 'target': 'end'},
        ],
        'settings': {},
    }


def _reply(text, prompt_tokens=10, completion_tokens=5):
    return SimpleNamespace(
        text=text, model='m-1', prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens, cost_estimate=None,
    )


class ClaimFencingTests(ServiceTestBase):
    def test_duplicate_delivery_with_fresh_heartbeat_is_noop(self):
        version = self.make_version(graph_workflow_llm())
        run = self.make_run(version)
        first, graph_json, token = execution._claim(run.pk)
        self.assertEqual(first.status, 'running')
        self.assertTrue(graph_json)
        self.assertTrue(token)
        stored = AgentRun.objects.get(pk=run.pk).state
        self.assertEqual(stored, {'execution_token': token})
        with patch('agent_builder.adapters.llm.call_llm', side_effect=AssertionError):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'running')
        self.assertEqual(result.state, stored)
        self.assertIsNone(result.finished_at)
        self.assertEqual(AgentRunEvent.objects.filter(run_id=run.pk).count(), 0)
        self.assertEqual(AgentTraceSpan.objects.filter(run_id=run.pk).count(), 0)

    def test_stale_running_is_taken_over_with_new_token(self):
        version = self.make_version(graph_workflow_llm())
        run = self.make_run(version)
        _run, _graph_json, old_token = execution._claim(run.pk)
        AgentRun.objects.filter(pk=run.pk).update(
            heartbeat_at=timezone.now() - timedelta(seconds=3600),
        )
        taken, graph_json, new_token = execution._claim(run.pk)
        self.assertIsNotNone(graph_json)
        self.assertIsNotNone(new_token)
        self.assertNotEqual(old_token, new_token)
        fresh = AgentRun.objects.get(pk=run.pk)
        self.assertEqual(fresh.status, 'running')
        self.assertEqual(fresh.state, {'execution_token': new_token})
        self.assertIsNotNone(taken.heartbeat_at)

    def test_late_checkpoint_from_old_worker_is_rejected(self):
        version = self.make_version(graph_workflow_llm())
        run = self.make_run(version)
        _run, _graph_json, old_token = execution._claim(run.pk)
        AgentRun.objects.filter(pk=run.pk).update(
            heartbeat_at=timezone.now() - timedelta(seconds=3600),
        )
        _taken, graph_json, new_token = execution._claim(run.pk)
        before = AgentRun.objects.values(
            'state', 'status', 'tokens_in', 'tokens_out', 'cost_estimate',
            'heartbeat_at', 'finished_at',
        ).get(pk=run.pk)
        graph = version.graph_json
        from agent_builder.domain.runtime import RuntimeEngine

        engine = RuntimeEngine(graph)
        outcome = engine.step(engine.start({}))
        self.assertTrue(outcome.events)
        self.assertIsNone(execution._checkpoint(run.pk, outcome, old_token))
        after = AgentRun.objects.values(
            'state', 'status', 'tokens_in', 'tokens_out', 'cost_estimate',
            'heartbeat_at', 'finished_at',
        ).get(pk=run.pk)
        self.assertEqual(before, after)
        self.assertEqual(after['state'], {'execution_token': new_token})
        self.assertEqual(after['status'], 'running')
        self.assertEqual(AgentRunEvent.objects.filter(run_id=run.pk).count(), 0)
        self.assertEqual(AgentTraceSpan.objects.filter(run_id=run.pk).count(), 0)

    def test_normal_queued_run_executes_and_stores_token(self):
        version = self.make_version(graph_workflow_llm())
        run = self.make_run(version)
        calls = []

        def fake_call(messages, *, company=None, model=None, json_mode=False, **kwargs):
            calls.append(model)
            return _reply('Ответ модели', 12, 7)

        with patch('agent_builder.adapters.llm.call_llm', fake_call):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(len(calls), 1)
        self.assertTrue(result.state['execution_token'])
        self.assertEqual(result.state['steps'], 1)
        self.assertEqual(result.tokens_in, 12)
        self.assertEqual(result.tokens_out, 7)
        rows = self.event_rows(result)
        self.assertEqual([row['seq'] for row in rows], list(range(1, len(rows) + 1)))
        self.assertEqual(rows[-1]['type'], 'run.finished')

    def test_old_worker_after_takeover_does_not_write_or_extend_heartbeat(self):
        version = self.make_version(graph_workflow_llm())
        run = self.make_run(version)
        clock = _Clock(timezone.now())
        seen = {'calls': 0}

        def fake_call(messages, **kwargs):
            seen['calls'] += 1
            seen['old_token'] = AgentRun.objects.values_list(
                'state', flat=True,
            ).get(pk=run.pk)['execution_token']
            # Пока идёт «долгий» вызов, heartbeat устарел и запуск перехвачен.
            clock.advance(400)
            AgentRun.objects.filter(pk=run.pk).update(
                heartbeat_at=clock.now - timedelta(seconds=400),
            )
            taken = execution._claim(run.pk)
            seen['new_token'] = taken[2]
            seen['heartbeat_at_takeover'] = AgentRun.objects.values_list(
                'heartbeat_at', flat=True,
            ).get(pk=run.pk)
            seen['events_at_takeover'] = list(
                AgentRunEvent.objects.filter(run_id=run.pk).order_by('seq')
                .values_list('type', flat=True)
            )
            seen['spans_at_takeover'] = AgentTraceSpan.objects.filter(
                run_id=run.pk,
            ).count()
            clock.advance(50)
            return _reply('поздний ответ')

        with patch('django.utils.timezone.now', clock):
            with patch('agent_builder.adapters.llm.call_llm', fake_call):
                result = execute_run(run.pk)
        self.assertEqual(seen['calls'], 1)
        self.assertNotEqual(seen['old_token'], seen['new_token'])
        self.assertEqual(result.status, 'running')
        self.assertEqual(result.state['execution_token'], seen['new_token'])
        # Чекпоинт шага 1 (старт) остался от старого воркера; шаг с LLM не записан.
        self.assertEqual(
            list(AgentRunEvent.objects.filter(run_id=run.pk).order_by('seq')
                 .values_list('type', flat=True)),
            seen['events_at_takeover'],
        )
        self.assertEqual(
            seen['events_at_takeover'],
            ['run.started', 'node.started', 'node.finished'],
        )
        self.assertEqual(result.heartbeat_at, seen['heartbeat_at_takeover'])
        self.assertLess(result.heartbeat_at, clock.now)
        self.assertEqual(
            AgentTraceSpan.objects.filter(run_id=run.pk).count(),
            seen['spans_at_takeover'],
        )


class HeartbeatLongStepTests(ServiceTestBase):
    @override_settings(AGENT_BUILDER_HEARTBEAT_TIMEOUT_SECONDS=300)
    def test_long_llm_step_refreshes_heartbeat_and_sweep_does_not_lose_worker(self):
        version = self.make_version(graph_two_llm())
        run = self.make_run(version)
        clock = _Clock(timezone.now())
        seen = {'calls': 0}

        def fake_call(messages, **kwargs):
            seen['calls'] += 1
            if seen['calls'] == 1:
                clock.advance(400)  # первый LLM-вызов дольше порога 300 с
                return _reply('Первый ответ')
            # Второй вызов идёт в том же шаге, чекпоинта ещё не было:
            # heartbeat должен быть уже продлён после первого вызова.
            seen['heartbeat_at'] = AgentRun.objects.values_list(
                'heartbeat_at', flat=True,
            ).get(pk=run.pk)
            seen['now'] = clock.now
            seen['sweep'] = sweep_runs(now=clock.now)
            clock.advance(400)  # второй вызов тоже дольше порога
            return _reply('Второй ответ')

        with patch('django.utils.timezone.now', clock):
            with patch('agent_builder.adapters.llm.call_llm', fake_call):
                result = execute_run(run.pk)
        self.assertEqual(seen['calls'], 2)
        self.assertEqual(seen['heartbeat_at'], seen['now'])
        self.assertEqual(seen['sweep']['worker_lost'], 0)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(result.output, {'result': 'Второй ответ'})
        self.assertEqual(result.tokens_in, 20)
        self.assertEqual(result.tokens_out, 10)
        self.assertEqual(result.finished_at, clock.now)
        self.assertEqual(sweep_runs(now=clock.now)['worker_lost'], 0)
        self.assertEqual(self.event_types(result)[-1], 'run.finished')

    @override_settings(AGENT_BUILDER_HEARTBEAT_TIMEOUT_SECONDS=300)
    def test_long_tool_call_refreshes_heartbeat_and_checkpoint_saves_counters(self):
        version = self.make_version(graph_tool_then_llm())
        run = self.make_run(version)
        clock = _Clock(timezone.now())
        seen = {}

        fake_tool = FakeTool(
            results=[ToolResult.success({'result': 42})],
            on_call=lambda: clock.advance(400),
        )

        def fake_call(messages, **kwargs):
            seen['heartbeat_at'] = AgentRun.objects.values_list(
                'heartbeat_at', flat=True,
            ).get(pk=run.pk)
            seen['now'] = clock.now
            seen['sweep'] = sweep_runs(now=clock.now)
            return _reply('Итог', 3, 2)

        with patch('django.utils.timezone.now', clock):
            with patch('agent_builder.adapters.llm.call_llm', fake_call):
                with patch(
                    'agent_builder.services.execution.build_default_tools',
                    return_value=registry_with(fake_tool),
                ):
                    result = execute_run(run.pk)
        self.assertEqual(len(fake_tool.calls), 1)
        self.assertEqual(seen['heartbeat_at'], seen['now'])
        self.assertEqual(seen['sweep']['worker_lost'], 0)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(result.state['budgets']['tool_calls'], 1)
        self.assertEqual(result.state['budgets']['llm_calls'], 1)
        self.assertEqual(result.tokens_in, 3)
        self.assertEqual(result.tokens_out, 2)

    @override_settings(AGENT_BUILDER_HEARTBEAT_TIMEOUT_SECONDS=300)
    def test_cancelled_run_heartbeat_is_not_extended(self):
        version = self.make_version(graph_workflow_llm())
        run = self.make_run(version)
        clock = _Clock(timezone.now())
        seen = {}

        def fake_call(messages, **kwargs):
            clock.advance(400)
            cancelled = cancel_run(run.pk, actor='tester')
            seen['at_cancel'] = cancelled.heartbeat_at
            seen['events_at_cancel'] = list(
                AgentRunEvent.objects.filter(run_id=run.pk).order_by('seq')
                .values_list('type', flat=True)
            )
            clock.advance(100)  # после отмены вызов ещё «висит»
            return _reply('поздний ответ', 5, 5)

        with patch('django.utils.timezone.now', clock):
            with patch('agent_builder.adapters.llm.call_llm', fake_call):
                result = execute_run(run.pk)
        self.assertEqual(result.status, 'cancelled')
        self.assertEqual(result.heartbeat_at, seen['at_cancel'])
        self.assertLess(result.heartbeat_at, clock.now)
        # События отмены — только run.finished; шаг с LLM после отмены не записан.
        self.assertEqual(self.event_types(result), seen['events_at_cancel'])
        self.assertEqual(self.event_types(result)[-1], 'run.finished')
        self.assertEqual(result.tokens_in, 0)
        self.assertEqual(result.tokens_out, 0)

    @override_settings(AGENT_BUILDER_HEARTBEAT_TIMEOUT_SECONDS=300)
    def test_stale_worker_heartbeat_is_not_extended_by_wrapper(self):
        """Воркер, чей запуск перехвачен до вызова, не продлевает heartbeat."""
        version = self.make_version(graph_workflow_llm())
        run = self.make_run(version)
        _run, _graph_json, old_token = execution._claim(run.pk)
        AgentRun.objects.filter(pk=run.pk).update(
            heartbeat_at=timezone.now() - timedelta(seconds=3600),
        )
        _taken, _graph_json, new_token = execution._claim(run.pk)
        fixed = timezone.now() + timedelta(seconds=30)
        stale_run = AgentRun.objects.get(pk=run.pk)
        stale_run.graph_version = version
        engine = execution._build_engine(stale_run, version.graph_json, old_token)
        state = engine.start({})
        first = engine.step(state)  # стартовый узел — без внешних вызовов
        self.assertEqual(first.kind, 'continue')
        with patch('django.utils.timezone.now', return_value=fixed):
            with patch(
                'agent_builder.adapters.llm.call_llm',
                side_effect=AssertionError('вызов не должен уйти'),
            ):
                outcome = engine.step(first.state)
        self.assertEqual(outcome.kind, 'failed')
        fresh = AgentRun.objects.get(pk=run.pk)
        self.assertLess(fresh.heartbeat_at, fixed)
        self.assertEqual(fresh.state, {'execution_token': new_token})
        self.assertEqual(AgentRunEvent.objects.filter(run_id=run.pk).count(), 0)
