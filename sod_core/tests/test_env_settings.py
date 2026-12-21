"""Разбор окружения и fail-closed разрешение ``DJANGO_SECRET_KEY``.

Шаг В0.3 (решения владельца А2/А3): числовые env читаются одним helper'ом
с логом и мягким фолбэком, заглушка ``DJANGO_SECRET_KEY`` из примеров при
``DEBUG=False`` отклоняется. Шаг В0.3-fix: при ``DEBUG=False`` отклоняются
также ключ с префиксом ``django-insecure-`` и ключ короче
``MIN_SECRET_KEY_LENGTH``; пустая строка у ``env_bool`` = «не задана» →
``default``. Тесты проверяют чистые функции ``sod_core/env.py``: настройки
не перезагружаются, прод-режим не поднимается, локальный ``.env`` на
результат не влияет.
"""

from __future__ import annotations

import importlib.util
import os
import warnings
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from sod_core import test_runner
from sod_core.env import (
    DEV_SECRET_KEY,
    MIN_SECRET_KEY_LENGTH,
    PLACEHOLDER_SECRET_KEY,
    env_bool,
    env_float,
    env_int,
    env_llm_limit,
    resolve_secret_key,
)

TEST_ENV_NAME = 'SOD_TEST_ENV_VALUE'


class EnvBoolTests(SimpleTestCase):
    """Флаги: True/False/1/0; пустая строка = «не задана» → default."""

    def test_truthy_values(self):
        for raw in ('True', 'true', 'TRUE', '1', 'yes', 'on', ' True '):
            with mock.patch.dict(os.environ, {TEST_ENV_NAME: raw}):
                self.assertTrue(env_bool(TEST_ENV_NAME), raw)

    def test_falsy_values(self):
        for raw in ('False', 'false', 'FALSE', '0', 'no', 'off', ' False '):
            with mock.patch.dict(os.environ, {TEST_ENV_NAME: raw}):
                self.assertFalse(env_bool(TEST_ENV_NAME, True), raw)

    def test_empty_string_returns_default(self):
        # Пустая переменная = «не задана» → default (шаг В0.3-fix: как у
        # env_int/env_float/env_list и как написано в докстринге модуля).
        with mock.patch.dict(os.environ, {TEST_ENV_NAME: ''}):
            self.assertFalse(env_bool(TEST_ENV_NAME, False))
            self.assertTrue(env_bool(TEST_ENV_NAME, True))

    def test_whitespace_string_returns_default(self):
        with mock.patch.dict(os.environ, {TEST_ENV_NAME: '   '}):
            self.assertFalse(env_bool(TEST_ENV_NAME, False))
            self.assertTrue(env_bool(TEST_ENV_NAME, True))

    def test_unset_returns_default(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(TEST_ENV_NAME, None)
            self.assertFalse(env_bool(TEST_ENV_NAME, False))
            self.assertTrue(env_bool(TEST_ENV_NAME, True))


class EnvIntTests(SimpleTestCase):
    """Целые: разбор, пробелы, опечатка с логом и фолбэком."""

    def test_valid_values(self):
        for raw, expected in (('60', 60), (' 30 ', 30), ('0', 0), ('-5', -5)):
            with mock.patch.dict(os.environ, {TEST_ENV_NAME: raw}):
                self.assertEqual(env_int(TEST_ENV_NAME, 7), expected)

    def test_invalid_value_logs_and_falls_back(self):
        with mock.patch.dict(os.environ, {TEST_ENV_NAME: '60s'}):
            with self.assertLogs('sod_core.env', level='WARNING') as logs:
                self.assertEqual(env_int(TEST_ENV_NAME, 240), 240)
        self.assertIn(TEST_ENV_NAME, '\n'.join(logs.output))
        self.assertIn('60s', '\n'.join(logs.output))

    def test_empty_and_unset_use_default(self):
        with mock.patch.dict(os.environ, {TEST_ENV_NAME: '   '}):
            self.assertEqual(env_int(TEST_ENV_NAME, 240), 240)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(TEST_ENV_NAME, None)
            self.assertEqual(env_int(TEST_ENV_NAME, 240), 240)


class EnvFloatTests(SimpleTestCase):
    """Вещественные (температура классификации): тот же контракт фолбэка."""

    def test_valid_and_invalid_values(self):
        with mock.patch.dict(os.environ, {TEST_ENV_NAME: '0.5'}):
            self.assertEqual(env_float(TEST_ENV_NAME, 0.0), 0.5)
        with mock.patch.dict(os.environ, {TEST_ENV_NAME: '0'}):
            self.assertEqual(env_float(TEST_ENV_NAME, 0.3), 0.0)
        with mock.patch.dict(os.environ, {TEST_ENV_NAME: 'zero'}):
            with self.assertLogs('sod_core.env', level='WARNING'):
                self.assertEqual(env_float(TEST_ENV_NAME, 0.3), 0.3)


class EnvLLMLimitTests(SimpleTestCase):
    """Лимиты LLM: сырая строка, без подмены на 0.0 (иначе fail-open)."""

    def test_valid_and_invalid_values_are_returned_raw(self):
        for raw, expected in (
            ('1.5', '1.5'),
            (' 0.25 ', '0.25'),
            ('0', '0'),
            ('abc', 'abc'),
            ('0,5', '0,5'),
            ('-1', '-1'),
            ('nan', 'nan'),
            ('inf', 'inf'),
        ):
            with mock.patch.dict(os.environ, {TEST_ENV_NAME: raw}):
                self.assertEqual(env_llm_limit(TEST_ENV_NAME), expected)

    def test_empty_whitespace_and_unset_become_empty_string(self):
        for raw in ('', '   '):
            with mock.patch.dict(os.environ, {TEST_ENV_NAME: raw}):
                self.assertEqual(env_llm_limit(TEST_ENV_NAME), '')
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(TEST_ENV_NAME, None)
            self.assertEqual(env_llm_limit(TEST_ENV_NAME), '')


class SecretKeyResolutionTests(SimpleTestCase):
    """Заглушка, ``django-insecure-*`` и короткий ключ отклоняются при DEBUG=False."""

    LEGIT_KEY = 'g7fq2-9xkd4-lm0zr-5tbc8-wp1ns-3vghy-6jake-2mufd-8qoxr-4b'
    MIN_LENGTH_KEY = 'Zx9Qw2Er7Ty4Ui6Op8As0Df3Gh5Jk1Lz'
    SHORT_KEY = 'short-key-1234567890'
    INSECURE_KEY = 'django-insecure-a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6'

    def test_placeholder_rejected_in_debug_false(self):
        with self.assertRaises(ImproperlyConfigured) as ctx:
            resolve_secret_key(
                PLACEHOLDER_SECRET_KEY, debug=False, raw_debug='False',
            )
        message = str(ctx.exception)
        self.assertIn('заглушка из примера', message)
        self.assertIn('задайте боевой ключ', message)

    def test_dev_secret_key_rejected_in_debug_false(self):
        with self.assertRaises(ImproperlyConfigured) as ctx:
            resolve_secret_key(DEV_SECRET_KEY, debug=False, raw_debug='False')
        message = str(ctx.exception)
        self.assertIn('django-insecure-', message)
        self.assertIn('dev-ключ', message)
        self.assertIn('.env.production.example', message)

    def test_insecure_prefix_key_rejected_in_debug_false(self):
        with self.assertRaises(ImproperlyConfigured) as ctx:
            resolve_secret_key(
                self.INSECURE_KEY, debug=False, raw_debug='False',
            )
        self.assertIn('django-insecure-', str(ctx.exception))

    def test_short_key_rejected_in_debug_false(self):
        self.assertLess(len(self.SHORT_KEY), MIN_SECRET_KEY_LENGTH)
        with self.assertRaises(ImproperlyConfigured) as ctx:
            resolve_secret_key(self.SHORT_KEY, debug=False, raw_debug='False')
        message = str(ctx.exception)
        self.assertIn('короче', message)
        self.assertIn(str(MIN_SECRET_KEY_LENGTH), message)

    def test_key_at_minimum_length_passes_in_debug_false(self):
        self.assertEqual(len(self.MIN_LENGTH_KEY), MIN_SECRET_KEY_LENGTH)
        key, debug = resolve_secret_key(
            self.MIN_LENGTH_KEY, debug=False, raw_debug='False',
        )
        self.assertEqual(key, self.MIN_LENGTH_KEY)
        self.assertFalse(debug)

    def test_long_key_of_56_chars_passes_in_debug_false(self):
        self.assertEqual(len(self.LEGIT_KEY), 56)
        key, debug = resolve_secret_key(
            self.LEGIT_KEY, debug=False, raw_debug='False',
        )
        self.assertEqual(key, self.LEGIT_KEY)
        self.assertFalse(debug)

    def test_legit_key_passes_in_debug_false(self):
        key, debug = resolve_secret_key(
            self.LEGIT_KEY, debug=False, raw_debug='False',
        )
        self.assertEqual(key, self.LEGIT_KEY)
        self.assertFalse(debug)

    def test_legit_key_passes_in_debug_true(self):
        key, debug = resolve_secret_key(
            self.LEGIT_KEY, debug=True, raw_debug='True',
        )
        self.assertEqual(key, self.LEGIT_KEY)
        self.assertTrue(debug)

    def test_short_key_passes_in_debug_true(self):
        # Dev-поведение не меняется: ограничения длины и префикса — только
        # для DEBUG=False.
        key, debug = resolve_secret_key(
            self.SHORT_KEY, debug=True, raw_debug='True',
        )
        self.assertEqual(key, self.SHORT_KEY)
        self.assertTrue(debug)

    def test_placeholder_in_debug_true_falls_back_to_dev_key(self):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            key, debug = resolve_secret_key(
                PLACEHOLDER_SECRET_KEY, debug=True, raw_debug='True',
            )
        self.assertEqual(key, DEV_SECRET_KEY)
        self.assertTrue(debug)
        self.assertTrue(
            any(item.category is RuntimeWarning for item in caught),
            'ожидалось предупреждение о dev-режиме',
        )

    def test_missing_key_rejected_when_debug_false_explicit(self):
        with self.assertRaises(ImproperlyConfigured):
            resolve_secret_key('', debug=False, raw_debug='False')

    def test_missing_key_without_env_switches_to_dev_mode(self):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            key, debug = resolve_secret_key('', debug=False, raw_debug=None)
        self.assertEqual(key, DEV_SECRET_KEY)
        self.assertTrue(debug)
        self.assertTrue(
            any(item.category is RuntimeWarning for item in caught),
        )


class SecureFlagsSessionTests(SimpleTestCase):
    """HTTP-флаги: разбор по env и подключение раннера только как TEST_RUNNER.

    Сьют не должен зависеть от значений ``DJANGO_SECURE_*`` в локальном
    ``.env``: вне тестовой сессии настройки читаются напрямую из окружения,
    нейтрализует их только раннер (``TEST_RUNNER``), а не сам settings.
    """

    def test_defaults_when_flags_unset(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for name in ('DJANGO_SECURE_SSL_REDIRECT', 'DJANGO_SECURE_COOKIES'):
                os.environ.pop(name, None)
            # Значения по умолчанию в settings.py: редирект — False,
            # cookies — not DEBUG (в тестовой сессии DEBUG=False).
            self.assertFalse(env_bool('DJANGO_SECURE_SSL_REDIRECT', False))
            self.assertTrue(env_bool('DJANGO_SECURE_COOKIES', True))

    def test_flags_parsed_from_env(self):
        with mock.patch.dict(
            os.environ,
            {
                'DJANGO_SECURE_SSL_REDIRECT': 'True',
                'DJANGO_SECURE_COOKIES': '0',
            },
        ):
            self.assertTrue(env_bool('DJANGO_SECURE_SSL_REDIRECT', False))
            self.assertFalse(env_bool('DJANGO_SECURE_COOKIES', True))

    def test_runner_is_connected_only_as_test_runner(self):
        self.assertEqual(
            settings.TEST_RUNNER, 'sod_core.test_runner.SodDiscoverRunner',
        )
        self.assertEqual(
            test_runner.SECURE_FLAGS,
            {
                'DJANGO_SECURE_SSL_REDIRECT': 'False',
                'DJANGO_SECURE_COOKIES': 'False',
            },
        )

    def test_settings_derive_flags_from_env_instead_of_neutralizing(self):
        """settings.py сам флаги не нейтрализует — только вычисляет из env.

        Поведенческая проверка (без чтения текста settings.py): отдельный
        экземпляр модуля настроек исполняется под управляемым окружением,
        где оба флага ``True``; значения настроек обязаны получиться
        ``True``. Нейтрализация в ``False`` — исключительно работа
        тестового раннера (``pin_secure_flags``), а не самих настроек.
        """
        settings_path = Path(settings.BASE_DIR) / 'sod_core' / 'settings.py'
        spec = importlib.util.spec_from_file_location(
            'sod_core_settings_env_probe', settings_path,
        )
        module = importlib.util.module_from_spec(spec)
        probe_env = {
            # Dev-режим: probe не зависит от боевого ключа локального .env.
            'DJANGO_DEBUG': 'True',
            'DJANGO_SECURE_SSL_REDIRECT': 'True',
            'DJANGO_SECURE_COOKIES': 'True',
        }
        if not os.environ.get('POSTGRES_DB'):
            # settings.py требует PostgreSQL-конфигурацию при импорте.
            probe_env['POSTGRES_DB'] = 'settings-probe'
        with mock.patch.dict(os.environ, probe_env):
            spec.loader.exec_module(module)
        self.assertTrue(module.SECURE_SSL_REDIRECT)
        self.assertTrue(module.SESSION_COOKIE_SECURE)
        self.assertTrue(module.CSRF_COOKIE_SECURE)


class PasswordHashersPinTests(SimpleTestCase):
    """Быстрый хешер паролей — пин тестового раннера, а не настройка.

    PBKDF2 (Django по умолчанию, 1 500 000 итераций) даёт ≈ 1,2 с на пароль;
    сьют создаёт тысячи пользователей. Раннер сужает ``PASSWORD_HASHERS`` до
    ``MD5PasswordHasher`` только в памяти процесса тестовой сессии, поэтому
    аутентификация проверяется как обычно, а прод-настройки не меняются.
    """

    def test_hashers_pinned_by_test_runner(self):
        self.assertEqual(
            list(settings.PASSWORD_HASHERS), test_runner.TEST_PASSWORD_HASHERS,
        )
        self.assertEqual(
            list(settings.PASSWORD_HASHERS)[0],
            'django.contrib.auth.hashers.MD5PasswordHasher',
        )

    def test_password_hashing_still_works_under_test_hashers(self):
        from django.contrib.auth.hashers import check_password, make_password

        encoded = make_password('Sod-Test-Pass-1')
        self.assertTrue(encoded.startswith('md5$'))
        self.assertTrue(check_password('Sod-Test-Pass-1', encoded))
        self.assertFalse(check_password('wrong-pass', encoded))

    def test_settings_module_keeps_django_default_hashers(self):
        """settings.py хешеры не переопределяет — прод остаётся на PBKDF2."""
        settings_path = Path(settings.BASE_DIR) / 'sod_core' / 'settings.py'
        spec = importlib.util.spec_from_file_location(
            'sod_core_settings_hashers_probe', settings_path,
        )
        module = importlib.util.module_from_spec(spec)
        probe_env = {'DJANGO_DEBUG': 'True'}
        if not os.environ.get('POSTGRES_DB'):
            probe_env['POSTGRES_DB'] = 'settings-probe'
        with mock.patch.dict(os.environ, probe_env):
            spec.loader.exec_module(module)
        self.assertFalse(hasattr(module, 'PASSWORD_HASHERS'))
