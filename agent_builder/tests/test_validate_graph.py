"""Шаг 3.6: доменный сервис validate_graph и сценарии specs/graph-validation."""

import inspect
import json
import os
import subprocess
import sys
from pathlib import Path

from django.test import SimpleTestCase

from agent_builder.domain import services as domain_services
from agent_builder.domain.validation import (
    DEFAULT_TOKEN_BUDGET,
    ERROR,
    ISSUE_CODES,
    WARNING,
    ValidationIssue,
    ValidationResult,
    validate_graph,
)
from agent_builder.tests.graph_helpers import (
    codes,
    edge,
    linear_graph,
    llm_node,
    make_graph,
    node,
    tool_node,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ISSUE_KEYS = {'severity', 'code', 'message', 'node_id', 'path'}


class PublicApiTests(SimpleTestCase):
    def test_public_api_reexported(self):
        for name in ('validate_graph', 'normalize_graph', 'ValidationIssue',
                     'ValidationResult', 'ISSUE_CODES', 'DEFAULT_TOKEN_BUDGET',
                     'ERROR', 'WARNING'):
            self.assertTrue(hasattr(domain_services, name), name)
        self.assertIs(domain_services.validate_graph, validate_graph)
        import agent_builder.domain as domain
        self.assertIs(domain.validate_graph, validate_graph)
        self.assertIs(domain.normalize_graph, domain_services.normalize_graph)

    def test_signature_documents_token_budget(self):
        signature = inspect.signature(validate_graph)
        parameter = signature.parameters['token_budget']
        self.assertEqual(parameter.default, DEFAULT_TOKEN_BUDGET)
        self.assertEqual(parameter.kind, inspect.Parameter.KEYWORD_ONLY)

    def test_issue_codes_severity_table(self):
        self.assertEqual(ISSUE_CODES['token_budget_exceeded'], 'warning')
        self.assertEqual(ISSUE_CODES['missing_limit'], 'warning')
        for code in ('missing_start', 'missing_end', 'unreachable_node',
                     'duplicate_edge', 'edge_unknown_node', 'invalid_edge',
                     'unbounded_cycle', 'missing_required_field', 'invalid_limit',
                     'secret_in_graph', 'missing_guardrail'):
            self.assertEqual(ISSUE_CODES[code], 'error', code)

    def test_validate_graph_is_domain_service(self):
        self.assertEqual(validate_graph.__module__, 'agent_builder.domain.validation')
        self.assertTrue(ValidationIssue.__module__.startswith('agent_builder.domain'))
        self.assertTrue(ValidationResult.__module__.startswith('agent_builder.domain'))


class BlockingSemanticsTests(SimpleTestCase):
    def test_error_blocks_run(self):
        graph = linear_graph()
        graph['nodes'][1]['data'].pop('model')
        result = validate_graph(graph)
        self.assertFalse(result.is_valid)
        self.assertTrue(result.errors)
        self.assertEqual(result.warnings, ())
        payload = result.to_dict()
        self.assertFalse(payload['is_valid'])
        self.assertEqual(payload['issues'][0]['severity'], ERROR)
        self.assertEqual(payload['issues'][0]['code'], 'missing_required_field')

    def test_only_warnings_allow_run(self):
        graph = linear_graph()
        graph['settings'] = {}
        result = validate_graph(graph)
        self.assertTrue(result.is_valid)
        self.assertEqual(result.errors, ())
        self.assertEqual(len(result.warnings), 4)
        payload = result.to_dict()
        self.assertTrue(payload['is_valid'])
        self.assertTrue(all(item['severity'] == WARNING for item in payload['issues']))
        self.assertEqual({item['code'] for item in payload['issues']}, {'missing_limit'})

    def test_warnings_plus_errors_blocks_and_lists_both(self):
        graph = linear_graph()
        graph['settings'] = {}
        graph['nodes'].append(tool_node('tool_1', dangerous=True))
        graph['edges'] = [edge('e1', 'start_1', 'llm_1'),
                          edge('e2', 'llm_1', 'tool_1'),
                          edge('e3', 'tool_1', 'end_1')]
        result = validate_graph(graph)
        self.assertFalse(result.is_valid)
        found = set(codes(result.issues))
        self.assertIn('missing_guardrail', found)
        self.assertIn('missing_limit', found)
        self.assertEqual(result.to_dict()['is_valid'], False)

    def test_budget_warning_alone_allows_run(self):
        graph = make_graph(
            [node('start_1', 'start'),
             llm_node('llm_1', max_tokens=80_000),
             llm_node('llm_2', max_tokens=80_000), node('end_1', 'end')],
            [edge('e1', 'start_1', 'llm_1'), edge('e2', 'llm_1', 'llm_2'),
             edge('e3', 'llm_2', 'end_1')],
        )
        result = validate_graph(graph)
        self.assertTrue(result.is_valid)
        self.assertEqual(codes(result.issues), ['token_budget_exceeded'])
        self.assertEqual(result.to_dict()['is_valid'], True)


class IssueSerializationTests(SimpleTestCase):
    def test_every_issue_has_common_fields(self):
        graph = linear_graph()
        graph['settings'] = {}
        graph['nodes'][1]['data'].pop('model')
        graph['nodes'][1]['data']['timeout_ms'] = -1
        result = validate_graph(graph)
        self.assertTrue(result.issues)
        for item in result.to_dict()['issues']:
            self.assertTrue(ISSUE_KEYS.issubset(item.keys()))
            self.assertIn(item['severity'], ('error', 'warning'))
            self.assertIsInstance(item['message'], str)
            self.assertIsInstance(item['path'], str)
            self.assertTrue(item['node_id'] is None or isinstance(item['node_id'], str))
            self.assertTrue(item['message'])

    def test_result_is_json_serializable(self):
        graph = linear_graph()
        graph['nodes'][1]['type'] = 'magic'
        result = validate_graph(graph)
        payload = json.loads(json.dumps(result.to_dict(), ensure_ascii=False))
        self.assertFalse(payload['is_valid'])
        self.assertEqual(payload['issues'][0]['code'], 'unknown_node_type')

    def test_result_is_immutable_tuple(self):
        result = validate_graph(linear_graph())
        self.assertIsInstance(result.issues, tuple)
        self.assertIsInstance(result, ValidationResult)
        with self.assertRaises(Exception):
            result.issues = ()


class ValidationSpecScenarioTests(SimpleTestCase):
    """Сценарии specs/graph-validation/spec.md на доменном уровне."""

    def test_unreachable_node_llm_2(self):
        graph = linear_graph()
        graph['nodes'].append(llm_node('llm_2'))
        result = validate_graph(graph)
        self.assertFalse(result.is_valid)
        issue = [i for i in result.issues if i.code == 'unreachable_node'][0]
        self.assertEqual(issue.node_id, 'llm_2')

    def test_duplicate_edge(self):
        graph = linear_graph()
        graph['edges'][1]['condition'] = 'ok'
        graph['edges'].append(edge('e_extra', 'llm_1', 'end_1', condition='ok'))
        result = validate_graph(graph)
        issue = [i for i in result.issues if i.code == 'duplicate_edge'][0]
        self.assertEqual(issue.edge_id, 'e_extra')

    def test_cycle_with_max_steps_8_is_allowed(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node('agent', max_steps=8),
             tool_node('tool_1', tool_name='search'), node('end_1', 'end')],
            [edge('e1', 'start_1', 'agent'), edge('e2', 'agent', 'tool_1'),
             edge('e3', 'tool_1', 'agent'), edge('e4', 'agent', 'end_1')],
        )
        result = validate_graph(graph)
        self.assertTrue(result.is_valid, result.to_dict())
        self.assertNotIn('unbounded_cycle', codes(result.issues))

    def test_infinite_cycle_is_unbounded(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node('agent'),
             tool_node('tool_1', tool_name='search'), node('end_1', 'end')],
            [edge('e1', 'start_1', 'agent'), edge('e2', 'agent', 'tool_1'),
             edge('e3', 'tool_1', 'agent'), edge('e4', 'agent', 'end_1')],
        )
        result = validate_graph(graph)
        issue = [i for i in result.issues if i.code == 'unbounded_cycle'][0]
        self.assertEqual(issue.nodes, ('agent', 'tool_1'))
        self.assertEqual(issue.to_dict()['nodes'], ['agent', 'tool_1'])

    def test_llm_without_prompt(self):
        graph = linear_graph()
        graph['nodes'][1]['data'].pop('prompt')
        result = validate_graph(graph)
        issue = [i for i in result.issues if i.code == 'missing_required_field'][0]
        self.assertEqual(issue.node_id, 'llm_1')
        self.assertEqual(issue.path, 'data.prompt')

    def test_router_without_conditions(self):
        graph = make_graph(
            [node('start_1', 'start'), node('router_1', 'router'),
             llm_node('llm_1'), node('end_1', 'end')],
            [edge('e1', 'start_1', 'router_1'), edge('e2', 'router_1', 'llm_1'),
             edge('e3', 'llm_1', 'end_1')],
        )
        result = validate_graph(graph)
        issues = [i for i in result.issues if i.code == 'missing_required_field']
        self.assertEqual([(i.node_id, i.path) for i in issues],
                         [('router_1', 'data.conditions')])

    def test_negative_timeout(self):
        graph = linear_graph()
        graph['nodes'][1]['data']['timeout_ms'] = -1
        result = validate_graph(graph)
        issue = [i for i in result.issues if i.code == 'invalid_limit'][0]
        self.assertEqual(issue.node_id, 'llm_1')
        self.assertEqual(issue.path, 'data.timeout_ms')

    def test_token_budget_exceeded_is_warning(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node('llm_1', max_tokens=70_000),
             llm_node('llm_2', max_tokens=70_000), node('end_1', 'end')],
            [edge('e1', 'start_1', 'llm_1'), edge('e2', 'llm_1', 'llm_2'),
             edge('e3', 'llm_2', 'end_1')],
        )
        result = validate_graph(graph)
        issue = [i for i in result.issues if i.code == 'token_budget_exceeded'][0]
        self.assertEqual(issue.severity, 'warning')
        self.assertTrue(result.is_valid)

    def test_dangerous_tool_without_guardrail(self):
        graph = make_graph(
            [node('start_1', 'start'), tool_node('tool_1', dangerous=True),
             node('end_1', 'end')],
            [edge('e1', 'start_1', 'tool_1'), edge('e2', 'tool_1', 'end_1')],
        )
        result = validate_graph(graph)
        issue = [i for i in result.issues if i.code == 'missing_guardrail'][0]
        self.assertEqual(issue.node_id, 'tool_1')

    def test_dangerous_tool_after_guardrail_is_allowed(self):
        graph = make_graph(
            [node('start_1', 'start'),
             node('guardrail_1', 'guardrail', rule='input_filter'),
             tool_node('tool_1', dangerous=True), node('end_1', 'end')],
            [edge('e1', 'start_1', 'guardrail_1'), edge('e2', 'guardrail_1', 'tool_1'),
             edge('e3', 'tool_1', 'end_1')],
        )
        result = validate_graph(graph)
        self.assertTrue(result.is_valid, result.to_dict())
        self.assertNotIn('missing_guardrail', codes(result.issues))

    def test_secret_api_key_in_tool_data(self):
        graph = linear_graph()
        graph['nodes'].insert(2, tool_node('tool_1', api_key='raw-secret-value'))
        graph['edges'] = [edge('e1', 'start_1', 'llm_1'),
                          edge('e2', 'llm_1', 'tool_1'),
                          edge('e3', 'tool_1', 'end_1')]
        result = validate_graph(graph)
        issue = [i for i in result.issues if i.code == 'secret_in_graph'][0]
        self.assertEqual(issue.node_id, 'tool_1')
        self.assertEqual(issue.path, 'data.api_key')


class DeterminismAndIsolationTests(SimpleTestCase):
    def test_repeated_calls_return_equal_results(self):
        graph = linear_graph()
        graph['settings'] = {}
        graph['nodes'][1]['data']['timeout_ms'] = -1
        graph['nodes'].append(tool_node('tool_1', dangerous=True))
        graph['edges'] = [edge('e1', 'start_1', 'llm_1'),
                          edge('e2', 'llm_1', 'tool_1'),
                          edge('e3', 'tool_1', 'end_1')]
        first = validate_graph(graph).to_dict()
        second = validate_graph(graph).to_dict()
        self.assertEqual(first, second)

    def test_domain_validates_without_django_settings(self):
        code = (
            'import json\n'
            'from agent_builder.domain.services import validate_graph\n'
            'graph = {"schema_version": 1, "nodes": [], "edges": [], "settings": {}}\n'
            'result = validate_graph(graph)\n'
            'print(json.dumps(result.to_dict()))\n'
        )
        env = {key: value for key, value in os.environ.items()
               if key != 'DJANGO_SETTINGS_MODULE'}
        completed = subprocess.run(
            [sys.executable, '-c', code], cwd=str(PROJECT_ROOT), env=env,
            capture_output=True, text=True, encoding='utf-8', timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertFalse(payload['is_valid'])
        found = {item['code'] for item in payload['issues']}
        self.assertEqual(found, {'missing_start', 'missing_end', 'missing_limit'})

    def test_normalize_then_validate_has_no_errors(self):
        from agent_builder.domain.graph_schema import normalize_graph
        graph = linear_graph()
        graph['settings'] = {}
        result = validate_graph(normalize_graph(graph))
        self.assertTrue(result.is_valid)
        self.assertEqual(result.issues, ())
