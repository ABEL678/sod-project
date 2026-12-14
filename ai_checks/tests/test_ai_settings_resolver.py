"""T4 плана v2: резолвер настроек ИИ компании и сохранение (§2.6, §2.10).

Покрывает: системный путь (``company=None`` — 1:1 к ``settings``, без БД),
ветки ``*_use_system``, fail-closed компании (ключ, ``AI_SECRET_KEY``,
провайдер, обязательные поля ``openai_compatible``), ключ gigachat-
эмбеддингов, ``dim``/``space`` всех провайдеров, ``save_company_ai_settings``
и отсутствие секретов в текстах ошибок.
"""

from pathlib import Path
import inspect

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

from ai_checks.domain.ai_settings import (
    AIProviderConfigError, EmbeddingConfig, LLMConfig, embedding_space,
    get_company_ai_settings, resolve_embedding_config, resolve_llm_config,
    save_company_ai_settings,
)
from ai_checks.domain.crypto import decrypt_ai_secret, encrypt_ai_secret
from ai_checks.domain.models import CompanyAISettings
from storage.domain.models import Company

TEST_AI_SECRET_KEY = Fernet.generate_key().decode()
OTHER_AI_SECRET_KEY = Fernet.generate_key().decode()
PLAIN_LLM_KEY = 'sk-llm-SecretKey123!'
PLAIN_EMBEDDING_KEY = 'sk-emb-SecretKey456!'
SYSTEM_LLM_KEY, SYSTEM_EMBEDDING_KEY = 'sys-llm-auth-key', 'sys-embed-key'
GIGA_BASE_URL = 'https://api.giga.chat/v1'
CLOUDRU_BASE_URL = 'https://foundation-models.api.cloud.ru'
OPENAI_BASE_URL = 'https://api.example.com/v1'

SYSTEM_AI = dict(
    AI_SECRET_KEY=TEST_AI_SECRET_KEY, AI_GIGACHAT_AUTH_KEY=SYSTEM_LLM_KEY,
    AI_GIGACHAT_MODEL='GigaChat-2-Max', AI_GIGACHAT_TIMEOUT=30,
    AI_GIGACHAT_VERIFY_SSL=True, AI_GIGACHAT_API_BASE_URL=GIGA_BASE_URL,
    AI_EMBEDDING_PROVIDER='cloudru',
    AI_EMBEDDING_API_KEY=SYSTEM_EMBEDDING_KEY,
    AI_EMBEDDING_API_BASE_URL=CLOUDRU_BASE_URL,
    AI_EMBEDDING_VERIFY_SSL=True, AI_EMBEDDING_DIM=1024,
    AI_EMBEDDING_BATCH_SIZE=8, AI_EMBEDDING_TIMEOUT=60,
    AI_EMBEDDING_MODEL='', AI_LLM_PROVIDER='gigachat',
)


# --- системная конфигурация (company=None) ---------------------------------


@override_settings(**SYSTEM_AI)
class SystemLLMConfigTests(SimpleTestCase):
    """company=None: значения settings 1:1; SimpleTestCase запрещает БД."""

    def test_company_none_maps_settings_one_to_one_without_db_queries(self):
        self.assertEqual(
            resolve_llm_config(),
            LLMConfig(
                'gigachat', 'GigaChat-2-Max', SYSTEM_LLM_KEY, GIGA_BASE_URL,
                30.0, True, 'system',
            ),
        )
        self.assertIsInstance(resolve_llm_config().timeout, float)

    @override_settings(AI_GIGACHAT_TIMEOUT=45, AI_GIGACHAT_VERIFY_SSL=False)
    def test_timeout_is_float_and_verify_ssl_false_is_honoured(self):
        cfg = resolve_llm_config()
        self.assertEqual(cfg.timeout, 45.0)
        self.assertIs(cfg.verify_ssl, False)

    @override_settings(AI_GIGACHAT_AUTH_KEY='')
    def test_system_llm_without_key_is_not_an_error(self):
        """LLM без системного ключа — не ошибка: адаптер даст заглушку."""
        self.assertEqual(resolve_llm_config().api_key, '')

    @override_settings(AI_LLM_PROVIDER='openai_compatible',
                       AI_LLM_MODEL='ignored-model', AI_LLM_TIMEOUT=7)
    def test_system_llm_stays_gigachat_and_ignores_ai_llm_settings(self):
        """Системный путь LLM — как сейчас; AI_LLM_* не читаются."""
        cfg = resolve_llm_config()
        self.assertEqual(
            (cfg.provider, cfg.model, cfg.timeout),
            ('gigachat', 'GigaChat-2-Max', 30.0),
        )


@override_settings(**SYSTEM_AI)
class SystemEmbeddingConfigTests(SimpleTestCase):
    """Системная конфигурация эмбеддингов: провайдер, дефолты, space, dim."""

    def test_cloudru_defaults(self):
        self.assertEqual(
            resolve_embedding_config(),
            EmbeddingConfig(
                'cloudru', 'BAAI/bge-m3', SYSTEM_EMBEDDING_KEY,
                CLOUDRU_BASE_URL, 1024, 60.0, 8, True, 'system',
                'bge-m3:1024',
            ),
        )

    @override_settings(AI_EMBEDDING_PROVIDER='onnx', AI_EMBEDDING_API_KEY='')
    def test_onnx_space_and_empty_key(self):
        cfg = resolve_embedding_config()
        self.assertEqual((cfg.provider, cfg.model, cfg.space),
                         ('onnx', 'bge-m3', 'bge-m3:1024'))
        self.assertEqual(cfg.api_key, '')

    @override_settings(
        AI_EMBEDDING_PROVIDER='gigachat', AI_EMBEDDING_API_KEY='',
    )
    def test_gigachat_space_key_and_base_url(self):
        cfg = resolve_embedding_config()
        self.assertEqual(
            (cfg.provider, cfg.model, cfg.api_key, cfg.base_url, cfg.space),
            ('gigachat', 'Embeddings', SYSTEM_LLM_KEY, GIGA_BASE_URL,
             'gigachat-embeddings:Embeddings:1024'),
        )

    @override_settings(
        AI_EMBEDDING_PROVIDER='gigachat', AI_EMBEDDING_MODEL='Embeddings-2',
    )
    def test_gigachat_model_from_ai_embedding_model(self):
        self.assertEqual(
            resolve_embedding_config().space,
            'gigachat-embeddings:Embeddings-2:1024',
        )

    @override_settings(AI_EMBEDDING_DIM=768)
    def test_dim_is_always_settings_value(self):
        cfg = resolve_embedding_config()
        self.assertEqual((cfg.dim, cfg.space), (768, 'bge-m3:768'))

    @override_settings(
        AI_EMBEDDING_BATCH_SIZE=4, AI_EMBEDDING_TIMEOUT=25,
        AI_EMBEDDING_VERIFY_SSL=False,
    )
    def test_batch_size_timeout_verify_ssl_from_settings(self):
        cfg = resolve_embedding_config()
        self.assertEqual(
            (cfg.batch_size, cfg.timeout, cfg.verify_ssl), (4, 25.0, False),
        )

    def test_unknown_or_empty_provider_is_config_error(self):
        for value in ('unknown', ''):
            with self.subTest(provider=value):
                with override_settings(AI_EMBEDDING_PROVIDER=value):
                    with self.assertRaises(AIProviderConfigError) as ctx:
                        resolve_embedding_config()
                message = str(ctx.exception)
                self.assertIn('не поддерживается', message)
                self.assertIn(value, message)

    @override_settings(AI_EMBEDDING_API_KEY='')
    def test_system_embedding_without_key_is_mapped_not_an_error(self):
        """Пустой системный ключ — fail-fast адаптера, не резолвера."""
        self.assertEqual(resolve_embedding_config().api_key, '')


# --- company: отсутствие записи и use_system=True --------------------------


@override_settings(**SYSTEM_AI)
class CompanyFallbackTests(TestCase):
    """Нет записи / ``*_use_system=True`` — системная конфигурация."""

    def setUp(self):
        self.company = Company.objects.create(name='ИИ-резолвер A')

    def _token(self):
        """Валидный Fernet-токен: при ``AI_SECRET_KEY=''`` его нельзя прочесть."""
        with override_settings(AI_SECRET_KEY=TEST_AI_SECRET_KEY):
            return encrypt_ai_secret(PLAIN_LLM_KEY)

    def test_no_record_uses_system_config_one_query_per_section(self):
        with self.assertNumQueries(1):
            llm_cfg = resolve_llm_config(company=self.company)
        with self.assertNumQueries(1):
            emb_cfg = resolve_embedding_config(company=self.company)
        self.assertEqual(
            (llm_cfg.source, llm_cfg.provider, llm_cfg.api_key),
            ('system', 'gigachat', SYSTEM_LLM_KEY),
        )
        self.assertEqual((emb_cfg.source, emb_cfg.space),
                         ('system', 'bge-m3:1024'))

    @override_settings(AI_SECRET_KEY='')
    def test_llm_use_system_true_ignores_company_fields(self):
        CompanyAISettings.objects.create(
            company=self.company,
            llm_use_system=True,
            llm_provider='openai_compatible',
            llm_model='client-model',
            llm_base_url=OPENAI_BASE_URL,
            llm_api_key_encrypted=self._token(),
        )
        cfg = resolve_llm_config(company=self.company)
        self.assertEqual(
            (cfg.source, cfg.provider, cfg.model, cfg.base_url, cfg.api_key),
            ('system', 'gigachat', 'GigaChat-2-Max', GIGA_BASE_URL,
             SYSTEM_LLM_KEY),
        )

    @override_settings(AI_SECRET_KEY='')
    def test_embedding_use_system_true_ignores_company_fields(self):
        CompanyAISettings.objects.create(
            company=self.company,
            embedding_use_system=True,
            embedding_provider='openai_compatible',
            embedding_model='client-embed',
            embedding_base_url=OPENAI_BASE_URL,
            embedding_api_key_encrypted=self._token(),
        )
        cfg = resolve_embedding_config(company=self.company)
        self.assertEqual(
            (cfg.source, cfg.provider, cfg.space),
            ('system', 'cloudru', 'bge-m3:1024'),
        )

    def test_sections_are_independent(self):
        CompanyAISettings.objects.create(
            company=self.company,
            llm_use_system=False,
            llm_provider='gigachat',
            llm_model='GigaChat-3-Pro',
            llm_api_key_encrypted=encrypt_ai_secret(PLAIN_LLM_KEY),
            embedding_use_system=True,
            embedding_provider='openai_compatible',
        )
        llm_cfg = resolve_llm_config(company=self.company)
        emb_cfg = resolve_embedding_config(company=self.company)
        self.assertEqual((llm_cfg.source, llm_cfg.model),
                         ('company', 'GigaChat-3-Pro'))
        self.assertEqual((emb_cfg.source, emb_cfg.space),
                         ('system', 'bge-m3:1024'))

    def test_get_company_ai_settings_and_pk_company_argument(self):
        with self.assertNumQueries(0):
            self.assertIsNone(get_company_ai_settings(None))
        row = CompanyAISettings.objects.create(company=self.company)
        self.assertEqual(get_company_ai_settings(self.company), row)
        self.assertEqual(get_company_ai_settings(self.company.pk), row)
        CompanyAISettings.objects.filter(pk=row.pk).update(
            llm_use_system=False,
            llm_provider='gigachat',
            llm_model='GigaChat-3-Pro',
            llm_api_key_encrypted=encrypt_ai_secret(PLAIN_LLM_KEY),
        )
        self.assertEqual(resolve_llm_config(company=self.company.pk).source,
                         'company')


# --- company: LLM ----------------------------------------------------------


@override_settings(**SYSTEM_AI)
class CompanyLLMResolutionTests(TestCase):
    """``llm_use_system=False``: значения компании, fail-closed без отката."""

    def setUp(self):
        self.company = Company.objects.create(name='ИИ-резолвер B')
        self.token = encrypt_ai_secret(PLAIN_LLM_KEY)

    def _enable(self, **fields):
        defaults = dict(
            company=self.company, llm_use_system=False,
            llm_provider='gigachat', llm_api_key_encrypted=self.token,
        )
        defaults.update(fields)
        return CompanyAISettings.objects.create(**defaults)

    def test_gigachat_company_values_and_decrypted_key(self):
        self._enable(llm_model='GigaChat-3-Pro')
        self.assertEqual(
            resolve_llm_config(company=self.company),
            LLMConfig('gigachat', 'GigaChat-3-Pro', PLAIN_LLM_KEY,
                      GIGA_BASE_URL, 30.0, True, 'company'),
        )

    def test_gigachat_empty_fields_fall_back_to_system_defaults(self):
        self._enable()
        cfg = resolve_llm_config(company=self.company)
        self.assertEqual((cfg.model, cfg.base_url),
                         ('GigaChat-2-Max', GIGA_BASE_URL))

    def test_gigachat_company_base_url_is_honoured(self):
        self._enable(llm_base_url='https://gigachat.example/v1')
        self.assertEqual(resolve_llm_config(company=self.company).base_url,
                         'https://gigachat.example/v1')

    def test_gigachat_missing_key_raises_without_system_fallback(self):
        self._enable(llm_api_key_encrypted='')
        with self.assertRaises(AIProviderConfigError) as ctx:
            resolve_llm_config(company=self.company)
        message = str(ctx.exception)
        self.assertIn('fail-closed', message)
        self.assertNotIn(SYSTEM_LLM_KEY, message)

    def test_missing_or_wrong_ai_secret_key_fails_closed(self):
        self._enable()
        for label, key in (('empty', ''), ('other', OTHER_AI_SECRET_KEY)):
            with self.subTest(case=label):
                with override_settings(AI_SECRET_KEY=key):
                    with self.assertRaises(AIProviderConfigError) as ctx:
                        resolve_llm_config(company=self.company)
                message = str(ctx.exception)
                self.assertIn('AI_SECRET_KEY', message)
                self.assertNotIn(PLAIN_LLM_KEY, message)
                self.assertNotIn(self.token, message)

    def test_plaintext_token_in_db_is_rejected_without_echo(self):
        row = self._enable()
        CompanyAISettings.objects.filter(pk=row.pk).update(
            llm_api_key_encrypted='plain-key-in-db-123',
        )
        with self.assertRaises(AIProviderConfigError) as ctx:
            resolve_llm_config(company=self.company)
        self.assertNotIn('plain-key-in-db-123', str(ctx.exception))

    def test_openai_compatible_full_config_is_resolved(self):
        self._enable(llm_provider='openai_compatible', llm_model='client-llm',
                     llm_base_url=OPENAI_BASE_URL)
        cfg = resolve_llm_config(company=self.company)
        self.assertEqual((cfg.provider, cfg.model, cfg.base_url, cfg.api_key,
                          cfg.source),
                         ('openai_compatible', 'client-llm', OPENAI_BASE_URL,
                          PLAIN_LLM_KEY, 'company'))

    def test_openai_compatible_requires_base_url_model_and_key(self):
        cases = (
            ('base_url', dict(llm_model='client-llm', llm_base_url=''),
             'base_url'),
            ('model', dict(llm_model='', llm_base_url=OPENAI_BASE_URL),
             'model'),
            ('key', dict(llm_model='client-llm', llm_base_url=OPENAI_BASE_URL,
                         llm_api_key_encrypted=''), 'fail-closed'),
        )
        for name, fields, expected in cases:
            with self.subTest(case=name):
                CompanyAISettings.objects.all().delete()
                self._enable(llm_provider='openai_compatible', **fields)
                with self.assertRaises(AIProviderConfigError) as ctx:
                    resolve_llm_config(company=self.company)
                message = str(ctx.exception)
                self.assertIn(expected, message)
                self.assertNotIn(PLAIN_LLM_KEY, message)

    def test_unknown_provider_is_config_error(self):
        row = self._enable()
        CompanyAISettings.objects.filter(pk=row.pk).update(
            llm_provider='custom',
        )
        with self.assertRaises(AIProviderConfigError) as ctx:
            resolve_llm_config(company=self.company)
        self.assertIn('custom', str(ctx.exception))


# --- company: эмбеддинги ---------------------------------------------------


@override_settings(**SYSTEM_AI)
class CompanyEmbeddingResolutionTests(TestCase):
    """``embedding_use_system=False``: провайдеры, ключи, space, dim."""

    def setUp(self):
        self.company = Company.objects.create(name='ИИ-резолвер C')
        self.embedding_token = encrypt_ai_secret(PLAIN_EMBEDDING_KEY)
        self.llm_token = encrypt_ai_secret(PLAIN_LLM_KEY)

    def _enable(self, **fields):
        defaults = dict(
            company=self.company, embedding_use_system=False,
            embedding_provider='cloudru',
            embedding_api_key_encrypted=self.embedding_token,
        )
        defaults.update(fields)
        return CompanyAISettings.objects.create(**defaults)

    def test_cloudru_company_values_and_system_defaults(self):
        self._enable()
        self.assertEqual(
            resolve_embedding_config(company=self.company),
            EmbeddingConfig('cloudru', 'BAAI/bge-m3', PLAIN_EMBEDDING_KEY,
                            CLOUDRU_BASE_URL, 1024, 60.0, 8, True, 'company',
                            'bge-m3:1024'),
        )

    def test_cloudru_own_model_and_base_url(self):
        self._enable(embedding_model='BAAI/bge-m3',
                     embedding_base_url='https://cloud.example')
        cfg = resolve_embedding_config(company=self.company)
        self.assertEqual((cfg.base_url, cfg.space),
                         ('https://cloud.example', 'bge-m3:1024'))
        CompanyAISettings.objects.filter(company=self.company).update(
            embedding_model='custom-embed',
        )
        self.assertEqual(resolve_embedding_config(company=self.company).space,
                         'cloudru:custom-embed:1024')

    def test_cloudru_empty_key_raises(self):
        self._enable(embedding_api_key_encrypted='')
        with self.assertRaises(AIProviderConfigError) as ctx:
            resolve_embedding_config(company=self.company)
        message = str(ctx.exception)
        self.assertIn('fail-closed', message)
        self.assertNotIn(SYSTEM_EMBEDDING_KEY, message)

    def test_gigachat_own_key_and_space(self):
        self._enable(embedding_provider='gigachat')
        cfg = resolve_embedding_config(company=self.company)
        self.assertEqual(
            (cfg.provider, cfg.model, cfg.api_key, cfg.base_url, cfg.space),
            ('gigachat', 'Embeddings', PLAIN_EMBEDDING_KEY, GIGA_BASE_URL,
             'gigachat-embeddings:Embeddings:1024'),
        )

    def test_gigachat_empty_embedding_key_uses_company_llm_key(self):
        self._enable(embedding_provider='gigachat',
                     embedding_api_key_encrypted='',
                     llm_api_key_encrypted=self.llm_token)
        self.assertEqual(
            resolve_embedding_config(company=self.company).api_key,
            PLAIN_LLM_KEY,
        )

    def test_gigachat_both_keys_empty_raises(self):
        self._enable(embedding_provider='gigachat',
                     embedding_api_key_encrypted='', llm_api_key_encrypted='')
        with self.assertRaises(AIProviderConfigError) as ctx:
            resolve_embedding_config(company=self.company)
        self.assertIn('fail-closed', str(ctx.exception))
        self.assertNotIn(SYSTEM_LLM_KEY, str(ctx.exception))

    def test_missing_ai_secret_key_fails_closed(self):
        self._enable()
        with override_settings(AI_SECRET_KEY=''):
            with self.assertRaises(AIProviderConfigError) as ctx:
                resolve_embedding_config(company=self.company)
        message = str(ctx.exception)
        self.assertIn('AI_SECRET_KEY', message)
        self.assertNotIn(PLAIN_EMBEDDING_KEY, message)
        self.assertNotIn(self.embedding_token, message)

    def test_gigachat_fallback_key_needs_ai_secret_key_too(self):
        self._enable(embedding_provider='gigachat',
                     embedding_api_key_encrypted='',
                     llm_api_key_encrypted=self.llm_token)
        with override_settings(AI_SECRET_KEY=''):
            with self.assertRaises(AIProviderConfigError):
                resolve_embedding_config(company=self.company)

    def test_openai_compatible_company_values_and_space(self):
        self._enable(embedding_provider='openai_compatible',
                     embedding_model='text-embedding-3-small',
                     embedding_base_url=OPENAI_BASE_URL)
        cfg = resolve_embedding_config(company=self.company)
        self.assertEqual(
            (cfg.provider, cfg.model, cfg.base_url, cfg.api_key, cfg.space),
            ('openai_compatible', 'text-embedding-3-small', OPENAI_BASE_URL,
             PLAIN_EMBEDDING_KEY,
             'openai-embeddings:text-embedding-3-small:1024'),
        )

    def test_openai_compatible_requires_base_url_model_and_key(self):
        cases = (
            ('base_url', dict(embedding_model='client-embed',
                              embedding_base_url=''), 'base_url'),
            ('model', dict(embedding_model='',
                           embedding_base_url=OPENAI_BASE_URL), 'model'),
            ('key', dict(embedding_model='client-embed',
                         embedding_base_url=OPENAI_BASE_URL,
                         embedding_api_key_encrypted=''), 'fail-closed'),
        )
        for name, fields, expected in cases:
            with self.subTest(case=name):
                CompanyAISettings.objects.all().delete()
                self._enable(embedding_provider='openai_compatible', **fields)
                with self.assertRaises(AIProviderConfigError) as ctx:
                    resolve_embedding_config(company=self.company)
                message = str(ctx.exception)
                self.assertIn(expected, message)
                self.assertNotIn(SYSTEM_EMBEDDING_KEY, message)

    def test_onnx_and_unknown_provider_are_config_errors(self):
        row = self._enable()
        for provider in ('onnx', 'custom'):
            with self.subTest(provider=provider):
                CompanyAISettings.objects.filter(pk=row.pk).update(
                    embedding_provider=provider,
                )
                with self.assertRaises(AIProviderConfigError) as ctx:
                    resolve_embedding_config(company=self.company)
                self.assertIn(provider, str(ctx.exception))

    @override_settings(AI_EMBEDDING_DIM=768)
    def test_dim_is_always_settings_value(self):
        self._enable()
        cfg = resolve_embedding_config(company=self.company)
        self.assertEqual((cfg.dim, cfg.space), (768, 'bge-m3:768'))

    def test_verify_ssl_not_controlled_by_company(self):
        self._enable()
        with override_settings(AI_EMBEDDING_VERIFY_SSL=False):
            self.assertIs(
                resolve_embedding_config(company=self.company).verify_ssl,
                False,
            )
        gigachat_company = Company.objects.create(name='ИИ-резолвер D')
        CompanyAISettings.objects.create(
            company=gigachat_company, embedding_use_system=False,
            embedding_provider='gigachat',
            embedding_api_key_encrypted=self.embedding_token,
        )
        with override_settings(AI_GIGACHAT_VERIFY_SSL=False,
                               AI_EMBEDDING_VERIFY_SSL=True):
            self.assertIs(
                resolve_embedding_config(company=gigachat_company).verify_ssl,
                False,
            )


# --- сохранение настроек ---------------------------------------------------


@override_settings(**SYSTEM_AI)
class SaveCompanyAISettingsTests(TestCase):
    """``save_company_ai_settings``: шифрование, «не менять», очистка, actor."""

    def setUp(self):
        self.company = Company.objects.create(name='ИИ-сохранение A')
        user_model = get_user_model()
        self.actor = user_model.objects.create_user(
            username='ai-settings-actor', password='x',
        )
        self.other_actor = user_model.objects.create_user(
            username='ai-settings-actor-2', password='x',
        )

    def _full_data(self, **overrides):
        data = {
            'llm_use_system': False, 'llm_provider': 'openai_compatible',
            'llm_model': 'client-llm', 'llm_base_url': OPENAI_BASE_URL,
            'llm_api_key': PLAIN_LLM_KEY, 'llm_clear_key': False,
            'embedding_use_system': False,
            'embedding_provider': 'openai_compatible',
            'embedding_model': 'client-embed',
            'embedding_base_url': OPENAI_BASE_URL,
            'embedding_api_key': PLAIN_EMBEDDING_KEY,
            'embedding_clear_key': False,
        }
        data.update(overrides)
        return data

    def test_creates_row_with_encrypted_keys_and_updated_by(self):
        row = save_company_ai_settings(
            self.company, data=self._full_data(), actor=self.actor,
        )
        self.assertEqual(row.company_id, self.company.pk)
        row.refresh_from_db()
        self.assertFalse(row.llm_use_system or row.embedding_use_system)
        self.assertEqual(
            (row.llm_provider, row.llm_model, row.llm_base_url,
             row.embedding_provider, row.embedding_model,
             row.updated_by_id),
            ('openai_compatible', 'client-llm', OPENAI_BASE_URL,
             'openai_compatible', 'client-embed', self.actor.pk),
        )
        self.assertNotIn(PLAIN_LLM_KEY, row.llm_api_key_encrypted)
        self.assertNotIn(PLAIN_EMBEDDING_KEY, row.embedding_api_key_encrypted)
        self.assertEqual(
            decrypt_ai_secret(row.llm_api_key_encrypted), PLAIN_LLM_KEY,
        )
        self.assertEqual(
            decrypt_ai_secret(row.embedding_api_key_encrypted),
            PLAIN_EMBEDDING_KEY,
        )
        self.assertTrue(row.llm_key_set and row.embedding_key_set)

    def test_empty_key_input_does_not_change_stored_key(self):
        save_company_ai_settings(
            self.company, data=self._full_data(), actor=self.actor,
        )
        before = CompanyAISettings.objects.get(company=self.company)
        save_company_ai_settings(
            self.company,
            data=self._full_data(
                llm_api_key='', embedding_api_key='', llm_model='new-model',
            ),
            actor=self.other_actor,
        )
        after = CompanyAISettings.objects.get(company=self.company)
        self.assertEqual(after.llm_api_key_encrypted,
                         before.llm_api_key_encrypted)
        self.assertEqual(after.embedding_api_key_encrypted,
                         before.embedding_api_key_encrypted)
        self.assertEqual(after.llm_model, 'new-model')
        self.assertEqual(after.updated_by_id, self.other_actor.pk)

    def test_clear_flag_removes_stored_keys(self):
        save_company_ai_settings(
            self.company, data=self._full_data(), actor=self.actor,
        )
        row = save_company_ai_settings(
            self.company,
            data=self._full_data(
                llm_api_key='', embedding_api_key='',
                llm_clear_key=True, embedding_clear_key=True,
            ),
            actor=self.actor,
        )
        row.refresh_from_db()
        self.assertEqual((row.llm_api_key_encrypted,
                          row.embedding_api_key_encrypted), ('', ''))
        self.assertFalse(row.llm_key_set)
        self.assertFalse(row.embedding_key_set)

    def test_clear_flag_wins_over_new_key_in_same_request(self):
        row = save_company_ai_settings(
            self.company,
            data=self._full_data(llm_api_key=PLAIN_LLM_KEY,
                                 llm_clear_key=True),
            actor=self.actor,
        )
        row.refresh_from_db()
        self.assertEqual(row.llm_api_key_encrypted, '')
        self.assertTrue(row.embedding_key_set)

    def test_new_key_overwrites_stored_token(self):
        save_company_ai_settings(
            self.company, data=self._full_data(), actor=self.actor,
        )
        row = save_company_ai_settings(
            self.company,
            data=self._full_data(llm_api_key='sk-new-llm-key',
                                 embedding_api_key='sk-new-emb'),
            actor=self.actor,
        )
        row.refresh_from_db()
        self.assertEqual(decrypt_ai_secret(row.llm_api_key_encrypted),
                         'sk-new-llm-key')
        self.assertEqual(decrypt_ai_secret(row.embedding_api_key_encrypted),
                         'sk-new-emb')

    def test_missing_ai_secret_key_with_new_key_keeps_record_unchanged(self):
        save_company_ai_settings(
            self.company, data=self._full_data(), actor=self.actor,
        )
        before = CompanyAISettings.objects.get(company=self.company)
        with override_settings(AI_SECRET_KEY=''):
            with self.assertRaises(AIProviderConfigError) as ctx:
                save_company_ai_settings(
                    self.company,
                    data=self._full_data(llm_api_key='sk-broken-new-key',
                                         llm_model='should-not-be-saved'),
                    actor=self.other_actor,
                )
        self.assertNotIn('sk-broken-new-key', str(ctx.exception))
        after = CompanyAISettings.objects.get(company=self.company)
        self.assertEqual(after.llm_api_key_encrypted,
                         before.llm_api_key_encrypted)
        self.assertEqual(after.llm_model, before.llm_model)
        self.assertEqual(after.updated_by_id, self.actor.pk)

    def test_missing_ai_secret_key_on_create_writes_nothing(self):
        company = Company.objects.create(name='ИИ-сохранение B')
        with override_settings(AI_SECRET_KEY=''):
            with self.assertRaises(AIProviderConfigError):
                save_company_ai_settings(
                    company, data=self._full_data(), actor=self.actor,
                )
        self.assertFalse(
            CompanyAISettings.objects.filter(company=company).exists(),
        )

    def test_save_without_new_keys_works_without_ai_secret_key(self):
        data = {
            'llm_use_system': False, 'llm_provider': 'gigachat',
            'llm_model': 'GigaChat-3-Pro', 'llm_base_url': '',
            'llm_api_key': '', 'embedding_use_system': True,
            'embedding_provider': 'cloudru', 'embedding_api_key': '',
        }
        with override_settings(AI_SECRET_KEY=''):
            row = save_company_ai_settings(
                self.company, data=data, actor=self.actor,
            )
        row.refresh_from_db()
        self.assertEqual(row.llm_model, 'GigaChat-3-Pro')
        self.assertEqual(row.llm_api_key_encrypted, '')
        self.assertEqual(row.embedding_api_key_encrypted, '')

    def test_clear_works_without_ai_secret_key(self):
        save_company_ai_settings(
            self.company, data=self._full_data(), actor=self.actor,
        )
        with override_settings(AI_SECRET_KEY=''):
            row = save_company_ai_settings(
                self.company,
                data={'llm_clear_key': True, 'embedding_clear_key': True},
                actor=self.actor,
            )
        row.refresh_from_db()
        self.assertEqual((row.llm_api_key_encrypted,
                          row.embedding_api_key_encrypted), ('', ''))

    def test_unknown_provider_rejected_before_write(self):
        for providers in (dict(llm_provider='custom'),
                          dict(embedding_provider='onnx')):
            with self.subTest(providers=providers):
                company = Company.objects.create(name='ИИ-сохранение C')
                with self.assertRaises(AIProviderConfigError):
                    save_company_ai_settings(
                        company, data=self._full_data(**providers),
                        actor=self.actor,
                    )
                self.assertFalse(
                    CompanyAISettings.objects.filter(company=company).exists(),
                )

    def test_actor_is_optional_and_bad_arguments_are_value_errors(self):
        row = save_company_ai_settings(
            self.company, data=self._full_data(), actor=None,
        )
        row.refresh_from_db()
        self.assertIsNone(row.updated_by_id)
        with self.assertRaises(ValueError):
            save_company_ai_settings(None, data={}, actor=self.actor)
        with self.assertRaises(ValueError):
            save_company_ai_settings(self.company, data=None,
                                     actor=self.actor)

    def test_saved_settings_are_resolved_for_company(self):
        save_company_ai_settings(
            self.company, data=self._full_data(), actor=self.actor,
        )
        llm_cfg = resolve_llm_config(company=self.company)
        self.assertEqual(
            (llm_cfg.source, llm_cfg.provider, llm_cfg.model,
             llm_cfg.api_key),
            ('company', 'openai_compatible', 'client-llm', PLAIN_LLM_KEY),
        )
        emb_cfg = resolve_embedding_config(company=self.company)
        self.assertEqual(
            (emb_cfg.source, emb_cfg.api_key, emb_cfg.space),
            ('company', PLAIN_EMBEDDING_KEY,
             'openai-embeddings:client-embed:1024'),
        )

    def test_incomplete_openai_compatible_stored_but_resolver_closed(self):
        """Полноту полей проверяет форма (T7); резолвер закрыт, а не молчит."""
        save_company_ai_settings(
            self.company,
            data={'llm_use_system': False, 'llm_model': '',
                  'llm_provider': 'openai_compatible', 'llm_base_url': ''},
            actor=self.actor,
        )
        self.assertTrue(
            CompanyAISettings.objects.filter(company=self.company).exists(),
        )
        with self.assertRaises(AIProviderConfigError):
            resolve_llm_config(company=self.company)


# --- гигиена модуля --------------------------------------------------------


@override_settings(**SYSTEM_AI)
class ModuleHygieneTests(TestCase):
    """Резолвер не ходит в сеть и не логирует секреты."""

    def test_module_source_has_no_network_clients(self):
        source = Path(inspect.getsourcefile(embedding_space)).read_text(
            encoding='utf-8',
        )
        for banned in ('httpx', 'requests', 'urllib', 'socket'):
            self.assertNotIn(banned, source)

    def test_resolve_does_not_log_secrets(self):
        company = Company.objects.create(name='ИИ-гигиена')
        CompanyAISettings.objects.create(
            company=company,
            llm_use_system=False,
            llm_provider='gigachat',
            llm_api_key_encrypted=encrypt_ai_secret(PLAIN_LLM_KEY),
            embedding_use_system=False,
            embedding_provider='gigachat',
            embedding_api_key_encrypted=encrypt_ai_secret(
                PLAIN_EMBEDDING_KEY,
            ),
        )
        with self.assertNoLogs('ai_checks', level='DEBUG'):
            llm_cfg = resolve_llm_config(company=company)
            emb_cfg = resolve_embedding_config(company=company)
        self.assertEqual(llm_cfg.api_key, PLAIN_LLM_KEY)
        self.assertEqual(emb_cfg.api_key, PLAIN_EMBEDDING_KEY)
