"""Библиотека шаблонов острова (волна 7, шаг 7.9).

JSON-файлы шаблонов ``frontend/agent-builder/src/templates/data/*.json`` —
единственный источник данных для панели «Шаблоны». Здесь они проверяются
доменным валидатором ``validate_graph`` и нормализацией ``normalize_graph``:
каждый шаблон — валидный граф ``schema_version: 1`` без ошибок и предупреждений,
а набор покрывает требуемый минимум (чат-бот поддержки, RAG-агент,
подтверждение человеком).
"""

from __future__ import annotations

import json
from pathlib import Path

from django.test import SimpleTestCase

from agent_builder.domain.graph_schema import normalize_graph
from agent_builder.domain.validation import validate_graph

TEMPLATES_DIR = (
    Path(__file__).resolve().parents[2]
    / 'frontend'
    / 'agent-builder-editor'
    / 'src'
    / 'templates'
    / 'data'
)

EXPECTED_NAMES = ('Чат-бот поддержки', 'RAG-агент', 'Подтверждение человеком')


class TemplateLibraryTests(SimpleTestCase):
    """Шаблоны библиотеки валидны доменной схемой."""

    def _templates(self):
        paths = sorted(TEMPLATES_DIR.glob('*.json'))
        self.assertGreaterEqual(len(paths), 3, 'В библиотеке должно быть не менее 3 шаблонов')
        return [(path, json.loads(path.read_text(encoding='utf-8'))) for path in paths]

    def test_library_contains_required_templates(self):
        templates = self._templates()
        names = {document.get('name') for _path, document in templates}
        self.assertTrue(
            set(EXPECTED_NAMES).issubset(names),
            f'Нет обязательных шаблонов: {set(EXPECTED_NAMES) - names}',
        )
        self.assertEqual(len(names), len(templates), 'Названия шаблонов должны быть уникальны')

    def test_each_template_is_valid_schema_v1_graph(self):
        for path, document in self._templates():
            with self.subTest(template=path.name):
                self.assertEqual(document['schema_version'], 1)
                result = validate_graph(document)
                errors = [issue for issue in result.issues if issue.severity == 'error']
                self.assertEqual(errors, [], f'{path.name}: {[issue.message for issue in errors]}')
                self.assertEqual(
                    [issue.message for issue in result.issues if issue.severity == 'warning'],
                    [],
                    f'{path.name}: шаблон не должен давать предупреждений',
                )
                self.assertTrue(result.is_valid)
                normalized = normalize_graph(document)
                self.assertEqual(normalized['schema_version'], 1)
                self.assertEqual(normalized['name'], document['name'])

    def test_templates_use_declared_modes(self):
        by_name = {document['name']: document for _path, document in self._templates()}
        self.assertEqual(by_name['Чат-бот поддержки']['mode'], 'agent')
        self.assertEqual(by_name['RAG-агент']['mode'], 'agent')
        self.assertEqual(by_name['Подтверждение человеком']['mode'], 'workflow')

    def test_rag_template_uses_document_search_tool_and_input_guardrail(self):
        by_name = {document['name']: document for _path, document in self._templates()}
        document = by_name['RAG-агент']
        llm_nodes = [node for node in document['nodes'] if node['type'] == 'llm']
        self.assertTrue(llm_nodes)
        self.assertIn('search_project_documents', llm_nodes[0]['data']['tools'])
        guardrails = [node for node in document['nodes'] if node['type'] == 'guardrail']
        self.assertEqual(len(guardrails), 1)
        self.assertEqual(guardrails[0]['data']['rule'], 'injection_defense')
        self.assertEqual(guardrails[0]['data']['stage'], 'input')

    def test_human_approval_template_has_hitl_before_dangerous_tool(self):
        by_name = {document['name']: document for _path, document in self._templates()}
        document = by_name['Подтверждение человеком']
        hitl = [node for node in document['nodes'] if node['type'] == 'human-in-the-loop']
        tools = [node for node in document['nodes'] if node['type'] == 'tool']
        self.assertEqual(len(hitl), 1)
        self.assertEqual(len(tools), 1)
        self.assertTrue(tools[0]['data']['dangerous'])
        self.assertTrue(tools[0]['data']['requires_approval'])
        incoming = [edge for edge in document['edges'] if edge['target'] == tools[0]['id']]
        self.assertEqual([edge['source'] for edge in incoming], [hitl[0]['id']])
