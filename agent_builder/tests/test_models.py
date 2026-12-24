"""Тесты моделей agent_builder (волна 2, шаги 2.1–2.3)."""

from decimal import Decimal

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.test import TestCase

from agent_builder.models import (
    AgentAuditLog,
    AgentGraph,
    AgentGraphVersion,
    AgentRun,
    AgentRunEvent,
    AgentTraceSpan,
)
from storage.domain.models import Company, Project


class AgentGraphModelTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания A')
        self.user = User.objects.create_user(username='author', password='x')
        self.project = Project.objects.create(
            company=self.company,
            code='P-1',
            name='Проект 1',
            status='active',
            created_by=self.user,
        )

    def _graph(self, **kwargs):
        defaults = {
            'company': self.company,
            'name': 'Чат-бот поддержки',
            'created_by': self.user,
        }
        defaults.update(kwargs)
        return AgentGraph.objects.create(**defaults)

    def test_graph_defaults(self):
        graph = self._graph()
        self.assertEqual(graph.mode, AgentGraph.Mode.WORKFLOW)
        self.assertEqual(graph.description, '')
        self.assertIsNone(graph.project)
        self.assertIsNotNone(graph.created_at)
        self.assertIsNotNone(graph.updated_at)
        self.assertEqual(str(graph), 'Чат-бот поддержки')

    def test_graph_modes(self):
        self.assertEqual(
            set(AgentGraph.Mode.values),
            {'workflow', 'agent', 'multi-agent'},
        )
        graph = self._graph(mode=AgentGraph.Mode.MULTI_AGENT, project=self.project)
        graph.refresh_from_db()
        self.assertEqual(graph.mode, 'multi-agent')
        self.assertEqual(graph.project, self.project)

    def test_graph_has_company_updated_index(self):
        fields = [tuple(index.fields) for index in AgentGraph._meta.indexes]
        self.assertIn(('company', 'updated_at'), fields)

    def test_version_create_and_str(self):
        graph = self._graph()
        version = AgentGraphVersion.objects.create(
            graph=graph,
            version=1,
            graph_json={'schema_version': 1, 'nodes': [], 'edges': []},
            created_by=self.user,
        )
        self.assertEqual(str(version), f'{graph.pk}:v1')
        self.assertEqual(version.graph_json['schema_version'], 1)
        self.assertIsNotNone(version.created_at)

    def test_version_unique_per_graph(self):
        graph = self._graph()
        AgentGraphVersion.objects.create(graph=graph, version=1, graph_json={})
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                AgentGraphVersion.objects.create(graph=graph, version=1, graph_json={})

    def test_same_version_number_allowed_for_different_graphs(self):
        first = self._graph(name='Граф 1')
        second = self._graph(name='Граф 2')
        AgentGraphVersion.objects.create(graph=first, version=1, graph_json={})
        AgentGraphVersion.objects.create(graph=second, version=1, graph_json={})
        self.assertEqual(AgentGraphVersion.objects.filter(version=1).count(), 2)

    def test_graph_delete_cascades_to_versions(self):
        graph = self._graph()
        AgentGraphVersion.objects.create(graph=graph, version=1, graph_json={})
        AgentGraphVersion.objects.create(graph=graph, version=2, graph_json={})
        graph.delete()
        self.assertEqual(AgentGraphVersion.objects.count(), 0)


class AgentRunModelTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания A')
        self.user = User.objects.create_user(username='runner', password='x')
        self.graph = AgentGraph.objects.create(
            company=self.company, name='Граф', created_by=self.user,
        )
        self.version = AgentGraphVersion.objects.create(
            graph=self.graph, version=1, graph_json={'schema_version': 1},
            created_by=self.user,
        )

    def _run(self, **kwargs):
        defaults = {
            'graph_version': self.version,
            'company': self.company,
            'created_by': self.user,
        }
        defaults.update(kwargs)
        return AgentRun.objects.create(**defaults)

    def test_run_defaults(self):
        run = self._run()
        self.assertEqual(run.status, 'queued')
        self.assertEqual(run.input, {})
        self.assertEqual(run.output, {})
        self.assertEqual(run.state, {})
        self.assertEqual(run.error_code, '')
        self.assertEqual(run.error_message, '')
        self.assertFalse(run.cancel_requested)
        self.assertEqual(run.tokens_in, 0)
        self.assertEqual(run.tokens_out, 0)
        self.assertIsNone(run.cost_estimate)
        self.assertIsNone(run.started_at)
        self.assertIsNone(run.finished_at)
        self.assertIsNone(run.heartbeat_at)
        self.assertIsNone(run.project)
        self.assertIsNotNone(run.created_at)
        self.assertIn('queued', str(run))

    def test_run_statuses(self):
        self.assertEqual(
            set(AgentRun.Status.values),
            {
                'queued', 'running', 'paused_human', 'succeeded',
                'failed', 'cancelled', 'budget_exceeded', 'guardrail_blocked',
            },
        )
        run = self._run(
            status='failed', error_code='no_matching_edge',
            error_message='нет перехода', input={'query': 'x'},
            output={'answer': 'y'}, state={'current_node': 'n1'},
            tokens_in=10, tokens_out=20,
            cost_estimate=Decimal('0.012345'), cancel_requested=True,
        )
        run.refresh_from_db()
        self.assertEqual(run.status, 'failed')
        self.assertEqual(run.error_code, 'no_matching_edge')
        self.assertEqual(run.input, {'query': 'x'})
        self.assertEqual(run.state, {'current_node': 'n1'})
        self.assertEqual(run.cost_estimate, Decimal('0.012345'))

    def test_event_sequence_unique_per_run(self):
        run = self._run()
        AgentRunEvent.objects.create(run=run, seq=1, type='run.started')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                AgentRunEvent.objects.create(run=run, seq=1, type='node.started')

    def test_same_seq_allowed_in_other_run(self):
        first = self._run()
        second = self._run()
        AgentRunEvent.objects.create(run=first, seq=1, type='run.started')
        AgentRunEvent.objects.create(run=second, seq=1, type='run.started')
        self.assertEqual(AgentRunEvent.objects.filter(seq=1).count(), 2)

    def test_run_delete_cascades_to_events(self):
        run = self._run()
        AgentRunEvent.objects.create(run=run, seq=1, type='run.started')
        AgentRunEvent.objects.create(run=run, seq=2, type='run.finished')
        run.delete()
        self.assertEqual(AgentRunEvent.objects.count(), 0)

    def test_graph_delete_preserves_run_and_events(self):
        run = self._run()
        event = AgentRunEvent.objects.create(run=run, seq=1, type='run.finished')
        self.graph.delete()
        self.assertFalse(AgentGraphVersion.objects.exists())
        run.refresh_from_db()
        self.assertIsNone(run.graph_version)
        self.assertEqual(run.company_id, self.company.pk)
        self.assertTrue(AgentRunEvent.objects.filter(pk=event.pk, run=run).exists())

    def test_graph_version_delete_sets_null_on_run(self):
        run = self._run()
        self.version.delete()
        run.refresh_from_db()
        self.assertIsNone(run.graph_version)

    def test_company_delete_cascades_to_runs(self):
        run = self._run()
        AgentRunEvent.objects.create(run=run, seq=1, type='run.started')
        self.company.delete()
        self.assertEqual(AgentRun.objects.count(), 0)
        self.assertEqual(AgentRunEvent.objects.count(), 0)


class AgentTraceAndAuditModelTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания A')
        self.user = User.objects.create_user(username='tracer', password='x')
        self.graph = AgentGraph.objects.create(
            company=self.company, name='Граф', created_by=self.user,
        )
        self.version = AgentGraphVersion.objects.create(
            graph=self.graph, version=1, graph_json={'schema_version': 1},
        )
        self.run = AgentRun.objects.create(
            graph_version=self.version, company=self.company,
            created_by=self.user,
        )

    def _span(self, **kwargs):
        defaults = {
            'run': self.run, 'kind': AgentTraceSpan.Kind.NODE,
            'name': 'node-1', 'node_id': 'n1',
        }
        defaults.update(kwargs)
        return AgentTraceSpan.objects.create(**defaults)

    def test_span_defaults_and_kinds(self):
        span = self._span()
        self.assertEqual(span.status, 'ok')
        self.assertIsNotNone(span.started_at)
        self.assertIsNone(span.ended_at)
        self.assertIsNone(span.duration_ms)
        self.assertEqual(span.model, '')
        self.assertEqual(span.tokens_in, 0)
        self.assertEqual(span.tokens_out, 0)
        self.assertEqual(span.meta, {})
        self.assertIsNone(span.parent)
        self.assertEqual(
            set(AgentTraceSpan.Kind.values),
            {'node', 'llm', 'tool', 'guardrail', 'human'},
        )

    def test_span_parent_children_hierarchy(self):
        root = self._span()
        llm = self._span(
            parent=root, kind='llm', name='llm-call', node_id='n2',
            model='gpt-x', tokens_in=5, tokens_out=7, duration_ms=120,
            meta={'safe': True},
        )
        tool = self._span(parent=root, kind='tool', name='search', node_id='n2')
        self.assertEqual(set(root.children.values_list('pk', flat=True)), {llm.pk, tool.pk})
        self.assertEqual(llm.parent, root)
        self.assertEqual(tool.parent, root)
        self.assertEqual(llm.meta, {'safe': True})

    def test_span_index_on_run_and_started_at(self):
        fields = [tuple(index.fields) for index in AgentTraceSpan._meta.indexes]
        self.assertIn(('run', 'started_at'), fields)

    def test_run_delete_cascades_to_spans_including_children(self):
        root = self._span()
        self._span(parent=root, kind='llm', name='llm-call')
        self.run.delete()
        self.assertEqual(AgentTraceSpan.objects.count(), 0)

    def test_audit_record_and_run_delete_preserves_audit(self):
        audit = AgentAuditLog.objects.create(
            company=self.company, run=self.run, actor=self.user,
            action='guardrail_triggered',
            details={'rule': 'injection_defense', 'node_id': 'n1'},
        )
        self.assertIsNotNone(audit.created_at)
        self.run.delete()
        audit.refresh_from_db()
        self.assertIsNone(audit.run)
        self.assertEqual(audit.action, 'guardrail_triggered')
        self.assertEqual(audit.details['rule'], 'injection_defense')
        self.assertEqual(audit.company_id, self.company.pk)

    def test_audit_actor_delete_sets_null(self):
        audit = AgentAuditLog.objects.create(
            company=self.company, action='human_approved', actor=self.user,
        )
        self.user.delete()
        audit.refresh_from_db()
        self.assertIsNone(audit.actor)

    def test_graph_delete_preserves_traces_and_audit(self):
        root = self._span()
        self._span(parent=root, kind='tool', name='calculator')
        audit = AgentAuditLog.objects.create(
            company=self.company, run=self.run, action='run_finished',
        )
        AgentRunEvent.objects.create(run=self.run, seq=1, type='run.finished')
        self.graph.delete()
        self.assertEqual(AgentRun.objects.filter(pk=self.run.pk).count(), 1)
        self.assertEqual(AgentTraceSpan.objects.filter(run=self.run).count(), 2)
        self.assertEqual(AgentRunEvent.objects.filter(run=self.run).count(), 1)
        self.assertTrue(AgentAuditLog.objects.filter(pk=audit.pk).exists())

    def test_company_delete_cascades_to_audit(self):
        AgentAuditLog.objects.create(company=self.company, action='run_deleted')
        self.company.delete()
        self.assertEqual(AgentAuditLog.objects.count(), 0)
