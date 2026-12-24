"""Шаг 3.5: обязательные поля, лимиты, бюджеты, секреты, ограждения."""

import json

from django.test import SimpleTestCase

from agent_builder.domain.graph_schema import normalize_graph
from agent_builder.domain.validation import (
    DEFAULT_TOKEN_BUDGET,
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
    valid_settings,
)


def _path_graph(middle_node, *, tool_extra=None):
    """start → middle_node → tool → end."""
    tool = tool_node(**(tool_extra or {}))
    return make_graph(
        [node('start_1', 'start'), middle_node, tool, node('end_1', 'end')],
        [
            edge('e1', 'start_1', middle_node['id']),
            edge('e2', middle_node['id'], 'tool_1'),
            edge('e3', 'tool_1', 'end_1'),
        ],
    )


class RequiredFieldsLlmTests(SimpleTestCase):
    def test_llm_without_model_is_error(self):
        graph = linear_graph()
        graph['nodes'][1]['data'].pop('model')
        result = validate_graph(graph)
        issues = [i for i in result.issues if i.code == 'missing_required_field']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].node_id, 'llm_1')
        self.assertEqual(issues[0].path, 'data.model')
        self.assertEqual(issues[0].severity, 'error')
        self.assertFalse(result.is_valid)

    def test_llm_empty_or_blank_model_is_error(self):
        for value in ('', '   ', None):
            graph = linear_graph()
            graph['nodes'][1]['data']['model'] = value
            result = validate_graph(graph)
            self.assertIn('missing_required_field', codes(result.issues), repr(value))
            self.assertIn('data.model', [i.path for i in result.errors])

    def test_llm_without_prompt(self):
        graph = linear_graph()
        graph['nodes'][1]['data'].pop('prompt')
        result = validate_graph(graph)
        issues = [i for i in result.issues if i.code == 'missing_required_field']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].node_id, 'llm_1')
        self.assertEqual(issues[0].path, 'data.prompt')

    def test_llm_without_both_fields_gives_two_issues_in_order(self):
        graph = linear_graph()
        graph['nodes'][1]['data'] = {}
        result = validate_graph(graph)
        self.assertEqual(
            [i.path for i in result.issues if i.code == 'missing_required_field'],
            ['data.model', 'data.prompt'],
        )

    def test_llm_with_model_and_prompt_is_valid(self):
        result = validate_graph(linear_graph())
        self.assertTrue(result.is_valid)

    def test_agent_mode_llm_requires_tools_list(self):
        graph = linear_graph()
        graph['mode'] = 'agent'
        result = validate_graph(graph)
        issues = [i for i in result.issues
                  if i.code == 'missing_required_field' and i.path == 'data.tools']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].node_id, 'llm_1')

    def test_agent_mode_llm_with_tools_list_is_valid(self):
        graph = linear_graph()
        graph['mode'] = 'agent'
        graph['nodes'][1]['data']['tools'] = ['search']
        result = validate_graph(graph)
        self.assertTrue(result.is_valid)

    def test_agent_mode_llm_missing_max_steps_is_warning_with_default(self):
        graph = linear_graph()
        graph['mode'] = 'agent'
        graph['nodes'][1]['data']['tools'] = []
        graph['settings'].pop('max_steps')
        result = validate_graph(graph)
        self.assertTrue(result.is_valid)
        issues = [i for i in result.issues
                  if i.code == 'missing_limit' and i.node_id == 'llm_1']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].severity, 'warning')
        self.assertEqual(issues[0].path, 'data.max_steps')
        self.assertIn('20', issues[0].message)

    def test_agent_mode_llm_with_node_max_steps_has_no_node_warning(self):
        graph = linear_graph()
        graph['mode'] = 'agent'
        graph['nodes'][1]['data']['tools'] = []
        graph['nodes'][1]['data']['max_steps'] = 8
        graph['settings'].pop('max_steps')
        result = validate_graph(graph)
        self.assertEqual(
            [i for i in result.issues if i.node_id == 'llm_1' and i.code == 'missing_limit'],
            [],
        )

    def test_multi_agent_llm_requires_handoffs(self):
        graph = linear_graph()
        graph['mode'] = 'multi-agent'
        result = validate_graph(graph)
        issues = [i for i in result.issues
                  if i.code == 'missing_required_field' and i.path == 'data.handoffs']
        self.assertEqual(len(issues), 1)

    def test_multi_agent_handoffs_declared_is_valid(self):
        graph = make_graph(
            [node('start_1', 'start'),
             llm_node('llm_1', handoffs=['writer', {'target': 'writer', 'port': 'handoff'}]),
             llm_node('writer', handoffs=[]), node('end_1', 'end')],
            [edge('e1', 'start_1', 'llm_1'), edge('e2', 'llm_1', 'end_1'),
             edge('e3', 'llm_1', 'writer'), edge('e4', 'writer', 'end_1')],
            mode='multi-agent',
        )
        result = validate_graph(graph)
        self.assertTrue(result.is_valid, result.to_dict())

    def test_multi_agent_handoff_unknown_target_is_invalid(self):
        graph = linear_graph()
        graph['mode'] = 'multi-agent'
        graph['nodes'][1]['data']['handoffs'] = ['ghost']
        result = validate_graph(graph)
        issues = [i for i in result.issues if i.code == 'invalid_handoff']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].node_id, 'llm_1')
        self.assertIn('ghost', issues[0].message)

    def test_multi_agent_malformed_handoff_is_invalid(self):
        graph = linear_graph()
        graph['mode'] = 'multi-agent'
        graph['nodes'][1]['data']['handoffs'] = [42]
        result = validate_graph(graph)
        self.assertIn('invalid_handoff', codes(result.issues))

    def test_llm_invalid_output_schema_type(self):
        graph = linear_graph()
        graph['nodes'][1]['data']['output_schema'] = 'not-a-schema'
        result = validate_graph(graph)
        issues = [i for i in result.issues if i.code == 'invalid_field']
        self.assertEqual([i.path for i in issues], ['data.output_schema'])


class RequiredFieldsOtherTypesTests(SimpleTestCase):
    def test_tool_requires_tool_name_and_input_schema(self):
        graph = linear_graph()
        graph['nodes'].insert(2, node('tool_1', 'tool'))
        graph['edges'] = [edge('e1', 'start_1', 'llm_1'),
                          edge('e2', 'llm_1', 'tool_1'),
                          edge('e3', 'tool_1', 'end_1')]
        result = validate_graph(graph)
        issues = [i for i in result.issues if i.code == 'missing_required_field']
        self.assertEqual([(i.node_id, i.path) for i in issues], [
            ('tool_1', 'data.tool_name'), ('tool_1', 'data.input_schema'),
        ])

    def test_tool_input_schema_must_be_object(self):
        graph = linear_graph()
        graph['nodes'].insert(2, tool_node('tool_1', input_schema=['x']))
        graph['edges'] = [edge('e1', 'start_1', 'llm_1'),
                          edge('e2', 'llm_1', 'tool_1'),
                          edge('e3', 'tool_1', 'end_1')]
        result = validate_graph(graph)
        self.assertIn('data.input_schema', [i.path for i in result.errors])

    def test_tool_flags_must_be_boolean(self):
        graph = linear_graph()
        graph['nodes'].insert(2, tool_node('tool_1', dangerous='yes'))
        graph['edges'] = [edge('e1', 'start_1', 'llm_1'),
                          edge('e2', 'llm_1', 'tool_1'),
                          edge('e3', 'tool_1', 'end_1')]
        result = validate_graph(graph)
        issues = [i for i in result.issues if i.code == 'invalid_field']
        self.assertEqual([i.path for i in issues], ['data.dangerous'])

    def test_router_without_any_condition(self):
        router = node('router_1', 'router')
        graph = make_graph(
            [node('start_1', 'start'), router, llm_node('llm_1'), node('end_1', 'end')],
            [edge('e1', 'start_1', 'router_1'), edge('e2', 'router_1', 'llm_1'),
             edge('e3', 'llm_1', 'end_1')],
        )
        result = validate_graph(graph)
        issues = [i for i in result.issues if i.code == 'missing_required_field']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].node_id, 'router_1')
        self.assertEqual(issues[0].path, 'data.conditions')
        self.assertFalse(result.is_valid)

    def test_router_with_condition_on_outgoing_edge_is_valid(self):
        router = node('router_1', 'router')
        graph = make_graph(
            [node('start_1', 'start'), router, llm_node('llm_1'), node('end_1', 'end')],
            [edge('e1', 'start_1', 'router_1'),
             edge('e2', 'router_1', 'llm_1', condition='score > 0.8'),
             edge('e3', 'llm_1', 'end_1')],
        )
        self.assertTrue(validate_graph(graph).is_valid)

    def test_router_with_conditions_in_data_is_valid(self):
        router = node('router_1', 'router', conditions=['score > 0.8', 'default'])
        graph = make_graph(
            [node('start_1', 'start'), router, llm_node('llm_1'), node('end_1', 'end')],
            [edge('e1', 'start_1', 'router_1'), edge('e2', 'router_1', 'llm_1'),
             edge('e3', 'llm_1', 'end_1')],
        )
        self.assertTrue(validate_graph(graph).is_valid)

    def test_router_empty_conditions_data_and_no_edge_condition(self):
        router = node('router_1', 'router', conditions=[])
        graph = make_graph(
            [node('start_1', 'start'), router, llm_node('llm_1'), node('end_1', 'end')],
            [edge('e1', 'start_1', 'router_1'), edge('e2', 'router_1', 'llm_1'),
             edge('e3', 'llm_1', 'end_1')],
        )
        result = validate_graph(graph)
        self.assertIn('missing_required_field', codes(result.issues))

    def test_guardrail_requires_rule(self):
        graph = _path_graph(node('guardrail_1', 'guardrail'))
        result = validate_graph(graph)
        issues = [i for i in result.issues if i.code == 'missing_required_field']
        self.assertEqual([(i.node_id, i.path) for i in issues],
                         [('guardrail_1', 'data.rule')])

    def test_guardrail_with_rule_or_rules_is_valid(self):
        for data in ({'rule': 'injection_defense'}, {'rules': ['regex:bad', 'len<=4000']}):
            graph = _path_graph(node('guardrail_1', 'guardrail', **data))
            self.assertTrue(validate_graph(graph).is_valid, data)

    def test_guardrail_empty_rules_list_is_missing_rule(self):
        graph = _path_graph(node('guardrail_1', 'guardrail', rules=[]))
        result = validate_graph(graph)
        self.assertIn('missing_required_field', codes(result.issues))

    def test_guardrail_invalid_stage_and_action(self):
        graph = _path_graph(node('guardrail_1', 'guardrail', rule='x',
                                 stage='sideways', action='explode'))
        result = validate_graph(graph)
        paths = [i.path for i in result.issues if i.code == 'invalid_field']
        self.assertEqual(paths, ['data.stage', 'data.action'])

    def test_memory_requires_key(self):
        graph = _path_graph(node('memory_1', 'memory'))
        result = validate_graph(graph)
        issues = [i for i in result.issues if i.code == 'missing_required_field']
        self.assertEqual([(i.node_id, i.path) for i in issues],
                         [('memory_1', 'data.key')])

    def test_memory_with_key_and_valid_operation(self):
        graph = _path_graph(node('memory_1', 'memory', key='chat_ctx', operation='write'))
        self.assertTrue(validate_graph(graph).is_valid)

    def test_memory_invalid_operation(self):
        graph = _path_graph(node('memory_1', 'memory', key='chat_ctx', operation='drop'))
        result = validate_graph(graph)
        self.assertIn('data.operation', [i.path for i in result.errors])

    def test_human_in_the_loop_requires_message(self):
        graph = _path_graph(node('hitl_1', 'human-in-the-loop'))
        result = validate_graph(graph)
        issues = [i for i in result.issues if i.code == 'missing_required_field']
        self.assertEqual([(i.node_id, i.path) for i in issues],
                         [('hitl_1', 'data.message')])

    def test_human_in_the_loop_with_message_is_valid(self):
        graph = _path_graph(node('hitl_1', 'human-in-the-loop', message='Одобрить?'))
        self.assertTrue(validate_graph(graph).is_valid)


class InvalidLimitTests(SimpleTestCase):
    def test_negative_timeout_on_node(self):
        graph = linear_graph()
        graph['nodes'][1]['data']['timeout_ms'] = -1
        result = validate_graph(graph)
        issues = [i for i in result.issues if i.code == 'invalid_limit']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].node_id, 'llm_1')
        self.assertEqual(issues[0].path, 'data.timeout_ms')
        self.assertEqual(issues[0].severity, 'error')
        self.assertFalse(result.is_valid)

    def test_zero_or_negative_or_non_numeric_limits_on_node(self):
        cases = [('max_tokens', 0), ('max_steps', -2), ('retries', 0),
                 ('retries', -1), ('timeout_ms', 'abc'), ('max_tokens', True),
                 ('max_tokens', 'много')]
        for key, value in cases:
            graph = linear_graph()
            graph['nodes'][1]['data'][key] = value
            result = validate_graph(graph)
            issues = [i for i in result.issues if i.code == 'invalid_limit']
            self.assertEqual([(i.node_id, i.path) for i in issues],
                             [('llm_1', f'data.{key}')], f'{key}={value!r}')

    def test_numeric_string_and_integral_float_are_valid_limits(self):
        graph = linear_graph()
        graph['nodes'][1]['data']['timeout_ms'] = '30000'
        graph['nodes'][1]['data']['max_tokens'] = 5000.0
        result = validate_graph(graph)
        self.assertNotIn('invalid_limit', codes(result.issues))
        self.assertTrue(result.is_valid)

    def test_invalid_limits_in_graph_settings(self):
        cases = [('max_tokens', -5), ('timeout_ms', 'slow'), ('max_steps', 0),
                 ('retries', 0), ('max_handoffs', -1), ('max_cost', 0),
                 ('max_cost', 'x')]
        for key, value in cases:
            graph = linear_graph()
            graph['settings'][key] = value
            result = validate_graph(graph)
            issues = [i for i in result.issues if i.code == 'invalid_limit']
            self.assertEqual([i.path for i in issues], [f'settings.{key}'], f'{key}={value!r}')

    def test_settings_numeric_strings_are_valid(self):
        graph = linear_graph()
        graph['settings'].update({'max_steps': '10', 'max_tokens': '20000',
                                  'timeout_ms': '30000', 'retries': '2'})
        result = validate_graph(graph)
        self.assertNotIn('invalid_limit', codes(result.issues))
        self.assertTrue(result.is_valid)

    def test_approval_timeout_ms_must_be_positive(self):
        graph = _path_graph(node('hitl_1', 'human-in-the-loop', message='ok',
                                 approval_timeout_ms=-10))
        result = validate_graph(graph)
        self.assertIn(('hitl_1', 'data.approval_timeout_ms'),
                      [(i.node_id, i.path) for i in result.issues if i.code == 'invalid_limit'])

    def test_invalid_stop_rule_type(self):
        graph = linear_graph()
        graph['settings']['stop_rule'] = '   '
        result = validate_graph(graph)
        self.assertIn(('invalid_field', 'settings.stop_rule'),
                      [(i.code, i.path) for i in result.issues])


class MissingLimitWarningTests(SimpleTestCase):
    def test_missing_graph_limits_are_warnings_not_errors(self):
        graph = linear_graph()
        graph['settings'] = {}
        result = validate_graph(graph)
        self.assertTrue(result.is_valid)
        self.assertEqual(result.errors, ())
        self.assertEqual(
            [(i.severity, i.code, i.path) for i in result.issues],
            [('warning', 'missing_limit', f'settings.{key}') for key in
             ('max_steps', 'max_tokens', 'timeout_ms', 'retries')],
        )

    def test_present_limits_produce_no_warnings(self):
        self.assertEqual(validate_graph(linear_graph()).issues, ())

    def test_validation_of_raw_graph_sees_missing_limit_before_normalize(self):
        graph = linear_graph()
        graph['settings'] = {}
        raw_result = validate_graph(graph)
        self.assertEqual(codes(raw_result.warnings), ['missing_limit'] * 4)
        normalized = normalize_graph(graph)
        self.assertEqual(normalized['settings']['max_tokens'], 100_000)
        self.assertEqual(normalized['settings']['retries'], 1)
        self.assertEqual(normalized['nodes'][0]['data']['max_tokens'], 100_000)
        # нормализация не мутирует исходный граф — предупреждение не «съедено»
        self.assertEqual(graph['settings'], {})
        self.assertEqual(codes(validate_graph(graph).warnings), ['missing_limit'] * 4)
        self.assertEqual(validate_graph(normalized).issues, ())


class TokenBudgetTests(SimpleTestCase):
    def _graph_with_tokens(self, *tokens, settings=None):
        nodes = [node('start_1', 'start')]
        edges = []
        previous = 'start_1'
        for index, tokens_value in enumerate(tokens):
            data = {'model': 'gigachat', 'prompt': 'p'}
            if tokens_value is not None:
                data['max_tokens'] = tokens_value
            nodes.append(llm_node(f'llm_{index + 1}', **data))
            edges.append(edge(f'e{index}', previous, f'llm_{index + 1}'))
            previous = f'llm_{index + 1}'
        nodes.append(node('end_1', 'end'))
        edges.append(edge('e_end', previous, 'end_1'))
        return make_graph(nodes, edges, settings=settings)

    def test_sum_over_default_budget_is_warning(self):
        graph = self._graph_with_tokens(60_000, 60_000)
        result = validate_graph(graph)
        self.assertTrue(result.is_valid)
        self.assertEqual(result.errors, ())
        issues = [i for i in result.issues if i.code == 'token_budget_exceeded']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].severity, 'warning')
        self.assertIsNone(issues[0].node_id)
        self.assertEqual(issues[0].path, 'nodes')
        self.assertIn('120000', issues[0].message)
        self.assertIn(str(DEFAULT_TOKEN_BUDGET), issues[0].message)

    def test_sum_within_budget_no_warning(self):
        graph = self._graph_with_tokens(40_000, 60_000)
        result = validate_graph(graph)
        self.assertEqual(result.issues, ())

    def test_custom_token_budget_parameter(self):
        self.assertEqual(
            validate_graph(self._graph_with_tokens(60_000, 60_000), token_budget=200_000).issues, (),
        )
        strict = validate_graph(self._graph_with_tokens(300, 300), token_budget=500)
        self.assertEqual(codes(strict.warnings), ['token_budget_exceeded'])
        self.assertTrue(strict.is_valid)

    def test_nodes_without_explicit_max_tokens_do_not_count(self):
        graph = self._graph_with_tokens(None, None, None, None)
        result = validate_graph(graph)
        self.assertEqual(result.issues, ())

    def test_budget_warning_does_not_block(self):
        result = validate_graph(self._graph_with_tokens(70_000, 70_000))
        self.assertTrue(result.is_valid)
        self.assertTrue(result.to_dict()['is_valid'])
        self.assertEqual(result.to_dict()['issues'][0]['code'], 'token_budget_exceeded')

    def test_invalid_token_budget_argument_rejected(self):
        with self.assertRaises(ValueError):
            validate_graph(linear_graph(), token_budget=0)
        with self.assertRaises(ValueError):
            validate_graph(linear_graph(), token_budget='100')


class SecretInGraphTests(SimpleTestCase):
    def test_api_key_field_in_tool_data(self):
        graph = linear_graph()
        graph['nodes'].insert(2, tool_node('tool_1', config={'api_key': 'super-secret-value'}))
        graph['edges'] = [edge('e1', 'start_1', 'llm_1'),
                          edge('e2', 'llm_1', 'tool_1'),
                          edge('e3', 'tool_1', 'end_1')]
        result = validate_graph(graph)
        issues = [i for i in result.issues if i.code == 'secret_in_graph']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].severity, 'error')
        self.assertEqual(issues[0].node_id, 'tool_1')
        self.assertEqual(issues[0].path, 'data.config.api_key')
        self.assertNotIn('super-secret-value', issues[0].message)
        self.assertNotIn('super-secret-value', json.dumps(result.to_dict()))
        self.assertFalse(result.is_valid)

    def test_secret_like_keys(self):
        for key in ('api_key', 'apiKey', 'token', 'access_token', 'password',
                    'client_secret', 'private_key', 'Authorization', 'secret'):
            graph = linear_graph()
            graph['nodes'][1]['data'][key] = 'value-123'
            result = validate_graph(graph)
            self.assertIn('secret_in_graph', codes(result.issues), key)
            self.assertIn(f'data.{key}',
                          [i.path for i in result.issues if i.code == 'secret_in_graph'])

    def test_limits_keys_are_not_secret_like(self):
        graph = linear_graph()
        graph['nodes'][1]['data'].update({'max_tokens': 500, 'max_steps': 3,
                                          'stop_rule': 'done', 'tools': ['search']})
        result = validate_graph(graph)
        self.assertNotIn('secret_in_graph', codes(result.issues))

    def test_empty_values_and_env_references_are_allowed(self):
        for value in ('', '   ', None, '${OPENAI_API_KEY}', 'env:OPENAI_API_KEY',
                      '$OPENAI_API_KEY', {}):
            graph = linear_graph()
            graph['nodes'][1]['data']['api_key'] = value
            result = validate_graph(graph)
            self.assertNotIn('secret_in_graph', codes(result.issues), repr(value))

    def test_token_like_values_in_any_field(self):
        cases = [
            'Authorization: Bearer abcdef1234567890',
            'gAAAAABm0XYZabcdef1234567890',
            'sk-1234567890abcdefXYZ',
            'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0',
        ]
        for value in cases:
            graph = linear_graph()
            graph['nodes'][1]['data']['prompt'] = f'используй {value}'
            result = validate_graph(graph)
            issues = [i for i in result.issues if i.code == 'secret_in_graph']
            self.assertEqual(len(issues), 1, value)
            self.assertEqual(issues[0].node_id, 'llm_1')
            self.assertEqual(issues[0].path, 'data.prompt')
            self.assertNotIn(value, issues[0].message)
            self.assertNotIn(value, json.dumps(result.to_dict()))

    def test_plain_prompt_text_is_not_secret(self):
        graph = linear_graph()
        graph['nodes'][1]['data']['prompt'] = 'Обычный текст промпта без секретов.'
        self.assertNotIn('secret_in_graph', codes(validate_graph(graph).issues))

    def test_nested_dict_and_list_paths(self):
        graph = linear_graph()
        graph['nodes'][1]['data']['headers'] = {'Authorization': 'Bearer abcdefgh12345'}
        graph['nodes'][1]['data']['steps'] = [
            {'name': 'ok'}, {'token': 'some-token-value'},
        ]
        result = validate_graph(graph)
        paths = [i.path for i in result.issues if i.code == 'secret_in_graph']
        self.assertEqual(paths, ['data.headers.Authorization', 'data.steps[1].token'])


class GuardrailRuleTests(SimpleTestCase):
    def _dangerous_graph(self, **tool_flags):
        tool = tool_node('tool_1', **tool_flags)
        return make_graph(
            [node('start_1', 'start'), tool, node('end_1', 'end')],
            [edge('e1', 'start_1', 'tool_1'), edge('e2', 'tool_1', 'end_1')],
        )

    def test_dangerous_tool_without_guardrail(self):
        result = validate_graph(self._dangerous_graph(dangerous=True))
        issues = [i for i in result.issues if i.code == 'missing_guardrail']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].severity, 'error')
        self.assertEqual(issues[0].node_id, 'tool_1')
        self.assertEqual(issues[0].path, 'data.dangerous')
        self.assertFalse(result.is_valid)

    def test_requires_approval_tool_without_guardrail(self):
        result = validate_graph(self._dangerous_graph(requires_approval=True))
        issues = [i for i in result.issues if i.code == 'missing_guardrail']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].node_id, 'tool_1')
        self.assertEqual(issues[0].path, 'data.requires_approval')

    def test_plain_tool_needs_no_guardrail(self):
        result = validate_graph(self._dangerous_graph())
        self.assertNotIn('missing_guardrail', codes(result.issues))
        self.assertTrue(result.is_valid)

    def test_dangerous_tool_after_guardrail_is_valid(self):
        guardrail = node('guardrail_1', 'guardrail', rule='input_filter', stage='input')
        graph = _path_graph(guardrail, tool_extra={'dangerous': True})
        result = validate_graph(graph)
        self.assertNotIn('missing_guardrail', codes(result.issues))
        self.assertTrue(result.is_valid, result.to_dict())

    def test_requires_approval_tool_after_human_in_the_loop_is_valid(self):
        hitl = node('hitl_1', 'human-in-the-loop', message='Подтвердить вызов?')
        graph = _path_graph(hitl, tool_extra={'requires_approval': True})
        result = validate_graph(graph)
        self.assertNotIn('missing_guardrail', codes(result.issues))
        self.assertTrue(result.is_valid, result.to_dict())

    def test_dangerous_tool_after_hitl_and_guardrail_is_valid(self):
        guardrail = node('guardrail_1', 'guardrail', rules=['injection_defense'])
        hitl = node('hitl_1', 'human-in-the-loop', message='Ок?')
        graph = make_graph(
            [node('start_1', 'start'), guardrail, hitl,
             tool_node('tool_1', dangerous=True, requires_approval=True), node('end_1', 'end')],
            [edge('e1', 'start_1', 'guardrail_1'), edge('e2', 'guardrail_1', 'hitl_1'),
             edge('e3', 'hitl_1', 'tool_1'), edge('e4', 'tool_1', 'end_1')],
        )
        result = validate_graph(graph)
        self.assertTrue(result.is_valid, result.to_dict())

    def test_dangerous_tool_with_direct_bypass_path_is_error(self):
        graph = make_graph(
            [node('start_1', 'start'), node('guardrail_1', 'guardrail', rule='input_filter'),
             tool_node('tool_1', dangerous=True), node('end_1', 'end')],
            [
                edge('e1', 'start_1', 'guardrail_1'),
                edge('e2', 'guardrail_1', 'tool_1'),
                edge('e3', 'start_1', 'tool_1'),
                edge('e4', 'tool_1', 'end_1'),
            ],
        )
        result = validate_graph(graph)
        issues = [i for i in result.issues if i.code == 'missing_guardrail']
        self.assertEqual([i.node_id for i in issues], ['tool_1'])
        self.assertFalse(result.is_valid)

    def test_unreachable_dangerous_tool_reports_unreachable_not_guardrail(self):
        graph = make_graph(
            [node('start_1', 'start'), node('end_1', 'end'),
             tool_node('tool_1', dangerous=True)],
            [edge('e1', 'start_1', 'end_1'), edge('e2', 'tool_1', 'end_1')],
        )
        result = validate_graph(graph)
        self.assertNotIn('missing_guardrail', codes(result.issues))
        self.assertIn('unreachable_node', codes(result.issues))

    def test_dangerous_tool_in_cycle_without_guardrail_is_error(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node('agent', max_steps=5),
             tool_node('tool_1', dangerous=True), node('end_1', 'end')],
            [edge('e1', 'start_1', 'agent'), edge('e2', 'agent', 'tool_1'),
             edge('e3', 'tool_1', 'agent'), edge('e4', 'agent', 'end_1')],
        )
        result = validate_graph(graph)
        issues = [i for i in result.issues if i.code == 'missing_guardrail']
        self.assertEqual([i.node_id for i in issues], ['tool_1'])

    def test_dangerous_tool_behind_guardrail_in_cycle_is_valid(self):
        guardrail = node('guardrail_1', 'guardrail', rule='tool_call_allowlist')
        graph = make_graph(
            [node('start_1', 'start'), llm_node('agent', max_steps=5),
             guardrail, tool_node('tool_1', dangerous=True), node('end_1', 'end')],
            [edge('e1', 'start_1', 'agent'), edge('e2', 'agent', 'guardrail_1'),
             edge('e3', 'guardrail_1', 'tool_1'), edge('e4', 'tool_1', 'agent'),
             edge('e5', 'agent', 'end_1')],
        )
        result = validate_graph(graph)
        self.assertTrue(result.is_valid, result.to_dict())
