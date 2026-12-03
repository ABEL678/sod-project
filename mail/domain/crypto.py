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

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


class MailSecretKeyError(RuntimeError):
    """Ключ MAIL_SECRET_KEY отсутствует/испорчен или не подходит.

    Ошибку безопасно показывать и логировать: она не содержит ни
    ключа, ни секрета.
    """


# Префикс Fernet-токена: версия 0x80 в base64. Используется для
# распознавания «уже зашифровано» при записи (чтобы не шифровать
# шифротекст повторно).
_FERNET_PREFIX = 'gAAAAA'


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


def is_fernet_token(value: str) -> bool:
    """True, если строка выглядит готовым Fernet-токеном."""
    return bool(value) and value.startswith(_FERNET_PREFIX)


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
