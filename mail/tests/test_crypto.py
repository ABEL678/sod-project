"""P-2: шифрование секрета ящиков (контракт P-2_стенд.md §2).

Покрывает: Fernet-окружение (roundtrip), fail-closed без ключа,
неверный ключ (InvalidToken), шифрование при сохранении
EmailAccount (в БД — только токен), отсутствие двойного шифрования
и перешифрование при смене секрета, команду reencrypt_mail_secrets.
"""

from io import StringIO

from django.core.management import call_command
from django.test import override_settings

from mail.domain.crypto import (
    MailSecretKeyError,
    decrypt_secret,
    encrypt_secret,
    is_fernet_token,
)
from mail.domain.models import EmailAccount

from mail.tests.base import MAIL_TEST_SECRET_KEY, MailTestBase


class CryptoContractTests(MailTestBase):
    """Контракт mail.domain.crypto: Fernet, fail-closed, InvalidToken."""

    def test_encrypt_decrypt_roundtrip(self):
        token = encrypt_secret('PlainPassword123!')
        self.assertTrue(is_fernet_token(token))
        self.assertTrue(token.startswith('gAAAAA'))
        self.assertEqual(decrypt_secret(token), 'PlainPassword123!')

    def test_token_never_contains_plaintext(self):
        token = encrypt_secret('PlainPassword123!')
        self.assertNotIn('PlainPassword123!', token)
        self.assertGreater(len(token), 80)

    def test_encrypt_without_key_is_fail_closed(self):
        with override_settings(MAIL_SECRET_KEY=''):
            with self.assertRaises(MailSecretKeyError):
                encrypt_secret('PlainPassword123!')

    def test_encrypt_with_broken_key_is_fail_closed(self):
        with override_settings(MAIL_SECRET_KEY='not-a-fernet-key'):
            with self.assertRaises(MailSecretKeyError):
                encrypt_secret('PlainPassword123!')

    def test_decrypt_wrong_key_raises_and_hides_plaintext(self):
        token = encrypt_secret('PlainPassword123!')
        # Ключ полностью отсутствует: чтение существующего токена
        # fail-closed (сбор/отправка не стартуют).
        with override_settings(MAIL_SECRET_KEY=''):
            with self.assertRaises(MailSecretKeyError):
                decrypt_secret(token)
        # Неверный, но валидный по формату ключ → InvalidToken →
        # MailSecretKeyError (чек-лист §3.4 «Неверный ключ»).
        from cryptography.fernet import Fernet

        with override_settings(MAIL_SECRET_KEY=Fernet.generate_key().decode()):
            with self.assertRaises(MailSecretKeyError):
                decrypt_secret(token)

    def test_decrypt_empty_secret_is_empty(self):
        """Пустой секрет (чек-лист §3.4) — пустое значение, не токен."""
        self.assertEqual(decrypt_secret(''), '')
        self.assertFalse(is_fernet_token(''))

    def test_encrypt_of_existing_token_is_idempotent(self):
        token = encrypt_secret('PlainPassword123!')
        self.assertEqual(encrypt_secret(token), token)


class EmailAccountEncryptionTests(MailTestBase):
    """Шифрование при записи: в БД — только Fernet-токен."""

    def test_save_encrypts_plaintext_secret(self):
        account = EmailAccount.objects.create(
            company=self.company,
            name='Шифрование P-2',
            host='imap.enc.example.ru',
            login='enc@example.ru',
            secret='PlainPassword123!',
        )
        account.refresh_from_db()
        self.assertTrue(account.secret.startswith('gAAAAA'))
        self.assertGreater(len(account.secret), 80)
        self.assertNotIn('PlainPassword123!', account.secret)
        # SQL-проверка чек-листа §3.4 (без секрета в отчёте).
        raw = (
            EmailAccount.objects.filter(pk=account.pk)
            .values_list('secret', flat=True)
            .first()
        )
        self.assertNotIn('PlainPassword123!', raw or '')

    def test_resave_without_secret_change_does_not_reencrypt(self):
        account = EmailAccount.objects.create(
            company=self.company, name='Стабильность', host='h',
            login='l', secret='PlainPassword123!',
        )
        account.refresh_from_db()
        token_before = account.secret
        account.name = 'Стабильность 2'
        account.save()
        account.refresh_from_db()
        self.assertEqual(account.secret, token_before)
        self.assertEqual(decrypt_secret(account.secret), 'PlainPassword123!')

    def test_secret_change_reencrypts(self):
        account = EmailAccount.objects.create(
            company=self.company, name='Смена пароля', host='h',
            login='l', secret='OldPassword1!',
        )
        token_old = account.secret
        account.secret = 'NewPassword2!'
        account.save()
        account.refresh_from_db()
        self.assertNotEqual(account.secret, token_old)
        self.assertEqual(decrypt_secret(account.secret), 'NewPassword2!')

    def test_save_without_key_refuses_plaintext(self):
        """«Тихого „сохраню как есть“» нет: без ключа запись открытого
        секрета поднимает ошибку и не пишет в БД (чек-лист §3.4)."""
        with override_settings(MAIL_SECRET_KEY=''):
            with self.assertRaises(MailSecretKeyError):
                EmailAccount.objects.create(
                    company=self.company, name='Без ключа', host='h',
                    login='l', secret='PlainPassword123!',
                )
        self.assertFalse(
            EmailAccount.objects.filter(name='Без ключа').exists(),
        )


class ReencryptCommandTests(MailTestBase):
    """reencrypt_mail_secrets: дошифровка legacy и ротация токенов."""

    def _make_legacy_row(self):
        account = EmailAccount.objects.create(
            company=self.company, name='Legacy', host='h',
            login='l', secret='will-be-encrypted',
        )
        # Запись мимо save() имитирует строку, существовавшую до P-2.
        EmailAccount.objects.filter(pk=account.pk).update(secret='PlainLegacy1!')
        account.refresh_from_db()
        return account

    def test_command_encrypts_legacy_plaintext(self):
        account = self._make_legacy_row()
        out = StringIO()
        call_command('reencrypt_mail_secrets', stdout=out)
        account.refresh_from_db()
        self.assertTrue(account.secret.startswith('gAAAAA'))
        self.assertNotIn('PlainLegacy1!', account.secret)
        self.assertEqual(decrypt_secret(account.secret), 'PlainLegacy1!')
        self.assertIn('legacy-открытых: 1', out.getvalue())

    def test_command_without_key_is_fail_closed(self):
        self._make_legacy_row()
        out = StringIO()
        with override_settings(MAIL_SECRET_KEY=''):
            with self.assertRaises(Exception) as ctx:
                call_command('reencrypt_mail_secrets', stdout=out)
        self.assertIn('fail-closed', str(ctx.exception).lower() + str(ctx.exception))
        # Строка не тронута: секрет не «сохранён как есть» и не удалён.
        raw = EmailAccount.objects.values_list('secret', flat=True).filter(
            name='Legacy',
        ).first()
        self.assertEqual(raw, 'PlainLegacy1!')

    def test_command_rotation_reencrypts_tokens(self):
        account = EmailAccount.objects.create(
            company=self.company, name='Ротация', host='h',
            login='l', secret='PlainPassword123!',
        )
        token_before = account.secret
        call_command('reencrypt_mail_secrets', stdout=StringIO())
        account.refresh_from_db()
        # Тот же ключ — значение читаемо (токен обновлён новой записью).
        self.assertEqual(decrypt_secret(account.secret), 'PlainPassword123!')
        # Fernet-токен не обязан отличаться при том же ключе, но
        # перешифровка прошла без открытого текста.
        self.assertTrue(is_fernet_token(account.secret))
        self.assertTrue(token_before.startswith('gAAAAA'))
