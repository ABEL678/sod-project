"""Тесты сервиса, доступа и эндпоинта профиля агента должности (agent-config-contract)."""

from __future__ import annotations

import json
import threading
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.db import connections
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from agent_builder.domain.graph_schema import normalize_graph
from agent_builder.models import (
    AgentAuditLog,
    AgentGraph,
    AgentGraphVersion,
    AgentRun,
)
from agent_builder.services.errors import GraphVersionConflictError
from agent_builder.tests.graph_helpers import linear_graph
from institute.domain import access
from institute.domain.agent_profile import AgentConfigError, agent_config_revision
from institute.domain.attestation_models import PositionEmployment
from institute.domain.models import Position
from institute.domain.services import agent_profile as service
from institute.tests.ui_fixtures import make_superuser, make_user
from storage.domain.models import Company, UserProfile


def _position(code):
    return Position.objects.create(
        code=code,
        title='Должность (фикстура)',
        department='Отдел (фикстура)',
        primary_model='GigaChat-4-708B-A41',
        fallback_model='GigaChat-2-Max',
        tools=['calculator'],
        task_cost_limit=Decimal('150.00'),
        task_time_limit_seconds=1800,
        parallel_tasks=3,
    )


def _employment(position, company, owner):
    return PositionEmployment.objects.create(
        position=position,
        company=company,
        owner_user=owner,
        hired_by_label='Тест (фикстура)',
    )


def _graph(company, position, name='Граф агента (фикстура)', mutate=None):
    graph = AgentGraph.objects.create(
        company=company, position=position, name=name, mode='workflow',
    )
    document = normalize_graph(linear_graph())
    if mutate is not None:
        mutate(document)
    version = AgentGraphVersion.objects.create(
        graph=graph, version=1, graph_json=document,
    )
    return graph, version


@override_settings(AI_CHECKS_ENABLED=True)
class ProfileServiceBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(name='Компания профиля (фикстура)')
        cls.other = Company.objects.create(name='Чужая компания профиля')
        cls.viewer = make_user('prof-viewer', cls.company, 'viewer')
        cls.developer = make_user('prof-dev', cls.company, 'developer')
        cls.admin = make_user('prof-admin', cls.company, 'admin')
        cls.gip = make_user('prof-gip', cls.company, 'gip')
        cls.other_user = make_user('prof-other', cls.other, 'viewer')
        cls.no_company = make_user('prof-nocomp', cls.company, None)
        cls.root_no_company = make_superuser('prof-root-none')
        cls.root = make_superuser('prof-root-comp')
        # Сигнал привязывает нового superuser к первой компании — для
        # сценария «superuser без компании» обнуляем привязку явно.
        UserProfile.objects.filter(user=cls.root_no_company).update(company=None)
        UserProfile.objects.update_or_create(
            user=cls.root, defaults={'company': cls.company, 'role': 'admin'},
        )
        cls.pos_a = _position('PROF-POS-A')
        cls.pos_ng = _position('PROF-POS-NG')
        cls.pos_b = _position('PROF-POS-B')
        _employment(cls.pos_a, cls.company, cls.admin)
        _employment(cls.pos_ng, cls.company, cls.admin)
        _employment(cls.pos_b, cls.other, cls.other_user)
        cls.graph, cls.version = _graph(cls.company, cls.pos_a)

    def _doc(self, code='PROF-POS-A', user=None):
        return service.build_profile(
            code, company=self.company, user=user or self.admin,
        )


class ResolveAccessTests(ProfileServiceBase):
    def test_company_from_profile(self):
        company, role = service.resolve_profile_access(self.viewer)
        self.assertEqual(company.pk, self.company.pk)
        self.assertEqual(role, 'viewer')

    def test_no_company_raises_company_required(self):
        with self.assertRaises(AgentConfigError) as ctx:
            service.resolve_profile_access(self.no_company)
        self.assertEqual(ctx.exception.code, 'company_required')

    def test_superuser_with_company_full_rights(self):
        company, role = service.resolve_profile_access(self.root, write=True)
        self.assertEqual(company.pk, self.company.pk)
        self.assertEqual(role, 'admin')

    def test_superuser_without_company_company_required(self):
        with self.assertRaises(AgentConfigError) as ctx:
            service.resolve_profile_access(self.root_no_company)
        self.assertEqual(ctx.exception.code, 'company_required')

    def test_write_roles(self):
        for user in (self.viewer, self.developer):
            with self.assertRaises(AgentConfigError) as ctx:
                service.resolve_profile_access(user, write=True)
            self.assertEqual(ctx.exception.code, 'permission_denied')
        for user in (self.admin, self.gip):
            company, _role = service.resolve_profile_access(user, write=True)
            self.assertEqual(company.pk, self.company.pk)

    def test_no_panel_access_permission_denied(self):
        with patch.object(access, 'can_view_panel', return_value=False):
            with self.assertRaises(AgentConfigError) as ctx:
                service.resolve_profile_access(self.viewer)
        self.assertEqual(ctx.exception.code, 'permission_denied')


class BuildProfileTests(ProfileServiceBase):
    def test_document_with_graph(self):
        document = self._doc()
        self.assertEqual(document['apiVersion'], 'sod/v1')
        self.assertEqual(document['kind'], 'AgentProfile')
        spec = document['spec']
        self.assertEqual(spec['position'], 'PROF-POS-A')
        self.assertEqual(spec['title'], 'Должность (фикстура)')
        self.assertEqual(spec['model']['primary'], 'GigaChat-4-708B-A41')
        self.assertEqual(spec['tools'], ['calculator'])
        self.assertEqual(spec['task_limits']['cost'], '150.00')
        self.assertEqual(spec['task_limits']['time_seconds'], 1800)
        self.assertEqual(spec['task_limits']['parallel'], 3)
        self.assertEqual(spec['limits']['max_steps'], 20)
        self.assertEqual(
            document['observed']['graph'],
            {'id': self.graph.pk, 'version': 1},
        )
        self.assertEqual(
            document['configurationRevision'],
            agent_config_revision(spec),
        )

    def test_document_without_graph(self):
        document = self._doc('PROF-POS-NG')
        self.assertIsNone(document['spec']['limits'])
        self.assertEqual(
            document['observed'], {'graph': None, 'last_run': None},
        )

    def test_multiple_graphs_select_latest_updated(self):
        first = AgentGraph.objects.create(
            company=self.company, position=self.pos_a, name='Первый', mode='workflow',
        )
        AgentGraphVersion.objects.create(graph=first, version=1,
                                         graph_json=normalize_graph(linear_graph()))
        second = AgentGraph.objects.create(
            company=self.company, position=self.pos_a, name='Второй', mode='workflow',
        )
        AgentGraphVersion.objects.create(graph=second, version=1,
                                         graph_json=normalize_graph(linear_graph()))
        now = timezone.now()
        AgentGraph.objects.filter(pk=self.graph.pk).update(
            updated_at=now - timedelta(hours=2),
        )
        AgentGraph.objects.filter(pk=first.pk).update(
            updated_at=now - timedelta(hours=1),
        )
        AgentGraph.objects.filter(pk=second.pk).update(updated_at=now)
        document = self._doc()
        self.assertEqual(document['observed']['graph']['id'], second.pk)

    def test_observed_last_run_and_revision_stable(self):
        first_run = AgentRun.objects.create(
            company=self.company, graph_version=self.version,
            status=AgentRun.Status.SUCCEEDED, created_by=self.admin,
        )
        first_doc = self._doc()
        self.assertEqual(
            first_doc['observed']['last_run'],
            {'id': first_run.pk, 'status': 'succeeded'},
        )
        second_run = AgentRun.objects.create(
            company=self.company, graph_version=self.version,
            status=AgentRun.Status.FAILED, created_by=self.admin,
        )
        second_doc = self._doc()
        self.assertEqual(
            second_doc['observed']['last_run'],
            {'id': second_run.pk, 'status': 'failed'},
        )
        self.assertEqual(
            first_doc['configurationRevision'],
            second_doc['configurationRevision'],
        )

    def test_inaccessible_and_unknown_position(self):
        self.assertIsNone(self._doc('PROF-POS-B'))
        self.assertIsNone(self._doc('NO-SUCH-POSITION'))

    def test_graph_without_versions(self):
        graph = AgentGraph.objects.create(
            company=self.company, position=self.pos_ng, name='Пустой', mode='workflow',
        )
        document = self._doc('PROF-POS-NG')
        self.assertIsNone(document['spec']['limits'])
        self.assertEqual(
            document['observed']['graph'], {'id': graph.pk, 'version': None},
        )

    def test_limits_extensions_pass_parse(self):
        def mutate(document):
            document['settings']['custom_flag'] = True
        graph, _version = _graph(self.company, self.pos_ng, 'С расширением', mutate)
        document = self._doc('PROF-POS-NG')
        self.assertTrue(document['spec']['limits']['custom_flag'])
        self.assertEqual(document['observed']['graph']['id'], graph.pk)


class PatchProfileTests(ProfileServiceBase):
    def _apply(self, body, *, code='PROF-POS-A', user=None):
        return service.patch_profile(
            code, body, company=self.company, user=user or self.admin,
        )

    def _body(self, limits=None, code='PROF-POS-A', expected=None):
        document = self._doc(code)
        body = {
            'spec': {} if limits is None else {'limits': limits},
            'expectedConfigurationRevision': (
                document['configurationRevision'] if expected is None else expected
            ),
        }
        return document, body

    def test_successful_patch_creates_version_and_audit(self):
        document, body = self._body({'max_steps': 10})
        new_document = self._apply(body)
        self.assertEqual(new_document['spec']['limits']['max_steps'], 10)
        self.assertEqual(new_document['observed']['graph']['version'], 2)
        self.assertEqual(
            AgentGraphVersion.objects.filter(graph=self.graph).count(), 2,
        )
        log = AgentAuditLog.objects.get(action='agent_profile.patched')
        self.assertEqual(log.company_id, self.company.pk)
        self.assertEqual(log.actor_id, self.admin.pk)
        self.assertEqual(log.details['position_code'], 'PROF-POS-A')
        self.assertEqual(log.details['graph_id'], self.graph.pk)
        self.assertEqual(log.details['old_revision'], document['configurationRevision'])
        self.assertEqual(log.details['new_revision'], new_document['configurationRevision'])
        self.assertIn('max_steps', log.details['changed_keys'])

    def test_inherited_node_limit_updated_override_kept(self):
        def mutate(document):
            document['nodes'][1]['data']['timeout_ms'] = 1000
        graph, _version = _graph(
            self.company, self.pos_ng, 'Узлы (фикстура)', mutate,
        )
        document, body = self._body({'timeout_ms': 5000}, code='PROF-POS-NG')
        self._apply(body, code='PROF-POS-NG')
        version = graph.versions.order_by('-version').first()
        self.assertEqual(version.version, 2)
        data = {
            node['id']: node['data'] for node in version.graph_json['nodes']
        }
        self.assertEqual(data['llm_1']['timeout_ms'], 1000)
        self.assertEqual(data['start_1']['timeout_ms'], 5000)
        self.assertEqual(data['end_1']['timeout_ms'], 5000)

    def test_noop_empty_patch(self):
        document, _ = self._body(None)
        body = {'spec': {}, 'expectedConfigurationRevision': document['configurationRevision']}
        result = self._apply(body)
        self.assertEqual(
            result['configurationRevision'], document['configurationRevision'],
        )
        self.assertEqual(
            AgentGraphVersion.objects.filter(graph=self.graph).count(), 1,
        )
        self.assertFalse(AgentAuditLog.objects.exists())

    def test_noop_equal_values(self):
        document, body = self._body({'max_steps': 20})
        result = self._apply(body)
        self.assertEqual(
            result['configurationRevision'], document['configurationRevision'],
        )
        self.assertEqual(
            AgentGraphVersion.objects.filter(graph=self.graph).count(), 1,
        )
        self.assertFalse(AgentAuditLog.objects.exists())

    def test_limits_null_without_graph_checked_before_graph(self):
        document, body = self._body({'max_steps': 10}, code='PROF-POS-NG')
        body['spec'] = {'limits': None}
        with self.assertRaises(AgentConfigError) as ctx:
            self._apply(body, code='PROF-POS-NG')
        self.assertEqual(ctx.exception.code, 'null_not_allowed')

    def test_patch_limits_without_graph(self):
        _document, body = self._body({'max_steps': 10}, code='PROF-POS-NG')
        with self.assertRaises(AgentConfigError) as ctx:
            self._apply(body, code='PROF-POS-NG')
        self.assertEqual(ctx.exception.code, 'graph_not_bound')

    def test_graph_without_versions(self):
        graph = AgentGraph.objects.create(
            company=self.company, position=self.pos_ng, name='Пустой', mode='workflow',
        )
        _document, body = self._body({'max_steps': 10}, code='PROF-POS-NG')
        with self.assertRaises(AgentConfigError) as ctx:
            self._apply(body, code='PROF-POS-NG')
        self.assertEqual(ctx.exception.code, 'graph_version_missing')
        self.assertEqual(graph.versions.count(), 0)

    def test_stale_revision_conflict(self):
        _document, body = self._body({'max_steps': 10}, expected='0' * 64)
        with self.assertRaises(AgentConfigError) as ctx:
            self._apply(body)
        self.assertEqual(ctx.exception.code, 'revision_conflict')

    def test_invalid_limits(self):
        _document, body = self._body({'max_steps': -1})
        with self.assertRaises(AgentConfigError) as ctx:
            self._apply(body)
        self.assertEqual(ctx.exception.code, 'invalid_limit')
        _document, body = self._body({'max_stepz': 10})
        with self.assertRaises(AgentConfigError) as ctx:
            self._apply(body)
        self.assertEqual(ctx.exception.code, 'unknown_field')

    def test_other_company_and_unknown_position_not_found(self):
        body = {
            'spec': {'limits': {'max_steps': 10}},
            'expectedConfigurationRevision': '0' * 64,
        }
        with self.assertRaises(AgentConfigError) as ctx:
            self._apply(body, code='PROF-POS-B')
        self.assertEqual(ctx.exception.code, 'position_not_found')
        with self.assertRaises(AgentConfigError) as ctx:
            self._apply(body, code='NO-SUCH')
        self.assertEqual(ctx.exception.code, 'position_not_found')

    def test_concurrent_save_version_conflict_mapped(self):
        _document, body = self._body({'max_steps': 10})
        with patch.object(
            service.graph_service, 'save_version',
            side_effect=GraphVersionConflictError('конфликт версий'),
        ):
            with self.assertRaises(AgentConfigError) as ctx:
                self._apply(body)
        self.assertEqual(ctx.exception.code, 'revision_conflict')

    def test_latest_graph_selected_after_recheck(self):
        first = AgentGraph.objects.create(
            company=self.company, position=self.pos_a, name='Первый', mode='workflow',
        )
        AgentGraphVersion.objects.create(
            graph=first, version=1, graph_json=normalize_graph(linear_graph()),
        )
        second = AgentGraph.objects.create(
            company=self.company, position=self.pos_a, name='Второй', mode='workflow',
        )
        AgentGraphVersion.objects.create(
            graph=second, version=1, graph_json=normalize_graph(linear_graph()),
        )
        now = timezone.now()
        AgentGraph.objects.filter(pk=self.graph.pk).update(
            updated_at=now - timedelta(hours=2),
        )
        AgentGraph.objects.filter(pk=first.pk).update(
            updated_at=now - timedelta(hours=1),
        )
        AgentGraph.objects.filter(pk=second.pk).update(updated_at=now)
        document = self._doc()
        body = {
            'spec': {'limits': {'max_steps': 10}},
            'expectedConfigurationRevision': document['configurationRevision'],
        }
        self._apply(body)
        self.assertEqual(second.versions.order_by('-version').first().version, 2)
        self.assertEqual(first.versions.order_by('-version').first().version, 1)
        self.assertEqual(
            self.graph.versions.order_by('-version').first().version, 1,
        )


class ProfileViewTests(ProfileServiceBase):
    def setUp(self):
        self.url = reverse('institute:agent_profile', args=['PROF-POS-A'])

    def _client(self, user):
        client = Client()
        client.force_login(user)
        return client

    def _patch(self, client, body, *, url=None, **extra):
        return client.patch(
            url or self.url, data=json.dumps(body),
            content_type='application/json', **extra,
        )

    def test_flag_disabled_returns_404(self):
        client = self._client(self.admin)
        with self.settings(AI_CHECKS_ENABLED=False):
            response = client.get(self.url)
        self.assertEqual(response.status_code, 404)

    def test_anonymous_redirects(self):
        response = Client().get(self.url)
        self.assertEqual(response.status_code, 302)

    def test_no_company_returns_403_company_required(self):
        client = self._client(self.no_company)
        response = client.get(self.url)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['code'], 'company_required')

    def test_get_viewer_200(self):
        client = self._client(self.viewer)
        response = client.get(self.url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['apiVersion'], 'sod/v1')
        self.assertIn('configurationRevision', data)

    def test_patch_developer_403_permission_denied(self):
        client = self._client(self.developer)
        document = client.get(self.url).json()
        response = self._patch(client, {
            'spec': {'limits': {'max_steps': 10}},
            'expectedConfigurationRevision': document['configurationRevision'],
        })
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['code'], 'permission_denied')

    def test_patch_admin_and_gip_200(self):
        admin_client = self._client(self.admin)
        document = admin_client.get(self.url).json()
        response = self._patch(admin_client, {
            'spec': {'limits': {'max_steps': 10}},
            'expectedConfigurationRevision': document['configurationRevision'],
        })
        self.assertEqual(response.status_code, 200)
        updated = response.json()
        self.assertEqual(updated['spec']['limits']['max_steps'], 10)

        gip_client = self._client(self.gip)
        response = self._patch(gip_client, {
            'spec': {'limits': {'max_steps': 11}},
            'expectedConfigurationRevision': updated['configurationRevision'],
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['spec']['limits']['max_steps'], 11)

    def test_superuser_with_company_200_and_without_403(self):
        root_client = self._client(self.root)
        document = root_client.get(self.url).json()
        response = self._patch(root_client, {
            'spec': {'limits': {'max_steps': 10}},
            'expectedConfigurationRevision': document['configurationRevision'],
        })
        self.assertEqual(response.status_code, 200)
        without = self._client(self.root_no_company).get(self.url)
        self.assertEqual(without.status_code, 403)
        self.assertEqual(without.json()['code'], 'company_required')

    def test_csrf_required_for_patch(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        document = self._doc()
        response = self._patch(client, {
            'spec': {'limits': {'max_steps': 10}},
            'expectedConfigurationRevision': document['configurationRevision'],
        })
        self.assertEqual(response.status_code, 403)

    def test_invalid_json_400(self):
        client = self._client(self.admin)
        response = client.patch(
            self.url, data='not-json', content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'invalid_json')

    def test_unknown_and_foreign_position_404(self):
        client = self._client(self.admin)
        unknown = client.get(reverse('institute:agent_profile', args=['NO-SUCH']))
        self.assertEqual(unknown.status_code, 404)
        self.assertEqual(unknown.json()['code'], 'position_not_found')
        foreign = client.get(reverse('institute:agent_profile', args=['PROF-POS-B']))
        self.assertEqual(foreign.status_code, 404)

    def test_stale_revision_409_and_invalid_limit_422(self):
        client = self._client(self.admin)
        response = self._patch(client, {
            'spec': {'limits': {'max_steps': 10}},
            'expectedConfigurationRevision': '0' * 64,
        })
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['code'], 'revision_conflict')
        document = self._doc()
        response = self._patch(client, {
            'spec': {'limits': {'max_steps': -1}},
            'expectedConfigurationRevision': document['configurationRevision'],
        })
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()['code'], 'invalid_limit')

    def test_no_panel_access_403_permission_denied(self):
        client = self._client(self.viewer)
        with patch.object(access, 'can_view_panel', return_value=False):
            response = client.get(self.url)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['code'], 'permission_denied')


class ProfileConcurrencyTests(TransactionTestCase):
    def test_concurrent_patch_one_conflict(self):
        company = Company.objects.create(name='Компания конкурентности (фикстура)')
        admin = make_user('conc-admin', company, 'admin')
        position = _position('CONC-POS')
        _employment(position, company, admin)
        graph, _version = _graph(company, position)
        document = service.build_profile('CONC-POS', company=company, user=admin)
        revision = document['configurationRevision']
        results = []
        barrier = threading.Barrier(2)

        def worker(value):
            try:
                body = {
                    'spec': {'limits': {'max_steps': value}},
                    'expectedConfigurationRevision': revision,
                }
                barrier.wait(timeout=10)
                result = service.patch_profile(
                    'CONC-POS', body, company=company, user=admin,
                )
                results.append(('ok', result['configurationRevision']))
            except AgentConfigError as exc:
                results.append(('error', exc.code))
            except Exception as exc:  # pragma: no cover - диагностика
                results.append(('fail', repr(exc)))
            finally:
                connections.close_all()

        threads = [
            threading.Thread(target=worker, args=(value,))
            for value in (10, 11)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        ok = [item for item in results if item[0] == 'ok']
        errors = [item for item in results if item[0] == 'error']
        self.assertEqual(len(ok), 1, results)
        self.assertEqual(len(errors), 1, results)
        self.assertEqual(errors[0][1], 'revision_conflict')
        self.assertEqual(
            AgentGraphVersion.objects.filter(graph=graph).count(), 2,
        )
        self.assertEqual(
            AgentAuditLog.objects.filter(action='agent_profile.patched').count(), 1,
        )
