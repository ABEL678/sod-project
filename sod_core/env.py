"""Разбор переменных окружения и fail-closed разрешение секретов СОД.

Единая точка чтения ``env``: строки-списки, флаги, целые и вещественные
числа. Числовые парсеры не роняют старт приложения при опечатке в ``.env``:
значение попадает в лог (``logging``, WARNING) и подставляется значение по
умолчанию — образец поведения ``SHARE_LINK_TTL_DAYS`` (шаг В0.3, решение
владельца А2). Пустая строка и пробелы трактуются как «переменная не
задана»: возвращается ``default``.

Здесь же — :func:`resolve_secret_key`: fail-closed проверка
``DJANGO_SECRET_KEY`` (заглушка из примеров, ключ с префиксом
``django-insecure-`` и ключ короче :data:`MIN_SECRET_KEY_LENGTH` боевым
не считаются — шаг В0.3-fix).
"""

from __future__ import annotations

import logging
import os
import warnings

logger = logging.getLogger(__name__)

# Значения, которые считаются «истиной» у флага (регистр и пробелы не важны).
_TRUE_VALUES = ('1', 'true', 'yes', 'on')

# Публичный dev-ключ: используется только в dev-режиме (DEBUG=True).
DEV_SECRET_KEY = 'django-insecure-dev-only-change-me-in-production'

# Префикс публичных dev-ключей Django: при DEBUG=False запрещён целиком —
# такой ключ известен всем, кто читал исходники/примеры (шаг В0.3-fix).
DEV_SECRET_KEY_PREFIX = 'django-insecure-'

# Минимальная длина боевого ключа при DEBUG=False (шаг В0.3-fix): короткий
# ключ перебирается, поэтому прод с ним недопустим.
MIN_SECRET_KEY_LENGTH = 32

# Значение-заглушка из .env.example / .env.production.example: публично
# известно, поэтому боевым ключом не считается (шаг В0.3, решение А2).
PLACEHOLDER_SECRET_KEY = 'replace-with-a-long-random-string'


def env_bool(name: str, default: bool = False) -> bool:
    """Читает булево значение из переменной окружения.

    Пустая строка и строка из пробелов трактуются как «переменная не
    задана» → ``default`` (как у ``env_int``/``env_float``/``env_list``).
    Непустое значение: ``1/true/yes/on`` без учёта регистра — True,
    прочее — False.
    """
    value = os.environ.get(name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in _TRUE_VALUES


def env_list(name: str, default=()) -> list[str]:
    """Читает список значений, разделённых запятой, из переменной окружения."""
    value = os.environ.get(name)
    if not value:
        return list(default)
    return [item.strip() for item in value.split(',') if item.strip()]


def env_int(name: str, default: int) -> int:
    """Читает целое число; опечатка — warning в лог и ``default``."""
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning(
            '%s has invalid value %r; falling back to %s', name, raw, default,
        )
        return default


def env_float(name: str, default: float) -> float:
    """Читает вещественное число; опечатка — warning в лог и ``default``."""
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return float(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning(
            '%s has invalid value %r; falling back to %s', name, raw, default,
        )
        return default


def env_llm_limit(name: str) -> str:
    """Читает лимит вызова LLM как сырую строку — без «глотающего» фолбэка.

    Для четырёх лимитов ``AI_LLM_MAX_*`` нельзя использовать :func:`env_float`:
    он превращает опечатку (``abc``, ``0,5``) в ``0.0`` — «лимит не задан» —
    и предохранитель бюджета молча отключается (fail-open). Здесь значение
    возвращается как есть (обрезанным по краям): ``''`` — переменная не
    задана/пуста, положительное число с точкой разберёт
    ``ai_checks.domain.llm_limits.resolve_limits``, а некорректное значение
    (нечисловое, отрицательное, NaN/Inf) дойдёт до резолвера и будет
    помечено ``invalid_settings`` (fail-closed).
    """
    raw = os.environ.get(name)
    if raw is None:
        return ''
    return str(raw).strip()


def resolve_secret_key(
    secret_key: str,
    debug: bool,
    raw_debug: str | None,
) -> tuple[str, bool]:
    """Возвращает ``(SECRET_KEY, DEBUG)`` по правилам fail-closed.

    * Боевой (непустой, не заглушка, не ``django-insecure-*`` и не короче
      :data:`MIN_SECRET_KEY_LENGTH`) ключ проходит без изменений —
      независимо от ``DEBUG``.
    * Заглушка :data:`PLACEHOLDER_SECRET_KEY` при ``DEBUG=False`` — отказ
      старта (:class:`django.core.exceptions.ImproperlyConfigured`): прод с
      публично известным ключом недопустим. При ``DEBUG=True`` заглушка
      заменяется dev-ключом с предупреждением.
    * Ключ с префиксом ``django-insecure-`` (включая :data:`DEV_SECRET_KEY`)
      при ``DEBUG=False`` — отказ старта.
    * Ключ короче :data:`MIN_SECRET_KEY_LENGTH` символов при ``DEBUG=False``
      — отказ старта.
    * Пустой ключ при явном ``DJANGO_DEBUG=False`` — отказ старта.
    * Пустой ключ в dev (или без ``DJANGO_DEBUG`` вовсе) — dev-ключ и
      предупреждение в консоль.
    """
    from django.core.exceptions import ImproperlyConfigured

    value = (secret_key or '').strip()

    if value == PLACEHOLDER_SECRET_KEY:
        if not debug:
            raise ImproperlyConfigured(
                'DJANGO_SECRET_KEY — заглушка из примера; задайте боевой ключ. '
                'DEBUG=False с публично известным ключом недопустим (подделка '
                'сессий/CSRF); боевой набор — .env.production.example.'
            )
        value = ''

    if value and not debug:
        if value.startswith(DEV_SECRET_KEY_PREFIX):
            raise ImproperlyConfigured(
                'DJANGO_SECRET_KEY начинается с django-insecure- — это '
                'публичный dev-ключ; при DEBUG=False он запрещён (подделка '
                'сессий/CSRF). Задайте собственный случайный ключ; генератор '
                'и боевой набор — .env.production.example.'
            )
        if len(value) < MIN_SECRET_KEY_LENGTH:
            raise ImproperlyConfigured(
                f'DJANGO_SECRET_KEY короче {MIN_SECRET_KEY_LENGTH} символов '
                f'(получено {len(value)}): при DEBUG=False нужен длинный '
                'случайный ключ, иначе он перебирается. Генератор и боевой '
                'набор — .env.production.example.'
            )

    if value:
        return value, debug

    if not debug and raw_debug is not None:
        raise ImproperlyConfigured(
            'DJANGO_DEBUG=False требует явный DJANGO_SECRET_KEY. '
            'Задайте его в окружении или .env — публичный dev-ключ '
            'в продакшене запрещён.'
        )

    warnings.warn(
        'СОД запущен в dev-режиме (DEBUG=True, публичный SECRET_KEY). '
        'Для продакшена задайте DJANGO_DEBUG=False и DJANGO_SECRET_KEY.',
        RuntimeWarning,
        stacklevel=2,
    )
    return DEV_SECRET_KEY, True
