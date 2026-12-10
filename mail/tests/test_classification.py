"""P-5: LLM-сортировка письма — подсказка, журнал, очередь (Спека P5).

Проверяется:
- подсказка сохраняется отдельно от итоговой категории (модель не
  применяет решение сама — правило 9, В12);
- журнал LLMCallLog: purpose=mail_classify, активная версия промпта
  mail_classify_v4 (v1/v2/v3 сохранены), только метаданные (без тела письма
  и raw-вывода);
- неизвестный код / низкая уверенность / невалидный JSON / сбой модели —
  письмо без подсказки, обработка не падает;
- SPAM — только предложение, применяет человек;
- промпт строится по активному справочнику EmailCategory из БД;
- очередь: конвейер сбора только помечает письмо, LLM в цикле сбора не
  вызывается; разбор очереди — отдельный процесс/задача;
- P-5h: одна повторная попытка при ReadTimeout, попытки видны в журнале;
  при падении вызова письмо связано с ошибочной записью LLMCallLog.
"""

from __future__ import annotations

from unittest import mock

import httpx
from django.conf import settings
from django.test import override_settings

from ai_checks.domain.models import LLMCallLog
from mail.adapters.classify_llm import (
    MAIL_CLASSIFY_RETRY_ATTEMPTS,
    MAIL_CLASSIFY_RETRY_DELAY,
    LocalLLMClassifier,
)
from mail.adapters.null_transport import NullTransport
from mail.domain.classify import (
    MAIL_CLASSIFY_MIN_CONFIDENCE,
    MAIL_CLASSIFY_PROMPT_VERSION,
    MAIL_CLASSIFY_PROMPT_VERSION_V1,
    MAIL_CLASSIFY_PROMPT_VERSION_V2,
    MAIL_CLASSIFY_PROMPT_VERSION_V3,
    MAIL_CLASSIFY_PROMPT_VERSION_V4,
    build_mail_classify_messages,
    classify_email,
    parse_mail_classify_output,
    process_classification_queue,
    schedule_email_classify,
)
from mail.domain.models import EmailCategory, IncomingEmail
from mail.domain.services import (
    active_category_codes,
    fetch_new_emails,
    mail_daily_classification_count,
    set_email_category,
)
from mail.tasks import classify_queued_emails
from mail.tests.base import MailTestBase
from mail.tests.providers import ScriptedProvider


class ClassificationServiceTests(MailTestBase):
    """Подсказка, журнал и устойчивость к «плохим» ответам модели."""

    def test_hint_saved_without_applying_category(self):
        email, _ = self._create_email('mid-p5-hint@example.ru')
        provider = ScriptedProvider([
            {'category': 'IRD_REQUEST', 'confidence': 0.82},
        ])
        outcome = classify_email(email.pk, provider=provider)
        self.assertEqual(outcome.status, 'hinted')
        self.assertEqual(outcome.category, 'IRD_REQUEST')
        email.refresh_from_db()
        # Подсказка — отдельное поле: категория и статус письма не тронуты.
        self.assertEqual(email.suggested_category, 'IRD_REQUEST')
        self.assertAlmostEqual(email.suggested_confidence, 0.82)
        self.assertIsNotNone(email.suggested_at)
        self.assertIsNone(email.category)
        self.assertEqual(email.status, IncomingEmail.Status.NEW)
        # Журнал LLM: purpose/версия промпта/метаданные, ссылка из письма.
        self.assertIsNotNone(email.llm_run_id)
        run = email.llm_run
        self.assertEqual(run.purpose, LLMCallLog.Purpose.MAIL_CLASSIFY)
        self.assertEqual(run.prompt_version, MAIL_CLASSIFY_PROMPT_VERSION)
        self.assertEqual(run.prompt_version, 'mail_classify_v4')
        self.assertEqual(run.provider, 'scripted')
        self.assertEqual(run.model, 'scripted-1')
        self.assertEqual(run.latency_ms, 7)
        self.assertEqual(run.prompt_tokens, 10)
        self.assertEqual(run.completion_tokens, 5)
        self.assertEqual(run.status, LLMCallLog.Status.OK)
        # Запрос — в JSON-режиме (структурированный вывод, Спека P5).
        self.assertTrue(provider.calls[0]['json_mode'])

    def test_prompt_uses_active_categories_from_db(self):
        email, _ = self._create_email('mid-p5-prompt@example.ru')
        provider = ScriptedProvider([{'category': 'INFO', 'confidence': 0.9}])
        classify_email(email.pk, provider=provider)
        system = provider.calls[0]['messages'][0]['content']
        for code in active_category_codes():
            self.assertIn(code, system)
        self.assertEqual(MAIL_CLASSIFY_PROMPT_VERSION, 'mail_classify_v4')
        self.assertEqual(MAIL_CLASSIFY_PROMPT_VERSION_V4, 'mail_classify_v4')
        self.assertEqual(MAIL_CLASSIFY_PROMPT_VERSION_V3, 'mail_classify_v3')
        self.assertEqual(MAIL_CLASSIFY_PROMPT_VERSION_V2, 'mail_classify_v2')
        self.assertEqual(MAIL_CLASSIFY_PROMPT_VERSION_V1, 'mail_classify_v1')
        # v2: различители двух границ из прогона контрольного набора
        # (коды — только для активных категорий).
        self.assertIn('CONTRACT', system)
        self.assertIn('DOC_DELIVERY', system)
        self.assertIn('IRD_REQUEST', system)
        self.assertIn('TASK_REQUEST', system)
        self.assertIn('основной предмет', system)
        self.assertIn('УЖЕ ОФОРМЛЕННЫХ', system)
        # v2: дифференцированная шкала уверенности.
        self.assertIn('1.0 — категория однозначна', system)
        self.assertIn('0.8 — уверен', system)
        self.assertIn('0.6 и ниже — сомнение', system)
        self.assertIn('не выдавай одно и то же значение', system)
        # v3 (P-5f): два якоря на CONTRACT из фактуры ошибок v2.
        self.assertIn('Дополнительные якоря', system)
        self.assertIn('Договор как предмет просьбы', system)
        self.assertIn(
            'даже если письмо сформулировано как просьба или задание',
            system,
        )
        self.assertIn(
            'только когда предмет — производственные работы или их результат',
            system,
        )
        self.assertIn('Финансовые документы договорной линии', system)
        self.assertIn('счёт на оплату', system)
        self.assertIn('«направляем счёт на оплату»', system)
        self.assertIn('«направляем подписанный акт»', system)
        # v4 (P-5g): якорь «реклама и рассылки → SPAM» и граница с INFO.
        self.assertIn('Реклама и рассылки vs целевое уведомление', system)
        self.assertIn('банковские офферы', system)
        self.assertIn('Подпишитесь на дайджест отраслевых новостей', system)
        self.assertIn('«Оформите подписку на дайджест» — SPAM', system)
        self.assertIn('«Срок сдачи раздела АР — 20 декабря» — INFO', system)
        self.assertIn('Массовый оффер без адресата', system)
        # P-5g: температура классификации зафиксирована 0.
        self.assertEqual(settings.MAIL_CLASSIFY_LLM_TEMPERATURE, 0.0)
        self.assertEqual(
            LocalLLMClassifier(base_url='http://local').temperature,
            0.0,
        )
        # Правила Спеки P5: «сомнение — без подсказки», «SPAM — только
        # предложение» заданы в системном промпте явно.
        self.assertIn('без подсказки', system)
        self.assertIn('SPAM — только предложение', system)
        # v1 сохранён: старый промпт по-прежнему собирается по запросу.
        v1_system = build_mail_classify_messages(
            email, version=MAIL_CLASSIFY_PROMPT_VERSION_V1,
        )[0]['content']
        self.assertIn('1. Сомневаешься', v1_system)
        self.assertIn('SPAM — только предложение', v1_system)
        self.assertNotIn('Различай две близкие границы', v1_system)
        self.assertNotEqual(system, v1_system)
        # v2 сохранён: различители/шкала без якорей v3.
        v2_system = build_mail_classify_messages(
            email, version=MAIL_CLASSIFY_PROMPT_VERSION_V2,
        )[0]['content']
        self.assertIn('Различай две близкие границы', v2_system)
        self.assertIn('Шкала уверенности', v2_system)
        self.assertNotIn('Дополнительные якоря', v2_system)
        self.assertNotEqual(system, v2_system)
        # v3 сохранён: CONTRACT-якоря без SPAM-якоря v4.
        v3_system = build_mail_classify_messages(
            email, version=MAIL_CLASSIFY_PROMPT_VERSION_V3,
        )[0]['content']
        self.assertIn('Дополнительные якоря', v3_system)
        self.assertIn('Договор как предмет просьбы', v3_system)
        self.assertNotIn('Реклама и рассылки', v3_system)
        self.assertNotEqual(system, v3_system)
        # Справочник читается из БД: отключённая категория из промпта
        # уходит без релиза (ТЗ 5.2/8.3).
        EmailCategory.objects.filter(code='CONTRACT').update(is_active=False)
        email2, _ = self._create_email('mid-p5-prompt2@example.ru')
        provider2 = ScriptedProvider([{'category': 'INFO', 'confidence': 0.9}])
        classify_email(email2.pk, provider=provider2)
        system2 = provider2.calls[0]['messages'][0]['content']
        self.assertNotIn('CONTRACT', system2)
        self.assertIn('INFO', system2)

    def test_unknown_code_leaves_no_hint(self):
        email, _ = self._create_email('mid-p5-unknown@example.ru')
        provider = ScriptedProvider([
            {'category': 'NO_SUCH_CODE', 'confidence': 0.95},
        ])
        outcome = classify_email(email.pk, provider=provider)
        self.assertEqual(outcome.status, 'unknown_code')
        self.assertIsNone(outcome.category)
        email.refresh_from_db()
        self.assertIsNone(email.suggested_category)
        self.assertIsNone(email.category)
        self.assertEqual(email.status, IncomingEmail.Status.NEW)
        # Вызов всё равно в журнале (метаданные), письмо не упало.
        self.assertEqual(
            LLMCallLog.objects.filter(purpose='mail_classify').count(), 1,
        )

    def test_low_confidence_leaves_no_hint(self):
        email, _ = self._create_email('mid-p5-low@example.ru')
        provider = ScriptedProvider([
            {'category': 'INFO', 'confidence': MAIL_CLASSIFY_MIN_CONFIDENCE - 0.1},
        ])
        outcome = classify_email(email.pk, provider=provider)
        self.assertEqual(outcome.status, 'low_confidence')
        email.refresh_from_db()
        self.assertIsNone(email.suggested_category)
        self.assertIsNone(email.suggested_at)

    def test_invalid_json_leaves_no_hint(self):
        email, _ = self._create_email('mid-p5-json@example.ru')
        provider = ScriptedProvider(['Не могу ответить — нет данных'])
        outcome = classify_email(email.pk, provider=provider)
        self.assertEqual(outcome.status, 'no_category')
        email.refresh_from_db()
        self.assertIsNone(email.suggested_category)
        self.assertEqual(email.status, IncomingEmail.Status.NEW)

    def test_json_in_markdown_fence_is_parsed(self):
        parsed = parse_mail_classify_output(
            '```json\n{"category": " spam ", "confidence": "0,77"}\n```',
        )
        self.assertEqual(parsed['category'], 'SPAM')
        self.assertAlmostEqual(parsed['confidence'], 0.77)

    def test_spam_hint_is_only_suggestion(self):
        """В12: подсказка SPAM не скрывает письмо; применяет человек."""
        email, _ = self._create_email('mid-p5-spam@example.ru')
        provider = ScriptedProvider([{'category': 'SPAM', 'confidence': 0.97}])
        outcome = classify_email(email.pk, provider=provider)
        self.assertEqual(outcome.status, 'hinted')
        email.refresh_from_db()
        self.assertEqual(email.suggested_category, 'SPAM')
        self.assertIsNone(email.category)
        self.assertEqual(email.status, IncomingEmail.Status.NEW)
        # Человек подтверждает SPAM — только теперь письмо скрывается.
        set_email_category(self.mail_operator, email.pk, 'SPAM')
        email.refresh_from_db()
        self.assertEqual(email.status, IncomingEmail.Status.SPAM)
        self.assertEqual(email.category, 'SPAM')
        self.assertEqual(email.category_confirmed_by, self.mail_operator)

    def test_provider_error_is_journaled_and_email_kept(self):
        email, _ = self._create_email('mid-p5-error@example.ru')
        provider = ScriptedProvider([RuntimeError('local model down')])
        outcome = classify_email(email.pk, provider=provider)
        self.assertEqual(outcome.status, 'error')
        email.refresh_from_db()
        self.assertIsNone(email.suggested_category)
        self.assertIsNotNone(email.llm_run_id)
        run = email.llm_run
        self.assertEqual(run.status, LLMCallLog.Status.ERROR)
        self.assertIn('RuntimeError', run.error_message)
        self.assertEqual(run.purpose, LLMCallLog.Purpose.MAIL_CLASSIFY)

    def test_no_provider_configured_keeps_email_untouched(self):
        email, _ = self._create_email('mid-p5-noprovider@example.ru')
        with override_settings(MAIL_CLASSIFY_LLM_BASE_URL=''):
            outcome = classify_email(email.pk)
        self.assertEqual(outcome.status, 'no_provider')
        email.refresh_from_db()
        self.assertIsNone(email.suggested_category)
        self.assertEqual(
            LLMCallLog.objects.filter(purpose='mail_classify').count(), 0,
        )

    def test_journal_has_no_mail_body_or_raw_output(self):
        email, _ = self._create_email(
            'mid-p5-private@example.ru',
            body_text='Секретное тело письма заказчика',
        )
        provider = ScriptedProvider([
            {'category': 'TASK_REQUEST', 'confidence': 0.9},
        ])
        classify_email(email.pk, provider=provider)
        run = LLMCallLog.objects.get(purpose='mail_classify')
        stored = ' '.join(
            str(value) for value in run.__dict__.values() if value is not None
        )
        self.assertNotIn('Секретное тело письма', stored)
        raw_fields = [
            field.name
            for field in LLMCallLog._meta.get_fields()
            if 'raw' in field.name.lower() or 'response' in field.name.lower()
        ]
        self.assertEqual(raw_fields, [])


class ClassificationQueueTests(MailTestBase):
    """Очередь: конвейер сбора только ставит письмо, LLM — не в сборе."""

    def test_schedule_sets_flag_and_does_not_call_llm(self):
        email, _ = self._create_email('mid-p5-queue@example.ru')
        with mock.patch(
            'mail.domain.classify.classify_email',
            side_effect=AssertionError('LLM вызвана синхронно в постановке'),
        ):
            self.assertTrue(schedule_email_classify(email.pk))
        email.refresh_from_db()
        self.assertIsNotNone(email.classification_queued_at)
        first_queued_at = email.classification_queued_at
        # Идемпотентно: повторная постановка не переписывает отметку.
        self.assertTrue(schedule_email_classify(email.pk))
        email.refresh_from_db()
        self.assertEqual(email.classification_queued_at, first_queued_at)

    def test_fetch_cycle_queues_new_emails_without_llm(self):
        raws = [
            self._raw('mid-p5-fetch-1@example.ru'),
            self._raw('mid-p5-fetch-2@example.ru'),
        ]
        with mock.patch(
            'mail.domain.classify.classify_email',
            side_effect=AssertionError('LLM вызвана в цикле сбора'),
        ):
            report = fetch_new_emails(
                self.account.pk, transport=NullTransport(inbox=raws),
            )
        self.assertEqual(report['created'], 2)
        self.assertEqual(report['queued'], 2)
        queued = IncomingEmail.objects.filter(
            email_account=self.account,
            classification_queued_at__isnull=False,
        )
        self.assertEqual(queued.count(), 2)
        # Подсказок нет: разбор очереди — не в цикле сбора.
        self.assertFalse(queued.exclude(suggested_category__isnull=True).exists())

    def test_process_queue_classifies_and_clears_flag(self):
        email, _ = self._create_email('mid-p5-proc@example.ru')
        schedule_email_classify(email.pk)
        provider = ScriptedProvider([
            {'category': 'DOC_DELIVERY', 'confidence': 0.88},
        ])
        counts = process_classification_queue(provider=provider)
        self.assertEqual(counts['processed'], 1)
        self.assertEqual(counts['hinted'], 1)
        self.assertEqual(counts['remaining'], 0)
        email.refresh_from_db()
        self.assertEqual(email.suggested_category, 'DOC_DELIVERY')
        self.assertIsNone(email.classification_queued_at)

    def test_queue_accumulates_when_model_not_configured(self):
        email, _ = self._create_email('mid-p5-accum@example.ru')
        schedule_email_classify(email.pk)
        with override_settings(MAIL_CLASSIFY_LLM_BASE_URL=''):
            counts = process_classification_queue()
        self.assertEqual(counts['processed'], 1)
        self.assertEqual(counts['skipped'], 1)
        self.assertEqual(counts['remaining'], 1)
        email.refresh_from_db()
        self.assertIsNotNone(email.classification_queued_at)
        self.assertIsNone(email.suggested_category)

    def test_queue_keeps_message_on_provider_error(self):
        email, _ = self._create_email('mid-p5-errqueue@example.ru')
        schedule_email_classify(email.pk)
        counts = process_classification_queue(
            provider=ScriptedProvider([RuntimeError('down')]),
        )
        self.assertEqual(counts['errors'], 1)
        self.assertEqual(counts['remaining'], 1)
        email.refresh_from_db()
        self.assertIsNotNone(email.classification_queued_at)

    def test_queue_respects_time_budget(self):
        """Тик ограничен бюджетом времени (модель может отвечать до 30 с)."""
        emails = [
            self._create_email(f'mid-p5-budget-{index}@example.ru')[0]
            for index in range(3)
        ]
        for email in emails:
            schedule_email_classify(email.pk)
        counts = process_classification_queue(
            provider=ScriptedProvider([]), time_budget=0,
        )
        self.assertEqual(counts['processed'], 0)
        self.assertEqual(counts['remaining'], 3)

    def test_beat_task_processes_queue(self):
        email, _ = self._create_email('mid-p5-beat@example.ru')
        schedule_email_classify(email.pk)
        with override_settings(MAIL_CLASSIFY_LLM_BASE_URL=''):
            result = classify_queued_emails()
        self.assertEqual(result['processed'], 1)
        self.assertEqual(result['remaining'], 1)
        email.refresh_from_db()
        self.assertIsNotNone(email.classification_queued_at)

class ClassificationRetryTests(MailTestBase):
    """P-5h: одна повторная попытка при ReadTimeout/сбое связи."""

    def test_transient_timeout_is_retried_and_hint_saved(self):
        email, _ = self._create_email('mid-p5-retry-ok@example.ru')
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
        email.refresh_from_db()
        self.assertEqual(email.suggested_category, 'INFO')
        self.assertEqual(email.status, IncomingEmail.Status.NEW)
        runs = list(
            LLMCallLog.objects
            .filter(purpose=LLMCallLog.Purpose.MAIL_CLASSIFY)
            .order_by('pk')
        )
        self.assertEqual(len(runs), 2)
        self.assertEqual(runs[0].status, LLMCallLog.Status.ERROR)
        self.assertIn('attempt 1/2', runs[0].error_message)
        self.assertEqual(runs[1].status, LLMCallLog.Status.OK)
        # Письмо связано с итоговой (успешной) записью журнала.
        self.assertEqual(email.llm_run_id, runs[1].pk)
        # Ровно одна повторная попытка, пауза 2–3 с.
        self.assertEqual(MAIL_CLASSIFY_RETRY_ATTEMPTS, 2)
        self.assertGreaterEqual(MAIL_CLASSIFY_RETRY_DELAY, 2)
        self.assertLessEqual(MAIL_CLASSIFY_RETRY_DELAY, 3)

    def test_both_timeouts_fail_without_hint_and_email_linked(self):
        email, _ = self._create_email('mid-p5-retry-fail@example.ru')
        provider = ScriptedProvider([
            httpx.ReadTimeout('first timeout'),
            httpx.ReadTimeout('second timeout'),
        ])
        with mock.patch(
            'mail.adapters.classify_llm.MAIL_CLASSIFY_RETRY_DELAY', 0,
        ):
            outcome = classify_email(email.pk, provider=provider)

        self.assertEqual(outcome.status, 'error')
        self.assertIn('RuntimeError', outcome.error)
        email.refresh_from_db()
        self.assertIsNone(email.suggested_category)
        self.assertIsNone(email.suggested_confidence)
        self.assertEqual(email.status, IncomingEmail.Status.NEW)
        runs = list(
            LLMCallLog.objects
            .filter(purpose=LLMCallLog.Purpose.MAIL_CLASSIFY)
            .order_by('pk')
        )
        self.assertEqual(len(runs), 2)
        self.assertEqual(
            [run.status for run in runs],
            [LLMCallLog.Status.ERROR, LLMCallLog.Status.ERROR],
        )
        self.assertIn('attempt 1/2', runs[0].error_message)
        self.assertIn('attempt 2/2', runs[1].error_message)
        # P-5h: связь письма с журналом есть и при падении вызова.
        self.assertEqual(email.llm_run_id, runs[1].pk)
        self.assertEqual(email.llm_run.status, LLMCallLog.Status.ERROR)

class DailyClassificationCountTests(MailTestBase):
    """F-6/P-2-fix-2: публичный счётчик принимает и Company, и pk (N5)."""

    def test_count_accepts_company_object_and_pk(self):
        email, _ = self._create_email('mid-count@example.ru')
        run = LLMCallLog.objects.create(
            provider='test',
            model='test-1',
            purpose=LLMCallLog.Purpose.MAIL_CLASSIFY,
        )
        IncomingEmail.objects.filter(pk=email.pk).update(llm_run=run)

        self.assertEqual(
            mail_daily_classification_count(self.company), 1,
        )
        self.assertEqual(
            mail_daily_classification_count(self.company.pk), 1,
        )
        # Письмо без журнала классификации лимит не расходует.
        self._create_email('mid-count-2@example.ru')
        self.assertEqual(
            mail_daily_classification_count(self.company), 1,
        )
