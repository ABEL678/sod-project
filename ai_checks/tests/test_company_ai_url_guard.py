"""Правки по аудиту P1: SSRF-guard company base_url (M-1) и m-1/m-2/m-3.

Отдельный модуль (i-4: ``test_ai_settings_resolver.py`` уже 793 строки).
Покрывается:

- M-1: company-``base_url`` всех провайдеров (GigaChat LLM, GigaChat
  эмбеддинги, Cloud.ru эмбеддинги) проходят ``net_guard`` — синтаксис и
  allowlist при создании адаптера, DNS/публичность перед каждым
  HTTP-вызовом; системные URL из settings не валидируются; ``save_company_ai_settings``
  не даёт сохранить недопустимый URL; админка не редактирует base_url;
- m-1: максимальная длина ``embedding_space`` (модель 100 символов) влезает
  в ``CharField(160)`` и сохраняется в БД;
- m-2: ``socket.herror``/``socket.timeout``/прочие ``OSError`` в DNS-резолве
  переводятся в ``UnsafeURL`` с безопасным текстом;
- m-3: таймаут/``verify_ssl`` компании-LLM (в т.ч. ``openai_compatible``)
  берутся из общих настроек GigaChat — зафиксировано тестом.

Сеть не используется: DNS-резолв подменяется ``resolve_host_addresses``,
``httpx.post``/``httpx.Client`` — фейками.
"""

from __future__ import annotations

import importlib
import socket
from unittest.mock import MagicMock, patch

import httpx
from cryptography.fernet import Fernet
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

import ai_checks.admin  # noqa: F401 — регистрация ModelAdmin для теста админки
from ai_checks.adapters import net_guard
from ai_checks.adapters.embedding_factory import get_embedding_service
from ai_checks.adapters.embedding_gigachat import GigaChatEmbedding
from ai_checks.adapters.embedding_onnx import CloudRuEmbedding
from ai_checks.adapters.llm_http import GigaChatProvider, get_llm_provider
from ai_checks.adapters.net_guard import (
    UnsafeURL,
    ensure_url_allowed,
    validate_base_url,
)
from ai_checks.domain.ai_settings import (
    AIProviderConfigError,
    embedding_space,
    resolve_llm_config,
    save_company_ai_settings,
)
from ai_checks.domain.crypto import encrypt_ai_secret
from ai_checks.domain.models import (
    CompanyAISettings,
    InternalChunk,
    InternalDocument,
    ProjectDocumentChunk,
)
from storage.domain.models import Company

TEST_AI_SECRET_KEY = Fernet.generate_key().decode()
PUBLIC_IP = '93.184.216.34'
PRIVATE_IP = '10.0.0.5'
OPENAI_BASE_URL = 'https://api.example.com/v1'

SYSTEM_AI = dict(
    AI_SECRET_KEY=TEST_AI_SECRET_KEY,
    AI_GIGACHAT_AUTH_KEY='sys-llm-key',
    AI_GIGACHAT_MODEL='GigaChat-2-Max',
    AI_GIGACHAT_TIMEOUT=60,
    AI_GIGACHAT_VERIFY_SSL=True,
    AI_GIGACHAT_API_BASE_URL='https://api.giga.chat/v1',
    AI_EMBEDDING_PROVIDER='cloudru',
    AI_EMBEDDING_API_KEY='sys-embed-key',
    AI_EMBEDDING_API_BASE_URL='https://foundation-models.api.cloud.ru',
    AI_EMBEDDING_VERIFY_SSL=True,
    AI_EMBEDDING_DIM=1024,
    AI_EMBEDDING_BATCH_SIZE=8,
    AI_EMBEDDING_TIMEOUT=60,
    AI_EMBEDDING_MODEL='',
    AI_COMPANY_AI_ALLOWED_HOSTS='',
)

BAD_SYNTAX_URLS = (
    'http://api.example.com/v1',
    'https://user:pass@api.example.com/v1',
    'https://api.example.com/v1?token=abc',
    'https://api.example.com/v1#frag',
    'https://api.example.com/v1/chat/completions',
    'https://api.example.com/v1/embeddings',
)


class FakeResponse:
    """Минимальный ответ httpx для фейковых клиентов."""

    def __init__(self, data, status_code: int = 200) -> None:
        self._data = data
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request('POST', OPENAI_BASE_URL)
            raise httpx.HTTPStatusError(
                f'HTTP {self.status_code}',
                request=request,
                response=httpx.Response(self.status_code, request=request),
            )

    def json(self):
        return self._data


def _token_response():
    return FakeResponse({'access_token': 'test-access-token'})


class FakeChatClient:
    """Фейковый httpx.Client: пишет вызовы /chat/completions."""

    posts: list[dict] = []
    fail_times = 0

    def __init__(self, *args, **kwargs) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def post(self, url, headers=None, json=None, data=None):
        if FakeChatClient.fail_times > 0:
            FakeChatClient.fail_times -= 1
            raise httpx.ConnectError('фейковый сбой соединения')
        FakeChatClient.posts.append({'url': url, 'headers': headers or {}})
        return FakeResponse({
            'choices': [{'message': {'content': 'Ответ провайдера'}}],
            'model': (json or {}).get('model', 'provider-model'),
            'usage': {'prompt_tokens': 1, 'completion_tokens': 1},
        })


class FakeEmbedClient:
    """Фейковый httpx.Client: пишет вызовы /embeddings."""

    posts: list[dict] = []
    vector: list[float] = [0.1, 0.2]
    fail_times = 0

    def __init__(self, *args, **kwargs) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def post(self, url, headers=None, json=None):
        if FakeEmbedClient.fail_times > 0:
            FakeEmbedClient.fail_times -= 1
            raise httpx.ConnectError('фейковый сбой соединения')
        FakeEmbedClient.posts.append({'url': url, 'headers': headers or {}})
        texts = (json or {}).get('input', [])
        return FakeResponse({
            'data': [
                {'index': index, 'embedding': list(FakeEmbedClient.vector)}
                for index in range(len(texts))
            ],
        })


class PublicDnsMixin:
    """DNS-резолв всегда публичный (сеть не используется)."""

    def setUp(self):
        super().setUp()
        dns = patch.object(
            net_guard, 'resolve_host_addresses',
            return_value=(PUBLIC_IP,),
        )
        dns.start()
        self.addCleanup(dns.stop)


# --- m-2: ошибки DNS-резолва ------------------------------------------------


class NetGuardDnsErrorTests(SimpleTestCase):
    """m-2: любой OSError резолва — UnsafeURL с безопасным текстом."""

    def _validate_with_error(self, error):
        with patch.object(net_guard, 'resolve_host_addresses',
                          side_effect=error):
            with self.assertRaises(UnsafeURL) as ctx:
                validate_base_url('https://api.example.com/v1')
        return str(ctx.exception)

    def test_herror_timeout_and_oserror_become_unsafe_url(self):
        cases = (
            ('herror', socket.herror('детали-резолва-секрет')),
            ('timeout', socket.timeout('детали-резолва-секрет')),
            ('oserror', OSError('детали-резолва-секрет')),
        )
        for name, error in cases:
            with self.subTest(case=name):
                message = self._validate_with_error(error)
                self.assertIn('не разрешается в DNS', message)
                self.assertNotIn('детали-резолва-секрет', message)

    def test_ensure_url_allowed_also_wraps_oserror(self):
        with patch.object(net_guard, 'resolve_host_addresses',
                          side_effect=socket.timeout('t')):
            with self.assertRaises(UnsafeURL):
                ensure_url_allowed('https://api.example.com/v1')


# --- M-1: company base_url через net_guard ---------------------------------


@override_settings(**SYSTEM_AI)
class CompanyBaseUrlGuardTests(PublicDnsMixin, TestCase):
    """M-1: все провайдеры компании с своим URL проходят net_guard."""

    def setUp(self):
        super().setUp()
        self.company = Company.objects.create(name='ИИ-guard компания')
        self.llm_token = encrypt_ai_secret('sk-company-llm-key')
        self.embedding_token = encrypt_ai_secret('sk-company-emb-key')

    def _llm_gigachat(self, base_url):
        return CompanyAISettings.objects.create(
            company=self.company,
            llm_use_system=False,
            llm_provider='gigachat',
            llm_base_url=base_url,
            llm_api_key_encrypted=self.llm_token,
        )

    def _embedding(self, provider, base_url):
        fields = dict(
            company=self.company,
            embedding_use_system=False,
            embedding_provider=provider,
            embedding_base_url=base_url,
            embedding_api_key_encrypted=self.embedding_token,
        )
        if provider == 'gigachat':
            fields['embedding_api_key_encrypted'] = ''
            fields['llm_api_key_encrypted'] = self.llm_token
        return CompanyAISettings.objects.create(**fields)

    def test_gigachat_llm_bad_base_url_is_rejected_at_construction(self):
        for url in BAD_SYNTAX_URLS:
            with self.subTest(url=url):
                CompanyAISettings.objects.all().delete()
                self._llm_gigachat(url)
                with self.assertRaises(UnsafeURL):
                    get_llm_provider(company=self.company)

    def test_cloudru_embedding_bad_base_url_is_rejected_at_construction(self):
        for url in BAD_SYNTAX_URLS:
            with self.subTest(url=url):
                CompanyAISettings.objects.all().delete()
                self._embedding('cloudru', url)
                with self.assertRaises(UnsafeURL):
                    get_embedding_service(company=self.company)

    def test_gigachat_embedding_bad_base_url_is_rejected_at_construction(self):
        for url in BAD_SYNTAX_URLS:
            with self.subTest(url=url):
                CompanyAISettings.objects.all().delete()
                self._embedding('gigachat', url)
                with self.assertRaises(UnsafeURL):
                    get_embedding_service(company=self.company)

    def test_system_urls_are_not_validated(self):
        """Системные URL из settings не проходят guard (совместимость/dev)."""
        with override_settings(
            AI_GIGACHAT_API_BASE_URL='http://localhost:1234/v1',
            AI_EMBEDDING_API_BASE_URL='http://localhost:1234',
        ):
            provider = get_llm_provider()
            self.assertIsInstance(provider, GigaChatProvider)
            self.assertEqual(
                provider.api_base_url, 'http://localhost:1234/v1',
            )
            service = get_embedding_service()
            self.assertIsInstance(service, CloudRuEmbedding)
            self.assertEqual(service._base_url, 'http://localhost:1234')

    def test_company_gigachat_llm_public_url_is_called(self):
        self._llm_gigachat(OPENAI_BASE_URL)
        FakeChatClient.posts = []
        FakeChatClient.fail_times = 0
        provider = get_llm_provider(company=self.company)
        self.assertEqual(provider.api_base_url, OPENAI_BASE_URL)
        with patch.object(httpx, 'post', return_value=_token_response()) as post, \
                patch.object(httpx, 'Client', FakeChatClient):
            result = provider.complete([{'role': 'user', 'content': 'Привет'}])
        self.assertEqual(result.text, 'Ответ провайдера')
        self.assertTrue(post.called)
        self.assertEqual(
            FakeChatClient.posts[0]['url'],
            f'{OPENAI_BASE_URL}/chat/completions',
        )

    def test_company_cloudru_embedding_public_url_is_called(self):
        self._embedding('cloudru', 'https://api.example.com')
        FakeEmbedClient.posts = []
        FakeEmbedClient.vector = [0.1] * 1024
        FakeEmbedClient.fail_times = 0
        service = get_embedding_service(company=self.company)
        self.assertEqual(service._base_url, 'https://api.example.com')
        with patch.object(httpx, 'Client', FakeEmbedClient):
            vectors = service.embed_texts(['текст'])
        self.assertEqual(len(vectors), 1)
        self.assertEqual(
            FakeEmbedClient.posts[0]['url'],
            'https://api.example.com/v1/embeddings',
        )

    def test_company_gigachat_embedding_public_url_is_called(self):
        self._embedding('gigachat', OPENAI_BASE_URL)
        FakeEmbedClient.posts = []
        FakeEmbedClient.vector = [0.1] * 1024
        FakeEmbedClient.fail_times = 0
        service = get_embedding_service(company=self.company)
        self.assertEqual(service.api_base_url, OPENAI_BASE_URL)
        with patch.object(httpx, 'post', return_value=_token_response()), \
                patch.object(httpx, 'Client', FakeEmbedClient):
            vectors = service.embed_texts(['текст'])
        self.assertEqual(len(vectors), 1)
        self.assertEqual(
            FakeEmbedClient.posts[0]['url'],
            f'{OPENAI_BASE_URL}/embeddings',
        )

    def test_private_address_blocks_call_before_any_http(self):
        """DNS-проверка перед вызовом: ни одного HTTP-запроса не уходит."""
        self._llm_gigachat(OPENAI_BASE_URL)
        provider = get_llm_provider(company=self.company)
        self.company = Company.objects.create(name='ИИ-guard облако')
        self._embedding('cloudru', 'https://api.example.com')
        cloudru = get_embedding_service(company=self.company)
        with patch.object(net_guard, 'resolve_host_addresses',
                          return_value=(PRIVATE_IP,)), \
                patch.object(httpx, 'post') as post_mock, \
                patch.object(httpx, 'Client') as client_mock:
            with self.assertRaises(UnsafeURL):
                provider.complete([{'role': 'user', 'content': 'a'}])
            self.assertFalse(post_mock.called)
            self.assertFalse(client_mock.called)
            with self.assertRaises(UnsafeURL):
                cloudru.embed_texts(['a'])
            self.assertFalse(client_mock.called)

    def test_gigachat_embedding_private_address_blocks_call(self):
        self._embedding('gigachat', OPENAI_BASE_URL)
        service = get_embedding_service(company=self.company)
        with patch.object(net_guard, 'resolve_host_addresses',
                          return_value=(PRIVATE_IP,)), \
                patch.object(httpx, 'post') as post_mock, \
                patch.object(httpx, 'Client') as client_mock:
            with self.assertRaises(UnsafeURL):
                service.embed_texts(['a'])
            self.assertFalse(post_mock.called)
            self.assertFalse(client_mock.called)


class CallTimeGuardTests(PublicDnsMixin, SimpleTestCase):
    """M-1: проверка выполняется заново перед каждой попыткой HTTP-вызова."""

    def test_gigachat_llm_rechecks_on_retry(self):
        provider = GigaChatProvider(
            'auth-key', api_base_url=OPENAI_BASE_URL,
            base_url_from_company=True, retries=3, timeout=1.0,
        )
        FakeChatClient.posts = []
        FakeChatClient.fail_times = 1
        dns = patch.object(
            net_guard, 'resolve_host_addresses',
            side_effect=[(PUBLIC_IP,), (PRIVATE_IP,)],
        )
        with dns as resolve, \
                patch.object(httpx, 'post', return_value=_token_response()), \
                patch.object(httpx, 'Client', FakeChatClient), \
                patch('time.sleep'):
            with self.assertRaises(UnsafeURL):
                provider.complete([{'role': 'user', 'content': 'a'}])
        self.assertEqual(resolve.call_count, 2)
        self.assertEqual(FakeChatClient.posts, [])

    def test_cloudru_embedding_rechecks_on_retry(self):
        service = CloudRuEmbedding(
            api_key='k', base_url='https://api.example.com', dim=2,
            base_url_from_company=True,
        )
        FakeEmbedClient.posts = []
        FakeEmbedClient.vector = [0.1, 0.2]
        FakeEmbedClient.fail_times = 1
        dns = patch.object(
            net_guard, 'resolve_host_addresses',
            side_effect=[(PUBLIC_IP,), (PRIVATE_IP,)],
        )
        with dns as resolve, \
                patch.object(httpx, 'Client', FakeEmbedClient), \
                patch('time.sleep'):
            with self.assertRaises(UnsafeURL):
                service.embed_texts(['a'])
        self.assertEqual(resolve.call_count, 2)
        self.assertEqual(FakeEmbedClient.posts, [])

    def test_direct_adapters_without_company_flag_are_not_guarded(self):
        """Совместимость: без флага компании адаптеры ведут себя как раньше."""
        service = CloudRuEmbedding(
            api_key='k', base_url='http://localhost:1234', dim=2,
        )
        self.assertEqual(service._base_url, 'http://localhost:1234')
        provider = GigaChatProvider(
            'auth-key', api_base_url='http://localhost:1234/v1',
        )
        self.assertEqual(provider.api_base_url, 'http://localhost:1234/v1')


# --- M-1: сохранение и админка не пропускают недопустимый URL --------------


@override_settings(**SYSTEM_AI)
class SaveUrlValidationTests(TestCase):
    """M-1/i-3: save_company_ai_settings проверяет URL до записи."""

    def setUp(self):
        self.company = Company.objects.create(name='ИИ-guard сохранение')

    def _save_llm(self, base_url):
        return save_company_ai_settings(
            self.company,
            data={
                'llm_use_system': False, 'llm_provider': 'gigachat',
                'llm_base_url': base_url, 'llm_api_key': 'sk-company-key',
            },
            actor=None,
        )

    def _save_embedding(self, base_url):
        return save_company_ai_settings(
            self.company,
            data={
                'embedding_use_system': False,
                'embedding_provider': 'cloudru',
                'embedding_base_url': base_url,
                'embedding_api_key': 'sk-company-emb',
            },
            actor=None,
        )

    def test_invalid_llm_base_url_is_rejected_before_write(self):
        for url in BAD_SYNTAX_URLS:
            with self.subTest(url=url):
                CompanyAISettings.objects.all().delete()
                with self.assertRaises(AIProviderConfigError) as ctx:
                    self._save_llm(url)
                self.assertIn('URL', str(ctx.exception))
                self.assertFalse(
                    CompanyAISettings.objects.filter(
                        company=self.company,
                    ).exists(),
                )

    def test_invalid_embedding_base_url_is_rejected_before_write(self):
        for url in BAD_SYNTAX_URLS:
            with self.subTest(url=url):
                CompanyAISettings.objects.all().delete()
                with self.assertRaises(AIProviderConfigError):
                    self._save_embedding(url)
                self.assertFalse(
                    CompanyAISettings.objects.filter(
                        company=self.company,
                    ).exists(),
                )

    def test_allowlist_is_applied_while_saving(self):
        with override_settings(
            AI_COMPANY_AI_ALLOWED_HOSTS='allowed.example.com',
        ):
            with self.assertRaises(AIProviderConfigError):
                self._save_llm('https://other.example.com/v1')
            row = self._save_llm('https://allowed.example.com/v1/')
        row.refresh_from_db()
        self.assertEqual(row.llm_base_url, 'https://allowed.example.com/v1')


# Модели, которые ai_checks/admin.py регистрирует при AI_CHECKS_ENABLED=True.
# Нужны для детерминированной очистки/восстановления admin.site._registry.
_AI_CHECKS_ADMIN_MODELS = (InternalDocument, InternalChunk, CompanyAISettings)


def _reset_ai_checks_admin_registry():
    """Снять регистрацию моделей ai_checks, чтобы reload был идемпотентен."""
    for model in _AI_CHECKS_ADMIN_MODELS:
        if admin.site.is_registered(model):
            admin.site.unregister(model)


class AdminBaseUrlReadOnlyTests(SimpleTestCase):
    """M-1: админка не даёт редактировать base_url (ввод — через T7).

    Регистрация ModelAdmin в ``ai_checks/admin.py`` условна: она выполняется
    только при ``AI_CHECKS_ENABLED=True`` (гейт — часть продукта, не теста).
    В CI флаг False, поэтому без принудительного включения тест падал бы
    ``KeyError`` на ``admin.site._registry[CompanyAISettings]``. Тест
    герметичен: под ``override_settings(AI_CHECKS_ENABLED=True)``
    перезагружает модуль админки, проверяет readonly/exclude и в ``finally``
    возвращает реестр ``admin.site`` к исходному состоянию (при обоих
    значениях флага окружения).
    """

    def test_admin_base_url_fields_are_readonly(self):
        _reset_ai_checks_admin_registry()
        try:
            with override_settings(AI_CHECKS_ENABLED=True):
                importlib.reload(ai_checks.admin)
                model_admin = admin.site._registry[CompanyAISettings]
                readonly = model_admin.get_readonly_fields(
                    request=None, obj=None,
                )
                self.assertIn('llm_base_url', readonly)
                self.assertIn('embedding_base_url', readonly)
                self.assertIn('llm_api_key_encrypted', model_admin.exclude)
        finally:
            _reset_ai_checks_admin_registry()
            # Восстановление по фактическому флагу окружения: при True —
            # регистрация возвращается, при False — остаётся снятой.
            importlib.reload(ai_checks.admin)


# --- m-1: максимальная длина embedding_space --------------------------------


class EmbeddingSpaceMaxLengthTests(SimpleTestCase):
    """m-1: пространство при модели в 100 символов влезает в поле 160."""

    def test_max_model_space_fits_charfield(self):
        max_model = 'm' * 100
        spaces = (
            embedding_space('gigachat', max_model, 1024),
            embedding_space('openai_compatible', max_model, 1024),
            embedding_space('custom', max_model, 1024),
        )
        lengths = [len(space) for space in spaces]
        for field_model in (InternalChunk, ProjectDocumentChunk):
            max_length = field_model._meta.get_field(
                'embedding_space',
            ).max_length
            self.assertEqual(max_length, 160)
            self.assertLessEqual(max(lengths), max_length)
        self.assertEqual(lengths[0], 125)
        self.assertEqual(lengths[1], 123)


class EmbeddingSpaceDatabaseTests(TestCase):
    """m-1: строка максимальной длины реально сохраняется в БД."""

    def test_longest_space_is_persisted(self):
        User = get_user_model()
        from storage.domain.models import (
            Company as StorageCompany,
            Document,
            DocumentVersion,
            Project,
            Section,
        )

        user = User.objects.create_user(
            username='space_len_user', password='x',
        )
        company = StorageCompany.objects.create(name='ИИ-длина пространства')
        project = Project.objects.create(
            company=company, code='SP-LEN-1', name='Проект длины',
            status='active', created_by=user,
        )
        section = Section.objects.create(
            project=project, code='АР', name='Архитектура', order=1,
        )
        document = Document.objects.create(
            project=project, section=section, code='SP-LEN-SRC',
            name='Источник', doc_type='report', status='draft',
            created_by=user,
        )
        version = DocumentVersion.objects.create(
            document=document, version_number=1,
            file='documents/test/space_len.pdf', file_size=10,
            uploaded_by=user, reason_text='Тестовая причина (фикстура)',
        )
        space = embedding_space('gigachat', 'm' * 100, 1024)
        vector = [0.0] * 1024
        vector[0] = 1.0
        chunk = ProjectDocumentChunk.objects.create(
            document=document, version=version, section=section, seq=0,
            text='чанк максимального пространства', embedding=vector,
            embedding_space=space,
        )
        chunk.refresh_from_db()
        self.assertEqual(chunk.embedding_space, space)
        self.assertEqual(len(chunk.embedding_space), 125)


# --- m-3: общие таймауты/verify_ssl у компании ------------------------------


@override_settings(**SYSTEM_AI)
class SharedLlmTimeoutPolicyTests(TestCase):
    """m-3: openai_compatible-LLM компании использует общие AI_GIGACHAT_*."""

    def setUp(self):
        self.company = Company.objects.create(name='ИИ-guard таймауты')
        CompanyAISettings.objects.create(
            company=self.company,
            llm_use_system=False,
            llm_provider='openai_compatible',
            llm_model='client-llm',
            llm_base_url=OPENAI_BASE_URL,
            llm_api_key_encrypted=encrypt_ai_secret('sk-company-llm'),
        )

    def test_openai_company_uses_shared_gigachat_timeout_and_verify_ssl(self):
        with override_settings(
            AI_GIGACHAT_TIMEOUT=5, AI_GIGACHAT_VERIFY_SSL=False,
        ):
            cfg = resolve_llm_config(company=self.company)
            self.assertEqual(cfg.timeout, 5.0)
            self.assertIs(cfg.verify_ssl, False)
            provider = get_llm_provider(company=self.company)
            self.assertEqual(provider.timeout, 5.0)
            self.assertIs(provider.verify_ssl, False)

    def test_default_timeout_is_clamped_to_sync_budget(self):
        cfg = resolve_llm_config(company=self.company)
        self.assertEqual(cfg.timeout, 60.0)
        self.assertIs(cfg.verify_ssl, True)
        provider = get_llm_provider(company=self.company)
        self.assertEqual(provider.timeout, 12.0)
        self.assertIs(provider.verify_ssl, True)
