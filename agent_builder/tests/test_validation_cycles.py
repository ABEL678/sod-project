"""Шаг 3.4: поиск циклов и правило stop_rule/max_steps."""

from django.test import SimpleTestCase

from agent_builder.domain.graph_schema import normalize_graph
from agent_builder.domain.validation import (
    MAX_CYCLES,
    find_cycles,
    validate_graph,
)
from agent_builder.tests.graph_helpers import (
    codes,
    edge,
    llm_node,
    make_graph,
    node,
    tool_node,
)


def cycle_graph(agent_extra=None, tool_extra=None, settings=None):
    """Цикл agent → tool → agent и путь agent → end."""
    return make_graph(
        [
            node('start_1', 'start'),
            llm_node('agent', **dict({'prompt': 'Думай и действуй'}, **(agent_extra or {}))),
            tool_node('search_tool', **dict({'tool_name': 'search'}, **(tool_extra or {}))),
            node('end_1', 'end'),
        ],
        [
            edge('e1', 'start_1', 'agent'),
            edge('e2', 'agent', 'search_tool'),
            edge('e3', 'search_tool', 'agent'),
            edge('e4', 'agent', 'end_1', condition='done'),
        ],
        settings=settings,
    )


class CycleRuleTests(SimpleTestCase):
    def test_cycle_with_max_steps_on_node_is_allowed(self):
        result = validate_graph(cycle_graph({'max_steps': 8}))
        self.assertTrue(result.is_valid)
        self.assertNotIn('unbounded_cycle', codes(result.issues))

    def test_cycle_with_stop_rule_on_node_is_allowed(self):
        result = validate_graph(cycle_graph({'stop_rule': 'done == true'}))
        self.assertTrue(result.is_valid)
        self.assertNotIn('unbounded_cycle', codes(result.issues))

    def test_cycle_with_max_steps_on_non_llm_cycle_node_is_allowed(self):
        result = validate_graph(cycle_graph(tool_extra={'max_steps': 4}))
        self.assertTrue(result.is_valid)
        self.assertNotIn('unbounded_cycle', codes(result.issues))

    def test_cycle_without_limiter_is_unbounded(self):
        result = validate_graph(cycle_graph())
        self.assertFalse(result.is_valid)
        issues = [item for item in result.issues if item.code == 'unbounded_cycle']
        self.assertEqual(len(issues), 1)
        issue = issues[0]
        self.assertEqual(issue.severity, 'error')
        self.assertEqual(issue.nodes, ('agent', 'search_tool'))
        self.assertEqual(issue.node_id, 'agent')
        self.assertEqual(issue.path, 'nodes[1]')
        self.assertIn('agent → search_tool → agent', issue.message)
        self.assertEqual(issue.to_dict()['nodes'], ['agent', 'search_tool'])
        self.assertEqual(issue.to_dict()['node_id'], 'agent')

    def test_graph_settings_max_steps_alone_does_not_bound_node_cycle(self):
        """Правило ТЗ: ограничитель должен быть у узла цикла (data.max_steps)."""
        result = validate_graph(cycle_graph(settings={'max_steps': 20}))
        self.assertIn('unbounded_cycle', codes(result.issues))

    def test_normalized_graph_inherits_max_steps_and_is_not_unbounded(self):
        normalized = normalize_graph(cycle_graph())
        result = validate_graph(normalized)
        self.assertNotIn('unbounded_cycle', codes(result.issues))
        self.assertTrue(result.is_valid)

    def test_stop_rule_empty_or_blank_does_not_bound(self):
        for value in ('', '   ', None, {}, []):
            result = validate_graph(cycle_graph({'stop_rule': value, 'max_steps': None}))
            self.assertIn('unbounded_cycle', codes(result.issues), repr(value))

    def test_zero_or_negative_max_steps_does_not_bound(self):
        for value in (0, -3, 'x', True):
            result = validate_graph(cycle_graph({'max_steps': value}))
            cycle_issues = [i for i in result.issues if i.code == 'unbounded_cycle']
            self.assertEqual(len(cycle_issues), 1, repr(value))

    def test_max_steps_as_numeric_string_bounds(self):
        result = validate_graph(cycle_graph({'max_steps': '8'}))
        self.assertNotIn('unbounded_cycle', codes(result.issues))

    def test_stop_rule_as_dict_bounds(self):
        result = validate_graph(cycle_graph({'stop_rule': {'max_iterations': 3}}))
        self.assertNotIn('unbounded_cycle', codes(result.issues))

    def test_self_loop_without_limiter_is_unbounded(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node('agent'), node('end_1', 'end')],
            [edge('e1', 'start_1', 'agent'), edge('e2', 'agent', 'agent'),
             edge('e3', 'agent', 'end_1')],
        )
        result = validate_graph(graph)
        issues = [item for item in result.issues if item.code == 'unbounded_cycle']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].nodes, ('agent',))
        self.assertIn('agent → agent', issues[0].message)

    def test_self_loop_with_max_steps_is_allowed(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node('agent', max_steps=3), node('end_1', 'end')],
            [edge('e1', 'start_1', 'agent'), edge('e2', 'agent', 'agent'),
             edge('e3', 'agent', 'end_1')],
        )
        result = validate_graph(graph)
        self.assertTrue(result.is_valid)
        self.assertNotIn('unbounded_cycle', codes(result.issues))

    def test_two_disjoint_cycles_reported_deterministically(self):
        graph = make_graph(
            [node('start_1', 'start'), llm_node('a'), tool_node('t1'),
             llm_node('b'), tool_node('t2'), node('end_1', 'end')],
            [
                edge('e1', 'start_1', 'a'), edge('e2', 'a', 't1'), edge('e3', 't1', 'a'),
                edge('e4', 'a', 'b'), edge('e5', 'b', 't2'), edge('e6', 't2', 'b'),
                edge('e7', 'b', 'end_1'),
            ],
        )
        result = validate_graph(graph)
        issues = [item for item in result.issues if item.code == 'unbounded_cycle']
        self.assertEqual([item.nodes for item in issues], [('a', 't1'), ('b', 't2')])
        self.assertEqual(result.to_dict(), validate_graph(graph).to_dict())

    def test_cycle_with_limiter_on_other_node_not_in_cycle_still_unbounded(self):
        graph = cycle_graph({'max_steps': 8})
        graph['nodes'][1]['data']['max_steps'] = None
        graph['nodes'][0]['data']['max_steps'] = 5
        graph['nodes'][3]['data']['stop_rule'] = 'stop'
        result = validate_graph(graph)
        self.assertIn('unbounded_cycle', codes(result.issues))


class FindCyclesUnitTests(SimpleTestCase):
    def test_returns_cycle_nodes(self):
        cycles = find_cycles({'a': ['b'], 'b': ['a']}, ['a', 'b'])
        self.assertEqual(cycles, [('a', 'b')])

    def test_canonical_rotation(self):
        cycles = find_cycles(
            {'b': ['c'], 'c': ['a'], 'a': ['b']}, ['c', 'a', 'b'],
        )
        self.assertEqual(cycles, [('c', 'a', 'b')])

    def test_two_cycles_in_one_scc(self):
        adjacency = {'a': ['b'], 'b': ['a', 'c'], 'c': ['b']}
        cycles = find_cycles(adjacency, ['a', 'b', 'c'])
        self.assertEqual(cycles, [('a', 'b'), ('b', 'c')])

    def test_cycle_with_chord(self):
        adjacency = {'a': ['b', 'c'], 'b': ['c'], 'c': ['a']}
        cycles = find_cycles(adjacency, ['a', 'b', 'c'])
        self.assertEqual(cycles, [('a', 'b', 'c'), ('a', 'c')])

    def test_duplicate_adjacency_entries_do_not_duplicate_cycle(self):
        cycles = find_cycles({'a': ['b', 'b'], 'b': ['a']}, ['a', 'b'])
        self.assertEqual(cycles, [('a', 'b')])

    def test_cap_limits_number_of_cycles(self):
        order = ['n0', 'n1', 'n2', 'n3', 'n4', 'n5']
        adjacency = {nid: list(order) for nid in order}
        cycles = find_cycles(adjacency, order, max_cycles=10)
        self.assertEqual(len(cycles), 10)
        self.assertGreaterEqual(MAX_CYCLES, 100)
