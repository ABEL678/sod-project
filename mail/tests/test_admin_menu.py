"""Смоук P-2 UI: админка почтового контура и пункт меню «Почта».

Проверяется:
- все 7 моделей mail зарегистрированы в django.contrib.admin;
- у EmailAccount в админке нет модельного поля secret (только write-only
  secret_raw), токен и открытый пароль не попадают в HTML;
- пункт меню «Почта» виден оператору почты (ГИП/РО/админ)/суперюзеру и скрыт для
  остальных ролей (developer/viewer/customer) — по флагу контекст-
  процессора mail.context_processors.mail_menu.
"""

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import RequestFactory
from django.urls import reverse

from mail.admin import EmailAccountAdmin, EmailAccountAdminForm
from mail.domain.crypto import is_fernet_token
from mail.domain.models import (
    EmailAccount,
    EmailAttachment,
    EmailDocumentLink,
    EmailNumberRegistry,
    EmailTaskLink,
    IncomingEmail,
    OutgoingEmail,
)
from mail.domain.services import can_view_mail_menu
from mail.tests.base import MailTestBase

MAIL_MODELS = (
    EmailAccount,
    IncomingEmail,
    EmailAttachment,
    OutgoingEmail,
    EmailTaskLink,
    EmailDocumentLink,
    EmailNumberRegistry,
)


class MailAdminTests(MailTestBase):
    """Регистрация всех моделей и скрытие секрета ящика."""

    def setUp(self):
        super().setUp()
        self.superuser = get_user_model().objects.create_superuser(
            'mail-super', 'super@example.ru', 'pass',
        )

    def test_all_mail_models_registered(self):
        for model in MAIL_MODELS:
            self.assertTrue(admin.site.is_registered(model), model.__name__)

    def test_account_admin_hides_secret(self):
        request = RequestFactory().get('/admin/')
        request.user = self.superuser
        model_admin = EmailAccountAdmin(EmailAccount, admin.site)
        form_class = model_admin.get_form(request)
        self.assertNotIn('secret', form_class.base_fields)
        secret_field = form_class.base_fields['secret_raw']
        self.assertFalse(secret_field.widget.render_value)
        # list_display — человекочитаемые поля, без секрета.
        self.assertEqual(
            EmailAccountAdmin.list_display,
            ('name', 'login', 'host', 'port', 'active', 'company'),
        )
        self.assertIn('login', EmailAccountAdmin.search_fields)
        self.assertIn('host', EmailAccountAdmin.search_fields)
        self.assertTrue(EmailAccountAdmin.ordering)

    def test_admin_change_page_does_not_render_secret(self):
        self.client.force_login(self.superuser)
        response = self.client.get(
            reverse('admin:mail_emailaccount_change', args=[self.account.pk]),
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertNotIn('name="secret"', html)
        self.assertIn('name="secret_raw"', html)
        # Ни открытый пароль, ни Fernet-токен в HTML не выводятся.
        self.assertNotIn('s3cret', html)
        self.assertNotIn(self.account.secret, html)

    def test_admin_index_lists_mail_section(self):
        self.client.force_login(self.superuser)
        response = self.client.get(reverse('admin:index'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Почтовый контур (К10)')
        for model in MAIL_MODELS:
            self.assertContains(response, str(model._meta.verbose_name_plural))

    def _admin_form_data(self, **overrides):
        data = {
            'company': self.account.company_id,
            'name': self.account.name,
            'protocol': self.account.protocol,
            'host': self.account.host,
            'port': self.account.port,
            'smtp_host': self.account.smtp_host,
            'smtp_port': self.account.smtp_port,
            'login': self.account.login,
            'folder_filters': '[]',
            'active': 'on',
            'poll_interval': self.account.poll_interval,
            'last_uid': '',
            'uidvalidity': '',
            'last_fetch_at': '',
            'last_error': '',
            'failure_count': 0,
            'alert_sent_at': '',
            'secret_raw': '',
        }
        data.update(overrides)
        return data

    def test_admin_saves_new_secret_encrypted_and_keeps_old_when_blank(self):
        request = RequestFactory().post('/admin/')
        request.user = self.superuser
        model_admin = EmailAccountAdmin(EmailAccount, admin.site)

        form = EmailAccountAdminForm(
            data=self._admin_form_data(secret_raw='newpass'),
            instance=self.account,
        )
        self.assertTrue(form.is_valid(), form.errors)
        model_admin.save_model(request, form.instance, form, True)
        self.account.refresh_from_db()
        old_token = self.account.secret
        self.assertNotEqual(old_token, 'newpass')
        self.assertTrue(is_fernet_token(old_token))

        # Пустое write-only поле при редактировании — секрет не меняется.
        form = EmailAccountAdminForm(
            data=self._admin_form_data(), instance=self.account,
        )
        self.assertTrue(form.is_valid(), form.errors)
        model_admin.save_model(request, form.instance, form, True)
        self.account.refresh_from_db()
        self.assertEqual(self.account.secret, old_token)


class MailMenuTests(MailTestBase):
    """Видимость пункта «Почта» в основном меню по ролям."""

    MENU_URL = reverse('mail:inbox')

    def test_menu_predicate_roles(self):
        for user in (self.mail_operator, self.gip, self.manager, self.admin_user):
            self.assertTrue(can_view_mail_menu(user), user.username)
        for user in (self.developer, self.viewer, self.customer):
            self.assertFalse(can_view_mail_menu(user), user.username)

    def test_menu_visible_for_gip(self):
        self.client.force_login(self.gip)
        response = self.client.get(reverse('storage:project_list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'href="{self.MENU_URL}"')

    def test_menu_hidden_for_developer(self):
        self.client.force_login(self.developer)
        response = self.client.get(reverse('storage:project_list'))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, f'href="{self.MENU_URL}"')

    def test_menu_visible_for_superuser(self):
        superuser = get_user_model().objects.create_superuser(
            'mail-super-2', 'super2@example.ru', 'pass',
        )
        self.client.force_login(superuser)
        response = self.client.get(reverse('storage:project_list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'href="{self.MENU_URL}"')
