"""Каталог навыков института «Навыки» и карточка навыка (волна 5+).

Проверяет: вкладка «Навыки» в под-навигации «ИИ-агенты» (активна на
``/institute/skills/`` и ``/institute/skills/<code>/``, порядок вкладок);
список показывает все 264 записи Skill (258 v2 + 6 старых), фильтры
дисциплина/стадия/функция/статус/поиск/должность-держатель/каталог, счётчики
и ссылки на карточки; карточка навыка рендерит разделы исследования (метод,
чек-лист, критерии, нормы с пометкой «ориентир, НЕ подтверждён», примеры,
источники, пробелы), актуальные выдачи только своей компании; старые навыки
без карточки показывают содержимое БД; XSS экранируется; права не ослаблены.
"""

from __future__ import annotations

import re

from django.test import TestCase, override_settings
from django.urls import reverse

from institute.domain import agent_skills as matrix
from institute.domain import research_cards_v2
from institute.domain.attestation_models import PositionEmployment
from institute.domain.models import (
    GrantStatus,
    Skill,
    SkillGrant,
)
from institute.domain.services import registry
from institute.tests import db_helpers
from institute.tests.ui_fixtures import make_superuser, make_user
from storage.domain.models import Company

SKILLS_URL = '/institute/skills/'
BADGE = 'ориентир, НЕ подтверждён — TODO проверить'


def _subnav(html: str) -> str:
    block = html.split('data-role="agent-builder-subnav"', 1)[1]
    return block.split('</nav>', 1)[0]


def _tab_attrs(html: str, role: str) -> str:
    nav = _subnav(html)
    marker = nav.index(f'data-role="{role}"')
    start = nav.rfind('<a', 0, marker)
    end = nav.index('>', marker)
    return nav[start:end]


def _count_attr(html: str, role: str) -> int:
    return len(re.findall(r'data-role="%s"' % re.escape(role), html))


def _bulk_skills(codes_with_titles) -> None:
    """Завести черновики через сервис реестра (bulk_create запрещён guard'ом)."""
    for code, title in codes_with_titles:
        db_helpers.make_skill(code=code, title=title)


@override_settings(AI_CHECKS_ENABLED=True)
class SkillCatalogBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(name='Компания каталога навыков')
        cls.other_company = Company.objects.create(name='Компания B каталога')
        cls.viewer = make_user('skills-viewer', cls.company, 'viewer')
        cls.staff_admin = make_user('skills-admin', cls.company, 'admin')
        cls.staff_admin.is_staff = True
        cls.staff_admin.save(update_fields=['is_staff'])
        cls.no_company = make_user('skills-no-company', None, 'viewer')
        cls.superuser = make_superuser('skills-root')
        cls.rail_position = db_helpers.make_position(
            code='rail-engineer', title='Инженер железнодорожных путей',
            department='ПЖ',
        )
        PositionEmployment.objects.create(
            position=cls.rail_position, company=cls.company,
            owner_user=cls.staff_admin, hired_by=cls.staff_admin,
            hired_by_label='Фикстура каталога навыков',
        )

    def login(self, user):
        self.client.force_login(user)


class SkillCatalogNavTests(SkillCatalogBase):
    def test_nav_has_skills_tab_active_on_list_and_detail(self):
        self.login(self.viewer)
        html = self.client.get(SKILLS_URL).content.decode('utf-8')
        nav = _subnav(html)
        self.assertIn('data-role="agent-builder-tab-institute-skills"', nav)
        attrs = _tab_attrs(html, 'agent-builder-tab-institute-skills')
        self.assertIn(f'href="{reverse("institute:skill_list")}"', attrs)
        self.assertIn('class="nav-link active"', attrs)
        self.assertIn('aria-current="page"', attrs)
        self.assertIn('>Навыки</a>', nav)
        grants_attrs = _tab_attrs(html, 'agent-builder-tab-institute-grants')
        self.assertNotIn(' active"', grants_attrs)
        self.assertNotIn('aria-current', grants_attrs)
        # Порядок вкладок: ... Выдачи навыков, Навыки, Находки ...
        order = [
            nav.index('data-role="agent-builder-tab-institute-agents"'),
            nav.index('data-role="agent-builder-tab-institute-grants"'),
            nav.index('data-role="agent-builder-tab-institute-skills"'),
            nav.index('data-role="agent-builder-tab-findings"'),
            nav.index('data-role="agent-builder-tab-observability"'),
        ]
        self.assertEqual(order, sorted(order))

        detail_url = reverse(
            'institute:skill_detail', kwargs={'code': 'ПЖ-RD-development'},
        )
        html = self.client.get(detail_url).content.decode('utf-8')
        attrs = _tab_attrs(html, 'agent-builder-tab-institute-skills')
        self.assertIn('class="nav-link active"', attrs)
        self.assertIn('aria-current="page"', attrs)
        self.assertNotIn(
            'active"', _tab_attrs(html, 'agent-builder-tab-institute-grants'),
        )

        html = self.client.get(reverse('institute:skill_grant_list')).content.decode('utf-8')
        attrs = _tab_attrs(html, 'agent-builder-tab-institute-grants')
        self.assertIn('class="nav-link active"', attrs)
        self.assertNotIn(
            'active"', _tab_attrs(html, 'agent-builder-tab-institute-skills'),
        )

    def test_skills_tab_hidden_when_ai_checks_disabled(self):
        self.login(self.viewer)
        with override_settings(AI_CHECKS_ENABLED=False):
            html = self.client.get(reverse('agent_builder:graphs')).content.decode('utf-8')
        nav = _subnav(html)
        self.assertNotIn('agent-builder-tab-institute-skills', nav)
        self.assertNotIn(reverse('institute:skill_list'), nav)
        self.assertNotIn(reverse('institute:skill_grant_list'), nav)

    def test_anonymous_redirected_and_no_company_403(self):
        detail_url = reverse(
            'institute:skill_detail', kwargs={'code': 'ПЖ-RD-development'},
        )
        for url in (SKILLS_URL, detail_url):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn('/login/', response['Location'])
        self.login(self.no_company)
        self.assertEqual(self.client.get(SKILLS_URL).status_code, 403)
        self.assertEqual(self.client.get(detail_url).status_code, 403)

    @override_settings(AI_CHECKS_ENABLED=False)
    def test_ai_checks_disabled_detail_404(self):
        self.login(self.viewer)
        detail_url = reverse(
            'institute:skill_detail', kwargs={'code': 'ПЖ-RD-development'},
        )
        self.assertEqual(self.client.get(detail_url).status_code, 404)


class SkillCatalogListTests(SkillCatalogBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        legacy = [(f'OLD-SKILL-{index:02d}', f'Старый навык {index}') for index in range(6)]
        matrix_rows = [(code, f'Навык матрицы {code}') for code in matrix.SKILL_CODES]
        _bulk_skills(legacy + matrix_rows)

    def test_shows_all_264_and_catalog_filter(self):
        self.login(self.viewer)
        response = self.client.get(SKILLS_URL)
        self.assertEqual(response.status_code, 200)
        ctx = response.context
        self.assertEqual(len(matrix.SKILLS), 258)
        self.assertEqual(ctx['skills_total'], 264)
        self.assertEqual(ctx['v2_total'], 258)
        self.assertEqual(ctx['legacy_total'], 6)
        html = response.content.decode('utf-8')
        self.assertIn('Найдено: 264 из 264', html)
        self.assertRegex(html, r'data-role="skill-total-count">264<')
        self.assertEqual(_count_attr(html, 'skill-row'), 25)
        self.assertIn('data-role="skill-pagination"', html)
        # последняя страница — остаток 14 записей
        last = self.client.get(SKILLS_URL, {'page': 11})
        self.assertEqual(_count_attr(last.content.decode('utf-8'), 'skill-row'), 14)

        v2 = self.client.get(SKILLS_URL, {'catalog': 'v2'})
        self.assertEqual(v2.context['total_count'], 258)
        self.assertIn('Найдено: 258 из 264', v2.content.decode('utf-8'))
        old = self.client.get(SKILLS_URL, {'catalog': 'legacy'})
        self.assertEqual(old.context['total_count'], 6)
        html_old = old.content.decode('utf-8')
        self.assertEqual(_count_attr(html_old, 'skill-row'), 6)
        self.assertNotIn('data-skill-code="ПЖ-RD-development"', html_old)

        stage_total = sum(
            item['count'] for item in response.context['stage_counter_rows']
        )
        self.assertEqual(stage_total, 258)
        for item in response.context['stage_counter_rows']:
            self.assertRegex(
                html,
                r'data-role="skill-stage-count" data-stage="%s">%d<' % (
                    item['code'], item['count'],
                ),
            )

    def test_filters_discipline_stage_function_position_search_status(self):
        self.login(self.viewer)

        def totals(params):
            return self.client.get(SKILLS_URL, params).context['total_count']

        self.assertEqual(totals({'discipline': 'ПЖ'}), 5)
        self.assertEqual(
            totals({'stage': 'PP'}),
            len([spec for spec in matrix.SKILLS if spec.stage == 'PP']),
        )
        self.assertEqual(
            totals({'stage': 'PD'}),
            len([spec for spec in matrix.SKILLS if spec.stage == 'PD']),
        )
        self.assertEqual(
            totals({'stage': 'RD'}),
            len([spec for spec in matrix.SKILLS if spec.stage == 'RD']),
        )
        self.assertEqual(
            totals({'function': 'normcontrol'}),
            len([spec for spec in matrix.SKILLS if spec.function == 'normcontrol']),
        )
        response = self.client.get(SKILLS_URL, {
            'discipline': 'ПЖ', 'stage': 'RD', 'function': 'development',
        })
        html = response.content.decode('utf-8')
        self.assertEqual(response.context['total_count'], 1)
        rows = re.findall(r'<tr[^>]*data-role="skill-row"[^>]*>', html)
        self.assertEqual(len(rows), 1)
        self.assertIn('ПЖ-RD-development', rows[0])
        self.assertIn(
            'Инженер железнодорожных путей (rail-engineer)',
            html,
        )
        for value in ('rail-engineer', 'Инженер железнодорожных путей'):
            self.assertEqual(totals({'position': value}), 1, value)
        self.assertEqual(totals({'position': 'несуществующая-должность'}), 0)
        self.assertEqual(totals({'q': 'ПЖ-RD'}), 5)
        self.assertEqual(totals({'q': 'OLD-SKILL-03'}), 1)
        self.assertEqual(totals({'status': 'draft'}), 264)
        self.assertEqual(totals({'status': 'approved'}), 0)
        combined = self.client.get(SKILLS_URL, {
            'discipline': 'АР', 'stage': 'PD', 'function': 'review',
        })
        rows = re.findall(
            r'<tr[^>]*data-role="skill-row"[^>]*>', combined.content.decode('utf-8'),
        )
        self.assertEqual(len(rows), 1)
        self.assertIn('АР-PD-review', rows[0])

    def test_row_links_to_skill_detail(self):
        self.login(self.viewer)
        html = self.client.get(SKILLS_URL, {'q': 'ПЖ-RD-development'}).content.decode('utf-8')
        detail = reverse(
            'institute:skill_detail', kwargs={'code': 'ПЖ-RD-development'},
        )
        self.assertIn(f'href="{detail}" data-role="skill-detail-link"', html)
        self.assertIn(f'href="{detail}" data-role="skill-title-link"', html)


class SkillDetailResearchTests(SkillCatalogBase):
    def test_card_renders_research_sections(self):
        cards = research_cards_v2.load_cards()
        self.login(self.viewer)
        for code in ('ПЖ-RD-development', 'АР-PD-review', 'СМ-PD-normcontrol'):
            with self.subTest(code=code):
                card = cards[code]
                url = reverse('institute:skill_detail', kwargs={'code': code})
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode('utf-8')
                self.assertIn(code, html)
                self.assertIn(str(card['title']), html)
                self.assertIn(str(card['discipline_title']), html)
                self.assertIn(str(card['stage_label']), html)
                self.assertIn(str(card['function_title']), html)
                mark = matrix.APPLICABILITY_MARKS[card['applicability']]
                self.assertIn(f'data-role="skill-applicability">{mark}<', html)
                # Разделы исследования
                for marker in (
                    'data-role="skill-section-purpose"',
                    'data-role="skill-section-scope"',
                    'data-role="skill-section-inputs"',
                    'data-role="skill-section-outputs"',
                    'data-role="skill-section-method"',
                    'data-role="skill-section-checklist"',
                    'data-role="skill-section-acceptance"',
                    'data-role="skill-section-citation-rules"',
                    'data-role="skill-section-abstention-rules"',
                    'data-role="skill-section-norms"',
                    'data-role="skill-section-examples"',
                    'data-role="skill-section-sources"',
                    'data-role="skill-section-gaps"',
                ):
                    self.assertIn(marker, html)
                self.assertIn(str(card['purpose'])[:60], html)
                self.assertIn(str(card['method'][0])[:60], html)
                self.assertIn(str(card['checklist'][0])[:60], html)
                self.assertIn(str(card['acceptance_criteria'][0])[:60], html)
                self.assertIn(str(card['citation_rules'][0])[:60], html)
                self.assertIn(str(card['abstention_rules'][0])[:60], html)
                self.assertIn(str(card['gaps'][0])[:60], html)
                self.assertIn(str(card['examples'][0]['input'])[:60], html)
                # Нормы: каждая строка помечена как неподтверждённая
                self.assertIn('Нормы (norms)', html)
                self.assertIn(BADGE, html)
                self.assertEqual(
                    _count_attr(html, 'skill-norm-row'), len(card['norms']),
                )
                self.assertEqual(
                    html.count('data-unconfirmed="true"'), len(card['norms']),
                )
                # бейдж в заголовке раздела + по одному на каждую норму
                self.assertEqual(html.count(BADGE), len(card['norms']) + 1)
                # Источники: URL, тип, лицензия
                self.assertEqual(
                    _count_attr(html, 'skill-source-row'), len(card['sources']),
                )
                first_source = card['sources'][0]
                self.assertIn(str(first_source['url']), html)
                self.assertIn(str(first_source['type_label']), html)
                self.assertIn(str(first_source['license'])[:30], html)
                # Должность-держатель из матрицы
                spec = matrix.SKILL_BY_CODE[code]
                holder_title = matrix.POSITION_BY_CODE[spec.positions[0]].title
                self.assertIn(holder_title, html)
                # Черновик исследования — явная пометка
                self.assertIn('data-role="skill-research-draft-note"', html)

    def test_old_skill_without_card_shows_db_content(self):
        skill = db_helpers.make_skill(
            code='OLD-LEGACY-01', title='Старый навык без карточки',
            description='Описание старого навыка из БД',
        )
        self.login(self.viewer)
        url = reverse('institute:skill_detail', kwargs={'code': skill.code})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('Старый навык без карточки', html)
        self.assertIn('Описание старого навыка из БД', html)
        self.assertIn('data-role="skill-legacy-note"', html)
        self.assertIn('data-role="skill-db-content"', html)
        self.assertIn('parse_section_index', html)
        self.assertIn('s2', html)
        self.assertNotIn('data-role="skill-section-norms"', html)
        self.assertNotIn('data-role="skill-no-db-version"', html)

    def test_v2_code_absent_in_db_shows_stub_card(self):
        self.login(self.viewer)
        url = reverse(
            'institute:skill_detail', kwargs={'code': 'ПЖ-RD-development'},
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('data-role="skill-no-db-version"', html)
        self.assertIn('data-role="skill-section-purpose"', html)
        self.assertNotIn('data-role="skill-version-row"', html)

    def test_unknown_code_404(self):
        self.login(self.viewer)
        url = reverse('institute:skill_detail', kwargs={'code': 'NO-SUCH-CODE'})
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_legacy_skill_xss_is_escaped(self):
        payload = '<script>alert("xss")</script>'
        skill = db_helpers.make_skill(
            code='OLD-XSS-01', title='Заголовок ' + payload,
            description='Описание ' + payload,
        )
        self.login(self.viewer)
        html = self.client.get(
            reverse('institute:skill_detail', kwargs={'code': skill.code}),
        ).content.decode('utf-8')
        self.assertNotIn(payload, html)
        self.assertIn('&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;', html)


class SkillDetailGrantsScopeTests(SkillCatalogBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.skill = db_helpers.make_approved_skill(
            code='ПЖ-RD-development', title='Разработка — ПЖ (РД)',
        )
        cls.grant_own = db_helpers.make_grant(
            cls.rail_position, cls.skill, granted_by='Выдал Человек A',
        )
        registry.attest_grant(
            cls.grant_own, attested_by='Аттестовал Человек A',
            attestation_ref='attestation://a/v1', eval_ref=cls.skill.eval_ref,
        )
        cls.foreign_company = Company.objects.create(name='Чужая компания B')
        cls.foreign_position = db_helpers.make_position(
            code='foreign-rail-01', title='Чужая должность B',
        )
        PositionEmployment.objects.create(
            position=cls.foreign_position, company=cls.foreign_company,
            owner_user=cls.staff_admin, hired_by=cls.staff_admin,
            hired_by_label='Фикстура B',
        )
        cls.grant_foreign = db_helpers.make_grant(
            cls.foreign_position, cls.skill, granted_by='Выдал Человек B',
        )

    def _detail_html(self, user):
        self.client.force_login(user)
        url = reverse(
            'institute:skill_detail', kwargs={'code': 'ПЖ-RD-development'},
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.content.decode('utf-8')

    def test_own_company_sees_only_own_grants(self):
        html = self._detail_html(self.viewer)
        self.assertIn('Выдал Человек A', html)
        self.assertIn('Аттестовал Человек A', html)
        self.assertIn('attestation://a/v1', html)
        self.assertNotIn('Выдал Человек B', html)
        self.assertNotIn('Чужая должность B', html)
        self.assertEqual(_count_attr(html, 'skill-grant-row'), 1)
        self.assertIn(f'data-grant-id="{self.grant_own.pk}"', html)

    def test_superuser_sees_all_companies_grants(self):
        html = self._detail_html(self.superuser)
        self.assertIn('Выдал Человек A', html)
        self.assertIn('Выдал Человек B', html)
        self.assertEqual(_count_attr(html, 'skill-grant-row'), 2)

    def test_foreign_company_user_sees_only_foreign_grant(self):
        user_b = make_user('skills-viewer-b', self.foreign_company, 'viewer')
        html = self._detail_html(user_b)
        self.assertIn('Выдал Человек B', html)
        self.assertNotIn('Выдал Человек A', html)
        self.assertEqual(_count_attr(html, 'skill-grant-row'), 1)
        self.assertIn(f'data-grant-id="{self.grant_foreign.pk}"', html)


class SkillCrossLinksTests(SkillCatalogBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.skill = db_helpers.make_approved_skill(
            code='ПЖ-RD-development', title='Разработка — ПЖ (РД)',
        )
        cls.grant = db_helpers.make_grant(cls.rail_position, cls.skill)

    def test_grants_and_coverage_link_to_skill_card(self):
        self.login(self.staff_admin)
        detail = reverse(
            'institute:skill_detail', kwargs={'code': 'ПЖ-RD-development'},
        )
        html = self.client.get(reverse('institute:skill_grant_list')).content.decode('utf-8')
        self.assertIn('data-role="grant-skill-link"', html)
        self.assertIn(f'href="{detail}"', html)
        html = self.client.get(reverse('institute:skill_coverage')).content.decode('utf-8')
        self.assertIn('data-role="coverage-skill-link"', html)
        self.assertIn(f'href="{detail}"', html)

    def test_detail_back_links_to_list_and_position(self):
        self.login(self.viewer)
        detail = reverse(
            'institute:skill_detail', kwargs={'code': 'ПЖ-RD-development'},
        )
        html = self.client.get(detail).content.decode('utf-8')
        self.assertIn('data-role="skill-detail-back-list"', html)
        self.assertIn(f'href="{reverse("institute:skill_list")}"', html)
        self.assertIn('data-role="skill-detail-position-link"', html)
        self.assertIn(
            f'href="{reverse("institute:agent_detail", args=["rail-engineer"])}"',
            html,
        )
        self.assertIn('data-role="skill-detail-grants-link"', html)
        # Версия из БД и её статус в паспорте
        self.assertIn('v1', html)
        self.assertIn(self.skill.owner, html)


class SkillListGrantCountersTests(SkillCatalogBase):
    def test_active_grants_counter_only_own_company(self):
        skill = db_helpers.make_approved_skill(
            code='ПЖ-RD-development', title='Разработка — ПЖ (РД)',
        )
        own_grant = db_helpers.make_grant(self.rail_position, skill)
        registry.attest_grant(
            own_grant, attested_by='Аттестатор A',
            attestation_ref='attestation://own/v1', eval_ref=skill.eval_ref,
        )
        other_company = Company.objects.create(name='Компания выдачи B')
        other_position = db_helpers.make_position(
            code='other-rail-01', title='Другая должность',
        )
        PositionEmployment.objects.create(
            position=other_position, company=other_company,
            owner_user=self.staff_admin, hired_by=self.staff_admin,
            hired_by_label='Фикстура выдачи B',
        )
        foreign_grant = db_helpers.make_grant(other_position, skill)
        registry.attest_grant(
            foreign_grant, attested_by='Аттестатор B',
            attestation_ref='attestation://other/v1', eval_ref=skill.eval_ref,
        )
        self.login(self.viewer)
        html = self.client.get(
            SKILLS_URL, {'q': 'ПЖ-RD-development'},
        ).content.decode('utf-8')
        self.assertRegex(html, r'data-role="skill-active-grants">1<')
        self.assertEqual(GrantStatus.ACTIVE, 'active')
        self.assertEqual(SkillGrant.objects.filter(skill=skill).count(), 2)
