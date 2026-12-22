"""S-14: диспетчер ReviewTask — комплектность, переходы, повторы, отмена, восстановление."""

from __future__ import annotations

from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib import admin
from django.contrib.auth.models import AnonymousUser
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import RequestFactory, TestCase
from django.utils import timezone

from institute.domain import invariants
from institute.domain.invariants import InvariantViolation
from institute.domain.models import (
    Position,
    ReviewTask,
    ReviewTaskFailureReason,
    ReviewTaskStatus,
)
from institute.domain.services import dispatcher, registry
from institute.domain.services.dispatcher import (
    ALLOWED_TRANSITIONS,
    DispatchError,
    DispatchRejected,
    NonRetryableReviewError,
    TaskStateError,
    cancel_review_task,
    claim_review_task,
    collect_completeness_violations,
    dispatch_document_review,
    dispatch_queued_tasks,
    enqueue_review_task,
    extend_lease,
    finish_failure,
    finish_success,
    process_review_task,
    recover_stale_tasks,
    validate_review_task,
)
from institute.tests import db_helpers
from issues.models import Issue
from storage.domain.models import Document, DocumentVersion, Project


def codes_of(exc):
    return {violation.code for violation in getattr(exc, 'violations', ())}


class DispatcherBase(TestCase):
    def setUp(self):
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

    def _new_document_in_same_project(self, code_suffix='2'):
        return Document.objects.create(
            project=self.document.project,
            section=self.document.section,
            code=f'W1-DOC-SAME-{code_suffix}-{self.document.pk}',
            name='Второй документ (фикстура)',
            doc_type='report',
            created_by=self.user,
        )

    def _new_version(self, document, number=2):
        return DocumentVersion.objects.create(
            document=document, version_number=number,
            file=f'documents/institute-test/fixture-v{number}.pdf',
            file_size=1, file_hash='', comment='', uploaded_by=self.user,
        )


class DispatcherCompletenessTests(DispatcherBase):
    def test_enqueue_creates_queued_task_and_does_not_change_issue_or_document(self):
        issue_status = self.issue.status
        document_state = self.document.state
        versions_before = DocumentVersion.objects.filter(document=self.document).count()

        task = self._enqueue(max_attempts=5)

        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.QUEUED)
        self.assertEqual(task.attempts, 0)
        self.assertEqual(task.max_attempts, 5)
        self.assertFalse(task.manual_review_required)
        self.assertEqual(task.failure_reason, '')
        self.assertEqual(task.last_error, '')
        self.assertIsNone(task.lease_expires_at)
        self.assertIsNone(task.started_at)
        self.assertIsNone(task.finished_at)
        self.assertEqual(task.position_id, self.position.pk)
        self.assertEqual(task.skill_id, self.skill.pk)
        self.assertEqual(task.issue_id, self.issue.pk)
        self.assertEqual(str(task.cost_limit), '100.00')
        self.assertEqual(task.time_limit_seconds, 3600)

        self.issue.refresh_from_db()
        self.document.refresh_from_db()
        self.assertEqual(self.issue.status, issue_status)
        self.assertIsNone(self.issue.closed_at)
        self.assertEqual(self.document.state, document_state)
        self.assertEqual(
            DocumentVersion.objects.filter(document=self.document).count(),
            versions_before,
        )

    def test_default_max_attempts_comes_from_setting(self):
        with self.settings(INSTITUTE_REVIEW_MAX_ATTEMPTS=7):
            task = self._enqueue()
        self.assertEqual(task.max_attempts, 7)

    def test_closed_issues_are_rejected(self):
        for closed_status in ('DONE', 'CLOSED', 'CANCELLED'):
            with self.subTest(status=closed_status):
                Issue.objects.filter(pk=self.issue.pk).update(status=closed_status)
                with self.assertRaises(DispatchRejected) as ctx:
                    self._enqueue()
                self.assertEqual(ctx.exception.reason_code, 'issue_not_open')
                self.assertEqual(codes_of(ctx.exception), {'issue_not_open'})
        self.assertFalse(ReviewTask.objects.exists())

    def test_issue_of_other_project_and_company_is_rejected(self):
        other_document, other_version, other_user = db_helpers.make_document_fixture()
        foreign_issue = db_helpers.make_issue(other_document, other_version, other_user)
        with self.assertRaises(DispatchRejected) as ctx:
            self._enqueue(issue=foreign_issue)
        codes = codes_of(ctx.exception)
        self.assertIn('issue_document_mismatch', codes)
        self.assertIn('issue_project_mismatch', codes)
        self.assertIn('issue_company_mismatch', codes)
        self.assertIn('issue_version_document_mismatch', codes)
        self.assertEqual(ctx.exception.reason_code, 'issue_document_mismatch')
        self.assertFalse(ReviewTask.objects.exists())

    def test_issue_of_same_project_other_document_has_only_document_mismatch(self):
        same_document = self._new_document_in_same_project()
        same_version = self._new_version(same_document)
        same_project_issue = db_helpers.make_issue(same_document, same_version, self.user)
        with self.assertRaises(DispatchRejected) as ctx:
            self._enqueue(issue=same_project_issue)
        self.assertEqual(
            codes_of(ctx.exception),
            {'issue_document_mismatch', 'issue_version_document_mismatch'},
        )

    def test_version_of_other_document_is_rejected(self):
        other_document, other_version, _ = db_helpers.make_document_fixture()
        with self.assertRaises(DispatchRejected) as ctx:
            self._enqueue(version=other_version)
        self.assertEqual(ctx.exception.reason_code, 'version_document_mismatch')
        self.assertFalse(ReviewTask.objects.exists())

    def test_deleted_document_is_rejected(self):
        Document.objects.filter(pk=self.document.pk).update(is_deleted=True)
        with self.assertRaises(DispatchRejected) as ctx:
            self._enqueue()
        self.assertIn('document_deleted', codes_of(ctx.exception))
        self.assertFalse(ReviewTask.objects.exists())

    def test_deleted_project_is_rejected(self):
        Project.objects.filter(pk=self.document.project_id).update(is_deleted=True)
        with self.assertRaises(DispatchRejected) as ctx:
            self._enqueue()
        self.assertIn('project_deleted', codes_of(ctx.exception))
        self.assertFalse(ReviewTask.objects.exists())

    def test_empty_or_missing_version_is_rejected(self):
        DocumentVersion.objects.filter(pk=self.version.pk).update(file='')
        self.version.refresh_from_db()
        with self.assertRaises(DispatchRejected) as ctx:
            self._enqueue()
        self.assertIn('version_empty', codes_of(ctx.exception))
        with self.assertRaises(DispatchRejected) as ctx:
            self._enqueue(version=None)
        self.assertIn('version_missing', codes_of(ctx.exception))
        self.assertFalse(ReviewTask.objects.exists())

    def test_missing_issue_is_rejected(self):
        with self.assertRaises(DispatchRejected) as ctx:
            self._enqueue(issue=None)
        self.assertEqual(ctx.exception.reason_code, 'issue_missing')
        self.assertFalse(ReviewTask.objects.exists())

    def test_issue_version_of_other_document_is_rejected(self):
        other_document, other_version, _ = db_helpers.make_document_fixture()
        inconsistent = Issue.objects.create(
            document=self.document, version=other_version, author=self.user,
            description='Неконсистентная фикстура.',
        )
        with self.assertRaises(DispatchRejected) as ctx:
            self._enqueue(issue=inconsistent)
        self.assertIn('issue_version_document_mismatch', codes_of(ctx.exception))

    def test_open_issue_of_previous_version_can_be_reviewed_on_new_version(self):
        new_version = self._new_version(self.document, number=2)
        task = self._enqueue(version=new_version, issue=self.issue)
        self.assertEqual(task.version_id, new_version.pk)
        self.assertEqual(task.issue.version_id, self.version.pk)
        self.issue.refresh_from_db()
        self.assertEqual(self.issue.status, 'NEW')

    def test_document_on_approval_is_allowed_and_its_state_is_not_changed(self):
        Document.objects.filter(pk=self.document.pk).update(state=Document.STATE_SHARED)
        self.document.refresh_from_db()
        task = self._enqueue()
        self.assertEqual(task.status, ReviewTaskStatus.QUEUED)
        self.document.refresh_from_db()
        self.assertEqual(self.document.state, Document.STATE_SHARED)

    def test_document_review_without_open_issues_is_rejected_not_silent(self):
        fresh_document, fresh_version, fresh_user = db_helpers.make_document_fixture()
        with self.assertRaises(DispatchRejected) as ctx:
            dispatch_document_review(
                position=self.position, skill=self.skill,
                document=fresh_document, version=fresh_version, enqueue=False,
            )
        self.assertEqual(ctx.exception.reason_code, 'no_open_issues')
        closed = db_helpers.make_issue(fresh_document, fresh_version, fresh_user, status='CLOSED')
        self.assertEqual(closed.status, 'CLOSED')
        with self.assertRaises(DispatchRejected) as ctx:
            dispatch_document_review(
                position=self.position, skill=self.skill,
                document=fresh_document, version=fresh_version, enqueue=False,
            )
        self.assertEqual(ctx.exception.reason_code, 'no_open_issues')
        self.assertFalse(ReviewTask.objects.exists())

    def test_document_review_creates_one_task_per_open_issue_and_skips_closed(self):
        second_open = db_helpers.make_issue(self.document, self.version, self.user)
        db_helpers.make_issue(self.document, self.version, self.user, status='CLOSED')
        tasks = dispatch_document_review(
            position=self.position, skill=self.skill,
            document=self.document, version=self.version, enqueue=False,
        )
        self.assertEqual(len(tasks), 2)
        self.assertEqual({task.issue_id for task in tasks}, {self.issue.pk, second_open.pk})
        self.assertTrue(all(task.status == ReviewTaskStatus.QUEUED for task in tasks))

    def test_duplicate_active_task_is_rejected_and_allowed_after_cancel(self):
        first = self._enqueue()
        with self.assertRaises(DispatchRejected) as ctx:
            self._enqueue()
        self.assertEqual(ctx.exception.reason_code, 'duplicate_active_task')
        self.assertEqual(ReviewTask.objects.count(), 1)
        cancel_review_task(first.pk, reason='фикстура')
        second = self._enqueue()
        self.assertNotEqual(second.pk, first.pk)
        self.assertEqual(ReviewTask.objects.count(), 2)

    def test_enqueue_calls_validator_and_rejects_missing_grant(self):
        spy = mock.patch(
            'institute.domain.services.review.invariants.validate_task_submission',
            wraps=invariants.validate_task_submission,
        )
        with spy as wrapped:
            self._enqueue()
            self.assertEqual(wrapped.call_count, 1)
        ReviewTask.objects.all().delete()
        registry.revoke_grant(self.grant, by='Тест (фикстура)', reason='фикстура')
        with self.assertRaises(InvariantViolation) as ctx:
            self._enqueue()
        self.assertIn('task_skill_not_granted', set(ctx.exception.codes))
        self.assertFalse(ReviewTask.objects.exists())

    def test_enqueue_stops_on_i8_missing_limits(self):
        Position.objects.filter(pk=self.position.pk).update(task_cost_limit=None)
        with self.assertRaises(InvariantViolation) as ctx:
            self._enqueue()
        self.assertIn('cost_limit_missing', set(ctx.exception.codes))
        self.assertFalse(ReviewTask.objects.exists())

    def test_enqueue_stops_on_ungranted_step_tool(self):
        ungranted_skill = db_helpers.make_approved_skill(
            code='TEST-SKILL-NOTOOL',
            steps=[{
                'step_id': 's1', 'kind': 'llm', 'prompt_ref': 'TEST-SKILL-NOTOOL/s1',
                'tools': ['mcp-cad-autocad.write'],
            }],
        )
        db_helpers.make_active_grant(self.position, ungranted_skill)
        with self.assertRaises(InvariantViolation) as ctx:
            self._enqueue(skill=ungranted_skill)
        self.assertIn('tool_not_granted', set(ctx.exception.codes))
        self.assertFalse(ReviewTask.objects.exists())

    def test_validate_review_task_reports_config_violations_after_creation(self):
        task = self._enqueue()
        self.assertEqual(validate_review_task(task), [])
        registry.revoke_grant(self.grant, by='Тест (фикстура)', reason='фикстура')
        violations = validate_review_task(task)
        self.assertIn('task_skill_not_granted', {v.code for v in violations})


class DispatcherStateMachineTests(DispatcherBase):
    def setUp(self):
        super().setUp()
        self.t0 = timezone.now()

    def _task(self, **overrides):
        return self._enqueue(**overrides)

    def test_transition_table_has_five_statuses_and_terminal_states(self):
        self.assertEqual(
            set(ALLOWED_TRANSITIONS),
            {ReviewTaskStatus.QUEUED, ReviewTaskStatus.RUNNING,
             ReviewTaskStatus.DONE, ReviewTaskStatus.FAILED, ReviewTaskStatus.CANCELED},
        )
        for terminal in (ReviewTaskStatus.DONE, ReviewTaskStatus.FAILED, ReviewTaskStatus.CANCELED):
            self.assertEqual(ALLOWED_TRANSITIONS[terminal], frozenset())

    def test_claim_moves_to_running_and_counts_attempt(self):
        task = self._task()
        claimed = claim_review_task(task.pk, worker_id='w-1', lease_seconds=60, now=self.t0)
        self.assertEqual(claimed.status, ReviewTaskStatus.RUNNING)
        self.assertEqual(claimed.attempts, 1)
        self.assertEqual(claimed.worker_id, 'w-1')
        self.assertEqual(claimed.started_at, self.t0)
        self.assertEqual(claimed.lease_expires_at, self.t0 + timedelta(seconds=60))
        claimed.refresh_from_db()
        self.assertEqual(claimed.status, ReviewTaskStatus.RUNNING)

    def test_double_claim_is_ignored(self):
        task = self._task()
        claim_review_task(task.pk, worker_id='w-1', lease_seconds=60, now=self.t0)
        second = claim_review_task(task.pk, worker_id='w-2', lease_seconds=60, now=self.t0)
        self.assertIsNone(second)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.RUNNING)
        self.assertEqual(task.attempts, 1)
        self.assertEqual(task.worker_id, 'w-1')

    def test_claim_with_exhausted_attempts_goes_to_manual_review_without_growing(self):
        task = self._task(max_attempts=1)
        ReviewTask.objects.filter(pk=task.pk).update(attempts=1)
        calls = []
        result = process_review_task(task.pk, executor=lambda t: calls.append(t.pk))
        self.assertEqual(calls, [])
        self.assertEqual(result.status, ReviewTaskStatus.FAILED)
        self.assertTrue(result.manual_review_required)
        self.assertEqual(result.failure_reason, ReviewTaskFailureReason.ATTEMPTS_EXHAUSTED)
        self.assertEqual(result.attempts, 1)
        self.assertIsNone(result.lease_expires_at)

    def test_claim_of_missing_or_non_queued_task_returns_none(self):
        self.assertIsNone(claim_review_task(999999))
        task = self._task()
        cancel_review_task(task.pk)
        self.assertIsNone(claim_review_task(task.pk))

    def test_process_runs_executor_once_and_marks_done(self):
        task = self._task()
        calls = []

        def executor(claimed_task):
            calls.append((claimed_task.pk, claimed_task.attempts))

        done = process_review_task(task.pk, executor=executor, worker_id='w-1', now=self.t0)
        self.assertEqual(done.status, ReviewTaskStatus.DONE)
        self.assertEqual(done.attempts, 1)
        self.assertEqual(done.worker_id, 'w-1')
        self.assertIsNotNone(done.started_at)
        self.assertIsNotNone(done.finished_at)
        self.assertIsNone(done.lease_expires_at)
        self.assertFalse(done.manual_review_required)
        self.assertEqual(done.failure_reason, '')
        self.assertEqual(calls, [(task.pk, 1)])
        # повторный вызов ничего не делает: задача уже done
        self.assertIsNone(process_review_task(task.pk, executor=executor))
        self.assertEqual(calls, [(task.pk, 1)])
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.DONE)

    def test_finish_success_ignores_foreign_or_stale_attempt(self):
        task = self._task()
        claim_review_task(task.pk, worker_id='w-1', lease_seconds=60, now=self.t0)
        finish_success(task.pk, worker_id='w-2', attempt=1, now=self.t0)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.RUNNING)
        finish_success(task.pk, worker_id='w-1', attempt=2, now=self.t0)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.RUNNING)
        finish_success(task.pk, worker_id='w-1', attempt=1, now=self.t0)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.DONE)

    def test_retryable_failure_requeues_until_limit_then_manual_review(self):
        task = self._task(max_attempts=3)
        for attempt in (1, 2):
            claim_review_task(
                task.pk, worker_id='w-1', lease_seconds=60, now=self.t0,
            )
            result = finish_failure(
                task.pk, worker_id='w-1', attempt=attempt,
                error='временный сбой (фикстура)', now=self.t0,
                schedule_retry=False,
            )
            self.assertEqual(result.status, ReviewTaskStatus.QUEUED)
            self.assertEqual(result.attempts, attempt)
            self.assertFalse(result.manual_review_required)
            self.assertEqual(result.failure_reason, ReviewTaskFailureReason.EXECUTION_ERROR)
            self.assertIn('временный сбой', result.last_error)
            self.assertIsNone(result.lease_expires_at)
            self.assertEqual(result.worker_id, '')
            self.assertIsNone(result.finished_at)
        claim_review_task(task.pk, worker_id='w-1', lease_seconds=60, now=self.t0)
        # устаревшая попытка (attempt=1) не завершает running-задачу
        finish_failure(
            task.pk, worker_id='w-1', attempt=1, error='stale',
            schedule_retry=False, now=self.t0,
        )
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.RUNNING)
        self.assertEqual(task.attempts, 3)
        failed = finish_failure(
            task.pk, worker_id='w-1', attempt=3,
            error='третий сбой (фикстура)', now=self.t0, schedule_retry=False,
        )
        self.assertEqual(failed.status, ReviewTaskStatus.FAILED)
        self.assertTrue(failed.manual_review_required)
        self.assertEqual(failed.failure_reason, ReviewTaskFailureReason.ATTEMPTS_EXHAUSTED)
        self.assertIn('третий сбой', failed.last_error)
        self.assertIsNotNone(failed.finished_at)
        self.assertIsNone(failed.lease_expires_at)
        self.assertIsNone(claim_review_task(task.pk, now=self.t0))
        self.assertEqual(ReviewTask.objects.filter(status='failed').count(), 1)

    def test_failure_before_limit_with_max_attempts_one_goes_to_manual(self):
        task = self._task(max_attempts=1)
        claim_review_task(task.pk, worker_id='w-1', lease_seconds=60, now=self.t0)
        failed = finish_failure(
            task.pk, worker_id='w-1', attempt=1, error='сбой',
            now=self.t0, schedule_retry=False,
        )
        self.assertEqual(failed.status, ReviewTaskStatus.FAILED)
        self.assertTrue(failed.manual_review_required)
        self.assertEqual(failed.failure_reason, ReviewTaskFailureReason.ATTEMPTS_EXHAUSTED)

    def test_non_retryable_failure_goes_to_manual_review_without_retry(self):
        task = self._task(max_attempts=5)
        claim_review_task(task.pk, worker_id='w-1', lease_seconds=60, now=self.t0)
        failed = finish_failure(
            task.pk, worker_id='w-1', attempt=1,
            error='NonRetryableReviewError: нельзя продолжать',
            retryable=False, failure_reason=ReviewTaskFailureReason.EXECUTION_ERROR,
            now=self.t0, schedule_retry=False,
        )
        self.assertEqual(failed.status, ReviewTaskStatus.FAILED)
        self.assertTrue(failed.manual_review_required)
        self.assertEqual(failed.failure_reason, 'execution_error')
        self.assertEqual(failed.attempts, 1)
        self.assertIsNone(claim_review_task(task.pk, now=self.t0))

    def test_cancel_queued_task(self):
        task = self._task()
        canceled = cancel_review_task(task.pk, reason='больше не нужно', by='Тест (фикстура)')
        self.assertEqual(canceled.status, ReviewTaskStatus.CANCELED)
        self.assertEqual(canceled.failure_reason, ReviewTaskFailureReason.CANCELED)
        self.assertIn('больше не нужно', canceled.last_error)
        self.assertIn('Тест (фикстура)', canceled.last_error)
        self.assertIsNotNone(canceled.finished_at)
        self.assertFalse(canceled.manual_review_required)
        calls = []
        self.assertIsNone(process_review_task(task.pk, executor=lambda t: calls.append(t.pk)))
        self.assertEqual(calls, [])
        with self.assertRaises(TaskStateError):
            cancel_review_task(task.pk)

    def test_cancel_running_task_discards_late_worker_result(self):
        task = self._task()
        claim_review_task(task.pk, worker_id='w-1', lease_seconds=60, now=self.t0)
        canceled = cancel_review_task(task.pk, reason='отмена в работе')
        self.assertEqual(canceled.status, ReviewTaskStatus.CANCELED)
        finish_success(task.pk, worker_id='w-1', attempt=1, now=self.t0)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.CANCELED)
        finish_failure(
            task.pk, worker_id='w-1', attempt=1, error='ошибка после отмены',
            schedule_retry=False, now=self.t0,
        )
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.CANCELED)

    def test_cancel_done_or_missing_task_raises(self):
        task = self._task()
        process_review_task(task.pk, executor=lambda t: None)
        with self.assertRaises(TaskStateError):
            cancel_review_task(task.pk)
        with self.assertRaises(DispatchError) as ctx:
            cancel_review_task(999999)
        self.assertEqual(str(ctx.exception.code), 'task_not_found')

    def test_validator_violation_at_start_stops_task_without_executor(self):
        task = self._task()
        registry.revoke_grant(self.grant, by='Тест (фикстура)', reason='фикстура')
        calls = []
        result = process_review_task(
            task.pk, executor=lambda t: calls.append(t.pk),
            worker_id='w-1', now=self.t0,
        )
        self.assertEqual(calls, [])
        self.assertEqual(result.status, ReviewTaskStatus.FAILED)
        self.assertTrue(result.manual_review_required)
        self.assertEqual(result.failure_reason, ReviewTaskFailureReason.INVARIANT_VIOLATION)
        self.assertIn('task_skill_not_granted', result.last_error)
        self.assertEqual(result.attempts, 0)
        self.assertIsNone(result.started_at)
        self.assertIsNotNone(result.finished_at)
        self.assertIsNone(result.lease_expires_at)
        self.assertIsNone(claim_review_task(task.pk))

    def test_completeness_lost_at_start_stops_task_without_executor(self):
        task = self._task()
        Issue.objects.filter(pk=self.issue.pk).update(status='CLOSED')
        calls = []
        result = process_review_task(
            task.pk, executor=lambda t: calls.append(t.pk),
            worker_id='w-1', now=self.t0,
        )
        self.assertEqual(calls, [])
        self.assertEqual(result.status, ReviewTaskStatus.FAILED)
        self.assertTrue(result.manual_review_required)
        self.assertEqual(result.failure_reason, ReviewTaskFailureReason.COMPLETENESS_LOST)
        self.assertIn('issue_not_open', result.last_error)
        self.assertEqual(result.attempts, 0)
        self.issue.refresh_from_db()
        self.assertEqual(self.issue.status, 'CLOSED')

    def test_extend_lease_only_for_owner_attempt(self):
        task = self._task()
        claim_review_task(task.pk, worker_id='w-1', lease_seconds=60, now=self.t0)
        self.assertTrue(extend_lease(
            task.pk, worker_id='w-1', attempt=1, lease_seconds=60,
            now=self.t0 + timedelta(seconds=30),
        ))
        task.refresh_from_db()
        self.assertEqual(task.lease_expires_at, self.t0 + timedelta(seconds=90))
        self.assertFalse(extend_lease(
            task.pk, worker_id='w-2', attempt=1, lease_seconds=60,
            now=self.t0 + timedelta(seconds=40),
        ))
        self.assertFalse(extend_lease(
            task.pk, worker_id='w-1', attempt=2, lease_seconds=60,
            now=self.t0 + timedelta(seconds=40),
        ))


class DispatcherRecoveryTests(DispatcherBase):
    def setUp(self):
        super().setUp()
        self.t0 = timezone.now()

    def test_recovery_requeues_expired_running_task_and_preserves_data(self):
        task = self._enqueue(max_attempts=3)
        claim_review_task(task.pk, worker_id='w-lost', lease_seconds=60, now=self.t0)
        snapshot = (
            ReviewTask.objects.count(), Issue.objects.count(),
            Document.objects.count(), DocumentVersion.objects.count(),
            self.issue.status, self.document.state,
        )
        early = recover_stale_tasks(now=self.t0 + timedelta(seconds=30), enqueue=False)
        self.assertEqual(early.requeued, ())
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.RUNNING)

        report = recover_stale_tasks(now=self.t0 + timedelta(seconds=61), enqueue=False)
        self.assertEqual(report.requeued, (task.pk,))
        self.assertEqual(report.failed, ())
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.QUEUED)
        self.assertEqual(task.attempts, 1)
        self.assertFalse(task.manual_review_required)
        self.assertEqual(task.failure_reason, ReviewTaskFailureReason.LEASE_EXPIRED)
        self.assertIn('истекла', task.last_error)
        self.assertIsNone(task.lease_expires_at)
        self.assertEqual(task.worker_id, '')
        self.assertIsNone(task.finished_at)
        self.assertEqual(snapshot, (
            ReviewTask.objects.count(), Issue.objects.count(),
            Document.objects.count(), DocumentVersion.objects.count(),
            self.issue.status, self.document.state,
        ))
        again = recover_stale_tasks(now=self.t0 + timedelta(seconds=62), enqueue=False)
        self.assertEqual(again.requeued, ())
        self.assertEqual(again.failed, ())

        reclaimed = claim_review_task(
            task.pk, worker_id='w-2', lease_seconds=60,
            now=self.t0 + timedelta(seconds=120),
        )
        self.assertEqual(reclaimed.status, ReviewTaskStatus.RUNNING)
        self.assertEqual(reclaimed.attempts, 2)
        self.assertEqual(reclaimed.worker_id, 'w-2')

    def test_recovery_after_last_attempt_goes_to_manual_review(self):
        task = self._enqueue(max_attempts=1)
        claim_review_task(task.pk, worker_id='w-lost', lease_seconds=60, now=self.t0)
        report = recover_stale_tasks(now=self.t0 + timedelta(seconds=61), enqueue=False)
        self.assertEqual(report.requeued, ())
        self.assertEqual(report.failed, (task.pk,))
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.FAILED)
        self.assertTrue(task.manual_review_required)
        self.assertEqual(task.failure_reason, ReviewTaskFailureReason.ATTEMPTS_EXHAUSTED)
        self.assertEqual(task.attempts, 1)
        self.assertIsNone(task.lease_expires_at)
        self.assertIsNotNone(task.finished_at)
        self.assertIn('истекла', task.last_error)
        self.assertIsNone(claim_review_task(task.pk, now=self.t0))

    def test_running_task_without_lease_is_recoverable(self):
        task = self._enqueue()
        claim_review_task(task.pk, worker_id='w-old', lease_seconds=60, now=self.t0)
        ReviewTask.objects.filter(pk=task.pk).update(lease_expires_at=None)
        report = recover_stale_tasks(now=self.t0, enqueue=False)
        self.assertEqual(report.requeued, (task.pk,))

    def test_recovery_limit_must_be_positive(self):
        with self.assertRaises(ValidationError):
            recover_stale_tasks(limit=0)


class DispatcherCommandAndAdminTests(DispatcherBase):
    def test_command_run_task_executes_once_and_reports_status(self):
        task = self._enqueue()
        out = StringIO()
        call_command('institute_dispatch', '--run-task', str(task.pk), stdout=out)
        output = out.getvalue()
        self.assertIn(f'run-task #{task.pk}', output)
        self.assertIn('status=done', output)
        self.assertIn('attempts=1', output)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.DONE)
        out2 = StringIO()
        call_command('institute_dispatch', '--run-task', str(task.pk), stdout=out2)
        self.assertIn('не захвачена', out2.getvalue())

    def test_command_requires_action(self):
        with self.assertRaises(CommandError):
            call_command('institute_dispatch', stdout=StringIO())
        with self.assertRaises(CommandError):
            call_command('institute_dispatch', '--limit', '0', '--recover', stdout=StringIO())

    def test_command_recover_without_enqueue(self):
        t0 = timezone.now() - timedelta(minutes=30)
        task = self._enqueue()
        claim_review_task(task.pk, worker_id='w-lost', lease_seconds=60, now=t0)
        out = StringIO()
        call_command('institute_dispatch', '--recover', '--no-enqueue', stdout=out)
        self.assertIn('requeued=1', out.getvalue())
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.QUEUED)
        self.assertEqual(task.attempts, 1)

    def test_command_dispatch_queued_schedules_celery_task(self):
        task = self._enqueue()
        with mock.patch('institute.tasks.run_review_task.delay') as delay:
            out = StringIO()
            call_command('institute_dispatch', '--dispatch-queued', stdout=out)
        delay.assert_called_once_with(task.pk)
        self.assertIn('dispatch-queued: 1', out.getvalue())
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.QUEUED)

    def test_queued_task_after_dispatch_queued_can_be_redispatched(self):
        task = self._enqueue()
        with mock.patch('institute.tasks.run_review_task.delay') as delay:
            self.assertEqual(dispatch_queued_tasks(), (task.pk,))
        delay.assert_called_once_with(task.pk)

    def test_admin_actions_cancel_and_recover_stale(self):
        model_admin = admin.site._registry[ReviewTask]
        self.assertIn('cancel_selected', model_admin.actions)
        self.assertIn('recover_stale', model_admin.actions)
        task = self._enqueue()
        request = RequestFactory().post('/')
        request.user = AnonymousUser()
        request.session = {}
        request._messages = FallbackStorage(request)
        model_admin.cancel_selected(request, ReviewTask.objects.filter(pk=task.pk))
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.CANCELED)

        t0 = timezone.now() - timedelta(minutes=30)
        second = self._enqueue()
        claim_review_task(second.pk, worker_id='w-lost', lease_seconds=60, now=t0)
        request2 = RequestFactory().post('/')
        request2.user = AnonymousUser()
        request2.session = {}
        request2._messages = FallbackStorage(request2)
        model_admin.recover_stale(request2, ReviewTask.objects.all())
        second.refresh_from_db()
        self.assertEqual(second.status, ReviewTaskStatus.QUEUED)
        self.assertTrue(list(request2._messages))
