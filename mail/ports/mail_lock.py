"""Порт FetchLock (P-2): защита от параллельных запусков сборщика.

Спека P2: «redis-лок от параллельных запусков» (псевдокод: lock
acquire → skipped). Правило 7 Спеки — тестовый адаптер обязателен:
для FetchLock это ``mail.adapters.local_lock.LocalFetchLock``
(threading, без внешних сервисов); боевой —
``mail.adapters.redis_lock.RedisFetchLock``.

Ключ и TTL (решение задания): ``mail:fetch:<account_id>``,
TTL = poll_interval × 2 — лок не живёт дольше двух интервалов опроса
и освобождается при падении воркера по таймауту.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

# Префикс ключа лока (Спека P2 псевдокод: "mail:fetch:{account.id}").
LOCK_KEY_TEMPLATE = 'mail:fetch:{account_id}'

# P-7б: лок поллера рабочего ящика Mailbox — отдельное пространство
# ключей, чтобы id EmailAccount и Mailbox не пересекались.
MAILBOX_LOCK_KEY_TEMPLATE = 'mail:poll:{mailbox_id}'


def lock_key(account_id: int) -> str:
    return LOCK_KEY_TEMPLATE.format(account_id=account_id)


def mailbox_lock_key(mailbox_id: int) -> str:
    return MAILBOX_LOCK_KEY_TEMPLATE.format(mailbox_id=mailbox_id)


def lock_ttl(poll_interval: int) -> int:
    """TTL лока = poll_interval × 2, минимум 60 с (защита от нулей)."""
    return max(int(poll_interval or 0) * 2, 60)


@runtime_checkable
class FetchLock(Protocol):
    """Неблокирующий лок цикла сбора одного ящика."""

    def acquire(self) -> bool:
        """True — лок захвачен, цикл разрешён; False — уже идёт другой запуск."""
        ...

    def release(self) -> None:
        """Освобождает лок (идемпотентно; TTL подстраховка)."""
        ...
