"""Контрактный тест «экспорт → импорт → запуск» для трёх режимов (шаг 9.3).

Общие фикстуры ``agent_builder/contracts/graphs/*.json`` (те же читает
frontend-тест ``src/graph/contract.test.ts``): граф сохраняется через сервис
(``create_graph``), экспортируется (``export_graph``), импортируется как
новый граф (``import_graph``) без потерь и исполняется через ``create_run`` +
``execute_run`` с fake-LLM и fake-инструментом до терминального статуса.
Тест идёт по тестовой БД Django; сеть и реальные LLM не используются.
"""

import json
from pathlib import Path
from unittest.mock import patch

from agent_builder.ports.tool import ToolResult
from agent_builder.services import (
    create_graph,
    create_run,
    execute_run,
    export_graph,
    import_graph,
    resume_run,
)
from agent_builder.tests.service_helpers import (
    FakeTool,
    ServiceTestBase,
    fake_llm,
    registry_with,
)

GRAPHS_DIR = Path(__file__).resolve().parent.parent / 'contracts' / 'graphs'


class CalculatorFakeTool(FakeTool):
    """Fake-инструмент с именем ``calculator`` (как у встроенного)."""

    name = 'calculator'


#: По одному сценарию запуска на каждый режим графа.
MODE_CASES = (
    {
        'fixture': 'workflow_all_nodes.json',
        'mode': 'workflow',
        'input': {'query': 'посчитай', 'score': 0.9},
        'llm_replies': ['Итог: 42'],
        'tool_results': [ToolResult.success({'result': 42})],
        'expected_output': {'result': 'Итог: 42'},
        'llm_calls': 1,
        'tool_calls': 1,
    },
    {
        'fixture': 'agent_tool_loop.json',
        'mode': 'agent',
        'input': {'query': 'Сколько будет 2+2?'},
        'llm_replies': [
            '{"action":"tool","tool":"calculator","arguments":{"expression":"2+2"}}',
            '{"action":"finish","answer":"4"}',
        ],
        'tool_results': [ToolResult.success({'result': 4})],
        'expected_output': {'answer': '4'},
        'llm_calls': 2,
        'tool_calls': 1,
    },
    {
        'fixture': 'multi_agent_handoff.json',
        'mode': 'multi-agent',
        'input': {'query': 'передай задачу исполнителю'},
        'llm_replies': [
            '{"action":"handoff","target":"executor","port":"task",'
            '"payload":{"task":"посчитай 2+2"}}',
            '{"action":"finish","answer":"Выполнено: 4"}',
        ],
        'tool_results': [],
        'expected_output': {'answer': 'Выполнено: 4'},
        'llm_calls': 2,
        'tool_calls': 0,
    },
)


class ExportImportRunContractTests(ServiceTestBase):
    def _fixture(self, name):
        return json.loads((GRAPHS_DIR / name).read_text(encoding='utf-8'))

    def _export_import_run(self, case):
        """Сохранить → экспортировать → импортировать → исполнить граф."""
        fixture = self._fixture(case['fixture'])
        graph, version = create_graph(
            self.company, name=fixture['name'], graph_json=fixture,
            mode=fixture['mode'], user=self.user,
        )
        self.assertEqual(version.version, 1)
        self.assertEqual(version.graph_json, fixture)

        exported = export_graph(self.company, graph.pk)
        self.assertEqual(exported['name'], fixture['name'])
        self.assertEqual(exported['version'], 1)
        self.assertEqual(exported['graph_id'], graph.pk)
        self.assertIn('exported_at', exported)
        for key in ('schema_version', 'mode', 'nodes', 'edges', 'settings'):
            self.assertEqual(exported[key], fixture[key], key)

        imported, imported_version, created = import_graph(
            self.company, graph=exported, user=self.user,
        )
        self.assertTrue(created)
        self.assertNotEqual(imported.pk, graph.pk)
        self.assertEqual(imported.name, fixture['name'])
        self.assertEqual(imported.mode, case['mode'])
        self.assertEqual(imported_version.version, 1)
        self.assertEqual(imported_version.graph_json, fixture)
        self.assertEqual(imported_version.graph_json['id'], fixture['id'])

        tool = CalculatorFakeTool(results=list(case['tool_results']))
        fake, calls = fake_llm(case['llm_replies'], tokens=(10, 5))
        with patch('agent_builder.tasks.execute_run.delay') as delay, \
                patch('agent_builder.adapters.llm.call_llm', fake), \
                patch(
                    'agent_builder.services.execution.build_default_tools',
                    return_value=registry_with(tool),
                ):
            run = create_run(
                imported_version, case['input'], user=self.user,
            )
            self.assertEqual(run.status, 'queued')
            self.assertEqual(run.graph_version_id, imported_version.pk)
            result = execute_run(run.pk)
            if result.status == 'paused_human':
                # workflow-пример содержит human-in-the-loop: одобряем и
                # продолжаем с чекпоинта до терминального статуса.
                resume_run(result.pk, {'decision': 'approve'}, actor=self.user)
                result = execute_run(result.pk)
            self.assertEqual(delay.call_count, 0)
        return result, calls, tool

    def _assert_case(self, case):
        result, calls, tool = self._export_import_run(case)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(result.error_code, '')
        self.assertEqual(result.output, case['expected_output'])
        self.assertEqual(len(calls), case['llm_calls'])
        self.assertEqual(len(tool.calls), case['tool_calls'])
        self.assertEqual(result.state['status'], 'succeeded')

    def test_workflow_export_import_run_to_succeeded(self):
        self._assert_case(MODE_CASES[0])

    def test_agent_export_import_run_to_succeeded(self):
        self._assert_case(MODE_CASES[1])

    def test_multi_agent_export_import_run_to_succeeded(self):
        self._assert_case(MODE_CASES[2])

    def test_export_import_keeps_graph_equivalent_for_every_mode(self):
        for case in MODE_CASES:
            with self.subTest(mode=case['mode']):
                fixture = self._fixture(case['fixture'])
                graph, _version = create_graph(
                    self.company, name=fixture['name'], graph_json=fixture,
                    mode=fixture['mode'], user=self.user,
                )
                exported = export_graph(self.company, graph.pk)
                imported, imported_version, created = import_graph(
                    self.company, graph=exported, user=self.user,
                )
                self.assertTrue(created)
                self.assertEqual(imported.mode, fixture['mode'])
                self.assertEqual(imported_version.graph_json, fixture)
