"""Тесты моделей agent_builder (волна 2, шаги 2.1–2.3)."""

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.test import TestCase

from agent_builder.models import AgentGraph, AgentGraphVersion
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
