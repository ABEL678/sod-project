"""Тесты админки agent_builder (волна 2, шаг 2.6).

Суперпользователь: списки и детали открываются; запуски/события/трассы/
аудит/версии не добавляются, не изменяются и не удаляются.
"""

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from agent_builder.models import (
    AgentAuditLog,
    AgentGraph,
    AgentGraphVersion,
    AgentRun,
    AgentRunEvent,
    AgentTraceSpan,
)
from storage.domain.models import Company

READONLY_MODELS = (
    'agentrun',
    'agentrunevent',
    'agenttracespan',
    'agentauditlog',
    'agentgraphversion',
)


class AgentBuilderAdminTests(TestCase):
    def setUp(self):
        self.root = User.objects.create_superuser(
            username='admin', email='admin@example.com', password='pw',
        )
        self.client.force_login(self.root)
        self.company = Company.objects.create(name='Компания A')
        self.graph = AgentGraph.objects.create(
            company=self.company, name='Граф', created_by=self.root,
        )
        self.version = AgentGraphVersion.objects.create(
            graph=self.graph, version=1, graph_json={'schema_version': 1},
        )
        self.run = AgentRun.objects.create(
            graph_version=self.version, company=self.company,
        )
        self.event = AgentRunEvent.objects.create(
            run=self.run, seq=1, type='run.started', payload={'node_id': 'n1'},
        )
        self.span = AgentTraceSpan.objects.create(
            run=self.run, kind='node', name='node-1', node_id='n1',
        )
        self.audit = AgentAuditLog.objects.create(
            company=self.company, run=self.run, action='guardrail_triggered',
        )
        self.objects = {
            'agentrun': self.run,
            'agentrunevent': self.event,
            'agenttracespan': self.span,
            'agentauditlog': self.audit,
            'agentgraphversion': self.version,
        }

    def test_changelists_open_for_superuser(self):
        for model_name in ('agentgraph',) + READONLY_MODELS:
            with self.subTest(model=model_name):
                url = reverse(f'admin:agent_builder_{model_name}_changelist')
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_detail_pages_open_readonly(self):
        for model_name in READONLY_MODELS:
            with self.subTest(model=model_name):
                obj = self.objects[model_name]
                url = reverse(f'admin:agent_builder_{model_name}_change', args=[obj.pk])
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, obj)

    def test_change_post_rejected_for_event_and_span(self):
        event_url = reverse(
            'admin:agent_builder_agentrunevent_change', args=[self.event.pk],
        )
        response = self.client.post(event_url, {'seq': 99, 'type': 'hacked'})
        self.assertEqual(response.status_code, 403)
        self.event.refresh_from_db()
        self.assertEqual(self.event.seq, 1)
        self.assertEqual(self.event.type, 'run.started')

        span_url = reverse(
            'admin:agent_builder_agenttracespan_change', args=[self.span.pk],
        )
        response = self.client.post(span_url, {'name': 'hacked', 'status': 'error'})
        self.assertEqual(response.status_code, 403)
        self.span.refresh_from_db()
        self.assertEqual(self.span.name, 'node-1')
        self.assertEqual(self.span.status, 'ok')

    def test_change_post_rejected_for_run_audit_version(self):
        run_url = reverse('admin:agent_builder_agentrun_change', args=[self.run.pk])
        response = self.client.post(run_url, {'status': 'succeeded'})
        self.assertEqual(response.status_code, 403)
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, 'queued')

        audit_url = reverse(
            'admin:agent_builder_agentauditlog_change', args=[self.audit.pk],
        )
        response = self.client.post(audit_url, {'action': 'hacked'})
        self.assertEqual(response.status_code, 403)
        self.audit.refresh_from_db()
        self.assertEqual(self.audit.action, 'guardrail_triggered')

        version_url = reverse(
            'admin:agent_builder_agentgraphversion_change', args=[self.version.pk],
        )
        response = self.client.post(version_url, {'version': 5})
        self.assertEqual(response.status_code, 403)
        self.version.refresh_from_db()
        self.assertEqual(self.version.version, 1)

    def test_add_view_forbidden(self):
        for model_name in READONLY_MODELS:
            with self.subTest(model=model_name):
                url = reverse(f'admin:agent_builder_{model_name}_add')
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_delete_view_forbidden(self):
        for model_name in READONLY_MODELS:
            with self.subTest(model=model_name):
                obj = self.objects[model_name]
                url = reverse(
                    f'admin:agent_builder_{model_name}_delete', args=[obj.pk],
                )
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.client.post(url, {'post': 'yes'}).status_code, 403)
                self.assertTrue(type(obj).objects.filter(pk=obj.pk).exists())

    def test_bulk_delete_action_not_available(self):
        url = reverse('admin:agent_builder_agentrunevent_changelist')
        response = self.client.post(url, {
            'action': 'delete_selected',
            '_selected_action': [str(self.event.pk)],
            'select_across': '0',
            'index': '0',
        })
        self.assertIn(response.status_code, (200, 302))
        self.assertTrue(AgentRunEvent.objects.filter(pk=self.event.pk).exists())

    def test_graph_admin_is_editable(self):
        url = reverse('admin:agent_builder_agentgraph_change', args=[self.graph.pk])
        response = self.client.post(url, {
            'company': self.company.pk,
            'name': 'Новое имя',
            'description': '',
            'mode': 'agent',
            'created_by': self.root.pk,
        })
        self.assertEqual(response.status_code, 302)
        self.graph.refresh_from_db()
        self.assertEqual(self.graph.name, 'Новое имя')
        self.assertEqual(self.graph.mode, 'agent')
