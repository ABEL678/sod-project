"""P-1: сервисы входящего письма — сбор из RawEmail, идемпотентность,
номера «П-YY-N» на компанию, права (спека P1, критерий приёмки P-1)."""

from django.core.exceptions import PermissionDenied

from mail.domain.models import IncomingEmail
from mail.adapters.null_transport import NullTransport
from mail.domain.services import (
    assign_email,
    can_change_category,
    can_mark_spam,
    can_view_mail_registry,
    change_status,
    fetch_new_emails,
    mark_email_as_spam,
    overdue_email_ids,
    restore_email_from_spam,
    set_email_category,
    visible_emails,
)

from mail.tests.base import MailTestBase


class IncomingCreationTests(MailTestBase):
    """Сбор → карточка: создание письма из RawEmail транспорта."""

    def test_create_with_attachments_sha256_and_raw_file(self):
        """Письмо с вложениями: файлы в FileStorage, sha256 и размер."""
        email, created = self._create_email('mid-c1@example.ru')
        self.assertTrue(created)
        self.assertEqual(email.status, IncomingEmail.Status.NEW)
        self.assertEqual(email.company, self.company)
        self.assertEqual(email.email_account, self.account)
        attachment = email.attachments.first()
        self.assertIsNotNone(attachment)
        self.assertEqual(attachment.filename, 'gpzu_scan.pdf')
        self.assertEqual(attachment.size, len(b'%PDF-1.4 mail-attachment'))
        # SHA-256 фактического содержимого файла.
        import hashlib

        with attachment.file.open('rb') as handle:
            self.assertEqual(
                hashlib.sha256(handle.read()).hexdigest(), attachment.sha256,
            )
        self.assertTrue(attachment.file.storage.exists(attachment.file.name))
        self.assertIsNotNone(email.raw_file)
        self.assertTrue(email.raw_file.storage.exists(email.raw_file.name))

    def test_registry_number_format_and_increment(self):
        """Номер «П-YY-N» выдаётся сквозным счётчиком без дыр."""
        first, _ = self._create_email('mid-n1@example.ru')
        second, _ = self._create_email('mid-n2@example.ru')
        self.assert_reg_no(first.registered_no)
        self.assert_reg_no(second.registered_no)
        first_suffix = int(first.registered_no.rsplit('-', 1)[-1])
        self.assertEqual(first_suffix + 1, int(second.registered_no.rsplit('-', 1)[-1]))

    def test_numbers_are_counted_per_company(self):
        """Счётчик — на компанию: два ящика разных компаний дают один номер."""
        first, created_first = self._create_email('mid-a@example.ru')
        from mail.domain.services import create_incoming_email

        raw_b = self._raw('mid-a@example.ru')
        second, created_second = create_incoming_email(self.other_account, raw_b)
        self.assertTrue(created_first)
        self.assertTrue(created_second)
        self.assertEqual(first.registered_no, second.registered_no)
        self.assertNotEqual(first.company, second.company)

    def test_duplicate_message_id_is_idempotent(self):
        """Повторный сбор того же message_id не создаёт дубликат."""
        email, created = self._create_email('mid-dup@example.ru')
        self.assertTrue(created)
        again, created_again = self._create_email('mid-dup@example.ru')
        self.assertFalse(created_again)
        self.assertEqual(again.pk, email.pk)
        self.assertEqual(
            IncomingEmail.objects.filter(message_id='mid-dup@example.ru').count(), 1,
        )
        self.assertEqual(again.attachments.count(), 1)


class FetchCycleTests(MailTestBase):
    """Цикл сбора через порт (NullTransport) — критерий P1 «сбор»."""

    def test_fetch_cycle_creates_letters_and_repeat_skips(self):
        """Первый цикл создаёт письма; повторный сбор — без дублей."""
        raws = [
            self._raw('mid-f1@example.ru'),
            self._raw('mid-f2@example.ru'),
        ]
        report = fetch_new_emails(self.account.pk, transport=NullTransport(inbox=raws))
        # P-5: в отчёте появился счётчик queued — новые письма поставлены
        # в очередь LLM-сортировки (без вызова модели в цикле сбора).
        # M-4: parse_errors — число отравленных писем, пропущенных без останова.
        self.assertEqual(
            report,
            {
                'fetched': 2, 'created': 2, 'skipped': 0, 'queued': 2,
                'parse_errors': 0,
            },
        )
        # Повторная попытка сбора того же письма (критерий приёмки P-1).
        repeat = fetch_new_emails(
            self.account.pk, transport=NullTransport(inbox=[raws[0]]),
        )
        self.assertEqual(
            repeat,
            {
                'fetched': 1, 'created': 0, 'skipped': 1, 'queued': 0,
                'parse_errors': 0,
            },
        )
        self.assertEqual(self.account.incoming_emails.count(), 2)

    def test_fetch_unknown_or_inactive_account_raises(self):
        """Неактивный/несуществующий ящик — явная ошибка."""
        with self.assertRaises(ValueError):
            fetch_new_emails(999999, transport=NullTransport())
        self.account.active = False
        self.account.save(update_fields=['active'])
        with self.assertRaises(ValueError):
            fetch_new_emails(self.account.pk, transport=NullTransport())


class VisibilityAndRightsTests(MailTestBase):
    """Мультитенантность реестра и права действий (Спека P1)."""

    def test_other_company_emails_are_not_visible(self):
        """Письма компании A не видны компании B и наоборот."""
        email_a, _ = self._create_email('mid-v1@example.ru')
        from mail.domain.services import create_incoming_email

        email_b, _ = create_incoming_email(
            self.other_account, self._raw('mid-v1@example.ru'),
        )
        self.assertIn(email_a, visible_emails(self.gip))
        self.assertNotIn(email_b, visible_emails(self.gip))
        self.assertIn(email_b, visible_emails(self.other_gip))
        self.assertNotIn(email_a, visible_emails(self.other_gip))

    def test_spam_hidden_from_common_list_but_visible_to_spam_keeper(self):
        """«Спам» скрыт из общих списков; держатель права «спам» видит."""
        email, _ = self._create_email('mid-s@example.ru')
        # До пометки письмо видно всем штатным.
        self.assertIn(email, visible_emails(self.developer))
        mark_email_as_spam(self.gip, email.pk)
        # После пометки — скрыто от обычных ролей, видно держателю права.
        self.assertNotIn(email, visible_emails(self.developer))
        self.assertIn(email, visible_emails(self.gip))

    def test_staff_roles_and_external_roles_registry_access(self):
        """Штатные роли видят реестр; заказчик/смежник — нет."""
        self.assertTrue(can_view_mail_registry(self.viewer))
        self.assertTrue(can_view_mail_registry(self.developer))
        self.assertFalse(can_view_mail_registry(self.customer))

    def test_assign_rights_and_validation(self):
        """Привязка — ГИП/РО; чужой проект и внешний исполнитель отклоняются."""
        assign_email(
            self.gip, self._create_email('mid-r1@example.ru')[0].pk,
            project_id=self.project.pk, assignee_id=self.developer.pk,
        )
        email = visible_emails(self.gip).get(message_id='mid-r1@example.ru')
        self.assertEqual(email.project, self.project)
        self.assertEqual(email.assigned_to, self.developer)
        # РО вправе то же самое.
        assign_email(self.manager, email.pk, assignee_id=self.viewer.pk)
        email.refresh_from_db()
        self.assertEqual(email.assigned_to, self.viewer)
        # Негативные по правам и данным.
        with self.assertRaises(PermissionDenied):
            assign_email(self.developer, email.pk, project_id=self.project.pk)
        with self.assertRaises(ValueError):
            assign_email(self.gip, email.pk, project_id=self.other_project.pk)
        with self.assertRaises(ValueError):
            assign_email(self.gip, email.pk, assignee_id=self.customer.pk)

    def test_category_rights_and_new_to_classified_flow(self):
        """Категория — ГИП/РО/админ (оператор почты); new → classified."""
        email, _ = self._create_email('mid-k1@example.ru')
        self.assertTrue(can_change_category(self.admin_user))
        self.assertFalse(can_change_category(self.developer))
        set_email_category(self.gip, email.pk, 'IRD_REQUEST', confidence=0.9)
        email.refresh_from_db()
        self.assertEqual(email.category, 'IRD_REQUEST')
        self.assertEqual(email.status, IncomingEmail.Status.CLASSIFIED)
        self.assertEqual(email.category_confidence, 0.9)
        with self.assertRaises(PermissionDenied):
            set_email_category(self.developer, email.pk, 'INFO')
        with self.assertRaises(ValueError):
            set_email_category(self.gip, email.pk, 'UNKNOWN_CODE')

    def test_spam_rights_restore_keeps_category(self):
        """«Спам» — оператор почты (ГИП/РО/админ); восстановление обратимо."""
        email, _ = self._create_email('mid-s2@example.ru')
        self.assertTrue(can_mark_spam(self.gip))
        self.assertFalse(can_mark_spam(self.developer))
        set_email_category(self.gip, email.pk, 'INFO')
        mark_email_as_spam(self.gip, email.pk)
        email.refresh_from_db()
        self.assertEqual(email.status, IncomingEmail.Status.SPAM)
        restored = restore_email_from_spam(self.gip, email.pk)
        self.assertEqual(restored.status, IncomingEmail.Status.CLASSIFIED)
        # Без категории — возврат в new.
        email2, _ = self._create_email('mid-s3@example.ru')
        mark_email_as_spam(self.manager, email2.pk)
        restored2 = restore_email_from_spam(self.admin_user, email2.pk)
        self.assertEqual(restored2.status, IncomingEmail.Status.NEW)

    def test_status_transition_matrix_and_rights(self):
        """Матрица переходов (правило 2 Спеки) и право ГИП/РО."""
        email, _ = self._create_email('mid-st@example.ru')
        with self.assertRaises(ValueError):
            change_status(self.gip, email.pk, 'registered')  # new → registered
        change_status(self.gip, email.pk, 'classified')
        change_status(self.gip, email.pk, 'registered')
        change_status(self.gip, email.pk, 'archived')
        with self.assertRaises(ValueError):
            change_status(self.gip, email.pk, 'classified')  # archived — финал
        self.assertEqual(
            IncomingEmail.objects.get(pk=email.pk).status,
            IncomingEmail.Status.ARCHIVED,
        )
        fresh, _ = self._create_email('mid-st2@example.ru')
        with self.assertRaises(PermissionDenied):
            change_status(self.developer, fresh.pk, 'classified')

    def test_overdue_filter_by_due_date(self):
        """Фильтр «срок»: просроченные и срок в пределах недели."""
        overdue, _ = self._create_email('mid-o1@example.ru')
        overdue.due_date = self.yesterday()
        overdue.save(update_fields=['due_date'])
        fresh, _ = self._create_email('mid-o2@example.ru')
        fresh.due_date = self.tomorrow()
        fresh.save(update_fields=['due_date'])
        without_due, _ = self._create_email('mid-o3@example.ru')
        overdue_ids = overdue_email_ids(self.gip)
        self.assertIn(overdue.pk, overdue_ids)
        self.assertNotIn(fresh.pk, overdue_ids)
        week_ids = overdue_email_ids(self.gip, within_days=7)
        self.assertIn(fresh.pk, week_ids)
        self.assertNotIn(without_due.pk, week_ids)
