"""Шаг 4.4: LLM-адаптер рантайма — fake-провайдер, StubLLMProvider, журнал."""

from unittest import mock

from django.test import TestCase

from ai_checks.adapters.llm_http import StubLLMProvider
from ai_checks.domain.ai_settings import AIProviderConfigError
from ai_checks.domain.crypto import AISecretKeyError
from ai_checks.domain.models import LLMCallLog
from ai_checks.ports.llm import LLMResponse

from agent_builder.adapters.llm import (
    AIConfigError,
    LLMProviderError,
    call_llm,
)
from storage.domain.models import Company

PROMPT_SECRET = 'уникальный-промпт-секрет-91f3'
ANSWER_SECRET = 'уникальный-ответ-секрет-77aa'


class _FakeProvider:
    """Fake LLMProvider: запоминает вызовы и отдаёт заданный ответ/ошибку."""

    name = 'fake'

    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def complete(self, messages, *, model=None, json_mode=False):
        self.calls.append({
            'messages': messages, 'model': model, 'json_mode': json_mode,
        })
        if self.error is not None:
            raise self.error
        return self.response


def _assert_no_texts_in_log(test, log):
    """Тексты промпта/ответа не встречаются ни в одном текстовом поле записи."""
    for field in LLMCallLog._meta.fields:
        value = getattr(log, field.name)
        test.assertNotIn(PROMPT_SECRET, str(value), field.name)
        test.assertNotIn(ANSWER_SECRET, str(value), field.name)


class LLMAdapterSuccessTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания LLM')

    def _response(self):
        return LLMResponse(
            text=ANSWER_SECRET,
            model='fake-model-1',
            prompt_tokens=12,
            completion_tokens=34,
            latency_ms=56,
        )

    def test_success_fields_and_call_arguments(self):
        fake = _FakeProvider(response=self._response())
        messages = [{'role': 'user', 'content': PROMPT_SECRET}]
        result = call_llm(
            messages,
            company=self.company,
            model='GigaChat-2-Max',
            json_mode=True,
            provider=fake,
        )
        self.assertEqual(result.text, ANSWER_SECRET)
        self.assertEqual(result.model, 'fake-model-1')
        self.assertEqual(result.prompt_tokens, 12)
        self.assertEqual(result.completion_tokens, 34)
        self.assertEqual(result.latency_ms, 56)
        # Провайдер получил сообщения и json_mode; модель узла не передаётся —
        # действует единый выбор компании/системы (provider.model).
        self.assertEqual(len(fake.calls), 1)
        call = fake.calls[0]
        self.assertEqual(call['messages'], messages)
        self.assertIsNone(call['model'])
        self.assertIs(call['json_mode'], True)

    def test_json_mode_false_by_default(self):
        fake = _FakeProvider(response=self._response())
        call_llm([{'role': 'user', 'content': 'привет'}], provider=fake)
        self.assertIs(fake.calls[0]['json_mode'], False)
        self.assertIsNone(fake.calls[0]['model'])

    def test_log_written_with_purpose_and_no_texts(self):
        fake = _FakeProvider(response=self._response())
        result = call_llm(
            [{'role': 'user', 'content': PROMPT_SECRET}],
            company=self.company,
            model='GigaChat-2-Max',
            provider=fake,
        )
        log = LLMCallLog.objects.get(purpose=LLMCallLog.Purpose.AGENT_BUILDER)
        self.assertEqual(log.provider, 'fake')
        self.assertEqual(log.model, 'fake-model-1')
        self.assertEqual(log.prompt_tokens, 12)
        self.assertEqual(log.completion_tokens, 34)
        self.assertEqual(log.latency_ms, 56)
        self.assertEqual(log.status, LLMCallLog.Status.OK)
        self.assertEqual(log.company_id, self.company.pk)
        self.assertEqual(log.purpose, 'agent_builder')
        self.assertEqual(result.cost_estimate, log.cost_est)
        self.assertEqual(result.cost_status, log.cost_status)
        _assert_no_texts_in_log(self, log)

    def test_factory_called_with_normalized_model_and_company(self):
        fake = _FakeProvider(response=self._response())
        with mock.patch(
            'agent_builder.adapters.llm.get_llm_provider',
            return_value=fake,
        ) as factory:
            for model_value in ('', '   ', None):
                with self.subTest(model=model_value):
                    result = call_llm(
                        [{'role': 'user', 'content': 'вопрос'}],
                        company=self.company,
                        model=model_value,
                    )
                    self.assertEqual(result.model, 'fake-model-1')
        self.assertEqual(factory.call_count, 3)
        for call in factory.call_args_list:
            self.assertEqual(call.kwargs, {
                'model': None, 'company': self.company,
            })
        for call in fake.calls:
            self.assertIsNone(call['model'])

    def test_explicit_node_model_not_forwarded_to_provider(self):
        fake = _FakeProvider(response=self._response())
        with mock.patch(
            'agent_builder.adapters.llm.get_llm_provider',
            return_value=fake,
        ) as factory:
            call_llm(
                [{'role': 'user', 'content': 'вопрос'}],
                company=self.company,
                model='  GigaChat-Pro  ',
            )
        factory.assert_called_once_with(
            model='GigaChat-Pro', company=self.company,
        )
        # Фабрика игнорирует model (берёт модель компании), а complete()
        # получает None — модель узла графа не уходит в провайдер.
        self.assertIsNone(fake.calls[0]['model'])


class LLMAdapterErrorTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания LLM ошибок')

    def test_provider_failure_raises_llm_error_and_logs_error(self):
        fake = _FakeProvider(error=RuntimeError('сбой сети'))
        with self.assertRaises(LLMProviderError) as ctx:
            call_llm(
                [{'role': 'user', 'content': PROMPT_SECRET}],
                company=self.company,
                model='GigaChat-2-Max',
                provider=fake,
            )
        self.assertEqual(ctx.exception.code, 'llm_error')
        self.assertEqual(ctx.exception.provider, 'fake')
        log = LLMCallLog.objects.get(purpose=LLMCallLog.Purpose.AGENT_BUILDER)
        self.assertEqual(log.status, LLMCallLog.Status.ERROR)
        self.assertEqual(log.provider, 'fake')
        self.assertEqual(log.model, 'GigaChat-2-Max')
        self.assertEqual(log.prompt_tokens, 0)
        self.assertEqual(log.completion_tokens, 0)
        self.assertIn('RuntimeError', log.error_message)
        _assert_no_texts_in_log(self, log)

    def test_factory_config_error_raises_ai_config_error_and_logs(self):
        with mock.patch(
            'agent_builder.adapters.llm.get_llm_provider',
            side_effect=AIProviderConfigError(
                'Компания не настроена: нет ключа провайдера',
            ),
        ):
            with self.assertRaises(AIConfigError) as ctx:
                call_llm(
                    [{'role': 'user', 'content': PROMPT_SECRET}],
                    company=self.company,
                    model='GigaChat-2-Max',
                )
        self.assertEqual(ctx.exception.code, 'ai_config_error')
        log = LLMCallLog.objects.get(purpose=LLMCallLog.Purpose.AGENT_BUILDER)
        self.assertEqual(log.status, LLMCallLog.Status.ERROR)
        self.assertEqual(log.provider, 'unknown')
        self.assertEqual(log.model, 'GigaChat-2-Max')
        self.assertEqual(log.company_id, self.company.pk)
        self.assertIn('AIProviderConfigError', log.error_message)
        self.assertIn('не настроена', log.error_message)
        _assert_no_texts_in_log(self, log)

    def test_provider_secret_key_error_maps_to_ai_config_error(self):
        fake = _FakeProvider(
            error=AISecretKeyError('AI_SECRET_KEY не задан'),
        )
        with self.assertRaises(AIConfigError) as ctx:
            call_llm(
                [{'role': 'user', 'content': 'вопрос'}],
                company=self.company,
                provider=fake,
            )
        self.assertEqual(ctx.exception.code, 'ai_config_error')
        log = LLMCallLog.objects.get(purpose=LLMCallLog.Purpose.AGENT_BUILDER)
        self.assertEqual(log.status, LLMCallLog.Status.ERROR)
        self.assertEqual(log.provider, 'fake')
        self.assertIn('AISecretKeyError', log.error_message)

    def test_error_message_with_token_masked_in_log(self):
        leak_token = 'llm-leak-token-987654321'
        fake = _FakeProvider(
            error=RuntimeError(f'HTTP 401: Authorization: Bearer {leak_token}'),
        )
        with self.assertRaises(LLMProviderError):
            call_llm(
                [{'role': 'user', 'content': 'вопрос'}],
                company=self.company,
                provider=fake,
            )
        log = LLMCallLog.objects.get(purpose=LLMCallLog.Purpose.AGENT_BUILDER)
        self.assertEqual(log.status, LLMCallLog.Status.ERROR)
        self.assertNotIn(leak_token, log.error_message)
        self.assertIn('Bearer ***', log.error_message)

    def test_config_error_message_has_no_prompt_or_answer(self):
        fake = _FakeProvider(error=AIProviderConfigError('битая конфигурация'))
        with self.assertRaises(AIConfigError):
            call_llm(
                [{'role': 'user', 'content': PROMPT_SECRET}],
                company=self.company,
                provider=fake,
            )
        log = LLMCallLog.objects.get(purpose=LLMCallLog.Purpose.AGENT_BUILDER)
        _assert_no_texts_in_log(self, log)


class LLMAdapterStubTests(TestCase):
    def test_stub_provider_via_factory(self):
        stub = StubLLMProvider()
        messages = [{'role': 'user', 'content': 'Какой срок хранения документации?'}]
        with mock.patch(
            'agent_builder.adapters.llm.get_llm_provider',
            return_value=stub,
        ):
            result = call_llm(messages, company=None, model='')
        self.assertEqual(result.model, 'stub')
        self.assertIn('срок хранения документации', result.text)
        self.assertGreater(result.prompt_tokens, 0)
        self.assertGreater(result.completion_tokens, 0)
        self.assertEqual(result.latency_ms, 0)
        log = LLMCallLog.objects.get(purpose=LLMCallLog.Purpose.AGENT_BUILDER)
        self.assertEqual(log.provider, 'stub')
        self.assertEqual(log.model, 'stub')
        self.assertEqual(log.status, LLMCallLog.Status.OK)
        self.assertEqual(log.prompt_tokens, result.prompt_tokens)
        self.assertEqual(log.completion_tokens, result.completion_tokens)
        self.assertIsNone(log.company_id)
        for field in LLMCallLog._meta.fields:
            self.assertNotIn('Какой срок хранения документации?', str(getattr(log, field.name)))
