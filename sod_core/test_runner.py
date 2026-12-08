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

Прод-ветки ``sod_core/settings.py`` не меняются: значения по умолчанию и
парсинг ``env_bool`` прежние, нейтрализация подключается только через
``TEST_RUNNER``.
"""

from __future__ import annotations

import os

from django.conf import settings
from django.test.runner import DiscoverRunner, ParallelTestSuite, _init_worker

# Значения для тестовой сессии (как в CI проекта).
SECURE_FLAGS = {
    'DJANGO_SECURE_SSL_REDIRECT': 'False',
    'DJANGO_SECURE_COOKIES': 'False',
}


def pin_secure_flags() -> None:
    """Фиксирует флаги в окружении и в уже загруженных настройках."""
    os.environ.update(SECURE_FLAGS)
    settings.SECURE_SSL_REDIRECT = False
    settings.SESSION_COOKIE_SECURE = False
    settings.CSRF_COOKIE_SECURE = False


def _init_worker_with_secure_flags(counter, *args, **kwargs):
    """Инициализация воркера ``--parallel``: флаги после импорта settings."""
    _init_worker(counter, *args, **kwargs)
    pin_secure_flags()


class SodParallelTestSuite(ParallelTestSuite):
    """Параллельный сьют: каждый воркер работает с нейтральными флагами."""

    init_worker = _init_worker_with_secure_flags


class SodDiscoverRunner(DiscoverRunner):
    """Тестовый раннер СОД: сьют не зависит от значений локального ``.env``."""

    parallel_test_suite = SodParallelTestSuite

    def setup_test_environment(self, **kwargs):
        pin_secure_flags()
        super().setup_test_environment(**kwargs)
