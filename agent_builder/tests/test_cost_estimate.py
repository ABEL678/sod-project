"""Стоимость запуска только при заданной цене модели (волна 8, шаг 8.4).

Проверяют сквозной путь через реальный адаптер ``adapters.llm.call_llm`` и
``ai_checks.domain.pricing`` (fake-провайдер, без сети): при заданной в
``AI_LLM_PRICE_TABLE`` цене ``cost_estimate`` рассчитывается по токенам и
совпадает с ``LLMCallLog.cost_est``; при отсутствии цены ``cost_estimate`` —
``None``, а API и страница детальной трассы показывают токены и пометку
«цена не задана» без нулевой стоимости.
"""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.test import override_settings
from django.urls import reverse

from agent_builder.services import execute_run
from agent_builder.tests.api_helpers import APITestBase
from ai_checks.domain.models import LLMCallLog

PRICED_MODEL = 'fake-model'
PRICE_TABLE = {
    'fake/fake-model': {'input_per_1k': '0.01', 'output_per_1k': '0.02'},
}


class _FakeProvider:
    """Провайдер с фиксированным usage: 1000 входных и 500 выходных токенов."""

    name = 'fake'
    model = PRICED_MODEL

    def __init__(self, model=PRICED_MODEL):
        self.model = model

    def complete(self, messages, *, model=None, json_mode=False):
        return SimpleNamespace(
            text='Ответ модели', model=self.model,
            prompt_tokens=1000, completion_tokens=500, latency_ms=7,
        )


class CostEstimateTests(APITestBase):
    def _execute(self, provider, price_table):
        graph = self.make_graph()
        run = self.make_run(graph)
        with override_settings(AI_LLM_PRICE_TABLE=price_table):
            with patch(
                'agent_builder.adapters.llm.get_llm_provider',
                return_value=provider,
            ):
                result = execute_run(run.pk)
        return result

    def test_price_configured_cost_computed_and_matches_calculation(self):
        result = self._execute(_FakeProvider(), PRICE_TABLE)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(result.tokens_in, 1000)
        self.assertEqual(result.tokens_out, 500)
        expected = (
            Decimal(1000) / Decimal(1000) * Decimal('0.01')
            + Decimal(500) / Decimal(1000) * Decimal('0.02')
        )
        self.assertEqual(expected, Decimal('0.02'))
        self.assertIsNotNone(result.cost_estimate)
        self.assertGreater(result.cost_estimate, 0)
        self.assertEqual(Decimal(result.cost_estimate), expected)
        log = LLMCallLog.objects.get(correlation_id=f'agent-run-{result.pk}')
        self.assertEqual(log.purpose, LLMCallLog.Purpose.AGENT_BUILDER)
        self.assertEqual(log.cost_status, 'priced')
        self.assertEqual(log.cost_est, expected)
        self.assertEqual(Decimal(result.cost_estimate), log.cost_est)
        detail = self.get_api('api-run-detail', result.pk).json()['run']
        trace = self.get_api('api-run-trace', result.pk).json()
        self.assertEqual(detail['cost_estimate'], 0.02)
        self.assertEqual(trace['run']['cost_estimate'], 0.02)
        self.assertEqual(trace['summary']['cost_estimate'], 0.02)
        page = self.client.get(
            reverse('agent_builder:run-detail', args=[result.pk]),
        ).content.decode('utf-8')
        self.assertIn('data-role="run-cost">0,02</div>', page)
        self.assertNotIn('цена не задана', page)

    def test_no_price_for_model_cost_none_and_zero_cost_not_shown(self):
        other_table = {
            'other/other-model': {'input_per_1k': '1', 'output_per_1k': '1'},
        }
        result = self._execute(_FakeProvider(), other_table)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(result.tokens_in, 1000)
        self.assertEqual(result.tokens_out, 500)
        self.assertIsNone(result.cost_estimate)
        log = LLMCallLog.objects.get(correlation_id=f'agent-run-{result.pk}')
        self.assertIsNone(log.cost_est)
        self.assertEqual(log.cost_status, 'unknown')
        detail = self.get_api('api-run-detail', result.pk).json()['run']
        self.assertIsNone(detail['cost_estimate'])
        self.assertEqual(detail['tokens_in'], 1000)
        self.assertEqual(detail['tokens_out'], 500)
        trace = self.get_api('api-run-trace', result.pk).json()
        self.assertIsNone(trace['run']['cost_estimate'])
        self.assertIsNone(trace['summary']['cost_estimate'])
        self.assertEqual(trace['run']['tokens_in'], 1000)
        self.assertEqual(trace['run']['tokens_out'], 500)
        page = self.client.get(
            reverse('agent_builder:run-detail', args=[result.pk]),
        ).content.decode('utf-8')
        self.assertIn('цена не задана', page)
        self.assertIn(
            'data-role="run-cost"><span class="text-secondary small fw-normal">'
            'цена не задана</span></div>',
            page,
        )
        self.assertNotIn('data-role="run-cost">0', page)
        self.assertIn('1000 / 500', page)

    def test_default_price_table_is_dict(self):
        self.assertIsInstance(getattr(settings, 'AI_LLM_PRICE_TABLE', {}), dict)
