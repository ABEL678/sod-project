"""P-1: исходящие письма — черновик, полиморфная ссылка, отправка
через порт с регистрацией «ИСХ-YY-N» (Спека P1)."""

from django.core.exceptions import PermissionDenied

from mail.adapters.null_transport import NullTransport
from mail.domain.models import OutgoingEmail
from mail.domain.services import create_outgoing_email, send_outgoing_email

from mail.tests.base import MailTestBase


class OutgoingDraftTests(MailTestBase):
    """Черновик исходящего письма и валидация адресов."""

    def test_draft_without_number_until_sent(self):
        email = create_outgoing_email(
            self.gip, 'Ответ на запрос',
            to_addresses=['zakaz@example.ru'],
            cc_addresses=['copy@example.ru'],
            body_text='Направляем ответ…',
        )
        self.assertEqual(email.status, OutgoingEmail.Status.DRAFT)
        self.assertEqual(email.registered_no, '')
        self.assertEqual(email.company, self.company)
        self.assertEqual(email.to_addresses, ['zakaz@example.ru'])

    def test_address_validation(self):
        """Адресаты обязательны и должны содержать адрес."""
        with self.assertRaises(ValueError):
            create_outgoing_email(self.gip, 'Пусто', to_addresses=[])
        with self.assertRaises(ValueError):
            create_outgoing_email(self.gip, 'Кривой', to_addresses=['not-an-address'])

    def test_related_object_is_polymorphic_link(self):
        """related_object — полиморфная ссылка (contenttypes) на задание."""
        task = self._make_task('Связь с письмом')
        email = create_outgoing_email(
            self.gip, 'Re: запрос',
            to_addresses=['zakaz@example.ru'],
            related_object=task,
        )
        self.assertEqual(email.related_object.pk, task.pk)
        self.assertEqual(email.content_type.model, 'designtask')


class OutgoingSendTests(MailTestBase):
    """Отправка через порт MailTransport и номер «ИСХ-YY-N»."""

    def test_send_registers_ish_number(self):
        """Отправка: статус sent, sent_at, сквозной «ИСХ-YY-N»."""
        email = create_outgoing_email(
            self.gip, 'Ответ', to_addresses=['zakaz@example.ru'],
        )
        transport = NullTransport()
        sent = send_outgoing_email(self.gip, email.pk, transport=transport)
        self.assert_ish_no(sent.registered_no)
        self.assertEqual(sent.status, OutgoingEmail.Status.SENT)
        self.assertIsNotNone(sent.sent_at)
        self.assertEqual(len(transport.sent), 1)
        # Повторная отправка отправленного запрещена.
        with self.assertRaises(ValueError):
            send_outgoing_email(self.gip, email.pk, transport=transport)

    def test_send_failure_marks_failed_without_number(self):
        """Отказ транспорта — статус failed, номер не расходуется."""
        email = create_outgoing_email(
            self.gip, 'Ответ', to_addresses=['zakaz@example.ru'],
        )
        sent = send_outgoing_email(
            self.gip, email.pk, transport=NullTransport(send_ok=False),
        )
        self.assertEqual(sent.status, OutgoingEmail.Status.FAILED)
        self.assertEqual(sent.registered_no, '')
        # После ошибки повторная отправка разрешена и успешна.
        ok = send_outgoing_email(self.gip, email.pk, transport=NullTransport())
        self.assertEqual(ok.status, OutgoingEmail.Status.SENT)

    def test_send_rights_and_per_company_numbering(self):
        """Отправка — ГИП/РО; чужое письмо недоступно; счётчики независимы."""
        email_a = create_outgoing_email(
            self.gip, 'Ответ A', to_addresses=['a@example.ru'],
        )
        with self.assertRaises(PermissionDenied):
            send_outgoing_email(self.developer, email_a.pk, transport=NullTransport())
        with self.assertRaises(ValueError):
            send_outgoing_email(self.other_gip, email_a.pk, transport=NullTransport())
        sent_a = send_outgoing_email(self.gip, email_a.pk, transport=NullTransport())
        email_b = create_outgoing_email(
            self.other_gip, 'Ответ B', to_addresses=['b@example.ru'],
        )
        sent_b = send_outgoing_email(self.other_gip, email_b.pk, transport=NullTransport())
        self.assertEqual(sent_a.registered_no, sent_b.registered_no)
        self.assertEqual(sent_a.company, self.company)
        self.assertEqual(sent_b.company, self.other_company)
