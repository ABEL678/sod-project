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

from django.test import override_settings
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


def _header(html):
    """Фрагмент верхнего хедера ``<header class="topbar">…</header>``."""
    start = html.index('<header class="topbar">')
    end = html.index('</header>', start)
    return html[start:end]


def _subnav(html):
    """Фрагмент под-навигации «ИИ-агенты» (между маркером и ``</nav>``)."""
    block = html.split('data-role="agent-builder-subnav"', 1)[1]
    return block.split('</nav>', 1)[0]


def _tab_attrs(html, role):
    """Открывающий тег ``<a …>`` таба под-навигации."""
    nav = _subnav(html)
    marker = nav.index(f'data-role="{role}"')
    start = nav.rfind('<a', 0, marker)
    end = nav.index('>', marker)
    return nav[start:end]


@override_settings(AI_CHECKS_ENABLED=True)
class TopbarWithoutInstituteLinksTests(APITestBase):
    """«Находки» и «Наблюдаемость» перенесены из хедера в под-навигацию."""

    def _assert_header_clean(self, response, *, labels=True):
        self.assertEqual(response.status_code, 200)
        header = _header(response.content.decode('utf-8'))
        self.assertNotIn(reverse('institute:review_list'), header)
        self.assertNotIn(reverse('institute:observability_dashboard'), header)
        if labels:
            self.assertNotIn('Находки', header)
            self.assertNotIn('Наблюдаемость', header)
            self.assertNotIn('Панель находок', header)

    def test_project_list_header_has_no_findings_or_observability(self):
        self.client.force_login(self.admin)
        self._assert_header_clean(self.client.get(reverse('storage:project_list')))

    def test_agent_builder_pages_header_has_no_institute_links(self):
        for name in ('graphs', 'runs'):
            with self.subTest(page=name):
                self._assert_header_clean(self.client.get(reverse(f'agent_builder:{name}')))

    def test_institute_pages_header_has_no_institute_links(self):
        checker = self.make_user('checker_nav', self.company, 'checker')
        self.client.force_login(checker)
        for name in ('review_list', 'observability_dashboard'):
            with self.subTest(page=name):
                # На страницах института хлебная крошка показывает заголовок
                # текущей страницы («Панель находок»/«Наблюдаемость») — это не
                # пункт навигации; проверяем отсутствие ссылок-вкладок.
                self._assert_header_clean(
                    self.client.get(reverse(f'institute:{name}')), labels=False,
                )


@override_settings(AI_CHECKS_ENABLED=True)
class SubnavFiveTabsTests(APITestBase):
    """Под-навигация «ИИ-агенты»: 5 вкладок, href и активное состояние.

    Волна 2: добавлена вкладка «Агенты института» (institute:agent_catalog) —
    видна при включённом ИИ-контуре и праве доступа к панели института
    (у пользователей APITestBase своя компания → право есть).
    """

    EXPECTED = (
        ('agent-builder-tab-graphs', 'agent_builder:graphs'),
        ('agent-builder-tab-runs', 'agent_builder:runs'),
        ('agent-builder-tab-institute-agents', 'institute:agent_catalog'),
        ('agent-builder-tab-institute-grants', 'institute:skill_grant_list'),
        ('agent-builder-tab-institute-skills', 'institute:skill_list'),
        ('agent-builder-tab-findings', 'institute:review_list'),
        ('agent-builder-tab-observability', 'institute:observability_dashboard'),
    )

    def _assert_five_tabs(self, html):
        self.assertIn('data-role="agent-builder-subnav"', html)
        self.assertEqual(_subnav(html).count('data-role="agent-builder-tab-'), 7)
        for role, url_name in self.EXPECTED:
            with self.subTest(tab=role):
                attrs = _tab_attrs(html, role)
                self.assertIn(f'href="{reverse(url_name)}"', attrs)

    def _assert_active(self, html, role):
        attrs = _tab_attrs(html, role)
        self.assertIn('class="nav-link active"', attrs)
        self.assertIn('aria-current="page"', attrs)
        for other, _url_name in self.EXPECTED:
            if other == role:
                continue
            other_attrs = _tab_attrs(html, other)
            self.assertNotIn(' active"', other_attrs)
            self.assertNotIn('aria-current', other_attrs)

    def test_graphs_page_has_five_tabs_and_graphs_active(self):
        html = self.client.get(reverse('agent_builder:graphs')).content.decode('utf-8')
        self._assert_five_tabs(html)
        self._assert_active(html, 'agent-builder-tab-graphs')
        self.assertIn('data-role="agent-builder-help-link"', _subnav(html))

    def test_runs_page_has_five_tabs_and_runs_active(self):
        self.make_graph()
        html = self.client.get(reverse('agent_builder:runs')).content.decode('utf-8')
        self._assert_five_tabs(html)
        self._assert_active(html, 'agent-builder-tab-runs')

    def test_editor_page_has_subnav_with_graphs_active(self):
        graph = self.make_graph()
        resp = self.client.get(reverse('agent_builder:editor', args=[graph.pk]))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self._assert_five_tabs(html)
        self._assert_active(html, 'agent-builder-tab-graphs')

    def test_run_detail_page_has_subnav_with_runs_active(self):
        run = self.make_run()
        resp = self.client.get(reverse('agent_builder:run-detail', args=[run.pk]))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self._assert_five_tabs(html)
        self._assert_active(html, 'agent-builder-tab-runs')

    def test_viewer_sees_institute_tabs_when_flag_on(self):
        self.client.force_login(self.reader)
        html = self.client.get(reverse('agent_builder:graphs')).content.decode('utf-8')
        self._assert_five_tabs(html)

    @override_settings(AI_CHECKS_ENABLED=False)
    def test_institute_tabs_hidden_when_ai_checks_disabled(self):
        html = self.client.get(reverse('agent_builder:graphs')).content.decode('utf-8')
        nav = _subnav(html)
        self.assertEqual(nav.count('data-role="agent-builder-tab-'), 2)
        self.assertIn('data-role="agent-builder-tab-graphs"', nav)
        self.assertIn('data-role="agent-builder-tab-runs"', nav)
        self.assertNotIn('data-role="agent-builder-tab-findings"', nav)
        self.assertNotIn('data-role="agent-builder-tab-observability"', nav)
        self.assertNotIn('data-role="agent-builder-tab-institute-agents"', nav)
        self.assertNotIn(reverse('institute:review_list'), nav)
        self.assertNotIn(reverse('institute:observability_dashboard'), nav)
        self.assertNotIn(reverse('institute:agent_catalog'), nav)
