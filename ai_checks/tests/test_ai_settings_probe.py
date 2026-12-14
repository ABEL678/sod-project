"""T8 плана v2: «Проверить подключение» — проба сохранённой конфигурации.

Покрывается (план v2 §2.9, §2.10, §3.2 T8):

- LLM + эмбеддинги OK → два статуса: ``LLM: подключение OK (провайдер,
  модель)`` и ``Эмбеддинги: подключение OK, пространство <space>, размерность
  1024``; проба шлёт ровно ``ping`` и один текст ``проверка подключения``;
- таймауты пробы ограничены конструктором: LLM ≤ 12 с и ``retries=1``,
  эмбеддинги ≤ 10 с (лимит — на попытку; подсказка страницы говорит «на
  попытку» и не обещает общий бюджет ≤ 10 с — F-2 аудита P2);
- исключение с открытым ключом (и с Fernet-токеном) в тексте → ``***`` в
  HTML и в логах (``assertLogs``); ключа нет ни в ответе, ни в логах;
- размерность 768 → явный отказ «получена размерность 768 вместо 1024 —
  модель несовместима с индексом»;
- ``AI_SECRET_KEY`` не задан → fail-closed (обе секции — ошибка, ключи и
  токены не показаны);
- ``httpx.ReadTimeout`` → статус «таймаут»;
- unsafe URL (непубличный адрес) → отказ без HTTP-запроса (``httpx.Client``
  не создаётся);
- проба не меняет запись настроек и не пишет ``LLMCallLog``; ``company_id``
  и поля формы из того же POST игнорируются — проверяется сохранённая
  конфигурация, а не черновик;
- демо/без своей секции → проба по системной конфигурации; системный
  GigaChat без ключа — заглушка, «подключение не проверялось»;
- своя сломанная конфигурация → ошибка видна на странице;
- не-admin ``action=test`` → 403; ``AI_CHECKS_ENABLED=False`` → 404; на
  странице есть кнопка «Проверить подключение» и блок результата.

Сеть не используется: адаптеры подменяются фейками (или ``httpx.Client``),
DNS-резолв ``net_guard`` — шов ``resolve_host_addresses``.
"""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from cryptography.fernet import Fernet
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

import ai_checks.adapters.embedding_onnx as embedding_onnx
import ai_checks.adapters.embedding_openai as embedding_openai
import ai_checks.adapters.llm_http as llm_http
import ai_checks.adapters.llm_openai as llm_openai
from ai_checks.domain.crypto import encrypt_ai_secret
from ai_checks.domain.models import CompanyAISettings, LLMCallLog
from storage.domain.models import Company, UserProfile

TEST_AI_SECRET_KEY = Fernet.generate_key().decode()
PUBLIC_IP = '93.184.216.34'
PRIVATE_IP = '10.0.0.5'
OPENAI_BASE_URL = 'https://api.example.com/v1'
GIGACHAT_BASE_URL = 'https://api.giga.chat/v1'
LLM_SECRET = 'sk-probe-llm-Secret123'
EMBED_SECRET = 'sk-probe-embed-Secret456'

AI_SETTINGS = dict(
    AI_CHECKS_ENABLED=True,
    AI_SECRET_KEY=TEST_AI_SECRET_KEY,
    AI_GIGACHAT_AUTH_KEY='sys-llm-key',
    AI_GIGACHAT_MODEL='GigaChat-2-Max',
    AI_GIGACHAT_TIMEOUT=60,
    AI_GIGACHAT_VERIFY_SSL=True,
    AI_GIGACHAT_API_BASE_URL=GIGACHAT_BASE_URL,
    AI_AVAILABLE_MODELS=[
        ('GigaChat-2', 'GigaChat-2 (Сбер, базовая)'),
        ('GigaChat-2-Max', 'GigaChat-2-Max (Сбер, быстрая)'),
        ('GigaChat-3-Pro', 'GigaChat-3-Pro (Сбер, мощная)'),
    ],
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

ROW_FIELDS = (
    'llm_use_system', 'llm_provider', 'llm_model', 'llm_base_url',
    'llm_api_key_encrypted', 'embedding_use_system', 'embedding_provider',
    'embedding_model', 'embedding_base_url', 'embedding_api_key_encrypted',
    'updated_by_id',
)


def _snapshot(company):
    """Снимок полей настроек компании (или None, если записи нет)."""
    row = CompanyAISettings.objects.filter(company=company).first()
    if row is None:
        return None
    return {field: getattr(row, field) for field in ROW_FIELDS}


class FakeLLMProvider:
    """Фейковый OpenAI-совместимый провайдер: пишет аргументы и вызов."""

    instances: list = []
    calls: list = []
    error: Exception | None = None
    name = 'openai-compatible'

    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        FakeLLMProvider.instances.append(self)

    def complete(self, messages, *, model=None, json_mode=False):
        FakeLLMProvider.calls.append(messages)
        if FakeLLMProvider.error is not None:
            raise FakeLLMProvider.error
        return SimpleNamespace(text='pong')


class FakeGigaChatProvider:
    """Фейковый GigaChat-провайдер (ключ передаётся позиционным аргументом)."""

    instances: list = []
    calls: list = []
    error: Exception | None = None
    name = 'gigachat'

    def __init__(self, *args, **kwargs) -> None:
        self.args = args
        self.kwargs = kwargs
        FakeGigaChatProvider.instances.append(self)

    def complete(self, messages, *, model=None, json_mode=False):
        FakeGigaChatProvider.calls.append(messages)
        if FakeGigaChatProvider.error is not None:
            raise FakeGigaChatProvider.error
        return SimpleNamespace(text='pong')


class FakeEmbeddingService:
    """Фейковый сервис эмбеддингов: аргументы конструктора и вектор."""

    instances: list = []
    calls: list = []
    error: Exception | None = None
    vector: list = [0.0] * 1024

    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        FakeEmbeddingService.instances.append(self)

    def embed_texts(self, texts):
        FakeEmbeddingService.calls.append(list(texts))
        if FakeEmbeddingService.error is not None:
            raise FakeEmbeddingService.error
        return [list(FakeEmbeddingService.vector) for _ in texts]


@override_settings(**AI_SETTINGS)
class AIProbeTestBase(TestCase):
    """Общие фикстуры: компания, администратор, DNS-заглушка, сброс фейков."""

    def setUp(self):
        self.company = Company.objects.create(name='ИИ-Проба A')
        self.other_company = Company.objects.create(name='ИИ-Проба B')
        self.admin = self._user('ai_probe_admin', 'admin', self.company)
        self.url = reverse('ai_checks:ai_settings')
        self._dns = patch(
            'ai_checks.adapters.net_guard.resolve_host_addresses',
            return_value=(PUBLIC_IP,),
        )
        self._dns.start()
        self.addCleanup(self._dns.stop)
        self._reset_fakes()

    @staticmethod
    def _reset_fakes():
        FakeLLMProvider.instances = []
        FakeLLMProvider.calls = []
        FakeLLMProvider.error = None
        FakeGigaChatProvider.instances = []
        FakeGigaChatProvider.calls = []
        FakeGigaChatProvider.error = None
        FakeEmbeddingService.instances = []
        FakeEmbeddingService.calls = []
        FakeEmbeddingService.error = None
        FakeEmbeddingService.vector = [0.0] * 1024

    def _user(self, username, role, company):
        user = User.objects.create_user(
            username=username, password='TestPass123',
        )
        UserProfile.objects.update_or_create(
            user=user, defaults={'role': role, 'company': company},
        )
        return user

    def make_row(self, **overrides):
        """Сохранённые настройки компании: оба провайдера — OpenAI-совместимые."""
        fields = {
            'company': self.company,
            'llm_use_system': False,
            'llm_provider': 'openai_compatible',
            'llm_model': 'gpt-4o-mini',
            'llm_base_url': OPENAI_BASE_URL,
            'llm_api_key_encrypted': encrypt_ai_secret(LLM_SECRET),
            'embedding_use_system': False,
            'embedding_provider': 'openai_compatible',
            'embedding_model': 'text-embedding-1024',
            'embedding_base_url': OPENAI_BASE_URL,
            'embedding_api_key_encrypted': encrypt_ai_secret(EMBED_SECRET),
        }
        fields.update(overrides)
        return CompanyAISettings.objects.create(**fields)

    @contextmanager
    def openai_fakes(self):
        """Подменить OpenAI-совместимые адаптеры фейками (сеть не нужна)."""
        with patch.object(
            llm_openai, 'OpenAICompatibleProvider', FakeLLMProvider,
        ), patch.object(
            embedding_openai, 'OpenAICompatibleEmbedding',
            FakeEmbeddingService,
        ):
            yield

    @contextmanager
    def system_fakes(self):
        """Подменить системные адаптеры (GigaChat LLM, Cloud.ru эмбеддинги)."""
        with patch.object(
            llm_http, 'GigaChatProvider', FakeGigaChatProvider,
        ), patch.object(
            embedding_onnx, 'CloudRuEmbedding', FakeEmbeddingService,
        ):
            yield

    def post_test(self, **extra):
        """POST ``action=test`` на страницу настроек (CSRF-клиент Django-теста)."""
        data = {'action': 'test'}
        data.update(extra)
        return self.client.post(self.url, data)


class AIProbeSuccessTests(AIProbeTestBase):
    """Успешная проба: два статуса, space, размерность, таймауты."""

    def test_probe_reports_llm_and_embeddings_ok(self):
        self.make_row()
        self.client.force_login(self.admin)
        with self.openai_fakes():
            response = self.post_test()
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn(
            'LLM: подключение OK (openai_compatible, gpt-4o-mini)', content,
        )
        self.assertIn(
            'Эмбеддинги: подключение OK, пространство '
            'openai-embeddings:text-embedding-1024:1024, размерность 1024',
            content,
        )
        results = response.context['probe_results']
        self.assertEqual([item['section'] for item in results], ['llm', 'embeddings'])
        self.assertEqual([item['level'] for item in results], ['ok', 'ok'])
        self.assertContains(response, 'data-role="ai-probe-results"')
        # Ровно один ping и один текст пробы.
        self.assertEqual(
            FakeLLMProvider.calls, [[{'role': 'user', 'content': 'ping'}]],
        )
        self.assertEqual(FakeEmbeddingService.calls, [['проверка подключения']])

    def test_probe_limits_timeouts_and_retries(self):
        self.make_row()
        self.client.force_login(self.admin)
        with self.openai_fakes():
            self.post_test()
        llm_kwargs = FakeLLMProvider.instances[0].kwargs
        self.assertEqual(llm_kwargs['timeout'], 12.0)
        self.assertEqual(llm_kwargs['retries'], 1)
        embed_kwargs = FakeEmbeddingService.instances[0].kwargs
        self.assertEqual(embed_kwargs['timeout'], 10.0)
        self.assertEqual(embed_kwargs['dim'], 1024)

    def test_probe_without_own_section_uses_system_config(self):
        self.client.force_login(self.admin)
        with self.system_fakes():
            response = self.post_test()
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('LLM: подключение OK (gigachat, GigaChat-2-Max)', content)
        self.assertIn(
            'Эмбеддинги: подключение OK, пространство bge-m3:1024, '
            'размерность 1024',
            content,
        )
        self.assertEqual(FakeGigaChatProvider.instances[0].kwargs['timeout'], 12.0)
        self.assertEqual(FakeGigaChatProvider.instances[0].kwargs['retries'], 1)
        self.assertEqual(
            FakeEmbeddingService.instances[0].kwargs['timeout'], 10.0,
        )

    @override_settings(AI_GIGACHAT_AUTH_KEY='')
    def test_system_llm_without_key_reports_stub_not_ok(self):
        self.client.force_login(self.admin)
        with self.system_fakes():
            response = self.post_test()
        self.assertEqual(response.status_code, 200)
        llm = response.context['probe_results'][0]
        self.assertEqual(llm['level'], 'info')
        self.assertIn('заглушка', llm['text'])
        self.assertIn('подключение не проверялось', llm['text'])
        self.assertNotIn('LLM: подключение OK', response.content.decode())
        self.assertEqual(FakeGigaChatProvider.calls, [])


class AIProbeErrorTests(AIProbeTestBase):
    """Ошибки: санитизация, размерность, fail-closed, таймаут, unsafe URL."""

    def test_exception_with_keys_is_masked_in_html(self):
        row = self.make_row()
        self.client.force_login(self.admin)
        FakeLLMProvider.error = RuntimeError(
            f'upstream rejected key {LLM_SECRET} for model gpt-4o-mini',
        )
        FakeEmbeddingService.error = RuntimeError(
            f'token {EMBED_SECRET} and {row.embedding_api_key_encrypted} '
            'rejected',
        )
        with self.openai_fakes():
            response = self.post_test()
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('LLM: ошибка — ', content)
        self.assertIn('upstream rejected key *** for model', content)
        self.assertIn('token *** and *** rejected', content)
        self.assertNotIn(LLM_SECRET, content)
        self.assertNotIn(EMBED_SECRET, content)
        self.assertNotIn(row.llm_api_key_encrypted, content)
        self.assertNotIn(row.embedding_api_key_encrypted, content)
        levels = [item['level'] for item in response.context['probe_results']]
        self.assertEqual(levels, ['error', 'error'])

    def test_exception_with_keys_is_masked_in_logs(self):
        row = self.make_row()
        self.client.force_login(self.admin)
        FakeLLMProvider.error = RuntimeError(
            f'bad key {LLM_SECRET} / {row.llm_api_key_encrypted}',
        )
        FakeEmbeddingService.error = RuntimeError(f'bad key {EMBED_SECRET}')
        with self.openai_fakes():
            with self.assertLogs(
                'ai_checks.views_ai_settings', level='WARNING',
            ) as captured:
                self.post_test()
        output = '\n'.join(captured.output)
        self.assertNotIn(LLM_SECRET, output)
        self.assertNotIn(EMBED_SECRET, output)
        self.assertNotIn(row.llm_api_key_encrypted, output)
        self.assertIn('***', output)
        self.assertIn('Проба ИИ компании (LLM) не удалась', output)

    def test_dimension_mismatch_is_explicit_refusal(self):
        self.make_row()
        self.client.force_login(self.admin)
        FakeEmbeddingService.vector = [0.0] * 768
        with self.openai_fakes():
            response = self.post_test()
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn(
            'получена размерность 768 вместо 1024 — модель несовместима '
            'с индексом',
            content,
        )
        results = response.context['probe_results']
        self.assertEqual(results[0]['level'], 'ok')
        self.assertEqual(results[1]['level'], 'error')

    def test_missing_ai_secret_key_is_fail_closed(self):
        row = self.make_row()
        self.client.force_login(self.admin)
        with override_settings(AI_SECRET_KEY=''):
            response = self.post_test()
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        results = response.context['probe_results']
        self.assertEqual([item['level'] for item in results], ['error', 'error'])
        self.assertIn('AI_SECRET_KEY', results[0]['text'])
        self.assertIn('AI_SECRET_KEY', results[1]['text'])
        self.assertIn('не расшифрован', results[0]['text'])
        self.assertNotIn(LLM_SECRET, content)
        self.assertNotIn(EMBED_SECRET, content)
        self.assertNotIn(row.llm_api_key_encrypted, content)
        self.assertNotIn(row.embedding_api_key_encrypted, content)

    def test_read_timeout_reports_timeout_status(self):
        self.make_row()
        self.client.force_login(self.admin)
        FakeLLMProvider.error = httpx.ReadTimeout('timed out')
        FakeEmbeddingService.error = httpx.ReadTimeout('timed out')
        with self.openai_fakes():
            response = self.post_test()
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('LLM: ошибка — таймаут', content)
        self.assertIn('Эмбеддинги: ошибка — таймаут', content)
        self.assertEqual(
            [item['level'] for item in response.context['probe_results']],
            ['error', 'error'],
        )

    def test_unsafe_url_refused_without_http_request(self):
        self.make_row()
        self.client.force_login(self.admin)
        with patch(
            'ai_checks.adapters.net_guard.resolve_host_addresses',
            return_value=(PRIVATE_IP,),
        ), patch('httpx.Client') as http_client:
            response = self.post_test()
        http_client.assert_not_called()
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('LLM: ошибка', content)
        self.assertIn('непубличный адрес', content)
        self.assertIn('Эмбеддинги: ошибка', content)
        self.assertEqual(
            [item['level'] for item in response.context['probe_results']],
            ['error', 'error'],
        )

    def test_broken_company_config_error_is_visible(self):
        # Своя секция без обязательного base_url (сохранено в обход формы).
        self.make_row(llm_base_url='', embedding_use_system=True)
        self.client.force_login(self.admin)
        with self.system_fakes():
            response = self.post_test()
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('LLM: ошибка — Для провайдера openai_compatible', content)
        self.assertIn('базовый URL LLM', content)
        self.assertIn('Эмбеддинги: подключение OK', content)


class AIProbeSideEffectTests(AIProbeTestBase):
    """Проба не пишет: настройки, LLMCallLog, чужие компании не затронуты."""

    def test_probe_does_not_change_settings_or_write_call_log(self):
        row = self.make_row()
        before = _snapshot(self.company)
        calls_before = LLMCallLog.objects.count()
        self.client.force_login(self.admin)
        with self.openai_fakes():
            response = self.post_test(
                llm_use_system='',
                llm_provider='gigachat',
                llm_model='GigaChat-3-Pro',
                llm_api_key='sk-draft-ignored',
                embedding_clear_key='on',
                company_id=self.other_company.pk,
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(_snapshot(self.company), before)
        self.assertIsNone(_snapshot(self.other_company))
        self.assertEqual(LLMCallLog.objects.count(), calls_before)
        # Проба шла по сохранённой (openai_compatible), а не по черновику POST.
        content = response.content.decode()
        self.assertIn('gpt-4o-mini', content)
        self.assertNotIn('sk-draft-ignored', content)
        self.assertEqual(row.updated_by_id, None)


class AIProbeAccessTests(AIProbeTestBase):
    """Права и гейт для действия пробы — как у страницы формы."""

    def test_non_admin_probe_forbidden(self):
        self.make_row()
        gip = self._user('ai_probe_gip', 'gip', self.company)
        self.client.force_login(gip)
        with self.openai_fakes():
            response = self.post_test()
        self.assertEqual(response.status_code, 403)
        self.assertEqual(FakeLLMProvider.calls, [])
        self.assertEqual(FakeEmbeddingService.calls, [])

    def test_anonymous_probe_redirected_to_login(self):
        self.make_row()
        response = self.post_test()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith('/login/'))

    @override_settings(AI_CHECKS_ENABLED=False)
    def test_probe_unavailable_when_ai_disabled(self):
        self.make_row()
        self.client.force_login(self.admin)
        response = self.post_test()
        self.assertEqual(response.status_code, 404)

    def test_page_has_probe_button_and_no_results_before_probe(self):
        self.make_row()
        self.client.force_login(self.admin)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('Проверить подключение', content)
        self.assertIn('name="action" value="test"', content)
        self.assertIn('data-role="ai-probe-button"', content)
        self.assertNotIn('data-role="ai-probe-results"', content)

    def test_page_probe_hint_limits_timeout_per_attempt(self):
        """F-2 аудита P2: подсказка о таймауте пробы — «на попытку».

        Таймаут ограничен на попытку; внутренние ретраи адаптеров не
        отключаются, поэтому подсказка не обещает общий бюджет ≤ 10 с.
        """
        self.make_row()
        self.client.force_login(self.admin)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('Таймаут ограничен на попытку:', content)
        self.assertIn('≤ 12 с (LLM) и ≤ 10 с (эмбеддинги)', content)
        self.assertIn('внутренние ретраи адаптеров', content)
        self.assertIn('суммарное время', content)
        self.assertNotIn('один текст с таймаутом до 10 с', content)
