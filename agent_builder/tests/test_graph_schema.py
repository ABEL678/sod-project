"""Шаг 3.1: каноническая схема графа, дефолты и нормализация (чистый домен)."""

from django.test import SimpleTestCase

from agent_builder.domain.graph_schema import (
    DEFAULT_MAX_HANDOFFS,
    DEFAULT_MAX_STEPS,
    DEFAULT_MAX_TOKENS,
    DEFAULT_RETRIES,
    DEFAULT_TIMEOUT_MS,
    GRAPH_MODES,
    LIMIT_DEFAULTS,
    NODE_TYPES,
    GraphSchemaError,
    normalize_graph,
    parse_graph,
    resolve_limits,
)


def _raw_graph(**overrides):
    graph = {
        'schema_version': 1,
        'id': 'g-1',
        'name': 'Чат-бот поддержки',
        'mode': 'workflow',
        'nodes': [
            {'id': 'start_1', 'type': 'start', 'data': {}},
            {
                'id': 'llm_1', 'type': 'llm',
                'data': {'model': 'gigachat', 'prompt': 'Ответь на вопрос'},
                'position': {'x': 10, 'y': 20},
            },
            {
                'id': 'tool_1', 'type': 'tool',
                'data': {'tool_name': 'calculator', 'input_schema': {'type': 'object'}},
            },
            {'id': 'end_1', 'type': 'end', 'data': {}},
        ],
        'edges': [
            {'id': 'e1', 'source': 'start_1', 'target': 'llm_1'},
            {'id': 'e2', 'source': 'llm_1', 'target': 'tool_1', 'condition': '  ', 'label': ''},
            {'id': 'e3', 'source': 'tool_1', 'target': 'end_1', 'label': 'готово'},
        ],
        'settings': {},
    }
    graph.update(overrides)
    return graph


class GraphSchemaConstantsTests(SimpleTestCase):
    def test_supported_node_types(self):
        self.assertEqual(
            NODE_TYPES,
            ('start', 'llm', 'tool', 'router', 'memory', 'guardrail',
             'human-in-the-loop', 'end'),
        )

    def test_supported_modes(self):
        self.assertEqual(GRAPH_MODES, ('workflow', 'agent', 'multi-agent'))

    def test_default_limit_values(self):
        self.assertEqual(DEFAULT_MAX_STEPS, 20)
        self.assertEqual(DEFAULT_MAX_TOKENS, 100_000)
        self.assertEqual(DEFAULT_TIMEOUT_MS, 60_000)
        self.assertEqual(DEFAULT_RETRIES, 1)
        self.assertEqual(DEFAULT_MAX_HANDOFFS, 5)
        self.assertEqual(
            LIMIT_DEFAULTS,
            {'max_steps': 20, 'max_tokens': 100_000, 'timeout_ms': 60_000,
             'retries': 1, 'max_handoffs': 5, 'max_cost': None, 'stop_rule': None},
        )


class NormalizeGraphTests(SimpleTestCase):
    def test_canonical_structure(self):
        result = normalize_graph(_raw_graph())
        self.assertEqual(
            set(result),
            {'schema_version', 'id', 'name', 'mode', 'nodes', 'edges', 'settings'},
        )
        self.assertEqual(result['schema_version'], 1)
        self.assertEqual(result['id'], 'g-1')
        self.assertEqual(result['name'], 'Чат-бот поддержки')
        self.assertEqual(result['mode'], 'workflow')
        self.assertEqual([node['id'] for node in result['nodes']],
                         ['start_1', 'llm_1', 'tool_1', 'end_1'])
        self.assertEqual(result['nodes'][1]['position'], {'x': 10, 'y': 20})

    def test_settings_defaults_filled(self):
        result = normalize_graph(_raw_graph())
        self.assertEqual(
            result['settings'],
            {'max_steps': 20, 'max_tokens': 100_000, 'timeout_ms': 60_000,
             'retries': 1, 'max_handoffs': 5, 'max_cost': None, 'stop_rule': None},
        )

    def test_settings_explicit_values_kept_and_coerced(self):
        result = normalize_graph(_raw_graph(settings={
            'max_steps': '8', 'max_tokens': 50000.0, 'timeout_ms': 30000,
            'retries': '2', 'max_handoffs': 3, 'max_cost': '1.5',
            'stop_rule': '  steps_done  ', 'unknown': 'ignored',
        }))
        self.assertEqual(result['settings'], {
            'max_steps': 8, 'max_tokens': 50000, 'timeout_ms': 30000,
            'retries': 2, 'max_handoffs': 3, 'max_cost': 1.5,
            'stop_rule': 'steps_done', 'unknown': 'ignored',
        })

    def test_node_without_limits_inherits_graph_effective_limits(self):
        graph = _raw_graph(settings={'timeout_ms': 30000, 'max_tokens': 7000})
        result = normalize_graph(graph)
        for node in result['nodes']:
            self.assertEqual(node['data']['timeout_ms'], 30000)
            self.assertEqual(node['data']['max_tokens'], 7000)
            self.assertEqual(node['data']['max_steps'], DEFAULT_MAX_STEPS)
            self.assertEqual(node['data']['retries'], DEFAULT_RETRIES)

    def test_node_limit_overrides_graph_limit(self):
        graph = _raw_graph(settings={'timeout_ms': 30000, 'max_steps': 10})
        graph['nodes'][2]['data']['timeout_ms'] = '5000'
        graph['nodes'][1]['data']['max_steps'] = 8
        result = normalize_graph(graph)
        self.assertEqual(result['nodes'][2]['data']['timeout_ms'], 5000)
        self.assertEqual(result['nodes'][2]['data']['max_steps'], 10)
        self.assertEqual(result['nodes'][1]['data']['max_steps'], 8)
        self.assertEqual(result['nodes'][1]['data']['timeout_ms'], 30000)

    def test_invalid_limit_value_is_not_silently_fixed(self):
        graph = _raw_graph()
        graph['nodes'][1]['data']['timeout_ms'] = 'много'
        graph['settings']['max_tokens'] = -5
        result = normalize_graph(graph)
        self.assertEqual(result['nodes'][1]['data']['timeout_ms'], 'много')
        self.assertEqual(result['settings']['max_tokens'], -5)

    def test_tool_and_service_node_defaults(self):
        graph = _raw_graph()
        graph['nodes'][0] = {'id': 'start_1', 'type': 'start', 'data': {}}
        graph['nodes'].append({'id': 'mem', 'type': 'memory', 'data': {'key': 'ctx'}})
        graph['nodes'].append({'id': 'gr', 'type': 'guardrail', 'data': {'rule': 'injection'}})
        result = normalize_graph(graph)
        by_id = {node['id']: node['data'] for node in result['nodes']}
        self.assertEqual(by_id['tool_1']['dangerous'], False)
        self.assertEqual(by_id['tool_1']['requires_approval'], False)
        self.assertEqual(by_id['tool_1']['idempotent'], False)
        self.assertEqual(by_id['mem']['operation'], 'read')
        self.assertEqual(by_id['gr']['stage'], 'input')
        self.assertEqual(by_id['gr']['action'], 'block')
        self.assertEqual(by_id['start_1'], {
            'max_steps': 20, 'max_tokens': 100_000, 'timeout_ms': 60_000, 'retries': 1,
        })

    def test_explicit_tool_flags_are_kept(self):
        graph = _raw_graph()
        graph['nodes'][2]['data'].update({
            'dangerous': True, 'requires_approval': True, 'idempotent': True,
        })
        data = normalize_graph(graph)['nodes'][2]['data']
        self.assertTrue(data['dangerous'])
        self.assertTrue(data['requires_approval'])
        self.assertTrue(data['idempotent'])

    def test_edges_normalized(self):
        result = normalize_graph(_raw_graph())
        self.assertEqual(result['edges'], [
            {'id': 'e1', 'source': 'start_1', 'target': 'llm_1',
             'condition': None, 'label': None},
            {'id': 'e2', 'source': 'llm_1', 'target': 'tool_1',
             'condition': None, 'label': None},
            {'id': 'e3', 'source': 'tool_1', 'target': 'end_1',
             'condition': None, 'label': 'готово'},
        ])

    def test_input_is_not_mutated(self):
        graph = _raw_graph()
        before = repr(graph)
        result = normalize_graph(graph)
        self.assertEqual(repr(graph), before)
        result['nodes'][1]['data']['prompt'] = 'changed'
        result['settings']['max_steps'] = 999
        self.assertEqual(graph['nodes'][1]['data']['prompt'], 'Ответь на вопрос')
        self.assertNotIn('max_steps', graph['settings'])

    def test_unknown_node_fields_and_top_level_keys_dropped(self):
        graph = _raw_graph(extra='x')
        graph['nodes'][1]['selected'] = True
        result = normalize_graph(graph)
        self.assertNotIn('extra', result)
        self.assertNotIn('selected', result['nodes'][1])

    def test_missing_schema_version_defaults_to_v1(self):
        graph = _raw_graph()
        del graph['schema_version']
        self.assertEqual(normalize_graph(graph)['schema_version'], 1)

    def test_missing_mode_defaults_to_workflow(self):
        graph = _raw_graph()
        del graph['mode']
        self.assertEqual(normalize_graph(graph)['mode'], 'workflow')

    def test_mode_is_normalized_case_insensitively(self):
        self.assertEqual(normalize_graph(_raw_graph(mode=' Agent '))['mode'], 'agent')

    def test_resolve_limits(self):
        graph = normalize_graph(_raw_graph(settings={'timeout_ms': 30000}))
        graph['nodes'][2]['data']['timeout_ms'] = 5000
        self.assertEqual(
            resolve_limits(graph, 'tool_1'),
            {'max_steps': 20, 'max_tokens': 100_000, 'timeout_ms': 5000, 'retries': 1},
        )
        self.assertIsNone(resolve_limits(graph, 'nope'))


class GraphSchemaRejectTests(SimpleTestCase):
    def test_unknown_node_type_rejected(self):
        graph = _raw_graph()
        graph['nodes'][1]['type'] = 'magic'
        with self.assertRaises(GraphSchemaError) as ctx:
            normalize_graph(graph)
        error = ctx.exception
        self.assertEqual(error.code, 'unknown_node_type')
        self.assertEqual(error.node_id, 'llm_1')
        self.assertEqual(error.path, 'nodes[1].type')
        self.assertIn('magic', str(error))
        self.assertIn('llm', str(error))

    def test_unknown_mode_rejected(self):
        with self.assertRaises(GraphSchemaError) as ctx:
            normalize_graph(_raw_graph(mode='orchestra'))
        self.assertEqual(ctx.exception.code, 'unknown_mode')
        self.assertEqual(ctx.exception.path, 'mode')
        self.assertIn('workflow', str(ctx.exception))

    def test_unsupported_schema_version_rejected(self):
        with self.assertRaises(GraphSchemaError) as ctx:
            normalize_graph(_raw_graph(schema_version=2))
        self.assertEqual(ctx.exception.code, 'unsupported_schema_version')
        self.assertEqual(ctx.exception.path, 'schema_version')
        self.assertIn('1', str(ctx.exception))

    def test_non_integer_schema_version_rejected(self):
        with self.assertRaises(GraphSchemaError) as ctx:
            normalize_graph(_raw_graph(schema_version='v1'))
        self.assertEqual(ctx.exception.code, 'unsupported_schema_version')

    def test_duplicate_node_id_rejected(self):
        graph = _raw_graph()
        graph['nodes'].append({'id': 'llm_1', 'type': 'end', 'data': {}})
        with self.assertRaises(GraphSchemaError) as ctx:
            normalize_graph(graph)
        self.assertEqual(ctx.exception.code, 'duplicate_node_id')
        self.assertEqual(ctx.exception.node_id, 'llm_1')
        self.assertEqual(ctx.exception.path, 'nodes[4].id')

    def test_node_without_id_or_data_object_rejected(self):
        graph = _raw_graph()
        graph['nodes'][0]['id'] = ''
        with self.assertRaises(GraphSchemaError) as ctx:
            normalize_graph(graph)
        self.assertEqual(ctx.exception.code, 'invalid_graph')
        self.assertEqual(ctx.exception.path, 'nodes[0].id')

        graph = _raw_graph()
        graph['nodes'][0]['data'] = []
        with self.assertRaises(GraphSchemaError) as ctx:
            normalize_graph(graph)
        self.assertEqual(ctx.exception.path, 'nodes[0].data')

    def test_edge_without_target_rejected(self):
        graph = _raw_graph()
        del graph['edges'][0]['target']
        with self.assertRaises(GraphSchemaError) as ctx:
            normalize_graph(graph)
        self.assertEqual(ctx.exception.code, 'invalid_edge')
        self.assertEqual(ctx.exception.edge_id, 'e1')
        self.assertEqual(ctx.exception.path, 'edges[0].target')

    def test_non_dict_graph_rejected(self):
        for value in ([], 'graph', None, 42):
            with self.assertRaises(GraphSchemaError) as ctx:
                normalize_graph(value)
            self.assertEqual(ctx.exception.code, 'invalid_graph')

    def test_nodes_and_edges_must_be_lists(self):
        with self.assertRaises(GraphSchemaError) as ctx:
            normalize_graph(_raw_graph(nodes={}))
        self.assertEqual(ctx.exception.path, 'nodes')
        with self.assertRaises(GraphSchemaError) as ctx:
            normalize_graph(_raw_graph(edges=None))
        self.assertEqual(ctx.exception.path, 'edges')

    def test_bad_position_rejected(self):
        graph = _raw_graph()
        graph['nodes'][1]['position'] = {'x': 'left', 'y': 0}
        with self.assertRaises(GraphSchemaError) as ctx:
            normalize_graph(graph)
        self.assertEqual(ctx.exception.path, 'nodes[1].position')

    def test_parse_graph_does_not_apply_defaults(self):
        parsed = parse_graph(_raw_graph())
        self.assertEqual(parsed['settings'], {})
        self.assertNotIn('max_steps', parsed['nodes'][0]['data'])
