"""Контрактные фикстуры К7 «Конструктор агентов» (волна 2.6, задача 7.1).

Общие JSON-фикстуры лежат в ``agent_builder/contracts/k7/`` (те же файлы и
``manifest.json`` с SHA-256 — в GIP ``backend/tests/fixtures/k7/``). Тесты
сверяют реальные ответы К7 (успех/ошибки/список/события/конфликт) с формой
фикстур: набор полей и типы значений на всех уровнях вложенности, плюс
стабильные значения (``schema_version``, ``code``, ``status``, ``reason``).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from external_api.tests.k7_test_base import (
    GRAPHS,
    K7TestBase,
    RUNS,
    VALIDATE,
    graph_url,
    run_payload,
    run_url,
)

SCHEMA_VERSION = 'agent-builder-v1'
CONTRACT_DIR = Path(__file__).resolve().parents[2] / 'agent_builder' / 'contracts' / 'k7'


def load_fixture(name):
    return json.loads((CONTRACT_DIR / name).read_text(encoding='utf-8'))


def fixture_sha256(path):
    """SHA-256 содержимого с нормализацией переводов строк (LF), чтобы
    autocrlf-выкладка на Windows не ломала сверку с manifest.json."""
    return hashlib.sha256(path.read_bytes().replace(b'\r\n', b'\n')).hexdigest()


def skeleton(value):
    """Рекурсивная форма JSON: ключи/порядок элементов и типы значений."""
    if isinstance(value, dict):
        return {key: skeleton(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [skeleton(item) for item in value]
    if isinstance(value, bool):
        return 'bool'
    if isinstance(value, int):
        return 'int'
    if isinstance(value, float):
        return 'float'
    if isinstance(value, str):
        return 'str'
    if value is None:
        return 'null'
    return type(value).__name__


class K7ContractFixtureTests(K7TestBase):
    def assert_matches_fixture(self, payload, name):
        fixture = load_fixture(name)
        self.assertEqual(skeleton(payload), skeleton(fixture),
                         f'Форма ответа разошлась с фикстурой {name}')
        return fixture

    # ── реестр фикстур ──
    def test_manifest_hashes_match_files(self):
        manifest = load_fixture('manifest.json')
        self.assertEqual(manifest['schema_version'], SCHEMA_VERSION)
        listed = manifest['files']
        actual = {path.name for path in CONTRACT_DIR.glob('*.json')} - {'manifest.json'}
        self.assertEqual(set(listed), actual)
        for name, digest in listed.items():
            self.assertEqual(fixture_sha256(CONTRACT_DIR / name), digest, name)

    def test_skeleton_detects_renamed_field(self):
        fixture = load_fixture('graph_list.response.json')
        mutated = json.loads(json.dumps(fixture))
        mutated['items'] = mutated.pop('graphs')
        self.assertNotEqual(skeleton(mutated), skeleton(fixture))

    # ── успешные ответы ──
    def test_graph_list_matches_fixture(self):
        response = self.get(GRAPHS)
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['schema_version'], SCHEMA_VERSION)
        fixture = self.assert_matches_fixture(payload, 'graph_list.response.json')
        self.assertEqual(payload['count'], len(payload['graphs']))
        self.assertEqual(fixture['schema_version'], SCHEMA_VERSION)

    def test_graph_detail_matches_fixture(self):
        response = self.get(graph_url(self.graph.pk))
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['schema_version'], SCHEMA_VERSION)
        self.assert_matches_fixture(payload, 'graph_detail.response.json')

    def test_validate_matches_fixtures(self):
        from agent_builder.tests.graph_helpers import linear_graph

        response = self.post(VALIDATE, {'graph_json': linear_graph()})
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload['valid'])
        self.assert_matches_fixture(payload, 'validate.response.json')
        response = self.post(VALIDATE, {'graph_json': {'schema_version': 1, 'id': 'x'}})
        self.assertEqual(response.status_code, 200)
        invalid = response.json()
        self.assertFalse(invalid['valid'])
        self.assert_matches_fixture(invalid, 'validate_invalid.response.json')

    def test_run_create_matches_request_and_response_fixtures(self):
        request_fixture = load_fixture('run_create.request.json')
        payload = json.loads(json.dumps(request_fixture))
        payload['graph_version'] = self.graph_version.pk
        self.assertEqual(skeleton(payload), skeleton(request_fixture))
        response = self.post(
            RUNS, payload, HTTP_IDEMPOTENCY_KEY='k7-contract-fixture-run',
        )
        self.assertEqual(response.status_code, 201, response.content[:500])
        created = response.json()
        self.assertEqual(created['schema_version'], SCHEMA_VERSION)
        self.assert_matches_fixture(created, 'run_create.response.json')
        run_id = created['run']['id']
        self.assertEqual(created['run']['context'], request_fixture['context'])

        detail = self.get(run_url(run_id))
        self.assertEqual(detail.status_code, 200)
        self.assert_matches_fixture(detail.json(), 'run_detail.response.json')

        listed = self.get(RUNS)
        self.assertEqual(listed.status_code, 200)
        data = listed.json()
        self.assertEqual(data['count'], len(data['runs']))
        self.assert_matches_fixture(data, 'run_list.response.json')
        self.assertEqual(data['runs'][0]['context'], request_fixture['context'])

    def test_events_match_fixture(self):
        paused = self.make_paused_run(
            project=self.project, source='gip', project_external_id='gip-project-a',
            actor_external_id='user-uuid-1', on_behalf_of='ivan@example.com',
        )
        response = self.get(run_url(paused.pk, 'events/'))
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['schema_version'], SCHEMA_VERSION)
        self.assert_matches_fixture(payload, 'events.response.json')
        self.assertEqual(payload['status'], 'paused_human')
        self.assertFalse(payload['is_terminal'])
        self.assertEqual(payload['next_after_seq'], payload['events'][-1]['seq'])

    def test_resume_matches_request_and_response_fixtures(self):
        paused = self.make_paused_run(
            project=self.project, source='gip', project_external_id='gip-project-a',
            actor_external_id='user-uuid-1', on_behalf_of='ivan@example.com',
        )
        payload = load_fixture('resume.request.json')
        response = self.post(run_url(paused.pk, 'resume/'), payload)
        self.assertEqual(response.status_code, 200, response.content[:500])
        data = response.json()
        self.assertEqual(data['schema_version'], SCHEMA_VERSION)
        self.assert_matches_fixture(data, 'resume.response.json')
        self.assertEqual(data['run']['context']['project_external_id'], 'gip-project-a')

    # ── ошибки ──
    def assert_error_fixture(self, response, status, name):
        fixture = load_fixture(name)
        self.assertEqual(response.status_code, status, response.content[:600])
        payload = response.json()
        self.assert_matches_fixture(payload, name)
        self.assertEqual(payload['status'], 'error')
        self.assertEqual(payload['code'], fixture['code'])
        if 'reason' in fixture.get('details', {}):
            self.assertEqual(payload['details']['reason'], fixture['details']['reason'])
        return payload

    def test_error_401_matches_fixture(self):
        self.assert_error_fixture(
            self.call('GET', GRAPHS, auth=False), 401,
            'error_401_unauthorized.response.json',
        )

    def test_error_403_matches_fixture(self):
        self.assert_error_fixture(
            self.call('POST', RUNS, run_payload(self.graph_version.pk),
                      token=self.read_raw, HTTP_IDEMPOTENCY_KEY='k7-403'),
            403, 'error_403_forbidden.response.json',
        )

    def test_error_404_matches_fixture(self):
        payload = self.assert_error_fixture(
            self.get(graph_url(999999)), 404,
            'error_404_graph_not_found.response.json',
        )
        self.assertEqual(payload['code'], 'graph_not_found')

    def test_error_409_idempotency_conflict_matches_fixture(self):
        key = 'k7-contract-idem'
        first = self.post(RUNS, run_payload(self.graph_version.pk), HTTP_IDEMPOTENCY_KEY=key)
        self.assertEqual(first.status_code, 201)
        second = self.post(
            RUNS, run_payload(self.graph_version.pk, input={'query': 'другое'}),
            HTTP_IDEMPOTENCY_KEY=key,
        )
        payload = self.assert_error_fixture(
            second, 409, 'error_409_idempotency_conflict.response.json',
        )
        self.assertEqual(payload['details']['reason'], 'idempotency_conflict')

    def test_error_409_state_conflict_matches_fixture(self):
        created = self.post(
            RUNS, run_payload(self.graph_version.pk), HTTP_IDEMPOTENCY_KEY='k7-contract-state',
        )
        run_id = created.json()['run']['id']
        payload = self.assert_error_fixture(
            self.post(run_url(run_id, 'resume/'), {'decision': 'approve'}),
            409, 'error_409_state_conflict.response.json',
        )
        self.assertEqual(payload['details']['reason'], 'run_not_paused')

    def test_error_422_validation_error_matches_fixture(self):
        payload = self.assert_error_fixture(
            self.post(RUNS, {'input': {}}, HTTP_IDEMPOTENCY_KEY='k7-contract-422'),
            422, 'error_422_validation_error.response.json',
        )
        self.assertEqual(payload['details']['reason'], 'graph_version_required')

    def test_error_422_invalid_graph_matches_fixture(self):
        payload = self.assert_error_fixture(
            self.post(GRAPHS, {'name': 'Плохой', 'graph': {'schema_version': 1, 'id': 'x'}}),
            422, 'error_422_invalid_graph.response.json',
        )
        self.assertEqual(payload['details']['reason'], 'invalid_graph')
        self.assertIsInstance(payload['errors'], list)

    def test_error_422_invalid_human_decision_matches_fixture(self):
        paused = self.make_paused_run(
            project=self.project, source='gip', project_external_id='gip-project-a',
            actor_external_id='user-uuid-1', on_behalf_of='ivan@example.com',
        )
        payload = self.assert_error_fixture(
            self.post(run_url(paused.pk, 'resume/'), {
                'decision': 'maybe', 'actor_external_id': 'user-uuid-1',
                'on_behalf_of': 'ivan@example.com',
            }),
            422, 'error_422_invalid_human_decision.response.json',
        )
        self.assertEqual(payload['details']['reason'], 'invalid_human_decision')
