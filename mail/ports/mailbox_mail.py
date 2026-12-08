"""Порт IMAP-поллера рабочих ящиков Mailbox (P-7б).

Внешний мир (IMAP-сервер корпоративного ящика сотрудника) скрыт за
протоколом: домен не импортирует ``imaplib``. Тестовый транспорт —
подделка в ``mail/tests/providers.py`` (правило 7 Спеки); боевой —
``mail/adapters/imap_mailbox.MailboxImapAdapter``.

Контракт отличается от порта MailTransport P-2: поллер забирает СЫРЫЕ
RFC822-байты и разбирает их существующим доменным парсером
``mail.domain.eml.parse_eml`` (требование P-7б — не дублировать MIME-
разбор). Поэтому ``MailboxMessage`` несёт только UID и байты письма.

Watermark — атрибуты адаптера ``last_seen_uid``/``last_uidvalidity``
(как у ImapSmtpAdapter P-2): сигнатура ``fetch_new`` не меняется,
сервис сохраняет позицию на ящике.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class MailboxMessage:
    """Сырое письмо из IMAP: UID и RFC822-байты (разбор — в домене)."""

    uid: int
    raw_bytes: bytes


@runtime_checkable
class MailboxTransport(Protocol):
    """Порт IMAP-транспорта рабочего ящика (P-7б)."""

    last_seen_uid: str
    last_uidvalidity: str

    def fetch_new(self, mailbox) -> list[MailboxMessage]:
        """Забирает новые письма ящика; повтор вызова не дублирует письма."""
        ...

    def check_connection(self, mailbox) -> bool:
        """Синхронная проверка IMAP-логина без сбора писем."""
        ...
