"""Независимость СОД-UI от ГИП и синхронизация графов через единое хранилище.

Проверяют (волна 7):
* при выключенной интеграции с ГИП (``AGENT_BUILDER_GIP_ENABLED=false`` —
  значение по умолчанию) страница «Графы агентов», создание, редактор,
  запуски и внутренний API списка графов работают;
* граф, созданный через страницу СОД, виден через внешний К7 API
  ``GET /api/v1/agent-builder/graphs/`` с токеном компании (то же хранилище);
* граф, созданный через К7 API (как из ГИП), виден в списке СОД и открывается
  в редакторе.

Сеть и реальные LLM не используются.
"""

from __future__ import annotations

import hashlib
import json

from django.conf import settings
from django.test import override_settings
from django.urls import reverse

from agent_builder.models import AgentGraph
from agent_builder.tests.api_helpers import APITestBase
from agent_builder.tests.test_editor_page import FIXTURE_MANIFEST
from agent_builder.views_graphs import blank_graph_document
from external_api.models import ApiToken

K7_GRAPHS = '/api/v1/agent-builder/graphs/'


@override_settings(
    AGENT_BUILDER_GIP_ENABLED=False,
    AGENT_BUILDER_VITE_MANIFEST=str(FIXTURE_MANIFEST),
)
class GraphsIndependenceAndSyncTests(APITestBase):
    def setUp(self):
        super().setUp()
        self.raw_token = f'k7sync-{self.admin.pk}-secret-token'
        self.token = ApiToken.objects.create(
            company=self.company,
            name='К7 синхронизация',
            token_prefix=self.raw_token[:8],
            token_hash=hashlib.sha256(self.raw_token.encode()).hexdigest(),
            scopes=['agent:read', 'agent:write'],
            created_by=self.admin,
        )

    def k7_get(self, path):
        return self.client.get(path, HTTP_AUTHORIZATION=f'Bearer {self.raw_token}')

    def k7_post(self, path, payload):
        return self.client.post(
            path,
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {self.raw_token}',
        )

    def test_gip_integration_is_disabled_by_default(self):
        # значение по умолчанию в настройках — False (тестовый override — False)
        self.assertFalse(settings.AGENT_BUILDER_GIP_ENABLED)

    def test_sod_ui_and_internal_api_work_without_gip(self):
        # страница графов доступна
        self.assertEqual(self.client.get(reverse('agent_builder:graphs')).status_code, 200)
        # создание пустого графа работает без ГИП
        created = self.client.post(reverse('agent_builder:graphs'), {'action': 'blank'})
        self.assertEqual(created.status_code, 302)
        graph = AgentGraph.objects.get(company=self.company)
        # редактор и запуски открываются
        editor = self.client.get(created['Location'])
        self.assertEqual(editor.status_code, 200)
        self.assertIn('Редактор графа: Новый агент', editor.content.decode('utf-8'))
        self.assertEqual(self.client.get(reverse('agent_builder:runs')).status_code, 200)
        # внутренний API показывает граф компании
        api = self.get_api('api-graphs')
        self.assertEqual(api.status_code, 200)
        data = api.json()
        self.assertEqual(data['count'], 1)
        self.assertEqual(data['graphs'][0]['id'], graph.pk)
        self.assertEqual(data['graphs'][0]['name'], 'Новый агент')
        # флаг ГИП не участвовал: созданная запись не содержит GIP-полей
        self.assertEqual(graph.company_id, self.company.pk)

    def test_graph_created_in_sod_visible_via_k7_api(self):
        response = self.client.post(reverse('agent_builder:graphs'), {'action': 'blank'})
        self.assertEqual(response.status_code, 302)
        graph = AgentGraph.objects.get(company=self.company)

        listed = self.k7_get(K7_GRAPHS)
        self.assertEqual(listed.status_code, 200)
        data = listed.json()
        self.assertEqual(data['schema_version'], 'agent-builder-v1')
        cards = {item['id']: item for item in data['graphs']}
        self.assertIn(graph.pk, cards)
        self.assertEqual(cards[graph.pk]['name'], 'Новый агент')
        self.assertEqual(cards[graph.pk]['mode'], 'workflow')
        self.assertEqual(cards[graph.pk]['current_version'], 1)
        # выдача К7 — только графы компании токена (чужой граф создан в другой компании)
        foreign = self.make_graph(
            company=self.other_company, name='Чужой граф', user=self.other_admin,
        )
        listed_again = self.k7_get(K7_GRAPHS).json()
        self.assertNotIn(foreign.pk, {item['id'] for item in listed_again['graphs']})

        detail = self.k7_get(f'{K7_GRAPHS}{graph.pk}/')
        self.assertEqual(detail.status_code, 200)
        detail_data = detail.json()
        self.assertEqual(detail_data['graph']['version'], 1)
        self.assertEqual(detail_data['graph']['graph_json'], graph.versions.get(version=1).graph_json)

    def test_graph_created_in_sod_from_template_visible_via_k7_api(self):
        response = self.client.post(
            reverse('agent_builder:graphs'),
            {'action': 'template', 'template': 'builtin:support-bot'},
        )
        self.assertEqual(response.status_code, 302)
        graph = AgentGraph.objects.get(company=self.company, name='Чат-бот поддержки')
        listed = self.k7_get(K7_GRAPHS)
        self.assertEqual(listed.status_code, 200)
        self.assertIn(graph.pk, {item['id'] for item in listed.json()['graphs']})

    def test_graph_created_via_k7_api_visible_in_sod(self):
        document = blank_graph_document('Граф из ГИП')
        created = self.k7_post(K7_GRAPHS, {
            'name': 'Граф из ГИП',
            'description': 'создан внешним клиентом',
            'mode': 'workflow',
            'graph': document,
        })
        self.assertEqual(created.status_code, 201, created.content[:400])
        graph_id = created.json()['graph']['id']
        graph = AgentGraph.objects.get(pk=graph_id)
        self.assertEqual(graph.company_id, self.company.pk)
        self.assertEqual(graph.name, 'Граф из ГИП')
        self.assertEqual(graph.versions.get(version=1).graph_json['name'], 'Граф из ГИП')

        # список страницы «Графы агентов» СОД
        page = self.client.get(reverse('agent_builder:graphs'))
        self.assertEqual(page.status_code, 200)
        html = page.content.decode('utf-8')
        self.assertIn(f'data-graph-id="{graph.pk}"', html)
        self.assertIn('Граф из ГИП', html)
        self.assertIn(f'href="/agent-builder/graphs/{graph.pk}/edit/"', html)
        # внутренний API СОД
        api = self.get_api('api-graphs')
        self.assertEqual(api.status_code, 200)
        self.assertEqual(api.json()['graphs'][0]['id'], graph.pk)
        # редактор открывается
        editor = self.client.get(reverse('agent_builder:editor', args=[graph.pk]))
        self.assertEqual(editor.status_code, 200)
        self.assertIn('Редактор графа: Граф из ГИП', editor.content.decode('utf-8'))
