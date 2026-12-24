"""Инструмент ``http_request``: внешний HTTP-вызов через ``net_guard`` (4.2).

Реализует порт ``agent_builder.ports.tool.Tool``. Каждый вызов проходит
два барьера ДО сетевого запроса:

1. allowlist доменов — ``settings.AGENT_BUILDER_HTTP_ALLOWED_DOMAINS``
   (список строк; элемент ``example.com`` — точное совпадение хоста,
   ``*.example.com`` — любой поддомен, сам ``example.com`` не входит).
   Политика fail-closed: пустой список (по умолчанию) — отказ ВСЕМ
   адресам. Проверка чисто локальная (без DNS).
2. ``ai_checks.adapters.net_guard.ensure_url_allowed(url)`` — синтаксис
   базового URL (только https, без userinfo/query/fragment, путь не
   заканчивается на ``/chat/completions`` или ``/embeddings``), DNS-резолв
   и запрет непубличных адресов. Отказ ``UnsafeURL`` — без сетевого
   вызова.

После барьеров — ``httpx.Client`` с ``follow_redirects=False`` (редирект не
уводит запрос на хост вне allowlist; 3xx возвращается как обычный ответ с
кодом статуса) и таймаутом ``httpx.Timeout``.

Таймаут (мс): аргумент ``call(timeout_ms=...)`` (из параметров узла
графа) > аргумент вызова ``timeout_ms`` > ``settings.AGENT_BUILDER_HTTP_TIMEOUT_MS``
(по умолчанию 15000). Размер тела ответа ограничен
``settings.AGENT_BUILDER_HTTP_MAX_RESPONSE_BYTES`` (по умолчанию 262144;
ответ длиннее обрезается, ``truncated=True``).

Аргументы вызова (``input_schema``): ``url`` (обязателен), ``method``
(GET/POST/PUT/PATCH/DELETE/HEAD/OPTIONS, по умолчанию GET), ``headers``
(объект строк), ``body`` (строка — сырое тело), ``json`` (любое
JSON-значение; вместе с ``body`` — ошибка ``invalid_arguments``),
``timeout_ms`` (целое > 0).

Результат: ``ok=True`` — ``output = {status_code, headers, body, truncated,
url, method}`` (тело — текст, статус >= 400 не является успехом);
ошибки: ``invalid_arguments``, ``url_not_allowed``, ``timeout``,
``network_error``, ``http_error`` (статус >= 400), ``tool_error``.
Исключения наружу не поднимаются. Ретраев адаптер не делает (их
выполняет рантайм для ``idempotent: true``).

Инструмент помечен ``dangerous=True`` (побочные эффекты во внешнем мире),
``idempotent=False`` (POST/PATCH/DELETE небезопасны к повтору),
``requires_approval=False`` — флаги узла графа задают их отдельно.
"""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlsplit

import httpx
from django.conf import settings

from ai_checks.adapters.net_guard import UnsafeURL, ensure_url_allowed
from agent_builder.ports.tool import (
    ERROR_HTTP_STATUS,
    ERROR_INVALID_ARGUMENTS,
    ERROR_NETWORK,
    ERROR_TIMEOUT,
    ERROR_TOOL_ERROR,
    ERROR_URL_NOT_ALLOWED,
    Tool,
    ToolArgumentError,
    ToolResult,
)

__all__ = [
    'ALLOWED_DOMAINS_SETTING',
    'ALLOWED_METHODS',
    'DEFAULT_HTTP_TIMEOUT_MS',
    'DEFAULT_MAX_RESPONSE_BYTES',
    'HttpRequestTool',
    'host_is_allowed',
]

ALLOWED_DOMAINS_SETTING = 'AGENT_BUILDER_HTTP_ALLOWED_DOMAINS'
TIMEOUT_SETTING = 'AGENT_BUILDER_HTTP_TIMEOUT_MS'
MAX_RESPONSE_SETTING = 'AGENT_BUILDER_HTTP_MAX_RESPONSE_BYTES'

DEFAULT_HTTP_TIMEOUT_MS = 15_000
DEFAULT_MAX_RESPONSE_BYTES = 262_144

ALLOWED_METHODS = (
    'GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS',
)


def _normalize_domain(entry: Any) -> str:
    text = str(entry or '').strip().lower()
    if text.startswith('*.'):
        return '*.' + text[2:].strip('.')
    return text.strip('.')


def _allowed_domains_from_settings() -> tuple[str, ...]:
    raw = getattr(settings, ALLOWED_DOMAINS_SETTING, ())
    if isinstance(raw, str):
        items = raw.split(',')
    else:
        items = list(raw or ())
    return tuple(
        item for item in (_normalize_domain(entry) for entry in items) if item
    )


def host_is_allowed(host: str, allowed_domains: Any) -> bool:
    """Хост в allowlist? Точное имя или ``*.domain`` (поддомены)."""
    host = (host or '').strip().lower().rstrip('.')
    if not host:
        return False
    for entry in allowed_domains or ():
        pattern = _normalize_domain(entry)
        if not pattern:
            continue
        if pattern.startswith('*.'):
            suffix = pattern[1:]  # '.example.com'
            if host.endswith(suffix) and len(host) > len(suffix):
                return True
        elif host == pattern:
            return True
    return False


class HttpRequestTool(Tool):
    """Инструмент внешнего HTTP-запроса (httpx + net_guard + allowlist)."""

    name = 'http_request'
    description = (
        'Выполняет HTTP-запрос к домену из allowlist (только https, '
        'публичные адреса, без редиректов). Аргументы: url, method, '
        'headers, body или json, timeout_ms.'
    )
    idempotent = False
    dangerous = True
    requires_approval = False
    timeout_ms = DEFAULT_HTTP_TIMEOUT_MS
    input_schema = {
        'type': 'object',
        'properties': {
            'url': {'type': 'string', 'minLength': 1, 'maxLength': 2048},
            'method': {
                'type': 'string',
                'enum': list(ALLOWED_METHODS),
            },
            'headers': {
                'type': 'object',
                'additionalProperties': {'type': 'string'},
            },
            'body': {'type': 'string'},
            'json': {},
            'timeout_ms': {'type': 'integer', 'minimum': 1},
        },
        'required': ['url'],
        'additionalProperties': False,
    }

    def __init__(
        self,
        *,
        allowed_domains: Any = None,
        timeout_ms: int | None = None,
        max_response_bytes: int | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        """``transport`` — шов тестов (``httpx.MockTransport``); реальная
        сеть в тестах не используется. ``allowed_domains``/``timeout_ms``/
        ``max_response_bytes`` — явные переопределения настроек (для
        тестов и вызова вне Django-контекста)."""
        self._allowed_domains = allowed_domains
        self._timeout_ms = timeout_ms
        self._max_response_bytes = max_response_bytes
        self._transport = transport

    # --- настройки/политики ------------------------------------------------

    def _effective_allowed_domains(self) -> tuple[str, ...]:
        if self._allowed_domains is not None:
            return tuple(
                item
                for item in (
                    _normalize_domain(e) for e in self._allowed_domains
                )
                if item
            )
        return _allowed_domains_from_settings()

    def _default_timeout_ms(self) -> int:
        if self._timeout_ms is not None:
            return int(self._timeout_ms)
        value = getattr(settings, TIMEOUT_SETTING, DEFAULT_HTTP_TIMEOUT_MS)
        try:
            value = int(value)
        except (TypeError, ValueError):
            return DEFAULT_HTTP_TIMEOUT_MS
        return value if value > 0 else DEFAULT_HTTP_TIMEOUT_MS

    def _max_response_chars(self) -> int:
        if self._max_response_bytes is not None:
            return int(self._max_response_bytes)
        value = getattr(
            settings, MAX_RESPONSE_SETTING, DEFAULT_MAX_RESPONSE_BYTES,
        )
        try:
            value = int(value)
        except (TypeError, ValueError):
            return DEFAULT_MAX_RESPONSE_BYTES
        return value if value > 0 else DEFAULT_MAX_RESPONSE_BYTES

    # --- вызов ---------------------------------------------------------------

    def call(
        self,
        arguments: dict[str, Any],
        *,
        timeout_ms: int | None = None,
    ) -> ToolResult:
        started = time.monotonic()

        def _elapsed() -> int:
            return int((time.monotonic() - started) * 1000)

        def _fail(code: str, message: str) -> ToolResult:
            return ToolResult.failure(
                code, message, duration_ms=_elapsed(), attempts=1,
            )

        try:
            args = self.validate(arguments)
        except ToolArgumentError as exc:
            return _fail(ERROR_INVALID_ARGUMENTS, str(exc))

        url = args['url'].strip()
        if not url:
            return _fail(ERROR_INVALID_ARGUMENTS,
                         'arguments.url: пустой URL')
        method = str(args.get('method') or 'GET').upper()
        if method not in ALLOWED_METHODS:
            return _fail(ERROR_INVALID_ARGUMENTS,
                         'arguments.method: недопустимый метод')
        headers = dict(args.get('headers') or {})
        for header_name, header_value in headers.items():
            if (
                not str(header_name).strip()
                or '\r' in str(header_name) or '\n' in str(header_name)
                or '\r' in header_value or '\n' in header_value
            ):
                return _fail(
                    ERROR_INVALID_ARGUMENTS,
                    'arguments.headers: имя/значение заголовка содержит '
                    'перевод строки или пустое имя',
                )
        if 'body' in args and 'json' in args:
            return _fail(
                ERROR_INVALID_ARGUMENTS,
                'arguments: укажите либо body, либо json, но не оба',
            )

        # Таймаут: параметр рантайма (узел) > аргумент вызова > настройка.
        try:
            if timeout_ms is not None:
                effective_timeout_ms = self.resolve_timeout_ms(timeout_ms)
            elif args.get('timeout_ms') is not None:
                effective_timeout_ms = self.resolve_timeout_ms(
                    args['timeout_ms'],
                )
            else:
                effective_timeout_ms = self.resolve_timeout_ms(
                    self._default_timeout_ms(),
                )
        except ValueError as exc:
            return _fail(ERROR_INVALID_ARGUMENTS, str(exc))

        # Барьер 1: allowlist доменов (без DNS и без сети).
        try:
            parsed = urlsplit(url)
            host = (parsed.hostname or '').strip().lower()
        except ValueError:
            return _fail(ERROR_URL_NOT_ALLOWED,
                         'URL имеет неверный формат — запрос отклонён')
        if not host:
            return _fail(ERROR_URL_NOT_ALLOWED,
                         'в URL не указан хост — запрос отклонён')
        allowed = self._effective_allowed_domains()
        if not host_is_allowed(host, allowed):
            return _fail(
                ERROR_URL_NOT_ALLOWED,
                f'хост {host} не входит в allowlist {ALLOWED_DOMAINS_SETTING} '
                '— запрос отклонён без сетевого вызова',
            )

        # Барьер 2: net_guard (синтаксис, DNS, публичность адреса).
        try:
            ensure_url_allowed(url)
        except UnsafeURL as exc:
            return _fail(ERROR_URL_NOT_ALLOWED, f'URL отклонён: {exc}')
        except Exception as exc:  # noqa: BLE001 — необработанный сбой guard
            return _fail(
                ERROR_URL_NOT_ALLOWED,
                f'URL отклонён проверкой безопасности ({type(exc).__name__})',
            )

        # Сетевой вызов: без редиректов, с httpx-таймаутом.
        timeout_seconds = effective_timeout_ms / 1000.0
        request_kwargs: dict[str, Any] = {'headers': headers or None}
        if 'json' in args:
            request_kwargs['json'] = args['json']
        elif 'body' in args:
            request_kwargs['content'] = args['body'].encode('utf-8')
        try:
            with httpx.Client(
                transport=self._transport,
                follow_redirects=False,
                timeout=httpx.Timeout(timeout_seconds),
            ) as client:
                response = client.request(method, url, **request_kwargs)
        except httpx.TimeoutException:
            return _fail(
                ERROR_TIMEOUT,
                f'таймаут {timeout_seconds:g} с при вызове {host}',
            )
        except (httpx.HTTPError, OSError) as exc:
            return _fail(
                ERROR_NETWORK,
                f'сетевая ошибка при вызове {host}: {type(exc).__name__}',
            )
        except Exception as exc:  # noqa: BLE001 — наружу не поднимаем
            return _fail(
                ERROR_TOOL_ERROR,
                f'ошибка http_request: {type(exc).__name__}',
            )

        if response.status_code >= 400:
            return _fail(
                ERROR_HTTP_STATUS,
                f'HTTP {response.status_code} от {host}',
            )

        limit = self._max_response_chars()
        text = response.text
        truncated = len(text) > limit
        if truncated:
            text = text[:limit]
        return ToolResult.success(
            {
                'status_code': response.status_code,
                'headers': dict(response.headers),
                'body': text,
                'truncated': truncated,
                'url': str(response.url),
                'method': method,
            },
            duration_ms=_elapsed(),
            attempts=1,
        )
