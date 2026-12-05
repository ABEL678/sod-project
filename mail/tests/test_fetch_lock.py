"""P-2: лок цикла сбора — порт FetchLock, RedisFetchLock (in-memory double),
LocalFetchLock (правило 7: тестовый адаптер для внешних сервисов).

Ключ и TTL по решению задания: ``mail:fetch:<account_id>``,
TTL = poll_interval × 2.

Приёмка D1: fakeredis заменён встроенным in-memory double — на чистой
среде и в CI mail поднимается без новых зависимостей (fakeredis в
requirements.txt не входит; добавление — только через согласование
владельца). Контракт двойника — только то, что использует
RedisFetchLock: ``set(nx, ex)``, ``get``, ``exists``, ``ttl``,
``delete``.
"""

from unittest import mock

from django.test import override_settings

from mail.adapters.local_lock import LocalFetchLock
from mail.adapters.mailbox_lock import (
    LocalMailboxLock,
    RedisMailboxLock,
    mailbox_lock_ttl,
)
from mail.adapters.redis_lock import RedisFetchLock
from mail.ports.mail_lock import FetchLock, lock_key, lock_ttl, mailbox_lock_key

from mail.tests.base import MailTestBase


class InMemoryRedis:
    """In-memory double redis-клиента (без новой зависимости, D1).

    Семантика ответов — как у redis-py: ``set`` → True/None (None —
    отказ nx), ``exists`` → 0/1, ``ttl`` → секунды (ключи double всегда
    с ex; нет ключа → -2), ``delete`` → 0/1. Однопоточный — гонок нет.
    """

    def __init__(self):
        self._store: dict[str, str] = {}
        self._expires: dict[str, int] = {}

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self._store:
            return None
        self._store[key] = value
        if ex is not None:
            self._expires[key] = int(ex)
        return True

    def get(self, key):
        return self._store.get(key)

    def exists(self, key):
        return 1 if key in self._store else 0

    def ttl(self, key):
        if key not in self._store:
            return -2
        return self._expires.get(key, -1)

    def delete(self, key):
        return 1 if self._store.pop(key, None) is not None else 0


class LockContractTests(MailTestBase):
    """Ключ/TTL лока и контракт порта."""

    def test_local_lock_satisfies_port(self):
        self.assertIsInstance(LocalFetchLock(self.account.pk), FetchLock)
        self.assertIsInstance(RedisFetchLock(self.account.pk, 300), FetchLock)

    def test_lock_key_and_ttl(self):
        self.assertEqual(lock_key(7), 'mail:fetch:7')
        self.assertEqual(lock_ttl(300), 600)
        self.assertEqual(lock_ttl(60), 120)
        # Защита от нулевого poll_interval: минимум 60 с.
        self.assertEqual(lock_ttl(0), 60)

    def test_local_lock_second_acquire_refused(self):
        first = LocalFetchLock(self.account.pk, 300)
        second = LocalFetchLock(self.account.pk, 300)
        self.assertTrue(first.acquire())
        self.assertFalse(second.acquire())
        first.release()
        self.assertTrue(second.acquire())
        second.release()


class RedisFetchLockTests(MailTestBase):
    """Redis-адаптер: захват, TTL, fail-safe при недоступности Redis."""

    def _fake_redis(self):
        return InMemoryRedis()

    def test_acquire_with_free_lock(self):
        client = self._fake_redis()
        lock = RedisFetchLock(self.account.pk, 300, client=client)
        self.assertTrue(lock.acquire())
        self.assertTrue(client.exists(lock_key(self.account.pk)))
        lock.release()
        self.assertFalse(client.exists(lock_key(self.account.pk)))

    def test_ttl_is_poll_interval_times_two(self):
        client = self._fake_redis()
        lock = RedisFetchLock(self.account.pk, 300, client=client)
        lock.acquire()
        ttl = client.ttl(lock_key(self.account.pk))
        self.assertLessEqual(ttl, 600)
        self.assertGreater(ttl, 590)
        lock.release()

    def test_second_lock_is_refused_until_release(self):
        client = self._fake_redis()
        first = RedisFetchLock(self.account.pk, 300, client=client)
        second = RedisFetchLock(self.account.pk, 300, client=client)
        self.assertTrue(first.acquire())
        self.assertFalse(second.acquire())
        first.release()
        self.assertTrue(second.acquire())
        second.release()

    def test_release_keeps_foreign_lock(self):
        """Приёмка D2: release снимает только свой лок (compare-and-delete
        по токену). Лок, перевзятый другим владельцем (наш истёк),
        остаётся на месте."""
        client = self._fake_redis()
        lock = RedisFetchLock(self.account.pk, 300, client=client)
        self.assertTrue(lock.acquire())
        # Лок перезаписан другим владельцем — наш токен уже не в ключе.
        client.set(lock_key(self.account.pk), 'foreign-owner-token', ex=600)
        with self.assertLogs('mail.adapters.redis_lock', level='WARNING'):
            lock.release()
        self.assertEqual(client.get(lock_key(self.account.pk)), 'foreign-owner-token')
        # Повторный release после чужого перевзятия — безвреден.
        lock.release()
        self.assertEqual(client.get(lock_key(self.account.pk)), 'foreign-owner-token')

    def test_redis_down_is_fail_safe_skip(self):
        """Redis недоступен → acquire() = False (пропуск), ошибки наружу
        нет (чек-лист §3.2; решение «пропуск» зафиксировано в отчёте)."""
        broken = mock.Mock()
        broken.set.side_effect = ConnectionError('no redis')
        lock = RedisFetchLock(self.account.pk, 300, client=broken)
        with self.assertLogs('mail.adapters.redis_lock', level='ERROR') as logs:
            self.assertFalse(lock.acquire())
        joined = '\n'.join(logs.output)
        self.assertIn('пропущен', joined)
        # Секрет ящика и ключ окружения в логе не фигурируют.
        self.assertNotIn('s3cret', joined)
        # Release без захвата — безопасен.
        lock.release()

    def test_default_client_takes_broker_url(self):
        """Без явного клиента — Redis.from_url(CELERY_BROKER_URL)."""
        with override_settings(CELERY_BROKER_URL='redis://test-host:6379/0'), \
                mock.patch('redis.Redis.from_url') as from_url:
            from_url.return_value = mock.Mock()
            lock = RedisFetchLock(self.account.pk, 300)
            from_url.return_value.set.return_value = True
            self.assertTrue(lock.acquire())
            from_url.assert_called_once_with('redis://test-host:6379/0')


class MailboxLockTtlTests(MailTestBase):
    """P-2-fix-2 (F-3/F-8): TTL лока поллера выше worst-case IMAP-цикла."""

    @override_settings(MAILBOX_CYCLE_TIME_BUDGET=240, MAIL_IMAP_TIMEOUT=60)
    def test_ttl_covers_cycle_budget(self):
        # max(4×60, 240 + 2×60) + 600 = 960 с.
        self.assertEqual(mailbox_lock_ttl(300), 960)
        # Для маленького poll_interval TTL не 2×60=120, а выше цикла.
        self.assertEqual(mailbox_lock_ttl(60), 960)
        self.assertEqual(mailbox_lock_ttl(0), 960)
        self.assertEqual(LocalMailboxLock(1, 60)._ttl, 960)

        client = InMemoryRedis()
        lock = RedisMailboxLock(1, 60, client=client)
        self.assertEqual(lock._ttl, 960)
        self.assertTrue(lock.acquire())
        self.assertEqual(client.ttl(mailbox_lock_key(1)), 960)
        lock.release()

    @override_settings(MAILBOX_CYCLE_TIME_BUDGET=120, MAIL_IMAP_TIMEOUT=30)
    def test_ttl_uses_settings(self):
        # max(4×30, 120 + 2×30) + 600 = 780; прежнее правило (2×300) не больше.
        self.assertEqual(mailbox_lock_ttl(300), 780)
        self.assertEqual(mailbox_lock_ttl(60), 780)

    @override_settings(MAILBOX_CYCLE_TIME_BUDGET=240, MAIL_IMAP_TIMEOUT=300)
    def test_ttl_covers_large_imap_timeout(self):
        """F-3: при большом таймауте TTL покрывает строгую оценку 5×T."""
        # max(4×300, 240 + 2×300) + 600 = 1800; 5×T = 1500.
        ttl = mailbox_lock_ttl(300)
        self.assertEqual(ttl, 1800)
        self.assertGreaterEqual(ttl, 5 * 300)
        self.assertGreaterEqual(ttl, 240 + 2 * 300)
        self.assertEqual(LocalMailboxLock(1, 300)._ttl, 1800)
