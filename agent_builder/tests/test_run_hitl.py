"""Тесты HITL: пауза paused_human и resume_run approve/reject/edit (шаг 5.8)."""

from unittest.mock import patch

from agent_builder.models import AgentRun
from agent_builder.services import (
    InvalidRunStateError,
    RunNotFoundError,
    execute_run,
    resume_run,
)
from agent_builder.tests.graph_helpers import edge, make_graph, node, valid_settings
from agent_builder.tests.runtime_helpers import graph_human
from agent_builder.tests.service_helpers import ServiceTestBase, fake_llm


def graph_hitl_edit():
    """start → llm1 → hitl → llm2 (использует {{human_result_hitl}}) → end."""
    return make_graph(
        [
            node('start', 'start'),
            node('llm1', 'llm', model='m-1', prompt='Сделай черновик.'),
            node(
                'hitl', 'human-in-the-loop',
                message='Подтвердить?', options=['approve', 'edit', 'reject'],
            ),
            node('llm2', 'llm', model='m-1',
                 prompt='Утверждённый текст: {{human_result_hitl}}'),
            node('end', 'end'),
        ],
        [
            edge('e1', 'start', 'llm1'),
            edge('e2', 'llm1', 'hitl'),
            edge('e3', 'hitl', 'llm2'),
            edge('e4', 'llm2', 'end'),
        ],
        settings=valid_settings(),
    )


class HumanInTheLoopTests(ServiceTestBase):
    def _pause(self, graph, replies=('Черновик',)):
        version = self.make_version(graph)
        run = self.make_run(version, input={'query': 'x'})
        fake, calls = fake_llm(list(replies))
        with patch('agent_builder.adapters.llm.call_llm', fake):
            paused = execute_run(run.pk)
        return paused, calls

    def test_pause_saves_checkpoint_and_finishes_task(self):
        run, calls = self._pause(graph_human())
        self.assertEqual(run.status, AgentRun.Status.PAUSED_HUMAN)
        self.assertIsNone(run.finished_at)
        self.assertIsNotNone(run.heartbeat_at)
        self.assertEqual(len(calls), 1)
        self.assertIsNotNone(run.state.get('pending_human'))
        pending = run.state['pending_human']
        self.assertEqual(pending['node_id'], 'hitl')
        self.assertEqual(pending['data'], 'Черновик')
        types = self.event_types(run)
        self.assertIn('human.requested', types)
        self.assertNotIn('run.finished', types)
        self.assertEqual(run.tokens_in, 10)
        self.assertEqual(run.tokens_out, 5)
        rows = self.event_rows(run)
        self.assertEqual([row['seq'] for row in rows], list(range(1, len(rows) + 1)))
        # повторный execute_run на paused_human — no-op (новая задача не двигает паузу)
        events_before = len(rows)
        again = execute_run(run.pk)
        self.assertEqual(again.status, 'paused_human')
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(self.event_rows(run)), events_before)

    def test_approve_resumes_from_checkpoint_and_succeeds(self):
        run, calls = self._pause(graph_human())
        with patch('agent_builder.tasks.execute_run.delay') as delay:
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                resumed = resume_run(run.pk, 'approve', actor=self.user)
            delay.assert_called_once_with(run.pk)
        self.assertEqual(len(callbacks), 1)
        self.assertEqual(resumed.status, 'running')
        self.assertIsNone(resumed.finished_at)
        self.assertEqual(resumed.state['current_node'], 'end')
        # новая (пересозданная) задача: свежий движок, состояние из БД — с места паузы
        result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(result.output, {'result': 'Черновик'})
        self.assertEqual(len(calls), 1)
        record = result.state['human_decisions'][-1]
        self.assertEqual(record['node_id'], 'hitl')
        self.assertEqual(record['decision'], 'approve')
        self.assertEqual(record['actor'], 'runner')
        rows = self.event_rows(result)
        self.assertEqual([row['seq'] for row in rows], list(range(1, len(rows) + 1)))
        types = [row['type'] for row in rows]
        self.assertIn('human.decision', types)
        self.assertEqual(types[-1], 'run.finished')
        self.assertEqual(rows[-1]['payload']['status'], 'succeeded')
        self.assertEqual(rows[-1]['payload']['total_tokens'], 15)
        self.assertEqual(types.count('run.started'), 1)

    def test_reject_marks_failed_and_saves_decision(self):
        run, calls = self._pause(graph_human())
        with patch('agent_builder.tasks.execute_run.delay') as delay:
            with self.captureOnCommitCallbacks(execute=True):
                rejected = resume_run(
                    run.pk, {'decision': 'reject', 'comment': 'не согласен'},
                    actor=self.user,
                )
            delay.assert_not_called()
        self.assertEqual(rejected.status, 'failed')
        self.assertEqual(rejected.error_code, 'human_rejected')
        self.assertEqual(
            rejected.output, {'decision': 'reject', 'data': 'Черновик'},
        )
        self.assertIsNotNone(rejected.finished_at)
        record = rejected.state['human_decisions'][-1]
        self.assertEqual(record['decision'], 'reject')
        self.assertEqual(record['actor'], 'runner')
        self.assertEqual(record['comment'], 'не согласен')
        self.assertEqual(rejected.state['status'], 'failed')
        rows = self.event_rows(rejected)
        types = [row['type'] for row in rows]
        self.assertEqual(types.count('run.finished'), 1)
        self.assertEqual(types[-1], 'run.finished')
        self.assertEqual(rows[-1]['payload']['status'], 'failed')
        self.assertEqual(rows[-1]['payload']['error_code'], 'human_rejected')
        self.assertIn('human.decision', types)
        events_before = len(rows)
        # завершённый запуск не исполняется и не возобновляется
        execute_run(run.pk)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(self.event_rows(run)), events_before)
        with self.assertRaises(InvalidRunStateError):
            resume_run(run.pk, 'approve', actor=self.user)

    def test_edit_resumes_with_changed_data_not_from_beginning(self):
        version = self.make_version(graph_hitl_edit())
        run = self.make_run(version, input={'query': 'x'})
        fake, calls = fake_llm(['Черновик', 'Готово'])
        with patch('agent_builder.adapters.llm.call_llm', fake):
            paused = execute_run(run.pk)
            self.assertEqual(paused.status, 'paused_human')
            self.assertEqual(len(calls), 1)
            with patch('agent_builder.tasks.execute_run.delay') as delay:
                with self.captureOnCommitCallbacks(execute=True):
                    resumed = resume_run(
                        run.pk, {'decision': 'edit', 'data': 'исправлено'},
                        actor=self.user,
                    )
                delay.assert_called_once_with(run.pk)
            self.assertEqual(resumed.status, 'running')
            self.assertEqual(
                resumed.state['human_decisions'][-1]['data'], 'исправлено',
            )
            self.assertEqual(resumed.state['current_node'], 'llm2')
            # новая задача: свежий движок и состояние из БД — продолжает с llm2
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(result.output, {'result': 'Готово'})
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]['model'], 'm-1')
        joined = '\n'.join(
            str(item.get('content') or '') for item in calls[1]['messages']
        )
        self.assertIn('исправлено', joined)

    def test_resume_not_paused_rejected(self):
        version = self.make_version(graph_human())
        queued = self.make_run(version)
        with patch('agent_builder.tasks.execute_run.delay') as delay:
            with self.assertRaises(InvalidRunStateError) as caught:
                resume_run(queued.pk, 'approve', actor=self.user)
            delay.assert_not_called()
        self.assertEqual(caught.exception.code, 'run_not_paused')
        self.assertEqual(caught.exception.http_status, 409)
        queued.refresh_from_db()
        self.assertEqual(queued.status, 'queued')
        self.assertEqual(queued.events.count(), 0)
        # отменённый запуск возобновить нельзя
        from agent_builder.services import cancel_run
        cancel_run(queued.pk, actor=self.user)
        with self.assertRaises(InvalidRunStateError):
            resume_run(queued.pk, 'approve', actor=self.user)

    def test_resume_invalid_decision_keeps_paused(self):
        run, _calls = self._pause(graph_human())
        with patch('agent_builder.tasks.execute_run.delay') as delay:
            with self.assertRaises(InvalidRunStateError) as caught:
                resume_run(run.pk, 'maybe', actor=self.user)
            delay.assert_not_called()
        self.assertEqual(caught.exception.code, 'invalid_human_decision')
        self.assertEqual(caught.exception.http_status, 422)
        with self.assertRaises(InvalidRunStateError):
            resume_run(run.pk, {'decision': 'edit'}, actor=self.user)
        run.refresh_from_db()
        self.assertEqual(run.status, 'paused_human')
        self.assertNotIn('human.decision', self.event_types(run))

    def test_resume_missing_run(self):
        with self.assertRaises(RunNotFoundError):
            resume_run(10_000_000, 'approve', actor=self.user)
