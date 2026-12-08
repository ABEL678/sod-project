"""P-7в-fix: первый сбор «без старины» и только INBOX (поллер Mailbox).

Проверяется:

- при пустом watermark адаптер делает ``IMAP SEARCH SINCE <порог>``
  (порог — дата подключения ящика ``created_at``), старые письма до
  порога не попадают в реестр;
- ``MAIL_FIRST_POLL_DAYS`` перекрывает дату подключения: «сегодня минус
  N дней»;
- последующие циклы продолжаются по UID-watermark, как раньше;
- адаптер явно выбирает INBOX; письма из Junk/Spam в реестр не
  попадают.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from django.test import override_settings
from django.utils import timezone

from mail.adapters.imap_mailbox import (
    MAILBOX_FOLDER,
    MailboxImapAdapter,
    _imap_search_date,
    mailbox_first_poll_since,
)
from mail.domain.models import IncomingEmail, Mailbox
from mail.domain.services import poll_mailbox
from mail.tests.base import MailTestBase
from mail.tests.test_imap_smtp import FakeImap
from mail.tests.test_p7b_poller import build_eml


class FirstPollBase(MailTestBase):
    def setUp(self):
        super().setUp()
        self.mailbox = Mailbox.objects.create(
            company=self.company,
            user=self.gip,
            email='first-poll@a.example.ru',
            host='imap.a.example.ru',
            port=993,
            login='first-poll@a.example.ru',
            secret='mail-pass',
        )

    def _set_created_at(self, value: datetime):
        Mailbox.objects.filter(pk=self.mailbox.pk).update(created_at=value)
        self.mailbox.refresh_from_db()

    def _aware(self, year: int, month: int, day: int, hour: int = 10):
        return timezone.make_aware(datetime(year, month, day, hour, 0))


class FirstPollSinceTests(FirstPollBase):
    def test_first_poll_uses_since_and_skips_old_mail(self):
        self._set_created_at(self._aware(2026, 12, 1))
        old = build_eml(message_id='<p7v-old@example.ru>')
        fresh = build_eml(message_id='<p7v-fresh@example.ru>')
        fake = FakeImap(
            store={'INBOX': {1: old, 2: fresh}},
            uidvalidity='42',
            dates={
                1: self._aware(2026, 11, 20),
                2: self._aware(2026, 12, 3),
            },
        )
        adapter = MailboxImapAdapter(imap_factory=lambda mailbox: fake)

        report = poll_mailbox(
            self.mailbox.pk, transport=adapter, classify=False,
        )

        self.assertFalse(report.get('failed'))
        self.assertEqual(report['created'], 1)
        self.assertEqual(
            list(IncomingEmail.objects.values_list('message_id', flat=True)),
            ['<p7v-fresh@example.ru>'],
        )
        self.assertEqual(fake.selected, MAILBOX_FOLDER)
        self.assertTrue(fake.searches[0].startswith('SINCE '))
        self.assertEqual(
            fake.searches[0], f'SINCE {_imap_search_date(datetime(2026, 12, 1).date())}',
        )

    @override_settings(MAIL_FIRST_POLL_DAYS=2)
    def test_days_setting_overrides_created_at(self):
        self._set_created_at(self._aware(2026, 11, 1))
        before = build_eml(message_id='<p7v-days-old@example.ru>')
        after = build_eml(message_id='<p7v-days-fresh@example.ru>')
        today = timezone.localdate()
        fake = FakeImap(
            store={'INBOX': {1: before, 2: after}},
            uidvalidity='42',
            dates={
                1: self._aware(
                    (today - timedelta(days=3)).year,
                    (today - timedelta(days=3)).month,
                    (today - timedelta(days=3)).day,
                ),
                2: self._aware(today.year, today.month, today.day),
            },
        )
        adapter = MailboxImapAdapter(imap_factory=lambda mailbox: fake)

        messages = adapter.fetch_new(self.mailbox)

        self.assertEqual([message.uid for message in messages], [2])
        self.assertEqual(
            fake.searches[0],
            f'SINCE {_imap_search_date(today - timedelta(days=2))}',
        )
        self.assertEqual(
            mailbox_first_poll_since(self.mailbox), today - timedelta(days=2),
        )

    def test_next_cycle_continues_by_uid_watermark(self):
        self._set_created_at(self._aware(2026, 12, 1))
        fake = FakeImap(
            store={'INBOX': {1: build_eml(message_id='<p7v-u1@example.ru>')}},
            uidvalidity='42',
            dates={1: self._aware(2026, 12, 3)},
        )
        adapter = MailboxImapAdapter(imap_factory=lambda mailbox: fake)
        poll_mailbox(self.mailbox.pk, transport=adapter, classify=False)
        self.mailbox.refresh_from_db()
        self.assertEqual(self.mailbox.last_seen_uid, 1)

        fake.store['INBOX'][2] = build_eml(message_id='<p7v-u2@example.ru>')
        fake.dates[2] = self._aware(2026, 12, 4)
        report = poll_mailbox(self.mailbox.pk, transport=adapter, classify=False)

        self.assertEqual(report['created'], 1)
        self.assertEqual(fake.searches[-1], 'UID 2:*')
        self.assertTrue(
            IncomingEmail.objects.filter(
                message_id='<p7v-u2@example.ru>',
            ).exists(),
        )


class InboxOnlyTests(FirstPollBase):
    def test_only_inbox_is_selected_and_junk_not_collected(self):
        inbox_raw = build_eml(message_id='<p7v-inbox@example.ru>')
        junk_raw = build_eml(message_id='<p7v-junk@example.ru>')
        fake = FakeImap(
            store={'INBOX': {1: inbox_raw}, 'Junk': {2: junk_raw}},
            uidvalidity='42',
        )
        adapter = MailboxImapAdapter(imap_factory=lambda mailbox: fake)

        report = poll_mailbox(
            self.mailbox.pk, transport=adapter, classify=False,
        )

        self.assertEqual(report['created'], 1)
        self.assertEqual(fake.selected, 'INBOX')
        self.assertTrue(
            IncomingEmail.objects.filter(
                message_id='<p7v-inbox@example.ru>',
            ).exists(),
        )
        self.assertFalse(
            IncomingEmail.objects.filter(
                message_id='<p7v-junk@example.ru>',
            ).exists(),
        )

    def test_adapter_selects_inbox_explicitly(self):
        fake = FakeImap(store={'INBOX': {}}, uidvalidity='42')
        adapter = MailboxImapAdapter(imap_factory=lambda mailbox: fake)

        adapter.fetch_new(self.mailbox)

        self.assertEqual(fake.selected, 'INBOX')
