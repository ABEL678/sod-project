"""Контрактные тесты внешнего API К7 «Конструктор агентов» (волна 2.1B).

Маршруты ``/api/v1/agent-builder/*`` по ``docs/SPINE_CONTRACTS_K7_AGENT_BUILDER.md``:
scopes, компания из токена, чужие id → 404, графы/шаблоны/validate,
идемпотентность ``POST runs/``, контекст и проект по реестру, курсор событий,
трасса без секретов, cancel/resume и аудит внешних действий.
"""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta

from django.utils import timezone

from agent_builder.models import (
    AgentAuditLog, AgentGraph, AgentGraphVersion, AgentRun, AgentRunEvent,
    AgentTraceSpan,
)
from agent_builder.tests.graph_helpers import linear_graph
from external_api.models import AgentRunIdempotency
from external_api.tests.k7_test_base import (
    GRAPHS, RUNS, TEMPLATES, VALIDATE, K7TestBase, graph_url, run_payload, run_url,
)

SECRET = 'sk-abcdef1234567890'
BEARER_SECRET = 'Bearer abcdef1234567890secret'


class K7AuthScopeTests(K7TestBase):
    def test_no_token_401_unauthorized(self):
        resp = self.get(GRAPHS, auth=False)
        self.assert_error(resp, 401, 'unauthorized')

    def test_bad_token_401(self):
        resp = self.get(GRAPHS, token='nope')
        self.assert_error(resp, 401, 'unauthorized')

    def test_missing_scope_403_forbidden(self):
        other, raw = self.make_token(self.company, self.owner, ['tasks:read'], 'k7narrow')
        for method, path, payload in (
            ('GET', GRAPHS, None), ('POST', GRAPHS, {'name': 'x', 'graph': linear_graph()}),
            ('POST', VALIDATE, {'graph_json': linear_graph()}),
            ('POST', RUNS, run_payload(self.graph_version.pk)),
            ('POST', run_url(self.graph.pk), {}),
            ('POST', run_url(self.graph.pk, 'cancel/'), {}),
        ):
            with self.subTest(method=method, path=path):
                resp = self.call(method, path, payload, token=raw)
                self.assert_error(resp, 403, 'forbidden')

    def test_read_scope_cannot_write_or_run(self):
        self.assertEqual(self.get(GRAPHS, token=self.read_raw).status_code, 200)
        self.assertEqual(self.get(TEMPLATES, token=self.read_raw).status_code, 200)
        self.assert_error(self.post(GRAPHS, {'name': 'x', 'graph': linear_graph()},
                                    token=self.read_raw), 403, 'forbidden')
        self.assert_error(self.put(graph_url(self.graph.pk), {}, token=self.read_raw),
                          403, 'forbidden')
        self.assert_error(self.post(VALIDATE, {'graph_json': linear_graph()},
                                    token=self.read_raw), 403, 'forbidden')
        self.assert_error(self.post(RUNS, run_payload(self.graph_version.pk),
                                    token=self.read_raw), 403, 'forbidden')

    def test_run_scope_only_runs_and_cancels(self):
        run_token, raw = self.make_token(self.company, self.owner, ['agent:run'], 'k7run')
        self.assert_error(self.get(GRAPHS, token=raw), 403, 'forbidden')
        resp = self.post(RUNS, run_payload(self.graph_version.pk), token=raw,
                         HTTP_IDEMPOTENCY_KEY='run-scope-1')
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assert_error(self.post(run_url(run_token.pk, 'resume/'), {'decision': 'approve'},
                                    token=raw), 403, 'forbidden')

    def test_resume_scope_only_resumes(self):
        _tok, raw = self.make_token(self.company, self.owner, ['agent:resume'], 'k7res')
        self.assert_error(self.get(RUNS, token=raw), 403, 'forbidden')
        run = self.make_paused_run()
        self.assert_error(self.post(run_url(run.pk, 'cancel/'), {}, token=raw),
                          403, 'forbidden')


class K7GraphReadTests(K7TestBase):
    def test_list_graphs_only_own_company_and_ignores_company_id(self):
        resp = self.get(f'{GRAPHS}?company_id={self.other_company.pk}')
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()
        self.assertEqual(data['schema_version'], 'agent-builder-v1')
        self.assertEqual(data['count'], 1)
        card = data['graphs'][0]
        self.assertEqual(card['id'], self.graph.pk)
        self.assertEqual(card['current_version'], 1)
        self.assertEqual(card['versions_count'], 1)
        self.assertNotIn('created_by', card)

    def test_graph_detail_has_version_and_graph_json(self):
        resp = self.get(graph_url(self.graph.pk))
        self.assertEqual(resp.status_code, 200, resp.content)
        graph = resp.json()['graph']
        self.assertEqual(graph['version'], 1)
        self.assertEqual(graph['graph_json']['mode'], 'workflow')
        self.assertEqual(len(graph['graph_json']['nodes']), 3)

    def test_graph_detail_requested_version_and_unknown(self):
        v2 = AgentGraphVersion.objects.create(
            graph=self.graph, version=2, graph_json=linear_graph(),
        )
        resp = self.get(graph_url(self.graph.pk) + '?version=2')
        self.assertEqual(resp.json()['graph']['version'], 2)
        self.assertEqual(resp.json()['graph']['current_version'], 2)
        self.assertEqual(resp.json()['graph']['versions_count'], 2)
        self.assert_error(self.get(graph_url(self.graph.pk) + '?version=9'),
                          404, 'graph_version_not_found')
        self.assert_error(self.get(graph_url(self.graph.pk) + '?version=abc'),
                          422, 'validation_error')
        self.assertEqual(v2.version, 2)

    def test_foreign_and_unknown_graph_404(self):
        self.assert_error(self.get(graph_url(self.other_graph.pk)), 404, 'graph_not_found')
        self.assert_error(self.get(graph_url(999999)), 404, 'graph_not_found')
        self.assert_error(self.get(graph_url('abc')), 404, 'graph_not_found')

    def test_templates_global_builtin_only(self):
        resp = self.get(TEMPLATES)
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()
        # Контракт ответа не изменился: те же три ключа верхнего уровня.
        self.assertEqual(set(data), {'schema_version', 'templates', 'count'})
        self.assertEqual(data['schema_version'], 'agent-builder-v1')
        self.assertGreaterEqual(data['count'], 3)
        self.assertEqual(data['count'], len(data['templates']))
        # Волна 2: 3 файловых builtin-шаблона + 24 шаблона должностей института.
        self.assertEqual(data['count'], 27)
        names = {item['name'] for item in data['templates']}
        self.assertIn('RAG-агент', names)
        builtin_ids = {
            item['id'] for item in data['templates']
            if item['id'].startswith('builtin:')
        }
        self.assertEqual(builtin_ids, {
            'builtin:support-bot', 'builtin:rag-agent', 'builtin:human-approval',
        })
        institute = [
            item for item in data['templates']
            if item['id'].startswith('institute:')
        ]
        self.assertEqual(len(institute), 24)
        for item in data['templates']:
            with self.subTest(template=item['id']):
                self.assertTrue(item['builtin'])
                self.assertTrue(
                    item['id'].startswith(('builtin:', 'institute:')),
                )
                required = {
                    'id', 'name', 'description', 'mode', 'builtin', 'graph_json',
                }
                self.assertTrue(required.issubset(item))
                self.assertEqual(
                    set(item) - required, set() if item['id'].startswith('builtin:') else {'metadata'},
                )
                self.assertEqual(item['graph_json']['schema_version'], 1)
                # Утечка чужой компании: ни имени, ни ссылок на компанию в
                # шаблоне. Голое вхождение числа pk проверять нельзя — pk
                # (напр. 80) совпадает с координатой узла "x": 80.
                dump = json.dumps(item, ensure_ascii=False)
                self.assertNotIn(self.other_company.name, dump)
                self.assertNotIn(f'"company": {self.other_company.pk}', dump)
                self.assertNotIn(f'"company_id": {self.other_company.pk}', dump)
        for item in institute:
            self.assertEqual(
                item['metadata']['position_code'],
                item['id'][len('institute:'):],
            )
        # Паритет каталога СОД ↔ К7: все должности матрицы с навыками, и только они.
        from institute.domain.services.agent_catalog import SKILLS_BY_POSITION
        expected = {
            f'institute:{code}' for code, skills in SKILLS_BY_POSITION.items() if skills
        }
        self.assertEqual({item['id'] for item in institute}, expected)


class K7GraphWriteTests(K7TestBase):
    def test_create_graph_company_from_token_and_audit(self):
        payload = {
            'name': 'Новый граф', 'description': 'описание', 'mode': 'agent',
            'project': self.project.pk, 'company_id': self.other_company.pk,
            'graph': linear_graph(),
        }
        resp = self.post(GRAPHS, payload)
        self.assertEqual(resp.status_code, 201, resp.content)
        data = resp.json()
        self.assertEqual(data['schema_version'], 'agent-builder-v1')
        graph = AgentGraph.objects.get(name='Новый граф')
        self.assertEqual(graph.company_id, self.company.pk)
        self.assertEqual(graph.mode, 'agent')
        self.assertEqual(data['graph']['id'], graph.pk)
        self.assertEqual(data['graph']['version'], 1)
        self.assertEqual(graph.versions.count(), 1)
        log = AgentAuditLog.objects.get(action='agent.graph.create')
        self.assertEqual(log.company_id, self.company.pk)
        self.assertIsNone(log.actor_id)
        self.assertIsNone(log.run_id)
        self.assertEqual(log.details['object'], {'type': 'graph', 'id': graph.pk, 'version': 1})
        self.assertEqual(log.details['token_id'], self.full_token.pk)
        self.assertEqual(log.details['token_prefix'], self.full_token.token_prefix)
        self.assertNotIn(self.full_raw, json.dumps(log.details, ensure_ascii=False))

    def test_create_graph_invalid_422_invalid_graph_issues_and_no_audit(self):
        bad = linear_graph()
        bad['nodes'] = [n for n in bad['nodes'] if n['type'] != 'end']
        resp = self.post(GRAPHS, {'name': 'Плохой', 'graph': bad})
        data = self.assert_error(resp, 422, 'invalid_graph')
        self.assertIsInstance(data['errors'], list)
        self.assertTrue(data['errors'])
        self.assertEqual(data['errors'][0]['severity'], 'error')
        self.assertFalse(AgentGraph.objects.filter(name='Плохой').exists())
        self.assertFalse(AgentAuditLog.objects.filter(action='agent.graph.create').exists())

    def test_create_graph_schema_errors(self):
        self.assert_error(self.post(GRAPHS, {'graph': linear_graph()}),
                          422, 'validation_error')
        self.assert_error(self.post(GRAPHS, {'name': 'x'}),
                          422, 'validation_error')
        self.assert_error(self.post(GRAPHS, {'name': 'x', 'mode': 'nope',
                                             'graph': linear_graph()}),
                          422, 'validation_error')

    def test_put_graph_new_version_and_conflict(self):
        resp = self.put(graph_url(self.graph.pk), {
            'graph_json': linear_graph(), 'base_version': 1,
        })
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['version'], 2)
        self.assertEqual(self.graph.versions.count(), 2)
        self.assertEqual(resp.json()['graph']['current_version'], 2)
        log = AgentAuditLog.objects.get(action='agent.graph.update')
        self.assertEqual(log.details['object'], {'type': 'graph', 'id': self.graph.pk, 'version': 2})
        conflict = self.put(graph_url(self.graph.pk), {
            'graph_json': linear_graph(), 'base_version': 1,
        })
        data = self.assert_error(conflict, 409, 'state_conflict', reason='version_conflict')
        self.assertEqual(data['details']['current_version'], 2)
        self.assertEqual(self.graph.versions.count(), 2)
        self.assertEqual(AgentAuditLog.objects.filter(action='agent.graph.update').count(), 1)

    def test_put_foreign_graph_404_and_schema_422(self):
        self.assert_error(self.put(graph_url(self.other_graph.pk), {
            'graph_json': linear_graph(), 'base_version': 1,
        }), 404, 'graph_not_found')
        self.assert_error(self.put(graph_url(self.graph.pk), {'graph_json': linear_graph()}),
                          422, 'validation_error')
        self.assertEqual(self.other_graph.versions.count(), 1)


class K7ValidateTests(K7TestBase):
    def test_validate_valid_and_invalid_without_saving(self):
        graphs_before = AgentGraph.objects.count()
        resp = self.post(VALIDATE, {'graph_json': linear_graph()})
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()
        self.assertEqual(data['schema_version'], 'agent-builder-v1')
        self.assertTrue(data['valid'])
        self.assertEqual(data['errors'], [])
        bad = linear_graph()
        bad['nodes'].append({'id': 'x', 'type': 'nope', 'data': {}})
        resp = self.post(VALIDATE, {'graph_json': bad})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(resp.json()['valid'])
        self.assertTrue(resp.json()['errors'])
        self.assertEqual(AgentGraph.objects.count(), graphs_before)
        log = AgentAuditLog.objects.last()
        self.assertEqual(log.action, 'agent.validate')
        self.assertEqual(log.details['object'], {'type': 'graph', 'id': None})
        self.assertEqual(log.details['token_id'], self.full_token.pk)


class K7RunCreateTests(K7TestBase):
    def test_create_run_with_context_and_project_from_registry(self):
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.post(RUNS, run_payload(self.graph_version.pk),
                             HTTP_IDEMPOTENCY_KEY='k7-key-1')
        self.assertEqual(resp.status_code, 201, resp.content)
        data = resp.json()
        self.assertEqual(data['schema_version'], 'agent-builder-v1')
        run = AgentRun.objects.get()
        self.assertEqual(data['run']['id'], run.pk)
        self.assertEqual(run.source, 'gip')
        self.assertEqual(run.project_id, self.project.pk)
        self.assertEqual(run.project_external_id, 'gip-project-a')
        self.assertEqual(run.actor_external_id, 'user-uuid-1')
        self.assertEqual(run.on_behalf_of, 'ivan@example.com')
        self.assertEqual(run.status, 'queued')
        self.assertEqual(run.created_by_id, None)
        self.assertEqual(data['run']['context'], {
            'source': 'gip', 'project_external_id': 'gip-project-a',
            'actor_external_id': 'user-uuid-1', 'on_behalf_of': 'ivan@example.com',
        })
        self.assertEqual(self.delay.call_count, 1)
        log = AgentAuditLog.objects.get(action='agent.run.create')
        self.assertEqual(log.run_id, run.pk)
        self.assertEqual(log.company_id, self.company.pk)
        self.assertIsNone(log.actor_id)
        details = log.details
        self.assertEqual(details['object'], {'type': 'run', 'id': run.pk})
        self.assertEqual(details['token_id'], self.full_token.pk)
        self.assertEqual(details['token_prefix'], self.full_token.token_prefix)
        self.assertEqual(details['source'], 'gip')
        self.assertEqual(details['actor_external_id'], 'user-uuid-1')
        self.assertEqual(details['on_behalf_of'], 'ivan@example.com')
        self.assertEqual(details['project_external_id'], 'gip-project-a')
        self.assertEqual(details['idempotency_key_hash'],
                         hashlib.sha256(b'k7-key-1').hexdigest())
        dump = json.dumps(details, ensure_ascii=False)
        self.assertNotIn('k7-key-1', dump)
        self.assertNotIn(self.full_raw, dump)

    def test_context_absent_is_sod_and_project_of_graph(self):
        resp = self.post(RUNS, {'graph_version': self.graph_version.pk},
                         HTTP_IDEMPOTENCY_KEY='k7-key-sod')
        self.assertEqual(resp.status_code, 201, resp.content)
        run = AgentRun.objects.get()
        self.assertEqual(run.source, 'sod')
        self.assertEqual(run.project_id, self.project.pk)
        self.assertEqual(resp.json()['run']['context']['source'], 'sod')

    def test_graph_plus_version_selector(self):
        resp = self.post(RUNS, {'graph': self.graph.pk, 'version': 1,
                                'input': {'query': 'x'}},
                         HTTP_IDEMPOTENCY_KEY='k7-key-pair')
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(AgentRun.objects.count(), 1)

    def test_missing_idempotency_key_422(self):
        data = self.assert_error(self.post(RUNS, run_payload(self.graph_version.pk)),
                                 422, 'validation_error',
                                 reason='idempotency_key_required')
        self.assertEqual(data['details']['field'], 'Idempotency-Key')
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_too_long_idempotency_key_422_payload_rejected(self):
        resp = self.post(RUNS, run_payload(self.graph_version.pk),
                         HTTP_IDEMPOTENCY_KEY='k' * 101)
        self.assert_error(resp, 422, 'payload_rejected')
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_unknown_source_422_validation_error(self):
        payload = run_payload(self.graph_version.pk)
        payload['context'] = {'source': 'crm', 'project_external_id': 'gip-project-a'}
        data = self.assert_error(self.post(RUNS, payload, HTTP_IDEMPOTENCY_KEY='k7-bad-src'),
                                 422, 'validation_error', reason='invalid_source')
        self.assertEqual(data['details']['field'], 'context.source')
        self.assertIn('context.source', data['errors'])
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_context_rules(self):
        cases = [
            ({'source': 'gip'}, 'project_external_id_required'),
            ({'source': 'sod', 'project_external_id': 'gip-project-a'},
             'project_external_id_not_allowed'),
            ({'source': 'gip', 'project_external_id': 'x', 'extra': 1},
             'unknown_context_field'),
            ({'source': 'gip', 'project_external_id': 'x' * 101}, 'invalid_context'),
            ({'source': 'gip', 'project_external_id': 'x', 'on_behalf_of': 5},
             'invalid_context'),
        ]
        for ctx, reason in cases:
            with self.subTest(reason=reason):
                payload = run_payload(self.graph_version.pk, context=ctx)
                data = self.assert_error(
                    self.post(RUNS, payload, HTTP_IDEMPOTENCY_KEY=f'k7-ctx-{reason}'),
                    422, 'validation_error', reason=reason,
                )
                self.assertEqual(data['status'], 'error')
        self.assert_error(self.post(RUNS, run_payload(self.graph_version.pk,
                                                      context='nope'),
                                    HTTP_IDEMPOTENCY_KEY='k7-ctx-str'),
                          422, 'validation_error')
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_project_not_found_cases(self):
        other_registry = self.registry(self.other_project, 'gip-only-b')
        self.registry(self.project, 'gip-inactive', is_active=False)
        self.registry(self.project, 'gip-issue', object_type='issue')
        for external_id in ('gip-missing', 'gip-only-b', 'gip-inactive', 'gip-issue'):
            with self.subTest(external_id=external_id):
                payload = run_payload(self.graph_version.pk, context={
                    'source': 'gip', 'project_external_id': external_id,
                })
                self.assert_error(
                    self.post(RUNS, payload, HTTP_IDEMPOTENCY_KEY=f'k7-pnf-{external_id}'),
                    404, 'project_not_found',
                )
        self.assertTrue(other_registry.is_active)
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_graph_version_not_found_and_schema_errors(self):
        for version in (self.other_version.pk, 999999):
            with self.subTest(version=version):
                self.assert_error(
                    self.post(RUNS, run_payload(version),
                              HTTP_IDEMPOTENCY_KEY=f'k7-nf-{version}'),
                    404, 'graph_version_not_found',
                )
        self.assert_error(self.post(RUNS, {'input': {}}, HTTP_IDEMPOTENCY_KEY='k7-nosel'),
                          422, 'validation_error', reason='graph_version_required')
        self.assert_error(self.post(RUNS, run_payload('abc'), HTTP_IDEMPOTENCY_KEY='k7-badvert'),
                          422, 'validation_error')
        self.assert_error(self.post(RUNS, run_payload(self.graph_version.pk, input=[1]),
                                    HTTP_IDEMPOTENCY_KEY='k7-badinput'),
                          422, 'validation_error')
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_invalid_graph_on_run_422_no_audit(self):
        bad = linear_graph()
        bad['nodes'] = [n for n in bad['nodes'] if n['type'] != 'end']
        graph = self.make_graph(self.company, self.owner, name='Плохой', graph_json=bad)
        version = graph.versions.get(version=1)
        data = self.assert_error(
            self.post(RUNS, {'graph_version': version.pk}, HTTP_IDEMPOTENCY_KEY='k7-badgraph'),
            422, 'invalid_graph',
        )
        self.assertIsInstance(data['errors'], list)
        self.assertTrue(data['errors'])
        self.assertEqual(AgentRun.objects.count(), 0)
        self.assertEqual(AgentAuditLog.objects.count(), 0)

    def test_company_id_in_body_ignored(self):
        payload = run_payload(self.graph_version.pk, company_id=self.other_company.pk)
        payload['context'] = {'source': 'gip', 'project_external_id': 'gip-project-a'}
        resp = self.post(RUNS, payload, HTTP_IDEMPOTENCY_KEY='k7-key-company')
        self.assertEqual(resp.status_code, 201, resp.content)
        run = AgentRun.objects.get()
        self.assertEqual(run.company_id, self.company.pk)
        self.assertEqual(run.project_id, self.project.pk)


class K7RunIdempotencyTests(K7TestBase):
    def test_repeat_same_key_same_body_returns_same_run(self):
        payload = run_payload(self.graph_version.pk)
        with self.captureOnCommitCallbacks(execute=True):
            first = self.post(RUNS, payload, HTTP_IDEMPOTENCY_KEY='k7-idem-1')
        self.assertEqual(first.status_code, 201, first.content)
        second = self.post(RUNS, payload, HTTP_IDEMPOTENCY_KEY='k7-idem-1')
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(second.json()['schema_version'], 'agent-builder-v1')
        self.assertEqual(second.json()['run']['id'], first.json()['run']['id'])
        self.assertEqual(AgentRun.objects.count(), 1)
        self.assertEqual(AgentRunIdempotency.objects.count(), 1)
        self.assertEqual(self.delay.call_count, 1)
        self.assertEqual(AgentAuditLog.objects.filter(action='agent.run.create').count(), 1)

    def test_repeat_same_key_other_body_409_conflict(self):
        payload = run_payload(self.graph_version.pk)
        first = self.post(RUNS, payload, HTTP_IDEMPOTENCY_KEY='k7-idem-2')
        self.assertEqual(first.status_code, 201, first.content)
        changed = run_payload(self.graph_version.pk, input={'query': 'другой вход'})
        self.assert_error(
            self.post(RUNS, changed, HTTP_IDEMPOTENCY_KEY='k7-idem-2'),
            409, 'idempotency_conflict',
        )
        changed_ctx = run_payload(self.graph_version.pk)
        changed_ctx['context']['actor_external_id'] = 'user-2'
        self.assert_error(
            self.post(RUNS, changed_ctx, HTTP_IDEMPOTENCY_KEY='k7-idem-2'),
            409, 'idempotency_conflict',
        )
        self.assertEqual(AgentRun.objects.count(), 1)
        self.assertEqual(AgentAuditLog.objects.filter(action='agent.run.create').count(), 1)

    def test_key_scoped_by_company_and_route(self):
        payload = run_payload(self.graph_version.pk)
        first = self.post(RUNS, payload, HTTP_IDEMPOTENCY_KEY='shared-key')
        self.assertEqual(first.status_code, 201, first.content)
        other_payload = {'graph_version': self.other_version.pk, 'input': {}}
        second = self.post(RUNS, other_payload, token=self.other_raw,
                           HTTP_IDEMPOTENCY_KEY='shared-key')
        self.assertEqual(second.status_code, 201, second.content)
        self.assertNotEqual(first.json()['run']['id'], second.json()['run']['id'])
        self.assertEqual(AgentRun.objects.count(), 2)
        third = self.post(RUNS, payload, HTTP_IDEMPOTENCY_KEY='shared-key')
        self.assertEqual(third.status_code, 200, third.content)
        self.assertEqual(third.json()['run']['id'], first.json()['run']['id'])

    def test_expired_window_allows_new_run_with_same_key(self):
        payload = run_payload(self.graph_version.pk)
        first = self.post(RUNS, payload, HTTP_IDEMPOTENCY_KEY='k7-old')
        self.assertEqual(first.status_code, 201, first.content)
        AgentRunIdempotency.objects.update(created_at=timezone.now() - timedelta(hours=25))
        second = self.post(RUNS, payload, HTTP_IDEMPOTENCY_KEY='k7-old')
        self.assertEqual(second.status_code, 201, second.content)
        self.assertNotEqual(first.json()['run']['id'], second.json()['run']['id'])
        self.assertEqual(AgentRun.objects.count(), 2)
        self.assertEqual(AgentRunIdempotency.objects.count(), 1)

    def test_new_key_same_body_creates_second_run(self):
        payload = run_payload(self.graph_version.pk)
        self.assertEqual(self.post(RUNS, payload, HTTP_IDEMPOTENCY_KEY='k7-a').status_code, 201)
        self.assertEqual(self.post(RUNS, payload, HTTP_IDEMPOTENCY_KEY='k7-b').status_code, 201)
        self.assertEqual(AgentRun.objects.count(), 2)


class K7RunObservationTests(K7TestBase):
    def test_list_runs_filters_and_isolation(self):
        run_a = self.make_run()
        self.make_run(self.other_graph, status='succeeded')
        resp = self.get(RUNS)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['count'], 1)
        self.assertEqual(resp.json()['runs'][0]['id'], run_a.pk)
        self.assertEqual(resp.json()['runs'][0]['context']['source'], 'sod')
        self.assertEqual(self.get(f'{RUNS}?status=queued').json()['count'], 1)
        self.assertEqual(self.get(f'{RUNS}?status=succeeded').json()['count'], 0)
        self.assertEqual(self.get(f'{RUNS}?graph={self.graph.pk}').json()['count'], 1)
        self.assert_error(self.get(f'{RUNS}?status=nope'), 422, 'validation_error')
        self.assert_error(self.get(f'{RUNS}?graph=abc'), 422, 'validation_error')
        self.assert_error(self.get(f'{RUNS}?graph={self.other_graph.pk}'),
                          404, 'graph_not_found')

    def test_run_detail_foreign_404(self):
        run = self.make_run()
        foreign = self.make_run(self.other_graph)
        resp = self.get(run_url(run.pk))
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()
        self.assertEqual(data['run']['id'], run.pk)
        self.assertEqual(data['schema_version'], 'agent-builder-v1')
        self.assert_error(self.get(run_url(foreign.pk)), 404, 'run_not_found')
        self.assert_error(self.get(run_url(999999)), 404, 'run_not_found')
        self.assert_error(self.get(run_url('abc')), 404, 'run_not_found')

    def test_events_cursor_pagination_and_repeat(self):
        run = self.make_run()
        for seq in (1, 2, 3, 4, 5):
            AgentRunEvent.objects.create(
                run=run, seq=seq, type='node.started',
                payload={'seq': seq, 'api_key': SECRET, 'note': f'Authorization: {BEARER_SECRET}'},
            )
        page1 = self.get(run_url(run.pk, 'events/') + '?after_seq=0&limit=2')
        self.assertEqual(page1.status_code, 200, page1.content)
        data = page1.json()
        self.assertEqual(data['schema_version'], 'agent-builder-v1')
        self.assertEqual(data['run_id'], run.pk)
        self.assertEqual(data['status'], 'queued')
        self.assertFalse(data['is_terminal'])
        self.assertEqual([e['seq'] for e in data['events']], [1, 2])
        self.assertEqual(data['next_after_seq'], 2)
        self.assertTrue(data['has_more'])
        self.assertNotIn(SECRET, page1.content.decode())
        self.assertNotIn('abcdef1234567890secret', page1.content.decode())
        self.assertEqual(data['events'][0]['payload']['api_key'], '***')
        repeat = self.get(run_url(run.pk, 'events/') + '?after_seq=0&limit=2').json()
        self.assertEqual(repeat['events'], data['events'])
        self.assertEqual(repeat['next_after_seq'], 2)
        page2 = self.get(run_url(run.pk, 'events/') + f"?after_seq={data['next_after_seq']}&limit=2").json()
        self.assertEqual([e['seq'] for e in page2['events']], [3, 4])
        self.assertEqual(page2['next_after_seq'], 4)
        self.assertTrue(page2['has_more'])
        page3 = self.get(run_url(run.pk, 'events/') + '?after_seq=4&limit=2').json()
        self.assertEqual([e['seq'] for e in page3['events']], [5])
        self.assertEqual(page3['next_after_seq'], 5)
        self.assertFalse(page3['has_more'])
        empty = self.get(run_url(run.pk, 'events/') + '?after_seq=5').json()
        self.assertEqual(empty['events'], [])
        self.assertEqual(empty['next_after_seq'], 5)
        self.assertFalse(empty['has_more'])

    def test_events_terminal_flag_and_invalid_cursor(self):
        run = self.make_run(status='succeeded')
        data = self.get(run_url(run.pk, 'events/')).json()
        self.assertTrue(data['is_terminal'])
        self.assert_error(self.get(run_url(run.pk, 'events/') + '?after_seq=-1'),
                          422, 'validation_error')
        self.assert_error(self.get(run_url(run.pk, 'events/') + '?after_seq=abc'),
                          422, 'validation_error')
        self.assert_error(self.get(run_url(run.pk, 'events/') + '?limit=0'),
                          422, 'validation_error')
        self.assert_error(self.get(run_url(run.pk, 'events/') + '?limit=100000'),
                          422, 'validation_error')

    def test_events_and_trace_foreign_404(self):
        foreign = self.make_run(self.other_graph)
        for suffix in ('events/', 'trace/'):
            with self.subTest(suffix=suffix):
                self.assert_error(self.get(run_url(foreign.pk, suffix)),
                                  404, 'run_not_found')

    def test_trace_masked_without_secrets_or_llm_texts(self):
        run = self.make_run(
            status='succeeded',
            input={'query': 'x', 'api_key': SECRET},
            output={'answer': 'ok', 'password': 'secret-password'},
        )
        AgentRunEvent.objects.create(
            run=run, seq=1, type='node.started', payload={'api_key': SECRET},
        )
        AgentTraceSpan.objects.create(
            run=run, node_id='llm_1', kind='llm', name='llm_1', model='gigachat',
            meta={'api_key': SECRET, 'note': f'Authorization: {BEARER_SECRET}',
                  'tokens_in': 10, 'prompt_text': 'не хранится рантаймом'},
            tokens_in=10, tokens_out=5, duration_ms=12,
        )
        resp = self.get(run_url(run.pk, 'trace/'))
        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.content.decode()
        data = resp.json()
        self.assertEqual(data['schema_version'], 'agent-builder-v1')
        self.assertEqual(data['run_id'], run.pk)
        self.assertEqual(data['run']['status'], 'succeeded')
        self.assertEqual(len(data['spans']), 1)
        self.assertEqual(data['spans'][0]['kind'], 'llm')
        self.assertEqual(data['spans'][0]['meta']['api_key'], '***')
        self.assertEqual(data['events'][0]['payload']['api_key'], '***')
        self.assertIn('summary', data)
        self.assertNotIn(SECRET, body)
        self.assertNotIn('abcdef1234567890secret', body)
        self.assertNotIn('secret-password', body)
        # input/output запуска в трассе не отдаются вовсе
        self.assertNotIn('"input"', body)
        self.assertNotIn('"output"', body)


class K7RunCancelResumeTests(K7TestBase):
    def test_cancel_active_run_and_audit(self):
        run = self.make_run(status='running')
        resp = self.post(run_url(run.pk, 'cancel/'), {
            'actor_external_id': 'user-uuid-9', 'on_behalf_of': 'ivan@example.com',
        })
        self.assertEqual(resp.status_code, 200, resp.content)
        run.refresh_from_db()
        self.assertEqual(run.status, 'cancelled')
        self.assertTrue(run.cancel_requested)
        self.assertEqual(resp.json()['run']['status'], 'cancelled')
        log = AgentAuditLog.objects.get(action='agent.run.cancel')
        self.assertEqual(log.run_id, run.pk)
        self.assertIsNone(log.actor_id)
        self.assertEqual(log.details['object'], {'type': 'run', 'id': run.pk})
        self.assertEqual(log.details['actor_external_id'], 'user-uuid-9')
        self.assertEqual(log.details['on_behalf_of'], 'ivan@example.com')
        self.assertEqual(log.details['token_id'], self.full_token.pk)

    def test_cancel_terminal_409_state_conflict(self):
        run = self.make_run(status='succeeded')
        data = self.assert_error(self.post(run_url(run.pk, 'cancel/'), {}),
                                 409, 'state_conflict', reason='run_terminal')
        self.assertEqual(data['status'], 'error')
        run.refresh_from_db()
        self.assertEqual(run.status, 'succeeded')
        self.assertFalse(AgentAuditLog.objects.filter(action='agent.run.cancel').exists())

    def test_cancel_foreign_or_unknown_404(self):
        foreign = self.make_run(self.other_graph, status='running')
        self.assert_error(self.post(run_url(foreign.pk, 'cancel/'), {}),
                          404, 'run_not_found')
        self.assert_error(self.post(run_url(999999, 'cancel/'), {}),
                          404, 'run_not_found')

    def test_resume_approve_running_and_audit(self):
        run = self.make_paused_run()
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.post(run_url(run.pk, 'resume/'), {
                'decision': 'approve', 'comment': 'согласовано',
                'actor_external_id': 'user-uuid-9', 'on_behalf_of': 'ivan@example.com',
            })
        self.assertEqual(resp.status_code, 200, resp.content)
        run.refresh_from_db()
        self.assertEqual(run.status, 'running')
        self.assertEqual(resp.json()['run']['status'], 'running')
        self.assertEqual(self.delay.call_count, 1)
        event = AgentRunEvent.objects.filter(run=run, type='human.decision').get()
        self.assertEqual(event.payload['decision'], 'approve')
        self.assertEqual(event.payload['actor'], 'ivan@example.com')
        log = AgentAuditLog.objects.get(action='agent.run.resume')
        self.assertEqual(log.run_id, run.pk)
        self.assertIsNone(log.actor_id)
        self.assertEqual(log.details['decision'], 'approve')
        self.assertEqual(log.details['object'], {'type': 'run', 'id': run.pk})
        self.assertEqual(log.details['actor_external_id'], 'user-uuid-9')
        self.assertEqual(log.details['on_behalf_of'], 'ivan@example.com')
        self.assertEqual(log.details['source'], 'sod')
        self.assertEqual(log.details['token_id'], self.full_token.pk)

    def test_resume_reject_failed(self):
        run = self.make_paused_run()
        resp = self.post(run_url(run.pk, 'resume/'), {'decision': 'reject'})
        self.assertEqual(resp.status_code, 200, resp.content)
        run.refresh_from_db()
        self.assertEqual(run.status, 'failed')
        self.assertEqual(run.error_code, 'human_rejected')
        self.assertEqual(AgentAuditLog.objects.get(action='agent.run.resume').details['decision'], 'reject')

    def test_resume_edit_with_and_without_data(self):
        run = self.make_paused_run()
        self.assert_error(self.post(run_url(run.pk, 'resume/'), {'decision': 'edit'}),
                          422, 'validation_error', reason='invalid_human_decision')
        run.refresh_from_db()
        self.assertEqual(run.status, 'paused_human')
        resp = self.post(run_url(run.pk, 'resume/'), {
            'decision': 'edit', 'data': {'draft': 'исправлено'},
        })
        self.assertEqual(resp.status_code, 200, resp.content)
        run.refresh_from_db()
        self.assertEqual(run.status, 'running')
        self.assertEqual(run.state['vars']['last_output'], {'draft': 'исправлено'})

    def test_resume_bad_decision_422(self):
        run = self.make_paused_run()
        self.assert_error(self.post(run_url(run.pk, 'resume/'), {'decision': 'maybe'}),
                          422, 'validation_error', reason='invalid_human_decision')
        self.assert_error(self.post(run_url(run.pk, 'resume/'), {'decision': 'approve',
                                                                'comment': 'x' * 501}),
                          422, 'validation_error')
        run.refresh_from_db()
        self.assertEqual(run.status, 'paused_human')

    def test_resume_not_paused_409_state_conflict(self):
        run = self.make_run(status='running')
        data = self.assert_error(self.post(run_url(run.pk, 'resume/'),
                                           {'decision': 'approve'}),
                                 409, 'state_conflict', reason='run_not_paused')
        self.assertEqual(data['status'], 'error')
        run.refresh_from_db()
        self.assertEqual(run.status, 'running')

    def test_resume_timeout_409_human_timeout(self):
        run = self.make_paused_run()
        run.heartbeat_at = timezone.now() - timedelta(hours=2)
        run.save(update_fields=['heartbeat_at'])
        AgentRunEvent.objects.filter(run=run).update(
            created_at=timezone.now() - timedelta(hours=2),
        )
        data = self.assert_error(self.post(run_url(run.pk, 'resume/'),
                                           {'decision': 'approve'}),
                                 409, 'human_timeout', reason='human_timeout')
        self.assertEqual(data['status'], 'error')
        run.refresh_from_db()
        self.assertEqual(run.status, 'failed')
        self.assertEqual(run.error_code, 'human_timeout')
        self.assertTrue(AgentAuditLog.objects.filter(
            action='agent.run.resume', run=run,
        ).exists())

    def test_resume_foreign_404(self):
        foreign = self.make_paused_run(graph=self.other_graph)
        self.assert_error(self.post(run_url(foreign.pk, 'resume/'), {'decision': 'approve'}),
                          404, 'run_not_found')
        foreign.refresh_from_db()
        self.assertEqual(foreign.status, 'paused_human')


class K7AuditPrivacyTests(K7TestBase):
    def test_audit_masks_on_behalf_of_secret_and_never_stores_token(self):
        payload = run_payload(self.graph_version.pk)
        payload['context']['on_behalf_of'] = f'Authorization: {BEARER_SECRET}'
        resp = self.post(RUNS, payload, HTTP_IDEMPOTENCY_KEY='k7-audit-1')
        self.assertEqual(resp.status_code, 201, resp.content)
        log = AgentAuditLog.objects.get(action='agent.run.create')
        dump = json.dumps(log.details, ensure_ascii=False)
        self.assertNotIn('abcdef1234567890secret', dump)
        self.assertNotIn(self.full_token.token_hash, dump)
        self.assertNotIn('Bearer abcdef', dump)
        self.assertIn('***', log.details['on_behalf_of'])
        self.assertEqual(log.details['token_id'], self.full_token.pk)

    def test_audit_actions_completeness(self):
        self.post(GRAPHS, {'name': 'Аудит-граф', 'graph': linear_graph()})
        graph = AgentGraph.objects.get(name='Аудит-граф')
        self.put(graph_url(graph.pk), {'graph_json': linear_graph(), 'base_version': 1})
        self.post(VALIDATE, {'graph_json': linear_graph()})
        resp = self.post(RUNS, run_payload(self.graph_version.pk), HTTP_IDEMPOTENCY_KEY='k7-a-2')
        run = AgentRun.objects.get(pk=resp.json()['run']['id'])
        self.post(run_url(run.pk, 'cancel/'), {'actor_external_id': 'u1'})
        paused = self.make_paused_run()
        self.post(run_url(paused.pk, 'resume/'), {'decision': 'approve',
                                                  'actor_external_id': 'u2'})
        actions = {
            a for a in AgentAuditLog.objects.values_list('action', flat=True)
            if a.startswith('agent.')
        }
        self.assertEqual(actions, {
            'agent.graph.create', 'agent.graph.update', 'agent.validate',
            'agent.run.create', 'agent.run.cancel', 'agent.run.resume',
        })
        for log in AgentAuditLog.objects.filter(action__startswith='agent.'):
            self.assertEqual(log.company_id, self.company.pk)
            self.assertIsNone(log.actor_id)
            self.assertIn('token_id', log.details)
            self.assertIn('token_prefix', log.details)
            self.assertIn('object', log.details)
            dump = json.dumps(log.details, ensure_ascii=False)
            self.assertNotIn(self.full_raw, dump)
            self.assertNotIn(self.full_token.token_hash, dump)
