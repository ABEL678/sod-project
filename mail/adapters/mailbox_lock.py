"""Локи поллера рабочих ящиков Mailbox (P-7б).

Повторяют поведение локов P-2 (RedisFetchLock/LocalFetchLock), но в
своём пространстве ключей ``mail:poll:<mailbox_id>`` — id EmailAccount
и Mailbox не пересекаются. Наследование (а не правка P-2-адаптеров)
сохраняет сборщик EmailAccount неизменным (запрет этапа P-7б, п. 7).
"""

from __future__ import annotations

from mail.adapters.local_lock import LocalFetchLock
from mail.adapters.redis_lock import RedisFetchLock
from mail.ports.mail_lock import mailbox_lock_key


class RedisMailboxLock(RedisFetchLock):
    """Боевой redis-лок цикла поллера (ключ mail:poll:<id>)."""

    def __init__(self, mailbox_id: int, poll_interval: int, client=None):
        super().__init__(mailbox_id, poll_interval, client=client)
        self._key = mailbox_lock_key(mailbox_id)


class LocalMailboxLock(LocalFetchLock):
    """Тестовый лок цикла поллера (ключ mail:poll:<id>)."""

    def __init__(self, mailbox_id: int, poll_interval: int = 300):
        super().__init__(mailbox_id, poll_interval)
        self._key = mailbox_lock_key(mailbox_id)
