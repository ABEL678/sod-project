"""S-01/S-02: стоимость, корреляция и лимиты LLM-классификации почты."""

from __future__ import annotations

from decimal import Decimal
from unittest import mock

import httpx
from django.test import override_settings

from ai_checks.domain import llm_limits, pricing
from ai_checks.domain.models import LLMCallLog
from mail.domain.classify import classify_email
from mail.tests.base import MailTestBase
from mail.tests.providers import ScriptedProvider

SCRIPTED_PRICE_TABLE = {
    'scripted/scripted-1': {
        'input_per_1k': '2.0',
        'output_per_1k': '4.0',
    },
}
# ScriptedProvider: 10 prompt-токенов, 5 completion-токенов →
# 10/1000*2.0 + 5/1000*4.0 = 0.02 + 0.02 = 0.04 USD.
SCRIPTED_COST = Decimal('0.0400')


class MailAccountingTests(MailTestBase):
    def _email(self, message_id='mid-acc-1@example.ru'):
        email, _ = self._create_email(message_id)
        return email

    @override_settings(AI_LLM_PRICE_TABLE=SCRIPTED_PRICE_TABLE)
    def test_known_price_recorded_with_company_and_correlation(self):
        email = self._email()
        provider = ScriptedProvider([{'category': 'INFO', 'confidence': 0.9}])
        outcome = classify_email(email.pk, provider=provider)
        self.assertEqual(outcome.status, 'hinted')
        run = outcome.run
        self.assertEqual(run.purpose, LLMCallLog.Purpose.MAIL_CLASSIFY)
        self.assertEqual(run.cost_est, SCRIPTED_COST)
        self.assertEqual(run.cost_status, pricing.CostStatus.PRICED)
        self.assertEqual(run.prompt_tokens, 10)
        self.assertEqual(run.completion_tokens, 5)
        self.assertEqual(run.latency_ms, 7)
        self.assertEqual(run.company_id, self.company.pk)
        self.assertEqual(run.prompt_version, 'mail_classify_v4')
        self.assertTrue(run.correlation_id)

    @override_settings(AI_LLM_PRICE_TABLE={})
    def test_unknown_price_is_explicit_not_zero(self):
        email = self._email('mid-acc-2@example.ru')
        provider = ScriptedProvider([{'category': 'INFO', 'confidence': 0.9}])
        outcome = classify_email(email.pk, provider=provider)
        self.assertEqual(outcome.status, 'hinted')
        run = outcome.run
        self.assertIsNone(run.cost_est)
        self.assertEqual(run.cost_status, pricing.CostStatus.UNKNOWN)

    @override_settings(AI_LLM_PRICE_TABLE=SCRIPTED_PRICE_TABLE)
    def test_correlation_ids_differ_between_emails(self):
        first = self._email('mid-acc-3@example.ru')
        second = self._email('mid-acc-4@example.ru')
        for email in (first, second):
            classify_email(
                email.pk,
                provider=ScriptedProvider([
                    {'category': 'INFO', 'confidence': 0.9},
                ]),
            )
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertTrue(first.llm_run.correlation_id)
        self.assertTrue(second.llm_run.correlation_id)
        self.assertNotEqual(
            first.llm_run.correlation_id, second.llm_run.correlation_id,
        )

    @override_settings(AI_LLM_PRICE_TABLE=SCRIPTED_PRICE_TABLE)
    def test_retry_attempts_share_one_correlation_id(self):
        email = self._email('mid-acc-retry@example.ru')
        provider = ScriptedProvider([
            httpx.ReadTimeout('temporary provider timeout'),
            {'category': 'INFO', 'confidence': 0.9},
        ])
        with mock.patch(
            'mail.adapters.classify_llm.MAIL_CLASSIFY_RETRY_DELAY', 0,
        ):
            outcome = classify_email(email.pk, provider=provider)
        self.assertEqual(outcome.status, 'hinted')
        runs = list(
            LLMCallLog.objects
            .filter(purpose=LLMCallLog.Purpose.MAIL_CLASSIFY)
            .order_by('pk')
        )
        self.assertEqual(len(runs), 2)
        self.assertEqual(runs[0].status, LLMCallLog.Status.ERROR)
        self.assertEqual(runs[1].status, LLMCallLog.Status.OK)
        self.assertEqual(runs[0].correlation_id, runs[1].correlation_id)
        self.assertTrue(runs[0].correlation_id)
        # Неудачная попытка не тарифицируется «нулём»: not_applicable.
        self.assertIsNone(runs[0].cost_est)
        self.assertEqual(
            runs[0].cost_status, pricing.CostStatus.NOT_APPLICABLE,
        )
        self.assertEqual(runs[1].cost_est, SCRIPTED_COST)
        self.assertEqual(runs[1].cost_status, pricing.CostStatus.PRICED)
        # Компания проставлена у обеих записей операции.
        self.assertEqual({run.company_id for run in runs}, {self.company.pk})

    @override_settings(
        AI_LLM_PRICE_TABLE=SCRIPTED_PRICE_TABLE,
        AI_LLM_MAX_CALL_COST_USD='0.01',
    )
    def test_call_cost_overrun_stops_without_hint(self):
        email = self._email('mid-acc-cost@example.ru')
        provider = ScriptedProvider([{'category': 'INFO', 'confidence': 0.9}])
        outcome = classify_email(email.pk, provider=provider)
        self.assertEqual(outcome.status, 'stopped')
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(outcome.extra['stop_reason'], llm_limits.COST_CALL)
        self.assertIn('ручная доработка', outcome.error)
        email.refresh_from_db()
        self.assertIsNone(email.suggested_category)
        self.assertIsNone(email.suggested_at)
        run = email.llm_run
        self.assertEqual(run.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(run.stop_reason, llm_limits.COST_CALL)
        self.assertEqual(run.cost_est, SCRIPTED_COST)
        self.assertTrue(run.correlation_id)

    @override_settings(
        AI_LLM_PRICE_TABLE=SCRIPTED_PRICE_TABLE,
        AI_LLM_MAX_COMPANY_DAILY_COST_USD='0.03',
    )
    def test_company_budget_blocks_next_email_before_call(self):
        first = self._email('mid-acc-budget-1@example.ru')
        second = self._email('mid-acc-budget-2@example.ru')
        provider_one = ScriptedProvider([
            {'category': 'INFO', 'confidence': 0.9},
        ])
        provider_two = ScriptedProvider([
            {'category': 'INFO', 'confidence': 0.9},
        ])
        outcome_one = classify_email(first.pk, provider=provider_one)
        outcome_two = classify_email(second.pk, provider=provider_two)
        self.assertEqual(len(provider_one.calls), 1)
        self.assertEqual(outcome_one.status, 'stopped')
        self.assertEqual(
            outcome_one.extra['stop_reason'], llm_limits.COST_COMPANY,
        )
        # Компания уже превысила суточный потолок → второй вызов отклонён
        # до обращения к модели.
        self.assertEqual(len(provider_two.calls), 0)
        self.assertEqual(outcome_two.status, 'stopped')
        self.assertEqual(
            outcome_two.extra['stop_reason'], llm_limits.COST_COMPANY,
        )
        second.refresh_from_db()
        self.assertIsNone(second.suggested_category)
        run = second.llm_run
        self.assertEqual(run.status, LLMCallLog.Status.STOPPED)
        self.assertIsNone(run.cost_est)
        self.assertEqual(run.cost_status, pricing.CostStatus.NOT_APPLICABLE)
        self.assertIsNone(run.latency_ms)

    @override_settings(
        AI_LLM_PRICE_TABLE={},
        AI_LLM_MAX_CALL_COST_USD='1',
    )
    def test_unknown_price_with_cost_limit_is_rejected_before_call(self):
        email = self._email('mid-acc-unknown@example.ru')
        provider = ScriptedProvider([{'category': 'INFO', 'confidence': 0.9}])
        outcome = classify_email(email.pk, provider=provider)
        self.assertEqual(outcome.status, 'stopped')
        self.assertEqual(len(provider.calls), 0)
        self.assertEqual(
            outcome.extra['stop_reason'], llm_limits.COST_UNKNOWN,
        )
        self.assertEqual(outcome.run.stop_reason, llm_limits.COST_UNKNOWN)

    @override_settings(
        AI_LLM_PRICE_TABLE=SCRIPTED_PRICE_TABLE,
        AI_LLM_MAX_CALL_DURATION_SECONDS='1',
    )
    def test_slow_call_stops_and_discards_hint(self):
        email = self._email('mid-acc-slow@example.ru')
        provider = ScriptedProvider(
            [{'category': 'INFO', 'confidence': 0.9}], latency_ms=1500,
        )
        outcome = classify_email(email.pk, provider=provider)
        self.assertEqual(outcome.status, 'stopped')
        self.assertEqual(
            outcome.extra['stop_reason'], llm_limits.DURATION_CALL,
        )
        email.refresh_from_db()
        self.assertIsNone(email.suggested_category)
        self.assertIsNone(email.suggested_at)
        run = email.llm_run
        self.assertEqual(run.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(run.stop_reason, llm_limits.DURATION_CALL)
        self.assertEqual(run.latency_ms, 1500)
        self.assertIn('ручная доработка', run.error_message)

    @override_settings(
        AI_LLM_PRICE_TABLE=SCRIPTED_PRICE_TABLE,
        AI_LLM_MAX_COMPANY_DAILY_DURATION_SECONDS='1',
    )
    def test_company_duration_budget_rejects_before_call(self):
        LLMCallLog.objects.create(
            provider='scripted',
            model='scripted-1',
            purpose=LLMCallLog.Purpose.MAIL_CLASSIFY,
            latency_ms=1500,
            company=self.company,
        )
        email = self._email('mid-acc-dur-budget@example.ru')
        provider = ScriptedProvider([{'category': 'INFO', 'confidence': 0.9}])
        outcome = classify_email(email.pk, provider=provider)
        self.assertEqual(outcome.status, 'stopped')
        self.assertEqual(len(provider.calls), 0)
        self.assertEqual(
            outcome.extra['stop_reason'], llm_limits.DURATION_COMPANY,
        )
        self.assertEqual(
            outcome.run.stop_reason, llm_limits.DURATION_COMPANY,
        )
