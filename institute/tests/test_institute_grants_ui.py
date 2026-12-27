"""Тесты нативного интерфейса «Выдачи и аттестация навыков» (волна 5).

Страницы ``/institute/grants/`` и ``/institute/skills/``: доступ (аноним → login,
без прав → 403/скрытие форм, staff + право аттестации → 200 и формы), список,
фильтры, пагинация, счётчики; успешные POST (одобрение версии, выдача,
аттестация, приостановка, отзыв) меняют статусы через доменные сервисы;
ошибки валидации не пишут в БД; CSRF; отсутствие admin-ссылок на страницах
каталога/покрытия и ссылки на нативные страницы; XSS-экранирование.
"""

from __future__ import annotations

import re

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from institute.domain.models import (
    GrantStatus,
    Position,
    Skill,
    SkillGrant,
    SkillStatus,
)
from institute.domain.services import registry
from institute.domain.attestation_models import AttestationEvent
from institute.tests import db_helpers
from institute.tests.ui_fixtures import make_superuser, make_user
from storage.domain.models import Company

GRANTS_URL = '/institute/grants/'
SKILLS_URL = '/institute/skills/'


def _rows(html: str) -> list[str]:
    return re.findall(r'<tr[^>]*data-role="grant-row"[^>]*>', html)


def _skill_rows(html: str) -> list[str]:
    return re.findall(r'<tr[^>]*data-role="skill-row"[^>]*>', html)


@override_settings(AI_CHECKS_ENABLED=True)
class GrantsUiBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(name='Компания выдач (фикстура)')
        cls.viewer = make_user('grants-viewer', cls.company, 'viewer')
        cls.nonstaff_admin = make_user('grants-admin-nostaff', cls.company, 'admin')
        cls.staff_admin = make_user('grants-staff-admin', cls.company, 'admin')
        cls.staff_admin.is_staff = True
        cls.staff_admin.save(update_fields=['is_staff'])
        cls.staff_viewer = make_user('grants-staff-viewer', cls.company, 'viewer')
        cls.staff_viewer.is_staff = True
        cls.staff_viewer.save(update_fields=['is_staff'])
        cls.no_company = make_user('grants-no-company', None, 'viewer')
        cls.superuser = make_superuser('grants-root')

        # Прод-код kept-должности (алиас architect) + вторая должность.
        cls.position = db_helpers.make_position(
            code='АР-АРХ-01', title='Архитектор', department='АР',
        )
        cls.other_position = db_helpers.make_position(
            code='ВК-ИНЖ-01', title='Инженер ВК', department='ВК',
        )
        cls.skill_approved = db_helpers.make_approved_skill(
            code='АР-RD-development', title='Разработка — АР (РД)',
        )
        cls.skill_approved_vk = db_helpers.make_approved_skill(
            code='ВК-RD-development', title='Разработка — ВК (РД)',
        )
        cls.skill_draft = db_helpers.make_skill(
            code='ТЕСТ-ЧЕРНОВИК-01', title='Черновик навыка (фикстура)',
        )
        cls.grant_pending = db_helpers.make_grant(
            cls.position, cls.skill_approved,
            granted_by='Выдал Человек (фикстура)',
        )
        cls.grant_active = db_helpers.make_grant(
            cls.other_position, cls.skill_approved_vk,
            granted_by='Выдал Человек (фикстура)',
        )
        registry.attest_grant(
            cls.grant_active,
            attested_by='Аттестовал Человек (фикстура)',
            attestation_ref='attestation://fixture/v1',
            eval_ref=cls.skill_approved_vk.eval_ref,
        )

    def login(self, user):
        self.client.force_login(user)


class GrantsUiAccessTests(GrantsUiBase):
    def test_anonymous_redirected_to_login(self):
        for url in (GRANTS_URL, SKILLS_URL):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn('/login/', response['Location'])

    def test_user_without_company_gets_403(self):
        self.login(self.no_company)
        self.assertEqual(self.client.get(GRANTS_URL).status_code, 403)
        self.assertEqual(self.client.get(SKILLS_URL).status_code, 403)

    @override_settings(AI_CHECKS_ENABLED=False)
    def test_ai_checks_disabled_returns_404(self):
        self.login(self.staff_admin)
        self.assertEqual(self.client.get(GRANTS_URL).status_code, 404)
        self.assertEqual(self.client.get(SKILLS_URL).status_code, 404)

    def test_viewer_reads_but_does_not_see_action_forms(self):
        self.login(self.viewer)
        html = self.client.get(GRANTS_URL).content.decode('utf-8')
        self.assertEqual(len(_rows(html)), 2)
        self.assertNotIn('data-role="grant-attest-form"', html)
        self.assertNotIn('data-role="grant-suspend-form"', html)
        self.assertNotIn('data-role="grant-revoke-form"', html)
        self.assertIn('data-role="grant-readonly-note"', html)
        html = self.client.get(SKILLS_URL).content.decode('utf-8')
        self.assertNotIn('data-role="grant-issue-form"', html)
        self.assertNotIn('data-role="skill-approve-form"', html)

    def test_staff_admin_sees_all_action_forms(self):
        self.login(self.staff_admin)
        html = self.client.get(GRANTS_URL).content.decode('utf-8')
        self.assertIn('data-role="grant-attest-form"', html)
        self.assertIn('data-role="grant-suspend-form"', html)
        self.assertIn('data-role="grant-revoke-form"', html)
        self.assertNotIn('data-role="grant-readonly-note"', html)
        html = self.client.get(SKILLS_URL).content.decode('utf-8')
        self.assertIn('data-role="grant-issue-form"', html)
        self.assertIn('data-role="skill-approve-form"', html)

    def test_staff_without_attestation_role_does_not_see_forms(self):
        self.login(self.staff_viewer)
        self.assertEqual(self.client.get(GRANTS_URL).status_code, 200)
        html = self.client.get(GRANTS_URL).content.decode('utf-8')
        self.assertNotIn('data-role="grant-attest-form"', html)
        html = self.client.get(SKILLS_URL).content.decode('utf-8')
        self.assertNotIn('data-role="grant-issue-form"', html)
        self.assertNotIn('data-role="skill-approve-form"', html)

    def test_non_staff_admin_gets_200_but_no_forms(self):
        self.login(self.nonstaff_admin)
        self.assertEqual(self.client.get(GRANTS_URL).status_code, 200)
        html = self.client.get(GRANTS_URL).content.decode('utf-8')
        self.assertNotIn('data-role="grant-attest-form"', html)

    def test_superuser_opens_and_manages(self):
        self.login(self.superuser)
        self.assertEqual(self.client.get(GRANTS_URL).status_code, 200)
        self.assertIn(
            'data-role="grant-attest-form"',
            self.client.get(GRANTS_URL).content.decode('utf-8'),
        )

    def test_post_without_rights_is_403_and_nothing_written(self):
        before = (
            SkillGrant.objects.count(),
            Skill.objects.get(pk=self.skill_draft.pk).status,
            SkillGrant.objects.get(pk=self.grant_pending.pk).status,
        )
        post_urls = (
            reverse('institute:skill_approve', args=[self.skill_draft.pk]),
            reverse('institute:grant_issue'),
            reverse('institute:grant_attest', args=[self.grant_pending.pk]),
            reverse('institute:grant_suspend', args=[self.grant_active.pk]),
            reverse('institute:grant_revoke', args=[self.grant_pending.pk]),
        )
        for user in (self.viewer, self.nonstaff_admin, self.staff_viewer):
            self.login(user)
            for url in post_urls:
                with self.subTest(user=user.username, url=url):
                    response = self.client.post(url, {
                        'position': self.position.pk, 'skill': self.skill_approved.pk,
                        'eval_ref': self.skill_approved.eval_ref,
                        'attestation_ref': 'protocol://x', 'reason': 'test',
                    })
                    self.assertEqual(response.status_code, 403)
        self.assertEqual(SkillGrant.objects.count(), before[0])
        self.assertEqual(Skill.objects.get(pk=self.skill_draft.pk).status, before[1])
        self.assertEqual(SkillGrant.objects.get(pk=self.grant_pending.pk).status, before[2])

    def test_anonymous_post_redirected_to_login(self):
        response = self.client.post(
            reverse('institute:grant_attest', args=[self.grant_pending.pk]),
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response['Location'])

    def test_get_action_urls_are_405(self):
        self.login(self.staff_admin)
        for url in (
            reverse('institute:grant_issue'),
            reverse('institute:grant_attest', args=[self.grant_pending.pk]),
            reverse('institute:grant_suspend', args=[self.grant_active.pk]),
            reverse('institute:grant_revoke', args=[self.grant_pending.pk]),
            reverse('institute:skill_approve', args=[self.skill_draft.pk]),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 405)

    def test_csrf_enforced(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.staff_admin)
        response = client.post(
            reverse('institute:grant_revoke', args=[self.grant_pending.pk]),
            {'reason': 'без токена'},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            SkillGrant.objects.get(pk=self.grant_pending.pk).status,
            GrantStatus.PENDING,
        )
        # С токеном из формы страницы — действие проходит.
        page = client.get(GRANTS_URL)
        token = page.cookies['csrftoken'].value
        response = client.post(
            reverse('institute:grant_revoke', args=[self.grant_pending.pk]),
            {'reason': 'с токеном', 'csrfmiddlewaretoken': token},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            SkillGrant.objects.get(pk=self.grant_pending.pk).status,
            GrantStatus.REVOKED,
        )


class GrantsUiListTests(GrantsUiBase):
    def test_default_shows_all_statuses(self):
        self.login(self.viewer)
        html = self.client.get(GRANTS_URL).content.decode('utf-8')
        rows = _rows(html)
        self.assertEqual(len(rows), 2)
        statuses = set(re.findall(r'data-status="([a-z]+)"', ' '.join(rows)))
        self.assertEqual(statuses, {'pending', 'active'})

    def test_status_counters(self):
        self.login(self.viewer)
        html = self.client.get(GRANTS_URL).content.decode('utf-8')
        for code, count in (('pending', 1), ('active', 1), ('revoked', 0),
                            ('suspended', 0), ('archived', 0)):
            with self.subTest(status=code):
                self.assertRegex(
                    html,
                    r'data-role="grant-status-count" data-status="%s">%d<' % (code, count),
                )

    def test_filter_by_prod_position_code(self):
        self.login(self.viewer)
        html = self.client.get(GRANTS_URL, {'position': 'АР-АРХ-01'}).content.decode('utf-8')
        rows = _rows(html)
        self.assertEqual(len(rows), 1)
        self.assertIn('АР-RD-development', html)
        self.assertNotIn('ВК-RD-development', html)

    def test_filter_by_canonical_slug_finds_prod_code_grant(self):
        """Алиас kept-должности: фильтр по v2 slug находит выдачу прод-кода."""
        self.login(self.viewer)
        html = self.client.get(GRANTS_URL, {'position': 'architect'}).content.decode('utf-8')
        rows = _rows(html)
        self.assertEqual(len(rows), 1)
        self.assertIn('АР-АРХ-01', html)
        self.assertIn('АР-RD-development', html)

    def test_filter_by_skill_and_status_and_search(self):
        self.login(self.viewer)
        html = self.client.get(GRANTS_URL, {'skill': 'ВК-RD'}).content.decode('utf-8')
        self.assertEqual(len(_rows(html)), 1)
        self.assertNotIn('АР-RD-development', html)
        html = self.client.get(GRANTS_URL, {'status': 'pending'}).content.decode('utf-8')
        rows = _rows(html)
        self.assertEqual(len(rows), 1)
        self.assertIn('data-status="pending"', rows[0])
        html = self.client.get(GRANTS_URL, {'q': 'аттестовал человек'}).content.decode('utf-8')
        rows = _rows(html)
        self.assertEqual(len(rows), 1)
        self.assertIn('data-status="active"', rows[0])
        html = self.client.get(GRANTS_URL, {'q': 'attestation://fixture/v1'}).content.decode('utf-8')
        self.assertEqual(len(_rows(html)), 1)

    def test_unknown_status_filter_ignored_and_empty_result(self):
        self.login(self.viewer)
        html = self.client.get(GRANTS_URL, {'status': 'bogus'}).content.decode('utf-8')
        self.assertEqual(len(_rows(html)), 2)
        html = self.client.get(GRANTS_URL, {'skill': 'нет-такого-кода'}).content.decode('utf-8')
        self.assertEqual(len(_rows(html)), 0)
        self.assertIn('data-role="grant-empty"', html)

    def test_pagination_grants(self):
        for index in range(28):
            position = db_helpers.make_position(
                code=f'PAG-POS-{index:02d}', title=f'Должность пагинации {index}',
            )
            skill = db_helpers.make_approved_skill(
                code=f'PAG-{index:02d}', title=f'Навык пагинации {index}',
            )
            db_helpers.make_grant(position, skill)
        self.login(self.viewer)
        html = self.client.get(GRANTS_URL).content.decode('utf-8')
        self.assertEqual(len(_rows(html)), 25)
        self.assertIn('data-role="grant-pagination"', html)
        html2 = self.client.get(GRANTS_URL, {'page': 2}).content.decode('utf-8')
        self.assertEqual(len(_rows(html2)), 5)

    def test_skills_list_columns_and_status_counts(self):
        self.login(self.viewer)
        html = self.client.get(SKILLS_URL).content.decode('utf-8')
        rows = _skill_rows(html)
        self.assertGreaterEqual(len(rows), 3)
        self.assertIn('АР-RD-development', html)
        self.assertIn('Разработка — АР (РД)', html)
        self.assertIn('data-role="skill-active-grants"', html)
        self.assertRegex(
            html, r'data-role="skill-status-count" data-status="approved">\d+<',
        )
        self.assertRegex(
            html, r'data-role="skill-status-count" data-status="draft">\d+<',
        )

    def test_skills_filters(self):
        self.login(self.viewer)
        html = self.client.get(SKILLS_URL, {'status': 'draft'}).content.decode('utf-8')
        rows = _skill_rows(html)
        self.assertEqual(len(rows), 1)
        self.assertIn('ТЕСТ-ЧЕРНОВИК-01', rows[0])
        html = self.client.get(SKILLS_URL, {'discipline': 'ВК', 'stage': 'RD',
                                             'function': 'development'}).content.decode('utf-8')
        rows = _skill_rows(html)
        self.assertEqual(len(rows), 1)
        self.assertIn('ВК-RD-development', rows[0])
        html = self.client.get(SKILLS_URL, {'q': 'Черновик навыка'}).content.decode('utf-8')
        self.assertEqual(len(_skill_rows(html)), 1)

    def test_skills_pagination(self):
        for index in range(28):
            db_helpers.make_skill(code=f'PAG-SKILL-{index:02d}', title=f'Навык {index}')
        self.login(self.viewer)
        html = self.client.get(SKILLS_URL).content.decode('utf-8')
        self.assertEqual(len(_skill_rows(html)), 25)
        self.assertIn('data-role="skill-pagination"', html)
        html2 = self.client.get(SKILLS_URL, {'page': 2}).content.decode('utf-8')
        self.assertGreaterEqual(len(_skill_rows(html2)), 6)


class GrantsUiActionTests(GrantsUiBase):
    def setUp(self):
        self.client.force_login(self.staff_admin)

    def test_approve_skill_success(self):
        url = reverse('institute:skill_approve', args=[self.skill_draft.pk])
        response = self.client.post(url, {'eval_ref': 'eval://frozen/2026-12'})
        self.assertEqual(response.status_code, 302)
        self.assertIn('/institute/skills/', response['Location'])
        skill = Skill.objects.get(pk=self.skill_draft.pk)
        self.assertEqual(skill.status, SkillStatus.APPROVED)
        self.assertEqual(skill.eval_ref, 'eval://frozen/2026-12')
        page = self.client.get(response['Location']).content.decode('utf-8')
        self.assertIn('data-role="flash-message"', page)
        self.assertIn('утверждена', page)

    def test_approve_non_draft_gives_error_and_no_change(self):
        url = reverse('institute:skill_approve', args=[self.skill_approved.pk])
        response = self.client.post(url, {'eval_ref': 'eval://other'}, follow=True)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('alert-danger', html)
        self.assertIn('только черновик', html)
        skill = Skill.objects.get(pk=self.skill_approved.pk)
        self.assertEqual(skill.status, SkillStatus.APPROVED)
        self.assertNotEqual(skill.eval_ref, 'eval://other')

    def test_approve_draft_without_eval_ref_gives_error(self):
        url = reverse('institute:skill_approve', args=[self.skill_draft.pk])
        response = self.client.post(url, {'eval_ref': ''}, follow=True)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('alert-danger', html)
        self.assertEqual(Skill.objects.get(pk=self.skill_draft.pk).status, SkillStatus.DRAFT)

    def test_issue_grant_success(self):
        before = SkillGrant.objects.count()
        response = self.client.post(reverse('institute:grant_issue'), {
            'position': self.position.pk, 'skill': self.skill_draft.pk,
        })
        # Черновик выдать нельзя (И6) — ошибка, записи нет.
        self.assertEqual(response.status_code, 302)
        self.assertEqual(SkillGrant.objects.count(), before)
        response = self.client.post(reverse('institute:grant_issue'), {
            'position': self.other_position.pk,
            'skill': self.skill_approved.pk,
            'owner': 'Владелец выдачи',
        })
        self.assertEqual(response.status_code, 302)
        self.assertIn('/institute/grants/', response['Location'])
        grant = SkillGrant.objects.get(position=self.other_position, skill=self.skill_approved)
        self.assertEqual(grant.status, GrantStatus.PENDING)
        self.assertEqual(grant.granted_by, 'grants-staff-admin')
        self.assertEqual(grant.owner, 'Владелец выдачи')
        self.assertIsNone(grant.attested_at)

    def test_issue_duplicate_gives_error(self):
        before = SkillGrant.objects.count()
        response = self.client.post(reverse('institute:grant_issue'), {
            'position': self.position.pk, 'skill': self.skill_approved.pk,
        }, follow=True)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('alert-danger', html)
        self.assertIn('уже существует', html)
        self.assertEqual(SkillGrant.objects.count(), before)

    def test_issue_missing_choice_gives_error(self):
        before = SkillGrant.objects.count()
        response = self.client.post(reverse('institute:grant_issue'), {'position': '', 'skill': ''}, follow=True)
        html = response.content.decode('utf-8')
        self.assertIn('alert-danger', html)
        self.assertIn('Выберите должность', html)
        self.assertEqual(SkillGrant.objects.count(), before)

    def test_attest_grant_success_uses_current_user_and_form_refs(self):
        url = reverse('institute:grant_attest', args=[self.grant_pending.pk])
        response = self.client.post(url, {
            'attestation_ref': 'protocol://attestation/42',
            'eval_ref': self.skill_approved.eval_ref,
        })
        self.assertEqual(response.status_code, 302)
        self.assertIn('position=', response['Location'])
        grant = SkillGrant.objects.get(pk=self.grant_pending.pk)
        self.assertEqual(grant.status, GrantStatus.ACTIVE)
        self.assertEqual(grant.attested_by, 'grants-staff-admin')
        self.assertIsNotNone(grant.attested_at)
        self.assertEqual(grant.attestation_ref, 'protocol://attestation/42')
        self.assertEqual(grant.eval_ref, self.skill_approved.eval_ref)
        page = self.client.get(response['Location']).content.decode('utf-8')
        self.assertIn('аттестована', page)

    def test_attest_grant_default_refs_and_now(self):
        url = reverse('institute:grant_attest', args=[self.grant_pending.pk])
        response = self.client.post(url, {'attestation_ref': '', 'eval_ref': ''})
        self.assertEqual(response.status_code, 302)
        grant = SkillGrant.objects.get(pk=self.grant_pending.pk)
        self.assertEqual(grant.status, GrantStatus.ACTIVE)
        self.assertTrue(grant.attestation_ref.startswith('ui-attestation:grants-staff-admin:'))
        self.assertEqual(grant.eval_ref, self.skill_approved.eval_ref)

    def test_attest_with_wrong_eval_ref_gives_error_and_stays_pending(self):
        url = reverse('institute:grant_attest', args=[self.grant_pending.pk])
        response = self.client.post(url, {
            'attestation_ref': 'protocol://x', 'eval_ref': 'eval://чужой-набор',
        }, follow=True)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('alert-danger', html)
        grant = SkillGrant.objects.get(pk=self.grant_pending.pk)
        self.assertEqual(grant.status, GrantStatus.PENDING)
        self.assertIsNone(grant.attested_at)

    def test_attest_active_grant_gives_error(self):
        url = reverse('institute:grant_attest', args=[self.grant_active.pk])
        response = self.client.post(url, {'attestation_ref': 'protocol://y'}, follow=True)
        html = response.content.decode('utf-8')
        self.assertIn('alert-danger', html)
        self.assertIn('только выдачу в статусе pending', html)

    def test_suspend_active_grant_writes_status_and_event(self):
        url = reverse('institute:grant_suspend', args=[self.grant_active.pk])
        # Без причины — ошибка, статус не меняется.
        response = self.client.post(url, {'reason': ''}, follow=True)
        self.assertIn('Укажите причину приостановки', response.content.decode('utf-8'))
        self.assertEqual(SkillGrant.objects.get(pk=self.grant_active.pk).status, GrantStatus.ACTIVE)
        response = self.client.post(url, {'reason': 'регресс после релиза'})
        self.assertEqual(response.status_code, 302)
        grant = SkillGrant.objects.get(pk=self.grant_active.pk)
        self.assertEqual(grant.status, GrantStatus.SUSPENDED)
        self.assertTrue(
            AttestationEvent.objects.filter(
                grant_id=grant.pk, action='grant_suspended', reason='регресс после релиза',
            ).exists()
        )

    def test_suspend_pending_grant_gives_error(self):
        url = reverse('institute:grant_suspend', args=[self.grant_pending.pk])
        response = self.client.post(url, {'reason': 'x'}, follow=True)
        self.assertIn('только активную', response.content.decode('utf-8'))
        self.assertEqual(SkillGrant.objects.get(pk=self.grant_pending.pk).status, GrantStatus.PENDING)

    def test_revoke_grant_success(self):
        url = reverse('institute:grant_revoke', args=[self.grant_active.pk])
        response = self.client.post(url, {'reason': 'аттестация не пройдена'})
        self.assertEqual(response.status_code, 302)
        grant = SkillGrant.objects.get(pk=self.grant_active.pk)
        self.assertEqual(grant.status, GrantStatus.REVOKED)
        self.assertEqual(grant.revoked_by, 'grants-staff-admin')
        self.assertIsNotNone(grant.revoked_at)
        self.assertEqual(grant.revoke_reason, 'аттестация не пройдена')

    def test_revoke_already_revoked_gives_error(self):
        url = reverse('institute:grant_revoke', args=[self.grant_active.pk])
        self.client.post(url, {'reason': 'первый отзыв'})
        response = self.client.post(url, {'reason': 'второй отзыв'}, follow=True)
        html = response.content.decode('utf-8')
        self.assertIn('alert-danger', html)
        self.assertIn('только pending/active', html)
        grant = SkillGrant.objects.get(pk=self.grant_active.pk)
        self.assertEqual(grant.revoke_reason, 'первый отзыв')


class GrantsUiLinksAndXssTests(GrantsUiBase):
    def setUp(self):
        self.client.force_login(self.staff_admin)

    def test_catalog_and_coverage_have_no_admin_links(self):
        for url in (
            reverse('institute:agent_catalog'),
            reverse('institute:agent_detail', args=['architect']),
            reverse('institute:skill_coverage'),
            GRANTS_URL,
            SKILLS_URL,
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode('utf-8')
                self.assertNotIn('/admin/', html)

    def test_catalog_card_links_to_native_pages(self):
        html = self.client.get(
            reverse('institute:agent_detail', args=['architect']),
        ).content.decode('utf-8')
        self.assertIn('data-role="agent-detail-manage-grants"', html)
        self.assertIn(reverse('institute:skill_grant_list'), html)
        self.assertIn(reverse('institute:skill_list'), html)
        self.assertIn('position=architect', html)

    def test_coverage_links_to_native_pages(self):
        html = self.client.get(reverse('institute:skill_coverage')).content.decode('utf-8')
        self.assertIn(reverse('institute:skill_grant_list'), html)
        self.assertIn(reverse('institute:skill_list'), html)
        self.assertIn('data-role="coverage-grant-link"', html)

    def test_subnav_has_grants_tab(self):
        html = self.client.get(GRANTS_URL).content.decode('utf-8')
        self.assertIn('data-role="agent-builder-tab-institute-grants"', html)
        self.assertIn('data-role="agent-builder-tab-institute-agents"', html)

    def test_xss_payloads_are_escaped(self):
        payload = '<script>alert("xss")</script>'
        skill = db_helpers.make_skill(code='XSS-01', title=payload, owner=payload)
        position = db_helpers.make_position(code='XSS-POS-01', title='Должность ' + payload)
        grant = db_helpers.make_grant(position, self.skill_approved, granted_by='Олег')
        grant.attestation_ref = 'ref ' + payload
        grant.save(update_fields=['attestation_ref'])
        html = self.client.get(GRANTS_URL, {'q': 'XSS'}).content.decode('utf-8')
        self.assertNotIn(payload, html)
        self.assertIn('&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;', html)
        html = self.client.get(SKILLS_URL, {'q': 'XSS-01'}).content.decode('utf-8')
        self.assertNotIn(payload, html)
        self.assertIn('&lt;script&gt;', html)
        self.assertEqual(skill.status, SkillStatus.DRAFT)
