"""Часть А (аудит п. 5 / Р1): справочник категорий сортировки в БД.

ТЗ 5.2/8.3: категории — конфигурируемые данные, правка администратором
без релиза. Проверяется: data-миграция сеет стартовый набор 1:1, боевой
путь читает справочник из БД (добавление/отключение категории работает
без изменения кода), неизвестный код — fail, занятую категорию нельзя
удалить из админки.
"""

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from mail.domain.models import (
    EMAIL_CATEGORY_SEED,
    EmailCategory,
    IncomingEmail,
)
from mail.domain.services import (
    EMAIL_CATEGORY_CODES,
    active_categories,
    active_category_codes,
    category_choices,
    category_is_active,
    set_email_category,
)
from mail.tests.base import MailTestBase


class EmailCategorySeedTests(TestCase):
    """Стартовый набор 7 категорий — 1:1 из Спеки P5 (data-миграция 0005)."""

    def test_seed_has_seven_codes_from_constant(self):
        codes = tuple(
            EmailCategory.objects.order_by('sort_order', 'code')
            .values_list('code', flat=True)
        )
        self.assertEqual(codes, EMAIL_CATEGORY_CODES)
        self.assertEqual(len(codes), 7)

    def test_seed_rows_match_model_seed(self):
        rows = {
            category.code: category
            for category in EmailCategory.objects.all()
        }
        for seed in EMAIL_CATEGORY_SEED:
            category = rows[seed['code']]
            self.assertEqual(category.title, seed['title'])
            self.assertEqual(category.notify_route, seed['notify_route'])
            self.assertEqual(category.sort_order, seed['sort_order'])
            self.assertTrue(category.is_active)

    def test_routes_match_spec_table(self):
        routes = dict(EmailCategory.objects.values_list('code', 'notify_route'))
        self.assertEqual(routes['TASK_REQUEST'], 'task')
        self.assertEqual(routes['IRD_REQUEST'], 'task')
        self.assertEqual(routes['REVIEW_REMARK'], 'notify')
        self.assertEqual(routes['DOC_DELIVERY'], 'document')
        self.assertEqual(routes['CONTRACT'], 'none')
        self.assertEqual(routes['INFO'], 'none')
        self.assertEqual(routes['SPAM'], 'none')

    def test_services_return_seeded_dictionary(self):
        self.assertEqual(active_category_codes(), EMAIL_CATEGORY_CODES)
        self.assertEqual(len(active_categories()), 7)
        self.assertTrue(category_is_active('TASK_REQUEST'))
        self.assertFalse(category_is_active('UNKNOWN_CODE'))
        self.assertEqual(
            category_choices()[0],
            ('TASK_REQUEST', 'Запрос/поручение — требует задания'),
        )


class EmailCategoryConfigurableTests(MailTestBase):
    """Правка справочника — без релиза: боевой путь читает БД, не константу."""

    def test_new_category_available_without_code_change(self):
        EmailCategory.objects.create(
            code='PROJECT_DOCS',
            title='Документация проекта',
            notify_route='document',
            sort_order=45,
        )
        self.assertTrue(category_is_active('PROJECT_DOCS'))
        self.assertIn('PROJECT_DOCS', active_category_codes())
        email, _ = self._create_email('mid-cat-new@example.ru')
        set_email_category(self.mail_operator, email.pk, 'PROJECT_DOCS')
        email.refresh_from_db()
        self.assertEqual(email.category, 'PROJECT_DOCS')
        self.assertEqual(email.status, IncomingEmail.Status.CLASSIFIED)

    def test_inactive_category_not_available(self):
        category = EmailCategory.objects.get(code='INFO')
        category.is_active = False
        category.save(update_fields=['is_active', 'updated_at'])
        self.assertFalse(category_is_active('INFO'))
        self.assertNotIn('INFO', active_category_codes())
        email, _ = self._create_email('mid-cat-off@example.ru')
        with self.assertRaises(ValueError):
            set_email_category(self.mail_operator, email.pk, 'INFO')

    def test_unknown_category_fails_in_service_and_model(self):
        email, _ = self._create_email('mid-cat-unknown@example.ru')
        with self.assertRaises(ValueError):
            set_email_category(self.mail_operator, email.pk, 'NO_SUCH_CATEGORY')
        email.category = 'NO_SUCH_CATEGORY'
        with self.assertRaises(ValidationError):
            email.full_clean()

    def test_filter_and_card_take_categories_from_db(self):
        EmailCategory.objects.create(
            code='PROJECT_DOCS', title='Документация проекта', sort_order=45,
        )
        self.client.force_login(self.mail_operator)
        inbox = self.client.get(reverse('mail:inbox'))
        self.assertEqual(inbox.status_code, 200)
        self.assertContains(inbox, 'PROJECT_DOCS')
        email, _ = self._create_email('mid-cat-ui@example.ru')
        card = self.client.get(reverse('mail:email_card', args=[email.pk]))
        self.assertEqual(card.status_code, 200)
        self.assertContains(card, 'PROJECT_DOCS')


class EmailCategoryAdminTests(MailTestBase):
    """Админка справочника: регистрация, запрет удаления занятой категории."""

    def setUp(self):
        super().setUp()
        self.superuser = get_user_model().objects.create_superuser(
            'cat-admin', 'cat-admin@example.ru', 'pass',
        )

    def test_category_registered_in_admin(self):
        self.assertTrue(admin.site.is_registered(EmailCategory))

    def test_used_category_cannot_be_deleted(self):
        email, _ = self._create_email('mid-cat-used@example.ru')
        set_email_category(self.mail_operator, email.pk, 'INFO')
        category = EmailCategory.objects.get(code='INFO')
        self.client.force_login(self.superuser)
        response = self.client.post(
            reverse('admin:mail_emailcategory_delete', args=[category.pk]),
            {'post': 'yes'},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(EmailCategory.objects.filter(code='INFO').exists())
        self.assertContains(response, 'используется письмами')

    def test_unused_category_deleted(self):
        category = EmailCategory.objects.create(
            code='TEMP_CAT', title='Временная', sort_order=999,
        )
        self.client.force_login(self.superuser)
        response = self.client.post(
            reverse('admin:mail_emailcategory_delete', args=[category.pk]),
            {'post': 'yes'},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(EmailCategory.objects.filter(code='TEMP_CAT').exists())
