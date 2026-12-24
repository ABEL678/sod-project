"""Волна 5A: машина статусов (5.2), чекпоинт состояния и условия router (5.3)."""

from django.test import SimpleTestCase

from agent_builder.domain.runtime import (
    ACTIVE_STATUSES,
    ALLOWED_TRANSITIONS,
    RUN_STATUSES,
    STATE_SCHEMA_VERSION,
    TERMINAL_STATUSES,
    ConditionError,
    InvalidTransition,
    RuntimeEngine,
    StateError,
    can_transition,
    evaluate_condition,
    is_default_condition,
    restore_state,
    state_from_json,
    state_to_json,
    transition,
)
from agent_builder.tests.runtime_helpers import graph_workflow_llm


class StatusMachineTests(SimpleTestCase):
    def test_all_eight_statuses_present(self):
        self.assertEqual(RUN_STATUSES, (
            'queued', 'running', 'paused_human', 'succeeded', 'failed',
            'cancelled', 'budget_exceeded', 'guardrail_blocked',
        ))
        self.assertEqual(len(TERMINAL_STATUSES), 5)
        self.assertEqual(ACTIVE_STATUSES, ('queued', 'running', 'paused_human'))

    def test_queued_transitions(self):
        for target in ('running', 'cancelled', 'failed'):
            self.assertTrue(can_transition('queued', target), target)
            self.assertEqual(transition('queued', target), target)
        for target in ('succeeded', 'paused_human', 'budget_exceeded', 'guardrail_blocked'):
            self.assertFalse(can_transition('queued', target), target)

    def test_running_transitions(self):
        allowed = {'paused_human', 'succeeded', 'failed', 'cancelled',
                   'budget_exceeded', 'guardrail_blocked'}
        self.assertEqual(set(ALLOWED_TRANSITIONS['running']), allowed)
        for target in allowed:
            self.assertEqual(transition('running', target), target)
        self.assertFalse(can_transition('running', 'queued'))
        self.assertFalse(can_transition('running', 'running'))

    def test_paused_human_transitions(self):
        self.assertTrue(can_transition('paused_human', 'running'))
        self.assertTrue(can_transition('paused_human', 'failed'))
        self.assertTrue(can_transition('paused_human', 'cancelled'))
        for target in ('succeeded', 'budget_exceeded', 'guardrail_blocked', 'queued'):
            self.assertFalse(can_transition('paused_human', target), target)

    def test_terminal_statuses_have_no_outgoing_transitions(self):
        for status in TERMINAL_STATUSES:
            self.assertEqual(ALLOWED_TRANSITIONS[status], frozenset(), status)
            for target in RUN_STATUSES:
                self.assertFalse(can_transition(status, target), (status, target))

    def test_resume_cancelled_is_forbidden(self):
        self.assertFalse(can_transition('cancelled', 'running'))
        with self.assertRaises(InvalidTransition) as ctx:
            transition('cancelled', 'running')
        self.assertEqual(ctx.exception.current, 'cancelled')
        self.assertEqual(ctx.exception.target, 'running')
        self.assertIn('cancelled', str(ctx.exception))

    def test_unknown_status_rejected(self):
        self.assertFalse(can_transition('unknown', 'running'))
        self.assertFalse(can_transition('running', 'unknown'))
        with self.assertRaises(InvalidTransition):
            transition('running', 'done')


class StateCheckpointTests(SimpleTestCase):
    def test_start_state_has_required_fields_and_running_status(self):
        engine = RuntimeEngine(graph_workflow_llm())
        state = engine.start({'name': 'Мир'})
        self.assertEqual(state['schema_version'], STATE_SCHEMA_VERSION)
        self.assertEqual(state['status'], 'running')
        self.assertEqual(state['mode'], 'workflow')
        self.assertEqual(state['current_node'], 'start')
        self.assertEqual(state['input'], {'name': 'Мир'})
        self.assertEqual(state['vars'], {'name': 'Мир'})
        for key in ('messages', 'handoffs', 'tool_results', 'human_decisions'):
            self.assertEqual(state[key], [])
        self.assertEqual(state['steps'], 0)
        self.assertEqual(state['output'], {})
        self.assertIsNone(state['pending_human'])
        self.assertEqual(state['budgets']['tokens'], 0)
        self.assertIsNone(state['budgets']['cost'])
        self.assertEqual(state['error_code'], '')

    def test_state_survives_json_roundtrip(self):
        engine = RuntimeEngine(graph_workflow_llm())
        state = engine.start({'name': 'Мир', 'score': 0.9, 'nested': {'a': [1, 2]}})
        restored = state_from_json(state_to_json(state))
        self.assertEqual(restored, state)
        self.assertEqual(restore_state(state), state)
        self.assertEqual(restore_state(state_to_json(state)), state)

    def test_state_from_json_rejects_bad_payloads(self):
        with self.assertRaises(StateError):
            state_from_json('not-json')
        with self.assertRaises(StateError):
            state_from_json('[1, 2]')
        with self.assertRaises(StateError):
            state_from_json('{"schema_version": 99}')
        state = RuntimeEngine(graph_workflow_llm()).start({})
        broken = dict(state)
        broken.pop('vars')
        with self.assertRaises(StateError):
            restore_state(broken)
        with self.assertRaises(StateError):
            restore_state(123)

    def test_step_does_not_mutate_input_state(self):
        engine = RuntimeEngine(graph_workflow_llm())
        state = engine.start({'name': 'Мир'})
        snapshot = state_to_json(state)
        outcome = engine.step(state)
        self.assertEqual(state_to_json(state), snapshot)
        self.assertEqual(outcome.kind, 'continue')
        self.assertEqual(outcome.state['current_node'], 'llm')

    def test_step_requires_running_status(self):
        engine = RuntimeEngine(graph_workflow_llm())
        state = engine.start({})
        state['status'] = 'cancelled'
        with self.assertRaises(InvalidTransition):
            engine.step(state)
        state['status'] = 'paused_human'
        with self.assertRaises(InvalidTransition):
            engine.step(state)


class ConditionSyntaxTests(SimpleTestCase):
    def test_comparisons_and_booleans(self):
        variables = {'score': 0.9, 'role': 'admin', 'count': 3, 'flag': True}
        self.assertTrue(evaluate_condition('score > 0.8', variables))
        self.assertFalse(evaluate_condition('score <= 0.8', variables))
        self.assertTrue(evaluate_condition('score > 0.8 and role == "admin"', variables))
        self.assertFalse(evaluate_condition('score > 0.8 and role == "user"', variables))
        self.assertTrue(evaluate_condition('count == 3 or score < 0', variables))
        self.assertTrue(evaluate_condition('not (count > 5)', variables))
        self.assertTrue(evaluate_condition('role in ["admin", "gip"]', variables))
        self.assertTrue(evaluate_condition('role not in ["contractor"]', variables))
        self.assertTrue(evaluate_condition('flag is true', variables))
        self.assertTrue(evaluate_condition('1 < count < 5', variables))

    def test_vars_and_state_vars_and_attributes(self):
        variables = {'score': 0.9, 'user': {'role': 'admin'}, 'items': [1, 2, 3]}
        self.assertTrue(evaluate_condition('vars.score > 0.8', variables))
        self.assertTrue(evaluate_condition('state.vars.score > 0.8', variables))
        self.assertTrue(evaluate_condition('user.role == "admin"', variables))
        self.assertTrue(evaluate_condition("user['role'] == 'admin'", variables))
        self.assertEqual(evaluate_condition('len(items) == 3', variables), True)
        self.assertTrue(evaluate_condition('str(score).startswith("0.9")', variables))

    def test_arithmetic_and_unknown_name(self):
        variables = {'a': 2, 'b': 3}
        self.assertTrue(evaluate_condition('a + b * 2 == 8', variables))
        self.assertTrue(evaluate_condition('b ** 2 == 9', variables))
        self.assertTrue(evaluate_condition('missing is null', variables))
        self.assertFalse(evaluate_condition('missing', variables))
        self.assertTrue(evaluate_condition('true', {}))

    def test_default_condition(self):
        self.assertTrue(is_default_condition('default'))
        self.assertTrue(is_default_condition('  DEFAULT '))
        self.assertTrue(is_default_condition(None))
        self.assertTrue(is_default_condition(''))
        self.assertFalse(is_default_condition('score > 0.8'))
        self.assertTrue(evaluate_condition('default', {}))
        self.assertTrue(evaluate_condition(None, {}))
        with self.assertRaises(ConditionError):
            is_default_condition(42)

    def test_code_execution_constructs_rejected(self):
        for expression in (
            "__import__('os').system('echo hi')",
            "open('secret')",
            "(lambda: 1)()",
            "().__class__.__bases__",
            "eval('1+1')",
            "[x for x in [1, 2]]",
            "f'{1}'",
        ):
            with self.assertRaises(ConditionError, msg=expression):
                evaluate_condition(expression, {})
        with self.assertRaises(ConditionError):
            evaluate_condition('score >', {})
        with self.assertRaises(ConditionError):
            evaluate_condition('2 ** 100000 > 0', {})
        with self.assertRaises(ConditionError):
            evaluate_condition('1 / 0 > 0', {})
        with self.assertRaises(ConditionError):
            evaluate_condition('unknown_func(1)', {})
