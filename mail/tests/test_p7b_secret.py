"""P-7б: шифрование секрета рабочего ящика Mailbox.

Механизм — тот же, что у EmailAccount P-2 (``mail.domain.crypto``):
Fernet-токен в БД, ключ MAIL_SECRET_KEY из окружения, fail-closed.
Проверяется, что открытый секрет не попадает в БД и что повторное
сохранение не перешифровывает готовый токен.
"""

from __future__ import annotations

from django.test import override_settings

from mail.domain.crypto import MailSecretKeyError, decrypt_secret
from mail.domain.models import Mailbox
from mail.tests.base import MailTestBase


class MailboxSecretTests(MailTestBase):
    def _create(self, secret: str = 'p@ssw0rd') -> Mailbox:
        return Mailbox.objects.create(
            company=self.company,
            user=self.gip,
            email='secret-box@a.example.ru',
            host='imap.a.example.ru',
            login='secret-box@a.example.ru',
            secret=secret,
        )

    def test_secret_is_stored_only_as_fernet_token(self):
        mailbox = self._create('p@ssw0rd')
        stored = (
            Mailbox.objects
            .filter(pk=mailbox.pk)
            .values_list('secret', flat=True)
            .get()
        )
        self.assertNotEqual(stored, 'p@ssw0rd')
        self.assertTrue(stored.startswith('gAAAAA'))
        self.assertEqual(decrypt_secret(stored), 'p@ssw0rd')
        self.assertNotIn('p@ssw0rd', stored)

    def test_missing_key_fail_closed(self):
        before = Mailbox.objects.count()
        with override_settings(MAIL_SECRET_KEY=''):
            with self.assertRaises(MailSecretKeyError):
                self._create('p@ssw0rd')
        self.assertEqual(Mailbox.objects.count(), before)

    def test_resave_keeps_token_without_reencryption(self):
        mailbox = self._create('p@ssw0rd')
        token = (
            Mailbox.objects
            .filter(pk=mailbox.pk)
            .values_list('secret', flat=True)
            .get()
        )
        mailbox.refresh_from_db()
        mailbox.last_seen_uid = 42
        mailbox.save(update_fields=['last_seen_uid'])
        stored = (
            Mailbox.objects
            .filter(pk=mailbox.pk)
            .values_list('secret', flat=True)
            .get()
        )
        self.assertEqual(stored, token)
        self.assertEqual(decrypt_secret(stored), 'p@ssw0rd')

    def test_empty_secret_is_allowed_for_draft_mailbox(self):
        mailbox = Mailbox.objects.create(
            company=self.company,
            user=self.gip,
            email='draft-box@a.example.ru',
        )
        self.assertEqual(mailbox.secret, '')
        self.assertFalse(mailbox.has_connection_settings)
