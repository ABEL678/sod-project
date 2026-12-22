"""S-31a: рестарт/восстановление по аренде S-14, heartbeat, без двойных шагов."""

from __future__ import annotations

import threading
import time
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from ai_checks.domain.models import LLMCallLog
from institute.domain.coordinator_models import (
    SkillRun,
    SkillRunStatus,
    SkillRunStep,
    SkillRunStepStatus,
)
from institute.domain.models import ReviewTask, ReviewTaskStatus
from institute.domain.services import coordinator as coordinator_module
from institute.domain.services import dispatcher as dispatcher_module
from institute.domain.services.coordinator import (
    _claim_run,
    _get_or_create_run,
    cancel_skill_run,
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

    def _heartbeat_threads(self, run):
        return [t for t in threading.enumerate() if t.name == f'skill-run-heartbeat-{run.pk}']

    def test_executor_heartbeat_keeps_task_run_and_step_lease_alive_during_long_handler(self):
        task = self._enqueue(enqueue=False)
        observed = {}

        def slow_handler(context):
            time.sleep(2.5)  # дольше короткой аренды 2 с — без heartbeat она бы истекла
            observed['task'] = ReviewTask.objects.get(pk=task.pk)
            observed['run'] = SkillRun.objects.get(task_id=task.pk)
            observed['step'] = SkillRunStep.objects.get(run_id=observed['run'].pk, step_id='s1')
            observed['recovery'] = recover_stale_runs(enqueue=False)
            observed['second_claim'] = claim_review_task(task.pk, worker_id='second-worker', lease_seconds=60)
            observed['intruder'] = process_skill_run(observed['run'].pk, worker_id='intruder-worker')
            return {'slow': True}

        HANDLER_STATE['callback'] = slow_handler
        before = timezone.now()
        result = process_review_task(task.pk, lease_seconds=2)
        deadline = before + timedelta(seconds=2)
        self.assertEqual(result.status, ReviewTaskStatus.DONE)
        self.assertEqual(result.attempts, 1)
        self.assertGreater(observed['task'].lease_expires_at, deadline)
        self.assertGreater(observed['run'].lease_expires_at, deadline)
        self.assertGreater(observed['step'].lease_expires_at, deadline)
        self.assertEqual(observed['step'].status, SkillRunStepStatus.RUNNING)
        self.assertEqual(observed['recovery'].requeued_tasks, ())
        self.assertEqual(observed['recovery'].failed_tasks, ())
        self.assertIsNone(observed['second_claim'])
        self.assertIsNone(observed['intruder'])
        self.assertEqual(len(self.provider.calls), 1)  # единственный платный вызов
        run = SkillRun.objects.get(task=task)
        self.assertEqual(run.status, SkillRunStatus.DONE)
        self.assertEqual(run.attempts, 1)
        self.assertIsNone(run.lease_expires_at)
        task.refresh_from_db()
        self.assertIsNone(task.lease_expires_at)
        self.assertEqual(self._heartbeat_threads(run), [])  # поток остановлен в finally
        time.sleep(1.0)  # > интервала heartbeat: после терминального статуса аренда не продлевается
        run.refresh_from_db()
        task.refresh_from_db()
        self.assertIsNone(run.lease_expires_at)
        self.assertIsNone(task.lease_expires_at)
        self.assertEqual(self._heartbeat_threads(run), [])

    def test_heartbeat_does_not_extend_after_cancel_or_terminal_run(self):
        task = self._enqueue(enqueue=False)
        observed = {}

        def cancel_then_wait(context):
            cancel_skill_run(context['run_id'], reason='отмена во время долгого handler')
            observed['lease_at_cancel'] = ReviewTask.objects.get(pk=task.pk).lease_expires_at
            time.sleep(1.4)
            return {'canceled': True}

        HANDLER_STATE['callback'] = cancel_then_wait
        claimed = claim_review_task(task.pk, worker_id='worker-A', lease_seconds=2)
        run = _get_or_create_run(claimed)
        worker = f'task:{task.pk}:attempt:{claimed.attempts}'
        result = process_skill_run(
            run.pk, worker_id=worker, lease_expires_at=claimed.lease_expires_at,
            task_claim=(task.pk, claimed.worker_id, claimed.attempts),
        )
        result.refresh_from_db()
        self.assertEqual(result.status, SkillRunStatus.CANCELED)
        self.assertEqual(result.steps.get(step_id='s1').status, SkillRunStepStatus.CANCELED)
        self.assertIsNone(result.lease_expires_at)
        self.assertEqual(len(HANDLER_STATE['calls']), 1)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.RUNNING)  # отменён только прогон
        self.assertEqual(task.lease_expires_at, observed['lease_at_cancel'])
        self.assertEqual(self._heartbeat_threads(run), [])
        time.sleep(0.9)
        task.refresh_from_db()
        result.refresh_from_db()
        self.assertEqual(task.lease_expires_at, observed['lease_at_cancel'])
        self.assertIsNone(result.lease_expires_at)
        self.assertIsNone(result.steps.get(step_id='s2').lease_expires_at)

    def test_interleaving_new_claim_new_lease_survives_old_normalization(self):
        task = self._enqueue(enqueue=False)
        run = self._crash_state(task)
        original = dispatcher_module.recover_stale_tasks
        captured = {}

        def recover_then_new_worker(**kwargs):
            report = original(**kwargs)
            captured['report'] = report
            claimed = claim_review_task(task.pk, worker_id='new-worker', lease_seconds=600)
            captured['claimed'] = claimed
            new_worker = f'task:{task.pk}:attempt:{claimed.attempts}'
            captured['new_worker'] = new_worker
            captured['reclaimed'] = _claim_run(
                run.pk, new_worker, claimed.lease_expires_at, timezone.now(),
            )
            return report

        with mock.patch.object(
            dispatcher_module, 'recover_stale_tasks', side_effect=recover_then_new_worker,
        ):
            report = recover_stale_runs(enqueue=False)
        self.assertEqual(captured['report'].requeued, (task.pk,))
        self.assertEqual(captured['claimed'].status, ReviewTaskStatus.RUNNING)
        self.assertEqual(captured['claimed'].attempts, 2)
        self.assertEqual(captured['reclaimed'].status, SkillRunStatus.RUNNING)
        self.assertEqual(report.requeued_tasks, (task.pk,))
        self.assertEqual(report.requeued_runs, ())
        self.assertEqual(report.failed_runs, ())
        task.refresh_from_db()
        run.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.RUNNING)
        self.assertEqual(task.attempts, 2)
        self.assertEqual(task.worker_id, 'new-worker')
        self.assertEqual(run.status, SkillRunStatus.RUNNING)
        self.assertEqual(run.attempts, 2)
        self.assertEqual(run.worker_id, captured['new_worker'])
        self.assertEqual(run.lease_expires_at, captured['claimed'].lease_expires_at)
        s2 = run.steps.get(step_id='s2')
        self.assertEqual(s2.status, SkillRunStepStatus.PENDING)  # сброшен новым claim, не старым recovery
        self.assertEqual(s2.attempts, 1)
        self.assertEqual(s2.worker_id, '')
        # Повторный recovery идемпотентен: свежая аренда не тронута, провайдер не вызывался.
        again = recover_stale_runs(enqueue=False)
        self.assertEqual(again.requeued_tasks, ())
        self.assertEqual(again.failed_tasks, ())
        self.assertEqual(again.requeued_runs, ())
        self.assertEqual(again.failed_runs, ())
        run.refresh_from_db()
        task.refresh_from_db()
        self.assertEqual(run.status, SkillRunStatus.RUNNING)
        self.assertEqual(run.attempts, 2)
        self.assertEqual(run.worker_id, captured['new_worker'])
        self.assertEqual(run.lease_expires_at, captured['claimed'].lease_expires_at)
        self.assertEqual(task.attempts, 2)
        self.assertEqual(task.status, ReviewTaskStatus.RUNNING)
        self.assertEqual(self.provider.calls, [])

    def test_recovery_does_not_reset_running_with_fresh_lease(self):
        task = self._enqueue(enqueue=False)
        run = self._crash_state(task)
        fresh = timezone.now() + timedelta(minutes=10)
        SkillRun.objects.filter(pk=run.pk).update(lease_expires_at=fresh)
        report = recover_stale_runs(enqueue=False)
        self.assertEqual(report.requeued_tasks, (task.pk,))
        self.assertEqual(report.requeued_runs, ())
        run.refresh_from_db()
        task.refresh_from_db()
        self.assertEqual(run.status, SkillRunStatus.RUNNING)
        self.assertEqual(run.attempts, 1)
        self.assertEqual(run.worker_id, f'task:{task.pk}:attempt:1')
        self.assertEqual(run.lease_expires_at, fresh)
        self.assertEqual(run.steps.get(step_id='s2').status, SkillRunStepStatus.RUNNING)
        self.assertEqual(task.status, ReviewTaskStatus.QUEUED)
        self.assertEqual(self.provider.calls, [])

    def _crash_after_llm_log(self, *, before_call=False):
        task = self._enqueue(enqueue=False)
        claimed = claim_review_task(task.pk, worker_id='worker-A', lease_seconds=60)
        run = _get_or_create_run(claimed)
        worker = f'task:{task.pk}:attempt:{claimed.attempts}'
        s2_pk = run.steps.get(step_id='s2').pk
        real_complete = coordinator_module._complete_step_ok

        def crash_after_log(*args, **kwargs):
            step_pk = args[1] if len(args) > 1 else kwargs.get('step_pk')
            if step_pk == s2_pk:
                raise RuntimeError('сбой воркера после LLMCallLog до SkillRunStep.done')
            return real_complete(*args, **kwargs)

        with mock.patch.object(coordinator_module, '_complete_step_ok', side_effect=crash_after_log):
            if before_call:
                from ai_checks.domain import llm_journal

                def crash_inside_call(*args, **kwargs):
                    raise RuntimeError('обрыв до записи журнала')

                with mock.patch.object(llm_journal, 'complete_and_log', side_effect=crash_inside_call):
                    with self.assertRaises(RuntimeError):
                        process_skill_run(
                            run.pk, worker_id=worker, lease_expires_at=claimed.lease_expires_at,
                        )
            else:
                with self.assertRaises(RuntimeError):
                    process_skill_run(
                        run.pk, worker_id=worker, lease_expires_at=claimed.lease_expires_at,
                    )
        return task, claimed, run, s2_pk

    def _expire_all_leases(self, task, run, step_pk):
        past = timezone.now() - timedelta(minutes=5)
        ReviewTask.objects.filter(pk=task.pk).update(lease_expires_at=past)
        SkillRun.objects.filter(pk=run.pk).update(lease_expires_at=past)
        SkillRunStep.objects.filter(pk=step_pk).update(lease_expires_at=past)

    def test_crash_after_llm_log_is_manual_no_second_call_and_cost_once(self):
        task, claimed, run, s2_pk = self._crash_after_llm_log()
        s2 = SkillRunStep.objects.get(pk=s2_pk)
        self.assertEqual(len(self.provider.calls), 1)
        self.assertEqual(s2.status, SkillRunStepStatus.RUNNING)
        self.assertEqual(s2.attempts, 1)
        self.assertIsNotNone(s2.llm_invocation_started_at)  # намерение durable ДО вызова
        self.assertIsNone(s2.llm_call_id)
        logs = list(LLMCallLog.objects.filter(correlation_id=run.correlation_id))
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0].status, LLMCallLog.Status.OK)
        run.refresh_from_db()
        self.assertEqual(run.cost_spent, Decimal('0'))  # шаг ещё не завершён
        self.assertEqual(self._heartbeat_threads(run), [])
        self._expire_all_leases(task, run, s2_pk)

        report = recover_stale_runs()  # eager: recovery + повторная отправка S-14
        self.assertEqual(report.requeued_tasks, (task.pk,))
        self.assertEqual(report.requeued_runs, ())
        self.assertEqual(report.failed_runs, (run.pk,))
        task.refresh_from_db()
        run.refresh_from_db()
        s2.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.FAILED)
        self.assertTrue(task.manual_review_required)
        self.assertEqual(task.attempts, 2)  # S-14 переотправил, но провайдер не вызывался
        self.assertEqual(run.status, SkillRunStatus.FAILED)
        self.assertTrue(run.manual_review_required)
        self.assertEqual(run.failure_reason, 'llm_result_lost')
        self.assertIn('at-most-once', run.last_error)
        self.assertEqual(run.attempts, 1)
        self.assertEqual(run.cost_spent, Decimal('2.0000'))  # первая попытка учтена ровно один раз
        self.assertEqual(run.prompt_tokens, 1000)
        self.assertEqual(run.completion_tokens, 500)
        self.assertEqual(s2.status, SkillRunStepStatus.FAILED)
        self.assertEqual(s2.attempts, 1)  # повторной попытки шага не было
        self.assertEqual(s2.stop_reason, 'llm_result_lost')
        self.assertIn('at-most-once', s2.error)
        self.assertEqual(s2.llm_call_id, logs[0].pk)
        self.assertEqual(s2.cost_est, Decimal('2.0000'))
        self.assertEqual(len(self.provider.calls), 1)  # второй платный вызов НЕ сделан
        self.assertEqual(LLMCallLog.objects.filter(correlation_id=run.correlation_id).count(), 1)
        self.assertEqual(len(HANDLER_STATE['calls']), 1)  # s1 не переисполнялся
        # Повторный recovery идемпотентен: стоимость и журнал не дублируются.
        again = recover_stale_runs()
        self.assertEqual(again.requeued_tasks, ())
        self.assertEqual(again.failed_tasks, ())
        self.assertEqual(again.failed_runs, ())
        run.refresh_from_db()
        self.assertEqual(run.cost_spent, Decimal('2.0000'))
        self.assertEqual(len(self.provider.calls), 1)
        self.assertEqual(LLMCallLog.objects.filter(correlation_id=run.correlation_id).count(), 1)

    def test_crash_during_provider_call_without_journal_is_outcome_unknown_manual(self):
        task, claimed, run, s2_pk = self._crash_after_llm_log(before_call=True)
        s2 = SkillRunStep.objects.get(pk=s2_pk)
        self.assertIsNotNone(s2.llm_invocation_started_at)
        self.assertEqual(s2.status, SkillRunStepStatus.RUNNING)
        self.assertEqual(self.provider.calls, [])  # до провайдера не дошло
        self.assertEqual(LLMCallLog.objects.filter(correlation_id=run.correlation_id).count(), 0)
        self._expire_all_leases(task, run, s2_pk)
        report = recover_stale_runs(enqueue=False)
        self.assertEqual(report.failed_runs, (run.pk,))
        run.refresh_from_db()
        s2.refresh_from_db()
        self.assertEqual(run.status, SkillRunStatus.FAILED)
        self.assertTrue(run.manual_review_required)
        self.assertEqual(run.failure_reason, 'llm_outcome_unknown')
        self.assertIn('исход неизвестен', run.last_error.lower())
        self.assertEqual(run.cost_spent, Decimal('0'))
        self.assertEqual(s2.status, SkillRunStepStatus.FAILED)
        self.assertEqual(s2.attempts, 1)
        self.assertEqual(s2.stop_reason, 'llm_outcome_unknown')
        self.assertEqual(self.provider.calls, [])  # неопределённость → без автоповтора
        self.assertEqual(LLMCallLog.objects.filter(correlation_id=run.correlation_id).count(), 0)
