"""P-7б: MailboxImapAdapter — UID-водяной знак и проверка логина.

Соединение — через фабрику (правило 7 Спеки): тесты подставляют
FakeImap из test_imap_smtp. Разбор письма в адаптер не входит — он
отдаёт сырые RFC822-байты домену (parse_eml).
"""

from __future__ import annotations

from mail.adapters.imap_mailbox import MailboxImapAdapter
from mail.domain.models import Mailbox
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

    def test_check_connection_auth_error_has_no_secret(self):
        fake = FakeImap(fail_login=True)
        adapter = MailboxImapAdapter(imap_factory=lambda mailbox: fake)
        with self.assertRaises(MailConnectionError) as captured:
            adapter.check_connection(self.mailbox)
        message = str(captured.exception)
        self.assertIn('не пройдена', message)
        self.assertNotIn('mail-pass', message)
