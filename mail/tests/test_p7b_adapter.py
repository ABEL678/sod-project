"""P-7б: MailboxImapAdapter — UID-водяной знак и проверка логина.

Соединение — через фабрику (правило 7 Спеки): тесты подставляют
FakeImap из test_imap_smtp. Разбор письма в адаптер не входит — он
отдаёт сырые RFC822-байты домену (parse_eml).
"""

from __future__ import annotations

from unittest import mock

from django.test import override_settings

from mail.adapters.imap_mailbox import MailboxImapAdapter
from mail.domain.models import IncomingEmail, Mailbox
from mail.domain.services import poll_mailbox
from mail.ports.mail_transport import MailConnectionError
from mail.tests.base import MailTestBase
from mail.tests.test_imap_smtp import FakeImap
from mail.tests.test_p7b_poller import build_eml


class MailboxImapAdapterTests(MailTestBase):
    def setUp(self):
        super().setUp()
        self.mailbox = Mailbox.objects.create(
            company=self.company,
            user=self.gip,
            email='adapter@a.example.ru',
            host='imap.a.example.ru',
            port=993,
            login='adapter@a.example.ru',
            secret='mail-pass',
        )

    def test_fetch_new_returns_raw_bytes_and_watermark(self):
        raw = build_eml(message_id='<p7b-adapter@example.ru>')
        fake = FakeImap(store={'INBOX': {6: raw}}, uidvalidity='42')
        adapter = MailboxImapAdapter(imap_factory=lambda mailbox: fake)
        self.mailbox.last_seen_uid = 5
        self.mailbox.uidvalidity = '42'
        self.mailbox.save(update_fields=['last_seen_uid', 'uidvalidity'])

        messages = adapter.fetch_new(self.mailbox)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].uid, 6)
        self.assertEqual(messages[0].raw_bytes, raw)
        self.assertEqual(fake.searches, ['UID 6:*'])
        self.assertEqual(adapter.last_seen_uid, '6')
        self.assertEqual(adapter.last_uidvalidity, '42')
        self.assertTrue(fake.logout_called)

    def test_uidvalidity_change_starts_full_rescan(self):
        raw = build_eml(message_id='<p7b-rescan@example.ru>')
        fake = FakeImap(store={'INBOX': {1: raw}}, uidvalidity='99')
        adapter = MailboxImapAdapter(imap_factory=lambda mailbox: fake)
        self.mailbox.last_seen_uid = 50
        self.mailbox.uidvalidity = '42'
        self.mailbox.save(update_fields=['last_seen_uid', 'uidvalidity'])

        messages = adapter.fetch_new(self.mailbox)
        # P-7в-fix: после сброса UIDVALIDITY watermark пуст → SINCE-порог.
        self.assertTrue(fake.searches[0].startswith('SINCE '))
        self.assertEqual([message.uid for message in messages], [1])
        self.assertEqual(adapter.last_uidvalidity, '99')

    def test_empty_after_uidvalidity_change_reports_zero(self):
        fake = FakeImap(store={'INBOX': {}}, uidvalidity='99')
        adapter = MailboxImapAdapter(imap_factory=lambda mailbox: fake)
        self.mailbox.last_seen_uid = 500
        self.mailbox.uidvalidity = '42'
        self.mailbox.save(update_fields=['last_seen_uid', 'uidvalidity'])

        messages = adapter.fetch_new(self.mailbox)
        self.assertEqual(messages, [])
        # P-7б-fix №1: явный '0', а не пустая строка — сброс состоялся.
        self.assertEqual(adapter.last_seen_uid, '0')
        self.assertEqual(adapter.last_uidvalidity, '99')

    def test_service_persists_zero_and_next_cycle_collects_old_uids(self):
        """Интеграция адаптер → сервис → БД (P-7б-fix №1)."""
        fake = FakeImap(store={'INBOX': {}}, uidvalidity='99')
        self.mailbox.last_seen_uid = 500
        self.mailbox.uidvalidity = '42'
        self.mailbox.save(update_fields=['last_seen_uid', 'uidvalidity'])

        report = poll_mailbox(
            self.mailbox.pk,
            transport=MailboxImapAdapter(imap_factory=lambda mailbox: fake),
            classify=False,
        )
        self.assertFalse(report.get('failed'))
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.uidvalidity, '99')
        self.assertEqual(self.mailbox.last_seen_uid, 0)

        # Новое письмо в пересозданном ящике получило UID 1 (< старых 500).
        fake.store['INBOX'][1] = build_eml(
            message_id='<p7b-after-reset@example.ru>',
        )
        report = poll_mailbox(
            self.mailbox.pk,
            transport=MailboxImapAdapter(imap_factory=lambda mailbox: fake),
            classify=False,
        )
        self.assertEqual(report['created'], 1)
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.last_seen_uid, 1)
        email = IncomingEmail.objects.get(
            message_id='<p7b-after-reset@example.ru>',
        )
        self.assertEqual(email.mailbox_id, self.mailbox.pk)

    def test_fetch_uses_body_peek_and_does_not_mark_seen(self):
        """P-2-fix: BODY.PEEK[] не ставит \\Seen в ящике сотрудника."""
        raw = build_eml(message_id='<p7b-peek@example.ru>')
        fake = FakeImap(store={'INBOX': {1: raw}}, uidvalidity='42')
        adapter = MailboxImapAdapter(imap_factory=lambda mailbox: fake)

        messages = adapter.fetch_new(self.mailbox)
        self.assertEqual([message.uid for message in messages], [1])
        self.assertEqual(messages[0].raw_bytes, raw)
        self.assertEqual(adapter.last_seen_uid, '1')
        # Серверная заглушка: RFC822 поставил бы \Seen, BODY.PEEK[] — нет.
        self.assertEqual(fake.fetch_specs, ['(BODY.PEEK[])'])
        self.assertEqual(fake.seen, set())

    @override_settings(MAILBOX_CYCLE_TIME_BUDGET=30)
    def test_cycle_time_budget_stops_fetching(self):
        """P-2-fix (N1): по бюджету цикл останавливает выборку, watermark — по факту."""
        fake = FakeImap(
            store={'INBOX': {
                uid: build_eml(message_id=f'<p7b-budget-{uid}@example.ru>')
                for uid in (1, 2, 3)
            }},
            uidvalidity='42',
        )
        adapter = MailboxImapAdapter(imap_factory=lambda mailbox: fake)
        # monotonic: старт 0.0 → дедлайн 30; первое письмо 0.5; второе — 31.
        with mock.patch(
            'mail.adapters.imap_mailbox.time.monotonic',
            side_effect=[0.0, 0.5, 31.0],
        ):
            messages = adapter.fetch_new(self.mailbox)

        self.assertEqual([message.uid for message in messages], [1])
        self.assertEqual(adapter.last_seen_uid, '1')
        self.assertEqual(len(fake.fetch_specs), 1)

    @override_settings(MAILBOX_CYCLE_TIME_BUDGET=30)
    def test_cycle_budget_service_persists_and_next_cycle_catches_up(self):
        """F-6: бюджет → сервис → watermark → остаток следующим циклом.

        Интеграция: остановка выборки по бюджету не теряет письма —
        сервис сохраняет watermark последнего выбранного письма, а
        следующий цикл добирает остаток.
        """
        fake = FakeImap(
            store={'INBOX': {
                uid: build_eml(message_id=f'<p7b-cap-{uid}@example.ru>')
                for uid in (1, 2, 3)
            }},
            uidvalidity='42',
        )
        adapter = MailboxImapAdapter(imap_factory=lambda mailbox: fake)
        with mock.patch(
            'mail.adapters.imap_mailbox.time.monotonic',
            side_effect=[0.0, 0.5, 31.0],
        ):
            first = poll_mailbox(
                self.mailbox.pk, transport=adapter, classify=False,
            )
        self.assertFalse(first.get('failed'))
        self.assertEqual(first['created'], 1)
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.last_seen_uid, 1)
        self.assertIsNotNone(self.mailbox.last_fetch_at)

        # Второй цикл без подмены времени: остаток 2, 3 — без потерь.
        second = poll_mailbox(self.mailbox.pk, transport=adapter, classify=False)
        self.assertFalse(second.get('failed'))
        self.assertEqual(second['created'], 2)
        self.assertEqual(second['duplicates'], 0)
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.last_seen_uid, 3)
        self.assertEqual(
            IncomingEmail.objects.filter(mailbox=self.mailbox).count(), 3,
        )
        self.assertTrue(fake.searches[0].startswith('SINCE '))
        self.assertEqual(fake.searches[1:], ['UID 2:*'])

    def test_check_connection_auth_error_has_no_secret(self):
        fake = FakeImap(fail_login=True)
        adapter = MailboxImapAdapter(imap_factory=lambda mailbox: fake)
        with self.assertRaises(MailConnectionError) as captured:
            adapter.check_connection(self.mailbox)
        message = str(captured.exception)
        self.assertIn('не пройдена', message)
        self.assertNotIn('mail-pass', message)
