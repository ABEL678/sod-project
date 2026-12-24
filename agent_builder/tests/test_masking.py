"""Шаг 4.6: маскирование секретов и ограничение длины метаданных трасс."""

import json

from django.test import SimpleTestCase, TestCase

from agent_builder.domain.masking import (
    DEFAULT_MAX_LENGTH,
    MASK,
    is_sensitive_key,
    mask_headers,
    mask_secrets,
    truncate_text,
)
from agent_builder.models import AgentRun, AgentTraceSpan
from storage.domain.models import Company

BEARER_TOKEN = 'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJkYi1sZWFrIn0.c2lnbmF0dXJlLTEyMw'
FERNET_TOKEN = 'gAAAAABdb-leak-fernet-token-0123456789abcdef'
SK_TOKEN = 'sk-db-leak-key-0123456789abcdef'
API_KEY = 'db-leak-api-key-ZXhhbXBsZQ'


class SensitiveKeyTests(SimpleTestCase):
    def test_sensitive_keys(self):
        for key in (
            'Authorization', 'api_key', 'apiKey', 'apikey', 'X-Api-Key',
            'token', 'access_token', 'refreshToken', 'password', 'passwd',
            'secret', 'client_secret', 'private_key', 'cookie', 'Set-Cookie',
            'credentials', 'bearer',
        ):
            with self.subTest(key=key):
                self.assertTrue(is_sensitive_key(key))

    def test_non_secret_keys(self):
        for key in (
            'tokens_in', 'tokens_out', 'max_tokens', 'prompt_tokens',
            'token_count', 'token_usage', 'model', 'name', 'url', 'status',
            'count', 'duration_ms', '', None,
        ):
            with self.subTest(key=key):
                self.assertFalse(is_sensitive_key(key))


class MaskStringTests(SimpleTestCase):
    def test_bearer_authorization(self):
        text = f'Authorization: Bearer {BEARER_TOKEN}'
        masked = mask_secrets(text)
        self.assertNotIn(BEARER_TOKEN, masked)
        self.assertIn('Bearer ***', masked)
        self.assertIn('Authorization', masked)

    def test_basic_base64(self):
        text = 'Authorization: Basic dXNlcjpwYXNzd29yZA=='
        masked = mask_secrets(text)
        self.assertNotIn('dXNlcjpwYXNzd29yZA', masked)
        self.assertIn('***', masked)

    def test_fernet_token(self):
        masked = mask_secrets(f'зашифрованный ключ: {FERNET_TOKEN} (конец)')
        self.assertNotIn(FERNET_TOKEN, masked)
        self.assertNotIn('gAAAAAB', masked)
        self.assertIn(MASK, masked)
        self.assertIn('конец', masked)

    def test_sk_token(self):
        masked = mask_secrets(f'ключ модели {SK_TOKEN}')
        self.assertNotIn(SK_TOKEN, masked)
        self.assertIn(MASK, masked)

    def test_jwt_token(self):
        masked = mask_secrets(f'token={BEARER_TOKEN}')
        self.assertNotIn(BEARER_TOKEN, masked)
        self.assertIn(MASK, masked)

    def test_key_value_fragments(self):
        masked = mask_secrets(f'api_key={API_KEY}&x=1')
        self.assertNotIn(API_KEY, masked)
        self.assertIn('api_key=***', masked)
        masked = mask_secrets('{"password": "hunter2", "name": "ok"}')
        self.assertNotIn('hunter2', masked)
        self.assertIn('"name": "ok"', masked)

    def test_plain_string_unchanged(self):
        self.assertEqual(mask_secrets('обычный текст'), 'обычный текст')


class MaskStructureTests(SimpleTestCase):
    def test_authorization_and_api_key_in_tool_arguments(self):
        arguments = {
            'url': 'https://example.test/api',
            'method': 'POST',
            'headers': {'Authorization': f'Bearer {BEARER_TOKEN}', 'Accept': 'application/json'},
            'json': {
                'api_key': API_KEY,
                'query': 'привет',
                'nested': [
                    {'password': 'hunter2', 'access_token': 'tok-123456',
                     'refresh_token': 'secret-value'},
                    ['обычный', 'список'],
                ],
            },
        }
        masked = mask_secrets(arguments)
        serialized = json.dumps(masked, ensure_ascii=False)
        for raw in (BEARER_TOKEN, API_KEY, 'hunter2', 'tok-123456', 'secret-value'):
            self.assertNotIn(raw, serialized)
            self.assertNotIn(raw, str(masked))
        # Структура и несекретные значения сохранены.
        self.assertEqual(masked['url'], 'https://example.test/api')
        self.assertEqual(masked['method'], 'POST')
        self.assertEqual(masked['headers']['Accept'], 'application/json')
        self.assertEqual(masked['headers']['Authorization'], MASK)
        self.assertEqual(masked['json']['api_key'], MASK)
        self.assertEqual(masked['json']['query'], 'привет')
        self.assertEqual(masked['json']['nested'][0]['password'], MASK)
        self.assertEqual(masked['json']['nested'][0]['access_token'], MASK)
        self.assertEqual(masked['json']['nested'][0]['refresh_token'], MASK)
        self.assertEqual(masked['json']['nested'][1], ['обычный', 'список'])
        # Исходный объект не изменён.
        self.assertEqual(arguments['json']['api_key'], API_KEY)

    def test_nested_lists_and_tuples(self):
        value = {
            'items': [
                {'token': 'abc'},
                ('Authorization', f'Bearer {BEARER_TOKEN}'),
            ],
        }
        masked = mask_secrets(value)
        self.assertIsInstance(masked['items'], list)
        self.assertIsInstance(masked['items'][1], tuple)
        self.assertNotIn(BEARER_TOKEN, str(masked))
        self.assertEqual(masked['items'][0]['token'], MASK)

    def test_non_secret_values_not_masked(self):
        value = {
            'count': 42,
            'name': 'Отчёт',
            'tokens_in': 15,
            'tokens_out': 7,
            'max_tokens': 1000,
            'token_count': 3,
            'enabled': True,
            'none': None,
            'ratio': 0.5,
            'items': [1, 2, 'ok'],
        }
        self.assertEqual(mask_secrets(value), value)

    def test_empty_sensitive_values_kept(self):
        self.assertEqual(
            mask_secrets({'password': None, 'secret': '', 'token': {}, 'api_key': []}),
            {'password': None, 'secret': '', 'token': {}, 'api_key': []},
        )
        self.assertEqual(mask_secrets({'token': 12345}), {'token': MASK})

    def test_mask_headers(self):
        headers = {
            'Authorization': f'Bearer {BEARER_TOKEN}',
            'Cookie': 'sessionid=abcdef123456',
            'Set-Cookie': 'sessionid=abcdef123456; HttpOnly',
            'X-Api-Key': API_KEY,
            'Content-Type': 'application/json',
        }
        masked = mask_headers(headers)
        serialized = str(masked)
        for raw in (BEARER_TOKEN, 'abcdef123456', API_KEY):
            self.assertNotIn(raw, serialized)
        self.assertEqual(masked['Authorization'], MASK)
        self.assertEqual(masked['Cookie'], MASK)
        self.assertEqual(masked['Set-Cookie'], MASK)
        self.assertEqual(masked['X-Api-Key'], MASK)
        self.assertEqual(masked['Content-Type'], 'application/json')


class TruncationTests(SimpleTestCase):
    def test_long_string_truncated_with_marker(self):
        long_text = 'a' * (DEFAULT_MAX_LENGTH + 25)
        masked = mask_secrets(long_text)
        self.assertTrue(masked.startswith('a' * DEFAULT_MAX_LENGTH))
        self.assertIn('…[truncated 25 chars]', masked)
        self.assertLess(len(masked), len(long_text) + 30)

    def test_short_strings_not_truncated(self):
        self.assertEqual(mask_secrets('коротко'), 'коротко')
        self.assertEqual(truncate_text('12345', 5), '12345')
        self.assertEqual(truncate_text('123456', 5), '12345…[truncated 1 chars]')

    def test_custom_and_none_max_length(self):
        self.assertEqual(truncate_text('abcdefghij', 4), 'abcd…[truncated 6 chars]')
        self.assertEqual(truncate_text('a' * 5000, None), 'a' * 5000)
        with self.assertRaises(ValueError):
            truncate_text('abc', 0)

    def test_nested_strings_truncated(self):
        masked = mask_secrets({'body': 'b' * 50, 'items': ['c' * 50]}, max_length=10)
        self.assertIn('…[truncated 40 chars]', masked['body'])
        self.assertIn('…[truncated 40 chars]', masked['items'][0])

    def test_masking_happens_before_truncation(self):
        text = f'Bearer {BEARER_TOKEN} ' + 'x' * 2000
        masked = mask_secrets(text)
        self.assertNotIn(BEARER_TOKEN[:12], masked)
        self.assertIn('Bearer ***', masked)
        self.assertIn('…[truncated', masked)


class TraceSpanDatabasePrivacyTests(TestCase):
    """Сырые секреты не попадают в БД: meta = mask_secrets(...) → перечитать."""

    def test_span_meta_stored_without_secrets(self):
        company = Company.objects.create(name='Компания маскирования')
        run = AgentRun.objects.create(company=company)
        arguments = {
            'url': 'https://example.test/api',
            'headers': {'Authorization': f'Bearer {BEARER_TOKEN}'},
            'json': {'api_key': API_KEY, 'note': 'n' * 4000},
        }
        result = {
            'body': f'ключ: {FERNET_TOKEN}, модель: {SK_TOKEN}',
            'headers': {'Set-Cookie': 'sessionid=db-leak-cookie'},
        }
        span = AgentTraceSpan.objects.create(
            run=run,
            kind=AgentTraceSpan.Kind.TOOL,
            name='http_request',
            meta=mask_secrets({'arguments': arguments, 'result': result}),
        )
        span.refresh_from_db()
        stored = AgentTraceSpan.objects.values_list('meta', flat=True).get(pk=span.pk)
        raw = json.dumps(stored, ensure_ascii=False)
        for secret in (
            BEARER_TOKEN, API_KEY, FERNET_TOKEN, SK_TOKEN, 'db-leak-cookie',
        ):
            self.assertNotIn(secret, raw)
            self.assertNotIn(secret, span.meta.__str__())
        self.assertIn(MASK, raw)
        self.assertIn('…[truncated', stored['arguments']['json']['note'])
        self.assertLess(len(stored['arguments']['json']['note']), 4000)
        self.assertEqual(stored['arguments']['headers']['Authorization'], MASK)
        self.assertEqual(stored['result']['headers']['Set-Cookie'], MASK)
        self.assertEqual(stored['arguments']['url'], 'https://example.test/api')
