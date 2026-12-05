"""P-2: оркестрация сбора — fetch_mail_account / fetch_mail_all,
watermark, счётчики останова, алерты, Celery-задача (eager-режим).
"""

from datetime import timedelta
from unittest import mock

from django.core import mail as django_mail
from django.test import override_settings
from django.utils import timezone

from mail.adapters.local_lock import LocalFetchLock
from mail.adapters.null_transport import NullTransport
from mail.domain.models import EmailAccount, IncomingEmail
from mail.domain.services import (
    MAIL_FETCH_FAILURE_THRESHOLD,
    fetch_mail_account,
    fetch_mail_all,
    stalled_accounts,
)
from mail.ports.mail_transport import MailConnectionError
from mail.tasks import fetch_mail_all as task_fetch_mail_all

from mail.tests.base import MailTestBase


class WatermarkTransport(NullTransport):
    """NullTransport с атрибутами watermark боевого адаптера."""

    def __init__(self, inbox=None, last_seen_uid='', uidvalidity='42'):
        super().__init__(inbox=inbox)
        self.last_seen_uid = last_seen_uid
        self.last_uidvalidity = uidvalidity


class FetchMailAccountTests(MailTestBase):
    """Один цикл сбора ящика: watermark, счётчики, fail-closed."""

    def test_success_updates_watermark_and_counters(self):
        raw = self._raw('mid-wm-1@example.ru')
        transport = WatermarkTransport(inbox=[raw], last_seen_uid='11', uidvalidity='77')
        report = fetch_mail_account(self.account.pk, transport=transport)
        self.assertFalse(report['failed'])
        self.assertEqual(report['fetched'], 1)
        self.account.refresh_from_db()
        self.assertEqual(self.account.last_uid, '11')
        self.assertEqual(self.account.uidvalidity, '77')
        self.assertIsNotNone(self.account.last_fetch_at)
        self.assertEqual(self.account.failure_count, 0)

    def test_watermark_ignored_without_adapter_attributes(self):
        """Транспорт без watermark-атрибутов не затирает позицию."""
        fetch_mail_account(self.account.pk, transport=NullTransport())
        self.account.refresh_from_db()
        self.assertEqual(self.account.last_uid, '')

    def test_uidvalidity_ignored_without_watermark(self):
        """F-6: uidvalidity не пишется без watermark — пара не расщепляется."""
        fetch_mail_account(
            self.account.pk,
            transport=WatermarkTransport(last_seen_uid='', uidvalidity='99'),
        )
        self.account.refresh_from_db()
        self.assertEqual(self.account.uidvalidity, '')
        self.assertEqual(self.account.last_uid, '')

    def test_connection_failure_increments_counter_without_exception(self):
        with mock.patch.object(NullTransport, 'fetch_new', side_effect=MailConnectionError('IMAP down')):
            report = fetch_mail_account(self.account.pk, transport=NullTransport())
        self.assertTrue(report['failed'])
        self.assertIn('IMAP down', report['error'])
        self.account.refresh_from_db()
        self.assertEqual(self.account.failure_count, 1)
        self.assertIn('MailConnectionError', self.account.last_error)
        self.assertEqual(self.account.failure_count, report['failure_count'])

    def test_missing_key_is_fail_closed(self):
        """Нет MAIL_SECRET_KEY → сбор не стартует: соединение не
        открывается, счётчик останова растёт (чек-лист §3.4)."""
        factory = mock.Mock(name='imap_factory')
        from mail.adapters.imap_smtp import ImapSmtpAdapter

        adapter = ImapSmtpAdapter(imap_factory=factory)
        with override_settings(MAIL_SECRET_KEY=''):
            report = fetch_mail_account(self.account.pk, transport=adapter)
        self.assertTrue(report['failed'])
        self.assertIn('MailSecretKeyError', report['error'])
        factory.assert_not_called()  # сбор не начался — соединения не было
        self.account.refresh_from_db()
        self.assertEqual(self.account.failure_count, 1)
        # Письмо из транспорта не создано: сбор не стартовал.
        self.assertFalse(IncomingEmail.objects.filter(message_id='mid-1@example.ru').exists())

    def test_success_after_failure_resets_incident(self):
        with mock.patch.object(NullTransport, 'fetch_new', side_effect=MailConnectionError('down')):
            fetch_mail_account(self.account.pk, transport=NullTransport())
        fetch_mail_account(self.account.pk, transport=WatermarkTransport(last_seen_uid='5'))
        self.account.refresh_from_db()
        self.assertEqual(self.account.failure_count, 0)
        self.assertEqual(self.account.last_error, '')
        self.assertIsNone(self.account.alert_sent_at)


class FetchAlertTests(MailTestBase):
    """Алерты останова: email через контур уведомлений + ERROR в лог,
    один алерт на инцидент (чек-лист P-2 §3.5)."""

    def _fail_cycle(self):
        with mock.patch.object(NullTransport, 'fetch_new', side_effect=MailConnectionError('down')):
            return fetch_mail_account(self.account.pk, transport=NullTransport())

    @override_settings(
        EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
        MAIL_ALERT_EMAIL='alerts@example.ru',
        DEFAULT_FROM_EMAIL='info@stream-cad.ru',
    )
    def test_alert_after_threshold_once(self):
        for _ in range(MAIL_FETCH_FAILURE_THRESHOLD - 1):
            self._fail_cycle()
        self.assertEqual(len(django_mail.outbox), 0)
        with self.assertLogs('mail.domain.services', level='ERROR') as logs:
            report = self._fail_cycle()
        self.assertTrue(report['alert_sent'])
        # Алерт ушёл через существующий контур уведомлений (send_mail).
        self.assertEqual(len(django_mail.outbox), 1)
        sent = django_mail.outbox[0]
        self.assertEqual(sent.to, ['alerts@example.ru'])
        self.assertIn(self.account.name, sent.subject)
        # В тексте — ящик, компания, класс ошибки; секрета нет.
        self.assertNotIn('s3cret', sent.body)
        self.assertIn('MailConnectionError', sent.body)
        self.account.refresh_from_db()
        self.assertIsNotNone(self.account.alert_sent_at)
        self.assertTrue(any('Сбор почты остановлен' in line for line in logs.output))

    @override_settings(
        EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
        MAIL_ALERT_EMAIL='alerts@example.ru',
    )
    def test_no_second_alert_in_same_incident(self):
        for _ in range(MAIL_FETCH_FAILURE_THRESHOLD + 3):
            self._fail_cycle()
        self.account.refresh_from_db()
        self.assertEqual(self.account.failure_count, MAIL_FETCH_FAILURE_THRESHOLD + 3)
        self.assertEqual(len(django_mail.outbox), 1)  # один на инцидент

    @override_settings(
        EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
        MAIL_ALERT_EMAIL='alerts@example.ru',
    )
    def test_recovery_closes_incident_and_allows_new_alert(self):
        for _ in range(MAIL_FETCH_FAILURE_THRESHOLD):
            self._fail_cycle()
        self.assertEqual(len(django_mail.outbox), 1)
        fetch_mail_account(self.account.pk, transport=WatermarkTransport(last_seen_uid='2'))
        self.assertEqual(len(django_mail.outbox), 1)
        # Новый инцидент после восстановления → новый алерт.
        for _ in range(MAIL_FETCH_FAILURE_THRESHOLD):
            self._fail_cycle()
        self.assertEqual(len(django_mail.outbox), 2)

    @override_settings(MAIL_ALERT_EMAIL='', DEFAULT_FROM_EMAIL='')
    def test_no_recipient_logs_error_without_crash(self):
        with self.assertLogs('mail.domain.services', level='ERROR'):
            report = self._fail_cycle()
        self.assertFalse(report['alert_sent'])
        self.assertEqual(report['failure_count'], 1)


class FetchMailAllTests(MailTestBase):
    """Цикл по всем ящикам: лок, poll_interval, мультитенантность."""

    def _lock_factory(self):
        # Свежие локи на каждый вызов фабрики (каждый ящик — свой).
        def factory(account):
            LocalFetchLock.reset()
            return LocalFetchLock(account.pk, account.poll_interval)
        return factory

    def test_all_active_accounts_fetched(self):
        reports = fetch_mail_all(
            transport=WatermarkTransport(last_seen_uid='3'),
            lock_factory=self._lock_factory(),
        )
        self.assertEqual(len(reports), 2)  # обе компании
        self.assertTrue(all(not report['failed'] for report in reports))

    def test_inactive_account_not_polled(self):
        self.other_account.active = False
        self.other_account.save()
        reports = fetch_mail_all(
            transport=WatermarkTransport(last_seen_uid='3'),
            lock_factory=self._lock_factory(),
        )
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0]['account_id'], self.account.pk)

    def test_not_due_skipped_until_poll_interval_elapsed(self):
        EmailAccount.objects.filter(pk=self.account.pk).update(
            last_fetch_at=timezone.now() - timedelta(seconds=60),
        )
        EmailAccount.objects.filter(pk=self.other_account.pk).update(
            last_fetch_at=timezone.now() - timedelta(seconds=301),
        )
        reports = fetch_mail_all(
            transport=WatermarkTransport(),
            lock_factory=self._lock_factory(),
        )
        by_account = {report['account_id']: report for report in reports}
        self.assertEqual(by_account[self.account.pk].get('reason'), 'not-due')
        self.assertNotIn('reason', by_account[self.other_account.pk])

    def test_force_ignores_poll_interval(self):
        EmailAccount.objects.filter(pk=self.account.pk).update(
            last_fetch_at=timezone.now(),
        )
        reports = fetch_mail_all(
            force=True,
            transport=WatermarkTransport(last_seen_uid='3'),
            lock_factory=self._lock_factory(),
        )
        self.assertTrue(all('reason' not in report for report in reports))

    def test_locked_account_is_skipped(self):
        from mail.ports.mail_lock import lock_key

        def factory(account):
            return LocalFetchLock(account.pk, account.poll_interval)

        # Первый ящик «занят» другим запуском.
        held = LocalFetchLock(self.account.pk, self.account.poll_interval)
        self.assertTrue(held.acquire())
        try:
            reports = fetch_mail_all(
                transport=WatermarkTransport(),
                lock_factory=factory,
            )
        finally:
            held.release()
        by_account = {report['account_id']: report for report in reports}
        self.assertEqual(by_account[self.account.pk].get('reason'), 'locked')
        # Лок второго ящика выдан корректно — сбор прошёл.
        self.assertNotIn('reason', by_account[self.other_account.pk])
        self.assertNotIn(lock_key(self.other_account.pk), LocalFetchLock._held)

    def test_manual_scoped_to_company(self):
        """Ручной сбор компании A не трогает ящики компании B."""
        reports = fetch_mail_all(
            company=self.company,
            force=True,
            transport=WatermarkTransport(last_seen_uid='3'),
            lock_factory=self._lock_factory(),
        )
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0]['account_id'], self.account.pk)

    def test_unexpected_account_error_does_not_stop_cycle(self):
        """Приёмка D3: неожиданный сбой одного ящика (не MailConnectionError)
        не валит цикл Beat — остальные ящики собираются, по упавшему
        failed-отчёт; лок при этом снят."""
        def flaky_fetch(account_id, transport=None):
            if account_id == self.account.pk:
                raise RuntimeError('unexpected boom')
            return {
                'failed': False, 'account': 'B', 'account_id': account_id,
                'fetched': 0, 'created': 0, 'skipped': 0,
            }

        with mock.patch(
            'mail.domain.services.fetch_mail_account',
            side_effect=flaky_fetch,
        ):
            with self.assertLogs('mail.domain.services', level='ERROR'):
                reports = fetch_mail_all(
                    transport=WatermarkTransport(),
                    lock_factory=self._lock_factory(),
                )
        by_account = {report['account_id']: report for report in reports}
        self.assertTrue(by_account[self.account.pk]['failed'])
        self.assertEqual(by_account[self.account.pk]['error'], 'RuntimeError')
        # Второй ящик собран несмотря на сбой первого.
        self.assertFalse(by_account[self.other_account.pk]['failed'])
        # Лок упавшего ящика снят (finally) — следующий цикл возможен.
        from mail.ports.mail_lock import lock_key

        self.assertNotIn(lock_key(self.account.pk), LocalFetchLock._held)


class CeleryTaskTests(MailTestBase):
    """Celery fetch_mail_all — eager-режим без брокера (правило 7)."""

    def test_task_runs_all_accounts_eagerly(self):
        with mock.patch(
            'mail.domain.services.fetch_mail_all',
            return_value=[
                {'account': 'Ящик заказчика', 'account_id': 1, 'fetched': 2, 'created': 2, 'skipped': 0},
                {'account': 'Ящик B', 'account_id': 2, 'skipped': True, 'reason': 'locked'},
            ],
        ) as service:
            result = task_fetch_mail_all()
        self.assertEqual(result, 1)
        service.assert_called_once()

    def test_task_survives_service_exception(self):
        with mock.patch(
            'mail.domain.services.fetch_mail_all',
            side_effect=RuntimeError('beat hiccup'),
        ):
            self.assertEqual(task_fetch_mail_all(), 0)


class StalledBadgeTests(MailTestBase):
    """Бейдж «сбор остановлен N минут» (чек-лист §3.5)."""

    def test_stalled_account_exposed_for_badge(self):
        EmailAccount.objects.filter(pk=self.account.pk).update(
            failure_count=MAIL_FETCH_FAILURE_THRESHOLD,
            last_fetch_at=timezone.now() - timedelta(minutes=47),
            last_error='MailConnectionError: down',
        )
        items = stalled_accounts(self.company)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['name'], self.account.name)
        self.assertEqual(items[0]['minutes'], 47)
        # Чужая компания — не видна.
        self.assertEqual(stalled_accounts(self.other_company), [])

    def test_below_threshold_not_shown(self):
        EmailAccount.objects.filter(pk=self.account.pk).update(failure_count=2)
        self.assertEqual(stalled_accounts(self.company), [])
