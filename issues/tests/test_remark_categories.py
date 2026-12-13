"""Категории замечаний (решение владельца) и предварительное соглашение.

Проверяем ровно то, что обещано в задаче:
  1) три категории сохраняются и видны (поле, имена, реестр, карточка);
  2) блокирование считается по соглашению из одной функции — по тесту
     на каждую категорию (включая итог A/B/C документа);
  3) смена категории меняет блокирующий признак (и пишет журнал флага).

Соглашение «категория → блокирует» — ПРЕДВАРИТЕЛЬНОЕ, ждёт подтверждения
владельца; единственная точка изменения —
``issues.remark_categories.CATEGORY_BLOCKING``.
"""

import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from issues.models import Issue, RemarkCategory
from issues.remark_categories import (
    CATEGORY_BLOCKING,
    category_label,
    is_blocking_by_category,
)
from issues.services import set_issue_category
from storage.domain.models import (
    Company,
    Project,
    ProjectMembership,
    Section,
    UserProfile,
)
from storage.domain.services import (
    approval_outcome,
    create_issue,
    upload_document,
)

User = get_user_model()

OWNER_QUOTE_NAMES = {
    RemarkCategory.CORRECT: 'корректное',
    RemarkCategory.FORMAL: 'формальное',
    RemarkCategory.EXTRA_REQUIREMENT: 'доп. требование',
}


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class RemarkCategoryBase(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания 1')
        self.gip = User.objects.create_user('gip', password='pass')
        UserProfile.objects.update_or_create(
            user=self.gip, defaults={'role': 'gip', 'company': self.company},
        )[0]
        self.project = Project.objects.create(
            company=self.company,
            code='P-1',
            name='Проект',
            status='active',
            created_by=self.gip,
        )
        ProjectMembership.objects.update_or_create(
            project=self.project, user=self.gip,
            defaults={'role_in_project': 'gip'},
        )
        self.section = Section.objects.create(
            project=self.project,
            code='АР',
            name='Архитектурные решения',
            order=1,
        )
        self.version = upload_document(
            user=self.gip,
            project=self.project,
            section=self.section,
            code='АР-01',
            name='План 1 этажа',
            doc_type='drawing',
            file=SimpleUploadedFile(
                'plan.pdf', b'data', content_type='application/pdf',
            ),
            reason_text='Тестовая причина',
        )
        self.document = self.version.document

    def _issue(self, description='Замечание', category='', **kwargs):
        return create_issue(
            user=self.gip,
            document=self.document,
            description=description,
            version=self.version,
            category=category,
            **kwargs,
        )


class RemarkCategoryStorageTests(RemarkCategoryBase):
    """П.1: три категории — первоклассное поле, точные имена владельца."""

    def test_three_categories_are_exactly_owner_names(self):
        self.assertEqual(dict(RemarkCategory.choices), OWNER_QUOTE_NAMES)

    def test_each_category_is_saved_and_readable(self):
        for code, name in OWNER_QUOTE_NAMES.items():
            issue = self._issue(description=f'Замечание {code}', category=code)
            issue.refresh_from_db()
            self.assertEqual(issue.category, code)
            self.assertEqual(issue.get_category_display(), name)
            self.assertEqual(category_label(code), name)

    def test_unknown_category_is_rejected(self):
        with self.assertRaises(ValueError):
            self._issue(category='НЕИЗВЕСТНАЯ')

    def test_issue_without_category_keeps_empty_value(self):
        """Существующие замечания: поле пустое, блокирование не тронуто."""
        issue = self._issue()
        self.assertEqual(issue.category, '')
        self.assertFalse(issue.is_blocking)

    def test_category_visible_in_registry(self):
        self._issue(category=RemarkCategory.FORMAL)
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('issues:issue_registry', args=[self.project.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'формальное')
        self.assertContains(response, 'Категория')

    def test_category_visible_in_issue_card(self):
        issue = self._issue(category=RemarkCategory.EXTRA_REQUIREMENT)
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('issues:issue_detail_htmx', args=[issue.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'доп. требование')
        self.assertContains(
            response, reverse('issues:issue_category', args=[issue.pk]),
        )


class RemarkCategoryBlockingAgreementTests(RemarkCategoryBase):
    """П.2: блокирование считается через одну именованную функцию."""

    def test_agreement_map_is_preliminary_single_source(self):
        """Таблица соглашения — ровно три категории, без «пустой»."""
        self.assertEqual(
            CATEGORY_BLOCKING,
            {
                RemarkCategory.FORMAL: False,
                RemarkCategory.CORRECT: True,
                RemarkCategory.EXTRA_REQUIREMENT: True,
            },
        )
        self.assertIsNone(is_blocking_by_category(''))
        self.assertIsNone(is_blocking_by_category('НЕИЗВЕСТНАЯ'))

    def test_formal_does_not_block(self):
        self.assertFalse(is_blocking_by_category(RemarkCategory.FORMAL))
        issue = self._issue(category=RemarkCategory.FORMAL)
        self.assertFalse(issue.is_blocking)
        # Итог документа: открытое замечание есть, блокирующих нет → B.
        self.assertEqual(approval_outcome(self.document), 'B')

    def test_correct_blocks(self):
        self.assertTrue(is_blocking_by_category(RemarkCategory.CORRECT))
        issue = self._issue(category=RemarkCategory.CORRECT)
        self.assertTrue(issue.is_blocking)
        self.assertEqual(approval_outcome(self.document), 'C')

    def test_extra_requirement_blocks_until_volume_agreed(self):
        self.assertTrue(
            is_blocking_by_category(RemarkCategory.EXTRA_REQUIREMENT),
        )
        issue = self._issue(category=RemarkCategory.EXTRA_REQUIREMENT)
        self.assertTrue(issue.is_blocking)
        self.assertEqual(approval_outcome(self.document), 'C')

    def test_create_issue_category_overrides_passed_flag(self):
        """Категория сильнее явного флага: формальное не блокирует."""
        issue = self._issue(category=RemarkCategory.FORMAL, is_blocking=True)
        self.assertFalse(issue.is_blocking)


class RemarkCategoryChangeTests(RemarkCategoryBase):
    """П.3: изменение категории меняет блокирующий признак."""

    def test_change_category_flips_blocking_both_ways(self):
        issue = self._issue(category=RemarkCategory.FORMAL)
        self.assertFalse(issue.is_blocking)

        set_issue_category(self.gip, issue, RemarkCategory.CORRECT)
        issue.refresh_from_db()
        self.assertEqual(issue.category, RemarkCategory.CORRECT)
        self.assertTrue(issue.is_blocking)

        set_issue_category(self.gip, issue, RemarkCategory.FORMAL)
        issue.refresh_from_db()
        self.assertEqual(issue.category, RemarkCategory.FORMAL)
        self.assertFalse(issue.is_blocking)

    def test_change_category_writes_flag_log(self):
        issue = self._issue(category=RemarkCategory.FORMAL)
        set_issue_category(self.gip, issue, RemarkCategory.CORRECT)
        logs = list(issue.flag_logs.all())
        self.assertEqual(len(logs), 1)
        self.assertFalse(logs[0].old_value)
        self.assertTrue(logs[0].new_value)
        self.assertIn('корректное', logs[0].justification)

    def test_change_category_to_empty_keeps_blocking(self):
        issue = self._issue(category=RemarkCategory.CORRECT)
        set_issue_category(self.gip, issue, '')
        issue.refresh_from_db()
        self.assertEqual(issue.category, '')
        self.assertTrue(issue.is_blocking)

    def test_change_category_rejects_unknown_code(self):
        issue = self._issue()
        with self.assertRaises(ValueError):
            set_issue_category(self.gip, issue, 'НЕИЗВЕСТНАЯ')

    def test_change_category_view(self):
        issue = self._issue(category=RemarkCategory.FORMAL)
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('issues:issue_category', args=[issue.pk]),
            {'category': RemarkCategory.EXTRA_REQUIREMENT},
        )
        self.assertRedirects(
            response,
            reverse('storage:document_detail', args=[self.document.pk]),
        )
        issue.refresh_from_db()
        self.assertEqual(issue.category, RemarkCategory.EXTRA_REQUIREMENT)
        self.assertTrue(issue.is_blocking)

    def test_create_view_accepts_category(self):
        self.client.force_login(self.gip)
        self.client.post(
            reverse('issues:issue_create', args=[self.document.pk]),
            {
                'description': 'Замечание с категорией',
                'version_id': self.version.pk,
                'category': RemarkCategory.CORRECT,
            },
        )
        issue = Issue.objects.get()
        self.assertEqual(issue.category, RemarkCategory.CORRECT)
        self.assertTrue(issue.is_blocking)

    def test_registry_filter_by_category(self):
        self._issue(description='Формальное', category=RemarkCategory.FORMAL)
        self._issue(description='Корректное', category=RemarkCategory.CORRECT)
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('issues:issue_registry', args=[self.project.pk]),
            {'category': RemarkCategory.FORMAL},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Формальное')
        self.assertNotContains(response, 'Корректное')
