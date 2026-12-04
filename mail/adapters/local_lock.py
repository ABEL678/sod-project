"""LocalFetchLock — тестовый адаптер FetchLock (правило 7 Спеки).

Локальная реализация без внешних сервисов: ``set`` захваченных
ключей процесса + ``threading.Lock`` под атомарность проверки.
Имитирует TTL-семантику достаточно для тестов: ``release`` возвращает
ключ в пул, «TTL» не эмулируется (тесты таймаутов не меряют).
"""

from __future__ import annotations

import threading

from mail.ports.mail_lock import lock_key


class LocalFetchLock:
    """Лок одного цикла сбора для тестов: второй захват того же ключа — отказ."""

    _held: dict[str, int] = {}
    _guard = threading.Lock()

    def __init__(self, account_id: int, poll_interval: int = 300):
        self._key = lock_key(account_id)
        self._ttl = max(int(poll_interval or 0) * 2, 60)
        self._acquired = False

    def acquire(self) -> bool:
        with self._guard:
            if self._key in self._held:
                return False
            self._held[self._key] = self._ttl
            self._acquired = True
            return True

    def release(self) -> None:
        with self._guard:
            if self._acquired:
                self._held.pop(self._key, None)
                self._acquired = False

    @classmethod
    def reset(cls) -> None:
        """Сброс всех локов (между тестами)."""
        with cls._guard:
            cls._held.clear()
