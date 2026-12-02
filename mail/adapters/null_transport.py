"""NullTransport — тестовый адаптер порта MailTransport (правило 7 Спеки).

Обязателен по Спеке (P2: «адаптеры: ImapSmtpAdapter, NullTransport»);
реальный IMAP/SMTP — этап P-2, в P-1 не пишется. Адаптер отдаёт
очередь писем, переданную в конструктор (тесты подставляют RawEmail
с вложениями), отправка — no-op с признаком успеха.
"""

from __future__ import annotations

from mail.ports.mail_transport import RawEmail


class NullTransport:
    """Заглушка транспорта для тестов и локальной приёмки."""

    def __init__(self, inbox: list[RawEmail] | None = None, send_ok: bool = True):
        # Копия очереди: адаптер не должен мутировать вход теста.
        self._inbox = list(inbox or [])
        self._send_ok = send_ok
        self.sent: list = []

    def fetch_new(self, account) -> list[RawEmail]:
        """Возвращает очередь целиком и очищает её (повтор — пусто)."""
        raws = self._inbox
        self._inbox = []
        return raws

    def send(self, msg) -> bool:
        """Фиксирует отправку; результат конфигурируется тестом."""
        self.sent.append(msg)
        return self._send_ok
