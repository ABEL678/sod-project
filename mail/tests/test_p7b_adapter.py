"""P-7б: MailboxImapAdapter — UID-водяной знак и проверка логина.

Соединение — через фабрику (правило 7 Спеки): тесты подставляют
FakeImap из test_imap_smtp. Разбор письма в адаптер не входит — он
отдаёт сырые RFC822-байты домену (parse_eml).
"""

from __future__ import annotations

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
        self.assertEqual(fake.searches, ['UID 1:*'])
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

    def test_check_connection_auth_error_has_no_secret(self):
        fake = FakeImap(fail_login=True)
        adapter = MailboxImapAdapter(imap_factory=lambda mailbox: fake)
        with self.assertRaises(MailConnectionError) as captured:
            adapter.check_connection(self.mailbox)
        message = str(captured.exception)
        self.assertIn('не пройдена', message)
        self.assertNotIn('mail-pass', message)
