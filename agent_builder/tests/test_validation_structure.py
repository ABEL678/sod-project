"""Шаг 3.3: структурные правила топологии графа."""

from django.test import SimpleTestCase

from agent_builder.domain.validation import (
    ERROR,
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
    valid_settings,
)


class StructureRuleTests(SimpleTestCase):
    def test_valid_linear_graph_has_no_errors(self):
        result = validate_graph(linear_graph())
        self.assertTrue(result.is_valid)
        self.assertEqual(result.errors, ())
        self.assertEqual(codes(result.issues), [])

    def test_missing_start(self):
        graph = make_graph(
            [llm_node(), node('end_1', 'end')],
            [edge('e2', 'llm_1', 'end_1')],
        )
        result = validate_graph(graph)
        self.assertFalse(result.is_valid)
        issues = [item for item in result.issues if item.code == 'missing_start']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].severity, ERROR)
        self.assertEqual(issues[0].path, 'nodes')
        self.assertIsNone(issues[0].node_id)

    def test_multiple_start(self):
        graph = make_graph(
            [node('start_1', 'start'), node('start_2', 'start'),
             llm_node(), node('end_1', 'end')],
            [edge('e1', 'start_1', 'llm_1'), edge('e2', 'llm_1', 'end_1')],
        )
        result = validate_graph(graph)
        issues = [item for item in result.issues if item.code == 'multiple_start']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].node_id, 'start_2')
        self.assertEqual(issues[0].path, 'nodes[1]')
        self.assertFalse(result.is_valid)

    def test_missing_end_when_no_end_node(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node()],
            [edge('e1', 'start_1', 'llm_1')],
        )
        result = validate_graph(graph)
        issues = [item for item in result.issues if item.code == 'missing_end']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].severity, ERROR)
        self.assertFalse(result.is_valid)

    def test_missing_end_when_end_unreachable(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node(), node('end_1', 'end')],
            [edge('e1', 'start_1', 'llm_1')],
        )
        result = validate_graph(graph)
        end_issues = [item for item in result.issues if item.code == 'missing_end']
        self.assertEqual(len(end_issues), 1)
        self.assertEqual(end_issues[0].node_id, 'end_1')
        unreachable = [item for item in result.issues if item.code == 'unreachable_node']
        self.assertEqual([item.node_id for item in unreachable], ['end_1'])

    def test_unreachable_node_llm_2(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node(), llm_node('llm_2'), node('end_1', 'end')],
            [edge('e1', 'start_1', 'llm_1'), edge('e2', 'llm_1', 'end_1')],
        )
        result = validate_graph(graph)
        unreachable = [item for item in result.issues if item.code == 'unreachable_node']
        self.assertEqual(len(unreachable), 1)
        self.assertEqual(unreachable[0].node_id, 'llm_2')
        self.assertEqual(unreachable[0].path, 'nodes[2]')
        self.assertEqual(unreachable[0].severity, ERROR)
        self.assertFalse(result.is_valid)

    def test_all_unreachable_nodes_reported_in_node_order(self):
        graph = make_graph(
            [node('start_1', 'start'), node('end_1', 'end'), llm_node('llm_1'), llm_node('llm_2')],
            [edge('e1', 'start_1', 'end_1')],
        )
        result = validate_graph(graph)
        unreachable = [item.node_id for item in result.issues if item.code == 'unreachable_node']
        self.assertEqual(unreachable, ['llm_1', 'llm_2'])

    def test_edge_unknown_target(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node(), node('end_1', 'end')],
            [edge('e1', 'start_1', 'llm_1'),
             {'id': 'e_bad', 'source': 'llm_1', 'target': 'ghost'},
             edge('e2', 'llm_1', 'end_1')],
        )
        result = validate_graph(graph)
        issues = [item for item in result.issues if item.code == 'edge_unknown_node']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].node_id, 'ghost')
        self.assertEqual(issues[0].edge_id, 'e_bad')
        self.assertEqual(issues[0].path, 'edges[1].target')
        self.assertIn('ghost', issues[0].message)
        self.assertIn('e_bad', issues[0].message)
        self.assertFalse(result.is_valid)

    def test_edge_unknown_source(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node(), node('end_1', 'end')],
            [edge('e1', 'start_1', 'llm_1'),
             {'id': 'e_bad', 'source': 'ghost', 'target': 'end_1'}],
        )
        result = validate_graph(graph)
        issues = [item for item in result.issues if item.code == 'edge_unknown_node']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].node_id, 'ghost')
        self.assertEqual(issues[0].edge_id, 'e_bad')
        self.assertEqual(issues[0].path, 'edges[1].source')

    def test_edge_with_two_unknown_nodes_gives_two_issues(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node(), node('end_1', 'end')],
            [edge('e1', 'start_1', 'llm_1'), edge('e2', 'llm_1', 'end_1'),
             {'id': 'e_bad', 'source': 'nope_a', 'target': 'nope_b'}],
        )
        result = validate_graph(graph)
        issues = [item for item in result.issues if item.code == 'edge_unknown_node']
        self.assertEqual([(item.node_id, item.path) for item in issues], [
            ('nope_a', 'edges[2].source'), ('nope_b', 'edges[2].target'),
        ])

    def test_duplicate_edge_same_condition(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node(), node('end_1', 'end')],
            [edge('e1', 'start_1', 'llm_1'),
             edge('e2', 'llm_1', 'end_1', condition='score > 0.8'),
             edge('e3', 'llm_1', 'end_1', condition='score > 0.8')],
        )
        result = validate_graph(graph)
        issues = [item for item in result.issues if item.code == 'duplicate_edge']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].edge_id, 'e3')
        self.assertEqual(issues[0].path, 'edges[2]')
        self.assertIn('e2', issues[0].message)
        self.assertIn('e3', issues[0].message)
        self.assertFalse(result.is_valid)

    def test_duplicate_edge_without_condition_and_blank_condition(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node(), node('end_1', 'end')],
            [edge('e1', 'start_1', 'llm_1'),
             edge('e2', 'llm_1', 'end_1'),
             {'id': 'e3', 'source': 'llm_1', 'target': 'end_1', 'condition': '   '}],
        )
        result = validate_graph(graph)
        issues = [item for item in result.issues if item.code == 'duplicate_edge']
        self.assertEqual([item.edge_id for item in issues], ['e3'])

    def test_same_pair_with_different_conditions_is_allowed(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node(), node('end_1', 'end')],
            [edge('e1', 'start_1', 'llm_1'),
             edge('e2', 'llm_1', 'end_1', condition='score > 0.8'),
             edge('e3', 'llm_1', 'end_1', condition='default')],
        )
        result = validate_graph(graph)
        self.assertTrue(result.is_valid)
        self.assertNotIn('duplicate_edge', codes(result.issues))

    def test_three_identical_edges_report_two_extra(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node(), node('end_1', 'end')],
            [edge('e1', 'start_1', 'llm_1'),
             edge('e2', 'llm_1', 'end_1'),
             edge('e3', 'llm_1', 'end_1'),
             edge('e4', 'llm_1', 'end_1')],
        )
        result = validate_graph(graph)
        issues = [item for item in result.issues if item.code == 'duplicate_edge']
        self.assertEqual([item.edge_id for item in issues], ['e3', 'e4'])

    def test_self_loop_is_not_unknown_edge(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node(), node('end_1', 'end')],
            [edge('e1', 'start_1', 'llm_1'), edge('e2', 'llm_1', 'end_1')],
        )
        result = validate_graph(graph)
        self.assertTrue(result.is_valid)

    def test_conditions_differing_only_by_whitespace_are_duplicates(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node(), node('end_1', 'end')],
            [edge('e1', 'start_1', 'llm_1'),
             edge('e2', 'llm_1', 'end_1', condition='default'),
             edge('e3', 'llm_1', 'end_1', condition='  default  ')],
        )
        result = validate_graph(graph)
        self.assertEqual(codes([i for i in result.issues if i.code == 'duplicate_edge']), ['duplicate_edge'])


class SchemaErrorAsIssueTests(SimpleTestCase):
    def test_unknown_node_type_is_issue(self):
        graph = linear_graph()
        graph['nodes'][1]['type'] = 'magic'
        result = validate_graph(graph)
        self.assertFalse(result.is_valid)
        issue = result.errors[0]
        self.assertEqual(issue.code, 'unknown_node_type')
        self.assertEqual(issue.node_id, 'llm_1')
        self.assertEqual(issue.path, 'nodes[1].type')
        self.assertIn('magic', issue.message)
        for allowed in ('start', 'llm', 'tool', 'router', 'memory', 'guardrail',
                        'human-in-the-loop', 'end'):
            self.assertIn(allowed, issue.message)

    def test_unsupported_schema_version_is_issue(self):
        graph = linear_graph()
        graph['schema_version'] = 99
        result = validate_graph(graph)
        self.assertEqual(codes(result.errors), ['unsupported_schema_version'])
        self.assertIn('1', result.errors[0].message)
        self.assertEqual(result.errors[0].path, 'schema_version')

    def test_unknown_mode_is_issue(self):
        graph = linear_graph()
        graph['mode'] = 'orchestra'
        result = validate_graph(graph)
        self.assertEqual(codes(result.errors), ['unknown_mode'])
        self.assertEqual(result.errors[0].path, 'mode')

    def test_duplicate_node_id_is_issue(self):
        graph = linear_graph()
        graph['nodes'].append(node('llm_1', 'end'))
        result = validate_graph(graph)
        self.assertEqual(codes(result.errors), ['duplicate_node_id'])
        self.assertEqual(result.errors[0].node_id, 'llm_1')

    def test_invalid_edge_is_issue(self):
        graph = linear_graph()
        del graph['edges'][0]['target']
        result = validate_graph(graph)
        self.assertEqual(codes(result.errors), ['invalid_edge'])
        self.assertEqual(result.errors[0].path, 'edges[0].target')
        self.assertEqual(result.errors[0].edge_id, 'e1')

    def test_invalid_graph_shape_is_issue(self):
        result = validate_graph({'nodes': {}, 'edges': []})
        self.assertEqual(codes(result.errors), ['invalid_graph'])
        self.assertEqual(result.errors[0].path, 'nodes')

    def test_invalid_json_string(self):
        result = validate_graph('{"nodes": [')
        self.assertFalse(result.is_valid)
        self.assertEqual(codes(result.errors), ['invalid_json'])
        self.assertEqual(result.errors[0].severity, ERROR)

    def test_json_string_is_parsed(self):
        import json
        result = validate_graph(json.dumps(linear_graph()))
        self.assertTrue(result.is_valid)
        self.assertEqual(result.issues, ())


class IssueFormatTests(SimpleTestCase):
    def test_issue_to_dict_has_required_fields(self):
        issue = ValidationIssue(
            severity='error', code='unreachable_node', message='msg',
            node_id='llm_2', path='nodes[2]',
        )
        data = issue.to_dict()
        self.assertEqual(data, {
            'severity': 'error', 'code': 'unreachable_node', 'message': 'msg',
            'node_id': 'llm_2', 'path': 'nodes[2]',
        })

    def test_issue_to_dict_includes_nodes_and_edge_id_when_set(self):
        issue = ValidationIssue(
            severity='error', code='duplicate_edge', message='msg',
            node_id='llm_1', path='edges[2]', edge_id='e3',
        )
        self.assertEqual(issue.to_dict()['edge_id'], 'e3')
        cycle = ValidationIssue(
            severity='error', code='unbounded_cycle', message='msg',
            node_id='a', path='nodes[0]', nodes=('a', 'b'),
        )
        self.assertEqual(cycle.to_dict()['nodes'], ['a', 'b'])

    def test_result_to_dict(self):
        result = validate_graph(linear_graph())
        self.assertEqual(result.to_dict(), {'is_valid': True, 'issues': []})

    def test_validator_is_deterministic_and_does_not_mutate(self):
        graph = linear_graph()
        graph['nodes'].append(node('llm_2', 'llm', prompt='без модели'))
        graph['edges'].append(edge('e3', 'llm_2', 'end_1'))
        before = repr(graph)
        first = validate_graph(graph)
        second = validate_graph(graph)
        self.assertEqual(first.to_dict(), second.to_dict())
        self.assertEqual(repr(graph), before)

    def test_valid_settings_without_limits_optional(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node(), node('end_1', 'end')],
            [edge('e1', 'start_1', 'llm_1'), edge('e2', 'llm_1', 'end_1')],
            settings=valid_settings(),
        )
        self.assertEqual(validate_graph(graph).issues, ())
