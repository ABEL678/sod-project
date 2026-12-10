"""P-7а-fix: регрессии по находкам аудита P-7а (К-1, В-1, В-2, М-1..М-3).

Тесты используют фикстуру P6aBase (компания, ящик ГИПа, объект «Северный»).
"""

from __future__ import annotations

from datetime import date as date_cls
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from mail.domain.models import EmailAttachment, IncomingEmail
from mail.domain.services import (
    import_eml,
    parse_due_date,
    visible_emails,
)
from mail.tests.test_p6a import P6aBase, build_eml


RFC2047_RAW = (
    b'Message-ID: <rfc2047-dedup@example.ru>\r\n'
    b'From: =?UTF-8?B?0JfQsNC60LDQt9GH0LjQuiDQntCe0J4=?= '
    b'<zakaz@example.ru>\r\n'
    b'To: gip@a.example.ru\r\n'
    b'Date: Fri, 05 Dec 2026 10:00:00 +0300\r\n'
    b'Subject: =?UTF-8?B?0KHQvtCy0LXRidCw0L3QuNC1INC/0L4g0L7QsdGK0LXQutGC0YMg'
    b'wqvQodC10LLQtdGA0L3Ri9C5wrs=?=\r\n'
    b'Content-Type: text/plain; charset=utf-8\r\n'
    b'\r\n'
    b'Body\r\n'
)


class ForeignUnconfirmedAccessTests(P6aBase):
    """К-1: чужие неподтверждённые письма недоступны даже почтовым ролям."""

    def setUp(self):
        super().setUp()
        self.other_gip = self._user('mail-gip2', 'gip', self.company)

    def _foreign_email(self):
        return self._import().email

    def _assert_card_denied(self, user):
        email = self._foreign_email()
        self.client.force_login(user)
        response = self.client.get(
            reverse('mail:email_card', args=[email.pk]),
        )
        self.assertIn(response.status_code, (403, 404), user.username)
        self.assertNotIn(
            'Прошу выполнить работы'.encode(),
            response.content,
            user.username,
        )

    def test_operator_cannot_get_foreign_unconfirmed_email(self):
        self._assert_card_denied(self.mail_operator)

    def test_gip_cannot_get_foreign_unconfirmed_email(self):
        self._assert_card_denied(self.other_gip)

    def test_manager_cannot_get_foreign_unconfirmed_email(self):
        self._assert_card_denied(self.manager)

    def test_operator_cannot_change_foreign_unconfirmed_category(self):
        email = self._foreign_email()
        self.client.force_login(self.mail_operator)
        response = self.client.post(
            reverse('mail:email_category', args=[email.pk]),
            {'category': 'INFO'},
        )
        self.assertIn(response.status_code, (403, 404))
        email.refresh_from_db()
        self.assertIsNone(email.category)
        self.assertEqual(email.status, IncomingEmail.Status.NEW)

    def test_other_company_user_cannot_get_email_by_id(self):
        email = self._foreign_email()
        self.client.force_login(self.other_gip)
        response = self.client.get(
            reverse('mail:email_card', args=[email.pk]),
        )
        self.assertEqual(response.status_code, 404)

    def test_attachment_of_foreign_email_is_not_downloadable(self):
        email = self._foreign_email()
        attachment = EmailAttachment.objects.create(
            incoming_email=email,
            filename='secret.pdf',
            size=4,
            sha256='0' * 64,
            file=SimpleUploadedFile('secret.pdf', b'%PDF'),
        )
        self.client.force_login(self.developer)
        response = self.client.get(
            reverse('mail:attachment_download', args=[attachment.pk]),
        )
        self.assertEqual(response.status_code, 404)


class OrphanedMailboxTests(P6aBase):
    """В-1: после удаления ящика ручное письмо видит только администратор."""

    def test_orphaned_email_hidden_from_owner_and_visible_to_admin(self):
        email = self._import().email
        self.mailbox.delete()
        email.refresh_from_db()
        self.assertIsNone(email.mailbox_id)

        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('mail:email_card', args=[email.pk]),
        )
        self.assertEqual(response.status_code, 404)
        self.assertNotIn(
            email.pk,
            set(visible_emails(self.gip).values_list('pk', flat=True)),
        )
        self.assertNotIn(
            email.pk,
            set(visible_emails(self.developer).values_list('pk', flat=True)),
        )
        self.assertIn(
            email.pk,
            set(visible_emails(self.admin_user).values_list('pk', flat=True)),
        )
        self.client.force_login(self.admin_user)
        response = self.client.get(
            reverse('mail:email_card', args=[email.pk]),
        )
        self.assertEqual(response.status_code, 200)


class ImportRaceTests(P6aBase):
    """В-2: частичный уникальный индекс и обработка IntegrityError."""

    def test_precheck_miss_is_caught_by_db_constraint(self):
        first = import_eml(
            build_eml(message_id='<race@example.ru>'),
            user=self.gip,
            mailbox=self.mailbox,
            classify=False,
        )
        self.assertTrue(first.created)

        real_select_related = IncomingEmail.objects.select_related
        calls = {'count': 0}

        def fake_select_related(*args, **kwargs):
            # Первый вызов — предпроверка дедупа: имитируем гонку и
            # заставляем её «не увидеть» уже созданное письмо. Второй —
            # обработчик IntegrityError — должен найти его по-настоящему.
            calls['count'] += 1
            if calls['count'] == 1:
                return IncomingEmail.objects.none()
            return real_select_related(*args, **kwargs)

        with patch.object(
            IncomingEmail.objects,
            'select_related',
            side_effect=fake_select_related,
        ):
            second = import_eml(
                build_eml(message_id='<race@example.ru>'),
                user=self.gip,
                mailbox=self.mailbox,
                classify=False,
            )

        self.assertFalse(second.created)
        self.assertTrue(second.duplicate)
        self.assertEqual(second.email.pk, first.email.pk)
        self.assertEqual(
            IncomingEmail.objects.filter(
                company=self.company,
                message_id='<race@example.ru>',
            ).count(),
            1,
        )


class Rfc2047AndDueDateTests(P6aBase):
    """М-3/М-2: RFC 2047-тема дедупится; срок — только при контексте."""

    def test_rfc2047_subject_reimport_dedups(self):
        first = import_eml(
            RFC2047_RAW,
            user=self.gip,
            mailbox=self.mailbox,
            classify=False,
        )
        second = import_eml(
            RFC2047_RAW,
            user=self.gip,
            mailbox=self.mailbox,
            classify=False,
        )
        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertTrue(second.duplicate)
        self.assertEqual(first.email.pk, second.email.pk)
        self.assertEqual(
            first.email.subject,
            'Совещание по объекту «Северный»',
        )
        self.assertEqual(
            IncomingEmail.objects.filter(
                company=self.company,
                message_id='<rfc2047-dedup@example.ru>',
            ).count(),
            1,
        )

    def test_due_date_requires_context_keyword(self):
        self.assertIsNone(parse_due_date('Прошу рассмотреть вопрос.'))
        self.assertIsNone(parse_due_date('Письмо от 05.12.2026.'))
        self.assertEqual(
            parse_due_date('Прошу выполнить. Срок до 15.01.2027.'),
            date_cls(2027, 1, 15),
        )
