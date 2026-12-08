"""P-7б: шифрование секрета рабочего ящика Mailbox.

Механизм — тот же, что у EmailAccount P-2 (``mail.domain.crypto``):
Fernet-токен в БД, ключ MAIL_SECRET_KEY из окружения, fail-closed.
Проверяется, что открытый секрет не попадает в БД и что повторное
сохранение не перешифровывает готовый токен.
"""

from __future__ import annotations

from io import StringIO

from cryptography.fernet import Fernet
from django.core.management import call_command
from django.test import override_settings

from mail.adapters.imap_mailbox import MailboxImapAdapter
from mail.domain.crypto import (
    MailSecretKeyError,
    decrypt_secret,
    encrypt_secret,
    is_fernet_token,
)
from mail.domain.models import IncomingEmail, Mailbox
from mail.domain.services import poll_mailbox
from mail.tests.base import MailTestBase
from mail.tests.test_imap_smtp import FakeImap
from mail.tests.test_p7b_poller import build_eml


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

    def test_password_with_fernet_prefix_is_not_mistaken_for_token(self):
        """P-7б-fix №10: проверка структуры, а не только префикса."""
        plain = 'gAAAAA-this-is-a-password-not-a-token'
        self.assertFalse(is_fernet_token(plain))
        token = encrypt_secret(plain)
        self.assertNotEqual(token, plain)
        self.assertTrue(is_fernet_token(token))
        self.assertEqual(decrypt_secret(token), plain)

    def test_rotation_reencrypts_mailbox_and_both_boxes_collect(self):
        """P-7б-fix №3: старый ключ → новый ключ → оба ящика собираются."""
        old_key = Fernet.generate_key().decode()
        new_key = Fernet.generate_key().decode()
        with override_settings(MAIL_SECRET_KEY=old_key):
            # Все секреты в БД должны быть под старым ключом (как в бою
            # до ротации): включая EmailAccount из фикстуры P-2.
            for account in (self.account, self.other_account):
                account.secret = f'account-{account.pk}-pass'
                account.save(update_fields=['secret'])
            first = Mailbox.objects.create(
                company=self.company,
                user=self.gip,
                email='rotate-1@a.example.ru',
                host='imap.a.example.ru',
                login='rotate-1@a.example.ru',
                secret='old-pass-1',
            )
            second = Mailbox.objects.create(
                company=self.company,
                user=self.gip,
                email='rotate-2@a.example.ru',
                host='imap.a.example.ru',
                login='rotate-2@a.example.ru',
                secret='old-pass-2',
            )
        with override_settings(
            MAIL_SECRET_KEY=new_key,
            MAIL_SECRET_KEY_OLD=old_key,
        ):
            call_command('reencrypt_mail_secrets', stdout=StringIO())
        with override_settings(MAIL_SECRET_KEY=new_key):
            for mailbox, expected in (
                (first, 'old-pass-1'), (second, 'old-pass-2'),
            ):
                mailbox.refresh_from_db()
                self.assertEqual(decrypt_secret(mailbox.secret), expected)

            # Новый ключ: адаптер расшифровывает секрет и собирает письма.
            for index, mailbox in enumerate((first, second), start=1):
                fake = FakeImap(
                    store={'INBOX': {1: build_eml(
                        message_id=f'<p7b-rotate-{index}@example.ru>',
                    )}},
                    uidvalidity='1',
                )
                report = poll_mailbox(
                    mailbox.pk,
                    transport=MailboxImapAdapter(
                        imap_factory=lambda m, fake=fake: fake,
                    ),
                    classify=False,
                )
                self.assertEqual(report['created'], 1)
        self.assertEqual(
            IncomingEmail.objects.filter(
                message_id__startswith='<p7b-rotate-',
            ).count(),
            2,
        )
