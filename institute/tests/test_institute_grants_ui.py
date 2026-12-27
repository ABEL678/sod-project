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
from institute.domain.services import attestation_core
from institute.domain.attestation_models import AttestationEvent, PositionEmployment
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
        # S-35: должности закреплены за компанией (PositionEmployment).
        for position in (cls.position, cls.other_position):
            PositionEmployment.objects.create(
                position=position, company=cls.company,
                owner_user=cls.staff_admin, hired_by=cls.staff_admin,
                hired_by_label='Фикстура выдач',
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
            PositionEmployment.objects.create(
                position=position, company=self.company, owner_user=self.staff_admin,
                hired_by=self.staff_admin, hired_by_label='Фикстура пагинации',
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
        # MAJOR-1: журнал аттестации пополняется событием grant_issued
        # с актором и компанией должности.
        event = AttestationEvent.objects.get(grant=grant, action='grant_issued')
        self.assertEqual(event.actor, self.staff_admin)
        self.assertEqual(event.actor_label, 'grants-staff-admin')
        self.assertEqual(event.company_id, self.company.pk)
        self.assertEqual(event.result, GrantStatus.PENDING)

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
        event = AttestationEvent.objects.get(grant=grant, action='grant_activated')
        self.assertEqual(event.actor, self.staff_admin)
        self.assertEqual(event.actor_label, 'grants-staff-admin')
        self.assertEqual(event.company_id, self.company.pk)
        self.assertEqual(event.payload.get('attestation_ref'), 'protocol://attestation/42')
        page = self.client.get(response['Location']).content.decode('utf-8')
        self.assertIn('аттестована', page)

    def test_attest_requires_attestation_ref(self):
        """MAJOR-2: пустой/пробельный протокол — ошибка, статус не меняется."""
        url = reverse('institute:grant_attest', args=[self.grant_pending.pk])
        for ref in ('', '   ', '\t\n'):
            with self.subTest(ref=repr(ref)):
                response = self.client.post(url, {'attestation_ref': ref, 'eval_ref': ''}, follow=True)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode('utf-8')
                self.assertIn('alert-danger', html)
                self.assertIn('Укажите протокол аттестации', html)
                grant = SkillGrant.objects.get(pk=self.grant_pending.pk)
                self.assertEqual(grant.status, GrantStatus.PENDING)
                self.assertIsNone(grant.attested_at)
                self.assertEqual(grant.attestation_ref, '')
                self.assertFalse(
                    AttestationEvent.objects.filter(grant_id=grant.pk, action='grant_activated').exists()
                )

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
                actor=self.staff_admin, company_id=self.company.pk,
            ).exists()
        )

    def test_suspend_service_rejects_non_active_under_lock(self):
        """m-2: suspend_grant под select_for_update отвергает не-active выдачу."""
        for stale in (self.grant_pending,):
            before_events = AttestationEvent.objects.filter(grant_id=stale.pk).count()
            stale.refresh_from_db()
            with self.assertRaises(Exception) as ctx:
                attestation_core.suspend_grant(stale, reason='гонка', actor=self.staff_admin)
            self.assertIn('только активную', str(ctx.exception))
            stale.refresh_from_db()
            self.assertEqual(stale.status, GrantStatus.PENDING)
            self.assertEqual(
                AttestationEvent.objects.filter(grant_id=stale.pk).count(), before_events,
            )
        revoked = SkillGrant.objects.get(pk=self.grant_active.pk)
        registry.revoke_grant(revoked, by='x', reason='отозвана')
        revoked.refresh_from_db()
        before_events = AttestationEvent.objects.filter(grant_id=revoked.pk).count()
        with self.assertRaises(Exception) as ctx:
            attestation_core.suspend_grant(revoked, reason='гонка', actor=self.staff_admin)
        self.assertIn('только активную', str(ctx.exception))
        revoked.refresh_from_db()
        self.assertEqual(revoked.status, GrantStatus.REVOKED)
        self.assertEqual(
            AttestationEvent.objects.filter(grant_id=revoked.pk).count(), before_events,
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
        event = AttestationEvent.objects.get(grant=grant, action='grant_revoked')
        self.assertEqual(event.actor, self.staff_admin)
        self.assertEqual(event.actor_label, 'grants-staff-admin')
        self.assertEqual(event.company_id, self.company.pk)
        self.assertEqual(event.reason, 'аттестация не пройдена')

    def test_revoke_requires_reason(self):
        """m-3: пустая/пробельная причина отзыва — ошибка, статус не меняется."""
        url = reverse('institute:grant_revoke', args=[self.grant_active.pk])
        for reason in ('', '   '):
            with self.subTest(reason=repr(reason)):
                response = self.client.post(url, {'reason': reason}, follow=True)
                self.assertIn('alert-danger', response.content.decode('utf-8'))
                self.assertIn('Укажите причину отзыва', response.content.decode('utf-8'))
                grant = SkillGrant.objects.get(pk=self.grant_active.pk)
                self.assertEqual(grant.status, GrantStatus.ACTIVE)
                self.assertEqual(grant.revoke_reason, '')
                self.assertFalse(
                    AttestationEvent.objects.filter(grant_id=grant.pk, action='grant_revoked').exists()
                )

    def test_action_forms_mark_required_fields(self):
        html = self.client.get(GRANTS_URL).content.decode('utf-8')
        attest_block = html.split('data-role="grant-attest-form"', 1)[1][:600]
        self.assertRegex(attest_block, r'name="attestation_ref"[^>]*required')
        revoke_block = html.split('data-role="grant-revoke-form"', 1)[1][:600]
        self.assertRegex(revoke_block, r'name="reason"[^>]*required')

    def test_revoke_already_revoked_gives_error(self):
        url = reverse('institute:grant_revoke', args=[self.grant_active.pk])
        self.client.post(url, {'reason': 'первый отзыв'})
        response = self.client.post(url, {'reason': 'второй отзыв'}, follow=True)
        html = response.content.decode('utf-8')
        self.assertIn('alert-danger', html)
        self.assertIn('только pending/active', html)
        grant = SkillGrant.objects.get(pk=self.grant_active.pk)
        self.assertEqual(grant.revoke_reason, 'первый отзыв')


class GrantsUiCompanyScopeTests(GrantsUiBase):
    """B-1: действия и селекты ограничены компанией пользователя."""

    def setUp(self):
        self.company_b = Company.objects.create(name='Компания Б (фикстура)')
        self.staff_admin_b = make_user('grants-staff-admin-b', self.company_b, 'admin')
        self.staff_admin_b.is_staff = True
        self.staff_admin_b.save(update_fields=['is_staff'])
        self.position_b = db_helpers.make_position(
            code='Б-POS-01', title='Должность компании Б (фикстура)',
        )
        self.position_b_free = db_helpers.make_position(
            code='Б-POS-02', title='Свободная должность компании Б (фикстура)',
        )
        for position in (self.position_b, self.position_b_free):
            PositionEmployment.objects.create(
                position=position, company=self.company_b,
                owner_user=self.staff_admin_b, hired_by=self.staff_admin_b,
                hired_by_label='Фикстура Б',
            )
        self.skill_extra = db_helpers.make_approved_skill(
            code='Б-RD-01', title='Навык для выдачи в компании Б',
        )
        self.grant_b_pending = db_helpers.make_grant(self.position_b, self.skill_extra)
        self.grant_b_active = db_helpers.make_grant(self.position_b, self.skill_approved_vk)
        registry.attest_grant(
            self.grant_b_active,
            attested_by='Аттестатор Б (фикстура)',
            attestation_ref='attestation://b/v1',
            eval_ref=self.skill_approved_vk.eval_ref,
        )

    def test_staff_admin_a_cannot_issue_to_company_b_position(self):
        self.client.force_login(self.staff_admin)
        before = SkillGrant.objects.count()
        response = self.client.post(reverse('institute:grant_issue'), {
            'position': self.position_b_free.pk, 'skill': self.skill_extra.pk,
        })
        self.assertEqual(response.status_code, 403)
        self.assertEqual(SkillGrant.objects.count(), before)
        self.assertFalse(
            SkillGrant.objects.filter(position=self.position_b_free).exists()
        )

    def test_staff_admin_a_cannot_attest_company_b_grant(self):
        self.client.force_login(self.staff_admin)
        response = self.client.post(
            reverse('institute:grant_attest', args=[self.grant_b_pending.pk]),
            {'attestation_ref': 'protocol://чужой', 'eval_ref': ''},
        )
        self.assertEqual(response.status_code, 403)
        grant = SkillGrant.objects.get(pk=self.grant_b_pending.pk)
        self.assertEqual(grant.status, GrantStatus.PENDING)
        self.assertIsNone(grant.attested_at)
        self.assertFalse(
            AttestationEvent.objects.filter(grant_id=grant.pk, action='grant_activated').exists()
        )

    def test_staff_admin_a_cannot_suspend_company_b_grant(self):
        self.client.force_login(self.staff_admin)
        before = AttestationEvent.objects.filter(grant_id=self.grant_b_active.pk).count()
        response = self.client.post(
            reverse('institute:grant_suspend', args=[self.grant_b_active.pk]),
            {'reason': 'чужая компания'},
        )
        self.assertEqual(response.status_code, 403)
        grant = SkillGrant.objects.get(pk=self.grant_b_active.pk)
        self.assertEqual(grant.status, GrantStatus.ACTIVE)
        self.assertEqual(
            AttestationEvent.objects.filter(grant_id=grant.pk).count(), before,
        )

    def test_staff_admin_a_cannot_revoke_company_b_grant(self):
        self.client.force_login(self.staff_admin)
        response = self.client.post(
            reverse('institute:grant_revoke', args=[self.grant_b_pending.pk]),
            {'reason': 'чужая компания'},
        )
        self.assertEqual(response.status_code, 403)
        grant = SkillGrant.objects.get(pk=self.grant_b_pending.pk)
        self.assertEqual(grant.status, GrantStatus.PENDING)
        self.assertEqual(grant.revoke_reason, '')
        self.assertFalse(
            AttestationEvent.objects.filter(grant_id=grant.pk, action='grant_revoked').exists()
        )

    def test_grant_list_and_counters_scoped_to_own_company(self):
        self.client.force_login(self.viewer)
        html = self.client.get(GRANTS_URL).content.decode('utf-8')
        self.assertEqual(len(_rows(html)), 2)
        self.assertNotIn('Б-POS-01', html)
        self.assertNotIn('Б-RD-01', html)
        self.assertIn('data-role="grant-status-count" data-status="pending">1<', html)
        # superuser видит выдачи всех компаний.
        self.client.force_login(self.superuser)
        html = self.client.get(GRANTS_URL).content.decode('utf-8')
        self.assertEqual(len(_rows(html)), 4)
        self.assertIn('Б-POS-01', html)

    def test_issue_position_select_scoped_to_own_company(self):
        self.client.force_login(self.staff_admin)
        html = self.client.get(SKILLS_URL).content.decode('utf-8')
        self.assertIn('АР-АРХ-01 — Архитектор', html)
        self.assertNotIn('Б-POS-01', html)
        self.assertNotIn('Б-POS-02', html)
        self.client.force_login(self.staff_admin_b)
        html = self.client.get(SKILLS_URL).content.decode('utf-8')
        self.assertIn('Б-POS-01', html)
        self.assertNotIn('АР-АРХ-01', html)
        # superuser видит все должности.
        self.client.force_login(self.superuser)
        html = self.client.get(SKILLS_URL).content.decode('utf-8')
        self.assertIn('АР-АРХ-01', html)
        self.assertIn('Б-POS-01', html)

    def test_skill_list_grant_counters_scoped_to_own_company(self):
        def counters(html, code):
            block = html.split(f'data-skill-code="{code}"', 1)[1][:1500]
            active = re.search(r'data-role="skill-active-grants">(\d+)<', block).group(1)
            pending = re.search(r'pending: (\d+)', block).group(1)
            return int(active), int(pending)

        self.client.force_login(self.viewer)
        html = self.client.get(SKILLS_URL).content.decode('utf-8')
        # skill_approved_vk: active в компании А (other_position) и в компании Б.
        self.assertEqual(counters(html, 'ВК-RD-development'), (1, 0))
        self.client.force_login(self.superuser)
        html = self.client.get(SKILLS_URL).content.decode('utf-8')
        self.assertEqual(counters(html, 'ВК-RD-development'), (2, 0))

    def test_staff_admin_b_manages_own_company(self):
        self.client.force_login(self.staff_admin_b)
        # issue — своя должность.
        response = self.client.post(reverse('institute:grant_issue'), {
            'position': self.position_b_free.pk, 'skill': self.skill_extra.pk,
        })
        self.assertEqual(response.status_code, 302)
        issued = SkillGrant.objects.get(position=self.position_b_free, skill=self.skill_extra)
        self.assertEqual(issued.status, GrantStatus.PENDING)
        event = AttestationEvent.objects.get(grant=issued, action='grant_issued')
        self.assertEqual(event.actor, self.staff_admin_b)
        self.assertEqual(event.company_id, self.company_b.pk)
        # attest — своя pending-выдача.
        response = self.client.post(
            reverse('institute:grant_attest', args=[self.grant_b_pending.pk]),
            {'attestation_ref': 'protocol://b/42', 'eval_ref': ''},
        )
        self.assertEqual(response.status_code, 302)
        grant = SkillGrant.objects.get(pk=self.grant_b_pending.pk)
        self.assertEqual(grant.status, GrantStatus.ACTIVE)
        event = AttestationEvent.objects.get(grant=grant, action='grant_activated')
        self.assertEqual(event.actor, self.staff_admin_b)
        self.assertEqual(event.company_id, self.company_b.pk)
        # suspend — своя active-выдача.
        response = self.client.post(
            reverse('institute:grant_suspend', args=[self.grant_b_active.pk]),
            {'reason': 'регресс (компания Б)'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            SkillGrant.objects.get(pk=self.grant_b_active.pk).status, GrantStatus.SUSPENDED,
        )
        # revoke — своя выдача.
        response = self.client.post(
            reverse('institute:grant_revoke', args=[grant.pk]),
            {'reason': 'отзыв (компания Б)'},
        )
        self.assertEqual(response.status_code, 302)
        grant.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.REVOKED)
        self.assertEqual(grant.revoke_reason, 'отзыв (компания Б)')
        event = AttestationEvent.objects.get(grant=grant, action='grant_revoked')
        self.assertEqual(event.actor, self.staff_admin_b)
        self.assertEqual(event.company_id, self.company_b.pk)

    def test_unbound_position_denied_for_company_admin(self):
        unbound = db_helpers.make_position(code='БЕЗ-КОМПАНИИ-01', title='Должность без компании')
        self.client.force_login(self.staff_admin)
        before = SkillGrant.objects.count()
        response = self.client.post(reverse('institute:grant_issue'), {
            'position': unbound.pk, 'skill': self.skill_extra.pk,
        })
        self.assertEqual(response.status_code, 403)
        self.assertEqual(SkillGrant.objects.count(), before)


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
        PositionEmployment.objects.create(
            position=position, company=self.company, owner_user=self.staff_admin,
            hired_by=self.staff_admin, hired_by_label='Фикстура XSS',
        )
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
