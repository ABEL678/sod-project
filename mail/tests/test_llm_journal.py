"""Часть Б (аудит п. 25 / Р2): журнал LLM и подтверждение категории.

Проверяется:
- Purpose ``mail_classify`` в журнале вызовов LLM;
- запись LLMCallLog по почте — только метаданные (raw-текста ответа
  в БД нет, правило приватности 357–364);
- поля category_confirmed_by/at: проставляются человеком с правом
  can_change_category, сбрасываются при применении решения модели;
- категория SPAM решением модели не применяется (В12);
- метрика «доля писем без ручной правки категории» (В14).
"""

from datetime import timedelta

from django.utils import timezone

from ai_checks.domain.models import LLMCallLog
from mail.domain.models import IncomingEmail
from mail.domain.services import (
    apply_mail_classification,
    mail_category_manual_stats,
    record_mail_classification,
    reset_category_confirmation,
    set_email_category,
)
from mail.tests.base import MailTestBase


class MailClassificationJournalTests(MailTestBase):
    """Purpose mail_classify и метаданные вызова без raw-текста."""

    def test_purpose_mail_classify_registered(self):
        self.assertIn('mail_classify', LLMCallLog.Purpose.values)

    def test_classification_log_stores_metadata_only(self):
        email, _ = self._create_email('mid-llm-1@example.ru')
        run = record_mail_classification(
            email,
            provider='local-vllm',
            model='qwen2.5-7b',
            latency_ms=1200,
            prompt_tokens=900,
            completion_tokens=40,
            prompt_version='email_classify/v1',
            user=self.mail_operator,
        )
        email.refresh_from_db()
        self.assertEqual(email.llm_run_id, run.pk)
        self.assertEqual(run.purpose, LLMCallLog.Purpose.MAIL_CLASSIFY)
        self.assertEqual(run.prompt_tokens, 900)
        self.assertEqual(run.completion_tokens, 40)
        self.assertEqual(run.latency_ms, 1200)
        # Правило приватности: в журнале нет полей под raw-ответ, тело
        # письма и текст ответа никуда не записаны.
        raw_fields = [
            field.name
            for field in LLMCallLog._meta.get_fields()
            if 'raw' in field.name.lower() or 'response' in field.name.lower()
        ]
        self.assertEqual(raw_fields, [])
        stored = ' '.join(
            str(value) for value in run.__dict__.values() if value is not None
        )
        self.assertNotIn('Прошу предоставить', stored)
        self.assertNotIn(email.body_text, stored)
        self.assertEqual(run.error_message, '')


class CategoryConfirmationTests(MailTestBase):
    """Подтверждение/сброс отметки ручной правки категории."""

    def setUp(self):
        super().setUp()
        self.email, _ = self._create_email('mid-confirm-1@example.ru')

    def test_manual_change_sets_confirmed_fields(self):
        set_email_category(self.mail_operator, self.email.pk, 'IRD_REQUEST', confidence=0.8)
        self.email.refresh_from_db()
        self.assertEqual(self.email.category_confirmed_by, self.mail_operator)
        self.assertIsNotNone(self.email.category_confirmed_at)

    def test_reset_helper_clears_confirmed_fields(self):
        set_email_category(self.mail_operator, self.email.pk, 'INFO')
        self.email.refresh_from_db()
        self.assertIsNotNone(self.email.category_confirmed_by)
        reset_category_confirmation(self.email)
        self.email.refresh_from_db()
        self.assertIsNone(self.email.category_confirmed_by)
        self.assertIsNone(self.email.category_confirmed_at)

    def test_confirmation_refreshed_by_another_human(self):
        set_email_category(self.mail_operator, self.email.pk, 'INFO')
        self.email.refresh_from_db()
        first_at = self.email.category_confirmed_at
        set_email_category(self.gip, self.email.pk, 'INFO')
        self.email.refresh_from_db()
        self.assertEqual(self.email.category_confirmed_by, self.gip)
        self.assertGreaterEqual(self.email.category_confirmed_at, first_at)

    def test_category_change_resets_previous_confirmation(self):
        set_email_category(self.mail_operator, self.email.pk, 'INFO')
        set_email_category(self.gip, self.email.pk, 'CONTRACT')
        self.email.refresh_from_db()
        # Прежнее подтверждение не «переезжает» на новую категорию:
        # отметка принадлежит тому, кто сменил категорию.
        self.assertEqual(self.email.category_confirmed_by, self.gip)
        self.assertEqual(self.email.category, 'CONTRACT')

    def test_model_application_clears_confirmation(self):
        set_email_category(self.mail_operator, self.email.pk, 'INFO')
        run = record_mail_classification(
            self.email, provider='local-vllm', model='qwen2.5-7b',
        )
        apply_mail_classification(
            self.email,
            category='TASK_REQUEST',
            confidence=0.91,
            run=run,
        )
        self.email.refresh_from_db()
        self.assertEqual(self.email.category, 'TASK_REQUEST')
        self.assertIsNone(self.email.category_confirmed_by)
        self.assertIsNone(self.email.category_confirmed_at)
        self.assertEqual(self.email.llm_run_id, run.pk)

    def test_model_cannot_apply_spam(self):
        """В12: автоскрытие письма решением модели запрещено."""
        run = record_mail_classification(
            self.email, provider='local-vllm', model='qwen2.5-7b',
        )
        apply_mail_classification(
            self.email, category='SPAM', confidence=0.99, run=run,
        )
        self.email.refresh_from_db()
        self.assertEqual(self.email.status, IncomingEmail.Status.NEW)
        self.assertIsNone(self.email.category)
        self.assertIsNone(self.email.category_confirmed_by)
        self.assertEqual(self.email.llm_run_id, run.pk)


class ManualCategoryShareTests(MailTestBase):
    """Метрика «доля писем без ручной правки категории» (В14, п. 25)."""

    def setUp(self):
        super().setUp()
        self.manual, _ = self._create_email('mid-share-manual@example.ru')
        self.model, _ = self._create_email('mid-share-model@example.ru')
        self.uncategorized, _ = self._create_email('mid-share-none@example.ru')
        set_email_category(self.mail_operator, self.manual.pk, 'INFO')
        run = record_mail_classification(
            self.model, provider='local-vllm', model='qwen2.5-7b',
        )
        apply_mail_classification(
            self.model, category='DOC_DELIVERY', confidence=0.9, run=run,
        )

    def test_share_counts_only_classified_emails(self):
        stats = mail_category_manual_stats(
            self.company,
            since=timezone.now() - timedelta(days=1),
            until=timezone.now() + timedelta(days=1),
        )
        self.assertEqual(stats['total'], 2)
        self.assertEqual(stats['manual'], 1)
        self.assertEqual(stats['without_manual'], 1)
        self.assertEqual(stats['without_manual_share'], 0.5)

    def test_period_filter_excludes_other_time(self):
        stats = mail_category_manual_stats(
            self.company,
            since=timezone.now() + timedelta(days=1),
            until=timezone.now() + timedelta(days=2),
        )
        self.assertEqual(stats['total'], 0)
        self.assertIsNone(stats['without_manual_share'])
