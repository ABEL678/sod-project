"""RedisFetchLock — боевой адаптер FetchLock (P-2).

Реализация на redis-py (``redis==6.4.0`` уже в requirements.txt — новые
зависимости не добавляются; решения владельца от 02.12.2026). Django-кэш
``cache.lock`` не использован: дефолтный CACHES-бэкенд проекта —
FileBasedCache (метод ``lock()`` отсутствует), а django-redis — новая
зависимость, требующая согласования. Клиент берёт ``settings.
CELERY_BROKER_URL`` — Redis и так поднимает брокер Celery.

Fail-safe (чек-лист P-2 §3.2): Redis недоступен → лок не выдаётся,
``acquire()`` возвращает False (пропуск цикла, не ретрай — решение
зафиксировано в отчёте P-2), ошибка пишется в лог ERROR. Дубликатов
нет: без лока сбор не начинается.
"""

from __future__ import annotations

import logging
import uuid

from django.conf import settings

from mail.ports.mail_lock import lock_key, lock_ttl

logger = logging.getLogger(__name__)

# Приёмка D2: release снимает только свой лок — атомарное
# compare-and-delete по токену владельца (Lua на боевом Redis).
_RELEASE_SCRIPT = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then "
    "return redis.call('del', KEYS[1]) "
    "else return 0 end"
)


class RedisFetchLock:
    """Неблокирующий redis-лок одного цикла сбора (TTL = poll_interval × 2)."""

    def __init__(self, account_id: int, poll_interval: int, client=None):
        self._key = lock_key(account_id)
        self._ttl = lock_ttl(poll_interval)
        self._client = client
        self._token = None

    def _get_client(self):
        if self._client is None:
            import redis as redis_module

            self._client = redis_module.Redis.from_url(
                getattr(settings, 'CELERY_BROKER_URL', 'redis://localhost:6379/0'),
            )
        return self._client

    def acquire(self) -> bool:
        try:
            client = self._get_client()
        except Exception as error:  # noqa: BLE001 — конфигурация клиента
            logger.error('RedisFetchLock: клиент недоступен (%s)', type(error).__name__)
            return False
        try:
            # set(nx=True) — атомарный захват; значение — уникальный токен
            # владельца: по нему release снимает только свой лок (D2).
            token = uuid.uuid4().hex
            acquired = client.set(self._key, token, nx=True, ex=self._ttl)
            self._token = token if acquired else None
            return bool(acquired)
        except Exception as error:  # noqa: BLE001 — недоступность Redis
            # Fail-safe: пропуск + алерт в лог (чек-лист §3.2, решение «пропуск»).
            self._token = None
            logger.error(
                'RedisFetchLock %s: Redis недоступен — цикл пропущен '
                '(fail-safe, без ретрая): %s',
                self._key, type(error).__name__,
            )
            return False

    def release(self) -> None:
        if self._token is None:
            return
        token, self._token = self._token, None
        try:
            released = self._compare_and_delete(self._get_client(), token)
        except Exception as error:  # noqa: BLE001 — TTL подстрахует
            logger.warning('RedisFetchLock %s: release не удался (%s)', self._key, type(error).__name__)
            return
        if not released:
            # Чужой лок (истёк и перевзят другим воркером) не трогаем.
            logger.warning(
                'RedisFetchLock %s: лок не снят — токен не совпал '
                '(истёк или сменён владельцем)', self._key,
            )

    def _compare_and_delete(self, client, token: str) -> bool:
        """Compare-and-delete по токену (приёмка D2).

        Боевой Redis — атомарный Lua-скрипт; клиенты без ``eval``
        (in-memory double тестов, контракт D1) — через get+compare+
delete: двойник однопоточный, гонки между проверкой и удалением нет.
        """
        try:
            return bool(client.eval(_RELEASE_SCRIPT, 1, self._key, token))
        except AttributeError:
            current = client.get(self._key)
            if current is None or self._decode(current) != token:
                return False
            client.delete(self._key)
            return True

    @staticmethod
    def _decode(value) -> str:
        """redis-py возвращает bytes; double — str."""
        if isinstance(value, bytes):
            return value.decode()
        return str(value)
