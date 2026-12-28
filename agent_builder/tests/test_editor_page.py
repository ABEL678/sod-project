"""Тесты страницы редактора графа (волна 7, шаг 7.1).

Проверяют: маршрут ``/agent-builder/graphs/<id>/edit/``, наследование
``storage/base.html``, контейнер ``#agent-builder-root`` и его ``data-*``-
контракт с React-островом, подключение сборки Vite (манифест — фикстура),
встроенный ``json_script`` канонического ``graph_json``, права чтения ролей
своей компании, 404 для чужого/несуществующего графа и редирект анонима.
Сеть и реальные LLM/инструменты не используются.
"""

import json
import re
from pathlib import Path

from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import reverse

from agent_builder.models import AgentGraph
from agent_builder.tests.api_helpers import APITestBase
from storage.domain.models import UserProfile

FIXTURE_MANIFEST = Path(__file__).resolve().parent / 'fixtures' / 'manifest.json'
ENTRY_JS_URL = '/static/agent_builder/assets/index-DO_S78MY.js'
ENTRY_CSS_URL = '/static/agent_builder/assets/index-CQkDJGTq.css'


@override_settings(AGENT_BUILDER_VITE_MANIFEST=str(FIXTURE_MANIFEST))
class EditorPageTests(APITestBase):
    def editor_url(self, graph_id):
        return reverse('agent_builder:editor', args=[graph_id])

    def get_editor(self, graph_id):
        return self.client.get(self.editor_url(graph_id))

    def test_route_is_graphs_id_edit(self):
        self.assertEqual(self.editor_url(7), '/agent-builder/graphs/7/edit/')

    def test_template_extends_storage_base_and_renders_shell(self):
        graph = self.make_graph(name='Мой граф')
        response = self.get_editor(graph.pk)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        # разметка storage/base.html: skip-link, верхняя панель, оболочка Bootstrap
        self.assertIn('class="skip-link"', html)
        self.assertIn('href="#main-content"', html)
        self.assertIn('bootstrap', html)
        self.assertIn('class="container-fluid py-3"', html)
        self.assertIn('agent_builder/editor.html', [t.name for t in response.templates])
        self.assertIn('storage/base.html', [t.name for t in response.templates])
        self.assertIn('Редактор графа: Мой граф', html)

    def test_container_and_data_contract(self):
        graph = self.make_graph(name='Граф <тест> & "кавычки"')
        response = self.get_editor(graph.pk)
        html = response.content.decode('utf-8')
        gid = graph.pk
        self.assertIn(f'id="agent-builder-root"', html)
        self.assertIn(f'data-graph-id="{gid}"', html)
        self.assertIn('data-graph-mode="workflow"', html)
        self.assertIn('data-graph-version="1"', html)
        self.assertIn(f'data-graph-url="/agent-builder/api/graphs/{gid}/"', html)
        self.assertIn(f'data-versions-url="/agent-builder/api/graphs/{gid}/versions/"', html)
        self.assertIn('data-validate-url="/agent-builder/api/validate/"', html)
        self.assertIn(f'data-export-url="/agent-builder/api/graphs/{gid}/export/"', html)
        self.assertIn('data-import-url="/agent-builder/api/import/"', html)
        self.assertIn('data-runs-url="/agent-builder/api/runs/"', html)
        self.assertIn('data-can-write="true"', html)
        self.assertIn('data-user-role="admin"', html)
        self.assertIn(f'data-user-id="{self.admin.pk}"', html)
        self.assertIn('data-initial-graph-el="agent-builder-initial-graph"', html)
        # имя экранировано в атрибуте и в заголовке
        self.assertIn('data-graph-name="Граф &lt;тест&gt; &amp; &quot;кавычки&quot;"', html)
        self.assertNotIn('Граф <тест>', html)

    def test_csrf_token_present_in_data_attribute(self):
        graph = self.make_graph()
        response = self.get_editor(graph.pk)
        html = response.content.decode('utf-8')
        match = re.search(r'data-csrf-token="([^"]+)"', html)
        self.assertIsNotNone(match)
        self.assertGreaterEqual(len(match.group(1)), 32)

    def test_vite_entry_script_and_stylesheet_are_connected(self):
        graph = self.make_graph()
        html = self.get_editor(graph.pk).content.decode('utf-8')
        self.assertIn(f'<script type="module" src="{ENTRY_JS_URL}"></script>', html)
        self.assertIn(f'<link rel="stylesheet" href="{ENTRY_CSS_URL}">', html)

    def test_initial_graph_json_embedded_with_json_script(self):
        graph = self.make_graph()
        version = graph.versions.get(version=1)
        html = self.get_editor(graph.pk).content.decode('utf-8')
        self.assertIn('id="agent-builder-initial-graph"', html)
        match = re.search(
            r'<script id="agent-builder-initial-graph" type="application/json">(.*?)</script>',
            html, re.S,
        )
        self.assertIsNotNone(match)
        self.assertEqual(json.loads(match.group(1)), version.graph_json)

    def test_initial_graph_json_escapes_script_breakout(self):
        graph = self.make_graph(graph_json={
            'schema_version': 1, 'id': None, 'name': '</script><script>alert(1)</script>',
            'mode': 'workflow', 'nodes': [], 'edges': [], 'settings': {},
        })
        html = self.get_editor(graph.pk).content.decode('utf-8')
        match = re.search(
            r'<script id="agent-builder-initial-graph" type="application/json">(.*?)</script>',
            html, re.S,
        )
        self.assertIsNotNone(match)
        self.assertNotIn('<script>alert(1)', match.group(1))
        self.assertEqual(json.loads(match.group(1))['name'], '</script><script>alert(1)</script>')

    def test_graph_without_versions_renders_empty_version(self):
        graph = AgentGraph.objects.create(
            company=self.company, name='Без версий', mode='agent', created_by=self.admin,
        )
        response = self.get_editor(graph.pk)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('data-graph-version=""', html)
        self.assertIn('data-graph-mode="agent"', html)
        self.assertIn('версий ещё нет', html)
        match = re.search(
            r'<script id="agent-builder-initial-graph" type="application/json">(.*?)</script>',
            html, re.S,
        )
        self.assertEqual(json.loads(match.group(1)), {})

    def test_foreign_graph_returns_404_without_leaking_name(self):
        foreign = self.make_graph(
            company=self.other_company, name='Чужой секретный граф', user=self.other_admin,
        )
        response = self.get_editor(foreign.pk)
        self.assertEqual(response.status_code, 404)
        self.assertNotIn('Чужой секретный граф', response.content.decode('utf-8'))

    def test_missing_graph_returns_404(self):
        response = self.get_editor(999999)
        self.assertEqual(response.status_code, 404)

    def test_anonymous_redirects_to_login(self):
        graph = self.make_graph()
        self.client.logout()
        response = self.get_editor(graph.pk)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith('/login/?next='))
        self.assertIn('/agent-builder/graphs/', response['Location'])

    def test_viewer_role_reads_page_without_write(self):
        graph = self.make_graph()
        self.client.force_login(self.reader)
        response = self.get_editor(graph.pk)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('data-can-write="false"', html)
        self.assertIn('data-user-role="viewer"', html)
        self.assertIn('только просмотр', html)

    def test_gip_role_can_write(self):
        graph = self.make_graph()
        gip = self.make_user('gip_a', self.company, 'gip')
        self.client.force_login(gip)
        response = self.get_editor(graph.pk)
        self.assertEqual(response.status_code, 200)
        self.assertIn('data-can-write="true"', response.content.decode('utf-8'))

    def test_roles_without_access_get_403(self):
        graph = self.make_graph()
        for role in ('contractor', 'customer', 'group_leader', 'unknown'):
            user = self.make_user(f'noaccess_{role}', self.company, role)
            self.client.force_login(user)
            response = self.get_editor(graph.pk)
            self.assertEqual(response.status_code, 403, role)

    def test_user_without_company_gets_403(self):
        graph = self.make_graph()
        user = self.make_user('homeless_admin', self.company, 'admin')
        profile = UserProfile.objects.get(user=user)
        profile.company = None
        profile.save(update_fields=['company'])
        self.client.force_login(user)
        self.assertEqual(self.get_editor(graph.pk).status_code, 403)

    def test_superuser_without_company_gets_403(self):
        graph = self.make_graph()
        root = User.objects.create_superuser(username='root_no_company', password='x')
        # сигнал storage привязывает суперпользователя к первой компании — снимаем привязку
        profile = UserProfile.objects.get(user=root)
        profile.company = None
        profile.save(update_fields=['company'])
        self.client.force_login(root)
        self.assertEqual(self.get_editor(graph.pk).status_code, 403)

    def test_post_is_not_allowed(self):
        graph = self.make_graph()
        response = self.client.post(self.editor_url(graph.pk))
        self.assertEqual(response.status_code, 405)

    def test_help_link_points_to_ai_agents_article(self):
        graph = self.make_graph()
        html = self.get_editor(graph.pk).content.decode('utf-8')
        self.assertIn('data-role="agent-builder-help-link"', html)
        self.assertIn('href="/help/ai-agents/"', html)
        self.assertIn('Как создать агента?', html)

    def test_guidance_cheatsheet_and_node_guide_render(self):
        graph = self.make_graph()
        html = self.get_editor(graph.pk).content.decode('utf-8')
        self.assertIn('data-role="editor-mode-hint"', html)
        self.assertIn('data-role="editor-cheatsheet"', html)
        self.assertIn('Шпаргалка: режимы и комбинации', html)
        self.assertIn('data-role="cheatsheet-modes-table"', html)
        self.assertIn('data-role="cheatsheet-combos-table"', html)
        self.assertIn('data-role="cheatsheet-decision"', html)
        self.assertIn('data-role="editor-node-guide"', html)
        self.assertIn('Что делает этот узел', html)
        self.assertIn('agent_builder_editor_hints.js', html)
        self.assertIn('missing_guardrail', html)
