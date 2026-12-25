"""Контрактные тесты общих JSON-примеров графов (волна 9, шаг 9.3).

Общие фикстуры ``agent_builder/contracts/graphs/*.json`` и описание контракта
``agent_builder/contracts/graph_contract.json`` читают оба стека: Django
(этот модуль — normalize/validate, полнота контракта, canonical-форма) и
фронтенд (``frontend/agent-builder-editor/src/graph/contract.test.ts`` — TS-типы
``GraphJson``/``EditorGraphNode`` и type-guard ``contract.ts``). Расхождение
TS-типов с доменной схемой ломает один из тестов.
"""

import json
import math
from pathlib import Path

from django.test import SimpleTestCase

from agent_builder.domain.graph_schema import (
    GRAPH_MODES,
    NODE_LIMIT_KEYS,
    NODE_TYPES,
    SETTINGS_KEYS,
    normalize_graph,
)
from agent_builder.domain.validation import validate_graph

CONTRACTS_DIR = Path(__file__).resolve().parent.parent / 'contracts'
CONTRACT_PATH = CONTRACTS_DIR / 'graph_contract.json'
GRAPHS_DIR = CONTRACTS_DIR / 'graphs'

#: Файл фикстуры → режим графа (по одному примеру на каждый из трёх режимов).
FIXTURE_MODES = {
    'workflow_all_nodes.json': 'workflow',
    'agent_tool_loop.json': 'agent',
    'multi_agent_handoff.json': 'multi-agent',
}

#: Ожидаемый вид значения settings (тот же словарь, что в graph_contract.json).
SETTINGS_KINDS = {
    'max_steps': 'number',
    'max_tokens': 'number',
    'timeout_ms': 'number',
    'retries': 'number',
    'max_handoffs': 'number',
    'max_cost': 'number|null',
    'stop_rule': 'stop-rule',
}


def load_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def load_contract():
    return load_json(CONTRACT_PATH)


def load_fixtures():
    return {
        name: load_json(GRAPHS_DIR / name) for name in FIXTURE_MODES
    }


def _is_number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def kind_ok(kind, value, *, required=False):
    """Проверить значение по виду из контракта (словарь FieldKind)."""
    if kind == 'string':
        return isinstance(value, str) and (
            bool(value.strip()) if required else True
        )
    if kind == 'number':
        return _is_number(value)
    if kind == 'number|null':
        return value is None or _is_number(value)
    if kind == 'boolean':
        return isinstance(value, bool)
    if kind == 'string[]':
        return isinstance(value, list) and all(
            isinstance(item, str) for item in value
        )
    if kind == 'json-object':
        return isinstance(value, dict)
    if kind == 'stop-rule':
        if value is None:
            return True
        if isinstance(value, str):
            return bool(value.strip())
        return isinstance(value, (dict, list)) and len(value) > 0
    if kind == 'handoff[]':
        if not isinstance(value, list):
            return False
        for item in value:
            if isinstance(item, str):
                if not item.strip():
                    return False
                continue
            if not isinstance(item, dict):
                return False
            for key in ('target', 'to', 'port', 'label', 'condition'):
                if item.get(key) is not None and not isinstance(item[key], str):
                    return False
        return True
    if kind.startswith('enum:'):
        return isinstance(value, str) and value in kind[5:].split('|')
    return False


class GraphContractMetaTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.contract = load_contract()

    def test_contract_lists_match_domain_constants(self):
        contract = self.contract
        self.assertEqual(contract['schema_version'], 1)
        self.assertEqual(contract['node_types'], list(NODE_TYPES))
        self.assertEqual(contract['modes'], list(GRAPH_MODES))
        self.assertEqual(contract['node_limit_keys'], list(NODE_LIMIT_KEYS))

    def test_settings_keys_and_kinds_match_domain(self):
        self.assertEqual(
            list(self.contract['settings']), list(SETTINGS_KEYS),
        )
        self.assertEqual(self.contract['settings'], SETTINGS_KINDS)

    def test_node_data_rules_cover_every_node_type(self):
        node_data = self.contract['node_data']
        self.assertEqual(set(node_data), set(NODE_TYPES))
        for node_type in NODE_TYPES:
            rule = node_data[node_type]
            self.assertIsInstance(rule['required'], list, node_type)
            self.assertIsInstance(rule['fields'], dict, node_type)
            for field in rule['required']:
                self.assertIn(field, rule['fields'], f'{node_type}.{field}')
            overlap = set(rule['required']) & set(NODE_LIMIT_KEYS)
            self.assertEqual(overlap, set(), node_type)


class GraphFixturesTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.contract = load_contract()
        cls.fixtures = load_fixtures()

    def test_all_three_modes_are_covered(self):
        modes = {}
        for name, fixture in self.fixtures.items():
            modes[name] = fixture['mode']
            self.assertEqual(fixture['mode'], FIXTURE_MODES[name], name)
        self.assertEqual(sorted(modes.values()), sorted(GRAPH_MODES))

    def test_workflow_fixture_contains_all_node_types(self):
        workflow = self.fixtures['workflow_all_nodes.json']
        self.assertEqual(
            {node['type'] for node in workflow['nodes']}, set(NODE_TYPES),
        )
        used = {
            node['type']
            for fixture in self.fixtures.values()
            for node in fixture['nodes']
        }
        self.assertEqual(used, set(NODE_TYPES))

    def test_every_fixture_is_valid_for_domain_validator(self):
        for name, fixture in self.fixtures.items():
            result = validate_graph(fixture)
            self.assertTrue(
                result.is_valid,
                msg=f'{name}: {[issue.to_dict() for issue in result.errors]}',
            )
            self.assertEqual(
                [issue.to_dict() for issue in result.warnings], [], name,
            )

    def test_every_fixture_is_canonical_normalized_document(self):
        for name, fixture in self.fixtures.items():
            self.assertEqual(
                normalize_graph(fixture), fixture,
                f'{name}: фикстура должна быть каноническим документом '
                '(normalize_graph(fixture) == fixture).',
            )
            self.assertEqual(fixture['schema_version'], 1, name)
            self.assertIsNone(fixture['id'], name)
            self.assertEqual(
                list(fixture['settings']), list(SETTINGS_KEYS), name,
            )

    def test_every_node_has_editor_position(self):
        for name, fixture in self.fixtures.items():
            for node in fixture['nodes']:
                position = node.get('position')
                self.assertIsInstance(position, dict, f'{name}:{node["id"]}')
                for axis in ('x', 'y'):
                    self.assertIn(axis, position, f'{name}:{node["id"]}')
                    self.assertTrue(
                        _is_number(position[axis]),
                        f'{name}:{node["id"]}.position.{axis}',
                    )

    def test_settings_match_contract_kinds(self):
        for name, fixture in self.fixtures.items():
            settings = fixture['settings']
            self.assertEqual(
                list(settings), list(self.contract['settings']), name,
            )
            for key, kind in self.contract['settings'].items():
                self.assertTrue(
                    kind_ok(kind, settings[key]),
                    f'{name}: settings.{key}={settings[key]!r} не {kind}',
                )

    def test_node_data_matches_contract_required_and_kinds(self):
        node_data = self.contract['node_data']
        for name, fixture in self.fixtures.items():
            for node in fixture['nodes']:
                node_type = node['type']
                data = node['data']
                rule = node_data[node_type]
                where = f'{name}:{node["id"]}'
                for key in NODE_LIMIT_KEYS:
                    self.assertIn(key, data, f'{where}.data.{key}')
                    self.assertTrue(
                        kind_ok('number', data[key]),
                        f'{where}.data.{key}: ожидается число',
                    )
                allowed = set(NODE_LIMIT_KEYS) | set(rule['fields'])
                undeclared = sorted(set(data) - allowed)
                self.assertEqual(
                    undeclared, [],
                    f'{where}: поля data вне контракта: {undeclared}',
                )
                for field in rule['required']:
                    self.assertIn(field, data, f'{where}.data.{field}')
                    self.assertTrue(
                        kind_ok(
                            rule['fields'][field], data[field], required=True,
                        ),
                        f'{where}.data.{field}: неверный тип/значение',
                    )
                for group in rule.get('any_of', []):
                    present = any(
                        data.get(field) not in (None, '')
                        and kind_ok(rule['fields'][field], data[field])
                        for field in group
                    )
                    self.assertTrue(
                        present,
                        f'{where}: требуется одно из полей data {group}',
                    )
                for field, kind in rule['fields'].items():
                    if field in data:
                        self.assertTrue(
                            kind_ok(kind, data[field]),
                            f'{where}.data.{field}={data[field]!r} не {kind}',
                        )

    def test_router_nodes_have_condition_source(self):
        for name, fixture in self.fixtures.items():
            for node in fixture['nodes']:
                if node['type'] != 'router':
                    continue
                conditions = node['data'].get('conditions')
                has_data_condition = isinstance(conditions, list) and any(
                    isinstance(item, str) and item.strip()
                    for item in conditions
                )
                has_edge_condition = any(
                    edge['source'] == node['id']
                    and isinstance(edge.get('condition'), str)
                    and edge['condition'].strip()
                    for edge in fixture['edges']
                )
                self.assertTrue(
                    has_data_condition or has_edge_condition,
                    f'{name}:{node["id"]}: router без условия перехода',
                )
