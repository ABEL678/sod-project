"""S-14: исполнитель, повторы, Celery eager/моки (без живого брокера)."""

from __future__ import annotations

import threading
from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone

from institute.domain.models import ReviewTask, ReviewTaskStatus
from institute.domain.services.dispatcher import (
    NonRetryableReviewError,
    ReviewExecutionError,
    claim_review_task,
    dispatch_queued_tasks,
    enqueue_review_task,
    get_executor,
    placeholder_executor,
    process_review_task,
    recover_stale_tasks,
)
from institute.tasks import recover_stale_review_tasks, run_review_task
from institute.tests import db_helpers
from issues.models import Issue

#: Разделяемое состояние фикстурных исполнителей (сброс в setUp).
FLAKY_STATE = {
    'calls': [],
    'remaining': 0,
    'exception': ReviewExecutionError,
    'message': 'временный сбой исполнителя (фикстура)',
}

FLAKY_EXECUTOR_PATH = 'institute.tests.test_dispatcher_tasks.flaky_executor'
UNRETRYABLE_EXECUTOR_PATH = 'institute.tests.test_dispatcher_tasks.unretryable_executor'
CRASH_EXECUTOR_PATH = 'institute.tests.test_dispatcher_tasks.crash_executor'


def flaky_executor(task):
    """Падает ``remaining`` раз указанным исключением, затем успешен."""
    FLAKY_STATE['calls'].append((task.pk, task.attempts))
    if FLAKY_STATE['remaining'] > 0:
        FLAKY_STATE['remaining'] -= 1
        raise FLAKY_STATE['exception'](FLAKY_STATE['message'])
    return None


def unretryable_executor(task):
    FLAKY_STATE['calls'].append((task.pk, task.attempts))
    raise NonRetryableReviewError('неисправимая ошибка исполнителя (фикстура)')


def crash_executor(task):
    """Ошибка не из иерархии ReviewExecutionError — тоже повторяемая."""
    FLAKY_STATE['calls'].append((task.pk, task.attempts))
    raise RuntimeError('внезапная ошибка исполнителя (фикстура)')


class DispatcherBase(TransactionTestCase):
    """TransactionTestCase: проверяем реальные коммиты и on_commit → Celery."""

    reset_sequences = False

    def setUp(self):
        FLAKY_STATE['calls'] = []
        FLAKY_STATE['remaining'] = 0
        FLAKY_STATE['exception'] = ReviewExecutionError
        FLAKY_STATE['message'] = 'временный сбой исполнителя (фикстура)'
        self.position = db_helpers.make_position()
        self.skill = db_helpers.make_approved_skill()
        self.grant = db_helpers.make_active_grant(self.position, self.skill)
        self.document, self.version, self.user = db_helpers.make_document_fixture()
        self.issue = db_helpers.make_issue(self.document, self.version, self.user)

    def _enqueue(self, **overrides):
        data = dict(
            position=self.position,
            skill=self.skill,
            document=self.document,
            version=self.version,
            issue=self.issue,
            enqueue=False,
        )
        data.update(overrides)
        return enqueue_review_task(**data)


@override_settings(
    INSTITUTE_REVIEW_EXECUTOR=FLAKY_EXECUTOR_PATH,
    CELERY_TASK_ALWAYS_EAGER=True,
)
class ExecutorRetryTests(DispatcherBase):
    def test_retryable_failure_requeues_and_next_attempt_succeeds_eager(self):
        FLAKY_STATE['remaining'] = 1
        task = self._enqueue(max_attempts=3)
        process_review_task(task.pk)
        self.assertEqual(FLAKY_STATE['calls'], [(task.pk, 1), (task.pk, 2)])
        task.refresh_from_db()
        # первая попытка вернула queued, вложенный повтор (eager) довёл до done
        self.assertEqual(task.status, ReviewTaskStatus.DONE)
        self.assertEqual(task.attempts, 2)
        self.assertFalse(task.manual_review_required)
        self.assertEqual(task.failure_reason, '')
        self.assertEqual(task.last_error, '')
        self.assertIsNone(task.lease_expires_at)
        self.assertIsNotNone(task.finished_at)

    def test_attempts_exhausted_stops_at_limit_and_requires_manual_review(self):
        FLAKY_STATE['remaining'] = 99
        task = self._enqueue(max_attempts=3)
        process_review_task(task.pk)
        self.assertEqual(FLAKY_STATE['calls'], [(task.pk, 1), (task.pk, 2), (task.pk, 3)])
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.FAILED)
        self.assertEqual(task.attempts, 3)
        self.assertTrue(task.manual_review_required)
        self.assertEqual(task.failure_reason, 'attempts_exhausted')
        self.assertIn('временный сбой исполнителя', task.last_error)
        self.assertIsNotNone(task.finished_at)
        self.assertIsNone(task.lease_expires_at)
        # бесконечной генерации нет: после исчерпания задача не захватывается
        self.assertIsNone(process_review_task(task.pk))
        self.assertEqual(len(FLAKY_STATE['calls']), 3)
        self.issue.refresh_from_db()
        self.assertEqual(self.issue.status, 'NEW')

    def test_max_attempts_from_task_is_respected(self):
        FLAKY_STATE['remaining'] = 99
        task = self._enqueue(max_attempts=2)
        process_review_task(task.pk)
        self.assertEqual(len(FLAKY_STATE['calls']), 2)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.FAILED)
        self.assertTrue(task.manual_review_required)
        self.assertEqual(task.failure_reason, 'attempts_exhausted')

    def test_unexpected_exception_is_recorded_and_retried(self):
        FLAKY_STATE['remaining'] = 99
        task = self._enqueue(max_attempts=2)
        with override_settings(INSTITUTE_REVIEW_EXECUTOR=CRASH_EXECUTOR_PATH):
            process_review_task(task.pk)
        self.assertEqual(len(FLAKY_STATE['calls']), 2)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.FAILED)
        self.assertEqual(task.failure_reason, 'attempts_exhausted')
        self.assertIn('RuntimeError', task.last_error)
        self.assertIn('внезапная ошибка исполнителя', task.last_error)

    def test_non_retryable_error_goes_to_manual_review_after_one_attempt(self):
        task = self._enqueue(max_attempts=5)
        with override_settings(INSTITUTE_REVIEW_EXECUTOR=UNRETRYABLE_EXECUTOR_PATH):
            result = process_review_task(task.pk)
        self.assertEqual(len(FLAKY_STATE['calls']), 1)
        self.assertEqual(result.status, ReviewTaskStatus.FAILED)
        self.assertEqual(result.attempts, 1)
        self.assertTrue(result.manual_review_required)
        self.assertEqual(result.failure_reason, 'execution_error')
        self.assertIn('неисправимая ошибка исполнителя', result.last_error)
        self.assertIsNone(process_review_task(task.pk))


@override_settings(CELERY_TASK_ALWAYS_EAGER=True)
class CeleryIntegrationTests(DispatcherBase):
    def test_enqueue_eager_executes_placeholder_and_marks_done(self):
        task = self._enqueue(enqueue=True)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.DONE)
        self.assertEqual(task.attempts, 1)
        self.assertFalse(task.manual_review_required)
        self.assertEqual(task.failure_reason, '')
        self.assertIsNotNone(task.started_at)
        self.assertIsNotNone(task.finished_at)
        self.assertIsNone(task.lease_expires_at)
        issue = Issue.objects.get(pk=self.issue.pk)
        self.assertEqual(issue.status, 'NEW')

    def test_enqueue_schedules_celery_task_by_id(self):
        with mock.patch('institute.tasks.run_review_task.delay') as delay:
            task = self._enqueue(enqueue=True)
        delay.assert_called_once_with(task.pk)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.QUEUED)
        self.assertEqual(task.attempts, 0)

    def test_broker_failure_is_recorded_on_queued_task(self):
        with mock.patch(
            'institute.tasks.run_review_task.delay',
            side_effect=ConnectionError('broker down (фикстура)'),
        ):
            task = self._enqueue(enqueue=True)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.QUEUED)
        self.assertEqual(task.attempts, 0)
        self.assertEqual(task.failure_reason, 'enqueue_failed')
        self.assertIn('broker down', task.last_error)
        # задача не потеряна: повторная отправка через команду/сервис
        with mock.patch('institute.tasks.run_review_task.delay') as delay:
            self.assertEqual(dispatch_queued_tasks(), (task.pk,))
        delay.assert_called_once_with(task.pk)

    def test_celery_task_delay_runs_placeholder(self):
        task = self._enqueue(enqueue=False)
        run_review_task.delay(task.pk)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.DONE)
        self.assertEqual(task.attempts, 1)

    def test_dispatch_queued_eager_runs_queued_tasks(self):
        task = self._enqueue(enqueue=False)
        ids = dispatch_queued_tasks()
        self.assertEqual(ids, (task.pk,))
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.DONE)
        self.assertEqual(task.attempts, 1)

    def test_recover_stale_task_redispatch_eager(self):
        task = self._enqueue(enqueue=False)
        stale_at = timezone.now() - timedelta(minutes=5)
        claim_review_task(task.pk, worker_id='w-lost', lease_seconds=60, now=stale_at)
        report = recover_stale_tasks()
        self.assertEqual(report.requeued, (task.pk,))
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.DONE)
        self.assertEqual(task.attempts, 2)

    def test_recover_celery_task_delay_runs_and_redispatches(self):
        task = self._enqueue(enqueue=False)
        stale_at = timezone.now() - timedelta(minutes=5)
        claim_review_task(task.pk, worker_id='w-lost', lease_seconds=60, now=stale_at)
        recover_stale_review_tasks.delay()
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.DONE)
        self.assertEqual(task.attempts, 2)

    def test_recover_stale_without_enqueue_leaves_queued(self):
        task = self._enqueue(enqueue=False)
        stale_at = timezone.now() - timedelta(minutes=5)
        claim_review_task(task.pk, worker_id='w-lost', lease_seconds=60, now=stale_at)
        report = recover_stale_tasks(enqueue=False)
        self.assertEqual(report.requeued, (task.pk,))
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.QUEUED)
        self.assertEqual(task.attempts, 1)
        self.assertEqual(ReviewTask.objects.count(), 1)


class ConcurrentClaimTests(DispatcherBase):
    """Два воркера не захватывают одну задачу (реальные транзакции, потоки)."""

    def test_concurrent_claim_has_exactly_one_winner(self):
        from django.db import connections

        task = self._enqueue(enqueue=False)
        workers = 4
        barrier = threading.Barrier(workers)
        winners = []
        lock = threading.Lock()
        errors = []

        def worker(index):
            try:
                barrier.wait(timeout=30)
                claimed = claim_review_task(
                    task.pk, worker_id=f'worker-{index}', lease_seconds=60,
                )
                if claimed is not None:
                    with lock:
                        winners.append(claimed.worker_id)
            except Exception as exc:  # noqa: BLE001 — поток обязан вернуть исход
                with lock:
                    errors.append(repr(exc))
            finally:
                connections.close_all()

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)

        self.assertEqual(errors, [])
        self.assertEqual(len(winners), 1, winners)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.RUNNING)
        self.assertEqual(task.attempts, 1)
        self.assertEqual(task.worker_id, winners[0])


class ExecutorResolutionTests(SimpleTestCase):
    def test_default_executor_is_placeholder(self):
        self.assertIs(get_executor(), placeholder_executor)
        self.assertIsNone(placeholder_executor(None))

    def test_custom_executor_from_settings(self):
        with override_settings(INSTITUTE_REVIEW_EXECUTOR=FLAKY_EXECUTOR_PATH):
            self.assertIs(get_executor(), flaky_executor)

    def test_invalid_executor_path_raises(self):
        with override_settings(INSTITUTE_REVIEW_EXECUTOR='institute.no_such_module.executor'):
            with self.assertRaises(ImproperlyConfigured):
                get_executor()

    def test_non_callable_executor_raises(self):
        with override_settings(INSTITUTE_REVIEW_EXECUTOR='django.conf.settings'):
            with self.assertRaises(ImproperlyConfigured):
                get_executor()

    def test_blank_executor_falls_back_to_placeholder(self):
        with override_settings(INSTITUTE_REVIEW_EXECUTOR='   '):
            self.assertIs(get_executor(), placeholder_executor)


class CeleryConfigTests(SimpleTestCase):
    def test_eager_default_and_registered_tasks(self):
        self.assertTrue(settings.CELERY_TASK_ALWAYS_EAGER)
        self.assertEqual(run_review_task.name, 'institute.run_review_task')
        self.assertEqual(
            recover_stale_review_tasks.name,
            'institute.recover_stale_review_tasks',
        )

    def test_beat_schedule_recovers_stale_tasks(self):
        entry = settings.CELERY_BEAT_SCHEDULE['institute-recover-stale-review-tasks']
        self.assertEqual(entry['task'], 'institute.recover_stale_review_tasks')
        self.assertEqual(entry['schedule'], 300.0)
