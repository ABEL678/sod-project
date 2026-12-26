"""Smoke-тесты загрузки приложения agent_builder (волна 1, шаг 1.4).

Проверяют только конфигурацию Django: приложение зарегистрировано,
URL-модуль подключён к корневому URLconf, существующие маршруты не задеты.
БД не используется (SimpleTestCase).
"""

from django.apps import apps
from django.test import SimpleTestCase
from django.urls import get_resolver, reverse

import agent_builder.urls
from agent_builder.apps import AgentBuilderConfig


class AgentBuilderAppConfigTests(SimpleTestCase):
    def test_app_config_loads(self):
        config = apps.get_app_config('agent_builder')
        self.assertIsInstance(config, AgentBuilderConfig)

    def test_app_config_attributes(self):
        config = apps.get_app_config('agent_builder')
        self.assertEqual(config.name, 'agent_builder')
        self.assertEqual(config.verbose_name, 'Конструктор ИИ-агентов')

    def test_urls_module_is_included_in_root_urlconf(self):
        modules = [
            getattr(pattern, 'urlconf_module', None)
            for pattern in get_resolver().url_patterns
        ]
        self.assertIn(agent_builder.urls, modules)

    def test_urls_module_has_wave6_api_routes(self):
        # волна 6 (шаг 6.1–6.4): 13 маршрутов /agent-builder/api/...;
        # волна 7 (шаг 7.1): + страница редактора графа (14);
        # волна 7 (шаг 7.12): + список запусков, детальная трасса и
        # корневой редирект /agent-builder/ → список (всего 17);
        # волна 7: + страница «Графы агентов» /agent-builder/graphs/ (18)
        self.assertEqual(len(agent_builder.urls.urlpatterns), 18)
        self.assertEqual(reverse('agent_builder:api-graphs'), '/agent-builder/api/graphs/')
        self.assertEqual(reverse('agent_builder:api-runs'), '/agent-builder/api/runs/')

    def test_urls_module_has_graphs_page_route(self):
        self.assertEqual(reverse('agent_builder:graphs'), '/agent-builder/graphs/')

    def test_urls_module_has_editor_page_route(self):
        self.assertEqual(
            reverse('agent_builder:editor', args=[5]),
            '/agent-builder/graphs/5/edit/',
        )

    def test_urls_module_has_runs_pages_routes(self):
        self.assertEqual(reverse('agent_builder:runs'), '/agent-builder/runs/')
        self.assertEqual(
            reverse('agent_builder:run-detail', args=[7]),
            '/agent-builder/runs/7/',
        )
        self.assertEqual(reverse('agent_builder:runs-index'), '/agent-builder/')

    def test_existing_routes_are_not_shadowed(self):
        self.assertEqual(reverse('login'), '/login/')
