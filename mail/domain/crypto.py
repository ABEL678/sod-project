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

T1 (план v2): сам Fernet-механизм вынесен в общий модуль
``sod_core.secret_box`` (без знания о приложениях). Здесь остаётся
только политика почтового контура: публичный API, тексты ошибок и
legacy-чтение (не-Fernet-строка возвращается как есть) не изменились,
поэтому ``mail.tests.test_crypto`` проходит без правок.
"""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

from sod_core.secret_box import (
    decrypt_with,
    encrypt_with,
    fernet_from_key,
    is_fernet_token,
)

__all__ = [
    'MailSecretKeyError',
    'decrypt_secret',
    'decrypt_secret_with_key',
    'encrypt_secret',
    'ensure_secret_key',
    'is_fernet_token',
]


class MailSecretKeyError(RuntimeError):
    """Ключ MAIL_SECRET_KEY отсутствует/испорчен или не подходит.

    Ошибку безопасно показывать и логировать: она не содержит ни
    ключа, ни секрета.
    """


def _fernet() -> Fernet:
    """Fernet по ключу из окружения; без ключа — fail-closed."""
    key = getattr(settings, 'MAIL_SECRET_KEY', '') or ''
    if not key:
        raise MailSecretKeyError(
            'MAIL_SECRET_KEY не задан — сбор/отправка и запись секрета '
            'заблокированы (fail-closed, контракт P-2)',
        )
    try:
        return fernet_from_key(key)
    except (ValueError, TypeError):
        # Формат ключа неверен — значение не выводим.
        raise MailSecretKeyError(
            'MAIL_SECRET_KEY не является ключом Fernet (ожидаются 44 '
            'символа urlsafe-base64) — fail-closed',
        )


def ensure_secret_key() -> None:
    """Проверяет, что MAIL_SECRET_KEY задан и корректен (fail-closed)."""
    _fernet()


def encrypt_secret(plain: str) -> str:
    """Открытый секрет → Fernet-токен (формат, пригодный для БД)."""
    if is_fernet_token(plain or ''):
        # Защита от двойного шифрования при повторном сохранении.
        return plain
    return encrypt_with(_fernet(), plain)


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
        return decrypt_with(_fernet(), value)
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
        return decrypt_with(fernet_from_key(key), value)
    except (InvalidToken, ValueError, TypeError):
        raise MailSecretKeyError(
            'Ключ MAIL_SECRET_KEY_OLD не подходит к зашифрованному '
            'секрету (InvalidToken) — ротация остановлена',
        )
