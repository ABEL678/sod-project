"""Локи поллера рабочих ящиков Mailbox (P-7б, TTL — P-2-fix).

Повторяют поведение локов P-2 (RedisFetchLock/LocalFetchLock), но в
своём пространстве ключей ``mail:poll:<mailbox_id>`` — id EmailAccount
и Mailbox не пересекаются. Наследование (а не правка P-2-адаптеров)
сохраняет сборщик EmailAccount неизменным (запрет этапа P-7б, п. 7).

P-2-fix (N1): TTL лока поллера выше worst-case цикла: бюджет выборки
(``MAILBOX_CYCLE_TIME_BUDGET``) + один сетевой таймаут
(``MAIL_IMAP_TIMEOUT``) + запас на разбор/сохранение уже скачанных
писем. Цель — исключить перекрытие двух циклов одного ящика, когда
цикл длиннее прежнего TTL = 2 × poll_interval.
"""

from __future__ import annotations

from django.conf import settings

from mail.adapters.local_lock import LocalFetchLock
from mail.adapters.redis_lock import RedisFetchLock
from mail.ports.mail_lock import mailbox_lock_key

# Запас на разбор/сохранение писем после выборки (с). Бюджет ограничивает
# только сетевую выборку; обработка уже скачанных писем идёт после неё.
MAILBOX_CYCLE_PROCESSING_MARGIN = 600


def _cycle_budget() -> float:
    """Бюджет времени цикла поллера (с), как в imap_mailbox._cycle_budget."""
    try:
        return max(
            float(getattr(settings, 'MAILBOX_CYCLE_TIME_BUDGET', 240) or 240),
            30.0,
        )
    except (TypeError, ValueError):
        return 240.0


def _imap_timeout() -> int:
    """Таймаут сети IMAP (с), как в imap_mailbox._imap_timeout."""
    try:
        return max(int(getattr(settings, 'MAIL_IMAP_TIMEOUT', 60) or 60), 1)
    except (TypeError, ValueError):
        return 60


def mailbox_lock_ttl(poll_interval: int) -> int:
    """TTL лока поллера: выше worst-case цикла (P-2-fix, N1).

    Worst-case цикла ≈ бюджет выборки + один сетевой таймаут (текущий
    FETCH успевает завершиться) + запас на разбор/сохранение. TTL не
    меньше прежнего правила poll_interval × 2 и минимум 60 с.
    """
    return max(
        int(poll_interval or 0) * 2,
        int(_cycle_budget() + _imap_timeout() + MAILBOX_CYCLE_PROCESSING_MARGIN),
        60,
    )


class RedisMailboxLock(RedisFetchLock):
    """Боевой redis-лок цикла поллера (ключ mail:poll:<id>)."""

    def __init__(self, mailbox_id: int, poll_interval: int, client=None):
        super().__init__(mailbox_id, poll_interval, client=client)
        self._key = mailbox_lock_key(mailbox_id)
        # P-2-fix (N1): TTL выше worst-case IMAP-цикла.
        self._ttl = mailbox_lock_ttl(poll_interval)


class LocalMailboxLock(LocalFetchLock):
    """Тестовый лок цикла поллера (ключ mail:poll:<id>)."""

    def __init__(self, mailbox_id: int, poll_interval: int = 300):
        super().__init__(mailbox_id, poll_interval)
        self._key = mailbox_lock_key(mailbox_id)
        # P-2-fix (N1): TTL выше worst-case IMAP-цикла.
        self._ttl = mailbox_lock_ttl(poll_interval)
