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
        self.assertEqual(len(provider.calls), 2)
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

    @override_settings(AI_LLM_PRICE_TABLE={})
    def test_non_retryable_failure_without_limit_logs_single_error(self):
        email = self._email('mid-acc-noretry@example.ru')
        provider = ScriptedProvider([ValueError('плохой ответ модели')])
        outcome = classify_email(email.pk, provider=provider)
        self.assertEqual(outcome.status, 'error')
        self.assertEqual(len(provider.calls), 1)
        runs = list(
            LLMCallLog.objects
            .filter(purpose=LLMCallLog.Purpose.MAIL_CLASSIFY)
        )
        self.assertEqual(len(runs), 1)
        run = runs[0]
        self.assertEqual(run.status, LLMCallLog.Status.ERROR)
        self.assertIn('ValueError', run.error_message)
        self.assertIn('плохой ответ модели', run.error_message)
        self.assertEqual(run.stop_reason, '')
        self.assertTrue(run.correlation_id)
        self.assertIsNone(run.cost_est)
        self.assertEqual(run.cost_status, pricing.CostStatus.NOT_APPLICABLE)

    @override_settings(AI_LLM_PRICE_TABLE={})
    def test_retryable_failures_without_limit_log_one_error_per_attempt(self):
        email = self._email('mid-acc-two-errors@example.ru')
        provider = ScriptedProvider([
            httpx.ReadTimeout('временный таймаут 1'),
            httpx.ReadTimeout('временный таймаут 2'),
        ])
        with mock.patch(
            'mail.adapters.classify_llm.MAIL_CLASSIFY_RETRY_DELAY', 0,
        ):
            outcome = classify_email(email.pk, provider=provider)
        self.assertEqual(outcome.status, 'error')
        self.assertEqual(len(provider.calls), 2)
        runs = list(
            LLMCallLog.objects
            .filter(purpose=LLMCallLog.Purpose.MAIL_CLASSIFY)
            .order_by('pk')
        )
        # Две фактические попытки → ровно две строки, обе error (лимита нет).
        self.assertEqual(len(runs), 2)
        self.assertEqual(
            [run.status for run in runs],
            [LLMCallLog.Status.ERROR, LLMCallLog.Status.ERROR],
        )
        self.assertIn('attempt 1/2', runs[0].error_message)
        self.assertIn('временный таймаут 1', runs[0].error_message)
        self.assertIn('attempt 2/2', runs[1].error_message)
        self.assertEqual(runs[0].correlation_id, runs[1].correlation_id)
        self.assertEqual({run.stop_reason for run in runs}, {''})

    @override_settings(
        AI_LLM_PRICE_TABLE=SCRIPTED_PRICE_TABLE,
        AI_LLM_MAX_CALL_DURATION_SECONDS='1',
    )
    def test_retry_stop_by_limit_logs_single_stopped_row_per_attempt(self):
        email = self._email('mid-acc-retry-stop@example.ru')
        provider = ScriptedProvider([
            httpx.ReadTimeout('временный таймаут'),
            {'category': 'INFO', 'confidence': 0.9},
        ])
        with mock.patch(
            'mail.adapters.classify_llm.MAIL_CLASSIFY_RETRY_DELAY', 0,
        ), mock.patch('mail.domain.classify.time') as fake_time:
            # started=0.0 с; проверка лимита после попытки видит 5.0 с > 1 с.
            fake_time.monotonic.side_effect = [0.0, 5.0, 5.0, 5.0]
            outcome = classify_email(email.pk, provider=provider)
        # Повторная попытка не выполнялась — провайдер вызван один раз.
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(outcome.status, 'stopped')
        self.assertEqual(
            outcome.extra['stop_reason'], llm_limits.DURATION_CALL,
        )
        runs = list(
            LLMCallLog.objects
            .filter(purpose=LLMCallLog.Purpose.MAIL_CLASSIFY)
        )
        # Одна фактическая попытка → ровно одна строка с итоговым stopped.
        self.assertEqual(len(runs), 1)
        run = runs[0]
        self.assertEqual(run.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(run.stop_reason, llm_limits.DURATION_CALL)
        self.assertEqual(outcome.run.pk, run.pk)
        # Сохранён и факт ошибки попытки, и причина останова.
        self.assertIn('attempt 1/2', run.error_message)
        self.assertIn('ReadTimeout', run.error_message)
        self.assertIn('остановлено лимитом', run.error_message)
        self.assertIn('Превышен лимит длительности', run.error_message)
        self.assertIn('ручная доработка', run.error_message)
        self.assertIsNotNone(run.latency_ms)
        self.assertIsNone(run.cost_est)
        self.assertEqual(run.cost_status, pricing.CostStatus.NOT_APPLICABLE)
        self.assertTrue(run.correlation_id)
        self.assertEqual(run.company_id, self.company.pk)
        email.refresh_from_db()
        self.assertIsNone(email.suggested_category)
        self.assertIsNone(email.suggested_at)

    @override_settings(
        AI_LLM_PRICE_TABLE=SCRIPTED_PRICE_TABLE,
        AI_LLM_MAX_CALL_COST_USD='-1',
    )
    def test_invalid_limit_rejected_before_provider(self):
        email = self._email('mid-acc-invalid@example.ru')
        provider = ScriptedProvider([{'category': 'INFO', 'confidence': 0.9}])
        with self.assertLogs('ai_checks.domain.llm_limits', level='ERROR'):
            outcome = classify_email(email.pk, provider=provider)
        self.assertEqual(outcome.status, 'stopped')
        self.assertEqual(len(provider.calls), 0)
        self.assertEqual(
            outcome.extra['stop_reason'], llm_limits.INVALID_LIMIT,
        )
        self.assertIn('Некорректный лимит', outcome.error)
        runs = list(
            LLMCallLog.objects
            .filter(purpose=LLMCallLog.Purpose.MAIL_CLASSIFY)
        )
        self.assertEqual(len(runs), 1)
        run = runs[0]
        self.assertEqual(run.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(run.stop_reason, llm_limits.INVALID_LIMIT)
        self.assertIn('Некорректный лимит', run.error_message)
        self.assertIn(
            llm_limits.SETTING_CALL_COST, run.error_message,
        )
        self.assertIsNone(run.cost_est)
        self.assertEqual(run.cost_status, pricing.CostStatus.NOT_APPLICABLE)
        email.refresh_from_db()
        self.assertIsNone(email.suggested_category)
        self.assertIsNone(email.suggested_at)

    @override_settings(
        AI_LLM_PRICE_TABLE=SCRIPTED_PRICE_TABLE,
        AI_LLM_MAX_COMPANY_DAILY_DURATION_SECONDS='nan',
    )
    def test_invalid_nan_duration_limit_rejected_before_provider(self):
        email = self._email('mid-acc-invalid-nan@example.ru')
        provider = ScriptedProvider([{'category': 'INFO', 'confidence': 0.9}])
        with self.assertLogs('ai_checks.domain.llm_limits', level='ERROR'):
            outcome = classify_email(email.pk, provider=provider)
        self.assertEqual(outcome.status, 'stopped')
        self.assertEqual(len(provider.calls), 0)
        self.assertEqual(
            outcome.extra['stop_reason'], llm_limits.INVALID_LIMIT,
        )
        self.assertIn(
            llm_limits.SETTING_COMPANY_DURATION, outcome.error,
        )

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
