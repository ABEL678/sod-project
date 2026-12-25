"""Проверка примеров README (волна 6, шаг 6.6).

Сценарий повторяет примеры curl из раздела «Внутренний API, права и изоляция
(волна 6)»: список → создание → детали → validate → новая версия → 409 →
export/import → запуск → список/детали → события → трасса → cancel → 409 →
resume 409. Выполняется через Django test client на тестовой БД (runserver не
поднимается, dev-база ``sod`` не затрагивается); постановка Celery-задачи
замокана в ``APITestBase``.
"""

from __future__ import annotations

import json
from pathlib import Path

import agent_builder
from agent_builder.models import AgentGraphVersion, AgentRun
from agent_builder.tests.api_helpers import APITestBase

README = (
    Path(agent_builder.__file__).resolve().parent / 'README.md'
).read_text(encoding='utf-8')

DOC_ROUTES = (
    '/agent-builder/api/graphs/',
    '/agent-builder/api/graphs/<id>/',
    '/agent-builder/api/graphs/<id>/versions/',
    '/agent-builder/api/graphs/<id>/versions/<n>/',
    '/agent-builder/api/graphs/<id>/export/',
    '/agent-builder/api/import/',
    '/agent-builder/api/validate/',
    '/agent-builder/api/runs/',
    '/agent-builder/api/runs/<id>/',
    '/agent-builder/api/runs/<id>/cancel/',
    '/agent-builder/api/runs/<id>/resume/',
    '/agent-builder/api/runs/<id>/events/',
    '/agent-builder/api/runs/<id>/trace/',
)

DOC_GRAPH = {
    'schema_version': 1,
    'id': 'g1',
    'name': 'Чат-бот поддержки',
    'mode': 'workflow',
    'nodes': [
        {'id': 'start_1', 'type': 'start', 'data': {}},
        {
            'id': 'llm_1', 'type': 'llm',
            'data': {'model': 'GigaChat-2', 'prompt': 'Ответь на вопрос пользователя'},
        },
        {'id': 'end_1', 'type': 'end', 'data': {}},
    ],
    'edges': [
        {'id': 'e1', 'source': 'start_1', 'target': 'llm_1'},
        {'id': 'e2', 'source': 'llm_1', 'target': 'end_1'},
    ],
    'settings': {
        'max_steps': 20, 'max_tokens': 100000, 'timeout_ms': 60000, 'retries': 1,
    },
}


class ReadmeExamplesTests(APITestBase):
    def test_readme_contains_all_api_routes(self):
        for route in DOC_ROUTES:
            with self.subTest(route=route):
                self.assertIn(route, README)

    def test_documented_scenario(self):
        # 2. список графов
        resp = self.get_api('api-graphs')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {'graphs': [], 'count': 0})
        # 3. создание графа с версией 1
        resp = self.post_api('api-graphs', {
            'name': DOC_GRAPH['name'], 'mode': 'workflow', 'graph': DOC_GRAPH,
        })
        self.assertEqual(resp.status_code, 201, resp.content[:400])
        created = resp.json()
        self.assertEqual(created['graph']['current_version'], 1)
        self.assertEqual(created['version']['version'], 1)
        graph_id = created['graph']['id']
        # 4. детали
        detail = self.get_api('api-graph-detail', graph_id).json()
        self.assertEqual(detail['current_version'], 1)
        self.assertEqual([row['version'] for row in detail['versions']], [1])
        # 5. validate: граф без start
        bad = {
            'schema_version': 1, 'id': 'g1', 'name': 'x', 'mode': 'workflow',
            'nodes': [
                {'id': 'llm_1', 'type': 'llm', 'data': {'model': 'm', 'prompt': 'p'}},
                {'id': 'end_1', 'type': 'end', 'data': {}},
            ],
            'edges': [{'id': 'e1', 'source': 'llm_1', 'target': 'end_1'}],
            'settings': {},
        }
        resp = self.post_api('api-validate', {'graph_json': bad})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()['is_valid'])
        self.assertIn(
            'missing_start', [item['code'] for item in resp.json()['issues']],
        )
        # 6. новая версия и конфликт base_version
        changed = json.loads(json.dumps(DOC_GRAPH))
        changed['nodes'][1]['data']['prompt'] = 'Ответь кратко'
        resp = self.post_api(
            'api-graph-versions', {'base_version': 1, 'graph_json': changed}, graph_id,
        )
        self.assertEqual(resp.status_code, 201, resp.content[:400])
        self.assertEqual(resp.json()['version']['version'], 2)
        resp = self.post_api(
            'api-graph-versions', {'base_version': 1, 'graph_json': changed}, graph_id,
        )
        self.assert_error(resp, 409, 'version_conflict')
        self.assertIn('base_version=1', resp.json()['message'])
        # 7. export/import
        exported = self.get_api('api-graph-export', graph_id).json()
        self.assertEqual(exported['version'], 2)
        self.assertEqual(exported['graph_id'], graph_id)
        resp = self.post_api('api-import', {
            'graph': exported, 'target_graph_id': graph_id, 'base_version': 2,
        })
        self.assertEqual(resp.status_code, 201, resp.content[:400])
        self.assertEqual(resp.json()['version']['version'], 3)
        self.assertFalse(resp.json()['created'])
        resp = self.post_api('api-import', {'graph': exported, 'project': 999})
        self.assert_error(resp, 404, 'project_not_found')
        # 8. запуск версии 3 (задача Celery замокана — запуск остаётся queued)
        version = AgentGraphVersion.objects.get(graph_id=graph_id, version=3)
        resp = self.post_api('api-runs', {
            'graph_version': version.pk, 'input': {'query': 'Как оформить заявку?'},
        })
        self.assertEqual(resp.status_code, 201, resp.content[:400])
        run_data = resp.json()['run']
        self.assertEqual(run_data['status'], 'queued')
        self.assertEqual(run_data['graph_version'], 3)
        self.assertEqual(run_data['graph_id'], graph_id)
        run_id = run_data['id']
        # 9. список с фильтрами и детали
        listing = self.get_api('api-runs', status='queued', graph=graph_id).json()
        self.assertEqual([row['id'] for row in listing['runs']], [run_id])
        detail_run = self.get_api('api-run-detail', run_id).json()['run']
        self.assertEqual(detail_run['status'], 'queued')
        # 10. события по курсору
        page = self.get_api('api-run-events', run_id, after_seq=0, limit=50).json()
        self.assertEqual(page['status'], 'queued')
        self.assertFalse(page['is_terminal'])
        for key in ('run_id', 'events', 'next_after_seq', 'has_more'):
            self.assertIn(key, page)
        again = self.get_api(
            'api-run-events', run_id, after_seq=page['next_after_seq'], limit=50,
        ).json()
        self.assertEqual(again['events'], [])
        self.assertFalse(again['has_more'])
        # 11. трасса
        trace = self.get_api('api-run-trace', run_id).json()
        for key in ('run', 'spans', 'events', 'summary'):
            self.assertIn(key, trace)
        self.assertEqual(trace['run']['id'], run_id)
        self.assertEqual(trace['run']['status'], 'queued')
        # 12. отмена: 200; повторно 409; resume не paused → 409
        resp = self.post_api('api-run-cancel', None, run_id)
        self.assertEqual(resp.status_code, 200, resp.content[:400])
        self.assertEqual(resp.json()['run']['status'], 'cancelled')
        resp = self.post_api('api-run-cancel', None, run_id)
        self.assert_error(resp, 409, 'run_terminal')
        resp = self.post_api(
            'api-run-resume', {'decision': 'approve', 'comment': 'ок'}, run_id,
        )
        self.assert_error(resp, 409, 'run_not_paused')
        self.assertEqual(AgentRun.objects.get(pk=run_id).status, 'cancelled')
