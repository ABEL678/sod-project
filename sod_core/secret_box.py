"""Общий Fernet-механизм для секретов приложений (шаг T1, план v2).

Модуль не знает о приложениях: он не читает настройки, не называет
контуры и не задаёт политику «что делать с пустым значением или
не-Fernet-строкой». Политика остаётся у вызывающей стороны:

- почтовый контур (``mail.domain.crypto``) читает legacy-строку как есть
  и переводит любую проблему в ``MailSecretKeyError``;
- ИИ-контур (``ai_checks.domain.crypto``) строг: пусто → ``''``, всё
  прочее не Fernet → ``AISecretKeyError``.

Наружу отдаётся четыре операции: распознавание токена
(``is_fernet_token``), построение ``Fernet`` по ключу
(``fernet_from_key``), шифрование (``encrypt_with``) и расшифровка
(``decrypt_with``). Тексты исключений не содержат ни ключа, ни
открытого секрета — ключ в них не подставляется никогда.
"""

from __future__ import annotations

import base64
import binascii

from cryptography.fernet import Fernet

# Префикс Fernet-токена: версия 0x80 в base64. Быстрый предварительный
# фильтр при распознавании «уже зашифровано».
_FERNET_PREFIX = 'gAAAAA'

# Минимальная длина Fernet-токена в байтах: версия (1) + timestamp (8) +
# IV (16) + минимум один блок шифротекста (16) + HMAC (32) = 73.
_FERNET_MIN_BYTES = 73
_FERNET_OVERHEAD = 57  # 1 + 8 + 16 + 32; остаток кратен 16


def is_fernet_token(value: object) -> bool:
    """True, если строка — структурно корректный Fernet-токен.

    Проверяется не только префикс «gAAAAA», но и структура токена:
    base64-urlsafe, версия 0x80, минимальная длина и выравнивание
    шифротекста по 16 байт. Это не даёт принять обычный пароль,
    случайно начинающийся с «gAAAAA», за шифротекст.
    Ключ здесь не нужен: токен под другим ключом структурно остаётся
    Fernet-токеном, а его пригодность проверяет расшифровка.
    """
    if not value or not isinstance(value, str):
        return False
    if not value.startswith(_FERNET_PREFIX):
        return False
    try:
        raw = base64.urlsafe_b64decode(value.encode('ascii'))
    except (ValueError, binascii.Error, UnicodeEncodeError):
        return False
    return (
        len(raw) >= _FERNET_MIN_BYTES
        and raw[0] == 0x80
        and (len(raw) - _FERNET_OVERHEAD) % 16 == 0
    )


def fernet_from_key(key: str | bytes) -> Fernet:
    """Построить ``Fernet`` по ключу формата Fernet (32 байта base64).

    Пустой или неверный по формату ключ → ``ValueError``. Значение ключа
    в текст ошибки не подставляется.
    """
    if not key:
        raise ValueError('Ключ Fernet не задан')
    try:
        return Fernet(key if isinstance(key, bytes) else key.encode('ascii'))
    except (ValueError, TypeError, UnicodeEncodeError):
        raise ValueError(
            'Значение не является ключом Fernet (ожидаются 32 байта '
            'urlsafe-base64)',
        ) from None


def encrypt_with(fernet: Fernet, plain: str) -> str:
    """Открытый текст → Fernet-токен (ascii-строка для БД)."""
    return fernet.encrypt((plain or '').encode('utf-8')).decode('ascii')


def decrypt_with(fernet: Fernet, token: str) -> str:
    """Fernet-токен → открытый текст.

    Неверный ключ или битый токен → ``InvalidToken`` (из cryptography);
    решение, во что превратить ошибку, принимает вызывающая сторона.
    Токен обязан быть ascii-строкой (Fernet-токен всегда ascii).
    """
    return fernet.decrypt(token.encode('ascii')).decode('utf-8')
