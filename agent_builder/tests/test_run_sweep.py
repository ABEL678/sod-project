"""Тесты сторожа запусков (шаг 5.9): human_timeout, worker_lost, beat."""

from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.test import override_settings
from django.utils import timezone

from agent_builder.models import AgentRun, AgentRunEvent
from agent_builder.services import (
    HumanTimeoutError,
    execute_run,
    resume_run,
    sweep_runs,
)
from agent_builder.tests.runtime_helpers import graph_human, graph_workflow_llm
from agent_builder.tests.service_helpers import ServiceTestBase, fake_llm


def _pause(version):
    run = AgentRun.objects.create(
        graph_version=version, company=version.graph.company,
        input={'query': 'x'}, state={},
    )
    fake, _calls = fake_llm(['Черновик'])
    with patch('agent_builder.adapters.llm.call_llm', fake):
        paused = execute_run(run.pk)
    assert paused.status == 'paused_human', paused.status
    return paused


def _backdate_human_requested(run, seconds):
    old = timezone.now() - timedelta(seconds=seconds)
    AgentRunEvent.objects.filter(run_id=run.pk, type='human.requested').update(
        created_at=old,
    )


class SweepHumanTimeoutTests(ServiceTestBase):
    def test_human_timeout_by_default_setting(self):
        run = _pause(self.make_version(graph_human()))
        _backdate_human_requested(run, 120)
        with override_settings(AGENT_BUILDER_HUMAN_TIMEOUT_SECONDS=60):
            counts = sweep_runs()
        self.assertEqual(counts['human_timeout'], 1)
        run.refresh_from_db()
        self.assertEqual(run.status, 'failed')
        self.assertEqual(run.error_code, 'human_timeout')
        self.assertTrue(run.error_message)
        self.assertIsNotNone(run.finished_at)
        self.assertEqual(run.state['status'], 'failed')
        self.assertEqual(run.state['error_code'], 'human_timeout')
        rows = self.event_rows(run)
        self.assertEqual(rows[-1]['type'], 'run.finished')
        self.assertEqual(rows[-1]['payload']['status'], 'failed')
        self.assertEqual(rows[-1]['payload']['error_code'], 'human_timeout')
        self.assertEqual(rows[-1]['payload']['total_tokens'], 15)
        self.assertEqual([row['seq'] for row in rows], list(range(1, len(rows) + 1)))
        before = len(rows)
        with override_settings(AGENT_BUILDER_HUMAN_TIMEOUT_SECONDS=60):
            again = sweep_runs()
        self.assertEqual(again, {'human_timeout': 0, 'worker_lost': 0})
        self.assertEqual(len(self.event_rows(run)), before)

    def test_node_approval_timeout_overrides_everything(self):
        graph = graph_human()
        graph['nodes'][2]['data']['approval_timeout_ms'] = 1000
        run = _pause(self.make_version(graph))
        with override_settings(AGENT_BUILDER_HUMAN_TIMEOUT_SECONDS=999999):
            fresh = sweep_runs()
            self.assertEqual(fresh['human_timeout'], 0)
            _backdate_human_requested(run, 2)
            expired = sweep_runs()
        self.assertEqual(expired['human_timeout'], 1)
        run.refresh_from_db()
        self.assertEqual(run.status, 'failed')
        self.assertEqual(run.error_code, 'human_timeout')

    def test_graph_approval_timeout_overrides_default_setting(self):
        graph = graph_human()
        graph['settings'] = {'approval_timeout_ms': 2000}
        run = _pause(self.make_version(graph))
        _backdate_human_requested(run, 3)
        with override_settings(AGENT_BUILDER_HUMAN_TIMEOUT_SECONDS=999999):
            counts = sweep_runs()
        self.assertEqual(counts['human_timeout'], 1)
        run.refresh_from_db()
        self.assertEqual(run.error_code, 'human_timeout')

    def test_fresh_paused_human_not_touched(self):
        run = _pause(self.make_version(graph_human()))
        counts = sweep_runs()
        self.assertEqual(counts, {'human_timeout': 0, 'worker_lost': 0})
        run.refresh_from_db()
        self.assertEqual(run.status, 'paused_human')
        self.assertEqual(run.error_code, '')
        self.assertIsNone(run.finished_at)
        self.assertNotIn('run.finished', self.event_types(run))

    def test_resume_after_expired_timeout_marks_failed(self):
        run = _pause(self.make_version(graph_human()))
        _backdate_human_requested(run, 7200)
        with override_settings(AGENT_BUILDER_HUMAN_TIMEOUT_SECONDS=60):
            with patch('agent_builder.tasks.execute_run.delay') as delay:
                with self.captureOnCommitCallbacks(execute=True):
                    with self.assertRaises(HumanTimeoutError) as caught:
                        resume_run(run.pk, 'approve', actor=self.user)
                delay.assert_not_called()
        self.assertEqual(caught.exception.code, 'human_timeout')
        run.refresh_from_db()
        self.assertEqual(run.status, 'failed')
        self.assertEqual(run.error_code, 'human_timeout')
        self.assertEqual(run.state['status'], 'failed')
        self.assertIsNotNone(run.finished_at)
        self.assertEqual(self.event_types(run)[-1], 'run.finished')


class SweepWorkerLostTests(ServiceTestBase):
    def _running(self, heartbeat_at):
        version = self.make_version(graph_workflow_llm())
        now = timezone.now()
        return AgentRun.objects.create(
            graph_version=version, company=self.company, status='running',
            input={'query': 'x'}, state={}, started_at=now - timedelta(minutes=10),
            heartbeat_at=heartbeat_at,
        )

    def test_stale_running_marked_worker_lost(self):
        run = self._running(timezone.now() - timedelta(minutes=10))
        with override_settings(AGENT_BUILDER_HEARTBEAT_TIMEOUT_SECONDS=300):
            counts = sweep_runs()
        self.assertEqual(counts['worker_lost'], 1)
        run.refresh_from_db()
        self.assertEqual(run.status, 'failed')
        self.assertEqual(run.error_code, 'worker_lost')
        self.assertTrue(run.error_message)
        self.assertIsNotNone(run.finished_at)
        rows = self.event_rows(run)
        self.assertEqual(rows[-1]['type'], 'run.finished')
        self.assertEqual(rows[-1]['payload']['status'], 'failed')
        self.assertEqual(rows[-1]['payload']['error_code'], 'worker_lost')
        self.assertEqual(len(rows), 1)
        before = len(rows)
        with override_settings(AGENT_BUILDER_HEARTBEAT_TIMEOUT_SECONDS=300):
            again = sweep_runs()
        self.assertEqual(again['worker_lost'], 0)
        self.assertEqual(len(self.event_rows(run)), before)

    def test_fresh_running_not_touched(self):
        run = self._running(timezone.now())
        with override_settings(AGENT_BUILDER_HEARTBEAT_TIMEOUT_SECONDS=300):
            counts = sweep_runs()
        self.assertEqual(counts['worker_lost'], 0)
        run.refresh_from_db()
        self.assertEqual(run.status, 'running')
        self.assertEqual(run.error_code, '')
        self.assertEqual(run.events.count(), 0)

    def test_paused_human_not_marked_worker_lost(self):
        run = _pause(self.make_version(graph_human()))
        AgentRun.objects.filter(pk=run.pk).update(
            heartbeat_at=timezone.now() - timedelta(days=1),
        )
        with override_settings(AGENT_BUILDER_HEARTBEAT_TIMEOUT_SECONDS=1):
            counts = sweep_runs()
        self.assertEqual(counts, {'human_timeout': 0, 'worker_lost': 0})
        run.refresh_from_db()
        self.assertEqual(run.status, 'paused_human')
        self.assertEqual(run.error_code, '')
        self.assertIsNone(run.finished_at)


class SweepBeatScheduleTests(ServiceTestBase):
    def test_beat_schedule_entry_present_and_existing_preserved(self):
        schedule = settings.CELERY_BEAT_SCHEDULE
        entry = schedule['agent-builder-sweep-runs']
        self.assertEqual(entry['task'], 'agent_builder.sweep_runs')
        self.assertEqual(str(entry['schedule']._orig_minute), '*/1')
        self.assertIn('mail-fetch-all', schedule)
        self.assertIn('institute-recover-stale-review-tasks', schedule)

    def test_sweep_task_calls_service(self):
        from agent_builder import tasks

        self.assertEqual(tasks.sweep_runs(), {'human_timeout': 0, 'worker_lost': 0})
        self.assertEqual(tasks.sweep_runs.name, 'agent_builder.sweep_runs')
        self.assertEqual(tasks.execute_run.name, 'agent_builder.execute_run')
