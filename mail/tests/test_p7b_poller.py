"""P-7б: IMAP-поллер рабочих ящиков Mailbox.

Проверяется:

- сбор: письмо создаётся с ``mailbox`` = ящик, ``email_account`` = NULL
  (одна семантика «рабочая переписка» с ручным завозом);
- дедуп по Message-ID при повторном сборе (и при смене UIDVALIDITY);
- инкремент ``last_seen_uid`` и сохранение UIDVALIDITY;
- отложенная классификация: поллер только ставит письмо в очередь P-5
  (``schedule_email_classify``), LLM в цикле не вызывается; разбор —
  ``process_classification_queue``, который уважает суточный лимит
  ``MAIL_CLASSIFY_DAILY_LIMIT`` (сверх лимита письмо остаётся в очереди,
  а не теряется);
- В11: суточный лимит принятых писем — пред-проверка ДО ``fetch_new``
  (без сети) и остановка по ходу цикла, watermark/``last_fetch_at`` не
  двигаются, ящик не отключается;
- классификация при завозе (ручной ``import_eml``) — синхронная, только
  подсказка (В12), журнал LLMCallLog, запись при ошибке модели;
- СПАМ-подсказка не попадает в очередь подтверждения;
- отказоустойчивость: ошибка подключения не роняет задачу, счётчик
  ошибок, отключение ящика по порогу, сброс при успехе;
- видимость поллерных неподтверждённых писем только владельцу;
- обход только активных/настроенных ящиков.
"""

from __future__ import annotations

from django.test import override_settings
from django.utils import timezone

from ai_checks.domain.models import LLMCallLog
from mail.domain.classify import process_classification_queue
from mail.domain.models import IncomingEmail, Mailbox
from mail.domain.services import (
    confirm_email_binding,
    owner_confirmation_queue,
    owner_inbox_emails,
    poll_all_mailboxes,
    poll_mailbox,
    visible_emails,
)
from mail.ports.mail_transport import MailConnectionError
from mail.ports.mailbox_mail import MailboxMessage
from mail.tests.base import MailTestBase
from mail.tests.providers import ScriptedProvider
from storage.domain.models import Project


def build_eml(
    *,
    message_id: str = '<p7b-1@example.ru>',
    subject: str = 'Поручение по объекту «Северный»',
    body: str = 'Прошу выполнить работы. Срок до 20.12.2026.',
    to: str = 'gip@a.example.ru',
) -> bytes:
    """Простое RFC822-письмо для IMAP-поллера."""
    from email.message import EmailMessage

    message = EmailMessage()
    message['Message-ID'] = message_id
    message['Subject'] = subject
    message['From'] = 'Заказчик ООО <zakaz@example.ru>'
    message['To'] = to
    message['Date'] = 'Fri, 05 Dec 2026 10:00:00 +0300'
    message.set_content(body)
    return message.as_bytes()


class FakeMailboxTransport:
    """Подделка IMAP-транспорта поллера (правило 7 Спеки).

    Отдаёт заранее заданные пачки ``MailboxMessage``; ошибка —
    ``MailConnectionError`` без секрета. Watermark эмулируется как у
    боевого адаптера: максимум UID пачки и текущий UIDVALIDITY.
    """

    def __init__(self, batches=None, *, error=None, check_error=None,
                 uidvalidity='777'):
        self.batches = list(batches or [])
        self.error = error
        self.check_error = check_error
        self.uidvalidity = uidvalidity
        self.last_seen_uid = ''
        self.last_uidvalidity = ''
        self.fetch_calls = 0
        self.check_calls = 0

    def fetch_new(self, mailbox):
        self.fetch_calls += 1
        if self.error is not None:
            raise self.error
        batch = self.batches.pop(0) if self.batches else []
        self.last_uidvalidity = self.uidvalidity
        max_uid = int(getattr(mailbox, 'last_seen_uid', 0) or 0)
        for message in batch:
            max_uid = max(max_uid, message.uid)
        # P-2-fix (N6): как боевой адаптер — явный '0' при пустой выдаче,
        # а не '' (иначе сервис не сохранит сброс watermark).
        self.last_seen_uid = str(max_uid)
        return batch

    def check_connection(self, mailbox):
        self.check_calls += 1
        if self.check_error is not None:
            raise self.check_error
        return True


class PollerBase(MailTestBase):
    """Настроенный ящик ГИПа и объект «Северный» (как в P-7а)."""

    def setUp(self):
        super().setUp()
        hermetics = override_settings(MAIL_CLASSIFY_LLM_BASE_URL='')
        hermetics.enable()
        self.addCleanup(hermetics.disable)
        self.gip.email = 'gip@a.example.ru'
        self.gip.save(update_fields=['email'])
        self.object = Project.objects.create(
            company=self.company,
            code='СЕВ-01',
            name='ЖК «Северный»',
            status='active',
            created_by=self.gip,
        )
        self.mailbox = Mailbox.objects.create(
            company=self.company,
            user=self.gip,
            email='gip@a.example.ru',
            display_name='ГИП',
            host='imap.a.example.ru',
            port=993,
            encryption=Mailbox.Encryption.SSL,
            login='gip@a.example.ru',
            secret='mail-pass',
        )

    def _messages(self, *uids_and_ids):
        return [
            MailboxMessage(uid=uid, raw_bytes=build_eml(message_id=mid))
            for uid, mid in uids_and_ids
        ]


class PollerImportTests(PollerBase):
    """Сбор, watermark и дедуп (пп. 2–3 задания)."""

    def test_poll_creates_email_with_mailbox_and_no_account(self):
        transport = FakeMailboxTransport([self._messages(
            (1, '<p7b-a@example.ru>'),
        )])
        report = poll_mailbox(
            self.mailbox.pk, transport=transport, classify=False,
        )
        self.assertFalse(report.get('failed'))
        self.assertEqual(report['created'], 1)
        email = IncomingEmail.objects.get(message_id='<p7b-a@example.ru>')
        self.assertEqual(email.mailbox_id, self.mailbox.pk)
        self.assertIsNone(email.email_account_id)
        self.assertEqual(email.company_id, self.company.pk)
        self.assertEqual(email.to_addresses, ['gip@a.example.ru'])
        self.assertTrue(email.raw_file.name.endswith('.eml'))
        self.assertEqual(report['last_seen_uid'], 1)

    def test_repeated_fetch_does_not_create_duplicate(self):
        transport = FakeMailboxTransport([
            self._messages((1, '<p7b-dup@example.ru>')),
            self._messages((1, '<p7b-dup@example.ru>')),
        ])
        first = poll_mailbox(self.mailbox.pk, transport=transport, classify=False)
        second = poll_mailbox(self.mailbox.pk, transport=transport, classify=False)
        self.assertEqual(first['created'], 1)
        self.assertEqual(second['created'], 0)
        self.assertEqual(second['duplicates'], 1)
        self.assertEqual(
            IncomingEmail.objects.filter(
                message_id='<p7b-dup@example.ru>',
            ).count(),
            1,
        )

    def test_last_seen_uid_increments_between_cycles(self):
        transport = FakeMailboxTransport([
            self._messages(
                (1, '<p7b-u1@example.ru>'),
                (2, '<p7b-u2@example.ru>'),
            ),
            self._messages((3, '<p7b-u3@example.ru>')),
        ])
        poll_mailbox(self.mailbox.pk, transport=transport, classify=False)
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.last_seen_uid, 2)
        self.assertEqual(self.mailbox.uidvalidity, '777')
        self.assertIsNotNone(self.mailbox.last_fetch_at)
        self.assertEqual(self.mailbox.last_fetch_created, 2)

        poll_mailbox(self.mailbox.pk, transport=transport, classify=False)
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.last_seen_uid, 3)

    def test_uidvalidity_change_rescans_but_dedupes(self):
        transport = FakeMailboxTransport([
            self._messages((1, '<p7b-v@example.ru>')),
        ])
        poll_mailbox(self.mailbox.pk, transport=transport, classify=False)
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.uidvalidity, '777')
        # Полная сверка: тот же UID/Message-ID после смены UIDVALIDITY.
        repeat = FakeMailboxTransport(
            [self._messages((1, '<p7b-v@example.ru>'))],
            uidvalidity='888',
        )
        report = poll_mailbox(self.mailbox.pk, transport=repeat, classify=False)
        self.assertEqual(report['created'], 0)
        self.assertEqual(report['duplicates'], 1)
        self.assertEqual(IncomingEmail.objects.count(), 1)
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.uidvalidity, '888')

    def test_disabled_or_unconfigured_mailbox_is_not_polled(self):
        self.mailbox.status = Mailbox.Status.DISABLED
        self.mailbox.save(update_fields=['status'])
        transport = FakeMailboxTransport([])
        reports = poll_all_mailboxes(
            transport=transport, lock_factory=lambda mailbox: _AllowLock(),
        )
        self.assertEqual(transport.fetch_calls, 0)
        self.assertEqual(reports, [])

        self.mailbox.status = Mailbox.Status.ACTIVE
        self.mailbox.host = ''
        self.mailbox.save(update_fields=['status', 'host'])
        reports = poll_all_mailboxes(
            transport=transport, lock_factory=lambda mailbox: _AllowLock(),
        )
        self.assertEqual(transport.fetch_calls, 0)
        self.assertEqual(reports[0].get('reason'), 'not-configured')

    @override_settings(MAIL_DAILY_INCOMING_LIMIT=1)
    def test_daily_incoming_limit_stops_without_watermark(self):
        # Одно письмо компании уже принято сегодня — лимит исчерпан.
        self._create_email('p7b-limit-existing@example.ru')
        messages = self._messages(
            (1, '<p7b-limit1@example.ru>'),
            (2, '<p7b-limit2@example.ru>'),
        )
        report = poll_mailbox(
            self.mailbox.pk,
            transport=FakeMailboxTransport([messages]),
            classify=False,
        )
        self.assertTrue(report['limit_reached'])
        self.assertEqual(report['created'], 0)
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.last_seen_uid, 0)
        self.assertEqual(self.mailbox.uidvalidity, '')
        self.assertEqual(self.mailbox.status, Mailbox.Status.ACTIVE)
        self.assertEqual(self.mailbox.failure_count, 0)
        self.assertIsNone(self.mailbox.last_fetch_at)

        # Лимит восстановлен — письма собираются с прежнего watermark.
        with override_settings(MAIL_DAILY_INCOMING_LIMIT=10):
            report = poll_mailbox(
                self.mailbox.pk,
                transport=FakeMailboxTransport([messages]),
                classify=False,
            )
        self.assertFalse(report['limit_reached'])
        self.assertEqual(report['created'], 2)
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.last_seen_uid, 2)
        self.assertIsNotNone(self.mailbox.last_fetch_at)

    @override_settings(MAIL_DAILY_INCOMING_LIMIT=1)
    def test_limit_precheck_skips_network_and_resumes(self):
        """P-2-fix (N2): исчерпанный лимит — return до fetch_new."""
        # Одно письмо компании уже принято сегодня — лимит исчерпан.
        self._create_email('p7b-limit-pre@example.ru')
        transport = FakeMailboxTransport([
            self._messages((1, '<p7b-pre1@example.ru>')),
        ])
        report = poll_mailbox(self.mailbox.pk, transport=transport)
        self.assertTrue(report['limit_reached'])
        self.assertEqual(report['created'], 0)
        self.assertEqual(transport.fetch_calls, 0)  # сети не было
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.last_seen_uid, 0)
        self.assertEqual(self.mailbox.uidvalidity, '')
        self.assertIsNone(self.mailbox.last_fetch_at)
        self.assertEqual(self.mailbox.status, Mailbox.Status.ACTIVE)
        self.assertEqual(self.mailbox.failure_count, 0)

        # Лимит восстановлен — сбор идёт с прежнего watermark.
        with override_settings(MAIL_DAILY_INCOMING_LIMIT=10):
            report = poll_mailbox(self.mailbox.pk, transport=transport)
        self.assertFalse(report['limit_reached'])
        self.assertEqual(report['created'], 1)
        self.assertEqual(transport.fetch_calls, 1)
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.last_seen_uid, 1)
        self.assertIsNotNone(self.mailbox.last_fetch_at)

    @override_settings(MAIL_DAILY_INCOMING_LIMIT=1)
    def test_limit_mid_cycle_stops_after_created(self):
        """Лимит, исчерпанный по ходу цикла: созданное не откатывается."""
        messages = self._messages(
            (1, '<p7b-mid1@example.ru>'),
            (2, '<p7b-mid2@example.ru>'),
        )
        transport = FakeMailboxTransport([messages, messages])
        report = poll_mailbox(self.mailbox.pk, transport=transport)
        self.assertTrue(report['limit_reached'])
        self.assertEqual(report['created'], 1)
        self.assertEqual(transport.fetch_calls, 1)
        self.mailbox.refresh_from_db()
        # Watermark не сдвинут: письма будут получены следующим циклом.
        self.assertEqual(self.mailbox.last_seen_uid, 0)
        self.assertIsNone(self.mailbox.last_fetch_at)

        with override_settings(MAIL_DAILY_INCOMING_LIMIT=10):
            report = poll_mailbox(self.mailbox.pk, transport=transport)
        self.assertEqual(report['created'], 1)   # второе письмо
        self.assertEqual(report['duplicates'], 1)  # первое уже в реестре
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.last_seen_uid, 2)


    @override_settings(MAIL_DAILY_INCOMING_LIMIT=1)
    def test_limit_precheck_preserves_incident_state(self):
        """F-4: пред-проверка В11 не затирает failure_count/last_error."""
        # Одно письмо компании уже принято сегодня — лимит исчерпан.
        self._create_email('p7b-state-existing@example.ru')
        self.mailbox.failure_count = 2
        self.mailbox.last_error = 'MailConnectionError: down'
        self.mailbox.save(update_fields=['failure_count', 'last_error'])
        transport = FakeMailboxTransport([
            self._messages((1, '<p7b-state@example.ru>')),
        ])
        report = poll_mailbox(
            self.mailbox.pk, transport=transport, classify=False,
        )
        self.assertTrue(report['limit_reached'])
        self.assertEqual(transport.fetch_calls, 0)
        self.mailbox.refresh_from_db()
        # Сетевой попытки не было — состояние инцидента сохранено.
        self.assertEqual(self.mailbox.failure_count, 2)
        self.assertEqual(self.mailbox.last_error, 'MailConnectionError: down')

        # Лимит восстановлен — сбор работает; успех сбрасывает инцидент.
        with override_settings(MAIL_DAILY_INCOMING_LIMIT=10):
            report = poll_mailbox(
                self.mailbox.pk, transport=transport, classify=False,
            )
        self.assertFalse(report['limit_reached'])
        self.assertEqual(report['created'], 1)
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.failure_count, 0)
        self.assertEqual(self.mailbox.last_error, '')

    def test_uidvalidity_saved_only_with_watermark(self):
        """F-6: uidvalidity не сохраняется без watermark (пара не рвётся)."""
        class UidvalidityOnlyTransport(FakeMailboxTransport):
            def fetch_new(self, mailbox):
                self.fetch_calls += 1
                self.last_seen_uid = ''
                self.last_uidvalidity = '999'
                return []

        self.mailbox.uidvalidity = '42'
        self.mailbox.save(update_fields=['uidvalidity'])
        report = poll_mailbox(
            self.mailbox.pk,
            transport=UidvalidityOnlyTransport(),
            classify=False,
        )
        self.assertFalse(report.get('failed'))
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.uidvalidity, '42')
        self.assertEqual(self.mailbox.last_seen_uid, 0)


class PollerClassificationTests(PollerBase):
    """P-7б-fix: поллер только ставит в очередь P-5, разбор — очередь."""

    def test_poller_enqueues_without_llm(self):
        transport = FakeMailboxTransport([
            self._messages((1, '<p7b-cls@example.ru>')),
        ])
        report = poll_mailbox(self.mailbox.pk, transport=transport)
        email = IncomingEmail.objects.get(message_id='<p7b-cls@example.ru>')
        self.assertIsNotNone(email.classification_queued_at)
        self.assertIsNone(email.suggested_category)
        self.assertIsNone(email.llm_run_id)
        self.assertEqual(report['created'], 1)
        self.assertEqual(report['queued'], 1)

    def test_queue_classifies_poller_email(self):
        transport = FakeMailboxTransport([
            self._messages((1, '<p7b-cls2@example.ru>')),
        ])
        poll_mailbox(self.mailbox.pk, transport=transport)
        provider = ScriptedProvider([
            {'category': 'INFO', 'confidence': 0.93},
        ])
        counts = process_classification_queue(provider=provider)
        email = IncomingEmail.objects.get(message_id='<p7b-cls2@example.ru>')
        self.assertEqual(counts['hinted'], 1)
        self.assertEqual(email.suggested_category, 'INFO')
        self.assertIsNotNone(email.suggested_at)
        self.assertEqual(email.category, None)  # В12: модель не применяет
        self.assertEqual(email.status, IncomingEmail.Status.NEW)
        self.assertIsNotNone(email.llm_run_id)
        self.assertEqual(email.llm_run.purpose, LLMCallLog.Purpose.MAIL_CLASSIFY)
        self.assertIsNone(email.classification_queued_at)

    def test_model_error_keeps_email_in_queue(self):
        transport = FakeMailboxTransport([
            self._messages((1, '<p7b-err@example.ru>')),
        ])
        poll_mailbox(self.mailbox.pk, transport=transport)
        counts = process_classification_queue(
            provider=ScriptedProvider([RuntimeError('LLM недоступна')]),
        )
        email = IncomingEmail.objects.get(message_id='<p7b-err@example.ru>')
        self.assertEqual(counts['errors'], 1)
        self.assertIsNone(email.suggested_category)
        self.assertIsNotNone(email.llm_run_id)
        self.assertEqual(email.llm_run.status, LLMCallLog.Status.ERROR)
        # P-5 retry-семантика: письмо осталось в очереди.
        self.assertIsNotNone(email.classification_queued_at)

    @override_settings(MAIL_CLASSIFY_DAILY_LIMIT=1)
    def test_limit_defers_then_next_pass_classifies(self):
        transport = FakeMailboxTransport([self._messages(
            (1, '<p7b-lim1@example.ru>'),
            (2, '<p7b-lim2@example.ru>'),
        )])
        poll_mailbox(self.mailbox.pk, transport=transport)
        counts = process_classification_queue(
            provider=ScriptedProvider([
                {'category': 'INFO', 'confidence': 0.93},
            ]),
        )
        self.assertEqual(counts['processed'], 1)
        self.assertEqual(counts['hinted'], 1)
        self.assertEqual(counts['deferred'], 1)
        self.assertEqual(counts['remaining'], 1)
        first = IncomingEmail.objects.get(message_id='<p7b-lim1@example.ru>')
        second = IncomingEmail.objects.get(message_id='<p7b-lim2@example.ru>')
        self.assertEqual(first.suggested_category, 'INFO')
        self.assertIsNone(second.suggested_category)
        self.assertIsNone(second.llm_run_id)
        self.assertIsNotNone(second.classification_queued_at)

        # Следующие сутки (лимит восстановлен): письмо классифицируется
        # автоматически на следующем проходе очереди.
        with override_settings(MAIL_CLASSIFY_DAILY_LIMIT=2):
            second_counts = process_classification_queue(
                provider=ScriptedProvider([
                    {'category': 'TASK_REQUEST', 'confidence': 0.91},
                ]),
            )
        second.refresh_from_db()
        self.assertEqual(second_counts['hinted'], 1)
        self.assertEqual(second.suggested_category, 'TASK_REQUEST')
        self.assertIsNone(second.classification_queued_at)

    def test_spam_hint_not_in_confirmation_queue(self):
        transport = FakeMailboxTransport([
            self._messages((1, '<p7b-spam@example.ru>')),
        ])
        poll_mailbox(self.mailbox.pk, transport=transport)
        email = IncomingEmail.objects.get(message_id='<p7b-spam@example.ru>')
        # До классификации письмо в очереди (пустая категория) — допустимо.
        self.assertIn(email, list(owner_confirmation_queue(self.gip)))
        process_classification_queue(
            provider=ScriptedProvider([
                {'category': 'SPAM', 'confidence': 0.97},
            ]),
        )
        email.refresh_from_db()
        self.assertEqual(email.suggested_category, 'SPAM')
        # В12: статус spam моделью не применяется.
        self.assertEqual(email.status, IncomingEmail.Status.NEW)
        # SPAM-фильтр срабатывает по факту появления подсказки.
        self.assertNotIn(email, list(owner_confirmation_queue(self.gip)))
        self.assertIn(email, list(owner_inbox_emails(self.gip)))


class PollerResilienceTests(PollerBase):
    """Отказоустойчивость и видимость (пп. 5 задания)."""

    @override_settings(MAIL_MAILBOX_FAILURE_THRESHOLD=2)
    def test_mailbox_disabled_after_threshold(self):
        transport = FakeMailboxTransport(
            error=MailConnectionError('IMAP imap.a.example.ru:993: TimeoutError'),
        )
        first = poll_mailbox(self.mailbox.pk, transport=transport)
        self.assertTrue(first.get('failed'))
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.status, Mailbox.Status.ACTIVE)
        self.assertEqual(self.mailbox.failure_count, 1)

        second = poll_mailbox(self.mailbox.pk, transport=transport)
        self.assertTrue(second.get('failed'))
        self.assertTrue(second.get('disabled'))
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.status, Mailbox.Status.DISABLED)
        self.assertEqual(self.mailbox.failure_count, 2)
        self.assertIn('MailConnectionError', self.mailbox.last_error)
        self.assertNotIn('mail-pass', self.mailbox.last_error)

    def test_unexpected_exception_counts_failure(self):
        transport = FakeMailboxTransport(error=RuntimeError('boom-internal'))
        report = poll_mailbox(self.mailbox.pk, transport=transport)
        self.assertTrue(report.get('failed'))
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.failure_count, 1)
        self.assertIn('RuntimeError', self.mailbox.last_error)
        self.assertIn('непредвиденный сбой', self.mailbox.last_error)
        # Текст исключения (может содержать данные) в last_error не попал.
        self.assertNotIn('boom-internal', self.mailbox.last_error)

    def test_success_resets_failure_state(self):
        self.mailbox.failure_count = 2
        self.mailbox.last_error = 'MailConnectionError: timeout'
        self.mailbox.save(update_fields=['failure_count', 'last_error'])
        transport = FakeMailboxTransport([
            self._messages((1, '<p7b-ok@example.ru>')),
        ])
        report = poll_mailbox(
            self.mailbox.pk, transport=transport, classify=False,
        )
        self.assertFalse(report.get('failed'))
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.failure_count, 0)
        self.assertEqual(self.mailbox.last_error, '')
        self.assertEqual(self.mailbox.last_fetch_created, 1)

    def test_poller_unconfirmed_email_visible_only_to_owner(self):
        transport = FakeMailboxTransport([
            self._messages((1, '<p7b-vis@example.ru>')),
        ])
        poll_mailbox(self.mailbox.pk, transport=transport, classify=False)
        email = IncomingEmail.objects.get(message_id='<p7b-vis@example.ru>')
        self.assertIn(email, list(visible_emails(self.gip)))
        self.assertNotIn(email, list(visible_emails(self.mail_operator)))
        self.assertNotIn(email, list(visible_emails(self.manager)))

        confirm_email_binding(
            self.gip,
            email.pk,
            category='INFO',
            object_id=self.object.pk,
        )
        email.refresh_from_db()
        self.assertIsNotNone(email.binding_confirmed_at)
        self.assertIn(email, list(visible_emails(self.mail_operator)))

    def test_poll_all_skips_locked_and_not_due(self):
        class _Locked:
            def acquire(self):
                return False

            def release(self):
                pass

        self.mailbox.last_fetch_at = timezone.now()
        self.mailbox.save(update_fields=['last_fetch_at'])
        transport = FakeMailboxTransport([])
        reports = poll_all_mailboxes(
            transport=transport, lock_factory=lambda mailbox: _Locked(),
        )
        self.assertEqual(transport.fetch_calls, 0)
        self.assertEqual(reports[0].get('reason'), 'not-due')

        reports = poll_all_mailboxes(
            force=True,
            transport=transport,
            lock_factory=lambda mailbox: _Locked(),
        )
        self.assertEqual(reports[0].get('reason'), 'locked')


class _AllowLock:
    """Лок-заглушка: всегда свободен (тесты без Redis)."""

    def acquire(self):
        return True

    def release(self):
        pass
