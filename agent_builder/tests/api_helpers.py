"""Общие заготовки API-тестов agent_builder (волна 6).

Без сети и реальных LLM/инструментов: постановка Celery-задачи
``agent_builder.tasks.execute_run.delay`` замокана в ``setUp`` (eager не
исполняет задачу во время HTTP-запроса). Компании A/B, роли — через
``UserProfile`` (единственный источник компании в API).
"""

from __future__ import annotations

import json
from unittest.mock import patch
from urllib.parse import urlencode

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from agent_builder.models import AgentGraph, AgentGraphVersion, AgentRun
from agent_builder.tests.graph_helpers import linear_graph
from storage.domain.models import Company, Project, UserProfile


class APITestBase(TestCase):
    """Компании A/B, admin/viewer компании A, admin компании B, мок delay."""

    def setUp(self):
        self.company = Company.objects.create(name='Компания A')
        self.other_company = Company.objects.create(name='Компания B')
        self.admin = self.make_user('admin_a', self.company, 'admin')
        self.reader = self.make_user('viewer_a', self.company, 'viewer')
        self.other_admin = self.make_user('admin_b', self.other_company, 'admin')
        delay_patch = patch('agent_builder.tasks.execute_run.delay')
        self.delay = delay_patch.start()
        self.addCleanup(delay_patch.stop)
        self.client.force_login(self.admin)

    # ── данные ──
    def make_user(self, username, company, role):
        user = User.objects.create_user(username=username, password='x')
        # профиль создаётся сигналом storage при создании User — обновляем его
        profile = UserProfile.objects.get(user=user)
        profile.company = company
        profile.role = role
        profile.save(update_fields=['company', 'role'])
        return user

    def make_project(self, company=None, code='P1'):
        return Project.objects.create(
            company=company or self.company, code=code, name='Проект ' + code,
            created_by=self.admin,
        )

    def make_graph(self, company=None, name='Граф', graph_json=None, user=None):
        owner = company or self.company
        author = user or self.admin
        graph = AgentGraph.objects.create(
            company=owner, name=name, mode='workflow', created_by=author,
        )
        AgentGraphVersion.objects.create(
            graph=graph, version=1,
            graph_json=graph_json if graph_json is not None else linear_graph(),
            created_by=author,
        )
        return graph

    def add_version(self, graph, number, graph_json=None):
        return AgentGraphVersion.objects.create(
            graph=graph, version=number,
            graph_json=graph_json if graph_json is not None else linear_graph(),
            created_by=self.admin,
        )

    def make_run(self, graph=None, *, status=AgentRun.Status.QUEUED, **kwargs):
        graph = graph or self.make_graph()
        version = kwargs.pop(
            'version', graph.versions.order_by('-version').first(),
        )
        defaults = {
            'graph_version': version,
            'company': graph.company,
            'created_by': self.admin,
            'input': {'query': 'привет'},
            'state': {},
        }
        defaults.update(kwargs)
        return AgentRun.objects.create(status=status, **defaults)

    # ── HTTP ──
    def url(self, name, *args, **query):
        base = reverse(f'agent_builder:{name}', args=args)
        if query:
            return f'{base}?{urlencode(query)}'
        return base

    def get_api(self, name, *args, **query):
        return self.client.get(self.url(name, *args, **query))

    def post_api(self, name, payload=None, *args, **query):
        body = json.dumps(payload if payload is not None else {})
        return self.client.post(
            self.url(name, *args, **query), data=body,
            content_type='application/json',
        )

    def assert_error(self, response, status, code):
        """Ответ-ошибка единого формата ``{code, message, issues[]}``."""
        self.assertEqual(response.status_code, status, response.content[:400])
        self.assertEqual(
            response['Content-Type'].split(';')[0], 'application/json',
        )
        data = response.json()
        self.assertIn('code', data)
        self.assertIn('message', data)
        self.assertIsInstance(data['issues'], list)
        self.assertEqual(data['code'], code)
        self.assertIsInstance(data['message'], str)
        return data
