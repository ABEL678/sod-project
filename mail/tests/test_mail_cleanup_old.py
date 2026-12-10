"""М-4-ХОЗ-1: команда разовой зачистки старых писем разметкой «спам».

Проверяется каждый пункт задания:

- отбор по дате получения и статусам new/classified;
- пропуск in_task/registered/archived, подтверждённых привязок и
  писем с проектом/объектом (в т.ч. подсказкой объекта);
- dry-run по умолчанию (и явный --dry-run) ничего не меняет;
- реальное выполнение — только с --yes, одним UPDATE;
- идемпотентность повторного запуска по той же дате;
- чужие письма (другая компания, другой ящик) не трогаются; письма
  владельца без права «спам» пропускаются;
- лимит 200 id командного режима не действует, перебор батчами по 500;
- в выводе только счётчики, без тел/тем писем.
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from mail.domain.models import IncomingEmail, Mailbox
from mail.tests.base import MailTestBase


class CleanupBase(MailTestBase):
    def setUp(self):
        super().setUp()
        # Владелец ящика — ГИП: can_mark_spam разрешён.
        self.owner = self.gip
        self.mailbox = self._mailbox(self.owner, 'cleanup-gip@a.example.ru')
        self.before = timezone.localdate() - timedelta(days=10)
        self.old_received = timezone.now() - timedelta(days=30)
        self.fresh_received = timezone.now()

    # -- фикстуры -----------------------------------------------------

    def _mailbox(self, user, address: str) -> Mailbox:
        return Mailbox.objects.create(
            company=user.userprofile.company,
            user=user,
            email=address,
            host='imap.a.example.ru',
            port=993,
            login=address,
            secret='mail-pass',
        )

    def _email(self, message_id: str, *, mailbox=None, **overrides) -> IncomingEmail:
        defaults = dict(
            company=self.company,
            mailbox=mailbox or self.mailbox,
            message_id=message_id,
            subject=f'Тема письма {message_id}',
            sender_name='Заказчик',
            sender_email='zakaz@example.ru',
            received_at=self.old_received,
            status=IncomingEmail.Status.NEW,
        )
        defaults.update(overrides)
        return IncomingEmail.objects.create(**defaults)

    def _run(self, *, yes: bool = False, dry_run: bool = False,
             mailbox=True) -> str:
        out = StringIO()
        options = {
            'before': self.before.isoformat(),
            'stdout': out,
        }
        if mailbox:
            options['mailbox'] = self.mailbox.pk
        if yes:
            options['yes'] = True
        if dry_run:
            options['dry_run'] = True
        call_command('mail_cleanup_old', **options)
        return out.getvalue()

    def _status(self, email: IncomingEmail) -> str:
        email.refresh_from_db()
        return email.status


class CleanupDryRunTests(CleanupBase):
    def test_dry_run_is_default_and_changes_nothing(self):
        email = self._email('cleanup-dry@example.ru')

        output = self._run()

        self.assertIn('будет помечено спамом: 1', output)
        self.assertEqual(self._status(email), IncomingEmail.Status.NEW)

    def test_explicit_dry_run_wins_over_yes(self):
        email = self._email('cleanup-dry-yes@example.ru')

        output = self._run(yes=True, dry_run=True)

        self.assertIn('будет помечено спамом: 1', output)
        self.assertEqual(self._status(email), IncomingEmail.Status.NEW)

    def test_output_has_only_counters_without_bodies(self):
        email = self._email(
            'cleanup-body@example.ru',
            subject='СЕКРЕТНАЯ ТЕМА 42',
            body_text='СЕКРЕТНОЕ ТЕЛО ПИСЬМА',
        )

        output = self._run()

        self.assertNotIn('СЕКРЕТНАЯ ТЕМА 42', output)
        self.assertNotIn('СЕКРЕТНОЕ ТЕЛО', output)
        self.assertNotIn(email.sender_email, output)
        self.assertEqual(output.strip().count('\n'), 0)
        self.assertIn('пропущено:', output)


class CleanupSelectionTests(CleanupBase):
    def test_marks_only_old_new_and_classified(self):
        old_new = self._email('cleanup-sel-new@example.ru')
        old_classified = self._email(
            'cleanup-sel-classified@example.ru',
            status=IncomingEmail.Status.CLASSIFIED,
        )
        in_task = self._email(
            'cleanup-sel-task@example.ru',
            status=IncomingEmail.Status.IN_TASK,
        )
        registered = self._email(
            'cleanup-sel-registered@example.ru',
            status=IncomingEmail.Status.REGISTERED,
        )
        archived = self._email(
            'cleanup-sel-archived@example.ru',
            status=IncomingEmail.Status.ARCHIVED,
        )
        fresh = self._email(
            'cleanup-sel-fresh@example.ru',
            received_at=self.fresh_received,
        )

        output = self._run(yes=True)

        self.assertEqual(self._status(old_new), IncomingEmail.Status.SPAM)
        self.assertEqual(self._status(old_classified), IncomingEmail.Status.SPAM)
        self.assertEqual(self._status(in_task), IncomingEmail.Status.IN_TASK)
        self.assertEqual(self._status(registered), IncomingEmail.Status.REGISTERED)
        self.assertEqual(self._status(archived), IncomingEmail.Status.ARCHIVED)
        self.assertEqual(self._status(fresh), IncomingEmail.Status.NEW)
        self.assertIn('помечено спамом: 2', output)
        self.assertIn('в работе: 1', output)
        self.assertIn('зарегистрировано как документ: 1', output)
        self.assertIn('закрыто: 1', output)

    def test_skips_confirmed_and_bound_emails(self):
        confirmed = self._email(
            'cleanup-skip-confirmed@example.ru',
            binding_confirmed_at=timezone.now(),
        )
        with_project = self._email(
            'cleanup-skip-project@example.ru',
            project=self.project,
        )
        with_suggested_object = self._email(
            'cleanup-skip-object@example.ru',
            suggested_object=self.project,
        )

        output = self._run(yes=True)

        self.assertEqual(self._status(confirmed), IncomingEmail.Status.NEW)
        self.assertEqual(self._status(with_project), IncomingEmail.Status.NEW)
        self.assertEqual(self._status(with_suggested_object), IncomingEmail.Status.NEW)
        self.assertIn('помечено спамом: 0', output)
        self.assertIn('привязка подтверждена: 1', output)
        self.assertIn('есть проект/объект: 1', output)
        self.assertIn('есть подсказка объекта: 1', output)

    def test_fresh_emails_are_outside_candidate_set(self):
        fresh = self._email(
            'cleanup-fresh@example.ru', received_at=self.fresh_received,
        )

        output = self._run(yes=True)

        self.assertEqual(self._status(fresh), IncomingEmail.Status.NEW)
        self.assertNotIn('уже в спаме', output)
        self.assertIn('пропущено: 0', output)


class CleanupIdempotencyTests(CleanupBase):
    def test_second_run_changes_nothing(self):
        email = self._email('cleanup-idem@example.ru')

        first = self._run(yes=True)
        email.refresh_from_db()
        updated_at = email.updated_at

        second = self._run(yes=True)
        email.refresh_from_db()

        self.assertIn('помечено спамом: 1', first)
        self.assertIn('помечено спамом: 0', second)
        self.assertIn('уже в спаме: 1', second)
        self.assertEqual(email.status, IncomingEmail.Status.SPAM)
        self.assertEqual(email.updated_at, updated_at)


class CleanupScopeTests(CleanupBase):
    def test_mailbox_option_limits_scope(self):
        other_mailbox = self._mailbox(self.mail_operator, 'cleanup-operator@a.example.ru')
        own = self._email('cleanup-scope-own@example.ru')
        other = self._email(
            'cleanup-scope-other@example.ru',
            mailbox=other_mailbox,
        )
        foreign_mailbox = self._mailbox(
            self.other_gip, 'cleanup-foreign@b.example.ru',
        )
        foreign = self._email(
            'cleanup-foreign@example.ru',
            mailbox=foreign_mailbox,
            company=self.other_company,
        )

        output = self._run(yes=True)  # только self.mailbox

        self.assertEqual(self._status(own), IncomingEmail.Status.SPAM)
        self.assertEqual(self._status(other), IncomingEmail.Status.NEW)
        self.assertEqual(self._status(foreign), IncomingEmail.Status.NEW)
        self.assertIn('помечено спамом: 1', output)

    def test_visibility_guard_skips_company_mismatch(self):
        """visible_emails владельца — последний барьер мультитенантности."""
        # Несогласованные данные: письмо компании A в ящике компании B.
        # Право у владельца есть, но visible_emails его не отдаёт —
        # команда обязана пропустить письмо, а не «почистить» чужое.
        foreign_mailbox = self._mailbox(
            self.other_gip, 'cleanup-mismatch@b.example.ru',
        )
        mismatched = self._email(
            'cleanup-mismatch@example.ru',
            mailbox=foreign_mailbox,
            company=self.company,
        )

        output = self._run(yes=True, mailbox=False)

        self.assertEqual(self._status(mismatched), IncomingEmail.Status.NEW)
        self.assertIn('вне области видимости владельца: 1', output)

    def test_owner_without_spam_right_is_skipped(self):
        dev_mailbox = self._mailbox(self.developer, 'cleanup-dev@a.example.ru')
        email = self._email(
            'cleanup-no-right@example.ru', mailbox=dev_mailbox,
        )

        # Без --mailbox: команда проходит по всем ящикам, но права
        # владельца проверяются так же, как в массовой операции.
        output = self._run(yes=True, mailbox=False)

        self.assertEqual(self._status(email), IncomingEmail.Status.NEW)
        self.assertIn('нет права «спам» у владельца ящика: 1', output)


class CleanupBatchAndLimitTests(CleanupBase):
    def test_limit_200_does_not_apply_and_update_is_single(self):
        total = 501  # больше UI-лимита 200 и больше батча 500
        IncomingEmail.objects.bulk_create([
            IncomingEmail(
                company=self.company,
                mailbox=self.mailbox,
                message_id=f'cleanup-batch-{index}@example.ru',
                subject=f'Тема батча {index}',
                received_at=self.old_received,
                status=IncomingEmail.Status.NEW,
            )
            for index in range(total)
        ])

        with CaptureQueriesContext(connection) as queries:
            output = self._run(yes=True)

        updates = [
            query['sql']
            for query in queries.captured_queries
            if query['sql'].lstrip().upper().startswith('UPDATE')
        ]
        self.assertEqual(len(updates), 1, updates)
        self.assertIn(f'помечено спамом: {total}', output)
        self.assertEqual(
            IncomingEmail.objects.filter(
                message_id__startswith='cleanup-batch-',
                status=IncomingEmail.Status.SPAM,
            ).count(),
            total,
        )


class CleanupArgumentTests(CleanupBase):
    def test_invalid_before_raises(self):
        with self.assertRaises(CommandError):
            call_command(
                'mail_cleanup_old',
                before='01.01.2026',
                stdout=StringIO(),
            )

    def test_missing_mailbox_raises(self):
        with self.assertRaises(CommandError):
            call_command(
                'mail_cleanup_old',
                before=self.before.isoformat(),
                mailbox=99999999,
                stdout=StringIO(),
            )
