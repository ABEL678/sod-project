"""Тесты кооперативной отмены запуска (шаг 5.7)."""

from unittest.mock import patch

from agent_builder.models import AgentRun, AgentRunEvent
from agent_builder.services import (
    InvalidRunStateError,
    RunNotFoundError,
    cancel_run,
    execute_run,
)
from agent_builder.tests.graph_helpers import edge, make_graph, node
from agent_builder.tests.runtime_helpers import graph_human, graph_tool
from agent_builder.tests.service_helpers import (
    FakeTool,
    ServiceTestBase,
    fake_llm,
    registry_with,
)


class CancelRunTests(ServiceTestBase):
    def _create_run(self, graph, input=None):
        """Создать запуск без исполнения (задача ещё не ставилась)."""
        version = self.make_version(graph)
        return self.make_run(version, input=input or {'query': 'x'})

    def test_cancel_queued_then_worker_does_not_call_tools(self):
        run = self._create_run(graph_tool('calc'))
        cancelled = cancel_run(run.pk, actor=self.user)
        self.assertEqual(cancelled.status, AgentRun.Status.CANCELLED)
        self.assertTrue(cancelled.cancel_requested)
        self.assertIsNotNone(cancelled.finished_at)
        fake = FakeTool()
        with patch(
            'agent_builder.services.execution.build_default_tools',
            return_value=registry_with(fake),
        ):
            execute_run(run.pk)
        self.assertEqual(fake.calls, [])
        run.refresh_from_db()
        self.assertEqual(run.status, 'cancelled')
        rows = self.event_rows(run)
        types = [row['type'] for row in rows]
        self.assertNotIn('tool.called', types)
        self.assertEqual(types.count('run.finished'), 1)
        finished = [row for row in rows if row['type'] == 'run.finished'][0]
        self.assertEqual(finished['payload']['status'], 'cancelled')
        self.assertEqual(finished['payload']['actor'], 'runner')
        self.assertEqual(rows[0]['seq'], 1)
        self.assertEqual([row['seq'] for row in rows], list(range(1, len(rows) + 1)))

    def test_cancel_during_tool_call_discards_step_and_stops(self):
        run = self._create_run(graph_tool('calc'))

        def _cancel_inside():
            cancel_run(run.pk, actor=self.user)

        fake = FakeTool(on_call=_cancel_inside)
        with patch(
            'agent_builder.services.execution.build_default_tools',
            return_value=registry_with(fake),
        ):
            execute_run(run.pk)
        self.assertEqual(len(fake.calls), 1)
        run.refresh_from_db()
        self.assertEqual(run.status, 'cancelled')
        self.assertTrue(run.cancel_requested)
        types = self.event_types(run)
        self.assertEqual(
            types, ['run.started', 'node.started', 'node.finished', 'run.finished'],
        )
        self.assertEqual(run.state.get('current_node'), 'tool')
        self.assertEqual(len(fake.calls), 1)

    def test_cancel_terminal_run_rejected_without_changes(self):
        graph = make_graph(
            [node('start', 'start'), node('end', 'end')],
            [edge('e1', 'start', 'end')],
        )
        run = self._create_run(graph)
        result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        before_events = AgentRunEvent.objects.filter(run=run).count()
        finished_at = result.finished_at
        with self.assertRaises(InvalidRunStateError) as caught:
            cancel_run(run.pk, actor=self.user)
        self.assertEqual(caught.exception.code, 'run_terminal')
        self.assertEqual(caught.exception.http_status, 409)
        run.refresh_from_db()
        self.assertEqual(run.status, 'succeeded')
        self.assertFalse(run.cancel_requested)
        self.assertEqual(run.finished_at, finished_at)
        self.assertEqual(AgentRunEvent.objects.filter(run=run).count(), before_events)

    def test_cancel_paused_human_run(self):
        run = self._create_run(graph_human())
        fake, _calls = fake_llm(['Черновик'])
        with patch('agent_builder.adapters.llm.call_llm', fake):
            paused = execute_run(run.pk)
        self.assertEqual(paused.status, 'paused_human')
        cancelled = cancel_run(run.pk, actor=self.user)
        self.assertEqual(cancelled.status, 'cancelled')
        self.assertTrue(cancelled.cancel_requested)
        self.assertEqual(cancelled.state.get('status'), 'cancelled')
        self.assertIsNotNone(cancelled.finished_at)

    def test_cancel_flag_with_queued_status_is_finalized_by_worker(self):
        run = self._create_run(graph_tool('calc'))
        AgentRun.objects.filter(pk=run.pk).update(cancel_requested=True)
        fake = FakeTool()
        with patch(
            'agent_builder.services.execution.build_default_tools',
            return_value=registry_with(fake),
        ):
            result = execute_run(run.pk)
        self.assertEqual(fake.calls, [])
        self.assertEqual(result.status, 'cancelled')
        self.assertTrue(result.cancel_requested)
        self.assertEqual(self.event_types(result), ['run.finished'])

    def test_cancel_missing_run(self):
        with self.assertRaises(RunNotFoundError):
            cancel_run(10_000_000, actor=self.user)

    def test_cancel_does_not_touch_other_runs(self):
        run_a = self._create_run(graph_tool('calc'))
        run_b = self._create_run(graph_tool('calc'))
        cancel_run(run_a.pk, actor=self.user)
        run_b.refresh_from_db()
        self.assertEqual(run_b.status, 'queued')
        self.assertFalse(run_b.cancel_requested)
        self.assertEqual(AgentRunEvent.objects.filter(run=run_b).count(), 0)
