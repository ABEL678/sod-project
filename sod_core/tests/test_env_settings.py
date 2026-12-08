"""Разбор окружения и fail-closed разрешение ``DJANGO_SECRET_KEY``.

Шаг В0.3 (решения владельца А2/А3): числовые env читаются одним helper'ом
с логом и мягким фолбэком, заглушка ``DJANGO_SECRET_KEY`` из примеров при
``DEBUG=False`` отклоняется. Тесты проверяют чистые функции
``sod_core/env.py``: настройки не перезагружаются, прод-режим не
поднимается, локальный ``.env`` на результат не влияет.
"""

from __future__ import annotations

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
    PLACEHOLDER_SECRET_KEY,
    env_bool,
    env_float,
    env_int,
    resolve_secret_key,
)

TEST_ENV_NAME = 'SOD_TEST_ENV_VALUE'


class EnvBoolTests(SimpleTestCase):
    """Флаги: True/False/1/0 и пустая строка."""

    def test_truthy_values(self):
        for raw in ('True', 'true', 'TRUE', '1', 'yes', 'on', ' True '):
            with mock.patch.dict(os.environ, {TEST_ENV_NAME: raw}):
                self.assertTrue(env_bool(TEST_ENV_NAME), raw)

    def test_falsy_values(self):
        for raw in ('False', 'false', 'FALSE', '0', 'no', 'off', ' False '):
            with mock.patch.dict(os.environ, {TEST_ENV_NAME: raw}):
                self.assertFalse(env_bool(TEST_ENV_NAME, True), raw)

    def test_empty_string_is_false_not_default(self):
        # Заданная пустая переменная — «выключено», а не значение по умолчанию.
        with mock.patch.dict(os.environ, {TEST_ENV_NAME: ''}):
            self.assertFalse(env_bool(TEST_ENV_NAME, True))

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


class SecretKeyResolutionTests(SimpleTestCase):
    """Заглушка из примера отклоняется при DEBUG=False, боевой ключ проходит."""

    LEGIT_KEY = 'g7fq2-9xkd4-lm0zr-5tbc8-wp1ns-3vghy-6jake-2mufd-8qoxr-4b'

    def test_placeholder_rejected_in_debug_false(self):
        with self.assertRaises(ImproperlyConfigured) as ctx:
            resolve_secret_key(
                PLACEHOLDER_SECRET_KEY, debug=False, raw_debug='False',
            )
        message = str(ctx.exception)
        self.assertIn('заглушка из примера', message)
        self.assertIn('задайте боевой ключ', message)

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

    def test_settings_does_not_neutralize_flags_by_itself(self):
        source = (
            Path(settings.BASE_DIR) / 'sod_core' / 'settings.py'
        ).read_text(encoding='utf-8')
        # Нейтрализация — только в раннере: settings его не вызывает.
        self.assertNotIn('pin_secure_flags', source)
        self.assertNotIn('import test_runner', source)
