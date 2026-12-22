"""S-01/S-02: учёт стоимости, корреляция и лимиты вызовов LLM (ai_checks).

Проверяется:
- цена известна из AI_LLM_PRICE_TABLE → cost_est считается из usage;
- цена неизвестна → cost_status='unknown', cost_est=None (не 0/NULL без
  статуса);
- запись токенов/latency/prompt_version/provider/model/correlation_id;
- correlation_id один на операцию и различается между операциями;
- лимиты стоимости/длительности: в пределах — успех, превышение — стоп с
  причиной в LLMCallLog и без вызова/подмены модели;
- компания/арендатор не смешиваются; настройки читаются из settings;
- по умолчанию (лимит 0) вызов не блокируется.
"""

from __future__ import annotations

import json
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from ai_checks.domain import llm_limits, pricing
from ai_checks.domain.models import (
    GeneratedReport,
    InternalChunk,
    InternalDocument,
    LLMCallLog,
)
from ai_checks.domain.services import generate_gip_report, rag_answer
from ai_checks.ports.llm import LLMResponse
from ai_checks.tests.mocks import MockEmbeddingService, MockVectorBackend
from storage.domain.models import (
    Company,
    Document,
    Project,
    Section,
)

FAKE_PRICE_TABLE = {
    'fake-llm/fake-model': {
        'input_per_1k': '2.0',
        'output_per_1k': '4.0',
    },
}


class FakeLLMProvider:
    """Провайдер-заглушка: считает вызовы, отдаёт управляемые usage/latency."""

    def __init__(
        self,
        *,
        name: str = 'fake-llm',
        model: str = 'fake-model',
        text: str = 'Ответ модели',
        prompt_tokens: int = 1000,
        completion_tokens: int = 500,
        latency_ms: int | None = 15,
    ) -> None:
        self.name = name
        self.model = model
        self.text = text
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.latency_ms = latency_ms
        self.calls = 0

    def complete(self, messages, *, model=None, json_mode=False):
        self.calls += 1
        return LLMResponse(
            text=self.text,
            model=self.model,
            prompt_tokens=self.prompt_tokens,
            completion_tokens=self.completion_tokens,
            latency_ms=self.latency_ms,
        )


class BrokenLLMProvider:
    name = 'broken-llm'
    model = 'broken-model'

    def complete(self, messages, *, model=None, json_mode=False):
        raise RuntimeError('нет сети')


# ---------------------------------------------------------------------------
# Чистая стоимость (без БД)
# ---------------------------------------------------------------------------


class PricingUnitTests(SimpleTestCase):
    @override_settings(AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE)
    def test_known_price_is_computed_from_usage(self):
        estimate = pricing.estimate_call_cost(
            'fake-llm', 'fake-model', 1000, 500,
        )
        # 1000/1000*2.0 + 500/1000*4.0 = 2.0 + 2.0 = 4.0
        self.assertEqual(estimate.cost_status, pricing.CostStatus.PRICED)
        self.assertEqual(estimate.cost_est, Decimal('4.0000'))

    @override_settings(AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE)
    def test_price_key_is_case_insensitive(self):
        estimate = pricing.estimate_call_cost(
            'FAKE-LLM', ' Fake-Model ', 1000, 0,
        )
        self.assertEqual(estimate.cost_est, Decimal('2.0000'))
        self.assertEqual(estimate.cost_status, pricing.CostStatus.PRICED)

    @override_settings(AI_LLM_PRICE_TABLE={})
    def test_unknown_price_is_explicit_and_not_zero(self):
        estimate = pricing.estimate_call_cost(
            'fake-llm', 'fake-model', 1000, 500,
        )
        self.assertIsNone(estimate.cost_est)
        self.assertEqual(estimate.cost_status, pricing.CostStatus.UNKNOWN)

    @override_settings(AI_LLM_PRICE_TABLE={
        'fake-llm/fake-model': {'input_per_1k': '0.5', 'output_per_1k': '1.0',
                                'currency': 'RUB'},
        'fake-llm/bad': {'input_per_1k': '-1', 'output_per_1k': '1'},
    })
    def test_non_usd_or_negative_tariff_means_unknown(self):
        for model in ('fake-model', 'bad'):
            estimate = pricing.estimate_call_cost('fake-llm', model, 1000, 1000)
            self.assertIsNone(estimate.cost_est)
            self.assertEqual(
                estimate.cost_status, pricing.CostStatus.UNKNOWN,
            )

    @override_settings(AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE)
    def test_zero_tokens_with_known_price_is_zero_priced(self):
        estimate = pricing.estimate_call_cost('fake-llm', 'fake-model', 0, 0)
        self.assertEqual(estimate.cost_est, Decimal('0.0000'))
        self.assertEqual(estimate.cost_status, pricing.CostStatus.PRICED)


class LimitSettingsUnitTests(SimpleTestCase):
    def test_defaults_are_unset(self):
        limits = llm_limits.get_llm_limits()
        self.assertTrue(limits.is_empty)
        self.assertFalse(limits.has_cost_limit)

    @override_settings(
        AI_LLM_MAX_CALL_COST_USD='0.5',
        AI_LLM_MAX_COMPANY_DAILY_COST_USD='10',
        AI_LLM_MAX_CALL_DURATION_SECONDS='2.5',
        AI_LLM_MAX_COMPANY_DAILY_DURATION_SECONDS='60',
    )
    def test_settings_are_read(self):
        limits = llm_limits.get_llm_limits()
        self.assertEqual(limits.max_call_cost_usd, Decimal('0.5'))
        self.assertEqual(limits.max_company_daily_cost_usd, Decimal('10'))
        self.assertEqual(limits.max_call_duration_seconds, 2.5)
        self.assertEqual(limits.max_company_daily_duration_seconds, 60.0)
        self.assertTrue(limits.has_cost_limit)

    @override_settings(
        AI_LLM_MAX_CALL_COST_USD=0,
        AI_LLM_MAX_COMPANY_DAILY_COST_USD='',
        AI_LLM_MAX_CALL_DURATION_SECONDS='  ',
        AI_LLM_MAX_COMPANY_DAILY_DURATION_SECONDS=None,
    )
    def test_zero_and_empty_limit_means_unset(self):
        limits = llm_limits.get_llm_limits()
        self.assertTrue(limits.is_empty)
        self.assertFalse(limits.has_invalid)
        self.assertFalse(limits.has_cost_limit)
        self.assertEqual(limits.invalid_settings, ())
        self.assertIsNone(limits.max_call_cost_usd)
        self.assertIsNone(limits.max_company_daily_cost_usd)
        self.assertIsNone(limits.max_call_duration_seconds)
        self.assertIsNone(limits.max_company_daily_duration_seconds)
        violation = llm_limits._pre_call_violation(
            limits, provider='fake-llm', model='fake-model',
        )
        self.assertIsNone(violation)

    def test_pure_pre_call_checks(self):
        limits = llm_limits.LLMLimits(
            max_call_cost_usd=Decimal('1'),
            max_company_daily_cost_usd=Decimal('5'),
        )
        # компания исчерпала суточный потолок → отказ до вызова
        violation = llm_limits._pre_call_violation(
            limits,
            provider='fake-llm',
            model='fake-model',
            company_id=1,
            company_cost=Decimal('5'),
            company_duration_ms=0,
        )
        self.assertEqual(violation.code, llm_limits.COST_COMPANY)
        self.assertIn('ручная доработка', violation.message)

    def test_pure_post_call_checks(self):
        limits = llm_limits.LLMLimits(
            max_call_cost_usd=Decimal('1'),
            max_call_duration_seconds=0.5,
        )
        duration = llm_limits._post_call_violation(
            limits,
            elapsed_ms=800,
            cost_est=Decimal('0.1'),
            cost_status=pricing.CostStatus.PRICED,
            provider='fake-llm',
            model='fake-model',
        )
        self.assertEqual(duration.code, llm_limits.DURATION_CALL)
        cost = llm_limits._post_call_violation(
            limits,
            elapsed_ms=100,
            cost_est=Decimal('2.0'),
            cost_status=pricing.CostStatus.PRICED,
            provider='fake-llm',
            model='fake-model',
        )
        self.assertEqual(cost.code, llm_limits.COST_CALL)
        unknown = llm_limits._post_call_violation(
            limits,
            elapsed_ms=100,
            cost_est=None,
            cost_status=pricing.CostStatus.UNKNOWN,
            provider='fake-llm',
            model='fake-model',
        )
        self.assertEqual(unknown.code, llm_limits.COST_UNKNOWN)


# ---------------------------------------------------------------------------
# Журнал: стоимость, корреляция, лимиты (ORM)
# ---------------------------------------------------------------------------


class JournalAccountingTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания учёта')
        self.other_company = Company.objects.create(name='Другая компания')

    @override_settings(AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE)
    def test_record_call_known_price_writes_all_fields(self):
        from ai_checks.domain import llm_journal

        log = llm_journal.record_call(
            purpose=LLMCallLog.Purpose.RAG_ANSWER,
            provider='fake-llm',
            model='fake-model',
            prompt_version='rag-answer@2',
            company_id=self.company.pk,
            prompt_tokens=1000,
            completion_tokens=500,
            latency_ms=321,
        )
        self.assertEqual(log.cost_est, Decimal('4.0000'))
        self.assertEqual(log.cost_status, pricing.CostStatus.PRICED)
        self.assertEqual(log.prompt_tokens, 1000)
        self.assertEqual(log.completion_tokens, 500)
        self.assertEqual(log.latency_ms, 321)
        self.assertEqual(log.prompt_version, 'rag-answer@2')
        self.assertEqual(log.provider, 'fake-llm')
        self.assertEqual(log.model, 'fake-model')
        self.assertEqual(log.company_id, self.company.pk)
        self.assertTrue(log.correlation_id)
        self.assertEqual(log.status, LLMCallLog.Status.OK)

    @override_settings(AI_LLM_PRICE_TABLE={})
    def test_record_call_unknown_price_is_explicit(self):
        from ai_checks.domain import llm_journal

        log = llm_journal.record_call(
            purpose=LLMCallLog.Purpose.GIP_REPORT,
            provider='fake-llm',
            model='fake-model',
            prompt_tokens=100,
            completion_tokens=50,
        )
        self.assertIsNone(log.cost_est)
        self.assertEqual(log.cost_status, pricing.CostStatus.UNKNOWN)

    def test_record_call_error_has_not_applicable_cost(self):
        from ai_checks.domain import llm_journal

        log = llm_journal.record_call(
            purpose=LLMCallLog.Purpose.MAIL_CLASSIFY,
            provider='fake-llm',
            model='fake-model',
            status=LLMCallLog.Status.ERROR,
            error_message='сбой',
        )
        self.assertIsNone(log.cost_est)
        self.assertEqual(log.cost_status, pricing.CostStatus.NOT_APPLICABLE)
        self.assertEqual(log.status, LLMCallLog.Status.ERROR)

    def test_correlation_ids_unique_per_call(self):
        from ai_checks.domain import llm_journal

        first = llm_journal.new_correlation_id()
        second = llm_journal.new_correlation_id()
        self.assertNotEqual(first, second)

    @override_settings(AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE)
    def test_guard_call_rejects_when_company_cost_limit_exhausted(self):
        from ai_checks.domain import llm_journal

        LLMCallLog.objects.create(
            provider='fake-llm',
            model='fake-model',
            purpose=LLMCallLog.Purpose.GIP_REPORT,
            cost_est=Decimal('5.0000'),
            cost_status=pricing.CostStatus.PRICED,
            company=self.company,
            latency_ms=100,
        )
        with override_settings(AI_LLM_MAX_COMPANY_DAILY_COST_USD='5'):
            log, violation = llm_journal.guard_call(
                purpose=LLMCallLog.Purpose.RAG_ANSWER,
                provider='fake-llm',
                model='fake-model',
                company_id=self.company.pk,
            )
            # Другая компания не затронута суточным потолком первой.
            other_log, other_violation = llm_journal.guard_call(
                purpose=LLMCallLog.Purpose.RAG_ANSWER,
                provider='fake-llm',
                model='fake-model',
                company_id=self.other_company.pk,
            )
        self.assertIsNotNone(violation)
        self.assertEqual(violation.code, llm_limits.COST_COMPANY)
        self.assertEqual(log.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(log.stop_reason, llm_limits.COST_COMPANY)
        self.assertIn('ручная доработка', log.error_message)
        self.assertIsNone(log.cost_est)
        self.assertEqual(log.cost_status, pricing.CostStatus.NOT_APPLICABLE)
        self.assertTrue(log.correlation_id)
        self.assertIsNone(other_violation)
        self.assertIsNone(other_log)

    @override_settings(
        AI_LLM_MAX_CALL_COST_USD='1',
        AI_LLM_PRICE_TABLE={},
    )
    def test_guard_call_unknown_price_fail_closed_when_cost_limit_set(self):
        from ai_checks.domain import llm_journal

        log, violation = llm_journal.guard_call(
            purpose=LLMCallLog.Purpose.RAG_ANSWER,
            provider='fake-llm',
            model='fake-model',
            company_id=self.company.pk,
        )
        self.assertEqual(violation.code, llm_limits.COST_UNKNOWN)
        self.assertEqual(log.stop_reason, llm_limits.COST_UNKNOWN)
        self.assertTrue(log.correlation_id)

    @override_settings(AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE)
    def test_apply_post_call_limits_marks_stopped_and_keeps_cost(self):
        from ai_checks.domain import llm_journal

        log = llm_journal.record_call(
            purpose=LLMCallLog.Purpose.RAG_ANSWER,
            provider='fake-llm',
            model='fake-model',
            company_id=self.company.pk,
            prompt_tokens=1000,
            completion_tokens=500,
            latency_ms=50,
        )
        with override_settings(AI_LLM_MAX_CALL_COST_USD='1'):
            violation = llm_journal.apply_post_call_limits(
                log,
                elapsed_ms=50,
                provider='fake-llm',
                model='fake-model',
                company_id=self.company.pk,
            )
        log.refresh_from_db()
        self.assertEqual(violation.code, llm_limits.COST_CALL)
        self.assertEqual(log.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(log.stop_reason, llm_limits.COST_CALL)
        self.assertEqual(log.cost_est, Decimal('4.0000'))
        self.assertEqual(log.cost_status, pricing.CostStatus.PRICED)
        self.assertIn('ручная доработка', log.error_message)

    @override_settings(
        AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE,
        AI_LLM_MAX_COMPANY_DAILY_DURATION_SECONDS='1',
    )
    def test_company_duration_limit_blocks_next_call(self):
        from ai_checks.domain import llm_journal

        # У компании уже 1500 мс вызовов за сутки → следующий вызов отклонён.
        LLMCallLog.objects.create(
            provider='fake-llm',
            model='fake-model',
            purpose=LLMCallLog.Purpose.MAIL_CLASSIFY,
            latency_ms=1500,
            company=self.company,
        )
        log, violation = llm_journal.guard_call(
            purpose=LLMCallLog.Purpose.RAG_ANSWER,
            provider='fake-llm',
            model='fake-model',
            company_id=self.company.pk,
        )
        self.assertEqual(violation.code, llm_limits.DURATION_COMPANY)
        self.assertEqual(log.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(log.stop_reason, llm_limits.DURATION_COMPANY)
        self.assertIsNone(log.latency_ms)


# ---------------------------------------------------------------------------
# Интеграция: RAG-ответ и отчёт ГИПу
# ---------------------------------------------------------------------------


@override_settings(AI_GIGACHAT_AUTH_KEY='')
class RagAccountingIntegrationTests(TestCase):
    DIM = 1024

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='acc_rag_user', email='acc_rag@example.com',
            password='TestPass123',
        )
        self.company = Company.objects.create(name='Компания RAG-учёта')
        self.project = Project.objects.create(
            company=self.company, code='ACC-R1', name='Проект учёта',
            status='active', created_by=self.user,
        )
        self.section = Section.objects.create(
            project=self.project, code='АР', name='Архитектура', order=1,
        )
        document = Document.objects.create(
            project=self.project, section=self.section,
            code='ACC-R1-DOC', name='Источник RAG',
            doc_type='report', status='draft', created_by=self.user,
        )
        internal = InternalDocument.objects.create(
            tenant_scope='company', company=self.company, project=None,
            source_document=document, doc_type='internal_standard',
            title='СП по лифтам', is_active=True, created_by=self.user,
        )
        self.embedding = MockEmbeddingService(dim=self.DIM)
        self.backend = MockVectorBackend()
        self.question = 'Минимальные габариты лифтовой шахты 1500 мм'
        InternalChunk.objects.create(
            document=internal, seq=0, text=self.question,
            embedding=self.embedding.embed_texts([self.question])[0],
        )

    def _rag(self, provider):
        return rag_answer(
            self.question,
            project_id=self.project.pk,
            embedding_service=self.embedding,
            vector_backend=self.backend,
            llm_provider=provider,
        )

    @override_settings(AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE)
    def test_rag_known_price_records_cost_tokens_latency_version(self):
        provider = FakeLLMProvider()
        result = self._rag(provider)
        self.assertEqual(result['answer'], 'Ответ модели')
        self.assertEqual(provider.calls, 1)
        log = LLMCallLog.objects.get(purpose=LLMCallLog.Purpose.RAG_ANSWER)
        self.assertEqual(log.cost_est, Decimal('4.0000'))
        self.assertEqual(log.cost_status, pricing.CostStatus.PRICED)
        self.assertEqual(log.prompt_tokens, 1000)
        self.assertEqual(log.completion_tokens, 500)
        self.assertEqual(log.latency_ms, 15)
        self.assertEqual(log.prompt_version, 'rag-answer@3')
        self.assertEqual(log.provider, 'fake-llm')
        self.assertEqual(log.model, 'fake-model')
        self.assertEqual(log.status, LLMCallLog.Status.OK)
        self.assertEqual(log.company_id, self.company.pk)
        self.assertTrue(log.correlation_id)

    @override_settings(AI_LLM_PRICE_TABLE={})
    def test_rag_unknown_price_is_explicit_not_zero(self):
        provider = FakeLLMProvider()
        result = self._rag(provider)
        self.assertEqual(result['answer'], 'Ответ модели')
        log = LLMCallLog.objects.get(purpose=LLMCallLog.Purpose.RAG_ANSWER)
        self.assertIsNone(log.cost_est)
        self.assertEqual(log.cost_status, pricing.CostStatus.UNKNOWN)

    @override_settings(AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE)
    def test_rag_correlation_ids_differ_between_operations(self):
        self._rag(FakeLLMProvider())
        self._rag(FakeLLMProvider())
        ids = list(
            LLMCallLog.objects
            .filter(purpose=LLMCallLog.Purpose.RAG_ANSWER)
            .values_list('correlation_id', flat=True)
        )
        self.assertEqual(len(ids), 2)
        self.assertTrue(all(ids))
        self.assertNotEqual(ids[0], ids[1])

    @override_settings(
        AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE,
        AI_LLM_MAX_CALL_COST_USD='1',
    )
    def test_rag_over_call_cost_limit_stops_without_substitution(self):
        provider = FakeLLMProvider()
        result = self._rag(provider)
        self.assertEqual(provider.calls, 1)
        self.assertIn('Ответ ИИ остановлен', result['answer'])
        self.assertIn('ручная доработка', result['answer'])
        log = LLMCallLog.objects.get(purpose=LLMCallLog.Purpose.RAG_ANSWER)
        self.assertEqual(log.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(log.stop_reason, llm_limits.COST_CALL)
        self.assertEqual(log.cost_est, Decimal('4.0000'))
        self.assertIn('ручная доработка', log.error_message)
        # Подмены провайдера/модели нет: вызван ровно переданный провайдер.
        self.assertEqual(log.provider, 'fake-llm')
        self.assertEqual(log.model, 'fake-model')

    @override_settings(
        AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE,
        AI_LLM_MAX_COMPANY_DAILY_COST_USD='5',
    )
    def test_rag_company_budget_blocks_next_call(self):
        first = FakeLLMProvider()
        second = FakeLLMProvider()
        third = FakeLLMProvider()
        # 1-й: 4.0 <= 5 — успех.
        self.assertEqual(self._rag(first)['answer'], 'Ответ модели')
        # 2-й: 4.0 + 4.0 = 8.0 > 5 — стоп после вызова (стоимость записана).
        stopped = self._rag(second)
        self.assertIn('Ответ ИИ остановлен', stopped['answer'])
        # 3-й: суточный потолок уже исчерпан — отказ до вызова.
        rejected = self._rag(third)
        self.assertIn('Ответ ИИ остановлен', rejected['answer'])
        self.assertEqual(first.calls, 1)
        self.assertEqual(second.calls, 1)
        self.assertEqual(third.calls, 0)
        logs = list(
            LLMCallLog.objects
            .filter(purpose=LLMCallLog.Purpose.RAG_ANSWER)
            .order_by('pk')
        )
        self.assertEqual(
            [log.status for log in logs],
            [
                LLMCallLog.Status.OK,
                LLMCallLog.Status.STOPPED,
                LLMCallLog.Status.STOPPED,
            ],
        )
        self.assertEqual(logs[1].stop_reason, llm_limits.COST_COMPANY)
        self.assertEqual(logs[2].stop_reason, llm_limits.COST_COMPANY)
        self.assertIsNone(logs[2].latency_ms)
        self.assertEqual(
            logs[2].cost_status, pricing.CostStatus.NOT_APPLICABLE,
        )
        # correlation_id различается между тремя операциями.
        self.assertEqual(len({log.correlation_id for log in logs}), 3)

    @override_settings(
        AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE,
        AI_LLM_MAX_CALL_DURATION_SECONDS='1',
        AI_LLM_MAX_COMPANY_DAILY_DURATION_SECONDS='1',
    )
    def test_rag_duration_overrun_stops_and_blocks_next_call(self):
        slow = FakeLLMProvider(latency_ms=1500)
        result = self._rag(slow)
        self.assertEqual(slow.calls, 1)
        self.assertIn('Ответ ИИ остановлен', result['answer'])
        log = LLMCallLog.objects.get(purpose=LLMCallLog.Purpose.RAG_ANSWER)
        self.assertEqual(log.status, LLMCallLog.Status.STOPPED)
        # Первый вызов остановлен по лимиту длительности вызова (1.5 с > 1 с).
        self.assertEqual(log.stop_reason, llm_limits.DURATION_CALL)
        self.assertIn('ручная доработка', log.error_message)
        # Следующий вызов отклонён до обращения к провайдеру.
        next_provider = FakeLLMProvider()
        self._rag(next_provider)
        self.assertEqual(next_provider.calls, 0)
        last = LLMCallLog.objects.filter(
            purpose=LLMCallLog.Purpose.RAG_ANSWER,
        ).latest('pk')
        self.assertEqual(last.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(last.stop_reason, llm_limits.DURATION_COMPANY)
        self.assertIsNone(last.latency_ms)

    @override_settings(
        AI_LLM_PRICE_TABLE={},
        AI_LLM_MAX_CALL_COST_USD='1',
    )
    def test_rag_unknown_price_with_cost_limit_is_rejected_before_call(self):
        provider = FakeLLMProvider()
        result = self._rag(provider)
        self.assertEqual(provider.calls, 0)
        self.assertIn('Ответ ИИ остановлен', result['answer'])
        log = LLMCallLog.objects.get(purpose=LLMCallLog.Purpose.RAG_ANSWER)
        self.assertEqual(log.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(log.stop_reason, llm_limits.COST_UNKNOWN)

    @override_settings(AI_LLM_PRICE_TABLE={})
    def test_rag_error_path_logs_correlation_and_not_applicable_cost(self):
        result = self._rag(BrokenLLMProvider())
        self.assertIn('ошибка LLM', result['answer'])
        log = LLMCallLog.objects.get(purpose=LLMCallLog.Purpose.RAG_ANSWER)
        self.assertEqual(log.status, LLMCallLog.Status.ERROR)
        self.assertIsNone(log.cost_est)
        self.assertEqual(log.cost_status, pricing.CostStatus.NOT_APPLICABLE)
        self.assertTrue(log.correlation_id)
        self.assertEqual(log.company_id, self.company.pk)


@override_settings(AI_GIGACHAT_AUTH_KEY='')
class GipReportAccountingIntegrationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(
            username='acc_report_user', email='acc_rep@example.com',
            password='TestPass123',
        )
        self.company = Company.objects.create(name='Компания отчёта')
        self.project = Project.objects.create(
            company=self.company, code='ACC-G1', name='Проект отчёта',
            status='active', created_by=self.user,
        )

    def _report(self, provider):
        today = timezone.localdate()
        return generate_gip_report(
            self.project, today, today, self.user,
            llm_provider=provider,
        )

    @override_settings(AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE)
    def test_report_known_price_records_cost_and_version(self):
        provider = FakeLLMProvider(text='Краткое резюме')
        result = self._report(provider)
        report = result.report
        self.assertEqual(provider.calls, 1)
        # S-03/FR-9: текст резюме модели в payload не сохраняется.
        self.assertNotIn('summary', report.payload)
        self.assertNotIn('llm_summary', report.payload)
        self.assertNotIn(
            'Краткое резюме',
            json.dumps(report.payload, ensure_ascii=False),
        )
        # Вариант A: резюме текущего запроса возвращается вызывающему
        # (показывается в карточке), но не попадает в строку БД.
        self.assertEqual(result.summary_text, 'Краткое резюме')
        row = GeneratedReport.objects.filter(pk=report.pk).values().get()
        self.assertNotIn(
            'Краткое резюме',
            json.dumps(row, ensure_ascii=False, default=str),
        )
        log = report.llm_call
        self.assertEqual(log.purpose, LLMCallLog.Purpose.GIP_REPORT)
        self.assertEqual(log.cost_est, Decimal('4.0000'))
        self.assertEqual(log.cost_status, pricing.CostStatus.PRICED)
        self.assertEqual(log.prompt_version, 'gip-report@3')
        self.assertEqual(log.company_id, self.company.pk)
        self.assertEqual(log.latency_ms, 15)
        self.assertTrue(log.correlation_id)

    @override_settings(AI_LLM_PRICE_TABLE={})
    def test_report_unknown_price_is_explicit(self):
        report = self._report(FakeLLMProvider()).report
        self.assertIsNone(report.llm_call.cost_est)
        self.assertEqual(
            report.llm_call.cost_status, pricing.CostStatus.UNKNOWN,
        )

    @override_settings(
        AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE,
        AI_LLM_MAX_COMPANY_DAILY_COST_USD='5',
    )
    def test_report_pre_call_budget_rejection_keeps_report_and_marks_stop(self):
        LLMCallLog.objects.create(
            provider='fake-llm',
            model='fake-model',
            purpose=LLMCallLog.Purpose.GIP_REPORT,
            cost_est=Decimal('5.0000'),
            cost_status=pricing.CostStatus.PRICED,
            company=self.company,
            latency_ms=10,
        )
        provider = FakeLLMProvider()
        result = self._report(provider)
        report = result.report
        # Отказ до вызова: резюме не сформировано — потребителю пусто.
        self.assertEqual(result.summary_text, '')
        self.assertEqual(provider.calls, 0)
        self.assertIsInstance(report, GeneratedReport)
        # S-03/FR-9: резюме в payload нет; причина останова — в журнале.
        self.assertNotIn('summary', report.payload)
        self.assertNotIn('llm_summary', report.payload)
        log = report.llm_call
        self.assertEqual(log.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(log.stop_reason, llm_limits.COST_COMPANY)
        self.assertIn('ручная доработка', log.error_message)
        self.assertEqual(log.cost_status, pricing.CostStatus.NOT_APPLICABLE)
        self.assertIsNone(log.cost_est)

    @override_settings(
        AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE,
        AI_LLM_MAX_CALL_COST_USD='1',
    )
    def test_report_post_call_cost_stop_stores_no_summary(self):
        provider = FakeLLMProvider(text='Дорогое резюме')
        result = self._report(provider)
        report = result.report
        self.assertEqual(provider.calls, 1)
        # S-03/FR-9: даже при стопе после вызова текст модели не хранится.
        self.assertNotIn('summary', report.payload)
        self.assertNotIn('llm_summary', report.payload)
        self.assertNotIn(
            'Дорогое резюме',
            json.dumps(report.payload, ensure_ascii=False),
        )
        # Останов по лимиту: результат потребителю не отдаётся — и в
        # транзиентное резюме текст модели не попадает.
        self.assertEqual(result.summary_text, '')
        self.assertEqual(report.llm_call.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(report.llm_call.stop_reason, llm_limits.COST_CALL)
        self.assertIn('ручная доработка', report.llm_call.error_message)
        self.assertEqual(report.llm_call.cost_est, Decimal('4.0000'))
