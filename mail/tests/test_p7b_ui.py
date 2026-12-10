"""P-7б: UI карточки Mailbox, проверка подключения и микро-фикс М-3-UI.

Проверяется:

- страница «Мои ящики» и карточка ящика: поля подключения и статус
  последнего сбора; открытый секрет и Fernet-токен не выводятся;
- сохранение реквизитов: секрет пишется только в зашифрованном виде;
- кнопка «Проверить подключение»: успех и отказ — сообщением, без 500;
- админка не отдаёт секрет (поле исключено из формы);
- микро-фикс М-3-UI: нейтральное сообщение о чужом дубле на странице
  импорта .eml отображается (блок messages).
"""

from __future__ import annotations

from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from mail.domain.models import Mailbox
from mail.ports.mail_transport import MailConnectionError
from mail.tests.test_p6a import P6aBase, build_eml


class FakeCheckTransport:
    """Подделка проверки IMAP-логина (без сети)."""

    def __init__(self, error=None):
        self.error = error
        self.calls = 0

    def check_connection(self, mailbox):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return True


class MailboxUiTests(P6aBase):
    def setUp(self):
        super().setUp()
        self.mailbox.host = 'imap.a.example.ru'
        self.mailbox.port = 993
        self.mailbox.encryption = Mailbox.Encryption.SSL
        self.mailbox.login = 'gip@a.example.ru'
        self.mailbox.secret = 'top-secret-pass'
        self.mailbox.save()

    def test_list_page_shows_mailbox_and_status(self):
        self.client.force_login(self.gip)
        response = self.client.get(reverse('mail:mailboxes'))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('gip@a.example.ru', content)
        self.assertIn('imap.a.example.ru', content)
        self.assertIn('Активен', content)

    def test_card_page_never_exposes_secret_or_token(self):
        token = (
            Mailbox.objects
            .filter(pk=self.mailbox.pk)
            .values_list('secret', flat=True)
            .get()
        )
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('mail:mailbox_card', args=[self.mailbox.pk]),
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('IMAP-подключение', content)
        self.assertIn('gip@a.example.ru', content)
        self.assertIn('задан', content)
        self.assertNotIn('top-secret-pass', content)
        self.assertNotIn(token, content)

    def test_save_connection_stores_encrypted_secret(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('mail:mailbox_card', args=[self.mailbox.pk]),
            {
                'host': 'imap.new.example.ru',
                'port': '993',
                'encryption': 'ssl',
                'login': 'gip@a.example.ru',
                'secret': 'new-secret-pass',
                'poll_interval': '300',
                'status': 'active',
            },
        )
        self.assertEqual(response.status_code, 302)
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.host, 'imap.new.example.ru')
        self.assertNotEqual(self.mailbox.secret, 'new-secret-pass')
        self.assertTrue(self.mailbox.secret.startswith('gAAAAA'))

    def test_check_connection_success_message(self):
        transport = FakeCheckTransport()
        self.client.force_login(self.gip)
        with mock.patch(
            'mail.domain.services.default_mailbox_transport',
            return_value=transport,
        ):
            response = self.client.post(
                reverse('mail:mailbox_check', args=[self.mailbox.pk]),
                follow=True,
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(transport.calls, 1)
        self.assertIn(
            'Подключение к imap.a.example.ru:993 установлено',
            response.content.decode(),
        )

    def test_check_connection_failure_is_message_not_500(self):
        transport = FakeCheckTransport(
            error=MailConnectionError(
                'IMAP-аутентификация gip@a.example.ru@imap.a.example.ru '
                'не пройдена: IMAP4.error',
            ),
        )
        self.client.force_login(self.gip)
        with mock.patch(
            'mail.domain.services.default_mailbox_transport',
            return_value=transport,
        ):
            response = self.client.post(
                reverse('mail:mailbox_check', args=[self.mailbox.pk]),
                follow=True,
            )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('не пройдена', content)
        self.assertNotIn('top-secret-pass', content)

    def test_other_employee_cannot_open_or_change_mailbox(self):
        self.client.force_login(self.developer)
        response = self.client.get(
            reverse('mail:mailbox_card', args=[self.mailbox.pk]),
        )
        # P-7б-fix №8: чужой ящик неотличим от несуществующего (404).
        self.assertEqual(response.status_code, 404)

    def test_admin_page_hides_secret_field(self):
        admin_user = self.admin_user
        admin_user.is_staff = True
        admin_user.is_superuser = True
        admin_user.save()
        token = (
            Mailbox.objects
            .filter(pk=self.mailbox.pk)
            .values_list('secret', flat=True)
            .get()
        )
        self.client.force_login(admin_user)
        response = self.client.get(
            f'/admin/mail/mailbox/{self.mailbox.pk}/change/',
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertNotIn('top-secret-pass', content)
        self.assertNotIn(token, content)
        self.assertNotIn('name="secret"', content)


class ImportForeignDuplicateMessageTests(P6aBase):
    """М-3-UI: чужой дубль — нейтральное сообщение на странице импорта."""

    def test_foreign_duplicate_message_is_rendered(self):
        owner_email = self._import().email
        self.client.force_login(self.mail_operator)
        response = self.client.post(
            reverse('mail:import_eml'),
            {
                'mailbox_id': str(self.mail_operator_mailbox.pk),
                'eml': SimpleUploadedFile(
                    'dup.eml',
                    build_eml(message_id='<p6a-1@example.ru>'),
                    content_type='message/rfc822',
                ),
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn(
            'Письмо с таким Message-ID уже зарегистрировано.',
            content,
        )
        self.assertNotIn(owner_email.registered_no, content)
