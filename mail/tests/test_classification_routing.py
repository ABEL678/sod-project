"""S-33 MAJOR-1: классификация почты идёт через routed-слой (local-контур).

Production-путь (provider не передан) маршрутизируется через
``route_for_plain_call(purpose='mail_classification', provider='local-vllm')``:
дефолтная локальная модель зарегистрирована в реестре; неизвестная модель —
отказ до вызова провайдера, без LLMCallLog, письмо остаётся человеку и
возвращается в очередь. Явно переданный провайдер (тесты/команды) — DI-шов.
"""

from __future__ import annotations

from unittest import mock

from django.test import override_settings

from ai_checks.domain.models import LLMCallLog
from mail.domain.classify import (
    classify_email,
    process_classification_queue,
    schedule_email_classify,
)
from mail.tests.base import MailTestBase
from mail.tests.providers import ScriptedProvider


class MailClassifyRoutingTests(MailTestBase):
    def test_default_local_model_is_registered_for_mail_purpose(self):
        email, _ = self._create_email('route-mail-default@example.ru')
        with override_settings(
            MAIL_CLASSIFY_LLM_BASE_URL='',
        ):
            outcome = classify_email(email.pk)
        # маршрут разрешён (local-vllm/локальный контур), фабрика не настроена
        self.assertEqual(outcome.status, 'no_provider')
        self.assertEqual(
            LLMCallLog.objects.filter(purpose='mail_classify').count(), 0,
        )

    @override_settings(
        MAIL_CLASSIFY_LLM_MODEL='unregistered-mail-model',
        MAIL_CLASSIFY_LLM_BASE_URL='',
    )
    def test_unregistered_mail_model_route_denied_before_provider(self):
        email, _ = self._create_email('route-mail-deny@example.ru')
        with mock.patch(
            'mail.adapters.classify_llm.get_mail_classify_provider',
        ) as factory:
            outcome = classify_email(email.pk)
        factory.assert_not_called()
        self.assertEqual(outcome.status, 'route_denied')
        self.assertEqual(outcome.extra['route_reason'], 'model_not_registered')
        self.assertIn('ручная проверка', outcome.error)
        email.refresh_from_db()
        self.assertIsNone(email.suggested_category)
        self.assertIsNone(email.llm_run_id)
        self.assertEqual(
            LLMCallLog.objects.filter(purpose='mail_classify').count(), 0,
        )

    @override_settings(
        MAIL_CLASSIFY_LLM_MODEL='unregistered-mail-model',
        MAIL_CLASSIFY_LLM_BASE_URL='',
    )
    def test_route_denied_is_requeued_for_human(self):
        email, _ = self._create_email('route-mail-queue@example.ru')
        schedule_email_classify(email.pk, enqueue=False)
        counts = process_classification_queue()
        self.assertEqual(counts['processed'], 1)
        self.assertEqual(counts['skipped'], 1)
        self.assertEqual(counts['remaining'], 1)
        email.refresh_from_db()
        self.assertIsNotNone(email.classification_queued_at)
        self.assertIsNone(email.suggested_category)
        self.assertEqual(
            LLMCallLog.objects.filter(purpose='mail_classify').count(), 0,
        )

    @override_settings(
        MAIL_CLASSIFY_LLM_BASE_URL='http://127.0.0.1:9/v1',
    )
    def test_production_path_routes_and_uses_local_provider(self):
        email, _ = self._create_email('route-mail-ok@example.ru')
        provider = ScriptedProvider([
            {'category': 'DOC_DELIVERY', 'confidence': 0.88},
        ])
        with mock.patch(
            'mail.adapters.classify_llm.get_mail_classify_provider',
            return_value=provider,
        ) as factory:
            outcome = classify_email(email.pk)
        factory.assert_called_once_with()
        self.assertEqual(outcome.status, 'hinted')
        self.assertEqual(outcome.category, 'DOC_DELIVERY')
        self.assertEqual(len(provider.calls), 1)
        run = LLMCallLog.objects.get(purpose='mail_classify')
        self.assertEqual(run.status, LLMCallLog.Status.OK)
        self.assertEqual(run.provider, 'scripted')
        email.refresh_from_db()
        self.assertEqual(email.llm_run_id, run.pk)

    @override_settings(
        MAIL_CLASSIFY_LLM_MODEL='unregistered-mail-model',
        MAIL_CLASSIFY_LLM_BASE_URL='',
    )
    def test_explicit_di_provider_still_works_for_commands_and_tests(self):
        email, _ = self._create_email('route-mail-di@example.ru')
        provider = ScriptedProvider([
            {'category': 'DOC_DELIVERY', 'confidence': 0.88},
        ])
        outcome = classify_email(email.pk, provider=provider)
        self.assertEqual(outcome.status, 'hinted')
        self.assertEqual(len(provider.calls), 1)
