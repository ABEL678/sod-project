"""Шаблоны графов «Агенты института» (волна 2 ``institute-agent-skills``, задача 2.5).

По одному шаблону на должность-исполнителя навыков матрицы v2 (24 должности с
навыками; 4 должности без навыков шаблона не получают). id —
``institute:<position_code>``, метаданные — ``metadata`` (position_code, title,
origin, functions, disciplines, stages, catalog_url). Граф валиден доменной
схемой и валидатором (0 ошибок, 0 предупреждений): workflow start → llm → end,
модель — проект политики v2, инструментов нет (allowlist пуст — fail-closed).
Три файловых builtin-шаблона остаются; К7 отдаёт тот же список через
``external_api.k7_templates`` без изменения контракта.
"""

from __future__ import annotations

from django.test import SimpleTestCase

from agent_builder.domain.graph_schema import normalize_graph
from agent_builder.domain.validation import validate_graph
from agent_builder.services.templates import (
    INSTITUTE_TEMPLATE_PREFIX,
    builtin_templates,
    institute_templates,
)
from external_api.k7_templates import builtin_templates as k7_builtin_templates
from institute.domain import agent_registry
from institute.domain import agent_skills as matrix

NO_SKILL_POSITIONS = {
    'brigade-dispatcher', 'limit-control', 'external-expertise',
    'independent-verifier',
}


class InstituteTemplatesTests(SimpleTestCase):
    def test_one_template_per_position_with_skills(self):
        templates = institute_templates()
        expected = [
            position.code for position in matrix.POSITIONS
            if any(position.code in skill.positions for skill in matrix.SKILLS)
        ]
        self.assertEqual(len(expected), 24)
        self.assertEqual(
            [item['id'] for item in templates],
            [f'{INSTITUTE_TEMPLATE_PREFIX}{code}' for code in expected],
        )
        self.assertEqual(
            {item['metadata']['position_code'] for item in templates},
            set(expected),
        )
        self.assertFalse(
            set(expected) & NO_SKILL_POSITIONS,
            'должности без навыков не получают шаблон',
        )

    def test_ids_and_metadata_reference_position(self):
        for item in institute_templates():
            with self.subTest(template=item['id']):
                self.assertTrue(item['id'].startswith('institute:'))
                code = item['id'][len('institute:'):]
                spec = matrix.POSITION_BY_CODE[code]
                self.assertEqual(item['mode'], 'workflow')
                self.assertTrue(item['builtin'])
                self.assertEqual(item['metadata']['position_code'], spec.code)
                self.assertEqual(item['metadata']['title'], spec.title)
                self.assertEqual(item['metadata']['origin'], spec.origin)
                self.assertEqual(
                    item['metadata']['catalog_url'], f'/institute/agents/{spec.code}/',
                )
                self.assertTrue(item['metadata']['functions'])
                self.assertTrue(item['metadata']['disciplines'])
                self.assertTrue(item['metadata']['stages'])
                self.assertEqual(item['name'], f'Агент должности: {spec.title}')
                self.assertEqual(item['graph_json']['name'], item['name'])
                self.assertIn(spec.title, item['description'])

    def test_graphs_are_valid_without_errors_or_warnings(self):
        for item in institute_templates():
            with self.subTest(template=item['id']):
                document = item['graph_json']
                self.assertEqual(document['schema_version'], 1)
                result = validate_graph(document)
                self.assertEqual(
                    [issue.message for issue in result.issues if issue.severity == 'error'],
                    [],
                )
                self.assertEqual(
                    [issue.message for issue in result.issues if issue.severity == 'warning'],
                    [],
                )
                self.assertTrue(result.is_valid)
                normalized = normalize_graph(document)
                self.assertEqual(normalized['schema_version'], 1)
                self.assertEqual(normalized['name'], document['name'])

    def test_graph_is_start_llm_role_prompt_end_without_tools(self):
        for item in institute_templates():
            with self.subTest(template=item['id']):
                document = item['graph_json']
                self.assertEqual(
                    [node['type'] for node in document['nodes']],
                    ['start', 'llm', 'end'],
                )
                llm = document['nodes'][1]['data']
                self.assertEqual(llm['model'], agent_registry.PROPOSAL_PRIMARY_MODEL)
                self.assertTrue(llm['system_prompt'].strip())
                self.assertTrue(llm['prompt'].strip())
                self.assertNotIn('tools', llm)
                self.assertNotIn('tool_name', str(document))
                self.assertNotIn('handoffs', llm)
                self.assertNotIn('tool', [node['type'] for node in document['nodes']])
                edges = [
                    (edge['source'], edge['target']) for edge in document['edges']
                ]
                self.assertEqual(
                    edges, [('start_1', 'llm_1'), ('llm_1', 'end_1')],
                )

    def test_builtin_templates_keep_three_file_templates_and_add_institute(self):
        templates = builtin_templates()
        self.assertEqual(len(templates), 27)
        ids = [item['id'] for item in templates]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(
            ids[:3], ['builtin:human-approval', 'builtin:rag-agent', 'builtin:support-bot'],
        )
        self.assertEqual(len(templates[3:]), 24)
        self.assertTrue(all(item['id'].startswith('institute:') for item in templates[3:]))

    def test_explicit_directory_returns_only_file_templates(self):
        # Явный каталог (тесты/переопределение) не подмешивает шаблоны института.
        from agent_builder.services import templates as templates_module
        folder = templates_module._TEMPLATES_DIR
        items = builtin_templates(directory=folder)
        self.assertEqual(len(items), 3)
        self.assertTrue(all(item['id'].startswith('builtin:') for item in items))

    def test_k7_reexport_returns_same_parity_list(self):
        self.assertIs(k7_builtin_templates, builtin_templates)
        self.assertEqual(k7_builtin_templates(), builtin_templates())
        self.assertEqual(len(k7_builtin_templates()), 27)
