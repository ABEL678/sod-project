"""Строгое шифрование ключей ИИ-контура (шаг T1, план v2 §2.4).

Ключ шифрования — только ``settings.AI_SECRET_KEY`` (формат Fernet,
32 байта urlsafe-base64). Механизм — общий ``sod_core.secret_box``;
отличие от почтового контура (``mail.domain.crypto``) — политика
**строгая** (fail-closed), потому что ключи компаний вводятся людьми и
тихий откат здесь недопустим:

- пустое значение (``''``/``None``) — это «ключа нет»: ``encrypt`` и
  ``decrypt`` возвращают ``''`` и ключ шифрования не требуется;
- не-Fernet-строка при расшифровке — ``AISecretKeyError`` (legacy
  открытого текста для ИИ-контура не существует и не принимается);
- ``InvalidToken`` (неверный ключ, битый токен) — ``AISecretKeyError``;
- отсутствующий или неверный по формату ``AI_SECRET_KEY`` →
  ``AISecretKeyError`` (ротации ключа в v1 нет, см. ARCHITECTURE).

Секреты и ключи никогда не попадают в тексты ошибок: сообщения
содержат только имя переменной окружения и класс причины.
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
    'AISecretKeyError',
    'decrypt_ai_secret',
    'encrypt_ai_secret',
    'ensure_ai_secret_key',
    'is_fernet_token',
]


class AISecretKeyError(RuntimeError):
    """Ключ ``AI_SECRET_KEY`` отсутствует/испорчен или не подходит.

    Ошибку безопасно показывать и логировать: она не содержит ни
    ключа шифрования, ни открытого секрета.
    """


def _fernet() -> Fernet:
    """Fernet по ключу из окружения; без ключа — fail-closed."""
    key = getattr(settings, 'AI_SECRET_KEY', '') or ''
    if not key:
        raise AISecretKeyError(
            'AI_SECRET_KEY не задан — ключи компаний не шифруются и не '
            'расшифровываются (fail-closed)',
        )
    try:
        return fernet_from_key(key)
    except (ValueError, TypeError):
        # Формат ключа неверен — значение не выводим.
        raise AISecretKeyError(
            'AI_SECRET_KEY не является ключом Fernet (ожидаются 44 '
            'символа urlsafe-base64) — fail-closed',
        )


def ensure_ai_secret_key() -> None:
    """Проверяет, что AI_SECRET_KEY задан и корректен (fail-closed)."""
    _fernet()


def encrypt_ai_secret(plain: str) -> str:
    """Открытый ключ → Fernet-токен (формат, пригодный для БД).

    Пустое значение → ``''`` (ключа нет). Уже зашифрованное значение не
    шифруется вторым слоем.
    """
    value = plain or ''
    if not value:
        return ''
    if is_fernet_token(value):
        return value
    return encrypt_with(_fernet(), value)


def decrypt_ai_secret(token: str) -> str:
    """Fernet-токен → открытый ключ.

    Пустое значение → ``''``. Не-Fernet-строка, неверный ключ шифрования
    или битый токен → ``AISecretKeyError`` (открытый текст не
    подставляется).
    """
    value = token or ''
    if not value:
        return ''
    if not is_fernet_token(value):
        raise AISecretKeyError(
            'Значение поля ключа не является Fernet-токеном — '
            'открытый текст в ИИ-контуре не принимается',
        )
    try:
        return decrypt_with(_fernet(), value)
    except (InvalidToken, ValueError, TypeError, UnicodeDecodeError):
        raise AISecretKeyError(
            'AI_SECRET_KEY не подходит к зашифрованному ключу '
            '(InvalidToken) — обратитесь к администратору',
        )
