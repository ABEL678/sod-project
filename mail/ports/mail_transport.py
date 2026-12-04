"""Порт MailTransport (MASTER_SPEC_3_0.md, правило 7, P2).

Внешний мир (IMAP/SMTP-сервер организации) скрыт за протоколом: домен
никогда не импортирует imaplib/smtplib. Тестовые адаптеры обязательны
для каждого порта (правило 7) — для MailTransport это
``mail.adapters.null_transport.NullTransport`` (P-1); боевой
``ImapSmtpAdapter`` — этап P-2 (Спека, P2), в P-1 не пишется.

Контракт RawEmail: сборщик отдаёт распарсенное письмо (UID, Message-ID,
тело, вложения) и исходные RFC822-байты для архива. Разбор MIME —
задача адаптера транспорта (P-2), домен принимает уже готовый RawEmail.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:  # только для типов; цикл mail.domain.models ↔ ports запрещён
    from mail.domain.models import EmailAccount, OutgoingEmail


@dataclass
class RawAttachment:
    """Вложение сырого письма: имя, байты, MIME-тип (опционально)."""

    filename: str
    content: bytes
    content_type: str = ''


@dataclass
class RawEmail:
    """Сырое письмо, приходящее из транспорта.

    Идентификатором идемпотентности служит ``message_id`` (уникален в
    рамках ящика — уникальный индекс (email_account, message_id)).
    """

    message_id: str
    received_at: datetime
    uid: str = ''
    subject: str = ''
    sender_name: str = ''
    sender_email: str = ''
    body_text: str = ''
    body_html: str = ''
    raw_bytes: bytes | None = None
    attachments: list[RawAttachment] = field(default_factory=list)


@runtime_checkable
class MailTransport(Protocol):
    """Порт транспорта внешней почты: сбор и отправка.

    Методы заданы Спекой (P2): ``fetch_new(account) -> list[RawEmail]``
    и ``send(msg)``. Реализация обязана не терять письма при сбое
    сети между циклами (продолжение с последнего UID — P-2).
    """

    def fetch_new(self, account) -> list[RawEmail]:
        """Забирает новые письма ящика; повтор вызова не дублирует письма."""
        ...

    def send(self, msg) -> bool:
        """Отправляет исходящее письмо; True — принято транспортом."""
        ...


class MailConnectionError(RuntimeError):
    """Сбой соединения/аутентификации с внешним сервером (P-2).

    Сообщение безопасно для логов и UI: не содержит ни секрета ящика,
    ни MAIL_SECRET_KEY. Домен ловит его при цикле сбора — счётчик
    останова и алерт считаются в сервисах (mail.domain.services).
    """
