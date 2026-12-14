"""Проверка базового URL внешнего ИИ-провайдера (план v2, шаг T5, §2.7).

Произвольный ``base_url`` компании — это риск SSRF (R3): адрес приходит из
формы и уходит в ``httpx`` из процесса gunicorn/celery, у которого есть
доступ к внутренней сети и к метаданным облака. Поэтому адрес проверяется
дважды: синтаксис и allowlist — при создании адаптера и в форме (T7),
полная проверка с DNS-резолвом — ещё и **перед каждым HTTP-вызовом**
(``ensure_url_allowed``).

Правила (все — отказы, «мягких» исправлений адреса нет):

- только схема ``https`` (http-only и LAN-endpoint компаний в v1 не
  поддерживаются — план §4 R3);
- хост обязателен, без userinfo (``user:pass@``), без query и fragment;
- путь не должен заканчиваться на эндпоинт (``/chat/completions``,
  ``/embeddings``) — нужен базовый URL, включающий версию, напр.
  ``https://host/v1`` (общий адаптер добавляет эндпоинт сам; правило
  Cloud.ru «без /v1» сюда не относится — см. план §1.2 п. 4);
- опциональный allowlist хостов — ``settings.AI_COMPANY_AI_ALLOWED_HOSTS``
  (через запятую, точное совпадение; пусто = без allowlist);
- ``resolve=True``: хост разрешается в DNS, и **все** полученные адреса
  обязаны быть публичными (``ipaddress.is_global``) — RFC1918, loopback,
  link-local (в т. ч. ``169.254.169.254``), multicast, reserved и их
  IPv6-аналоги отклоняются; IPv4-mapped IPv6 (``::ffff:10.0.0.1``)
  проверяется по вложенному IPv4.

Остаточный риск (план §4 R3, зафиксирован): DNS rebinding (TOCTOU) —
между проверкой и фактическим соединением имя может указать на другой
адрес. Мера v1 — проверка перед каждым вызовом плюс allowlist как
доступный рычаг; ``follow_redirects=False`` у адаптеров не даёт увести
запрос редиректом.

Тексты ошибок безопасны: в них нет ни URL целиком, ни API-ключей, ни тел
ответов — только имя хоста и причина отказа (адрес в сообщении об IP —
публичный либо отклонённый непубличный, не секрет). Новых зависимостей
нет: только stdlib (``ipaddress``, ``socket``, ``urllib.parse``).
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

from django.conf import settings

__all__ = [
    'ALLOWED_HOSTS_SETTING',
    'ENDPOINT_SUFFIXES',
    'UnsafeURL',
    'ensure_url_allowed',
    'resolve_host_addresses',
    'validate_base_url',
]

# Настройка allowlist хостов base_url (пусто = без allowlist).
ALLOWED_HOSTS_SETTING = 'AI_COMPANY_AI_ALLOWED_HOSTS'

# Пути, которыми заканчивается URL эндпоинта, а не базовый URL.
ENDPOINT_SUFFIXES = ('/chat/completions', '/embeddings')

# Порт для DNS-запроса: при проверке важен только набор адресов хоста.
DNS_PORT = 443


class UnsafeURL(ValueError):
    """Базовый URL внешнего ИИ-провайдера отклонён проверкой безопасности.

    Наследник ``ValueError`` (ожидание плана §2.7: ``UnsafeURL``/
    ``ValueError``), поэтому общая обработка ошибок конфигурации его ловит.
    Текст безопасен для показа пользователю: причина отказа без ключей и
    тел ответов.
    """


def _allowed_hosts() -> frozenset[str]:
    """Хосты allowlist из ``AI_COMPANY_AI_ALLOWED_HOSTS`` (пусто — нет)."""
    raw = getattr(settings, ALLOWED_HOSTS_SETTING, '')
    if isinstance(raw, (list, tuple, set, frozenset)):
        items = [str(item) for item in raw]
    else:
        items = str(raw or '').split(',')
    return frozenset(item.strip().lower() for item in items if item.strip())


def resolve_host_addresses(host: str) -> tuple[str, ...]:
    """Разрешить хост в IP-адреса (``socket.getaddrinfo``) — шов для тестов.

    Тесты подменяют эту функцию: сеть в тестах не используется. Любая
    ошибка резолва (``gaierror``, некорректное имя) обрабатывается
    вызывающей стороной как отказ.
    """
    infos = socket.getaddrinfo(host, DNS_PORT, type=socket.SOCK_STREAM)
    return tuple(str(info[4][0]) for info in infos)


def _is_public_address(address) -> bool:
    """Адрес публичный? ``is_global`` + явные запреты (multicast и др.).

    ``ipaddress.is_global`` в Python 3.14 считает multicast (``224.0.0.0/4``,
    ``ff00::/8``) глобальным, поэтому multicast запрещается отдельно;
    остальные классы (RFC1918, loopback, link-local, reserved,
    unspecified) уже отсекает ``is_global``, но перечислены явно — правило
    плана §2.7 читается в коде целиком и не зависит от версии stdlib.
    """
    return bool(address.is_global) and not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


def _assert_public_host(host: str) -> None:
    """Запретить хост, у которого есть хотя бы один непубличный адрес."""
    try:
        raw_addresses = resolve_host_addresses(host)
    except (socket.gaierror, UnicodeError, ValueError) as exc:
        raise UnsafeURL(
            f'хост {host} не разрешается в DNS — соединение запрещено',
        ) from exc
    if not raw_addresses:
        raise UnsafeURL(f'хост {host} не имеет адресов — соединение запрещено')
    for raw in raw_addresses:
        try:
            address = ipaddress.ip_address(str(raw).split('%', 1)[0])
        except ValueError as exc:
            raise UnsafeURL(
                f'хост {host} вернул некорректный адрес — соединение запрещено',
            ) from exc
        # IPv4-mapped IPv6 (::ffff:10.0.0.1) проверяется по вложенному IPv4.
        if isinstance(address, ipaddress.IPv6Address):
            mapped = address.ipv4_mapped
            if mapped is not None:
                address = mapped
        if not _is_public_address(address):
            raise UnsafeURL(
                f'хост {host} указывает на непубличный адрес {address} — '
                'соединение запрещено',
            )


def validate_base_url(url: str, *, resolve: bool = True) -> str:
    """Проверить базовый URL и вернуть его нормализованный вид (без ``/``).

    ``resolve=True`` (по умолчанию) — полная проверка: синтаксис, allowlist,
    DNS-резолв и запрет непубличных адресов. ``resolve=False`` — только
    синтаксис и allowlist (конструктор адаптера и форма T7, где DNS-вызов
    на каждый ввод не нужен); перед HTTP-вызовом адаптер повторяет
    проверку через ``ensure_url_allowed``.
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
    allowed = _allowed_hosts()
    if allowed and host not in allowed:
        raise UnsafeURL(
            f'хост {host} не входит в allowlist {ALLOWED_HOSTS_SETTING}',
        )
    if resolve:
        _assert_public_host(host)
    return text.rstrip('/')


def ensure_url_allowed(url: str) -> str:
    """Повторная проверка адреса перед HTTP-вызовом (с DNS-резолвом).

    Возвращает нормализованный базовый URL; при любом нарушении правил
    поднимает ``UnsafeURL`` — запрос не выполняется.
    """
    return validate_base_url(url, resolve=True)
