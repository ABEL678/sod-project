"""API-тесты прав и изоляции компаний (волна 6, шаг 6.2).

Матрица ролей: чтение — admin/gip/developer/viewer/manager/normocontrol/checker
своей компании; запись/запуск/отмена/resume — только admin/gip; contractor,
customer, group_leader — запрет 403; нет профиля/компании (в т.ч.
суперпользователь) — 403; чужой id → 404; подмена company_id игнорируется;
аноним → 302 на вход без данных.
"""

from __future__ import annotations

import json

from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client

from agent_builder.models import AgentGraph, AgentGraphVersion, AgentRun
from agent_builder.tests.api_helpers import APITestBase
from agent_builder.tests.graph_helpers import linear_graph
from storage.domain.models import UserProfile

READ_ROLES = ['admin', 'gip', 'developer', 'viewer', 'manager', 'normocontrol', 'checker']
WRITE_ROLES = ['admin', 'gip']
DENIED_ROLES = ['contractor', 'customer', 'group_leader']


class RoleMatrixBase(APITestBase):
    def login_role(self, role):
        user = self.make_user(f'role_{role}', self.company, role)
        self.client.force_login(user)
        return user


class GraphRoleTests(RoleMatrixBase):
    def test_graph_read_matrix(self):
        self.make_graph(name='A')
        for role in READ_ROLES:
            with self.subTest(role=role):
                self.login_role(role)
                resp = self.get_api('api-graphs')
                self.assertEqual(resp.status_code, 200, role)

    def test_graph_read_denied_roles(self):
        self.make_graph(name='A')
        for role in DENIED_ROLES:
            with self.subTest(role=role):
                self.login_role(role)
                resp = self.get_api('api-graphs')
                self.assert_error(resp, 403, 'permission_denied')

    def test_graph_write_only_admin_gip(self):
        for role in READ_ROLES:
            with self.subTest(role=role):
                self.login_role(role)
                before = AgentGraph.objects.count()
                resp = self.post_api('api-graphs', {
                    'name': 'R', 'graph': linear_graph(),
                })
                if role in WRITE_ROLES:
                    self.assertEqual(resp.status_code, 201, role)
                else:
                    self.assert_error(resp, 403, 'permission_denied')
                    self.assertEqual(AgentGraph.objects.count(), before)

    def test_version_save_only_admin_gip(self):
        graph = self.make_graph(name='A')
        for role in READ_ROLES:
            with self.subTest(role=role):
                self.login_role(role)
                before = graph.versions.count()
                resp = self.post_api('api-graph-versions', {
                    'graph_json': linear_graph(), 'base_version': before,
                }, graph.pk)
                if role in WRITE_ROLES:
                    self.assertEqual(resp.status_code, 201, role)
                else:
                    self.assert_error(resp, 403, 'permission_denied')
                    self.assertEqual(graph.versions.count(), before)

    def test_import_only_admin_gip(self):
        for role in READ_ROLES:
            with self.subTest(role=role):
                self.login_role(role)
                before = AgentGraph.objects.count()
                resp = self.post_api('api-import', {'graph': linear_graph()})
                if role in WRITE_ROLES:
                    self.assertEqual(resp.status_code, 201, role)
                else:
                    self.assert_error(resp, 403, 'permission_denied')
                    self.assertEqual(AgentGraph.objects.count(), before)

    def test_validate_allowed_for_read_roles(self):
        self.make_graph(name='A')
        for role in READ_ROLES:
            with self.subTest(role=role):
                self.login_role(role)
                resp = self.post_api('api-validate', {'graph_json': linear_graph()})
                self.assertEqual(resp.status_code, 200, role)


class RunRoleTests(RoleMatrixBase):
    def setUp(self):
        super().setUp()
        self.graph = self.make_graph(name='A')

    def test_run_create_only_admin_gip(self):
        version = self.graph.versions.get()
        for role in READ_ROLES:
            with self.subTest(role=role):
                self.login_role(role)
                before = AgentRun.objects.count()
                resp = self.post_api('api-runs', {
                    'graph_version': version.pk, 'input': {'q': 'x'},
                })
                if role in WRITE_ROLES:
                    self.assertEqual(resp.status_code, 201, role)
                else:
                    self.assert_error(resp, 403, 'permission_denied')
                    self.assertEqual(AgentRun.objects.count(), before)

    def test_run_read_matrix(self):
        run = self.make_run(self.graph)
        endpoints = ['api-run-detail', 'api-run-events', 'api-run-trace']
        for role in READ_ROLES:
            with self.subTest(role=role):
                self.login_role(role)
                for name in endpoints:
                    resp = self.get_api(name, run.pk)
                    self.assertEqual(resp.status_code, 200, (role, name))

    def test_run_read_denied_roles(self):
        run = self.make_run(self.graph)
        for role in DENIED_ROLES:
            with self.subTest(role=role):
                self.login_role(role)
                for name in ('api-run-detail', 'api-run-events', 'api-run-trace'):
                    resp = self.get_api(name, run.pk)
                    self.assert_error(resp, 403, 'permission_denied')

    def test_cancel_only_admin_gip(self):
        for role in READ_ROLES:
            with self.subTest(role=role):
                self.login_role(role)
                run = self.make_run(self.graph)
                resp = self.post_api('api-run-cancel', None, run.pk)
                if role in WRITE_ROLES:
                    self.assertEqual(resp.status_code, 200, role)
                else:
                    self.assert_error(resp, 403, 'permission_denied')
                    run.refresh_from_db()
                    self.assertEqual(run.status, 'queued')

    def test_resume_only_admin_gip(self):
        for role in READ_ROLES:
            with self.subTest(role=role):
                self.login_role(role)
                run = self.make_run(self.graph)
                resp = self.post_api('api-run-resume', {'decision': 'approve'}, run.pk)
                if role in WRITE_ROLES:
                    # право есть — отказ уже по статусу запуска (не paused_human)
                    self.assert_error(resp, 409, 'run_not_paused')
                else:
                    self.assert_error(resp, 403, 'permission_denied')
                    run.refresh_from_db()
                    self.assertEqual(run.status, 'queued')


class CompanyIsolationTests(APITestBase):
    def setUp(self):
        super().setUp()
        self.foreign_graph = self.make_graph(
            company=self.other_company, name='Чужой граф', user=self.other_admin,
        )
        self.foreign_run = self.make_run(
            self.foreign_graph, input={'secret': 'top-secret-input'},
        )

    def test_foreign_graph_endpoints_404(self):
        gid = self.foreign_graph.pk
        for name, args in (
            ('api-graph-detail', (gid,)),
            ('api-graph-versions', (gid,)),
            ('api-graph-export', (gid,)),
            ('api-graph-version', (gid, 1)),
        ):
            with self.subTest(name=name):
                resp = self.get_api(name, *args)
                self.assert_error(resp, 404, 'graph_not_found')
                self.assertNotIn('Чужой граф', resp.content.decode())

    def test_save_version_foreign_graph_404_no_version(self):
        resp = self.post_api('api-graph-versions', {
            'graph_json': linear_graph(), 'base_version': 1,
        }, self.foreign_graph.pk)
        self.assert_error(resp, 404, 'graph_not_found')
        self.assertEqual(self.foreign_graph.versions.count(), 1)

    def test_import_into_foreign_graph_404_no_version(self):
        resp = self.post_api('api-import', {
            'graph': linear_graph(), 'target_graph_id': self.foreign_graph.pk,
            'base_version': 1,
        })
        self.assert_error(resp, 404, 'graph_not_found')
        self.assertEqual(self.foreign_graph.versions.count(), 1)

    def test_run_create_foreign_version_404_no_run(self):
        version = self.foreign_graph.versions.get()
        before = AgentRun.objects.count()
        resp = self.post_api('api-runs', {'graph_version': version.pk, 'input': {}})
        self.assert_error(resp, 404, 'graph_version_not_found')
        resp2 = self.post_api('api-runs', {
            'graph': self.foreign_graph.pk, 'version': 1, 'input': {},
        })
        self.assert_error(resp2, 404, 'graph_version_not_found')
        self.assertEqual(AgentRun.objects.count(), before)

    def test_foreign_run_endpoints_404(self):
        rid = self.foreign_run.pk
        for name in ('api-run-detail', 'api-run-events', 'api-run-trace'):
            with self.subTest(name=name):
                resp = self.get_api(name, rid)
                self.assert_error(resp, 404, 'run_not_found')
                self.assertNotIn('top-secret-input', resp.content.decode())
        resp = self.post_api('api-run-cancel', None, rid)
        self.assert_error(resp, 404, 'run_not_found')
        resp = self.post_api('api-run-resume', {'decision': 'approve'}, rid)
        self.assert_error(resp, 404, 'run_not_found')
        self.foreign_run.refresh_from_db()
        self.assertEqual(self.foreign_run.status, 'queued')

    def test_foreign_ids_not_in_lists(self):
        self.make_graph(name='Свой')
        data = self.get_api('api-graphs').json()
        self.assertNotIn(self.foreign_graph.pk, {g['id'] for g in data['graphs']})
        data = self.get_api('api-runs').json()
        self.assertNotIn(self.foreign_run.pk, {r['id'] for r in data['runs']})
        resp = self.get_api('api-runs', graph=self.foreign_graph.pk)
        self.assert_error(resp, 404, 'graph_not_found')


class CompanySourceTests(APITestBase):
    def test_query_company_id_ignored_for_graph_list(self):
        self.make_graph(name='Свой')
        self.make_graph(
            company=self.other_company, name='Чужой', user=self.other_admin,
        )
        data = self.get_api('api-graphs', company_id=self.other_company.pk).json()
        self.assertEqual([row['name'] for row in data['graphs']], ['Свой'])

    def test_body_company_id_ignored_for_run_create(self):
        graph = self.make_graph()
        version = graph.versions.get()
        resp = self.post_api('api-runs', {
            'graph_version': version.pk, 'input': {},
            'company_id': self.other_company.pk,
            'company': self.other_company.pk,
        })
        self.assertEqual(resp.status_code, 201)
        run = AgentRun.objects.get(pk=resp.json()['run']['id'])
        self.assertEqual(run.company_id, self.company.pk)

    def test_body_company_id_ignored_for_import(self):
        resp = self.post_api('api-import', {
            'graph': linear_graph(), 'company_id': self.other_company.pk,
        })
        self.assertEqual(resp.status_code, 201)
        graph = AgentGraph.objects.get(pk=resp.json()['graph']['id'])
        self.assertEqual(graph.company_id, self.company.pk)

    def test_user_without_profile_403(self):
        user = User.objects.create_user(username='noprofile', password='x')
        self.client.force_login(user)
        self.assert_error(self.get_api('api-graphs'), 403, 'permission_denied')

    def test_superuser_without_profile_403(self):
        su = User.objects.create_superuser(
            username='root', password='x', email='root@example.com',
        )
        # сигнал storage привязывает суперпользователя к первой компании —
        # снимаем привязку, чтобы проверить «суперпользователь без компании»
        profile = UserProfile.objects.get(user=su)
        profile.company = None
        profile.save(update_fields=['company'])
        self.client.force_login(su)
        before = AgentGraph.objects.count()
        self.assert_error(self.get_api('api-graphs'), 403, 'permission_denied')
        resp = self.post_api('api-graphs', {'name': 'X', 'graph': linear_graph()})
        self.assert_error(resp, 403, 'permission_denied')
        self.assertEqual(AgentGraph.objects.count(), before)

    def test_superuser_without_company_403(self):
        su = User.objects.create_superuser(
            username='root2', password='x', email='root2@example.com',
        )
        profile = UserProfile.objects.get(user=su)
        profile.company = None
        profile.role = 'admin'
        profile.save(update_fields=['company', 'role'])
        self.client.force_login(su)
        self.assert_error(self.get_api('api-graphs'), 403, 'permission_denied')


class AnonymousAndCsrfTests(APITestBase):
    def setUp(self):
        super().setUp()
        self.graph = self.make_graph(name='Секретный граф')
        self.run = self.make_run(self.graph, input={'secret': 'top-secret-input'})
        self.client.logout()

    def test_anonymous_denied_without_data(self):
        cases = [
            ('get', 'api-graphs', (), None),
            ('post', 'api-graphs', (), {'name': 'X', 'graph': linear_graph()}),
            ('get', 'api-graph-detail', (self.graph.pk,), None),
            ('get', 'api-graph-versions', (self.graph.pk,), None),
            ('get', 'api-graph-export', (self.graph.pk,), None),
            ('post', 'api-import', (), {'graph': linear_graph()}),
            ('post', 'api-validate', (), {'graph_json': linear_graph()}),
            ('get', 'api-runs', (), None),
            ('post', 'api-runs', (), {'graph_version': 1}),
            ('get', 'api-run-detail', (self.run.pk,), None),
            ('post', 'api-run-cancel', (self.run.pk,), {}),
            ('post', 'api-run-resume', (self.run.pk,), {'decision': 'approve'}),
            ('get', 'api-run-events', (self.run.pk,), None),
            ('get', 'api-run-trace', (self.run.pk,), None),
        ]
        for method, name, args, payload in cases:
            with self.subTest(name=name, method=method):
                if method == 'get':
                    resp = self.get_api(name, *args)
                else:
                    resp = self.post_api(name, payload, *args)
                self.assertIn(resp.status_code, (302, 401), (name, resp.status_code))
                if resp.status_code == 302:
                    self.assertIn(settings.LOGIN_URL, resp['Location'])
                body = resp.content.decode()
                self.assertNotIn('Секретный граф', body)
                self.assertNotIn('top-secret-input', body)
        self.assertEqual(AgentGraph.objects.count(), 1)

    def test_anonymous_does_not_create_graph(self):
        resp = self.post_api('api-graphs', {'name': 'X', 'graph': linear_graph()})
        self.assertIn(resp.status_code, (302, 401))
        self.assertEqual(AgentGraph.objects.count(), 1)

    def test_csrf_required_for_unsafe_methods(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        before = AgentGraph.objects.count()
        resp = client.post(
            self.url('api-graphs'),
            data=json.dumps({'name': 'X', 'graph': linear_graph()}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 403)
        data = resp.json()
        self.assertIn('code', data)
        self.assertIn('issues', data)
        self.assertEqual(AgentGraph.objects.count(), before)
        self.assertEqual(client.get(self.url('api-graphs')).status_code, 200)

    def test_unknown_run_id_404(self):
        self.client.force_login(self.admin)
        self.assert_error(self.get_api('api-run-detail', 999999), 404, 'run_not_found')
        self.assert_error(self.get_api('api-run-events', 999999), 404, 'run_not_found')
        self.assert_error(self.get_api('api-run-trace', 999999), 404, 'run_not_found')
