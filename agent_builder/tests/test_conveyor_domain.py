"""Доменные тесты конвейера ИИ-задач (шаг 1.1, change agent-task-conveyor).

Проверяют: таблицы переходов статусов пакета и задачи полным перебором
(каждый разрешённый переход — True, каждый запрещённый, терминальный и
неизвестный — False), ``ensure_transition`` (код ``invalid_transition``),
retry-политику ``can_retry``, проверку лимитов ``validate_limits`` и guard
режимов доверия ``validate_batch_mode``.
"""

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from agent_builder.domain.conveyor.guards import (
    AUTO_ALLOWED_KINDS,
    BATCH_MODES,
    PROJECT_RESULT_KINDS,
    TASK_KINDS,
    validate_batch_mode,
)
from agent_builder.domain.conveyor.rules import (
    DEFAULT_MAX_PARALLEL,
    DEFAULT_MAX_RETRIES,
    DEFAULT_TASK_TIMEOUT_S,
    NO_RETRY_ERROR_CODES,
    TRANSIENT_ERROR_CODES,
    can_retry,
    validate_limits,
)
from agent_builder.domain.conveyor.states import (
    BATCH_STATUSES,
    BATCH_TRANSITIONS,
    TASK_STATUSES,
    TASK_TRANSITIONS,
    TERMINAL_BATCH_STATUSES,
    TERMINAL_TASK_STATUSES,
    can_transition,
    ensure_transition,
)

UNKNOWN = 'unknown_status'


class TransitionTablesTests(SimpleTestCase):
    def test_status_constants_match_spec(self):
        self.assertEqual(
            BATCH_STATUSES,
            ('draft', 'running', 'paused', 'stopping', 'cancelled', 'completed'),
        )
        self.assertEqual(
            TASK_STATUSES,
            ('pending', 'running', 'awaiting_human', 'succeeded',
             'failed', 'cancelled', 'skipped'),
        )
        self.assertEqual(TERMINAL_BATCH_STATUSES, frozenset({'cancelled', 'completed'}))
        self.assertEqual(
            TERMINAL_TASK_STATUSES,
            frozenset({'succeeded', 'failed', 'cancelled', 'skipped'}),
        )

    def test_terminal_statuses_match_transition_tables(self):
        for status in TERMINAL_BATCH_STATUSES:
            self.assertEqual(set(BATCH_TRANSITIONS[status]), set())
        for status in TERMINAL_TASK_STATUSES:
            self.assertEqual(set(TASK_TRANSITIONS[status]), set())

    def test_batch_transitions_exhaustive(self):
        for current in BATCH_STATUSES + (UNKNOWN,):
            for new in BATCH_STATUSES + (UNKNOWN,):
                expected = (
                    current in BATCH_TRANSITIONS
                    and new in BATCH_TRANSITIONS
                    and new in BATCH_TRANSITIONS[current]
                )
                self.assertEqual(
                    can_transition('batch', current, new), expected,
                    f'batch {current} → {new}',
                )

    def test_task_transitions_exhaustive(self):
        for current in TASK_STATUSES + (UNKNOWN,):
            for new in TASK_STATUSES + (UNKNOWN,):
                expected = (
                    current in TASK_TRANSITIONS
                    and new in TASK_TRANSITIONS
                    and new in TASK_TRANSITIONS[current]
                )
                self.assertEqual(
                    can_transition('task', current, new), expected,
                    f'task {current} → {new}',
                )

    def test_retry_transition_running_to_pending_allowed_for_task(self):
        self.assertTrue(can_transition('task', 'running', 'pending'))
        self.assertFalse(can_transition('batch', 'running', 'draft'))

    def test_unknown_entity_forbidden(self):
        for entity in ('', 'run', 'agent', None):
            self.assertFalse(can_transition(entity, 'pending', 'running'))

    def test_ensure_transition_allowed_returns_none(self):
        self.assertIsNone(ensure_transition('batch', 'draft', 'running'))
        self.assertIsNone(ensure_transition('task', 'pending', 'running'))

    def test_ensure_transition_forbidden_raises_with_code(self):
        with self.assertRaises(ValidationError) as ctx:
            ensure_transition('batch', 'completed', 'running')
        self.assertEqual(ctx.exception.code, 'invalid_transition')
        self.assertIn(
            'completed → running запрещён для batch',
            str(ctx.exception),
        )

    def test_ensure_transition_unknown_status_raises(self):
        for current, new in ((UNKNOWN, 'running'), ('pending', UNKNOWN),
                             (UNKNOWN, UNKNOWN)):
            with self.assertRaises(ValidationError) as ctx:
                ensure_transition('task', current, new)
            self.assertEqual(ctx.exception.code, 'invalid_transition')


class RetryPolicyTests(SimpleTestCase):
    def test_transient_code_within_limit(self):
        for code in TRANSIENT_ERROR_CODES:
            self.assertTrue(can_retry(code, 0, 2))
            self.assertTrue(can_retry(code, 1, 2))

    def test_transient_code_at_boundary_not_retried(self):
        for code in TRANSIENT_ERROR_CODES:
            self.assertFalse(can_retry(code, 2, 2))
            self.assertFalse(can_retry(code, 3, 2))

    def test_zero_max_retries_never_retries(self):
        for code in TRANSIENT_ERROR_CODES:
            self.assertFalse(can_retry(code, 0, 0))

    def test_each_no_retry_code_is_never_retried(self):
        for code in NO_RETRY_ERROR_CODES:
            self.assertFalse(can_retry(code, 0, 2))
            self.assertFalse(can_retry(code, 0, 5))

    def test_unknown_code_not_retried(self):
        self.assertFalse(can_retry('', 0, 5))
        self.assertFalse(can_retry('something_else', 0, 5))

    def test_code_sets_match_spec_and_disjoint(self):
        self.assertEqual(
            TRANSIENT_ERROR_CODES,
            frozenset({'timeout', 'unavailable', '5xx', 'rate_limited'}),
        )
        self.assertEqual(
            NO_RETRY_ERROR_CODES,
            frozenset({
                'guardrail_violation', 'verification_failed',
                'invalid_input', 'tool_not_allowed',
            }),
        )
        self.assertEqual(TRANSIENT_ERROR_CODES & NO_RETRY_ERROR_CODES, frozenset())


class LimitsValidationTests(SimpleTestCase):
    def test_defaults_and_boundaries_pass(self):
        validate_limits(
            DEFAULT_MAX_PARALLEL, DEFAULT_MAX_RETRIES, DEFAULT_TASK_TIMEOUT_S,
        )
        validate_limits(1, 0, 60)
        validate_limits(20, 5, 3600)

    def _assert_invalid(self, max_parallel, max_retries, task_timeout_s):
        with self.assertRaises(ValidationError) as ctx:
            validate_limits(max_parallel, max_retries, task_timeout_s)
        self.assertEqual(ctx.exception.code, 'limits_invalid')
        return ' '.join(ctx.exception.messages)

    def test_max_parallel_out_of_range(self):
        for value in (0, 21, -1):
            text = self._assert_invalid(value, 2, 900)
            self.assertIn('max_parallel', text)

    def test_max_retries_out_of_range(self):
        for value in (-1, 6):
            text = self._assert_invalid(5, value, 900)
            self.assertIn('max_retries', text)

    def test_task_timeout_out_of_range(self):
        for value in (59, 3601):
            text = self._assert_invalid(5, 2, value)
            self.assertIn('task_timeout_s', text)

    def test_message_lists_all_violated_fields_and_ranges(self):
        text = self._assert_invalid(0, 6, 10)
        for fragment in ('max_parallel', '1..20', 'max_retries', '0..5',
                         'task_timeout_s', '60..3600'):
            self.assertIn(fragment, text)


class BatchModeGuardTests(SimpleTestCase):
    def test_constants_match_spec(self):
        self.assertEqual(BATCH_MODES, frozenset({'manual', 'semi', 'auto'}))
        self.assertEqual(
            TASK_KINDS,
            frozenset({'graph_run', 'vor_generation', 'ai_check', 'report'}),
        )
        self.assertEqual(
            PROJECT_RESULT_KINDS,
            frozenset({'graph_run', 'vor_generation', 'ai_check'}),
        )
        self.assertEqual(AUTO_ALLOWED_KINDS, frozenset({'report'}))

    def test_manual_and_semi_allow_any_task_kinds(self):
        for mode in ('manual', 'semi'):
            for kind in TASK_KINDS:
                validate_batch_mode(mode, [kind])
            validate_batch_mode(mode, sorted(TASK_KINDS))

    def test_auto_allows_only_whitelist(self):
        validate_batch_mode('auto', ['report'])
        validate_batch_mode('auto', AUTO_ALLOWED_KINDS)

    def test_auto_rejects_each_project_result_kind(self):
        for kind in PROJECT_RESULT_KINDS:
            with self.assertRaises(ValidationError) as ctx:
                validate_batch_mode('auto', [kind])
            self.assertEqual(ctx.exception.code, 'batch_auto_kind_not_allowed')
        with self.assertRaises(ValidationError) as ctx:
            validate_batch_mode('auto', ['report', 'graph_run'])
        self.assertEqual(ctx.exception.code, 'batch_auto_kind_not_allowed')

    def test_unknown_mode_rejected(self):
        with self.assertRaises(ValidationError) as ctx:
            validate_batch_mode('turbo', ['report'])
        self.assertEqual(ctx.exception.code, 'batch_mode_invalid')

    def test_unknown_kind_rejected(self):
        with self.assertRaises(ValidationError) as ctx:
            validate_batch_mode('manual', ['graph_run', 'shell_exec'])
        self.assertEqual(ctx.exception.code, 'batch_kind_invalid')

    def test_empty_kinds_rejected(self):
        for kinds in ([], (), set(), None):
            with self.assertRaises(ValidationError) as ctx:
                validate_batch_mode('manual', kinds)
            self.assertEqual(ctx.exception.code, 'batch_kind_invalid')

    def test_mode_checked_before_kinds(self):
        with self.assertRaises(ValidationError) as ctx:
            validate_batch_mode('turbo', [])
        self.assertEqual(ctx.exception.code, 'batch_mode_invalid')
