"""S-31a: рестарт/восстановление по аренде S-14, heartbeat, без двойных шагов."""

from __future__ import annotations

from datetime import timedelta

from django.test import override_settings
from django.utils import timezone

from ai_checks.domain.models import LLMCallLog
from institute.domain.coordinator_models import (
    SkillRun,
    SkillRunStatus,
    SkillRunStep,
    SkillRunStepStatus,
)
from institute.domain.models import ReviewTaskStatus
from institute.domain.services.coordinator import (
    _get_or_create_run,
    process_skill_run,
    recover_stale_runs,
)
from institute.domain.services.dispatcher import (
    claim_review_task,
    extend_lease,
    process_review_task,
)
from institute.tasks import recover_stale_skill_runs
from institute.tests import db_helpers
from institute.tests.test_coordinator import (
    FAST,
    HANDLER_STATE,
    PROVIDER_STATE,
    CoordinatorTestBase,
)


@override_settings(**FAST)
class RecoveryTests(CoordinatorTestBase):
    def _crash_state(self, task, *, step_attempts_running=1):
        """Смоделировать падение воркера: задача и прогон running, аренда истекла.

        s1 уже завершён (done), s2 остался running у потерянного воркера.
        """
        stale_at = timezone.now() - timedelta(minutes=10)
        claimed = claim_review_task(task.pk, worker_id='lost-worker', lease_seconds=60, now=stale_at)
        self.assertEqual(claimed.status, ReviewTaskStatus.RUNNING)
        run = _get_or_create_run(claimed)
        worker = f'task:{task.pk}:attempt:{claimed.attempts}'
        run.status = SkillRunStatus.RUNNING
        run.attempts = claimed.attempts
        run.worker_id = worker
        run.lease_expires_at = claimed.lease_expires_at
        run.started_at = stale_at
        run.save()
        s1 = run.steps.get(step_id='s1')
        s1.status = SkillRunStepStatus.DONE
        s1.attempts = 1
        s1.worker_id = ''
        s1.output = {'sections': 3, 'inputs_seen': ['document_id', 'issue_id']}
        s1.started_at = stale_at
        s1.finished_at = stale_at
        s1.lease_expires_at = None
        s1.save()
        s2 = run.steps.get(step_id='s2')
        s2.status = SkillRunStepStatus.RUNNING
        s2.attempts = step_attempts_running
        s2.worker_id = worker
        s2.started_at = stale_at
        s2.lease_expires_at = claimed.lease_expires_at
        s2.save()
        return run

    def test_recover_stale_runs_eager_resumes_from_pending_step_only(self):
        task = self._enqueue(enqueue=False)
        run = self._crash_state(task)
        report = recover_stale_runs()
        self.assertEqual(report.requeued_tasks, (task.pk,))
        self.assertEqual(report.failed_tasks, ())
        task.refresh_from_db()
        run.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.DONE)
        self.assertEqual(task.attempts, 2)
        self.assertFalse(task.manual_review_required)
        self.assertEqual(run.status, SkillRunStatus.DONE)
        self.assertEqual(run.attempts, 2)
        s1 = run.steps.get(step_id='s1')
        s2 = run.steps.get(step_id='s2')
        self.assertEqual(s1.status, SkillRunStepStatus.DONE)
        self.assertEqual(s1.attempts, 1)  # завершённый шаг не переисполнялся
        self.assertEqual(s2.status, SkillRunStepStatus.DONE)
        self.assertEqual(s2.attempts, 2)  # прерванная попытка + новая
        self.assertEqual(HANDLER_STATE['calls'], [])
        self.assertEqual(len(self.provider.calls), 1)
        logs = LLMCallLog.objects.filter(correlation_id=run.correlation_id)
        self.assertEqual(logs.count(), 1)
        self.assertEqual(logs.get().status, LLMCallLog.Status.OK)
        self.assertEqual(s2.llm_call_id, logs.get().pk)
        self.assertEqual(run.cost_spent, run.steps.get(step_id='s2').cost_est)

    def test_recover_without_enqueue_normalizes_and_next_attempt_completes(self):
        task = self._enqueue(enqueue=False)
        run = self._crash_state(task)
        report = recover_stale_runs(enqueue=False)
        self.assertEqual(report.requeued_tasks, (task.pk,))
        self.assertEqual(report.requeued_runs, (run.pk,))
        self.assertEqual(report.failed_runs, ())
        task.refresh_from_db()
        run.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.QUEUED)
        self.assertEqual(task.attempts, 1)
        self.assertEqual(task.failure_reason, 'lease_expired')
        self.assertEqual(run.status, SkillRunStatus.QUEUED)
        self.assertEqual(run.attempts, 1)
        self.assertEqual(run.worker_id, '')
        self.assertIsNone(run.lease_expires_at)
        s1 = run.steps.get(step_id='s1')
        s2 = run.steps.get(step_id='s2')
        self.assertEqual(s1.status, SkillRunStepStatus.DONE)
        self.assertEqual(s2.status, SkillRunStepStatus.PENDING)
        self.assertEqual(s2.attempts, 1)
        self.assertEqual(s2.worker_id, '')
        self.assertIsNone(s2.lease_expires_at)
        self.assertEqual(self.provider.calls, [])
        # Следующая попытка S-14 доводит прогон до done (executor — координатор)
        result = process_review_task(task.pk)
        self.assertEqual(result.status, ReviewTaskStatus.DONE)
        self.assertEqual(result.attempts, 2)
        run.refresh_from_db()
        self.assertEqual(run.status, SkillRunStatus.DONE)
        self.assertEqual(run.attempts, 2)
        s2.refresh_from_db()
        self.assertEqual(s2.status, SkillRunStepStatus.DONE)
        self.assertEqual(s2.attempts, 2)
        self.assertEqual(HANDLER_STATE['calls'], [])
        self.assertEqual(len(self.provider.calls), 1)

    def test_recover_task_attempts_exhausted_fails_run_manual(self):
        task = self._enqueue(enqueue=False, max_attempts=1)
        run = self._crash_state(task)
        report = recover_stale_runs(enqueue=False)
        self.assertEqual(report.failed_tasks, (task.pk,))
        self.assertEqual(report.failed_runs, (run.pk,))
        task.refresh_from_db()
        run.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.FAILED)
        self.assertTrue(task.manual_review_required)
        self.assertEqual(run.status, SkillRunStatus.FAILED)
        self.assertTrue(run.manual_review_required)
        self.assertEqual(run.failure_reason, 'attempts_exhausted')
        self.assertIn('проверка человеком', run.last_error)
        s1 = run.steps.get(step_id='s1')
        s2 = run.steps.get(step_id='s2')
        self.assertEqual(s1.status, SkillRunStepStatus.DONE)
        self.assertEqual(s2.status, SkillRunStepStatus.CANCELED)
        self.assertEqual(self.provider.calls, [])
        self.issue.refresh_from_db()
        self.assertEqual(self.issue.status, 'NEW')

    def test_step_attempts_exhausted_on_recovery_fails_run_and_task_manual(self):
        with self.settings(INSTITUTE_COORDINATOR_STEP_MAX_ATTEMPTS=2):
            task = self._enqueue(enqueue=False)
            run = self._crash_state(task, step_attempts_running=2)
            report = recover_stale_runs(enqueue=False)
        self.assertEqual(report.requeued_tasks, (task.pk,))
        self.assertEqual(report.failed_runs, (run.pk,))
        run.refresh_from_db()
        self.assertEqual(run.status, SkillRunStatus.FAILED)
        self.assertTrue(run.manual_review_required)
        self.assertEqual(run.failure_reason, 'step_attempts_exhausted')
        s2 = run.steps.get(step_id='s2')
        self.assertEqual(s2.status, SkillRunStepStatus.FAILED)
        self.assertEqual(s2.attempts, 2)
        self.assertEqual(s2.stop_reason, 'worker_lost')
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.QUEUED)
        # S-14 повторно захватывает задачу, координатор не переисполняет шаги
        result = process_review_task(task.pk)
        self.assertEqual(result.status, ReviewTaskStatus.FAILED)
        self.assertTrue(result.manual_review_required)
        self.assertEqual(result.attempts, 2)
        self.assertEqual(self.provider.calls, [])
        self.assertEqual(HANDLER_STATE['calls'], [])
        run.refresh_from_db()
        self.assertEqual(run.status, SkillRunStatus.FAILED)
        self.assertEqual(run.failure_reason, 'step_attempts_exhausted')

    def test_live_run_lease_blocks_second_worker(self):
        task = self._enqueue(enqueue=False)
        stale_at = timezone.now() - timedelta(minutes=1)
        claimed = claim_review_task(
            task.pk, worker_id='owner-worker', lease_seconds=600, now=stale_at,
        )
        run = _get_or_create_run(claimed)
        worker = f'task:{task.pk}:attempt:{claimed.attempts}'
        run.status = SkillRunStatus.RUNNING
        run.attempts = claimed.attempts
        run.worker_id = worker
        run.lease_expires_at = claimed.lease_expires_at  # ещё жива (now + ~9 мин)
        run.save()
        s2 = run.steps.get(step_id='s2')
        s2.status = SkillRunStepStatus.RUNNING
        s2.attempts = 1
        s2.worker_id = worker
        s2.lease_expires_at = claimed.lease_expires_at
        s2.save()
        self.assertIsNone(process_skill_run(run.pk, worker_id='intruder-worker'))
        run.refresh_from_db()
        self.assertEqual(run.status, SkillRunStatus.RUNNING)
        self.assertEqual(run.attempts, 1)
        self.assertEqual(run.worker_id, worker)
        s2.refresh_from_db()
        self.assertEqual(s2.status, SkillRunStepStatus.RUNNING)
        self.assertEqual(s2.attempts, 1)
        self.assertEqual(self.provider.calls, [])
        self.assertEqual(HANDLER_STATE['calls'], [])

    def test_heartbeat_extends_task_run_and_step_lease(self):
        task = self._enqueue(enqueue=False)
        claimed = claim_review_task(task.pk, worker_id='worker-A', lease_seconds=60)
        run = _get_or_create_run(claimed)
        worker = f'task:{task.pk}:attempt:{claimed.attempts}'
        run.status = SkillRunStatus.RUNNING
        run.attempts = claimed.attempts
        run.worker_id = worker
        run.lease_expires_at = claimed.lease_expires_at
        run.save()
        s2 = run.steps.get(step_id='s2')
        s2.status = SkillRunStepStatus.RUNNING
        s2.attempts = 1
        s2.worker_id = worker
        s2.lease_expires_at = claimed.lease_expires_at
        s2.save()
        now = timezone.now()
        ok = extend_lease(
            task.pk, worker_id=claimed.worker_id, attempt=claimed.attempts,
            lease_seconds=600, now=now,
        )
        self.assertTrue(ok)
        expected = now + timedelta(seconds=600)
        task.refresh_from_db()
        run.refresh_from_db()
        s2.refresh_from_db()
        self.assertEqual(task.lease_expires_at, expected)
        self.assertEqual(run.lease_expires_at, expected)
        self.assertEqual(s2.lease_expires_at, expected)
        # Чужой воркер не продлевает аренду прогона
        self.assertFalse(extend_lease(
            task.pk, worker_id='someone-else', attempt=claimed.attempts,
            lease_seconds=600, now=now + timedelta(seconds=1),
        ))
        run.refresh_from_db()
        self.assertEqual(run.lease_expires_at, expected)

    def test_beat_task_recover_stale_skill_runs_eager(self):
        task = self._enqueue(enqueue=False)
        run = self._crash_state(task)
        result = recover_stale_skill_runs.delay()
        self.assertTrue(result.successful())
        task.refresh_from_db()
        run.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.DONE)
        self.assertEqual(task.attempts, 2)
        self.assertEqual(run.status, SkillRunStatus.DONE)
        self.assertEqual(run.attempts, 2)
        self.assertEqual(len(self.provider.calls), 1)
        self.assertEqual(HANDLER_STATE['calls'], [])
        self.assertEqual(SkillRunStep.objects.filter(run=run, status='done').count(), 2)
        self.assertEqual(SkillRun.objects.filter(task=task).count(), 1)
