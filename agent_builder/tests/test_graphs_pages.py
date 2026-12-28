"""Тесты страницы «Графы агентов» (``/agent-builder/graphs/``, волна 7).

Проверяют: маршрут, оболочку и под-навигацию (табы «Графы агентов» |
«Запуски», ссылка на справку ``help:article 'ai-agents'``), список графов
своей компании (название, режим, версия, дата, действия), пустое состояние с
подсказкой и кнопками, создание пустого графа и графов из трёх встроенных
шаблонов (POST + CSRF, редирект в редактор), отсутствие дублей/утечек,
права ролей (чтение — READ_ROLES, создание — только admin/gip; contractor и
без компании → 403; аноним → логин), 405 на прочие методы. Сеть и реальные
LLM не используются.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.urls import reverse

from agent_builder.domain.graph_schema import normalize_graph
from agent_builder.models import AgentGraph
from agent_builder.services.templates import builtin_templates
from agent_builder.tests.api_helpers import APITestBase
from storage.domain.models import UserProfile

TEMPLATE_NAMES = {
    'builtin:support-bot': 'Чат-бот поддержки',
    'builtin:rag-agent': 'RAG-агент',
    'builtin:human-approval': 'Подтверждение человеком',
}


@override_settings(AGENT_BUILDER_GIP_ENABLED=False)
class GraphsPageTests(APITestBase):
    def graphs_url(self):
        return reverse('agent_builder:graphs')

    def get_graphs(self, **extra):
        return self.client.get(self.graphs_url(), **extra)

    def post_action(self, data, **extra):
        return self.client.post(self.graphs_url(), data, **extra)

    # ── маршрут, оболочка, навигация ──
    def test_route_is_graphs(self):
        self.assertEqual(self.graphs_url(), '/agent-builder/graphs/')

    def test_page_extends_base_and_has_subnav_and_help_link(self):
        response = self.get_graphs()
        self.assertEqual(response.status_code, 200)
        names = [t.name for t in response.templates]
        self.assertIn('agent_builder/graphs.html', names)
        self.assertIn('agent_builder/_agent_builder_nav.html', names)
        self.assertIn('storage/base.html', names)
        html = response.content.decode('utf-8')
        self.assertIn('class="skip-link"', html)
        self.assertIn('class="container-fluid py-3"', html)
        self.assertIn('data-role="agent-builder-subnav"', html)
        self.assertIn('href="/agent-builder/graphs/"', html)
        self.assertIn('href="/agent-builder/runs/"', html)
        self.assertIn('data-role="agent-builder-tab-graphs"', html)
        self.assertIn('data-role="agent-builder-tab-runs"', html)
        self.assertIn('Графы агентов', html)
        self.assertIn('Запуски', html)
        self.assertIn('href="/help/ai-agents/"', html)
        self.assertIn('Как создать агента?', html)
        self.assertIn('aria-current="page"', html)

    def test_runs_page_shows_subnav_with_runs_tab_active(self):
        self.make_graph()
        response = self.client.get(reverse('agent_builder:runs'))
        self.assertEqual(response.status_code, 200)
        names = [t.name for t in response.templates]
        self.assertIn('agent_builder/_agent_builder_nav.html', names)
        html = response.content.decode('utf-8')
        self.assertIn('data-role="agent-builder-subnav"', html)
        self.assertIn('href="/help/ai-agents/"', html)
        runs_tab = html.split('data-role="agent-builder-tab-runs"')[1][:200]
        self.assertIn('aria-current="page"', runs_tab)

    # ── пустое состояние ──
    def test_empty_state_has_hint_and_create_buttons_for_admin(self):
        html = self.get_graphs().content.decode('utf-8')
        self.assertIn('data-role="graphs-empty"', html)
        self.assertIn('Графов агентов пока нет', html)
        self.assertIn('data-role="graphs-create"', html)
        self.assertIn('data-role="graph-create-blank"', html)
        self.assertIn('data-role="graph-create-template"', html)
        self.assertIn('data-role="graph-template-select"', html)
        # Волна agent-graph-builder-guidance: блок выбора и подсказки.
        self.assertIn('data-role="graphs-choice-guide"', html)
        self.assertIn('Какой вариант выбрать?', html)
        self.assertIn('Как собрать граф: пошаговая инструкция', html)
        self.assertIn('data-role="graph-template-hint"', html)
        self.assertIn('data-role="graph-template-position-note"', html)
        self.assertIn('agent_builder_graphs_hints.js', html)

    def test_template_select_lists_builtin_and_institute_templates(self):
        # Волна 2: к 3 файловым builtin-шаблонам добавлены 24 шаблона должностей
        # института (institute:<position_code>); оба набора видны в списке выбора.
        html = self.get_graphs().content.decode('utf-8')
        templates = builtin_templates()
        self.assertEqual(len(templates), 27)
        self.assertEqual(
            {t['id']: t['name'] for t in templates if t['id'].startswith('builtin:')},
            TEMPLATE_NAMES,
        )
        institute = [t for t in templates if t['id'].startswith('institute:')]
        self.assertEqual(len(institute), 24)
        for template in templates:
            self.assertIn(
                f'<option value="{template["id"]}">{template["name"]}</option>', html,
            )

    # ── список ──
    def test_list_shows_columns_and_actions(self):
        graph = self.make_graph(name='Граф заявок')
        html = self.get_graphs().content.decode('utf-8')
        self.assertIn(f'data-graph-id="{graph.pk}"', html)
        self.assertIn('Граф заявок', html)
        self.assertIn('Workflow', html)
        self.assertIn('v1', html)
        self.assertIn(f'href="/agent-builder/graphs/{graph.pk}/edit/"', html)
        self.assertIn(f'href="/agent-builder/runs/?graph={graph.pk}"', html)
        self.assertIn('data-role="graph-edit-link"', html)
        self.assertIn('data-role="graph-runs-link"', html)
        self.assertNotIn('data-role="graphs-empty"', html)

    def test_graph_without_versions_renders_dash(self):
        graph = AgentGraph.objects.create(
            company=self.company, name='Без версий', mode='agent', created_by=self.admin,
        )
        response = self.get_graphs()
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn(f'data-graph-id="{graph.pk}"', html)
        self.assertIn('Agent', html)

    def test_company_isolation_and_escaping(self):
        own = self.make_graph(name='Свой <script>alert(1)</script> граф')
        foreign = self.make_graph(
            company=self.other_company, name='Чужой секретный граф', user=self.other_admin,
        )
        html = self.get_graphs().content.decode('utf-8')
        self.assertIn(f'data-graph-id="{own.pk}"', html)
        self.assertNotIn('Чужой секретный граф', html)
        self.assertNotIn(f'data-graph-id="{foreign.pk}"', html)
        self.assertNotIn('<script>alert(1)</script>', html)
        # админ другой компании видит только свой граф
        self.client.force_login(self.other_admin)
        html_other = self.get_graphs().content.decode('utf-8')
        self.assertIn(f'data-graph-id="{foreign.pk}"', html_other)
        self.assertNotIn(f'data-graph-id="{own.pk}"', html_other)

    # ── создание: пустой граф ──
    def test_create_blank_graph_redirects_to_editor_with_version_1(self):
        response = self.post_action({'action': 'blank'})
        self.assertEqual(response.status_code, 302)
        graph = AgentGraph.objects.get(company=self.company)
        self.assertEqual(response['Location'], f'/agent-builder/graphs/{graph.pk}/edit/')
        self.assertEqual(graph.name, 'Новый агент')
        self.assertEqual(graph.mode, 'workflow')
        self.assertEqual(graph.created_by, self.admin)
        self.assertEqual(graph.versions.count(), 1)
        version = graph.versions.get(version=1)
        doc = version.graph_json
        self.assertEqual((doc['schema_version'], doc['name'], doc['mode']), (1, 'Новый агент', 'workflow'))
        self.assertEqual([node['type'] for node in doc['nodes']], ['start', 'end'])
        self.assertEqual(len(doc['edges']), 1)
        self.assertEqual((doc['edges'][0]['source'], doc['edges'][0]['target']), ('start_1', 'end_1'))
        self.assertEqual(doc['settings']['max_steps'], 20)
        self.assertEqual(doc['settings']['max_tokens'], 100000)
        # редактор открывается
        editor = self.client.get(response['Location'])
        self.assertEqual(editor.status_code, 200)
        self.assertIn('Редактор графа: Новый агент', editor.content.decode('utf-8'))

    def test_gip_role_can_create_blank_graph(self):
        gip = self.make_user('gip_graphs', self.company, 'gip')
        self.client.force_login(gip)
        response = self.post_action({'action': 'blank'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(AgentGraph.objects.filter(company=self.company).count(), 1)

    # ── создание: шаблоны ──
    def test_create_from_each_builtin_template(self):
        templates = builtin_templates()
        self.assertEqual(len(templates), 27)
        self.assertEqual(
            {t['id']: t['name'] for t in templates if t['id'].startswith('builtin:')},
            TEMPLATE_NAMES,
        )
        for template in templates:
            with self.subTest(template=template['id']):
                response = self.post_action({'action': 'template', 'template': template['id']})
                self.assertEqual(response.status_code, 302)
                graph = AgentGraph.objects.get(
                    company=self.company, name=template['name'],
                )
                self.assertEqual(response['Location'], f'/agent-builder/graphs/{graph.pk}/edit/')
                self.assertEqual(graph.versions.count(), 1)
                version = graph.versions.get(version=1)
                self.assertEqual(version.graph_json, normalize_graph(template['graph_json']))
                self.assertEqual(graph.mode, template['mode'])
        self.assertEqual(AgentGraph.objects.filter(company=self.company).count(), 27)

    def test_unknown_template_or_action_is_400_without_creation(self):
        for data in (
            {'action': 'template', 'template': 'builtin:nope'},
            {'action': 'template', 'template': ''},
            {'action': 'template'},
            {'action': 'other'},
            {'action': ''},
        ):
            response = self.post_action(data)
            self.assertEqual(response.status_code, 400, data)
        self.assertEqual(AgentGraph.objects.filter(company=self.company).count(), 0)

    def test_template_from_foreign_company_not_reachable(self):
        # в POST передаётся только id встроенного шаблона; произвольный id не принимается
        self.make_graph(company=self.other_company, name='Чужой', user=self.other_admin)
        response = self.post_action({'action': 'template', 'template': 'Чужой'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(AgentGraph.objects.filter(company=self.company).count(), 0)

    # ── CSRF ──
    def test_post_requires_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        page = client.get(self.graphs_url())
        self.assertEqual(page.status_code, 200)
        # без токена — 403, граф не создан
        denied = client.post(self.graphs_url(), {'action': 'blank'})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(AgentGraph.objects.filter(company=self.company).count(), 0)
        # с токеном из cookie страницы — создан
        token = client.cookies['csrftoken'].value
        allowed = client.post(
            self.graphs_url(), {'action': 'blank'}, HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(allowed.status_code, 302)
        self.assertEqual(AgentGraph.objects.filter(company=self.company).count(), 1)

    # ── права ──
    def test_viewer_reads_but_does_not_see_create_or_create(self):
        self.make_graph(name='Виден viewer')
        self.client.force_login(self.reader)
        response = self.get_graphs()
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('Виден viewer', html)
        self.assertIn('data-role="graph-edit-link"', html)
        self.assertNotIn('data-role="graphs-create"', html)
        self.assertNotIn('data-role="graph-create-blank"', html)
        self.assertNotIn('data-role="graph-create-template"', html)
        denied = self.post_action({'action': 'blank'})
        self.assertEqual(denied.status_code, 403)
        denied_tpl = self.post_action({'action': 'template', 'template': 'builtin:support-bot'})
        self.assertEqual(denied_tpl.status_code, 403)
        self.assertEqual(AgentGraph.objects.filter(company=self.company).count(), 1)

    def test_other_read_roles_read_only(self):
        for role in ('developer', 'manager', 'normocontrol', 'checker'):
            user = self.make_user(f'graphs_{role}', self.company, role)
            self.client.force_login(user)
            response = self.get_graphs()
            self.assertEqual(response.status_code, 200, role)
            self.assertNotIn('data-role="graphs-create"', response.content.decode('utf-8'))
            self.assertEqual(self.post_action({'action': 'blank'}).status_code, 403, role)
        self.assertEqual(AgentGraph.objects.filter(company=self.company).count(), 0)

    def test_roles_without_access_get_403(self):
        for role in ('contractor', 'customer', 'group_leader', 'unknown'):
            user = self.make_user(f'graphs_no_{role}', self.company, role)
            self.client.force_login(user)
            self.assertEqual(self.get_graphs().status_code, 403, role)
            self.assertEqual(self.post_action({'action': 'blank'}).status_code, 403, role)

    def test_user_without_company_gets_403(self):
        user = self.make_user('graphs_homeless', self.company, 'admin')
        profile = UserProfile.objects.get(user=user)
        profile.company = None
        profile.save(update_fields=['company'])
        self.client.force_login(user)
        self.assertEqual(self.get_graphs().status_code, 403)
        self.assertEqual(self.post_action({'action': 'blank'}).status_code, 403)

    def test_superuser_without_company_gets_403(self):
        root = User.objects.create_superuser(username='graphs_root', password='x')
        profile = UserProfile.objects.get(user=root)
        profile.company = None
        profile.save(update_fields=['company'])
        self.client.force_login(root)
        self.assertEqual(self.get_graphs().status_code, 403)

    def test_anonymous_redirects_to_login(self):
        self.client.logout()
        response = self.get_graphs()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith('/login/?next='))
        self.assertIn('/agent-builder/graphs/', response['Location'])
        post = self.post_action({'action': 'blank'})
        self.assertEqual(post.status_code, 302)

    def test_other_methods_not_allowed(self):
        self.assertEqual(self.client.put(self.graphs_url()).status_code, 405)
        self.assertEqual(self.client.delete(self.graphs_url()).status_code, 405)
