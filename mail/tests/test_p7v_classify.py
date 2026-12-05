"""P-7в-fix: устойчивая классификация писем после сбора.

Проверяется:

- задача классификации ставится в Redis/Celery и не теряется, если
  worker/брокер недоступен: отметка ``classification_queued_at`` остаётся
  в БД, письмо без подсказки;
- ошибка LLM (нет ключа/сервис недоступен) — ретрай с логом, письмо
  остаётся без подсказки и возвращается в повторную очередь;
- штатный разбор очереди после восстановления модели даёт подсказку;
- команда ``requeue_mail_classification`` идемпотентна, не дублирует
  очередь и не трогает закрытые/контрольные письма.
"""

from __future__ import annotations

from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from mail.domain.classify import (
    classification_task_retry_policy,
    classify_queued_email_now,
    process_classification_queue,
    schedule_email_classify,
)
from mail.domain.models import IncomingEmail
from mail.domain.services import poll_mailbox
from mail.tests.base import MailTestBase
from mail.tests.providers import ScriptedProvider
from mail.tests.test_p7b_poller import (
    FakeMailboxTransport,
    PollerBase,
    build_eml,
)


class ScheduleDispatchTests(MailTestBase):
    @override_settings(CELERY_TASK_ALWAYS_EAGER=False)
    def test_schedule_sends_task_to_broker(self):
        email, _ = self._create_email('p7v-dispatch@example.ru')
        with mock.patch(
            'mail.tasks.classify_queued_email.delay',
        ) as delay:
            queued = schedule_email_classify(email.pk)

        self.assertTrue(queued)
        delay.assert_called_once_with(email.pk)
        email.refresh_from_db()
        self.assertIsNotNone(email.classification_queued_at)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=False)
    def test_broker_unavailable_keeps_db_queue_and_logs(self):
        email, _ = self._create_email('p7v-broker-down@example.ru')
        with mock.patch(
            'mail.tasks.classify_queued_email.delay',
            side_effect=RuntimeError('redis is down'),
        ):
            with self.assertLogs('mail.domain.classify', level='WARNING') as logs:
                queued = schedule_email_classify(email.pk)

        self.assertTrue(queued)
        email.refresh_from_db()
        self.assertIsNotNone(email.classification_queued_at)
        self.assertIn('остаётся в очереди БД', '\n'.join(logs.output))

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_eager_mode_does_not_call_model_synchronously(self):
        email, _ = self._create_email('p7v-eager@example.ru')
        with mock.patch(
            'mail.tasks.classify_queued_email.delay',
        ) as delay:
            schedule_email_classify(email.pk)

        delay.assert_not_called()
        email.refresh_from_db()
        self.assertIsNotNone(email.classification_queued_at)

    def test_schedule_is_idempotent_and_does_not_duplicate_task(self):
        email, _ = self._create_email('p7v-idempotent@example.ru')
        with mock.patch(
            'mail.tasks.classify_queued_email.delay',
        ) as delay, override_settings(CELERY_TASK_ALWAYS_EAGER=False):
            self.assertTrue(schedule_email_classify(email.pk))
            self.assertTrue(schedule_email_classify(email.pk))

        delay.assert_called_once_with(email.pk)


class PollClassificationQueueTests(PollerBase):
    @override_settings(CELERY_TASK_ALWAYS_EAGER=False)
    def test_poll_keeps_email_queued_when_worker_unavailable(self):
        transport = FakeMailboxTransport([
            [type('M', (), {
                'uid': 1,
                'raw_bytes': build_eml(message_id='<p7v-worker@example.ru>'),
            })()],
        ])
        with mock.patch(
            'mail.tasks.classify_queued_email.delay',
            side_effect=RuntimeError('worker down'),
        ):
            report = poll_mailbox(
                self.mailbox.pk, transport=transport, classify=True,
            )

        self.assertEqual(report['created'], 1)
        email = IncomingEmail.objects.get(
            message_id='<p7v-worker@example.ru>',
        )
        self.assertIsNotNone(email.classification_queued_at)
        self.assertIsNone(email.suggested_category)


class LlmErrorRetryTests(MailTestBase):
    def _queued_email(self, message_id: str):
        email, _ = self._create_email(message_id)
        self.assertTrue(schedule_email_classify(email.pk, enqueue=False))
        email.refresh_from_db()
        return email

    def test_llm_error_keeps_email_without_hint_and_requeues(self):
        email = self._queued_email('p7v-llm-error@example.ru')
        provider = ScriptedProvider([RuntimeError('LLM service down')])

        with self.assertLogs('mail.domain.classify', level='WARNING') as logs:
            result = classify_queued_email_now(email.pk, provider=provider)

        self.assertEqual(result['status'], 'error')
        self.assertTrue(result['retry'])
        email.refresh_from_db()
        self.assertIsNone(email.suggested_category)
        self.assertIsNotNone(email.classification_queued_at)
        self.assertIsNotNone(email.llm_run_id)
        self.assertIn('возвращено в очередь', '\n'.join(logs.output))

        # Модель восстановилась — повторная попытка даёт подсказку.
        good = ScriptedProvider([
            {'category': 'TASK_REQUEST', 'confidence': 0.91},
        ])
        second = classify_queued_email_now(email.pk, provider=good)
        self.assertEqual(second['status'], 'hinted')
        email.refresh_from_db()
        self.assertEqual(email.suggested_category, 'TASK_REQUEST')
        self.assertIsNone(email.classification_queued_at)

    @override_settings(MAIL_CLASSIFY_LLM_BASE_URL='')
    def test_no_provider_keeps_email_queued_without_hint(self):
        email = self._queued_email('p7v-no-provider@example.ru')

        with self.assertLogs('mail.domain.classify', level='WARNING') as logs:
            result = classify_queued_email_now(email.pk)

        self.assertEqual(result['status'], 'no_provider')
        self.assertTrue(result['retry'])
        email.refresh_from_db()
        self.assertIsNone(email.suggested_category)
        self.assertIsNotNone(email.classification_queued_at)
        self.assertIn('модель недоступна', '\n'.join(logs.output))

    def test_process_queue_retries_after_error_then_hints(self):
        email = self._queued_email('p7v-queue@example.ru')
        error_provider = ScriptedProvider([RuntimeError('LLM down')])

        first = process_classification_queue(limit=5, provider=error_provider)

        self.assertEqual(first['errors'], 1)
        self.assertGreaterEqual(first['remaining'], 1)
        email.refresh_from_db()
        self.assertIsNone(email.suggested_category)
        self.assertIsNotNone(email.classification_queued_at)

        good = ScriptedProvider([{'category': 'INFO', 'confidence': 0.75}])
        second = process_classification_queue(limit=5, provider=good)

        self.assertEqual(second['hinted'], 1)
        email.refresh_from_db()
        self.assertEqual(email.suggested_category, 'INFO')
        self.assertIsNone(email.classification_queued_at)

    @override_settings(
        MAIL_CLASSIFY_TASK_MAX_RETRIES=5,
        MAIL_CLASSIFY_TASK_RETRY_DELAY=7,
    )
    def test_retry_policy_reads_settings(self):
        self.assertEqual(classification_task_retry_policy(), (5, 7))


class RequeueCommandTests(MailTestBase):
    def test_command_queues_only_emails_without_hint_and_is_idempotent(self):
        plain, _ = self._create_email('p7v-cmd-a@example.ru')
        hinted, _ = self._create_email('p7v-cmd-b@example.ru')
        hinted.suggested_category = 'INFO'
        hinted.save(update_fields=['suggested_category'])
        spam, _ = self._create_email('p7v-cmd-spam@example.ru')
        spam.status = IncomingEmail.Status.SPAM
        spam.save(update_fields=['status'])

        out = StringIO()
        call_command(
            'requeue_mail_classification', '--no-dispatch', stdout=out,
        )
        plain.refresh_from_db()
        hinted.refresh_from_db()
        spam.refresh_from_db()
        self.assertIsNotNone(plain.classification_queued_at)
        self.assertIsNone(hinted.classification_queued_at)
        self.assertIsNone(spam.classification_queued_at)
        self.assertIn('Поставлено в очередь: 1', out.getvalue())

        # Повторный запуск не дублирует очередь.
        out2 = StringIO()
        call_command(
            'requeue_mail_classification', '--no-dispatch', stdout=out2,
        )
        plain.refresh_from_db()
        self.assertIsNotNone(plain.classification_queued_at)
        self.assertIn('Поставлено в очередь: 0', out2.getvalue())

    def test_command_dry_run_changes_nothing(self):
        email, _ = self._create_email('p7v-cmd-dry@example.ru')

        out = StringIO()
        call_command(
            'requeue_mail_classification', '--dry-run', stdout=out,
        )

        email.refresh_from_db()
        self.assertIsNone(email.classification_queued_at)
        self.assertIn('будет поставлено', out.getvalue())

    def test_command_limit(self):
        for index in range(3):
            self._create_email(f'p7v-cmd-limit-{index}@example.ru')

        call_command(
            'requeue_mail_classification', '--limit', '2', '--no-dispatch',
        )

        self.assertEqual(
            IncomingEmail.objects.filter(
                classification_queued_at__isnull=False,
            ).count(),
            2,
        )
