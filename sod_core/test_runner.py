"""Тестовый раннер СОД: нейтральность сьюта к локальному ``.env``.

CI проекта и локальный профиль ``.env.example`` выставляют
``DJANGO_SECURE_SSL_REDIRECT`` и ``DJANGO_SECURE_COOKIES`` в ``False``.
Локальный ``.env`` может содержать ``True``; тогда тестовый клиент получает
302 на https, secure-cookie не отправляется и краснеют сотни тестов, не
связанных с проверяемым поведением (аудит p2, 06.12.2026).

Раннер на время тестовой сессии фиксирует оба флага в ``False`` независимо
от ``.env``:

* родительский процесс — ``pin_secure_flags()`` в
  :meth:`SodDiscoverRunner.setup_test_environment` до сборки сьюта;
* spawn-воркеры ``--parallel`` (Windows) — ``init_worker``: Django
  импортирует настройки в воркере заново из окружения, поэтому одной правки
  родителя недостаточно. Окружение родителя наследуется воркерами
  (``DJANGO_SECURE_*`` уже ``False``), а ``pin_secure_flags()`` после
  инициализации воркера страхует forkserver-сценарий.

Второй пин того же раннера — ``pin_password_hashers()``: в тестовой сессии
``PASSWORD_HASHERS`` сужается до штатного ``MD5PasswordHasher``. PBKDF2
(по умолчанию в Django 6.1 — 1 500 000 итераций) считает один пароль ≈ 1,2 с,
а сьют создаёт тысячи пользователей; на проверяемую логику это время не
влияет, поэтому в тестах хешер заменяется на быстрый. Сброс кешей
``get_hashers``/``get_hashers_by_algorithm`` нужен потому, что Django кеширует
экземпляры хешеров на процесс.

Прод-ветки ``sod_core/settings.py`` не меняются: значения по умолчанию,
парсинг ``env_bool`` и ``PASSWORD_HASHERS`` из Django остаются штатными, вся
нейтрализация подключается только через ``TEST_RUNNER`` (``manage.py test``),
который приложение в проде не использует.
"""

from __future__ import annotations

import os

from django.conf import settings
from django.contrib.auth import hashers
from django.test.runner import DiscoverRunner, ParallelTestSuite, _init_worker

# Значения для тестовой сессии (как в CI проекта).
SECURE_FLAGS = {
    'DJANGO_SECURE_SSL_REDIRECT': 'False',
    'DJANGO_SECURE_COOKIES': 'False',
}

# Штатный быстрый хешер Django. Тестам важна проверка пароля, а не
# криптостойкость хранения: PBKDF2 в прод-настройках остаётся нетронутым.
TEST_PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']


def pin_secure_flags() -> None:
    """Фиксирует флаги в окружении и в уже загруженных настройках."""
    os.environ.update(SECURE_FLAGS)
    settings.SECURE_SSL_REDIRECT = False
    settings.SESSION_COOKIE_SECURE = False
    settings.CSRF_COOKIE_SECURE = False


def pin_password_hashers() -> None:
    """Сужает ``PASSWORD_HASHERS`` до MD5 на время тестовой сессии."""
    settings.PASSWORD_HASHERS = list(TEST_PASSWORD_HASHERS)
    # Django кеширует хешеры на процесс (functools.lru_cache): без сброса
    # первый же вызов вернул бы PBKDF2, построенный до пина.
    hashers.get_hashers.cache_clear()
    hashers.get_hashers_by_algorithm.cache_clear()


def pin_test_settings() -> None:
    """Все пины тестовой сессии: HTTP-флаги и быстрый хешер паролей."""
    pin_secure_flags()
    pin_password_hashers()


def _init_worker_with_test_settings(counter, *args, **kwargs):
    """Инициализация воркера ``--parallel``: пины после импорта settings."""
    _init_worker(counter, *args, **kwargs)
    pin_test_settings()


class SodParallelTestSuite(ParallelTestSuite):
    """Параллельный сьют: каждый воркер работает с нейтральными флагами."""

    init_worker = _init_worker_with_test_settings


class SodDiscoverRunner(DiscoverRunner):
    """Тестовый раннер СОД: сьют не зависит от значений локального ``.env``."""

    parallel_test_suite = SodParallelTestSuite

    def setup_test_environment(self, **kwargs):
        pin_test_settings()
        super().setup_test_environment(**kwargs)
