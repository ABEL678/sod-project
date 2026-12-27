"""Каталог «Агенты института» (волна 2): витрина, фильтры, карточка, права, CSRF.

Волна 2 ``institute-agent-skills`` (задачи 2.3–2.4): витрина 28 должностей по
канонической матрице v2 (название, отдел, происхождение, число навыков),
фильтры «стадия × дисциплина», поиск по названию, пустые состояния; карточка
должности (профиль, политика, навыки с применимостью и статусом версии Skill,
активные выдачи и история аттестации из SkillGrant, ссылки на админку для
персонала). Доступ — гейт AI_CHECKS_ENABLED + login_required + панель
института (institute.domain.access.ensure_panel_access). Страницы только
читают: POST → 405, автоматических выдач нет.
"""

from __future__ import annotations

import re
from decimal import Decimal

from django.contrib.auth.models import User
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from institute.domain.models import Position, Skill, SkillGrant
from institute.domain.services import registry
from institute.context_processors import institute_agents
from institute.tests.ui_fixtures import make_superuser, make_user
from storage.domain.models import Company

CATALOG_URL = '/institute/agents/'


def _row_count(html: str) -> int:
    return html.count('data-role="agent-catalog-row"')


def _tab(html: str, role: str) -> str:
    match = re.search(
        r'<a[^>]*data-role="%s"[^>]*>' % re.escape(role), html,
    )
    return match.group(0) if match else ''


@override_settings(AI_CHECKS_ENABLED=True)
class AgentCatalogBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(name='Компания каталога (фикстура)')
        cls.other_company = Company.objects.create(name='Чужая компания каталога (фикстура)')
        cls.viewer = make_user('catalog-viewer', cls.company, 'viewer')
        cls.admin = make_user('catalog-admin', cls.company, 'admin')
        cls.other_viewer = make_user('catalog-other', cls.other_company, 'viewer')
        cls.no_company = make_user('catalog-no-company', None, 'viewer')
        cls.superuser = make_superuser('catalog-root')

    def login(self, user):
        self.client.force_login(user)

    def detail_url(self, code: str) -> str:
        return reverse('institute:agent_detail', args=[code])


class AgentCatalogAccessTests(AgentCatalogBase):
    def test_anonymous_redirected_to_login(self):
        for url in (CATALOG_URL, self.detail_url('architect')):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn('/login/', response['Location'])

    def test_user_without_company_gets_403(self):
        self.login(self.no_company)
        self.assertEqual(self.client.get(CATALOG_URL).status_code, 403)
        self.assertEqual(self.client.get(self.detail_url('architect')).status_code, 403)

    def test_viewer_of_company_opens_catalog_and_card(self):
        self.login(self.viewer)
        self.assertEqual(self.client.get(CATALOG_URL).status_code, 200)
        self.assertEqual(self.client.get(self.detail_url('architect')).status_code, 200)

    def test_superuser_without_company_opens(self):
        self.login(self.superuser)
        self.assertEqual(self.client.get(CATALOG_URL).status_code, 200)
        self.assertEqual(self.client.get(self.detail_url('architect')).status_code, 200)

    def test_superuser_needs_no_registry_to_see_matrix(self):
        self.login(self.superuser)
        html = self.client.get(CATALOG_URL).content.decode('utf-8')
        self.assertEqual(_row_count(html), 28)

    @override_settings(AI_CHECKS_ENABLED=False)
    def test_ai_checks_disabled_returns_404(self):
        self.assertEqual(self.client.get(CATALOG_URL).status_code, 404)
        self.assertEqual(self.client.get(self.detail_url('architect')).status_code, 404)
        self.login(self.viewer)
        self.assertEqual(self.client.get(CATALOG_URL).status_code, 404)
        self.assertEqual(self.client.get(self.detail_url('architect')).status_code, 404)

    def test_post_rejected_405_and_nothing_written(self):
        self.login(self.admin)
        before = (
            Position.objects.count(), Skill.objects.count(), SkillGrant.objects.count(),
        )
        for url in (CATALOG_URL, self.detail_url('architect')):
            with self.subTest(url=url):
                response = self.client.post(url, {'position': 'architect', 'skill': 'АР-RD-development'})
                self.assertEqual(response.status_code, 405)
        self.assertEqual(
            (Position.objects.count(), Skill.objects.count(), SkillGrant.objects.count()),
            before,
        )
        self.assertEqual(SkillGrant.objects.count(), 0)

    def test_unknown_position_code_is_404(self):
        self.login(self.viewer)
        for code in ('nope', 'policy-pending', 'АР-АРХ-01'):
            with self.subTest(code=code):
                self.assertEqual(self.client.get(self.detail_url(code)).status_code, 404)

    def test_other_company_does_not_see_foreign_company_data(self):
        self.login(self.other_viewer)
        response = self.client.get(CATALOG_URL)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertNotIn(self.company.name, html)
        self.assertNotIn(self.viewer.username, html)
        self.assertNotIn(self.admin.username, html)


class AgentCatalogListTests(AgentCatalogBase):
    def get_html(self, **params):
        response = self.client.get(CATALOG_URL, params)
        self.assertEqual(response.status_code, 200)
        return response.content.decode('utf-8')

    def test_catalog_has_subnav_with_active_institute_tab(self):
        self.login(self.viewer)
        html = self.get_html()
        self.assertIn('data-role="agent-builder-subnav"', html)
        tab = _tab(html, 'agent-builder-tab-institute-agents')
        self.assertIn(f'href="{reverse("institute:agent_catalog")}"', tab)
        self.assertIn('class="nav-link active"', tab)
        self.assertIn('aria-current="page"', tab)
        self.assertIn('Агенты института', html)
        # фильтры — обычная GET-форма, без CSRF-токена
        self.assertIn('method="get"', html)
        filters_form = html.split('data-role="agent-catalog-filters"')[1].split('</form>')[0]
        self.assertNotIn('csrfmiddlewaretoken', filters_form)

    def test_detail_keeps_institute_tab_active(self):
        self.login(self.viewer)
        html = self.client.get(self.detail_url('architect')).content.decode('utf-8')
        tab = _tab(html, 'agent-builder-tab-institute-agents')
        self.assertIn('class="nav-link active"', tab)
        self.assertIn('aria-current="page"', tab)

    def test_showcase_28_positions_with_origin_and_skill_counts(self):
        self.login(self.viewer)
        html = self.get_html()
        self.assertEqual(_row_count(html), 28)
        self.assertIn('Показано должностей: 28 из 28', html)
        self.assertEqual(html.count('data-origin="kept"'), 12)
        self.assertEqual(html.count('data-origin="renamed"'), 1)
        self.assertEqual(html.count('data-origin="merged"'), 3)
        self.assertEqual(html.count('data-origin="new"'), 12)
        for code, count in (
            ('normcontrol', 53), ('drafter', 48), ('calculator', 51),
            ('reviewer', 53), ('brigade-dispatcher', 0), ('assistant-gip', 3),
            ('structural-engineer', 7),
        ):
            with self.subTest(code=code):
                self.assertRegex(
                    html,
                    r'(?s)data-position-code="%s".*?data-role="agent-catalog-skills-count">%d'
                    % (re.escape(code), count),
                )
                self.assertIn(f'href="{self.detail_url(code)}"', html)
        # без должностей в БД — матрица v2: отдел «Институт», статус «не заведена»
        self.assertIn('>Институт<', html)
        self.assertIn('в реестре не заведена', html)
        self.assertNotIn('agent-catalog-empty', html)

    def test_stage_filter(self):
        self.login(self.viewer)
        self.assertEqual(_row_count(self.get_html(stage='RD')), 16)
        self.assertEqual(_row_count(self.get_html(stage='PP')), 14)
        self.assertEqual(_row_count(self.get_html(stage='PD')), 20)
        html = self.get_html(stage='RD')
        self.assertIn('Показано должностей: 16 из 28', html)
        self.assertIn('data-position-code="architect"', html)
        self.assertNotIn('data-position-code="assistant-gip"', html)

    def test_discipline_filter_and_stage_x_discipline(self):
        self.login(self.viewer)
        self.assertEqual(_row_count(self.get_html(discipline='КР')), 5)
        self.assertEqual(_row_count(self.get_html(discipline='ПЗ')), 4)
        html = self.get_html(stage='RD', discipline='КР')
        self.assertEqual(_row_count(html), 5)
        for code in ('structural-engineer', 'normcontrol', 'drafter', 'calculator', 'reviewer'):
            self.assertIn(f'data-position-code="{code}"', html)
        self.assertNotIn('data-position-code="architect"', html)
        # у ПЗ нет стадии РД → пустое состояние с подсказкой и сбросом
        empty = self.get_html(stage='RD', discipline='ПЗ')
        self.assertEqual(_row_count(empty), 0)
        self.assertIn('data-role="agent-catalog-empty"', empty)
        self.assertIn('Должностей по выбранным фильтрам не найдено', empty)
        self.assertIn('data-role="agent-catalog-empty-reset"', empty)

    def test_search_by_title_case_insensitive(self):
        self.login(self.viewer)
        html = self.get_html(q='нормоконтроль')
        self.assertEqual(_row_count(html), 1)
        self.assertIn('data-position-code="normcontrol"', html)
        self.assertEqual(_row_count(self.get_html(q='ИНЖЕНЕР')), 16)
        empty = self.get_html(q='нет такой должности')
        self.assertEqual(_row_count(empty), 0)
        self.assertIn('data-role="agent-catalog-empty"', empty)

    def test_unknown_filter_values_ignored(self):
        self.login(self.viewer)
        html = self.get_html(stage='ZZ', discipline='НЕТ', q='')
        self.assertEqual(_row_count(html), 28)
        self.assertNotIn('data-role="agent-catalog-reset"', html)

    def test_search_value_is_escaped(self):
        self.login(self.viewer)
        html = self.get_html(q='<script>alert(1)</script>')
        self.assertEqual(_row_count(html), 0)
        self.assertNotIn('<script>alert(1)</script>', html)

    def test_registered_position_shows_registry_department_and_status(self):
        registry.create_position(
            code='architect', title='Архитектор (реестр, фикстура)',
            department='АР', primary_model='test-model', task_cost_limit=Decimal('10.00'),
            task_time_limit_seconds=60, parallel_tasks=1,
        )
        self.login(self.viewer)
        html = self.get_html()
        self.assertRegex(
            html,
            r'(?s)data-position-code="architect".*?data-role="agent-catalog-department">АР<',
        )
        self.assertRegex(
            html,
            r'(?s)data-position-code="architect".*?data-role="agent-catalog-registry-status">В работе<',
        )


class AgentDetailTests(AgentCatalogBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.position = registry.create_position(
            code='architect', title='Архитектор (тестовая фикстура; код — канонический v2)',
            department='АР', primary_model='GigaChat-2-Max', fallback_model='GigaChat-2',
            task_cost_limit=Decimal('150.00'), task_time_limit_seconds=1800,
            parallel_tasks=3, tools=['mcp-sod.read'],
        )
        cls.approved_skill = registry.create_skill_version(
            code='АР-RD-development', title='Разработка — АР (РД)',
            owner='Тестовый Владелец (фикстура)',
            steps=[{
                'step_id': 's1', 'kind': 'llm',
                'prompt_ref': 'АР-RD-development/s1-v1',
            }],
        )
        registry.approve_skill(cls.approved_skill, eval_ref='eval-agent-catalog-fixture.v1')
        registry.issue_grant(
            position=cls.position, skill=cls.approved_skill,
            granted_by='Тестовый Руководитель (фикстура)', status='active',
            attested_at=timezone.now(), attested_by='Тестовый Аттестатор (фикстура)',
            attestation_ref='attestation://agent-catalog-fixture/v1',
            eval_ref='eval-agent-catalog-fixture.v1',
        )
        cls.pending_skill = registry.create_skill_version(
            code='АР-PD-development', title='Разработка — АР (ПД)',
            owner='Тестовый Владелец (фикстура)',
            steps=[{
                'step_id': 's1', 'kind': 'llm',
                'prompt_ref': 'АР-PD-development/s1-v1',
            }],
        )
        registry.approve_skill(cls.pending_skill, eval_ref='eval-agent-catalog-fixture.v2')
        registry.issue_grant(
            position=cls.position, skill=cls.pending_skill,
            granted_by='Тестовый Руководитель (фикстура)', status='pending',
        )
        cls.draft_skill = registry.create_skill_version(
            code='АР-PP-development', title='Разработка — АР (ПП)',
            owner='Тестовый Владелец (фикстура)',
            steps=[{
                'step_id': 's1', 'kind': 'llm',
                'prompt_ref': 'АР-PP-development/s1-v1',
            }],
        )

    def get_detail(self, code):
        self.login(self.viewer)
        response = self.client.get(self.detail_url(code))
        self.assertEqual(response.status_code, 200)
        return response.content.decode('utf-8')

    def test_profile_functions_disciplines_stages_and_role(self):
        html = self.get_detail('architect')
        self.assertIn('data-role="agent-detail-title"', html)
        self.assertIn('Архитектор', html)
        self.assertIn('ведущая должность (разработка)', html)
        self.assertRegex(html, r'data-role="agent-detail-functions">.*?Разработка')
        self.assertRegex(html, r'data-role="agent-detail-disciplines">.*?АР')
        self.assertRegex(html, r'data-role="agent-detail-disciplines">.*?ЗС')
        self.assertRegex(html, r'data-role="agent-detail-stages">.*?ПП')
        self.assertRegex(html, r'data-role="agent-detail-stages">.*?РД')
        self.assertIn('data-role="agent-detail-skills-count">4<', html)

    def test_skills_list_statuses_from_registry_or_draft(self):
        html = self.get_detail('architect')
        self.assertEqual(html.count('data-role="agent-skill-row"'), 4)
        # утверждённая версия в реестре — approved (v1)
        self.assertRegex(
            html,
            r'data-skill-code="АР-RD-development" data-skill-status="approved" data-in-registry="true"',
        )
        self.assertIn('утверждён (approved) · v1', html)
        # утверждённая версия с pending-выдачей — approved (допуск закрыт)
        self.assertRegex(
            html,
            r'data-skill-code="АР-PD-development" data-skill-status="approved" data-in-registry="true"',
        )
        # черновая версия в реестре — draft
        self.assertRegex(
            html,
            r'data-skill-code="АР-PP-development" data-skill-status="draft" data-in-registry="true"',
        )
        # навыка нет в реестре — «в реестре не заведён (draft)»
        self.assertRegex(
            html,
            r'data-skill-code="ЗС-PD-development" data-skill-status="draft" data-in-registry="false"',
        )
        self.assertIn('в реестре не заведён (draft)', html)
        self.assertRegex(html, r'(?s)data-skill-code="АР-PP-development".*?ведущая')

    def test_role_applicability_marks(self):
        # ПЗ-ПД-расчёт — применимость «по применимости» (п/п), роль ролевая
        html = self.get_detail('calculator')
        self.assertIn('ролевая должность', html)
        self.assertRegex(
            html,
            r'(?s)data-skill-code="ПЗ-PD-calculation".*?data-role="agent-skill-applicability"[^>]*>п/п',
        )
        self.assertRegex(
            html,
            r'(?s)data-skill-code="АР-RD-calculation".*?data-role="agent-skill-applicability"[^>]*>✔',
        )
        # чертёж у ПЗ неприменим (none) — навыка в матрице нет
        self.assertNotIn('data-skill-code="ПЗ-PD-drawing"', html)

    def test_active_grants_and_attestation_history(self):
        html = self.get_detail('architect')
        grants_card = html.split('data-role="agent-detail-grants-card"')[1]
        self.assertIn('data-role="agent-detail-grants"', grants_card)
        self.assertIn('data-role="agent-grant-row" data-skill-code="АР-RD-development"', grants_card)
        self.assertIn('Тестовый Аттестатор (фикстура)', grants_card)
        self.assertIn('attestation://agent-catalog-fixture/v1', grants_card)
        self.assertIn('eval-agent-catalog-fixture.v1', grants_card)
        # pending-выдача в активные не попадает, но видна в истории
        self.assertNotIn('data-skill-code="АР-PD-development"', grants_card.split('data-role="agent-detail-attestation-card"')[0])
        history = html.split('data-role="agent-detail-attestation-card"')[1]
        self.assertIn('data-skill-code="АР-PD-development"', history)
        self.assertIn('Ожидает аттестации (допуск закрыт)', history)
        self.assertIn('data-skill-code="АР-RD-development"', history)

    def test_registered_cards_show_policy_from_registry(self):
        html = self.get_detail('architect')
        self.assertIn('реестр БД (факт)', html)
        self.assertIn('GigaChat-2-Max', html)
        # Волна 4 (fail-closed): объявленный в БД mcp-sod.read не выдаётся —
        # адаптера нет; показывается как отклонённый, доступ закрыт.
        self.assertIn('не выданы (fail-closed — доступ закрыт)', html)
        self.assertIn('data-role="agent-detail-policy-tools-ignored"', html)
        self.assertIn('<code>mcp-sod.read</code>', html)
        # не-администратор не видит ссылок управления
        self.assertNotIn('data-role="agent-detail-manage"', html)

    def test_matrix_only_card_shows_proposal_policy_and_empty_grants(self):
        html = self.get_detail('technologist')
        self.assertIn('data-role="agent-detail-not-registered"', html)
        self.assertIn('проект v2 (требует подтверждения владельца)', html)
        self.assertIn('GigaChat-2-Max', html)
        self.assertIn('не выданы (fail-closed', html)
        self.assertIn('data-role="agent-detail-grants-empty"', html)
        self.assertIn('data-role="agent-detail-attestation-empty"', html)
        self.assertIn('в реестре не заведён (draft)', html)

    def test_position_without_skills_shows_empty_skills_state(self):
        html = self.get_detail('brigade-dispatcher')
        self.assertEqual(html.count('data-role="agent-skill-row"'), 0)
        self.assertIn('data-role="agent-detail-skills-empty"', html)
        self.assertIn('без навыков в матрице v2', html)

    def test_staff_attestation_admin_sees_manage_links(self):
        staff = User.objects.get(pk=self.admin.pk)
        staff.is_staff = True
        staff.save(update_fields=['is_staff'])
        self.login(staff)
        html = self.client.get(self.detail_url('architect')).content.decode('utf-8')
        self.assertIn('data-role="agent-detail-manage"', html)
        # волна 5: ссылки ведут в нативный интерфейс института, не в админку
        self.assertIn(reverse('institute:skill_grant_list'), html)
        self.assertIn(reverse('institute:skill_list'), html)
        self.assertNotIn('/admin/institute/', html)
        self.assertNotIn(reverse('admin:institute_skillgrant_changelist'), html)
        # и на карточке без должности в БД — ссылки на выдачи/аттестацию есть
        html = self.client.get(self.detail_url('technologist')).content.decode('utf-8')
        self.assertIn(reverse('institute:skill_grant_list'), html)
        self.assertNotIn('/admin/institute/', html)

    def test_staff_without_attestation_role_does_not_see_manage_links(self):
        staff = User.objects.get(pk=self.viewer.pk)
        staff.is_staff = True
        staff.save(update_fields=['is_staff'])
        self.login(staff)
        html = self.client.get(self.detail_url('architect')).content.decode('utf-8')
        self.assertNotIn('data-role="agent-detail-manage"', html)
        self.assertNotIn(reverse('admin:institute_skillgrant_changelist'), html)
        # вкладка навигации «Выдачи навыков» — просмотр доступен панели,
        # но ссылки управления в карточке скрыты
        self.assertNotIn('data-role="agent-detail-manage-grants"', html)


@override_settings(AI_CHECKS_ENABLED=True)
class InstituteAgentsTabVisibilityTests(AgentCatalogBase):
    """Видимость вкладки «Агенты института»: флаг ИИ-контура + права института."""

    def _allowed(self, user):
        request = RequestFactory().get('/')
        request.user = user
        return institute_agents(request)['institute_agents_allowed']

    def test_visible_only_with_flag_and_company_access(self):
        self.assertTrue(self._allowed(self.viewer))
        self.assertTrue(self._allowed(self.admin))
        self.assertTrue(self._allowed(self.superuser))
        self.assertFalse(self._allowed(self.no_company))
        self.assertFalse(self._allowed(AnonymousUser()))
        with override_settings(AI_CHECKS_ENABLED=False):
            self.assertFalse(self._allowed(self.viewer))
