"""Общая заготовка тестов К7 «Конструктор агентов» (волна 2.1B).

Две компании, пользователи-владельцы токенов, графы/версии, проекты и записи
реестра ``spine_external_id`` типа «проект». Сеть и реальные LLM не
используются: постановка Celery-задачи ``execute_run.delay`` замокана.
"""

from __future__ import annotations

import hashlib
import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from agent_builder.domain.runtime.state import initial_state, state_to_json
from agent_builder.models import AgentGraph, AgentGraphVersion, AgentRun, AgentRunEvent
from agent_builder.tests.graph_helpers import linear_graph
from external_api.models import ApiToken
from storage.domain.models import Company, Project, UserProfile
from storage.domain.spine_models import SpineExternalId

User = get_user_model()

BASE = '/api/v1/agent-builder/'
GRAPHS = BASE + 'graphs/'
TEMPLATES = BASE + 'templates/'
VALIDATE = BASE + 'validate/'
RUNS = BASE + 'runs/'
ALL_SCOPES = ['agent:read', 'agent:write', 'agent:run', 'agent:resume']


def graph_url(graph_id):
    return f'{GRAPHS}{graph_id}/'


def run_url(run_id, suffix=''):
    return f'{RUNS}{run_id}/{suffix}'


class K7TestBase(TestCase):
    """Компании A/B, токены со scope, графы, проекты, реестр внешних ID."""

    def setUp(self):
        self.company = Company.objects.create(name='Компания К7 A')
        self.other_company = Company.objects.create(name='Компания К7 B')
        self.owner = self.make_user('k7_owner_a', self.company, 'admin')
        self.other_owner = self.make_user('k7_owner_b', self.other_company, 'admin')
        delay_patch = patch('agent_builder.tasks.execute_run.delay')
        self.delay = delay_patch.start()
        self.addCleanup(delay_patch.stop)
        self.full_token, self.full_raw = self.make_token(self.company, self.owner, ALL_SCOPES, 'k7full')
        self.read_token, self.read_raw = self.make_token(
            self.company, self.owner, ['agent:read'], 'k7read',
        )
        self.other_token, self.other_raw = self.make_token(
            self.other_company, self.other_owner, ALL_SCOPES, 'k7other',
        )
        self.project = Project.objects.create(
            company=self.company, code='K7-A', name='Проект A', created_by=self.owner,
        )
        self.other_project = Project.objects.create(
            company=self.other_company, code='K7-B', name='Проект B',
            created_by=self.other_owner,
        )
        self.graph = self.make_graph(self.company, self.owner, self.project, name='Граф A')
        self.other_graph = self.make_graph(
            self.other_company, self.other_owner, None, name='Граф B',
        )
        self.graph_version = self.graph.versions.get(version=1)
        self.other_version = self.other_graph.versions.get(version=1)
        self.registry(self.project, 'gip-project-a')
        self.registry(self.other_project, 'gip-project-b')

    # ── данные ──
    def make_user(self, username, company, role):
        user = User.objects.create_user(username=username, password='x')
        UserProfile.objects.update_or_create(
            user=user, defaults={'company': company, 'role': role},
        )
        return user

    def make_token(self, company, owner, scopes, prefix):
        raw = f'{prefix}-{owner.pk}-secret-token'
        token = ApiToken.objects.create(
            company=company, name=f'К7 {prefix}', token_prefix=raw[:8],
            token_hash=hashlib.sha256(raw.encode()).hexdigest(),
            scopes=list(scopes), created_by=owner,
        )
        return token, raw

    def make_graph(self, company, owner, project=None, *, name='Граф', graph_json=None):
        graph = AgentGraph.objects.create(
            company=company, project=project, name=name, mode='workflow',
            created_by=owner,
        )
        AgentGraphVersion.objects.create(
            graph=graph, version=1,
            graph_json=linear_graph() if graph_json is None else graph_json,
            created_by=owner,
        )
        return graph

    def registry(self, project, external_id, *, object_type='project',
                 is_active=True, source='assistant'):
        return SpineExternalId.objects.create(
            project=project, source=source, external_id=external_id,
            object_type=object_type, object_id=str(project.pk),
            payload_version='k7-project-v1', payload_hash='a' * 64,
            call_key='', is_active=is_active,
        )

    def make_run(self, graph=None, *, status='queued', version=None, **kwargs):
        graph = graph or self.graph
        defaults = {
            'graph_version': version or graph.versions.order_by('-version').first(),
            'company': graph.company,
            'created_by': None,
            'input': {'query': 'привет'},
            'state': {},
        }
        defaults.update(kwargs)
        return AgentRun.objects.create(status=status, **defaults)

    def make_paused_run(self, **kwargs):
        state = initial_state(linear_graph(), 'start_1', {'query': 'x'})
        state['status'] = 'paused_human'
        state['current_node'] = 'hitl_1'
        state['pending_human'] = {
            'node_id': 'hitl_1', 'message': 'Подтвердить?', 'options': [],
            'data': {'draft': 'текст'}, 'next_node': 'end_1',
            'requested_at_step': 0, 'approval_timeout_ms': 600000,
        }
        run = self.make_run(
            status='paused_human', state=json.loads(state_to_json(state)),
            started_at=timezone.now(), heartbeat_at=timezone.now(), **kwargs,
        )
        AgentRunEvent.objects.create(
            run=run, seq=1, type='human.requested', payload={'node_id': 'hitl_1'},
        )
        return run

    # ── HTTP ──
    def call(self, method, path, payload=None, *, token=None, auth=True, **extra):
        headers = {}
        if auth:
            raw = token if isinstance(token, str) else self.full_raw
            headers['HTTP_AUTHORIZATION'] = f'Bearer {raw}'
        headers.update(extra)
        fn = getattr(self.client, method.lower())
        if method.lower() in ('get', 'delete'):
            return fn(path, **headers)
        return fn(
            path, data=json.dumps(payload if payload is not None else {}),
            content_type='application/json', **headers,
        )

    def get(self, path, **kw):
        return self.call('GET', path, **kw)

    def post(self, path, payload=None, **kw):
        return self.call('POST', path, payload, **kw)

    def put(self, path, payload=None, **kw):
        return self.call('PUT', path, payload, **kw)

    # ── проверки ──
    def assert_error(self, response, status, code, *, reason=None):
        self.assertEqual(response.status_code, status, response.content[:600])
        data = response.json()
        self.assertEqual(data.get('status'), 'error', data)
        self.assertEqual(data.get('code'), code, data)
        self.assertIsInstance(data.get('error'), str)
        if reason is not None:
            self.assertEqual(data.get('details', {}).get('reason'), reason, data)
        return data


def run_payload(version, **overrides):
    data = {
        'graph_version': version,
        'input': {'query': 'проверь проект'},
        'context': {
            'source': 'gip',
            'project_external_id': 'gip-project-a',
            'actor_external_id': 'user-uuid-1',
            'on_behalf_of': 'ivan@example.com',
        },
    }
    data.update(overrides)
    return data
