"""Шифрование секретов ящиков — P-2 (контракт docs/patches/P-2_стенд.md §2).

Ключ — только из окружения (settings.MAIL_SECRET_KEY, формат Fernet:
32 байта urlsafe-base64). Поведение fail-closed (утверждено владельцем
02.12.2026):

- без ключа сбор/отправка не стартуют (MailSecretKeyError поднимается
  до соединения с сервером);
- открытый секрет в БД не пишется (EmailAccount.save() шифрует;
  без ключа запись открытого секрета запрещена — «тихого
  „сохраню как есть“» нет);
- неверный ключ — InvalidToken обработан: поднимается
  MailSecretKeyError, цикл падений не начинается, секрет не
  подменяется открытым текстом.

Секреты и ключ никогда не попадают в логи и сообщения об ошибках.
"""

from __future__ import annotations

import base64
import binascii

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


class MailSecretKeyError(RuntimeError):
    """Ключ MAIL_SECRET_KEY отсутствует/испорчен или не подходит.

    Ошибку безопасно показывать и логировать: она не содержит ни
    ключа, ни секрета.
    """


# Префикс Fernet-токена: версия 0x80 в base64. Используется как быстрый
# предварительный фильтр при распознавании «уже зашифровано».
_FERNET_PREFIX = 'gAAAAA'

# Минимальная длина Fernet-токена в байтах: версия (1) + timestamp (8) +
# IV (16) + минимум один блок шифротекста (16) + HMAC (32) = 73.
_FERNET_MIN_BYTES = 73
_FERNET_OVERHEAD = 57  # 1 + 8 + 16 + 32; остаток кратен 16


def _fernet() -> Fernet:
    """Fernet по ключу из окружения; без ключа — fail-closed."""
    key = getattr(settings, 'MAIL_SECRET_KEY', '') or ''
    if not key:
        raise MailSecretKeyError(
            'MAIL_SECRET_KEY не задан — сбор/отправка и запись секрета '
            'заблокированы (fail-closed, контракт P-2)',
        )
    try:
        return Fernet(key if isinstance(key, bytes) else key.encode('ascii'))
    except (ValueError, TypeError):
        # Формат ключа неверен — значение не выводим.
        raise MailSecretKeyError(
            'MAIL_SECRET_KEY не является ключом Fernet (ожидаются 44 '
            'символа urlsafe-base64) — fail-closed',
        )


def ensure_secret_key() -> None:
    """Проверяет, что MAIL_SECRET_KEY задан и корректен (fail-closed)."""
    _fernet()


def is_fernet_token(value: str) -> bool:
    """True, если строка — структурно корректный Fernet-токен.

    Проверяется не только префикс «gAAAAA», но и структура токена:
    base64-urlsafe, версия 0x80, минимальная длина и выравнивание
    шифротекста по 16 байт. Это не даёт принять обычный пароль,
    случайно начинающийся с «gAAAAA», за шифротекст (P-7б-fix, №10).
    Ключ здесь не нужен: токен под другим ключом структурно остаётся
    Fernet-токеном, а его пригодность проверяет ``decrypt_secret``.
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


def encrypt_secret(plain: str) -> str:
    """Открытый секрет → Fernet-токен (формат, пригодный для БД)."""
    if is_fernet_token(plain or ''):
        # Защита от двойного шифрования при повторном сохранении.
        return plain
    return _fernet().encrypt((plain or '').encode('utf-8')).decode('ascii')


def decrypt_secret(token: str) -> str:
    """Fernet-токен → открытый секрет (для соединения с ящиком).

    Неверный ключ/битый токен → MailSecretKeyError (InvalidToken
    обработан; открытый текст не подставляется).
    """
    value = token or ''
    if not value:
        return ''
    if not is_fernet_token(value):
        # Токен не похож на шифротекст: либо секрет записан до P-2
        # открытым текстом (допускается чтение до перешифрования,
        # запись шифрует при сохранении), либо данные испорчены.
        return value
    try:
        return _fernet().decrypt(value.encode('ascii')).decode('utf-8')
    except InvalidToken:
        raise MailSecretKeyError(
            'MAIL_SECRET_KEY не подходит к зашифрованному секрету '
            'ящика (InvalidToken) — сбор/отправка остановлены',
        )


def decrypt_secret_with_key(token: str, key: str) -> str:
    """Расшифровка токена ЯВНО заданным ключом (ротация, P-7б-fix №3).

    Используется командой ``reencrypt_mail_secrets`` при смене ключа:
    ``MAIL_SECRET_KEY`` — новый ключ (запись), ``MAIL_SECRET_KEY_OLD`` —
    старый (чтение). Сообщения об ошибках не содержат ни секрета, ни
    ключа.
    """
    value = token or ''
    if not value:
        return ''
    if not is_fernet_token(value):
        return value
    if not key:
        raise MailSecretKeyError(
            'Ключ для расшифровки старых секретов не задан — '
            'fail-closed (ротация остановлена)',
        )
    try:
        return Fernet(
            key if isinstance(key, bytes) else key.encode('ascii'),
        ).decrypt(value.encode('ascii')).decode('utf-8')
    except (InvalidToken, ValueError, TypeError):
        raise MailSecretKeyError(
            'Ключ MAIL_SECRET_KEY_OLD не подходит к зашифрованному '
            'секрету (InvalidToken) — ротация остановлена',
        )
