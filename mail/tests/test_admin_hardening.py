"""Часть Е (мелочи из отчёта кодера, аудит пп. 27/17): админка ящика.

Е.1: служебные watermark-поля сборщика (last_uid, uidvalidity,
last_fetch_at, last_error, failure_count, alert_sent_at) — только чтение.
Е.2: активный ящик без секрета получает НЕ блокирующее предупреждение
администратору (fail-closed при сборе сохраняется).
"""

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import RequestFactory
from django.urls import reverse

from mail.admin import EmailAccountAdmin
from mail.domain.models import EmailAccount
from mail.tests.base import MailTestBase

WATERMARK_FIELDS = (
    'last_uid',
    'uidvalidity',
    'last_fetch_at',
    'last_error',
    'failure_count',
    'alert_sent_at',
)


class EmailAccountAdminHardeningTests(MailTestBase):
    def setUp(self):
        super().setUp()
        self.superuser = get_user_model().objects.create_superuser(
            'hardening-admin', 'hardening@example.ru', 'pass',
        )

    def _change_data(self, account, **overrides):
        data = {
            'company': account.company_id,
            'name': account.name,
            'protocol': account.protocol,
            'host': account.host,
            'port': account.port,
            'smtp_host': account.smtp_host,
            'smtp_port': account.smtp_port or '',
            'login': account.login,
            'folder_filters': '[]',
            'active': 'on',
            'poll_interval': account.poll_interval,
            'secret_raw': '',
        }
        data.update(overrides)
        return data

    def test_watermark_fields_readonly(self):
        request = RequestFactory().get('/admin/')
        request.user = self.superuser
        model_admin = EmailAccountAdmin(EmailAccount, admin.site)
        readonly = model_admin.get_readonly_fields(request, self.account)
        for field_name in WATERMARK_FIELDS:
            self.assertIn(field_name, readonly)
        form_class = model_admin.get_form(request, self.account)
        self.assertNotIn('last_uid', form_class.base_fields)
        self.assertNotIn('last_error', form_class.base_fields)

    def test_change_page_renders_watermarks_readonly(self):
        self.client.force_login(self.superuser)
        response = self.client.get(
            reverse('admin:mail_emailaccount_change', args=[self.account.pk]),
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertNotIn('name="last_uid"', html)
        self.assertNotIn('name="last_error"', html)
        # Значения служебных полей видны только на чтение.
        self.assertIn('Последняя ошибка сбора', html)

    def test_active_account_without_secret_warns_not_blocks(self):
        account = EmailAccount.objects.create(
            company=self.company,
            name='Ящик без секрета',
            host='imap.nosecret.example.ru',
            login='nosecret@example.ru',
            port=993,
        )
        self.client.force_login(self.superuser)
        response = self.client.post(
            reverse('admin:mail_emailaccount_change', args=[account.pk]),
            self._change_data(account),
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'секрет не задан')
        account.refresh_from_db()
        # Сохранение не блокируется: предупреждение, не ошибка.
        self.assertEqual(account.name, 'Ящик без секрета')
        self.assertEqual(account.secret, '')
