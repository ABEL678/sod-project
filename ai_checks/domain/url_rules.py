"""Чистые правила проверки базового URL ИИ-провайдера компании (M-1).

Модуль не делает сетевых вызовов и не импортирует Django на верхнем уровне:
синтаксис URL проверяется через stdlib ``urllib.parse``, allowlist хостов
читается из ``settings.AI_COMPANY_AI_ALLOWED_HOSTS`` лениво. DNS-резолв и
запрет непубличных адресов — задача адаптера
``ai_checks.adapters.net_guard`` (здесь их нет).

Правила (все — отказы, «мягких» исправлений адреса нет):

- только схема ``https`` (http-only и LAN-endpoint компаний в v1 не
  поддерживаются — план §4 R3);
- хост обязателен, без userinfo (``user:pass@``), без query и fragment;
- путь не должен заканчиваться на эндпоинт (``/chat/completions``,
  ``/embeddings``) — нужен базовый URL, включающий версию, напр.
  ``https://host/v1`` (общий адаптер добавляет эндпоинт сам; правило
  Cloud.ru «без /v1» сюда не относится — см. план §1.2 п. 4);
- опциональный allowlist хостов — ``settings.AI_COMPANY_AI_ALLOWED_HOSTS``
  (через запятую, точное совпадение; пусто = без allowlist).

Тексты ошибок безопасны: в них нет ни URL целиком, ни API-ключей — только
имя хоста и причина отказа. Новая зависимость только stdlib.
"""

from __future__ import annotations

from urllib.parse import urlsplit

__all__ = [
    'ALLOWED_HOSTS_SETTING',
    'ENDPOINT_SUFFIXES',
    'UnsafeURL',
    'allowed_hosts',
    'base_url_host',
    'validate_base_url_syntax',
    'validate_company_base_url',
]

# Настройка allowlist хостов base_url (пусто = без allowlist).
ALLOWED_HOSTS_SETTING = 'AI_COMPANY_AI_ALLOWED_HOSTS'

# Пути, которыми заканчивается URL эндпоинта, а не базовый URL.
ENDPOINT_SUFFIXES = ('/chat/completions', '/embeddings')


class UnsafeURL(ValueError):
    """Базовый URL внешнего ИИ-провайдера отклонён проверкой безопасности.

    Наследник ``ValueError`` (ожидание плана §2.7: ``UnsafeURL``/
    ``ValueError``), поэтому общая обработка ошибок конфигурации его ловит.
    Текст безопасен для показа пользователю: причина отказа без ключей и
    тел ответов. DNS-проверка (адаптер ``net_guard``) поднимает тот же класс.
    """


def validate_base_url_syntax(url: str) -> str:
    """Проверить синтаксис базового URL и вернуть его без завершающего ``/``.

    Сеть не используется: только схема, хост, userinfo/query/fragment и
    запрет пути эндпоинта. Allowlist проверяет
    ``validate_company_base_url``, DNS — ``net_guard``.
    """
    if not isinstance(url, str):
        raise UnsafeURL('базовый URL должен быть строкой')
    text = url.strip()
    if not text:
        raise UnsafeURL('базовый URL не задан')
    if any(char.isspace() for char in text):
        raise UnsafeURL('базовый URL содержит пробелы или управляющие символы')
    try:
        parsed = urlsplit(text)
    except ValueError as exc:
        raise UnsafeURL('базовый URL имеет неверный формат') from exc
    if parsed.scheme.lower() != 'https':
        raise UnsafeURL('разрешён только https: базовый URL с другой схемой запрещён')
    if parsed.username or parsed.password or '@' in parsed.netloc:
        raise UnsafeURL('базовый URL не должен содержать логин/пароль (userinfo)')
    host = (parsed.hostname or '').strip().lower()
    if not host:
        raise UnsafeURL('в базовом URL не указан хост')
    if parsed.query or parsed.fragment:
        raise UnsafeURL('базовый URL не должен содержать query или fragment')
    path = (parsed.path or '').rstrip('/').lower()
    if path.endswith(ENDPOINT_SUFFIXES):
        raise UnsafeURL(
            'укажите базовый URL без пути эндпоинта, напр. '
            'https://host/v1 — эндпоинт (chat/completions или embeddings) '
            'добавляется адаптером',
        )
    return text.rstrip('/')


def base_url_host(url: str) -> str:
    """Хост базового URL в нижнем регистре (уже проверенного ранее)."""
    return (urlsplit(url).hostname or '').strip().lower()


def allowed_hosts() -> frozenset[str]:
    """Хосты allowlist из ``AI_COMPANY_AI_ALLOWED_HOSTS`` (пусто — нет)."""
    from django.conf import settings

    raw = getattr(settings, ALLOWED_HOSTS_SETTING, '')
    if isinstance(raw, (list, tuple, set, frozenset)):
        items = [str(item) for item in raw]
    else:
        items = str(raw or '').split(',')
    return frozenset(item.strip().lower() for item in items if item.strip())


def validate_company_base_url(url: str) -> str:
    """Синтаксис + allowlist без DNS (сервис сохранения, адаптер, форма T7).

    Возвращает нормализованный URL; при нарушении поднимает ``UnsafeURL``.
    """
    normalized = validate_base_url_syntax(url)
    host = base_url_host(normalized)
    allowed = allowed_hosts()
    if allowed and host not in allowed:
        raise UnsafeURL(
            f'хост {host} не входит в allowlist {ALLOWED_HOSTS_SETTING}',
        )
    return normalized
