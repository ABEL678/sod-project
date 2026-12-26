"""Тест ссылки на конструктор ИИ-агентов в навигации (волна 7, шаг 7.14).

Ссылка в верхней панели ``storage/_topbar.html`` ведёт на страницу
«Графы агентов» ``/agent-builder/graphs/`` и видна только ролям с доступом на запись
(admin/gip). Viewer и прочие роли её не видят; аноним не видит ни на странице
входа (единственная доступная ему страница оболочки), ни после редиректа.
Метка ``data-role="agent-builder-nav"`` (десктоп) и
``data-role="agent-builder-nav-mobile"`` (меню) отличает ссылку навигации от
ссылок внутри самих страниц запусков.
"""

from __future__ import annotations

from django.urls import reverse

from agent_builder.tests.api_helpers import APITestBase

NAV_MARKERS = ('data-role="agent-builder-nav"', 'data-role="agent-builder-nav-mobile"')
NAV_HREF = 'href="/agent-builder/graphs/"'


class NavigationLinkTests(APITestBase):
    def _runs_html(self, user):
        self.client.force_login(user)
        response = self.client.get(reverse('agent_builder:runs'))
        self.assertEqual(response.status_code, 200)
        return response.content.decode('utf-8')

    def _assert_nav_visible(self, html):
        for marker in NAV_MARKERS:
            self.assertIn(marker, html)
        self.assertIn(NAV_HREF, html)
        self.assertIn('ИИ-агенты', html)

    def _assert_nav_hidden(self, html):
        for marker in NAV_MARKERS:
            self.assertNotIn(marker, html)

    def test_admin_sees_nav_link(self):
        self._assert_nav_visible(self._runs_html(self.admin))

    def test_gip_sees_nav_link(self):
        gip = self.make_user('gip_nav', self.company, 'gip')
        self._assert_nav_visible(self._runs_html(gip))

    def test_viewer_does_not_see_nav_link(self):
        self._assert_nav_hidden(self._runs_html(self.reader))

    def test_other_read_roles_do_not_see_nav_link(self):
        for role in ('developer', 'manager', 'normocontrol', 'checker'):
            user = self.make_user(f'nav_{role}', self.company, role)
            self._assert_nav_hidden(self._runs_html(user))

    def test_nav_link_visible_on_editor_page_for_admin(self):
        graph = self.make_graph()
        self.client.force_login(self.admin)
        response = self.client.get(reverse('agent_builder:editor', args=[graph.pk]))
        self.assertEqual(response.status_code, 200)
        self._assert_nav_visible(response.content.decode('utf-8'))

    def test_anonymous_does_not_see_nav_link_on_login_page(self):
        self.client.logout()
        response = self.client.get(reverse('login'))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self._assert_nav_hidden(html)
        self.assertNotIn(NAV_HREF, html)
        self.assertNotIn('ИИ-агенты', html)

    def test_anonymous_redirected_from_runs_and_nav_not_leaked(self):
        self.client.logout()
        response = self.client.get(reverse('agent_builder:runs'))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith('/login/?next='))
        self._assert_nav_hidden(response.content.decode('utf-8'))
