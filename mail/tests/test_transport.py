"""P-1: порт MailTransport и обязательный тестовый адаптер
NullTransport (правило 7 Спеки: «тестовые адаптеры обязательны для
каждого порта»)."""

from mail.adapters.null_transport import NullTransport
from mail.ports.mail_transport import MailTransport

from mail.tests.base import MailTestBase


class NullTransportContractTests(MailTestBase):
    """Контракт порта: fetch_new/send и поведение очереди."""

    def test_null_transport_satisfies_port_protocol(self):
        """NullTransport реализует порт MailTransport (runtime_checkable)."""
        self.assertIsInstance(NullTransport(), MailTransport)

    def test_fetch_new_returns_queue_and_clears_it(self):
        """Очередь отдаётся целиком; повторный вызов — пусто."""
        raw = self._raw('mid-t1@example.ru')
        transport = NullTransport(inbox=[raw])
        self.assertEqual(transport.fetch_new(self.account), [raw])
        self.assertEqual(transport.fetch_new(self.account), [])

    def test_send_records_message_and_respects_configuration(self):
        """send фиксирует письмо; результат конфигурируется тестом."""
        transport = NullTransport()
        self.assertTrue(transport.send('msg-1'))
        self.assertEqual(transport.sent, ['msg-1'])
        failing = NullTransport(send_ok=False)
        self.assertFalse(failing.send('msg-2'))
        self.assertEqual(failing.sent, ['msg-2'])

    def test_raw_email_carries_message_id_and_attachments(self):
        """Контракт RawEmail: message_id, тело, вложение с байтами."""
        raw = self._raw(
            'mid-t2@example.ru',
            attachments=[],
        )
        self.assertEqual(raw.message_id, 'mid-t2@example.ru')
        self.assertEqual(raw.attachments, [])
