"""Маскирование секретов и ограничение длины метаданных трасс (шаг 4.6).

Чистый доменный модуль (только stdlib): без Django, БД и сети. Готов к
использованию рантаймом волны 5 перед записью ``AgentTraceSpan.meta``,
``AgentRunEvent.payload``, ``AgentAuditLog.details`` и аргументов/результатов
инструментов в трассу (design.md §8–§9, run-observability).

Что делает ``mask_secrets(value, max_length=...)``:

- рекурсивно обходит ``dict``/``list``/``tuple``/``str``, сохраняя структуру
  и типы контейнеров (числа, bool, ``None`` без изменений);
- значения полей с чувствительными именами (``authorization``, ``api_key``,
  ``apikey``, ``token``, ``password``, ``secret``, ``access_token``,
  ``refresh_token``, ``cookie``, ``set-cookie``, ``private_key`` и т.п.)
  заменяет на маску ``***`` целиком (``None``/пустая строка остаются как есть);
- в строках маскирует значения-токены: ``Bearer <...>``, ``Basic <base64>``,
  Fernet ``gAAAA…``, ``sk-…``, JWT ``eyJ…``, а также фрагменты вида
  ``api_key=...``, ``Authorization: ...``, ``"token": "..."``;
- ограничивает длину строк: по умолчанию ``DEFAULT_MAX_LENGTH=1000``
  символов, к усечённой строке добавляется маркер
  ``…[truncated N chars]`` (``max_length=None`` — без ограничения);
- ``mask_headers(headers)`` — маскирование заголовков HTTP (``Authorization``,
  ``Cookie``, ``Set-Cookie``, ``X-Api-Key`` и т.п.) с тем же лимитом длины.

Имена ключей проверяются по словам, поэтому счётчики ``tokens_in``/
``max_tokens``/``token_count`` не считаются секретами. Исходные значения
секретов в результат не попадают; маскирование идёт ДО усечения, чтобы
обрезка не оставила префикс токена.
"""

from __future__ import annotations

import re
from typing import Any

__all__ = [
    'MASK',
    'DEFAULT_MAX_LENGTH',
    'is_sensitive_key',
    'truncate_text',
    'mask_secrets',
    'mask_headers',
]

MASK = '***'

#: Лимит длины строки в метаданных трасс по умолчанию.
DEFAULT_MAX_LENGTH = 1000

#: Слова ключей, значение которых маскируется целиком.
SENSITIVE_KEY_WORDS = frozenset({
    'authorization',
    'authorisation',
    'apikey',
    'token',
    'password',
    'passwd',
    'pwd',
    'secret',
    'secrets',
    'cookie',
    'cookies',
    'credential',
    'credentials',
    'bearer',
})

#: Пары соседних слов ключа (``api_key``, ``x-api-key``, ``private_key``).
SENSITIVE_KEY_PAIRS = frozenset({
    ('api', 'key'),
    ('private', 'key'),
    ('access', 'key'),
    ('secret', 'key'),
    ('session', 'cookie'),
})

#: Слитные формы (camelCase): ``apiKey`` → ``apikey``, ``accessToken`` и т.п.
SENSITIVE_KEY_COMPACT = frozenset({
    'apikey',
    'accesstoken',
    'refreshtoken',
    'idtoken',
    'clientsecret',
    'privatekey',
    'authorization',
    'authorisation',
    'setcookie',
})

#: Слова-квалификаторы счётчиков: ``token_count``/``token_usage`` — не секрет.
_COUNTER_QUALIFIERS = frozenset({
    'count',
    'usage',
    'limit',
    'budget',
    'estimate',
    'estimates',
    'total',
    'max',
    'min',
    'in',
    'out',
    'num',
    'number',
})

_KEY_SPLIT_RE = re.compile(r'[^a-z0-9]+')
_COMPACT_RE = re.compile(r'[^a-z0-9]')

#: Значения-токены в строках. ``Bearer``/``Basic`` сохраняют схему, значение
#: заменяется на ``***``; остальные токены заменяются целиком.
_SECRET_KEY_ALTERNATIVE = (
    r'(?:authorization|api[_-]?key|apikey|access[_-]?token|refresh[_-]?token|'
    r'password|passwd|client[_-]?secret|secret[_-]?key|secret|token|cookie|'
    r'set-cookie)'
)

_TOKEN_PATTERNS = (
    (
        re.compile(r'\b(Bearer)\s+[A-Za-z0-9._~+/=\-]{4,}', re.IGNORECASE),
        r'\1 ' + MASK,
    ),
    (
        re.compile(r'\b(Basic)\s+[A-Za-z0-9+/=]{4,}', re.IGNORECASE),
        r'\1 ' + MASK,
    ),
    (re.compile(r'\bgAAAA[A-Za-z0-9_\-=]{8,}'), MASK),
    (re.compile(r'\bsk-[A-Za-z0-9_\-]{8,}'), MASK),
    (
        re.compile(
            r'\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}',
        ),
        MASK,
    ),
    (
        re.compile(
            r'(?i)(?P<key>\b' + _SECRET_KEY_ALTERNATIVE + r'\b)'
            r'(?P<sep>["\']?\s*[:=]\s*["\']?)'
            r'(?!(?:Bearer|Basic)\b)(?P<val>[^\s"\',;}\]]+)',
        ),
        r'\g<key>\g<sep>' + MASK,
    ),
)


def is_sensitive_key(key: Any) -> bool:
    """Имя поля похоже на секрет (словарная проверка, без подстрок-ловушек)."""
    if not isinstance(key, str):
        return False
    lower = key.strip().lower()
    if not lower:
        return False
    if _COMPACT_RE.sub('', lower) in SENSITIVE_KEY_COMPACT:
        return True
    parts = [part for part in _KEY_SPLIT_RE.split(lower) if part]
    for index, part in enumerate(parts):
        if part in SENSITIVE_KEY_WORDS:
            if part == 'token' and any(
                qualifier in _COUNTER_QUALIFIERS for qualifier in parts
            ):
                continue
            return True
        if index + 1 < len(parts) and (
            (part, parts[index + 1]) in SENSITIVE_KEY_PAIRS
        ):
            return True
    return False


def truncate_text(text: Any, max_length: int | None = DEFAULT_MAX_LENGTH) -> str:
    """Усечь строку до ``max_length`` с маркером ``…[truncated N chars]``."""
    value = text if isinstance(text, str) else str(text)
    if max_length is None:
        return value
    if isinstance(max_length, bool) or not isinstance(max_length, int) or max_length <= 0:
        raise ValueError('max_length должен быть целым > 0 или None')
    if len(value) <= max_length:
        return value
    removed = len(value) - max_length
    return f'{value[:max_length]}…[truncated {removed} chars]'


def _mask_text(text: str) -> str:
    result = text
    for pattern, replacement in _TOKEN_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def _mask_sensitive_value(value: Any) -> Any:
    if value is None or value == '':
        return value
    if isinstance(value, (dict, list, tuple)) and not value:
        return value
    return MASK


def _mask_value(value: Any, max_length: int | None) -> Any:
    if isinstance(value, str):
        return truncate_text(_mask_text(value), max_length)
    if isinstance(value, dict):
        masked: dict[Any, Any] = {}
        for key, item in value.items():
            out_key = key if isinstance(key, str) else str(key)
            if is_sensitive_key(key):
                masked[out_key] = _mask_sensitive_value(item)
            else:
                masked[out_key] = _mask_value(item, max_length)
        return masked
    if isinstance(value, list):
        return [_mask_value(item, max_length) for item in value]
    if isinstance(value, tuple):
        return tuple(_mask_value(item, max_length) for item in value)
    return value


def mask_secrets(
    value: Any, *, max_length: int | None = DEFAULT_MAX_LENGTH,
) -> Any:
    """Рекурсивно замаскировать секреты и усечь длинные строки.

    Возвращает значение той же структуры (новые контейнеры); исходный объект
    не изменяется.
    """
    return _mask_value(value, max_length)


def mask_headers(
    headers: Any, *, max_length: int | None = DEFAULT_MAX_LENGTH,
) -> Any:
    """Замаскировать чувствительные HTTP-заголовки и усечь длинные значения."""
    if not isinstance(headers, dict):
        return mask_secrets(headers, max_length=max_length)
    result: dict[Any, Any] = {}
    for key, value in headers.items():
        out_key = key if isinstance(key, str) else str(key)
        if is_sensitive_key(key):
            result[out_key] = _mask_sensitive_value(value)
        else:
            result[out_key] = _mask_value(value, max_length)
    return result
