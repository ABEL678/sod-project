"""Единый выбор модели компании для всех ИИ и графов (27.12.2026).

Решение владельца: модель, выбранная в настройках компании (или системная,
если компания на системных настройках), применяется ко всем ИИ-функциям и
всем запускам графов/агентов должностей; модель LLM-узла графа и
``primary_model``/``fallback_model`` должности игнорируются. Префиксное имя
``GigaChat/GigaChat-4-708B-A41`` принимается allowlist/реестром маршрутизации.
"""

from __future__ import annotations

from unittest import mock

from cryptography.fernet import Fernet
from django.conf import settings
from django.test import TestCase, override_settings

from ai_checks.adapters.llm_http import GigaChatProvider, get_llm_provider
from ai_checks.adapters.llm_openai import OpenAICompatibleProvider
from ai_checks.domain.crypto import encrypt_ai_secret
from ai_checks.domain.models import LLMCallLog, CompanyAISettings
from ai_checks.ports.llm import LLMResponse
from agent_builder.adapters.llm import call_llm
from institute.domain.agent_run_policy import apply_position_policy
from institute.domain.services.llm_routing_gate import route_for_plain_call
from storage.domain.models import Company

COMPANY_MODEL = 'GigaChat/GigaChat-4-708B-A41'
RESPONSE_MODEL = 'GigaChat-4-708B-A41B:4.0.17.11'
NODE_MODEL = 'GigaChat-2-Max'
CLOUDRU_BASE_URL = 'https://foundation-models.api.cloud.ru/v1'

SYSTEM_AI = dict(
    AI_SECRET_KEY=Fernet.generate_key().decode(),
    AI_GIGACHAT_AUTH_KEY='sys-key',
    AI_GIGACHAT_MODEL='GigaChat-2-Max',
    AI_GIGACHAT_TIMEOUT=60,
    AI_GIGACHAT_VERIFY_SSL=True,
    AI_GIGACHAT_API_BASE_URL='https://api.giga.chat/v1',
    AI_COMPANY_AI_ALLOWED_HOSTS='',
)


class _CapturingProvider:
    """Провайдер-шпион: фиксирует model, переданный в complete()."""

    name = 'openai-compatible'

    def __init__(self, model):
        self.model = model
        self.calls = []

    def complete(self, messages, *, model=None, json_mode=False):
        self.calls.append({'model': model, 'json_mode': json_mode})
        return LLMResponse(
            text='ответ', model=RESPONSE_MODEL, prompt_tokens=10,
            completion_tokens=5, latency_ms=7,
        )


@override_settings(**SYSTEM_AI)
class CompanyModelOverrideTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания-выбор-модели')
        self.other = Company.objects.create(name='Другая-компания')
        self.token = encrypt_ai_secret('sk-test-company-key')

    def _openai_company(self, company=None, model=COMPANY_MODEL):
        return CompanyAISettings.objects.create(
            company=company or self.company,
            llm_use_system=False,
            llm_provider='openai_compatible',
            llm_model=model,
            llm_base_url=CLOUDRU_BASE_URL,
            llm_api_key_encrypted=self.token,
        )

    def _gigachat_company(self, company=None, model='GigaChat-2'):
        return CompanyAISettings.objects.create(
            company=company or self.company,
            llm_use_system=False,
            llm_provider='gigachat',
            llm_model=model,
            llm_base_url='',
            llm_api_key_encrypted=self.token,
        )

    # --- фабрика и провайдер ------------------------------------------------

    def test_openai_company_prefixed_model_ignores_node_model(self):
        self._openai_company()
        provider = get_llm_provider(model=NODE_MODEL, company=self.company)
        self.assertIsInstance(provider, OpenAICompatibleProvider)
        self.assertEqual(provider.model, COMPANY_MODEL)
        self.assertEqual(provider.base_url, CLOUDRU_BASE_URL)

    def test_gigachat_company_model_wins_over_node_model(self):
        self._gigachat_company(model='GigaChat-4-708B-A41')
        provider = get_llm_provider(model=NODE_MODEL, company=self.company)
        self.assertIsInstance(provider, GigaChatProvider)
        self.assertEqual(provider.model, 'GigaChat-4-708B-A41')

    def test_gigachat_provider_complete_ignores_model_argument(self):
        provider = GigaChatProvider('key', model='Компания-Модель')
        captured = {}

        class _Resp:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return {
                    'model': 'provider-model',
                    'choices': [{'message': {'content': 'ok'}}],
                    'usage': {'prompt_tokens': 1, 'completion_tokens': 1},
                }

        class _Client:
            def __init__(self, *a, **kw):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def post(self, url, headers=None, json=None):
                captured['model'] = json['model']
                return _Resp()

        with mock.patch.object(provider, 'get_token', return_value='tok'), \
                mock.patch(
                    'ai_checks.adapters.llm_http.httpx.Client', _Client,
                ):
            response = provider.complete(
                [{'role': 'user', 'content': 'q'}], model=NODE_MODEL,
            )
        self.assertEqual(captured['model'], 'Компания-Модель')
        self.assertEqual(response.model, 'provider-model')

    # --- agent_builder рантайм (граф и агент должности) ---------------------

    def test_call_llm_ignores_node_model_and_logs_provider_response(self):
        self._openai_company()
        provider = _CapturingProvider(COMPANY_MODEL)
        result = call_llm(
            [{'role': 'user', 'content': 'q'}],
            company=self.company,
            model=NODE_MODEL,
            provider=provider,
        )
        self.assertIsNone(provider.calls[0]['model'])
        self.assertEqual(result.model, RESPONSE_MODEL)
        log = LLMCallLog.objects.get(purpose=LLMCallLog.Purpose.AGENT_BUILDER)
        self.assertEqual(log.provider, 'openai-compatible')
        self.assertEqual(log.model, RESPONSE_MODEL)
        self.assertEqual(log.company_id, self.company.pk)
        self.assertEqual(log.status, LLMCallLog.Status.OK)

    def test_position_policy_model_does_not_override_company(self):
        graph = {'nodes': [
            {'id': 'llm_1', 'type': 'llm',
             'data': {'system_prompt': 'Роль', 'model': NODE_MODEL}},
            {'id': 'llm_2', 'type': 'llm', 'data': {'system_prompt': 'Роль'}},
        ], 'settings': {}}
        policy = apply_position_policy(
            graph,
            primary_model=NODE_MODEL,
            fallback_model='GigaChat-2',
        )
        nodes = {node['id']: node for node in policy['graph']['nodes']}
        self.assertEqual(nodes['llm_1']['data']['model'], NODE_MODEL)
        self.assertNotIn('model', nodes['llm_2']['data'])
        self._openai_company()
        # Даже если рантайм передал модель узла/должности — побеждает компания.
        provider = get_llm_provider(model=NODE_MODEL, company=self.company)
        self.assertEqual(provider.model, COMPANY_MODEL)

    def test_llm_use_system_true_uses_system_model(self):
        CompanyAISettings.objects.create(
            company=self.company,
            llm_use_system=True,
            llm_provider='openai_compatible',
            llm_model=COMPANY_MODEL,
            llm_base_url=CLOUDRU_BASE_URL,
            llm_api_key_encrypted=self.token,
        )
        provider = get_llm_provider(model=NODE_MODEL, company=self.company)
        self.assertIsInstance(provider, GigaChatProvider)
        self.assertEqual(provider.model, SYSTEM_AI['AI_GIGACHAT_MODEL'])

    # --- префиксное имя: allowlist и реестр маршрутизации -------------------

    def test_prefixed_model_in_available_models_and_selected_model(self):
        codes = {code for code, _label in settings.AI_AVAILABLE_MODELS}
        self.assertIn(COMPANY_MODEL, codes)
        from ai_checks.views import _selected_model

        class _Request:
            POST = {'model': COMPANY_MODEL}

        with override_settings(AI_CHECKS_ENABLED=True):
            self.assertEqual(_selected_model(_Request()), COMPANY_MODEL)

    def test_prefixed_model_passes_routing_registry(self):
        self._openai_company()
        decision = route_for_plain_call(
            purpose='rag_answer',
            company_id=self.company.pk,
            data_class='green',
        )
        self.assertEqual(decision.model, COMPANY_MODEL)
        self.assertEqual(decision.provider, 'openai_compatible')
        # UI/модель узла не перебивает выбор компании у openai_compatible.
        decision = route_for_plain_call(
            purpose='rag_answer',
            primary_model=NODE_MODEL,
            company_id=self.company.pk,
            data_class='green',
        )
        self.assertEqual(decision.model, COMPANY_MODEL)

    # --- изоляция компаний --------------------------------------------------

    def test_company_config_isolation(self):
        self._openai_company(company=self.company, model=COMPANY_MODEL)
        self._gigachat_company(company=self.other, model='GigaChat-2')
        provider_a = get_llm_provider(model=NODE_MODEL, company=self.company)
        provider_b = get_llm_provider(model=NODE_MODEL, company=self.other)
        self.assertEqual(provider_a.model, COMPANY_MODEL)
        self.assertEqual(provider_b.model, 'GigaChat-2')
        self.assertIsInstance(provider_a, OpenAICompatibleProvider)
        self.assertIsInstance(provider_b, GigaChatProvider)
