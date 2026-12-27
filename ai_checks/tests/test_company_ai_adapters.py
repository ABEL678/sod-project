"""T5 плана v2: фабрики с компанией, ``space`` адаптеров и ``api_base_url``.

Покрывает §2.7/§3.2 T5: ``get_llm_provider(model=None, company=None)``
(системный путь 1:1 как раньше, компания — её ключ/модель/URL, приоритет
модели по провайдеру, fail-closed), ``get_embedding_service(company=None)``
(три провайдера компании и системный ONNX), свойство ``space`` всех
адаптеров, ``api_base_url`` GigaChat (приоритет аргумент → settings →
константа), удалённую мёртвую фабрику. Сети нет: адаптеры только
создаются, HTTP-вызовы не выполняются (их покрывает
``test_openai_compatible.py``).
"""

from __future__ import annotations

import inspect
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.test import SimpleTestCase, TestCase, override_settings

import ai_checks.adapters.embedding_factory as embedding_factory
import ai_checks.adapters.embedding_gigachat as embedding_gigachat
from ai_checks.adapters.embedding_factory import get_embedding_service
from ai_checks.adapters.embedding_gigachat import GigaChatEmbedding
from ai_checks.adapters.embedding_onnx import (
    BgeM3OnnxEmbedding,
    CloudRuEmbedding,
)
from ai_checks.adapters.embedding_openai import OpenAICompatibleEmbedding
from ai_checks.adapters.llm_http import (
    GigaChatProvider,
    StubLLMProvider,
    get_llm_provider,
)
from ai_checks.adapters.llm_openai import OpenAICompatibleProvider
from ai_checks.domain.ai_settings import (
    AIProviderConfigError,
    resolve_embedding_config,
    resolve_llm_config,
)
from ai_checks.domain.crypto import encrypt_ai_secret
from ai_checks.domain.models import CompanyAISettings
from storage.domain.models import Company

TEST_AI_SECRET_KEY = Fernet.generate_key().decode()
SYSTEM_LLM_KEY = 'sys-llm-auth-key'
SYSTEM_EMBEDDING_KEY = 'sys-embed-key'
PLAIN_LLM_KEY = 'sk-company-llm-Secret123'
PLAIN_EMBEDDING_KEY = 'sk-company-emb-Secret456'
GIGA_BASE_URL = 'https://api.giga.chat/v1'
CLOUDRU_BASE_URL = 'https://foundation-models.api.cloud.ru'
OPENAI_BASE_URL = 'https://api.example.com/v1'

SYSTEM_AI = dict(
    AI_SECRET_KEY=TEST_AI_SECRET_KEY,
    AI_GIGACHAT_AUTH_KEY=SYSTEM_LLM_KEY,
    AI_GIGACHAT_MODEL='GigaChat-2-Max',
    AI_GIGACHAT_TIMEOUT=60,
    AI_GIGACHAT_VERIFY_SSL=True,
    AI_GIGACHAT_API_BASE_URL=GIGA_BASE_URL,
    AI_EMBEDDING_PROVIDER='cloudru',
    AI_EMBEDDING_API_KEY=SYSTEM_EMBEDDING_KEY,
    AI_EMBEDDING_API_BASE_URL=CLOUDRU_BASE_URL,
    AI_EMBEDDING_VERIFY_SSL=True,
    AI_EMBEDDING_DIM=1024,
    AI_EMBEDDING_BATCH_SIZE=8,
    AI_EMBEDDING_TIMEOUT=60,
    AI_EMBEDDING_MODEL='',
    AI_COMPANY_AI_ALLOWED_HOSTS='',
)


# --- системный путь (company=None) -----------------------------------------


@override_settings(**SYSTEM_AI)
class SystemLLMFactoryTests(SimpleTestCase):
    """``company=None``: фабрика LLM ведёт себя как до T5."""

    def test_factory_returns_gigachat_from_settings(self):
        provider = get_llm_provider()
        self.assertIsInstance(provider, GigaChatProvider)
        self.assertEqual(provider.authorization_key, SYSTEM_LLM_KEY)
        self.assertEqual(provider.model, 'GigaChat-2-Max')
        self.assertEqual(provider.api_base_url, GIGA_BASE_URL)
        self.assertEqual(provider.timeout, 12.0)
        self.assertEqual(provider.retries, 2)

    def test_system_model_wins_over_explicit_model_for_gigachat(self):
        """Единый выбор: системная модель не перебивается аргументом model."""
        self.assertEqual(
            get_llm_provider(model='GigaChat-3-Pro').model,
            'GigaChat-2-Max',
        )

    @override_settings(AI_GIGACHAT_AUTH_KEY='')
    def test_factory_without_system_key_returns_stub(self):
        self.assertIsInstance(get_llm_provider(), StubLLMProvider)

    @override_settings(AI_GIGACHAT_TIMEOUT=5, AI_GIGACHAT_VERIFY_SSL=False)
    def test_timeout_is_clamped_and_verify_ssl_is_honoured(self):
        provider = get_llm_provider()
        self.assertEqual(provider.timeout, 5.0)
        self.assertIs(provider.verify_ssl, False)


@override_settings(**SYSTEM_AI)
class SystemEmbeddingFactoryTests(SimpleTestCase):
    """``company=None``: три системных провайдера и свойство ``space``."""

    def test_cloudru_provider_and_space(self):
        service = get_embedding_service()
        self.assertIsInstance(service, CloudRuEmbedding)
        self.assertEqual(service.dim, 1024)
        self.assertEqual(service.space, 'bge-m3:1024')
        self.assertEqual(service._api_key, SYSTEM_EMBEDDING_KEY)
        self.assertEqual(service._base_url, CLOUDRU_BASE_URL)

    @override_settings(
        AI_EMBEDDING_PROVIDER='gigachat', AI_EMBEDDING_API_KEY='',
        AI_EMBEDDING_MODEL='Embeddings-2',
    )
    def test_gigachat_provider_uses_system_key_and_base_url(self):
        service = get_embedding_service()
        self.assertIsInstance(service, GigaChatEmbedding)
        self.assertEqual(service.authorization_key, SYSTEM_LLM_KEY)
        self.assertEqual(service.api_base_url, GIGA_BASE_URL)
        self.assertEqual(service.model, 'Embeddings-2')
        self.assertEqual(service.space,
                         'gigachat-embeddings:Embeddings-2:1024')
        self.assertEqual(service.model_version, 'gigachat:Embeddings-2:v1')

    @override_settings(AI_EMBEDDING_PROVIDER='onnx')
    def test_onnx_is_available_for_system_path_only(self):
        with patch.object(BgeM3OnnxEmbedding, '__init__', return_value=None):
            service = get_embedding_service()
        self.assertIsInstance(service, BgeM3OnnxEmbedding)

    @override_settings(AI_EMBEDDING_PROVIDER='unknown')
    def test_unknown_provider_raises(self):
        with self.assertRaises(RuntimeError) as ctx:
            get_embedding_service()
        self.assertIn('unknown', str(ctx.exception))

    @override_settings(AI_EMBEDDING_PROVIDER='')
    def test_empty_provider_raises(self):
        with self.assertRaises(RuntimeError):
            get_embedding_service()


@override_settings(**SYSTEM_AI)
class AdapterSpaceTests(SimpleTestCase):
    """``space`` — каноническая строка, согласованная с резолвером."""

    def test_onnx_space(self):
        adapter = object.__new__(BgeM3OnnxEmbedding)
        adapter._dim = 1024
        self.assertEqual(adapter.space, 'bge-m3:1024')

    def test_cloudru_space(self):
        adapter = CloudRuEmbedding(
            api_key='k', base_url=CLOUDRU_BASE_URL, model='BAAI/bge-m3',
        )
        self.assertEqual(adapter.space, 'bge-m3:1024')

    def test_cloudru_space_matches_resolver_system_space(self):
        adapter = CloudRuEmbedding(
            api_key='k', base_url=CLOUDRU_BASE_URL, model='BAAI/bge-m3',
        )
        self.assertEqual(adapter.space, resolve_embedding_config().space)

    def test_gigachat_space_and_model_version(self):
        adapter = GigaChatEmbedding(
            authorization_key='k', model='Embeddings', dim=1024,
        )
        self.assertEqual(adapter.space, 'gigachat-embeddings:Embeddings:1024')
        self.assertEqual(adapter.model_version, 'gigachat:Embeddings:v1')

    def test_openai_space_and_model_version(self):
        adapter = OpenAICompatibleEmbedding(
            api_key='k', base_url=OPENAI_BASE_URL, model='client-embed',
            dim=1024,
        )
        self.assertEqual(adapter.space,
                         'openai-embeddings:client-embed:1024')
        self.assertEqual(adapter.model_version, 'openai:client-embed:v1')


@override_settings(**SYSTEM_AI)
class GigaChatBaseUrlTests(SimpleTestCase):
    """``api_base_url``: приоритет аргумент → settings → константа."""

    def test_argument_has_priority(self):
        provider = GigaChatProvider(
            'k', api_base_url='https://company.gigachat.example/v1',
        )
        self.assertEqual(provider.api_base_url,
                         'https://company.gigachat.example/v1')

    def test_settings_used_without_argument(self):
        self.assertEqual(
            GigaChatProvider('k').api_base_url, GIGA_BASE_URL,
        )

    @override_settings(AI_GIGACHAT_API_BASE_URL='')
    def test_constant_used_when_nothing_configured(self):
        self.assertEqual(
            GigaChatProvider('k').api_base_url,
            GigaChatProvider.API_BASE_URL,
        )

    @override_settings(AI_GIGACHAT_API_BASE_URL='https://settings.example/v1')
    def test_empty_argument_does_not_shadow_settings(self):
        self.assertEqual(
            GigaChatProvider('k', api_base_url='  ').api_base_url,
            'https://settings.example/v1',
        )

    def test_embedding_passes_base_url_into_provider(self):
        adapter = GigaChatEmbedding(
            authorization_key='k', api_base_url='https://company.example/v1',
        )
        self.assertEqual(adapter.api_base_url, 'https://company.example/v1')
        self.assertEqual(adapter._token_source.api_base_url,
                         'https://company.example/v1')


class DeadFactoryTests(SimpleTestCase):
    """Мёртвая фабрика ``embedding_gigachat.get_embedding_service`` удалена."""

    def test_dead_factory_is_gone(self):
        self.assertFalse(
            hasattr(embedding_gigachat, 'get_embedding_service'),
        )

    def test_single_factory_entry_point(self):
        self.assertTrue(
            callable(embedding_factory.get_embedding_service),
        )
        signature = inspect.signature(get_embedding_service)
        self.assertIn('company', signature.parameters)
        self.assertIsNone(
            signature.parameters['company'].default,
        )

    def test_llm_factory_signature_is_backward_compatible(self):
        signature = inspect.signature(get_llm_provider)
        self.assertEqual(
            list(signature.parameters), ['model', 'company'],
        )
        self.assertIsNone(signature.parameters['model'].default)
        self.assertIsNone(signature.parameters['company'].default)


# --- компания ---------------------------------------------------------------


@override_settings(**SYSTEM_AI)
class CompanyLLMFactoryTests(TestCase):
    """``company``: её ключ/модель/URL, приоритет модели, fail-closed."""

    def setUp(self):
        self.company = Company.objects.create(name='ИИ-адаптеры LLM')
        self.token = encrypt_ai_secret(PLAIN_LLM_KEY)
        self.embedding_token = encrypt_ai_secret(PLAIN_EMBEDDING_KEY)

    def _enable(self, **fields):
        defaults = dict(
            company=self.company, llm_use_system=False,
            llm_provider='gigachat', llm_api_key_encrypted=self.token,
        )
        defaults.update(fields)
        return CompanyAISettings.objects.create(**defaults)

    def test_openai_company_provider_uses_company_settings(self):
        self._enable(
            llm_provider='openai_compatible', llm_model='client-llm',
            llm_base_url=OPENAI_BASE_URL,
        )
        provider = get_llm_provider(company=self.company)
        self.assertIsInstance(provider, OpenAICompatibleProvider)
        self.assertEqual(provider.api_key, PLAIN_LLM_KEY)
        self.assertEqual(provider.model, 'client-llm')
        self.assertEqual(provider.base_url, OPENAI_BASE_URL)
        self.assertEqual(provider.timeout, 12.0)
        self.assertEqual(provider.retries, 2)
        self.assertIs(provider.verify_ssl, True)
        self.assertEqual(provider.name, 'openai-compatible')

    def test_openai_company_ignores_ui_model_argument(self):
        """R10: модель компании, а не GigaChat-allowlist из UI."""
        self._enable(
            llm_provider='openai_compatible', llm_model='client-llm',
            llm_base_url=OPENAI_BASE_URL,
        )
        provider = get_llm_provider(
            model='GigaChat-3-Pro', company=self.company,
        )
        self.assertEqual(provider.model, 'client-llm')

    def test_gigachat_company_model_has_priority_over_argument(self):
        """Единый выбор компании: модель узла/UI не перебивает модель компании."""
        self._enable(llm_model='GigaChat-2')
        self.assertEqual(
            get_llm_provider(model='GigaChat-3-Pro',
                             company=self.company).model,
            'GigaChat-2',
        )
        self.assertEqual(
            get_llm_provider(company=self.company).model, 'GigaChat-2',
        )

    def test_gigachat_company_base_url_is_passed_to_provider(self):
        self._enable(
            llm_provider='gigachat', llm_base_url='https://giga.client/v1',
            llm_model='GigaChat-2',
        )
        provider = get_llm_provider(company=self.company)
        self.assertIsInstance(provider, GigaChatProvider)
        self.assertEqual(provider.api_base_url, 'https://giga.client/v1')
        self.assertEqual(provider.authorization_key, PLAIN_LLM_KEY)

    def test_use_system_company_row_falls_back_to_system_config(self):
        CompanyAISettings.objects.create(
            company=self.company, llm_use_system=True,
            llm_provider='openai_compatible', llm_model='client-llm',
            llm_base_url=OPENAI_BASE_URL, llm_api_key_encrypted=self.token,
        )
        provider = get_llm_provider(company=self.company)
        self.assertIsInstance(provider, GigaChatProvider)
        self.assertEqual(provider.authorization_key, SYSTEM_LLM_KEY)

    def test_company_without_row_uses_system_config(self):
        self.assertIsInstance(
            get_llm_provider(company=self.company), GigaChatProvider,
        )

    @override_settings(AI_GIGACHAT_AUTH_KEY='')
    def test_company_without_row_and_without_system_key_is_stub(self):
        self.assertIsInstance(
            get_llm_provider(company=self.company), StubLLMProvider,
        )

    def test_openai_company_without_base_url_fails_closed(self):
        self._enable(
            llm_provider='openai_compatible', llm_model='client-llm',
            llm_base_url='',
        )
        with self.assertRaises(AIProviderConfigError) as ctx:
            get_llm_provider(company=self.company)
        message = str(ctx.exception)
        self.assertIn('base_url', message)
        self.assertNotIn(PLAIN_LLM_KEY, message)
        self.assertNotIn(SYSTEM_LLM_KEY, message)

    def test_broken_company_key_fails_closed_without_system_fallback(self):
        self._enable(llm_api_key_encrypted='')
        with self.assertRaises(AIProviderConfigError):
            get_llm_provider(company=self.company)

    @override_settings(AI_SECRET_KEY='')
    def test_missing_ai_secret_key_fails_closed(self):
        self._enable(llm_model='GigaChat-2')
        with self.assertRaises(AIProviderConfigError) as ctx:
            get_llm_provider(company=self.company)
        message = str(ctx.exception)
        self.assertIn('AI_SECRET_KEY', message)
        self.assertNotIn(PLAIN_LLM_KEY, message)


@override_settings(**SYSTEM_AI)
class CompanyEmbeddingFactoryTests(TestCase):
    """``get_embedding_service(company=...)`: три провайдера и ``space``."""

    def setUp(self):
        self.company = Company.objects.create(name='ИИ-адаптеры эмбеддингов')
        self.token = encrypt_ai_secret(PLAIN_EMBEDDING_KEY)
        self.llm_token = encrypt_ai_secret(PLAIN_LLM_KEY)

    def _enable(self, **fields):
        defaults = dict(
            company=self.company, embedding_use_system=False,
            embedding_provider='cloudru',
            embedding_api_key_encrypted=self.token,
        )
        defaults.update(fields)
        return CompanyAISettings.objects.create(**defaults)

    def test_cloudru_company_arguments_and_space(self):
        self._enable(embedding_model='BAAI/bge-m3')
        service = get_embedding_service(company=self.company)
        self.assertIsInstance(service, CloudRuEmbedding)
        self.assertEqual(service._api_key, PLAIN_EMBEDDING_KEY)
        self.assertEqual(service._base_url, CLOUDRU_BASE_URL)
        self.assertEqual(service.dim, 1024)
        self.assertEqual(service.space, 'bge-m3:1024')

    def test_gigachat_company_arguments_space_and_base_url(self):
        self._enable(
            embedding_provider='gigachat', embedding_model='Embeddings-2',
            embedding_base_url='https://giga.client/v1',
            embedding_api_key_encrypted='', llm_api_key_encrypted=self.llm_token,
        )
        service = get_embedding_service(company=self.company)
        self.assertIsInstance(service, GigaChatEmbedding)
        # Ключ эмбеддингов пуст → ключ LLM компании (план §2.6).
        self.assertEqual(service.authorization_key, PLAIN_LLM_KEY)
        self.assertEqual(service.api_base_url, 'https://giga.client/v1')
        self.assertEqual(service.model, 'Embeddings-2')
        self.assertEqual(service.space,
                         'gigachat-embeddings:Embeddings-2:1024')

    def test_openai_compatible_company_arguments_and_space(self):
        self._enable(
            embedding_provider='openai_compatible',
            embedding_model='client-embed', embedding_base_url=OPENAI_BASE_URL,
        )
        service = get_embedding_service(company=self.company)
        self.assertIsInstance(service, OpenAICompatibleEmbedding)
        self.assertEqual(service._api_key, PLAIN_EMBEDDING_KEY)
        self.assertEqual(service.base_url, OPENAI_BASE_URL)
        self.assertEqual(service.dim, 1024)
        self.assertEqual(service.batch_size, 8)
        self.assertEqual(service.timeout, 60.0)
        self.assertEqual(service.space,
                         'openai-embeddings:client-embed:1024')
        self.assertEqual(service.model_version, 'openai:client-embed:v1')

    def test_space_of_every_company_adapter_matches_resolver(self):
        cases = (
            ('cloudru', dict(embedding_model='BAAI/bge-m3')),
            ('gigachat', dict(embedding_model='Embeddings',
                              llm_api_key_encrypted=self.llm_token)),
            ('openai_compatible', dict(embedding_model='client-embed',
                                       embedding_base_url=OPENAI_BASE_URL)),
        )
        for provider, fields in cases:
            with self.subTest(provider=provider):
                CompanyAISettings.objects.all().delete()
                self._enable(embedding_provider=provider, **fields)
                service = get_embedding_service(company=self.company)
                self.assertEqual(
                    service.space,
                    resolve_embedding_config(self.company).space,
                )

    def test_onnx_for_company_is_configuration_error(self):
        self._enable(embedding_provider='onnx')
        with self.assertRaises(AIProviderConfigError) as ctx:
            get_embedding_service(company=self.company)
        self.assertIn('onnx', str(ctx.exception))

    def test_onnx_provider_saved_in_company_row_is_configuration_error(self):
        row = self._enable()
        CompanyAISettings.objects.filter(pk=row.pk).update(
            embedding_provider='onnx',
        )
        with self.assertRaises(AIProviderConfigError) as ctx:
            get_embedding_service(company=self.company)
        self.assertIn('onnx', str(ctx.exception))

    def test_company_embedding_without_key_fails_closed(self):
        self._enable(embedding_api_key_encrypted='')
        with self.assertRaises(AIProviderConfigError) as ctx:
            get_embedding_service(company=self.company)
        message = str(ctx.exception)
        self.assertIn('fail-closed', message)
        self.assertNotIn(PLAIN_EMBEDDING_KEY, message)

    def test_use_system_company_row_uses_system_provider(self):
        CompanyAISettings.objects.create(
            company=self.company, embedding_use_system=True,
            embedding_provider='openai_compatible',
            embedding_model='client-embed',
            embedding_base_url=OPENAI_BASE_URL,
            embedding_api_key_encrypted=self.token,
        )
        service = get_embedding_service(company=self.company)
        self.assertIsInstance(service, CloudRuEmbedding)
        self.assertEqual(service._api_key, SYSTEM_EMBEDDING_KEY)

    def test_openai_company_without_base_url_fails_closed(self):
        self._enable(embedding_provider='openai_compatible',
                     embedding_model='client-embed',
                     embedding_base_url='')
        with self.assertRaises(AIProviderConfigError) as ctx:
            get_embedding_service(company=self.company)
        self.assertIn('base_url', str(ctx.exception))

    def test_llm_and_embedding_configs_are_resolved_for_same_company(self):
        """Обе секции компании резолвятся независимо (страховка регресса)."""
        self._enable(embedding_model='BAAI/bge-m3')
        self.assertIsInstance(
            get_llm_provider(company=self.company), GigaChatProvider,
        )
        self.assertEqual(
            resolve_llm_config(self.company).source, 'system',
        )
