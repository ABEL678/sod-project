"""Часть Д (решение В11 / аудит п. 1): суточный лимит входящих на организацию.

Лимит — настройка проекта MAIL_DAILY_INCOMING_LIMIT (ТЗ 3.10: 10 000).
При превышении цикл сбора останавливается, в last_error ящика и в
алерт-канал уходит сообщение; принятые до превышения письма сохранены
(fail-safe). Счётчик — по календарным суткам зоны проекта, поэтому на
следующие сутки лимит обнуляется.
"""

from datetime import timedelta
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from mail.adapters.null_transport import NullTransport
from mail.domain.models import IncomingEmail
from mail.domain.services import fetch_mail_account, fetch_new_emails
from mail.tests.base import MailTestBase


@override_settings(MAIL_DAILY_INCOMING_LIMIT=3)
class DailyIncomingLimitTests(MailTestBase):
    def _seed_today(self, count: int):
        for index in range(count):
            self._create_email(f'limit-today-{index}@example.ru', attachments=[])

    def _transport(self, count: int) -> NullTransport:
        return NullTransport([
            self._raw(f'limit-new-{index}@example.ru', attachments=[])
            for index in range(count)
        ])

    def _company_emails(self):
        return IncomingEmail.objects.filter(company=self.company).count()

    def test_cycle_stops_at_limit_and_alerts(self):
        self._seed_today(3)
        with mock.patch(
            'mail.domain.services._send_limit_alert', return_value=True,
        ) as alert:
            report = fetch_new_emails(self.account.pk, transport=self._transport(2))
        self.assertTrue(report['limit_reached'])
        self.assertEqual(report['limit'], 3)
        self.assertEqual(report['created'], 0)
        self.assertEqual(alert.call_count, 1)
        self.assertEqual(self._company_emails(), 3)
        self.account.refresh_from_db()
        self.assertIn('лимит', self.account.last_error.lower())
        self.assertIn('3 из 3', self.account.last_error)

    def test_accepts_until_limit_then_stops(self):
        self._seed_today(2)
        with mock.patch(
            'mail.domain.services._send_limit_alert', return_value=True,
        ):
            report = fetch_new_emails(self.account.pk, transport=self._transport(3))
        # Одно письмо принято, остальные — стоп по лимиту.
        self.assertEqual(report['created'], 1)
        self.assertTrue(report['limit_reached'])
        self.assertEqual(self._company_emails(), 3)

    def test_counter_resets_on_next_day(self):
        self._seed_today(3)
        IncomingEmail.objects.filter(company=self.company).update(
            created_at=timezone.now() - timedelta(days=1),
        )
        with mock.patch(
            'mail.domain.services._send_limit_alert', return_value=True,
        ) as alert:
            report = fetch_new_emails(self.account.pk, transport=self._transport(2))
        self.assertNotIn('limit_reached', report)
        self.assertEqual(report['created'], 2)
        self.assertEqual(alert.call_count, 0)
        self.assertEqual(self._company_emails(), 5)

    def test_last_error_kept_after_limit_stop(self):
        self._seed_today(3)
        with mock.patch(
            'mail.domain.services._send_limit_alert', return_value=True,
        ):
            report = fetch_mail_account(
                self.account.pk, transport=self._transport(1),
            )
        self.assertTrue(report['limit_reached'])
        self.assertFalse(report['failed'])
        self.account.refresh_from_db()
        self.assertIn('лимит', self.account.last_error.lower())

    @override_settings(MAIL_DAILY_INCOMING_LIMIT=0)
    def test_zero_limit_disables_check(self):
        self._seed_today(5)
        with mock.patch(
            'mail.domain.services._send_limit_alert', return_value=True,
        ) as alert:
            report = fetch_new_emails(self.account.pk, transport=self._transport(2))
        self.assertNotIn('limit_reached', report)
        self.assertEqual(report['created'], 2)
        self.assertEqual(alert.call_count, 0)
