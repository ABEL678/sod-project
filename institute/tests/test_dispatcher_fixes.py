"""S-14: исправления по ревью — оценки/лимиты (M-1), повторная отправка queued (M-2),
машинные коды отказов (m-4), неверная настройка исполнителя (m-5), свежесть
вывода команды в eager-режиме (i-2).
"""

from __future__ import annotations

from decimal import Decimal
from io import StringIO
from unittest import mock

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import SimpleTestCase, TransactionTestCase, override_settings

from institute.domain.invariants import InvariantViolation
from institute.domain.models import (
    Position,
    ReviewTask,
    ReviewTaskFailureReason,
    ReviewTaskStatus,
    Skill,
)
from institute.domain.services.dispatcher import (
    DispatchRejected,
    claim_review_task,
    dispatch_document_review,
    enqueue_review_task,
    process_review_task,
    redispatch_queued_review_tasks as redispatch_service,
    validate_review_task,
)
from institute.tasks import (
    redispatch_queued_review_tasks as redispatch_task,
    run_review_task,
)
from institute.tests import db_helpers
from issues.models import Issue
from storage.domain.models import Document, DocumentVersion

#: Разделяемое состояние фикстурных исполнителей (сброс в setUp).
CALLS: list[tuple[int, int]] = []

COUNTING_EXECUTOR_PATH = 'institute.tests.test_dispatcher_fixes.counting_executor'
FAILING_EXECUTOR_PATH = 'institute.tests.test_dispatcher_fixes.failing_executor'


def counting_executor(task):
    CALLS.append((task.pk, task.attempts))
    return None


def failing_executor(task):
    CALLS.append((task.pk, task.attempts))
    raise RuntimeError('исполнитель всегда падает (фикстура)')


def codes_of(exc):
    return {violation.code for violation in getattr(exc, 'violations', ())}


class DispatcherFixesBase(TransactionTestCase):
    """TransactionTestCase: реальные коммиты и on_commit → Celery."""

    reset_sequences = False

    def setUp(self):
        CALLS.clear()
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


class EstimatePersistenceAndLimitsTests(DispatcherFixesBase):
    """M-1: оценки сохраняются в ReviewTask и проверяются на старте."""

    def test_create_persists_estimates(self):
        task = self._enqueue(
            estimated_cost=Decimal('50.00'), estimated_duration_seconds=120,
        )
        task.refresh_from_db()
        self.assertEqual(task.estimated_cost, Decimal('50.00'))
        self.assertEqual(task.estimated_duration_seconds, 120)
        self.assertEqual(str(task.cost_limit), '100.00')
        self.assertEqual(task.time_limit_seconds, 3600)

    def test_dispatch_document_review_passes_estimates_to_each_task(self):
        db_helpers.make_issue(self.document, self.version, self.user)
        tasks = dispatch_document_review(
            position=self.position, skill=self.skill,
            document=self.document, version=self.version, enqueue=False,
            estimated_cost=Decimal('42.50'), estimated_duration_seconds=90,
        )
        self.assertEqual(len(tasks), 2)
        for task in tasks:
            task.refresh_from_db()
            self.assertEqual(task.estimated_cost, Decimal('42.50'))
            self.assertEqual(task.estimated_duration_seconds, 90)

    def test_zero_defaults_are_saved_and_do_not_break_processing(self):
        task = self._enqueue()
        task.refresh_from_db()
        self.assertEqual(task.estimated_cost, Decimal('0'))
        self.assertEqual(task.estimated_duration_seconds, 0)
        self.assertEqual(validate_review_task(task), [])
        result = process_review_task(task.pk, executor=counting_executor)
        self.assertEqual(result.status, ReviewTaskStatus.DONE)
        self.assertEqual(result.attempts, 1)
        self.assertEqual(CALLS, [(task.pk, 1)])

    def test_create_rejects_estimate_above_current_limit(self):
        with self.assertRaises(InvariantViolation) as cost_ctx:
            self._enqueue(estimated_cost=Decimal('150.00'))
        self.assertIn('cost_limit_exceeded', set(cost_ctx.exception.codes))
        with self.assertRaises(InvariantViolation) as time_ctx:
            self._enqueue(estimated_duration_seconds=3601)
        self.assertIn('time_limit_exceeded', set(time_ctx.exception.codes))
        self.assertFalse(ReviewTask.objects.exists())

    def test_lowering_cost_limit_below_estimate_stops_before_executor(self):
        task = self._enqueue(estimated_cost=Decimal('50.00'))
        Position.objects.filter(pk=self.position.pk).update(
            task_cost_limit=Decimal('10.00'),
        )
        violations = validate_review_task(task)
        self.assertIn('cost_limit_exceeded', {v.code for v in violations})
        result = process_review_task(task.pk, executor=counting_executor)
        self.assertEqual(CALLS, [])
        self.assertEqual(result.status, ReviewTaskStatus.FAILED)
        self.assertTrue(result.manual_review_required)
        self.assertEqual(result.failure_reason, ReviewTaskFailureReason.INVARIANT_VIOLATION)
        self.assertIn('cost_limit_exceeded', result.last_error)
        self.assertEqual(result.attempts, 0)
        self.assertIsNone(result.started_at)
        self.assertIsNone(result.lease_expires_at)
        self.assertIsNotNone(result.finished_at)
        self.assertIsNone(claim_review_task(task.pk))
        self.issue.refresh_from_db()
        self.assertEqual(self.issue.status, 'NEW')

    def test_lowering_time_limit_below_estimate_stops_before_executor(self):
        task = self._enqueue(estimated_duration_seconds=1200)
        Position.objects.filter(pk=self.position.pk).update(
            task_time_limit_seconds=600,
        )
        result = process_review_task(task.pk, executor=counting_executor)
        self.assertEqual(CALLS, [])
        self.assertEqual(result.status, ReviewTaskStatus.FAILED)
        self.assertTrue(result.manual_review_required)
        self.assertEqual(result.failure_reason, ReviewTaskFailureReason.INVARIANT_VIOLATION)
        self.assertIn('time_limit_exceeded', result.last_error)
        self.assertEqual(result.attempts, 0)
        self.assertIsNone(claim_review_task(task.pk))

    def test_lowering_limit_below_snapshot_stops_even_with_zero_estimate(self):
        task = self._enqueue()  # оценка неизвестна (0), снимок 100.00 / 3600
        Position.objects.filter(pk=self.position.pk).update(
            task_cost_limit=Decimal('10.00'), task_time_limit_seconds=600,
        )
        codes = {v.code for v in validate_review_task(task)}
        self.assertIn('cost_limit_exceeded', codes)
        self.assertIn('time_limit_exceeded', codes)
        result = process_review_task(task.pk, executor=counting_executor)
        self.assertEqual(CALLS, [])
        self.assertEqual(result.status, ReviewTaskStatus.FAILED)
        self.assertTrue(result.manual_review_required)
        self.assertEqual(result.failure_reason, ReviewTaskFailureReason.INVARIANT_VIOLATION)
        self.assertEqual(result.attempts, 0)

    def test_estimate_above_snapshot_is_reported_even_if_position_limit_raised(self):
        task = self._enqueue(estimated_cost=Decimal('50.00'))
        Position.objects.filter(pk=self.position.pk).update(
            task_cost_limit=Decimal('200.00'),
        )
        ReviewTask.objects.filter(pk=task.pk).update(
            estimated_cost=Decimal('150.00'),
        )
        task.refresh_from_db()
        codes = {v.code for v in validate_review_task(task)}
        self.assertIn('cost_limit_exceeded', codes)

    def test_estimate_within_limits_runs_executor(self):
        task = self._enqueue(
            estimated_cost=Decimal('50.00'), estimated_duration_seconds=120,
        )
        result = process_review_task(task.pk, executor=counting_executor)
        self.assertEqual(result.status, ReviewTaskStatus.DONE)
        self.assertEqual(result.attempts, 1)
        self.assertEqual(CALLS, [(task.pk, 1)])
        self.assertFalse(result.manual_review_required)
        self.assertEqual(result.failure_reason, '')

    def test_estimate_equal_to_limit_is_allowed(self):
        task = self._enqueue(
            estimated_cost=Decimal('100.00'), estimated_duration_seconds=3600,
        )
        self.assertEqual(validate_review_task(task), [])
        result = process_review_task(task.pk, executor=counting_executor)
        self.assertEqual(result.status, ReviewTaskStatus.DONE)
        self.assertEqual(result.attempts, 1)
        self.assertEqual(CALLS, [(task.pk, 1)])


@override_settings(
    CELERY_TASK_ALWAYS_EAGER=True,
    INSTITUTE_REVIEW_EXECUTOR=COUNTING_EXECUTOR_PATH,
)
class RedispatchQueuedTests(DispatcherFixesBase):
    """M-2: beat переотправляет queued-задачи с failure_reason='enqueue_failed'."""

    def _enqueue_with_broker_down(self, **overrides):
        with mock.patch(
            'institute.tasks.run_review_task.delay',
            side_effect=ConnectionError('broker down (фикстура)'),
        ):
            task = self._enqueue(enqueue=True, **overrides)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.QUEUED)
        self.assertEqual(task.attempts, 0)
        self.assertEqual(task.failure_reason, ReviewTaskFailureReason.ENQUEUE_FAILED)
        self.assertIn('broker down', task.last_error)
        return task

    def test_beat_task_redispatches_and_executes_with_eager_broker(self):
        task = self._enqueue_with_broker_down(
            estimated_cost=Decimal('50.00'), estimated_duration_seconds=120,
        )
        result = redispatch_task()
        self.assertEqual(result, {'redispatched': [task.pk]})
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.DONE)
        self.assertEqual(task.attempts, 1)
        self.assertEqual(CALLS, [(task.pk, 1)])
        self.assertEqual(task.failure_reason, '')
        self.assertEqual(task.last_error, '')
        self.assertFalse(task.manual_review_required)
        self.assertIsNone(task.lease_expires_at)
        self.assertEqual(ReviewTask.objects.count(), 1)
        self.assertEqual(str(task.estimated_cost), '50.00')
        self.assertEqual(task.estimated_duration_seconds, 120)
        self.issue.refresh_from_db()
        self.assertEqual(self.issue.status, 'NEW')

    def test_beat_task_delay_entry_runs_redispatch(self):
        task = self._enqueue_with_broker_down()
        redispatch_task.delay()
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.DONE)
        self.assertEqual(task.attempts, 1)
        self.assertEqual(CALLS, [(task.pk, 1)])

    def test_successful_publish_clears_enqueue_failed_and_keeps_queued(self):
        task = self._enqueue_with_broker_down()
        with mock.patch('institute.tasks.run_review_task.delay') as delay:
            self.assertEqual(redispatch_service(), (task.pk,))
        delay.assert_called_once_with(task.pk)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.QUEUED)
        self.assertEqual(task.attempts, 0)
        self.assertEqual(task.failure_reason, '')
        self.assertEqual(task.last_error, '')
        self.assertEqual(CALLS, [])

    def test_repeated_broker_failure_keeps_reason_task_and_data(self):
        task = self._enqueue_with_broker_down(
            estimated_cost=Decimal('50.00'), estimated_duration_seconds=120,
        )
        task_pk = task.pk
        with mock.patch(
            'institute.tasks.run_review_task.delay',
            side_effect=ConnectionError('broker still down (фикстура)'),
        ) as delay:
            self.assertEqual(redispatch_task(), {'redispatched': []})
        delay.assert_called_once_with(task_pk)
        task.refresh_from_db()
        self.assertEqual(task.pk, task_pk)
        self.assertEqual(task.status, ReviewTaskStatus.QUEUED)
        self.assertEqual(task.attempts, 0)
        self.assertEqual(task.failure_reason, ReviewTaskFailureReason.ENQUEUE_FAILED)
        self.assertIn('broker still down', task.last_error)
        self.assertEqual(task.position_id, self.position.pk)
        self.assertEqual(task.skill_id, self.skill.pk)
        self.assertEqual(task.document_id, self.document.pk)
        self.assertEqual(task.version_id, self.version.pk)
        self.assertEqual(task.issue_id, self.issue.pk)
        self.assertEqual(str(task.estimated_cost), '50.00')
        self.assertEqual(task.estimated_duration_seconds, 120)
        self.assertEqual(CALLS, [])
        self.assertEqual(ReviewTask.objects.count(), 1)
        self.assertEqual(Issue.objects.count(), 1)
        self.assertEqual(Document.objects.count(), 1)
        self.assertEqual(DocumentVersion.objects.count(), 1)

    def test_duplicate_messages_and_repeated_beat_do_not_execute_twice(self):
        task = self._enqueue_with_broker_down()
        self.assertEqual(redispatch_task(), {'redispatched': [task.pk]})
        self.assertEqual(redispatch_task(), {'redispatched': []})
        # дубль сообщения брокера по уже выполненной задаче
        run_review_task.delay(task.pk)
        self.assertEqual(CALLS, [(task.pk, 1)])
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.DONE)
        self.assertEqual(task.attempts, 1)

    def test_ordinary_queued_task_is_not_redispatched(self):
        task = self._enqueue(enqueue=False)
        self.assertEqual(task.failure_reason, '')
        with mock.patch('institute.tasks.run_review_task.delay') as delay:
            self.assertEqual(redispatch_service(), ())
        delay.assert_not_called()
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.QUEUED)
        self.assertEqual(task.attempts, 0)

    def test_limit_is_respected_and_must_be_positive(self):
        second_issue = db_helpers.make_issue(self.document, self.version, self.user)
        with mock.patch(
            'institute.tasks.run_review_task.delay',
            side_effect=ConnectionError('broker down (фикстура)'),
        ):
            first = self._enqueue(enqueue=True)
            second = self._enqueue(enqueue=True, issue=second_issue)
        with mock.patch('institute.tasks.run_review_task.delay') as delay:
            self.assertEqual(redispatch_service(limit=1), (first.pk,))
        delay.assert_called_once_with(first.pk)
        with self.assertRaises(ValidationError):
            redispatch_service(limit=0)
        with self.assertRaises(ValidationError):
            redispatch_service(limit=True)
        second.refresh_from_db()
        self.assertEqual(second.status, ReviewTaskStatus.QUEUED)
        self.assertEqual(second.failure_reason, ReviewTaskFailureReason.ENQUEUE_FAILED)


class RedispatchScheduleTests(SimpleTestCase):
    def test_beat_schedule_registers_redispatch_task(self):
        entry = settings.CELERY_BEAT_SCHEDULE['institute-redispatch-queued-review-tasks']
        self.assertEqual(entry['task'], 'institute.redispatch_queued_review_tasks')
        self.assertEqual(entry['schedule'], 120.0)
        self.assertEqual(redispatch_task.name, 'institute.redispatch_queued_review_tasks')

    def test_dead_dispatch_error_choice_is_removed(self):
        values = {value for value, _label in ReviewTaskFailureReason.choices}
        self.assertNotIn('dispatch_error', values)
        self.assertIn('enqueue_failed', values)


class DispatchTargetValidationTests(DispatcherFixesBase):
    """m-4: None/несохранённые должность и скилл → DispatchRejected с кодом."""

    def _assert_rejected(self, expected_codes, reason_code, **overrides):
        with self.assertRaises(DispatchRejected) as ctx:
            self._enqueue(**overrides)
        self.assertEqual(codes_of(ctx.exception), set(expected_codes))
        self.assertEqual(ctx.exception.reason_code, reason_code)
        self.assertFalse(ReviewTask.objects.exists())
        return ctx.exception

    def test_position_none_is_rejected_with_machine_code(self):
        self._assert_rejected({'position_missing'}, 'position_missing', position=None)

    def test_unsaved_position_is_rejected_with_machine_code(self):
        self._assert_rejected({'unsaved'}, 'unsaved', position=Position())

    def test_skill_none_is_rejected_with_machine_code(self):
        self._assert_rejected({'skill_missing'}, 'skill_missing', skill=None)

    def test_unsaved_skill_is_rejected_with_machine_code(self):
        self._assert_rejected({'unsaved'}, 'unsaved', skill=Skill())

    def test_both_missing_reports_both_codes(self):
        self._assert_rejected(
            {'position_missing', 'skill_missing'}, 'position_missing',
            position=None, skill=None,
        )

    def test_position_with_unknown_pk_is_rejected_as_position_missing(self):
        self._assert_rejected(
            {'position_missing'}, 'position_missing', position=Position(pk=999999999),
        )

    def test_dispatch_document_review_rejects_missing_position_and_skill(self):
        with self.assertRaises(DispatchRejected) as ctx:
            dispatch_document_review(
                position=None, skill=self.skill, document=self.document,
                version=self.version, enqueue=False,
            )
        self.assertEqual(ctx.exception.reason_code, 'position_missing')
        with self.assertRaises(DispatchRejected) as ctx:
            dispatch_document_review(
                position=self.position, skill=None, document=self.document,
                version=self.version, enqueue=False,
            )
        self.assertEqual(ctx.exception.reason_code, 'skill_missing')
        self.assertFalse(ReviewTask.objects.exists())


class ExecutorMisconfigurationTests(DispatcherFixesBase):
    """m-5: неверный INSTITUTE_REVIEW_EXECUTOR не жжёт attempts и не виснет running."""

    @override_settings(INSTITUTE_REVIEW_EXECUTOR='institute.no_such_module.executor')
    def test_bad_executor_settings_fails_queued_task_without_attempt(self):
        task = self._enqueue(max_attempts=3)
        result = process_review_task(task.pk)
        self.assertIsNotNone(result)
        self.assertEqual(result.status, ReviewTaskStatus.FAILED)
        self.assertTrue(result.manual_review_required)
        self.assertEqual(result.failure_reason, ReviewTaskFailureReason.EXECUTION_ERROR)
        self.assertEqual(result.attempts, 0)
        self.assertIsNone(result.started_at)
        self.assertIsNone(result.lease_expires_at)
        self.assertIsNotNone(result.finished_at)
        self.assertIn('ImproperlyConfigured', result.last_error)
        self.assertIn('no_such_module', result.last_error)
        result.refresh_from_db()
        self.assertEqual(result.status, ReviewTaskStatus.FAILED)
        self.assertEqual(result.attempts, 0)
        self.assertEqual(CALLS, [])
        # задача не захватывается повторно и не висит running
        self.assertIsNone(process_review_task(task.pk))
        self.assertIsNone(claim_review_task(task.pk))
        self.issue.refresh_from_db()
        self.assertEqual(self.issue.status, 'NEW')

    @override_settings(INSTITUTE_REVIEW_EXECUTOR='django.conf.settings')
    def test_non_callable_executor_setting_fails_queued_task_without_attempt(self):
        task = self._enqueue()
        result = process_review_task(task.pk)
        self.assertEqual(result.status, ReviewTaskStatus.FAILED)
        self.assertTrue(result.manual_review_required)
        self.assertEqual(result.attempts, 0)
        self.assertIn('ImproperlyConfigured', result.last_error)

    @override_settings(INSTITUTE_REVIEW_EXECUTOR='institute.no_such_module.executor')
    def test_bad_executor_settings_do_not_touch_running_task(self):
        task = self._enqueue()
        claim_review_task(task.pk, worker_id='w-1', lease_seconds=60)
        self.assertIsNone(process_review_task(task.pk))
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.RUNNING)
        self.assertEqual(task.attempts, 1)
        self.assertEqual(task.worker_id, 'w-1')
        self.assertIsNotNone(task.lease_expires_at)

    @override_settings(INSTITUTE_REVIEW_EXECUTOR='institute.no_such_module.executor')
    def test_explicit_executor_argument_wins_over_broken_settings(self):
        task = self._enqueue()
        result = process_review_task(task.pk, executor=counting_executor)
        self.assertEqual(result.status, ReviewTaskStatus.DONE)
        self.assertEqual(result.attempts, 1)
        self.assertEqual(CALLS, [(task.pk, 1)])


@override_settings(
    CELERY_TASK_ALWAYS_EAGER=True,
    INSTITUTE_REVIEW_EXECUTOR=FAILING_EXECUTOR_PATH,
)
class CommandOutputFreshnessTests(DispatcherFixesBase):
    """i-2: в eager-режиме команда печатает фактическое состояние после вложенного повтора."""

    def test_run_task_command_prints_final_db_state_after_nested_eager_retry(self):
        task = self._enqueue(max_attempts=2)
        out = StringIO()
        call_command('institute_dispatch', '--run-task', str(task.pk), stdout=out)
        output = out.getvalue()
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.FAILED)
        self.assertEqual(task.attempts, 2)
        self.assertTrue(task.manual_review_required)
        self.assertEqual(task.failure_reason, ReviewTaskFailureReason.ATTEMPTS_EXHAUSTED)
        self.assertEqual(len(CALLS), 2)
        self.assertIn('status=failed', output)
        self.assertIn('attempts=2', output)
        self.assertIn('manual_review_required=True', output)
        self.assertIn('failure_reason=attempts_exhausted', output)
        self.assertNotIn('status=queued', output)
