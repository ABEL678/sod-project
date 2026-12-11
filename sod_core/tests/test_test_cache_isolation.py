"""Регрессия: кэш тестовой сессии не должен быть общим для процессов.

Корневая причина падения 11.12.2026 (`ApiTokenUiTests.test_create_token_shows_raw_once`):
сьют работал с прод-кэшем ``FileBasedCache`` на ``BASE_DIR/.cache``, который
один на все воркеры ``manage.py test --parallel 4`` и переживает прогон.
``cache.clear()`` из ``external_api/tests/test_k0_sections_api.py`` (setUp)
стирал ключ ``api_token_raw_*``, созданный другим воркером, поэтому на странице
токенов ``created_token`` оказывался ``None`` и тест падал на
``response.context["created_token"]["token"]``.

Раннер (`sod_core/test_runner.py`, `pin_isolated_caches`) переводит кэш на
``LocMemCache``: у каждого процесса свой. Тесты ниже фиксируют этот инвариант
и проверяют его на воспроизведении исходного сценария — чужой процесс чистит
общий файловый кэш.
"""

from __future__ import annotations

import os
import subprocess
import sys

from django.conf import settings
from django.core.cache import cache, caches
from django.core.cache.backends.filebased import FileBasedCache
from django.test import TestCase

# Ключ, имитирующий то, что один тест создаёт, а другой читает позже
# (raw-токен между POST и GET).
SUITE_KEY = 'test_cache_isolation:suite_state'
FOREIGN_KEY = 'test_cache_isolation:foreign_state'

# Другой процесс, работающий с общим файловым кэшем, как это делал воркер
# --parallel до правки: он пишет в то же место и делает cache.clear().
FOREIGN_PROCESS_CODE = """
import os

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'sod_core.settings')

import django

django.setup()

from django.conf import settings
from django.core.cache.backends.filebased import FileBasedCache

foreign = FileBasedCache(str(settings.BASE_DIR / '.cache'), dict())
foreign.set('{}', 'from-foreign-process', 300)
foreign.clear()
print('foreign-clear-done')
""".format(FOREIGN_KEY)


class TestCacheIsolationTests(TestCase):
    """Кэш сьюта изолирован от других процессов и от прод-настроек."""

    def test_suite_cache_is_process_local(self):
        # Инвариант раннера: тесты работают на LocMem, а не на общем файловом
        # кэше. Если пин из sod_core/test_runner.py уберут, тест покраснеет —
        # именно это состояние и приводило к флаку токенов.
        backend = caches['default']
        self.assertEqual(
            type(backend).__name__,
            'LocMemCache',
            "Кэш тестовой сессии должен быть процессным (LocMem); "
            f"получен {type(backend).__module__}.{type(backend).__name__}",
        )
        self.assertNotIsInstance(backend, FileBasedCache)

    def test_foreign_process_clear_does_not_wipe_suite_cache(self):
        # Состояние, которое тест создаёт и рассчитывает прочитать позже.
        cache.set(SUITE_KEY, 'suite-state', 300)
        self.assertEqual(cache.get(SUITE_KEY), 'suite-state')

        # Общий файловый кэш (место, где жил прод-кэш сьюта) — контрольная
        # метка: чужой процесс обязан её стереть, иначе сценарий не воспроизведён.
        shared = FileBasedCache(str(settings.BASE_DIR / '.cache'), {})
        shared.set(FOREIGN_KEY, 'shared-state', 300)

        env = dict(os.environ)
        env['DJANGO_SETTINGS_MODULE'] = 'sod_core.settings'
        result = subprocess.run(
            [sys.executable, '-c', FOREIGN_PROCESS_CODE],
            cwd=str(settings.BASE_DIR),
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )
        self.assertEqual(
            result.returncode,
            0,
            f"Другой процесс завершился с ошибкой: {result.stderr}",
        )
        self.assertIn('foreign-clear-done', result.stdout)

        # 1. Сценарий воспроизведён: общий файловый кэш действительно очищен.
        self.assertIsNone(
            shared.get(FOREIGN_KEY),
            "Другой процесс не очистил общий файловый кэш — сценарий "
            "воспроизведения не сработал",
        )
        # 2. Кэш сьюта выжил: он процессный, чужая уборка его не видит.
        self.assertEqual(
            cache.get(SUITE_KEY),
            'suite-state',
            "Чужой процесс стёр состояние кэша тестовой сессии: сьют снова "
            "работает на общем кэше (см. pin_isolated_caches)",
        )
