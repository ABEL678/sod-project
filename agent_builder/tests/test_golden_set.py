"""Golden set доменного рантайма (волна 9, шаг 9.1).

Сценарии — данные ``golden_scenarios.json`` (15 сценариев, 19 исполняемых
вариантов): вход, fake-LLM/fake-инструменты, ожидаемая последовательность
вызовов инструментов и итог. Раннер — ``golden_runner.py``; тесты проверяют
состав набора, отсутствие расхождений у эталонных ожиданий, детерминизм и
negative self-check: подмена ожидаемого вызова инструмента (или итогового
статуса) обязана дать mismatch, а не «тихий» успех.
"""

import copy

from django.test import SimpleTestCase

from agent_builder.domain.validation import validate_graph
from agent_builder.tests.golden_runner import (
    GoldenScenarioError,
    failures,
    load_scenarios,
    run_golden_set,
    run_scenario,
)

#: Обязательные темы набора (по одной-три сцены на тему; всего 15 сценариев).
REQUIRED_SCENARIOS = (
    'workflow_linear_llm',            # линейный workflow
    'workflow_router_branching',      # router: условие и default
    'agent_tool_then_finish',         # agent: инструмент → finish
    'agent_max_steps_exhausted',      # исчерпание max_steps → budget_exceeded
    'multiagent_handoff_valid',       # допустимый handoff
    'multiagent_handoff_invalid',     # необъявленный порт → invalid_handoff
    'guardrail_injection_blocked',    # инъекция во входе → guardrail_blocked
    'guardrail_tool_output_blocked',  # запрещённый вывод инструмента
    'hitl_decisions',                 # approve / reject / edit
    'retry_idempotent_tool',          # ретрай идемпотентного инструмента
    'non_idempotent_tool_no_retry',   # отсутствие повтора неидемпотентного
    'budget_timeout',                 # timeout_ms
    'budget_max_tokens',              # max_tokens
    'budget_max_cost',                # max_cost
    'agent_tool_error_continue',      # tool_error → продолжение
)


def _scenario(scenarios, scenario_id):
    return next(item for item in scenarios if item['id'] == scenario_id)


class GoldenSetDataTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.scenarios = load_scenarios()

    def test_scenarios_count_is_between_ten_and_fifteen(self):
        self.assertGreaterEqual(len(self.scenarios), 10)
        self.assertLessEqual(len(self.scenarios), 15)

    def test_scenario_ids_are_unique_and_required_themes_present(self):
        ids = [scenario['id'] for scenario in self.scenarios]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(set(ids), set(REQUIRED_SCENARIOS))

    def test_every_case_declares_expected_status_and_tool_calls(self):
        for scenario in self.scenarios:
            self.assertTrue(scenario.get('title'))
            self.assertTrue(scenario.get('cases'), scenario['id'])
            for case in scenario['cases']:
                expected = case.get('expected') or {}
                self.assertIn('status', expected, scenario['id'])
                self.assertIn('tool_calls', expected, scenario['id'])

    def test_all_scenario_graphs_are_valid_for_domain_validator(self):
        for scenario in self.scenarios:
            result = validate_graph(scenario['graph'])
            self.assertTrue(
                result.is_valid,
                msg=f'{scenario["id"]}: {[i.to_dict() for i in result.errors]}',
            )

    def test_hitl_scenario_covers_approve_reject_edit(self):
        scenario = _scenario(self.scenarios, 'hitl_decisions')
        decisions = [
            case['decisions'][0]['decision'] for case in scenario['cases']
        ]
        self.assertEqual(decisions, ['approve', 'reject', 'edit'])


class GoldenSetRunnerTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.scenarios = load_scenarios()

    def test_all_scenarios_match_expected_trajectory_and_outcome(self):
        results = run_golden_set(self.scenarios)
        self.assertEqual(failures(results), [])
        self.assertEqual(len(results), len(self.scenarios))
        for item in results:
            self.assertTrue(item['passed'], item['scenario'])
            self.assertTrue(item['cases'])

    def test_every_expected_tool_sequence_is_checked(self):
        # Сценарии с инструментами действительно доходят до fake-инструментов.
        actual = {
            item['scenario']: item['cases'][0]['actual']['tool_calls']
            for item in run_golden_set(self.scenarios)
        }
        self.assertEqual(actual['agent_tool_then_finish'], ['calculator'])
        self.assertEqual(
            actual['retry_idempotent_tool'], ['calculator', 'calculator'],
        )
        self.assertEqual(actual['non_idempotent_tool_no_retry'], ['calculator'])

    def test_run_is_deterministic(self):
        first = run_golden_set(self.scenarios)
        second = run_golden_set(self.scenarios)
        self.assertEqual(first, second)

    def test_negative_substituted_expected_tool_call_is_mismatch(self):
        scenario = copy.deepcopy(
            _scenario(self.scenarios, 'agent_tool_then_finish'),
        )
        expected = scenario['cases'][0]['expected']
        self.assertEqual(expected['tool_calls'], ['calculator'])
        expected['tool_calls'] = ['search_documents']
        result = run_scenario(scenario)
        self.assertFalse(result['passed'])
        mismatches = result['cases'][0]['mismatches']
        self.assertEqual([item['field'] for item in mismatches], ['tool_calls'])
        self.assertEqual(mismatches[0]['expected'], ['search_documents'])
        self.assertEqual(mismatches[0]['actual'], ['calculator'])

    def test_negative_substituted_expected_status_is_mismatch(self):
        scenario = copy.deepcopy(
            _scenario(self.scenarios, 'workflow_linear_llm'),
        )
        scenario['cases'][0]['expected']['status'] = 'failed'
        result = run_scenario(scenario)
        self.assertFalse(result['passed'])
        mismatches = result['cases'][0]['mismatches']
        self.assertEqual([item['field'] for item in mismatches], ['status'])
        self.assertEqual(mismatches[0]['actual'], 'succeeded')

    def test_negative_missing_expected_tool_call_is_mismatch(self):
        scenario = copy.deepcopy(
            _scenario(self.scenarios, 'agent_tool_then_finish'),
        )
        scenario['cases'][0]['expected']['tool_calls'] = []
        result = run_scenario(scenario)
        self.assertFalse(result['passed'])
        self.assertEqual(
            result['cases'][0]['mismatches'][0]['field'], 'tool_calls',
        )

    def test_negative_unexpected_extra_tool_call_is_mismatch(self):
        scenario = copy.deepcopy(
            _scenario(self.scenarios, 'workflow_router_branching'),
        )
        scenario['cases'][0]['expected']['tool_calls'] = ['calculator']
        result = run_scenario(scenario)
        self.assertFalse(result['passed'])
        self.assertEqual(
            result['cases'][0]['mismatches'][0]['field'], 'tool_calls',
        )

    def test_unknown_expected_key_is_rejected(self):
        scenario = copy.deepcopy(
            _scenario(self.scenarios, 'workflow_linear_llm'),
        )
        scenario['cases'][0]['expected']['tool_call'] = ['calculator']
        with self.assertRaises(GoldenScenarioError):
            run_scenario(scenario)
