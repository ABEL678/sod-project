"""Локи поллера рабочих ящиков Mailbox (P-7б, TTL — P-2-fix/fix-2).

Повторяют поведение локов P-2 (RedisFetchLock/LocalFetchLock), но в
своём пространстве ключей ``mail:poll:<mailbox_id>`` — id EmailAccount
и Mailbox не пересекаются. Наследование (а не правка P-2-адаптеров)
сохраняет сборщик EmailAccount неизменным (запрет этапа P-7б, п. 7).

P-2-fix-2 (F-3): TTL лока выше строгой верхней оценки сетевой части
цикла ``max(4×T, B + 2×T)`` (T — MAIL_IMAP_TIMEOUT, B — бюджет) плюс
запас на разбор/сохранение уже скачанных писем. Бюджет и таймаут —
из общего модуля ``mail.adapters.imap_limits`` (F-8: одна реализация
для адаптера и лока).
"""

from __future__ import annotations

from mail.adapters.imap_limits import mailbox_lock_ttl
from mail.adapters.local_lock import LocalFetchLock
from mail.adapters.redis_lock import RedisFetchLock
from mail.ports.mail_lock import mailbox_lock_key


class RedisMailboxLock(RedisFetchLock):
    """Боевой redis-лок цикла поллера (ключ mail:poll:<id>)."""

    def __init__(self, mailbox_id: int, poll_interval: int, client=None):
        super().__init__(mailbox_id, poll_interval, client=client)
        self._key = mailbox_lock_key(mailbox_id)
        # P-2-fix-2 (F-3): TTL выше worst-case IMAP-цикла.
        self._ttl = mailbox_lock_ttl(poll_interval)


class LocalMailboxLock(LocalFetchLock):
    """Тестовый лок цикла поллера (ключ mail:poll:<id>)."""

    def __init__(self, mailbox_id: int, poll_interval: int = 300):
        super().__init__(mailbox_id, poll_interval)
        self._key = mailbox_lock_key(mailbox_id)
        # P-2-fix-2 (F-3): TTL выше worst-case IMAP-цикла.
        self._ttl = mailbox_lock_ttl(poll_interval)
