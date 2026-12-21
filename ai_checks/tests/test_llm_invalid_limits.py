"""MINOR-2 (ревью MPI wave 0): некорректные лимиты — fail-closed.

Отрицательное, NaN/Inf или нечисловое значение любой из четырёх настроек
лимитов — невалидная конфигурация: ERROR в лог, ``invalid_settings`` в
``LLMLimits``, отказ до провайдера (``stop_reason='invalid_limit'``) во
всех трёх контурах (RAG, отчёт, почта — почта в
``mail.tests.test_llm_accounting``). ``0``/пусто — по-прежнему «лимит не
задан»; валидный положительный лимит работает как прежде.
"""

from __future__ import annotations

import importlib.util
import itertools
import json
import os
import warnings
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from ai_checks.domain import llm_limits, pricing
from ai_checks.domain.models import (
    InternalChunk,
    InternalDocument,
    LLMCallLog,
)
from ai_checks.domain.services import generate_gip_report, rag_answer
from ai_checks.tests.mocks import MockEmbeddingService, MockVectorBackend
from ai_checks.tests.test_llm_accounting import (
    FAKE_PRICE_TABLE,
    FakeLLMProvider,
)
from storage.domain.models import (
    Company,
    Document,
    Project,
    Section,
)

# Имена четырёх env-настроек лимитов — для probe-исполнения settings.py.
LIMIT_ENV_NAMES = (
    llm_limits.SETTING_CALL_COST,
    llm_limits.SETTING_COMPANY_COST,
    llm_limits.SETTING_CALL_DURATION,
    llm_limits.SETTING_COMPANY_DURATION,
)
_SETTINGS_PROBE_SEQ = itertools.count()


def _exec_settings_with_limit_env(values: dict[str, str]):
    """Исполнить ``sod_core/settings.py`` под управляемым окружением лимитов.

    Реальный путь env → settings.py → значение настройки: внешние
    ``AI_LLM_MAX_*`` игнорируются (снимаются), применяются только ``values``.
    Отдельный экземпляр модуля не меняет ``django.conf.settings`` процесса.
    """
    settings_path = Path(settings.BASE_DIR) / 'sod_core' / 'settings.py'
    spec = importlib.util.spec_from_file_location(
        f'sod_core_settings_llm_limit_probe_{next(_SETTINGS_PROBE_SEQ)}',
        settings_path,
    )
    module = importlib.util.module_from_spec(spec)
    probe_env = {'DJANGO_DEBUG': 'True'}
    if not os.environ.get('POSTGRES_DB'):
        probe_env['POSTGRES_DB'] = 'settings-probe'
    with mock.patch.dict(os.environ, probe_env, clear=False):
        for name in LIMIT_ENV_NAMES:
            os.environ.pop(name, None)
        os.environ.update(values)
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            spec.loader.exec_module(module)
    return module


class InvalidLimitSettingsUnitTests(SimpleTestCase):
    SETTINGS_KEYS = {
        'call_cost': (
            llm_limits.SETTING_CALL_COST, 'max_call_cost_usd',
        ),
        'company_cost': (
            llm_limits.SETTING_COMPANY_COST, 'max_company_daily_cost_usd',
        ),
        'call_duration': (
            llm_limits.SETTING_CALL_DURATION, 'max_call_duration_seconds',
        ),
        'company_duration': (
            llm_limits.SETTING_COMPANY_DURATION,
            'max_company_daily_duration_seconds',
        ),
    }

    def test_invalid_values_are_marked_fail_closed_for_all_four_settings(self):
        for key, (setting_name, attr) in self.SETTINGS_KEYS.items():
            for bad in ('-1', 'abc', 'nan', 'inf', '-inf', 'NaN', 'Infinity'):
                with self.subTest(key=key, value=bad):
                    with self.assertLogs(
                        'ai_checks.domain.llm_limits', level='ERROR',
                    ):
                        limits = llm_limits.resolve_limits({key: bad})
                    self.assertTrue(limits.has_invalid)
                    self.assertFalse(limits.is_empty)
                    self.assertEqual(limits.invalid_settings, (setting_name,))
                    self.assertIsNone(getattr(limits, attr))
                    violation = llm_limits._pre_call_violation(
                        limits, provider='fake-llm', model='fake-model',
                    )
                    self.assertIsNotNone(violation)
                    self.assertEqual(violation.code, llm_limits.INVALID_LIMIT)
                    self.assertIn('Некорректный лимит', violation.message)
                    self.assertIn(setting_name, violation.message)
                    post = llm_limits._post_call_violation(
                        limits,
                        elapsed_ms=1,
                        cost_est=None,
                        cost_status=pricing.CostStatus.UNKNOWN,
                        provider='fake-llm',
                        model='fake-model',
                    )
                    self.assertEqual(post.code, llm_limits.INVALID_LIMIT)

    def test_valid_positive_limits_still_work(self):
        limits = llm_limits.resolve_limits({
            'call_cost': '0.5',
            'company_cost': '10',
            'call_duration': '2.5',
            'company_duration': '60',
        })
        self.assertFalse(limits.has_invalid)
        self.assertFalse(limits.is_empty)
        self.assertEqual(limits.invalid_settings, ())
        self.assertEqual(limits.max_call_cost_usd, Decimal('0.5'))
        self.assertEqual(limits.max_company_daily_cost_usd, Decimal('10'))
        self.assertEqual(limits.max_call_duration_seconds, 2.5)
        self.assertEqual(limits.max_company_daily_duration_seconds, 60.0)

    def test_zero_and_empty_limit_means_unset(self):
        limits = llm_limits.resolve_limits({
            'call_cost': 0,
            'company_cost': '',
            'call_duration': '  ',
            'company_duration': None,
        })
        self.assertTrue(limits.is_empty)
        self.assertFalse(limits.has_invalid)
        self.assertEqual(limits.invalid_settings, ())
        self.assertIsNone(llm_limits._pre_call_violation(
            limits, provider='fake-llm', model='fake-model',
        ))

    @override_settings(AI_LLM_MAX_CALL_COST_USD='-1')
    def test_pre_post_and_retry_public_checks_reject_invalid_limit(self):
        with self.assertLogs('ai_checks.domain.llm_limits', level='ERROR'):
            pre = llm_limits.pre_call_violation(
                provider='fake-llm', model='fake-model',
            )
        self.assertEqual(pre.code, llm_limits.INVALID_LIMIT)
        self.assertIn('Некорректный лимит', pre.message)
        post = llm_limits.post_call_violation(
            None,
            elapsed_ms=1,
            provider='fake-llm',
            model='fake-model',
        )
        self.assertEqual(post.code, llm_limits.INVALID_LIMIT)
        retry = llm_limits.retry_violation(
            provider='fake-llm', model='fake-model', elapsed_ms=0,
        )
        self.assertEqual(retry.code, llm_limits.INVALID_LIMIT)

    @override_settings(AI_LLM_MAX_CALL_COST_USD='-1')
    def test_get_limits_does_not_raise_on_invalid_settings(self):
        # Резолвер не падает: конфигурацию можно прочитать и отклонить вызов.
        with self.assertLogs('ai_checks.domain.llm_limits', level='ERROR'):
            limits = llm_limits.get_llm_limits()
        self.assertTrue(limits.has_invalid)
        self.assertEqual(
            limits.invalid_settings, (llm_limits.SETTING_CALL_COST,),
        )


class EnvLimitSettingsProbeTests(SimpleTestCase):
    """R-MAJOR-1: лимиты, заданные через env, не теряют невалидное значение.

    Проверяется реальная цепочка env → ``sod_core/settings.py`` → значение
    настройки → ``resolve_limits``/``_pre_call_violation`` (не только разбор
    готовых float). ``env_float`` больше не используется: опечатка не
    превращается в 0.0 («лимит не задан»), а помечается ``invalid_settings``.
    """

    SETTINGS_KEYS = InvalidLimitSettingsUnitTests.SETTINGS_KEYS
    DECIMAL_KEYS = {'call_cost', 'company_cost'}

    def _limits_from_module(self, module):
        return llm_limits.resolve_limits({
            key: getattr(module, setting_name)
            for key, (setting_name, _attr) in self.SETTINGS_KEYS.items()
        })

    def test_invalid_env_values_fail_closed_for_all_four_settings(self):
        for key, (setting_name, attr) in self.SETTINGS_KEYS.items():
            for bad in ('abc', '0,5', '-1', 'nan', 'inf'):
                with self.subTest(key=key, value=bad):
                    module = _exec_settings_with_limit_env({setting_name: bad})
                    self.assertEqual(getattr(module, setting_name), bad)
                    with self.assertLogs(
                        'ai_checks.domain.llm_limits', level='ERROR',
                    ):
                        limits = self._limits_from_module(module)
                    self.assertTrue(limits.has_invalid)
                    self.assertFalse(limits.is_empty)
                    self.assertEqual(limits.invalid_settings, (setting_name,))
                    self.assertIsNone(getattr(limits, attr))
                    violation = llm_limits._pre_call_violation(
                        limits, provider='fake-llm', model='fake-model',
                    )
                    self.assertEqual(violation.code, llm_limits.INVALID_LIMIT)
                    self.assertIn(setting_name, violation.message)

    def test_empty_zero_and_unset_env_mean_limit_not_set(self):
        for key, (setting_name, attr) in self.SETTINGS_KEYS.items():
            for raw in ('', '0', None):
                with self.subTest(key=key, value=raw):
                    module = _exec_settings_with_limit_env(
                        {} if raw is None else {setting_name: raw},
                    )
                    expected = '' if raw is None else raw
                    self.assertEqual(getattr(module, setting_name), expected)
                    limits = self._limits_from_module(module)
                    self.assertFalse(limits.has_invalid)
                    self.assertTrue(limits.is_empty)
                    self.assertIsNone(getattr(limits, attr))
                    self.assertIsNone(llm_limits._pre_call_violation(
                        limits, provider='fake-llm', model='fake-model',
                    ))

    def test_valid_env_values_become_limits(self):
        for key, (setting_name, attr) in self.SETTINGS_KEYS.items():
            for raw, expected in (
                ('1.5', Decimal('1.5')),
                ('0.25', Decimal('0.25')),
            ):
                with self.subTest(key=key, value=raw):
                    module = _exec_settings_with_limit_env({setting_name: raw})
                    self.assertEqual(getattr(module, setting_name), raw)
                    limits = self._limits_from_module(module)
                    self.assertFalse(limits.has_invalid)
                    self.assertFalse(limits.is_empty)
                    value = getattr(limits, attr)
                    if key in self.DECIMAL_KEYS:
                        self.assertEqual(value, expected)
                    else:
                        self.assertEqual(value, float(expected))


@override_settings(AI_GIGACHAT_AUTH_KEY='')
class RagInvalidLimitIntegrationTests(TestCase):
    DIM = 1024

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='inv_rag_user', email='inv_rag@example.com',
            password='TestPass123',
        )
        self.company = Company.objects.create(name='Компания RAG-инвалид')
        self.project = Project.objects.create(
            company=self.company, code='INV-R1', name='Проект RAG-инвалид',
            status='active', created_by=self.user,
        )
        self.section = Section.objects.create(
            project=self.project, code='АР', name='Архитектура', order=1,
        )
        document = Document.objects.create(
            project=self.project, section=self.section,
            code='INV-R1-DOC', name='Источник RAG',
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

    @override_settings(
        AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE,
        AI_LLM_MAX_CALL_COST_USD='-1',
    )
    def test_rag_invalid_limit_is_rejected_before_provider(self):
        provider = FakeLLMProvider()
        with self.assertLogs('ai_checks.domain.llm_limits', level='ERROR'):
            result = rag_answer(
                self.question,
                project_id=self.project.pk,
                embedding_service=self.embedding,
                vector_backend=self.backend,
                llm_provider=provider,
            )
        self.assertEqual(provider.calls, 0)
        self.assertIn('Ответ ИИ остановлен', result['answer'])
        self.assertIn('Некорректный лимит', result['answer'])
        log = LLMCallLog.objects.get(purpose=LLMCallLog.Purpose.RAG_ANSWER)
        self.assertEqual(log.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(log.stop_reason, llm_limits.INVALID_LIMIT)
        self.assertIn('Некорректный лимит', log.error_message)
        self.assertIsNone(log.cost_est)
        self.assertEqual(log.cost_status, pricing.CostStatus.NOT_APPLICABLE)

    def test_rag_invalid_env_limit_is_rejected_before_provider(self):
        # Реальный env 'abc' → settings.py → значение настройки → runtime
        # pre-call: провайдер не вызывается, в журнале stopped/invalid_limit.
        module = _exec_settings_with_limit_env({
            llm_limits.SETTING_COMPANY_COST: 'abc',
        })
        env_settings = {
            name: getattr(module, name) for name in LIMIT_ENV_NAMES
        }
        provider = FakeLLMProvider()
        with self.assertLogs('ai_checks.domain.llm_limits', level='ERROR'):
            with override_settings(
                AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE, **env_settings,
            ):
                result = rag_answer(
                    self.question,
                    project_id=self.project.pk,
                    embedding_service=self.embedding,
                    vector_backend=self.backend,
                    llm_provider=provider,
                )
        self.assertEqual(provider.calls, 0)
        self.assertIn('Ответ ИИ остановлен', result['answer'])
        self.assertIn('Некорректный лимит', result['answer'])
        log = LLMCallLog.objects.get(purpose=LLMCallLog.Purpose.RAG_ANSWER)
        self.assertEqual(log.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(log.stop_reason, llm_limits.INVALID_LIMIT)
        self.assertIn(llm_limits.SETTING_COMPANY_COST, log.error_message)
        self.assertIsNone(log.cost_est)
        self.assertEqual(log.cost_status, pricing.CostStatus.NOT_APPLICABLE)


@override_settings(AI_GIGACHAT_AUTH_KEY='')
class GipReportInvalidLimitIntegrationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(
            username='inv_report_user', email='inv_rep@example.com',
            password='TestPass123',
        )
        self.company = Company.objects.create(name='Компания отчёта-инвалид')
        self.project = Project.objects.create(
            company=self.company, code='INV-G1', name='Проект отчёта-инвалид',
            status='active', created_by=self.user,
        )

    @override_settings(
        AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE,
        AI_LLM_MAX_CALL_DURATION_SECONDS='inf',
    )
    def test_report_invalid_limit_is_rejected_before_provider(self):
        provider = FakeLLMProvider(text='Не должно попасть в отчёт')
        today = timezone.localdate()
        with self.assertLogs('ai_checks.domain.llm_limits', level='ERROR'):
            result = generate_gip_report(
                self.project, today, today, self.user,
                llm_provider=provider,
            )
        report = result.report
        self.assertEqual(provider.calls, 0)
        # S-03/FR-9: резюме модели (и заглушки) в payload не хранятся;
        # причина отказа — в метаданных журнала llm_call.
        # Вариант A: при отказе резюме не сформировано — пустая строка
        # (причина в llm_call, в UI — безопасная подпись invalid_limit).
        self.assertEqual(result.summary_text, '')
        self.assertNotIn('summary', report.payload)
        self.assertNotIn('llm_summary', report.payload)
        self.assertNotIn(
            'Не должно попасть в отчёт',
            json.dumps(report.payload, ensure_ascii=False),
        )
        log = report.llm_call
        self.assertEqual(log.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(log.stop_reason, llm_limits.INVALID_LIMIT)
        self.assertIn('Некорректный лимит', log.error_message)
        self.assertIsNone(log.cost_est)
        self.assertEqual(log.cost_status, pricing.CostStatus.NOT_APPLICABLE)
