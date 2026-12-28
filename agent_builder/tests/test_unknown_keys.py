"""Тесты unknown_key, секретов в settings и проекции известных ключей."""

import copy

from django.test import SimpleTestCase

from agent_builder.domain.graph_schema import (
    NODE_DATA_KEYS,
    normalize_graph,
    parse_graph,
    project_known_graph,
)
from agent_builder.domain.validation import validate_graph
from agent_builder.services.templates import (
    institute_position_code_for_document,
    institute_templates,
)
from agent_builder.tests.graph_helpers import (
    codes,
    edge,
    linear_graph,
    make_graph,
    node,
)


class UnknownKeyValidationTests(SimpleTestCase):
    def _unknown(self, result):
        return [item for item in result.issues if item.code == 'unknown_key']

    def test_unknown_settings_key_warning_with_suggestion(self):
        graph = linear_graph()
        graph['settings']['max_stepz'] = 10
        result = validate_graph(graph)
        issues = self._unknown(result)
        self.assertEqual(len(issues), 1)
        issue = issues[0]
        self.assertEqual(issue.severity, 'warning')
        self.assertEqual(issue.path, 'settings.max_stepz')
        self.assertEqual(issue.suggestion, 'max_steps')
        self.assertIn('max_steps', issue.message)
        self.assertIn('settings.max_stepz', issue.message)
        self.assertTrue(result.is_valid)

    def test_unknown_data_key_with_node_id(self):
        graph = linear_graph()
        graph['nodes'][1]['data']['temprature'] = 0.5
        result = validate_graph(graph)
        issues = self._unknown(result)
        self.assertEqual(len(issues), 1)
        issue = issues[0]
        self.assertEqual(issue.node_id, 'llm_1')
        self.assertEqual(issue.path, 'data.temprature')
        self.assertEqual(issue.suggestion, 'temperature')
        self.assertIn('temperature', issue.message)

    def test_exactly_one_unknown_key_per_key(self):
        graph = linear_graph()
        graph['settings']['max_stepz'] = 10
        result = validate_graph(graph)
        self.assertEqual(codes(result.issues).count('unknown_key'), 1)

    def test_unknown_key_warning_does_not_block_run(self):
        graph = linear_graph()
        graph['settings']['max_stepz'] = 10
        result = validate_graph(graph)
        self.assertTrue(result.is_valid)
        self.assertEqual(result.errors, ())
        self.assertTrue(any(
            item.code == 'unknown_key' for item in result.warnings
        ))

    def test_all_known_node_types_have_no_false_warnings(self):
        nodes = [
            node('start_1', 'start', max_steps=20, stop_rule='done'),
            node(
                'llm_1', 'llm', model='gigachat', prompt='p',
                system_prompt='sys', output_schema={'type': 'object'},
                tools=[], temperature=0.2, handoffs=[],
            ),
            node(
                'tool_1', 'tool', tool_name='calculator',
                input_schema={'type': 'object'}, dangerous=False,
                requires_approval=False, idempotent=False,
                config={}, arguments={},
            ),
            node('router_1', 'router', conditions=['true'], default_edge='e4'),
            node('memory_1', 'memory', key='facts', operation='read'),
            node(
                'guard_1', 'guardrail', rule='injection_defense',
                stage='input', action='block', max_length=100,
                forbidden_patterns=['x'], allowed_tools=['calculator'],
                injection_defense=True,
            ),
            node(
                'hitl_1', 'human-in-the-loop', message='ok',
                approval_timeout_ms=1000, options=['a', 'b'],
            ),
            node('end_1', 'end', max_tokens=1000, stop_rule=['x']),
        ]
        edges = [
            edge('e1', 'start_1', 'llm_1'),
            edge('e2', 'llm_1', 'tool_1'),
            edge('e3', 'tool_1', 'router_1'),
            edge('e4', 'router_1', 'memory_1', condition='true'),
            edge('e5', 'memory_1', 'guard_1'),
            edge('e6', 'guard_1', 'hitl_1'),
            edge('e7', 'hitl_1', 'end_1'),
        ]
        result = validate_graph(make_graph(nodes, edges))
        self.assertEqual(self._unknown(result), [])
        # общие ключи (лимиты + stop_rule) допустимы у start/end
        self.assertIn('max_steps', NODE_DATA_KEYS['start'])
        self.assertIn('stop_rule', NODE_DATA_KEYS['end'])


class UnknownSettingsPreservedTests(SimpleTestCase):
    def test_parse_graph_preserves_unknown_settings(self):
        graph = linear_graph()
        graph['settings']['custom'] = {'a': 1}
        parsed = parse_graph(graph)
        self.assertEqual(parsed['settings']['custom'], {'a': 1})

    def test_normalize_graph_preserves_unknown_settings(self):
        graph = linear_graph()
        graph['settings']['custom'] = {'a': 1}
        normalized = normalize_graph(graph)
        self.assertEqual(normalized['settings']['custom'], {'a': 1})
        self.assertEqual(normalized['settings']['max_steps'], 20)

    def test_project_known_graph_drops_extensions_without_mutation(self):
        graph = linear_graph()
        graph['settings']['custom'] = {'a': 1}
        graph['nodes'][1]['data']['custom_field'] = 1
        normalized = normalize_graph(graph)
        projected = project_known_graph(normalized)
        self.assertNotIn('custom', projected['settings'])
        self.assertNotIn('custom_field', projected['nodes'][1]['data'])
        # исходный документ не мутирован
        self.assertIn('custom', normalized['settings'])


class SecretsInSettingsTests(SimpleTestCase):
    def _secret_issues(self, result):
        return [
            item for item in result.issues if item.code == 'secret_in_graph'
        ]

    def test_settings_secret_error(self):
        graph = linear_graph()
        graph['settings']['api_key'] = 'sk-test-123456789'
        result = validate_graph(graph)
        issues = self._secret_issues(result)
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].path, 'settings.api_key')
        self.assertIsNone(issues[0].node_id)
        self.assertFalse(result.is_valid)

    def test_settings_env_reference_allowed(self):
        graph = linear_graph()
        graph['settings']['api_key'] = 'env:OPENAI_API_KEY'
        result = validate_graph(graph)
        self.assertEqual(self._secret_issues(result), [])

    def test_settings_var_reference_allowed(self):
        for value in ('${VAR}', '$VAR', ''):
            graph = linear_graph()
            graph['settings']['api_key'] = value
            result = validate_graph(graph)
            self.assertEqual(self._secret_issues(result), [], repr(value))


class TemplateProjectionTests(SimpleTestCase):
    def test_template_recognized_with_unknown_extensions(self):
        templates = institute_templates()
        self.assertTrue(templates)
        template = templates[0]
        document = copy.deepcopy(template['graph_json'])
        document.setdefault('settings', {})['custom_flag'] = True
        document['nodes'][0].setdefault('data', {})['custom_field'] = 1
        self.assertEqual(
            institute_position_code_for_document(document),
            (template.get('metadata') or {}).get('position_code'),
        )
