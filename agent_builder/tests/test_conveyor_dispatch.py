"""Чистые доменные тесты диспетчера конвейера (шаг 3.1).

Проверяют ``graph_has_verification_node`` (узел ``type == 'verification'``
среди других, толерантность к битой форме) и ``dispatch_plan`` (свободные
слоты, ограничение ``pending``, отрицательный зазор).
"""

from django.test import SimpleTestCase

from agent_builder.domain.conveyor.dispatch import (
    dispatch_plan,
    graph_has_verification_node,
)


class GraphHasVerificationNodeTests(SimpleTestCase):
    def test_true_when_node_present_among_others(self):
        graph = {
            'nodes': [
                {'id': 'start_1', 'type': 'start'},
                {'id': 'llm_1', 'type': 'llm'},
                {'id': 'verify_1', 'type': 'verification'},
                {'id': 'end_1', 'type': 'end'},
            ],
        }
        self.assertTrue(graph_has_verification_node(graph))

    def test_false_for_other_node_types(self):
        graph = {'nodes': [{'id': 'a', 'type': 'llm'}, {'id': 'b', 'type': 'guardrail'}]}
        self.assertFalse(graph_has_verification_node(graph))

    def test_false_for_empty_nodes(self):
        self.assertFalse(graph_has_verification_node({'nodes': []}))

    def test_false_when_nodes_missing_or_wrong_shape(self):
        for graph in (
            {},
            {'nodes': None},
            {'nodes': 'not-a-list'},
            {'nodes': {'type': 'verification'}},
            {'nodes': ['verification', 42, None]},
            {'nodes': [{'type': 'verification'}, 'junk']},
            None,
            [],
            'verification',
            42,
        ):
            with self.subTest(graph=graph):
                if graph == {'nodes': [{'type': 'verification'}, 'junk']}:
                    # элемент-«мусор» пропускается, валидный узел находится
                    self.assertTrue(graph_has_verification_node(graph))
                else:
                    self.assertFalse(graph_has_verification_node(graph))

    def test_node_type_must_match_exact_string(self):
        self.assertFalse(graph_has_verification_node({
            'nodes': [{'type': 'Verification'}, {'type': 'verification_extra'}],
        }))


class DispatchPlanTests(SimpleTestCase):
    def test_zero_when_occupied_equals_or_exceeds_limit(self):
        self.assertEqual(dispatch_plan(5, 2, 2), 0)
        self.assertEqual(dispatch_plan(5, 3, 2), 0)
        self.assertEqual(dispatch_plan(1, 0, 0), 0)

    def test_limits_by_free_slots(self):
        self.assertEqual(dispatch_plan(5, 1, 3), 2)
        self.assertEqual(dispatch_plan(5, 0, 5), 5)

    def test_limits_by_pending_count(self):
        self.assertEqual(dispatch_plan(1, 0, 5), 1)
        self.assertEqual(dispatch_plan(0, 0, 5), 0)

    def test_negative_gap_returns_zero(self):
        self.assertEqual(dispatch_plan(10, 10, 3), 0)
        self.assertEqual(dispatch_plan(10, 7, 3), 0)

    def test_negative_pending_returns_zero(self):
        self.assertEqual(dispatch_plan(-3, 0, 3), 0)
