"""T1: строгое шифрование ключей ИИ-компаний (план v2 §2.4, §3.2 T1).

Покрывает: round-trip, повторное шифрование (не шифрует дважды), пустое
значение → ``''``, отсутствие ключа ``AI_SECRET_KEY`` → fail-closed,
не-Fernet-строка → ``AISecretKeyError`` (legacy открытого текста в
ИИ-контуре нет), чужой/битый ключ → ``AISecretKeyError``, отсутствие
ключа и секрета в текстах исключений, общий механизм ``sod_core.
secret_box`` (распознавание токена одинаково для обоих контуров).
"""

from cryptography.fernet import Fernet
from django.test import SimpleTestCase, override_settings

from ai_checks.domain.crypto import (
    AISecretKeyError,
    decrypt_ai_secret,
    encrypt_ai_secret,
    ensure_ai_secret_key,
)
from sod_core import secret_box

TEST_AI_SECRET_KEY = Fernet.generate_key().decode()
PLAIN = 'sk-test-PlainKey123!'


@override_settings(AI_SECRET_KEY=TEST_AI_SECRET_KEY)
class AISecretRoundTripTests(SimpleTestCase):
    """Штатный путь: ключ задан, значения шифруются и читаются."""

    def test_roundtrip(self):
        token = encrypt_ai_secret(PLAIN)
        self.assertTrue(secret_box.is_fernet_token(token))
        self.assertTrue(token.startswith('gAAAAA'))
        self.assertEqual(decrypt_ai_secret(token), PLAIN)

    def test_token_never_contains_plaintext(self):
        token = encrypt_ai_secret(PLAIN)
        self.assertNotIn(PLAIN, token)
        self.assertGreater(len(token), 80)

    def test_encrypt_of_existing_token_is_idempotent(self):
        """Повторное шифрование не создаёт второй слой."""
        token = encrypt_ai_secret(PLAIN)
        self.assertEqual(encrypt_ai_secret(token), token)
        self.assertEqual(decrypt_ai_secret(token), PLAIN)

    def test_empty_values_are_empty(self):
        self.assertEqual(encrypt_ai_secret(''), '')
        self.assertEqual(decrypt_ai_secret(''), '')
        self.assertEqual(encrypt_ai_secret(None), '')
        self.assertEqual(decrypt_ai_secret(None), '')

    def test_ensure_key_passes(self):
        self.assertIsNone(ensure_ai_secret_key())

    def test_two_encryptions_of_same_plaintext_serve_it(self):
        """Fernet сольёт время/IV — оба токена читаются."""
        first = encrypt_ai_secret(PLAIN)
        second = encrypt_ai_secret(PLAIN)
        self.assertEqual(decrypt_ai_secret(first), PLAIN)
        self.assertEqual(decrypt_ai_secret(second), PLAIN)


@override_settings(AI_SECRET_KEY=TEST_AI_SECRET_KEY)
class AISecretStrictPolicyTests(SimpleTestCase):
    """Строгая политика: не-Fernet и битые данные — всегда ошибка."""

    def test_plaintext_is_rejected_on_decrypt(self):
        with self.assertRaises(AISecretKeyError):
            decrypt_ai_secret('plain-password')

    def test_password_with_fernet_prefix_is_not_a_token(self):
        """Строка с префиксом «gAAAAA», но без структуры токена — ошибка."""
        broken = 'gAAAAA-not-a-real-token'
        self.assertFalse(secret_box.is_fernet_token(broken))
        with self.assertRaises(AISecretKeyError):
            decrypt_ai_secret(broken)

    def test_truncated_token_is_rejected(self):
        token = encrypt_ai_secret(PLAIN)
        with self.assertRaises(AISecretKeyError):
            decrypt_ai_secret(token[:-8])


class AISecretMissingKeyTests(SimpleTestCase):
    """Без AI_SECRET_KEY — fail-closed, а не «сохраню как есть»."""

    @override_settings(AI_SECRET_KEY='')
    def test_encrypt_without_key_is_fail_closed(self):
        with self.assertRaises(AISecretKeyError):
            encrypt_ai_secret(PLAIN)

    @override_settings(AI_SECRET_KEY='')
    def test_ensure_without_key_is_fail_closed(self):
        with self.assertRaises(AISecretKeyError):
            ensure_ai_secret_key()

    @override_settings(AI_SECRET_KEY='')
    def test_decrypt_token_without_key_is_fail_closed(self):
        token = Fernet(TEST_AI_SECRET_KEY).encrypt(PLAIN.encode('utf-8')).decode('ascii')
        with self.assertRaises(AISecretKeyError):
            decrypt_ai_secret(token)

    @override_settings(AI_SECRET_KEY='')
    def test_empty_value_needs_no_key(self):
        self.assertEqual(encrypt_ai_secret(''), '')
        self.assertEqual(decrypt_ai_secret(''), '')

    @override_settings(AI_SECRET_KEY='not-a-fernet-key')
    def test_broken_key_is_fail_closed(self):
        with self.assertRaises(AISecretKeyError):
            encrypt_ai_secret(PLAIN)
        with self.assertRaises(AISecretKeyError):
            ensure_ai_secret_key()


@override_settings(AI_SECRET_KEY=TEST_AI_SECRET_KEY)
class AISecretWrongKeyTests(SimpleTestCase):
    """Токен под чужим ключом: InvalidToken → AISecretKeyError."""

    def test_foreign_key_raises(self):
        token = encrypt_ai_secret(PLAIN)
        foreign_key = Fernet.generate_key().decode()
        with override_settings(AI_SECRET_KEY=foreign_key):
            with self.assertRaises(AISecretKeyError):
                decrypt_ai_secret(token)

    def test_foreign_key_does_not_yield_plaintext_or_token(self):
        token = encrypt_ai_secret(PLAIN)
        foreign_key = Fernet.generate_key().decode()
        with override_settings(AI_SECRET_KEY=foreign_key):
            with self.assertRaises(AISecretKeyError) as ctx:
                decrypt_ai_secret(token)
        message = str(ctx.exception)
        self.assertNotIn(PLAIN, message)
        self.assertNotIn(token, message)


@override_settings(AI_SECRET_KEY=TEST_AI_SECRET_KEY)
class AISecretMessageHygieneTests(SimpleTestCase):
    """В текстах исключений нет ни ключа шифрования, ни секрета."""

    def test_missing_key_message_has_no_secret(self):
        with override_settings(AI_SECRET_KEY=''):
            with self.assertRaises(AISecretKeyError) as ctx:
                encrypt_ai_secret(PLAIN)
        message = str(ctx.exception)
        self.assertIn('AI_SECRET_KEY', message)
        self.assertNotIn(PLAIN, message)

    def test_broken_key_message_has_no_key_value(self):
        broken_key = 'not-a-fernet-key'
        with override_settings(AI_SECRET_KEY=broken_key):
            with self.assertRaises(AISecretKeyError) as ctx:
                ensure_ai_secret_key()
        message = str(ctx.exception)
        self.assertNotIn(broken_key, message)
        self.assertNotIn(TEST_AI_SECRET_KEY, message)

    def test_plaintext_value_message_has_no_secret(self):
        with self.assertRaises(AISecretKeyError) as ctx:
            decrypt_ai_secret('plain-password-123')
        self.assertNotIn('plain-password-123', str(ctx.exception))

    def test_successful_token_does_not_leak_key_in_error(self):
        """Верный ключ + испорченный токен: сообщение не содержит ключ."""
        token = encrypt_ai_secret(PLAIN)
        replacement = 'A' if token[-1] != 'A' else 'B'
        corrupted = token[:-1] + replacement
        with self.assertRaises(AISecretKeyError) as ctx:
            decrypt_ai_secret(corrupted)
        self.assertNotIn(TEST_AI_SECRET_KEY, str(ctx.exception))


class SharedSecretBoxTests(SimpleTestCase):
    """Общий механизм: он же обслуживает почтовый контур."""

    def test_mail_module_uses_same_token_detector(self):
        from mail.domain import crypto as mail_crypto

        self.assertIs(mail_crypto.is_fernet_token, secret_box.is_fernet_token)

    def test_empty_and_garbage_are_not_tokens(self):
        self.assertFalse(secret_box.is_fernet_token(''))
        self.assertFalse(secret_box.is_fernet_token(None))
        self.assertFalse(secret_box.is_fernet_token('plain'))
        self.assertFalse(secret_box.is_fernet_token('gAAAAA' + 'A' * 200 + '=='))

    def test_fernet_from_key_rejects_garbage_without_echoing_it(self):
        with self.assertRaises(ValueError) as ctx:
            secret_box.fernet_from_key('garbage-key')
        self.assertNotIn('garbage-key', str(ctx.exception))

    def test_encrypt_decrypt_with_fernet(self):
        fernet = secret_box.fernet_from_key(TEST_AI_SECRET_KEY)
        token = secret_box.encrypt_with(fernet, PLAIN)
        self.assertEqual(secret_box.decrypt_with(fernet, token), PLAIN)
