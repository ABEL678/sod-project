"""Инструменты GIP-Ассистента для агентов СОД (волна 2.3, задачи 4.3–4.6).

Адаптер порта ``agent_builder.ports.tool.Tool``: вызывает сервисные
маршруты GIP ``/api/agent-gateway/agent-tools/*`` (контракт —
``docs/AGENT_BUILDER_INTEGRATION.md`` GIP-репозитория, §4) через ``httpx``
с сервисным JWT (``Authorization: Bearer ...``), ``follow_redirects=False``
и таймаутом.

Инструменты (все объявляют ``sources = ('gip',)`` — только запуски с
``source='gip'``):

| Имя | Метод и путь (после ``/api/agent-gateway/agent-tools``) | Scope | Флаги |
|---|---|---|---|
| ``gip_get_project`` | ``GET /projects/{pid}`` | ``agent-tools:project:read`` | idempotent |
| ``gip_list_tasks`` | ``GET /projects/{pid}/tasks`` | ``agent-tools:tasks:read`` | idempotent |
| ``gip_get_task`` | ``GET /projects/{pid}/tasks/{task_id}`` | ``agent-tools:tasks:read`` | idempotent |
| ``gip_list_overdue_rfis`` | ``GET /projects/{pid}/rfis/overdue`` | ``agent-tools:rfi:read`` | idempotent |
| ``gip_create_task`` | ``POST /projects/{pid}/tasks`` | ``agent-tools:tasks:write`` | dangerous + requires_approval, не idempotent |
| ``gip_update_task`` | ``PATCH /projects/{pid}/tasks/{task_id}`` | ``agent-tools:tasks:write`` | dangerous + requires_approval, не idempotent |

Периметр проекта (4.4). ``{pid}`` — ТОЛЬКО ``project_external_id`` из
контекста запуска (``ExecutionContext.project_external_id``), переданный в
инструмент при сборке реестра. Аргументы модели с ``project_id`` /
``project_external_id`` / ``company_id`` в схемах не объявлены, а
``additionalProperties: false`` их отклоняет кодом ``invalid_arguments`` до
любого сетевого вызова (политика — «отклонять», а не «молча игнорировать»).
Сегменты пути экранируются ``quote``; базовый URL — только из настроек.

Approval-gated запись (4.5). Пишущие инструменты вызываются только при
наличии зафиксированного в запуске решения человека ``approve``: провайдер
``approval_provider`` (в исполнении — ``resolve_run_approval`` по журналу
``AgentAuditLog`` ``human.decision``) возвращает ``approval_id`` вида
``sod-hitl-run-<run_id>-audit-<audit_id>``. Без одобрения — ``ToolResult``
с кодом ``approval_required`` и НИ ОДНОГО HTTP-запроса. После одобрения в
тело запроса добавляется ``approval_id``, а заголовок ``Idempotency-Key``
считается детерминированно: ``sod-gip-<sha256(run_id|approval_id|имя
инструмента|канонический JSON аргументов)[:40]>`` (≤ 100 символов) — повтор
той же доставки даёт тот же ключ, и gateway возвращает сохранённый ответ,
не создавая дубль.

Ошибки/ретраи (4.6). Исключения наружу не поднимаются: таймаут →
``timeout``, транспорт → ``network_error``, HTTP 4xx/5xx (и 3xx) →
``http_error`` (429 → ``rate_limited``), некорректный JSON → ``tool_error``.
Ретраев адаптер НЕ делает (``attempts=1``): их выполняет рантайм
``_ToolMixin._call_tool`` только для ``idempotent=True`` и транзиентных
кодов (``timeout``/``network_error``/``rate_limited``) с экспоненциальным
бэкоффом; пишущие инструменты ``idempotent=False`` не ретраятся никогда.
Токен и заголовок ``Authorization`` не попадают ни в сообщения об ошибках,
ни в ``repr`` конфигурации; сообщения маскируются ``mask_secrets``.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, ClassVar
from urllib.parse import quote, urlsplit

import httpx
from django.conf import settings

from agent_builder.domain.masking import mask_secrets
from agent_builder.domain.runtime.context import SOURCE_GIP
from agent_builder.ports.tool import (
    ERROR_APPROVAL_REQUIRED,
    ERROR_HTTP_STATUS,
    ERROR_INVALID_ARGUMENTS,
    ERROR_NETWORK,
    ERROR_TIMEOUT,
    ERROR_TOOL_ERROR,
    ERROR_TOOL_UNAVAILABLE,
    Tool,
    ToolArgumentError,
    ToolResult,
)

__all__ = [
    'DEFAULT_SCOPES',
    'DEFAULT_TIMEOUT_MS',
    'GATEWAY_PREFIX',
    'GIP_TOOL_NAMES',
    'GipCreateTaskTool',
    'GipGetProjectTool',
    'GipGetTaskTool',
    'GipListOverdueRfisTool',
    'GipListTasksTool',
    'GipToolsConfig',
    'GipUpdateTaskTool',
    'TASK_STATUSES',
    'build_gip_tools',
    'load_gip_config',
]

ENABLED_SETTING = 'AGENT_BUILDER_GIP_ENABLED'
BASE_URL_SETTING = 'AGENT_BUILDER_GIP_BASE_URL'
TOKEN_SETTING = 'AGENT_BUILDER_GIP_TOKEN'
SCOPES_SETTING = 'AGENT_BUILDER_GIP_SCOPES'
TIMEOUT_SETTING = 'AGENT_BUILDER_GIP_TIMEOUT_MS'

GATEWAY_PREFIX = '/api/agent-gateway/agent-tools'
DEFAULT_TIMEOUT_MS = 10_000
DEFAULT_SCOPES = (
    'agent-tools:project:read',
    'agent-tools:tasks:read',
    'agent-tools:tasks:write',
    'agent-tools:rfi:read',
)

SCOPE_PROJECT_READ = 'agent-tools:project:read'
SCOPE_TASKS_READ = 'agent-tools:tasks:read'
SCOPE_TASKS_WRITE = 'agent-tools:tasks:write'
SCOPE_RFI_READ = 'agent-tools:rfi:read'

GIP_TOOL_GET_PROJECT = 'gip_get_project'
GIP_TOOL_LIST_TASKS = 'gip_list_tasks'
GIP_TOOL_GET_TASK = 'gip_get_task'
GIP_TOOL_LIST_OVERDUE_RFIS = 'gip_list_overdue_rfis'
GIP_TOOL_CREATE_TASK = 'gip_create_task'
GIP_TOOL_UPDATE_TASK = 'gip_update_task'
GIP_TOOL_NAMES = (
    GIP_TOOL_GET_PROJECT,
    GIP_TOOL_LIST_TASKS,
    GIP_TOOL_GET_TASK,
    GIP_TOOL_LIST_OVERDUE_RFIS,
    GIP_TOOL_CREATE_TASK,
    GIP_TOOL_UPDATE_TASK,
)

TASK_STATUSES = (
    'NOT_STARTED', 'IN_PROGRESS', 'REVIEW', 'REWORK', 'DONE', 'CANCELLED',
)
PROJECT_ARGUMENT_KEYS = ('project_id', 'project_external_id', 'company_id')
ERROR_RATE_LIMITED = 'rate_limited'
MAX_ERROR_MESSAGE = 500

_TASK_ID_SCHEMA = {'type': 'string', 'minLength': 1, 'maxLength': 64}
_DEADLINE_SCHEMA = {'type': ['string', 'null'], 'minLength': 10, 'maxLength': 10}
_DESCRIPTION_SCHEMA = {
    'type': ['string', 'null'], 'maxLength': 20000,
}


@dataclass(frozen=True)
class GipToolsConfig:
    """Настройки инструментов GIP (секрет — только в ``token``, не в repr)."""

    enabled: bool = False
    base_url: str = ''
    token: str = ''
    scopes: frozenset[str] = frozenset()
    timeout_ms: int = DEFAULT_TIMEOUT_MS

    @property
    def ready(self) -> bool:
        """Интеграция включена и настроена (иначе — fail-closed, без сети)."""
        return bool(self.enabled and self.base_url and self.token)

    def __repr__(self) -> str:
        return (
            f'GipToolsConfig(enabled={self.enabled!r}, base_url={self.base_url!r}, '
            f'token={"<set>" if self.token else "<empty>"}, '
            f'scopes={sorted(self.scopes)!r}, timeout_ms={self.timeout_ms!r})'
        )


def _normalize_scopes(raw: Any) -> frozenset[str]:
    if raw is None:
        return frozenset()
    if isinstance(raw, str):
        items = raw.replace(';', ',').split(',')
    else:
        items = list(raw)
    return frozenset(
        str(item).strip() for item in items if str(item).strip()
    )


def _normalize_base_url(raw: Any) -> str:
    """Только http(s), без userinfo/query/fragment; пусто — не настроено."""
    text = str(raw or '').strip()
    if not text:
        return ''
    try:
        parsed = urlsplit(text)
    except ValueError:
        return ''
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        return ''
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return ''
    return text.rstrip('/')


def _normalize_token(raw: Any) -> str:
    token = str(raw or '').strip()
    if not token or any(ch in token for ch in '\r\n '):
        return ''
    return token


def load_gip_config() -> GipToolsConfig:
    """Прочитать настройки интеграции GIP из Django settings (fail-closed)."""
    enabled = bool(getattr(settings, ENABLED_SETTING, False))
    base_url = _normalize_base_url(getattr(settings, BASE_URL_SETTING, ''))
    token = _normalize_token(getattr(settings, TOKEN_SETTING, ''))
    scopes = _normalize_scopes(
        getattr(settings, SCOPES_SETTING, DEFAULT_SCOPES),
    )
    raw_timeout = getattr(settings, TIMEOUT_SETTING, DEFAULT_TIMEOUT_MS)
    try:
        timeout_ms = int(raw_timeout)
    except (TypeError, ValueError):
        timeout_ms = DEFAULT_TIMEOUT_MS
    if timeout_ms <= 0:
        timeout_ms = DEFAULT_TIMEOUT_MS
    return GipToolsConfig(
        enabled=enabled,
        base_url=base_url,
        token=token,
        scopes=scopes,
        timeout_ms=timeout_ms,
    )


class _GipTool(Tool):
    """Общая часть инструментов GIP: периметр, HTTP, approval, идемпотентность."""

    sources: ClassVar[tuple[str, ...]] = (SOURCE_GIP,)
    scope: ClassVar[str] = ''
    method: ClassVar[str] = 'GET'
    idempotent: ClassVar[bool] = True
    dangerous: ClassVar[bool] = False
    requires_approval: ClassVar[bool] = False
    timeout_ms: ClassVar[int] = DEFAULT_TIMEOUT_MS

    def __init__(
        self,
        project_external_id: str,
        *,
        config: GipToolsConfig | None = None,
        transport: httpx.BaseTransport | None = None,
        approval_provider: Callable[[], Any] | None = None,
        run_id: int | None = None,
    ) -> None:
        self._project_external_id = str(project_external_id or '').strip()
        self._config = config if config is not None else load_gip_config()
        self._transport = transport
        self._approval_provider = approval_provider
        self._run_id = run_id

    # --- периметр ---------------------------------------------------------

    def _project_segment(self) -> str:
        return quote(self._project_external_id, safe='')

    @staticmethod
    def _task_segment(arguments: Mapping[str, Any]) -> str:
        raw = str(arguments.get('task_id') or '').strip()
        try:
            parsed = uuid.UUID(raw)
        except (ValueError, AttributeError, TypeError):
            raise ToolArgumentError(
                'task_id должен быть UUID', path='arguments.task_id',
            ) from None
        return str(parsed)

    # --- approval ---------------------------------------------------------

    def _approval_id(self) -> str:
        """Идентификатор зафиксированного одобрения или '' (fail-closed)."""
        provider = self._approval_provider
        if provider is None:
            return ''
        try:
            info = provider()
        except Exception:  # noqa: BLE001 — сбой поиска одобрения = нет одобрения
            return ''
        if isinstance(info, str):
            value = info
        elif isinstance(info, Mapping):
            value = info.get('approval_id')
        else:
            value = ''
        value = str(value or '').strip()
        if (
            not value or len(value) > 200
            or any(ord(ch) < 32 for ch in value)
        ):
            return ''
        return value

    def _idempotency_key(self, arguments: Mapping[str, Any], approval_id: str) -> str:
        """Детерминированный ключ: запуск + одобрение + инструмент + аргументы."""
        canonical = json.dumps(
            dict(arguments), ensure_ascii=False, sort_keys=True,
            separators=(',', ':'), default=str,
        )
        run_part = '' if self._run_id is None else str(self._run_id)
        material = f'sod-gip|{run_part}|{approval_id}|{self.name}|{canonical}'
        digest = hashlib.sha256(material.encode('utf-8')).hexdigest()
        return f'sod-gip-{digest[:40]}'

    # --- разбор аргументов -------------------------------------------------

    def _path_and_body(
        self, arguments: Mapping[str, Any],
    ) -> tuple[str, dict[str, Any] | None]:
        raise NotImplementedError

    @staticmethod
    def _check_deadline(value: Any) -> None:
        if value is None:
            return
        if not isinstance(value, str):
            raise ToolArgumentError(
                'ожидается дата YYYY-MM-DD или null', path='arguments.deadline',
            )
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            raise ToolArgumentError(
                'ожидается дата YYYY-MM-DD', path='arguments.deadline',
            ) from None
        if parsed.isoformat() != value:
            raise ToolArgumentError(
                'ожидается дата YYYY-MM-DD', path='arguments.deadline',
            )

    # --- HTTP --------------------------------------------------------------

    @staticmethod
    def _http_error_message(
        config: GipToolsConfig, status: int, response: httpx.Response,
    ) -> str:
        """Безопасный текст ошибки: код + строковый ``detail`` конверта GIP."""
        detail = ''
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if isinstance(payload, Mapping):
            raw = payload.get('detail')
            if isinstance(raw, str):
                text = raw.strip()
                if config.token:
                    text = text.replace(config.token, '***')
                detail = mask_secrets(text, max_length=200)
        return detail

    def call(
        self,
        arguments: Mapping[str, Any],
        *,
        timeout_ms: int | None = None,
    ) -> ToolResult:
        started = time.monotonic()

        def _elapsed() -> int:
            return int((time.monotonic() - started) * 1000)

        def _fail(code: str, message: str) -> ToolResult:
            text = str(message)
            token = self._config.token
            if token:
                text = text.replace(token, '***')
            return ToolResult.failure(
                code,
                mask_secrets(text, max_length=MAX_ERROR_MESSAGE),
                duration_ms=_elapsed(),
                attempts=1,
            )

        try:
            args = self.validate(arguments)
        except (ToolArgumentError, ValueError) as exc:
            return _fail(ERROR_INVALID_ARGUMENTS, str(exc))

        # Периметр: проект задаётся только контекстом запуска. Схемы не
        # объявляют эти поля и отклоняют их; проверка продублирована здесь.
        for key in PROJECT_ARGUMENT_KEYS:
            if key in args:
                return _fail(
                    ERROR_INVALID_ARGUMENTS,
                    f'arguments.{key}: проект задаётся контекстом запуска '
                    'и не может быть переопределён',
                )

        config = self._config
        if not config.ready:
            return _fail(
                ERROR_TOOL_UNAVAILABLE,
                'Интеграция с GIP-Ассистентом выключена или не настроена.',
            )
        if not self._project_external_id:
            return _fail(
                ERROR_TOOL_UNAVAILABLE,
                'Проект запуска не привязан к проекту GIP.',
            )
        if self.scope not in config.scopes:
            return _fail(
                ERROR_TOOL_UNAVAILABLE,
                f'Настройки интеграции не разрешают scope {self.scope} '
                f'для инструмента {self.name}.',
            )

        try:
            path, body = self._path_and_body(args)
        except ToolArgumentError as exc:
            return _fail(ERROR_INVALID_ARGUMENTS, str(exc))

        try:
            if timeout_ms is not None:
                effective_timeout_ms = self.resolve_timeout_ms(timeout_ms)
            else:
                effective_timeout_ms = self.resolve_timeout_ms(
                    config.timeout_ms,
                )
        except ValueError as exc:
            return _fail(ERROR_INVALID_ARGUMENTS, str(exc))

        url = f'{config.base_url}{GATEWAY_PREFIX}{path}'
        headers: dict[str, str] = {
            'Authorization': f'Bearer {config.token}',
            'Accept': 'application/json',
        }
        if self.requires_approval:
            approval_id = self._approval_id()
            if not approval_id:
                return _fail(
                    ERROR_APPROVAL_REQUIRED,
                    f'Инструмент {self.name} изменяет данные GIP и требует '
                    'зафиксированного решения человека approve в этом запуске.',
                )
            body = dict(body or {})
            body['approval_id'] = approval_id
            headers['Idempotency-Key'] = self._idempotency_key(
                args, approval_id,
            )
        if body is not None:
            headers['Content-Type'] = 'application/json'

        timeout_seconds = effective_timeout_ms / 1000.0
        try:
            with httpx.Client(
                transport=self._transport,
                follow_redirects=False,
                timeout=httpx.Timeout(timeout_seconds),
            ) as client:
                response = client.request(
                    self.method,
                    url,
                    headers=headers,
                    json=body if body is not None else None,
                )
        except httpx.TimeoutException:
            return _fail(
                ERROR_TIMEOUT,
                f'GIP не ответил за {timeout_seconds:g} с ({self.name}).',
            )
        except (httpx.HTTPError, OSError) as exc:
            return _fail(
                ERROR_NETWORK,
                f'Сетевая ошибка при обращении к GIP ({type(exc).__name__}).',
            )
        except Exception as exc:  # noqa: BLE001 — наружу не поднимаем
            return _fail(
                ERROR_TOOL_ERROR,
                f'Ошибка вызова GIP ({type(exc).__name__}).',
            )

        status = response.status_code
        if 300 <= status < 400:
            return _fail(
                ERROR_HTTP_STATUS,
                f'GIP ответил редиректом HTTP {status} ({self.name}) — '
                'переходы по редиректам запрещены.',
            )
        if status >= 400:
            if status == 429:
                return _fail(
                    ERROR_RATE_LIMITED,
                    f'GIP вернул HTTP 429 ({self.name}).',
                )
            detail = self._http_error_message(config, status, response)
            message = f'GIP вернул HTTP {status} ({self.name}).'
            if detail:
                message = f'{message} {detail}'
            return _fail(ERROR_HTTP_STATUS, message)

        try:
            data = response.json()
        except ValueError:
            return _fail(
                ERROR_TOOL_ERROR,
                f'GIP вернул некорректный JSON (HTTP {status}, {self.name}).',
            )
        return ToolResult.success(data, duration_ms=_elapsed(), attempts=1)


class GipGetProjectTool(_GipTool):
    """Чтение проекта GIP, привязанного к проекту запуска."""

    name = GIP_TOOL_GET_PROJECT
    description = (
        'Возвращает проект GIP, привязанный к проекту запуска: id, name, '
        'code, status. Проект задаётся контекстом запуска, аргументов нет.'
    )
    scope = SCOPE_PROJECT_READ
    method = 'GET'
    idempotent = True
    input_schema = {
        'type': 'object', 'properties': {}, 'additionalProperties': False,
    }

    def _path_and_body(self, arguments):
        return f'/projects/{self._project_segment()}', None


class GipListTasksTool(_GipTool):
    """Список задач проекта GIP (до 200 задач)."""

    name = GIP_TOOL_LIST_TASKS
    description = (
        'Возвращает список задач проекта GIP (до 200): id, project_id, '
        'title, description, status, deadline. Проект — из контекста запуска.'
    )
    scope = SCOPE_TASKS_READ
    method = 'GET'
    idempotent = True
    input_schema = {
        'type': 'object', 'properties': {}, 'additionalProperties': False,
    }

    def _path_and_body(self, arguments):
        return f'/projects/{self._project_segment()}/tasks', None


class GipGetTaskTool(_GipTool):
    """Статус одной задачи проекта GIP."""

    name = GIP_TOOL_GET_TASK
    description = (
        'Возвращает задачу проекта GIP по task_id (UUID): id, project_id, '
        'title, description, status, deadline. Проект — из контекста запуска.'
    )
    scope = SCOPE_TASKS_READ
    method = 'GET'
    idempotent = True
    input_schema = {
        'type': 'object',
        'properties': {'task_id': _TASK_ID_SCHEMA},
        'required': ['task_id'],
        'additionalProperties': False,
    }

    def _path_and_body(self, arguments):
        task = self._task_segment(arguments)
        return (
            f'/projects/{self._project_segment()}/tasks/{task}', None,
        )


class GipListOverdueRfisTool(_GipTool):
    """Просроченные RFI проекта GIP."""

    name = GIP_TOOL_LIST_OVERDUE_RFIS
    description = (
        'Возвращает просроченные RFI проекта GIP: id, project_id, title, '
        'rfi_due_date, rfi_state. Проект — из контекста запуска.'
    )
    scope = SCOPE_RFI_READ
    method = 'GET'
    idempotent = True
    input_schema = {
        'type': 'object', 'properties': {}, 'additionalProperties': False,
    }

    def _path_and_body(self, arguments):
        return f'/projects/{self._project_segment()}/rfis/overdue', None


_CREATE_TASK_SCHEMA = {
    'type': 'object',
    'properties': {
        'title': {'type': 'string', 'minLength': 1, 'maxLength': 500},
        'description': _DESCRIPTION_SCHEMA,
        'status': {
            'type': ['string', 'null'], 'enum': [*TASK_STATUSES, None],
        },
        'deadline': _DEADLINE_SCHEMA,
    },
    'required': ['title'],
    'additionalProperties': False,
}

_UPDATE_TASK_SCHEMA = {
    'type': 'object',
    'properties': {
        'task_id': _TASK_ID_SCHEMA,
        'title': {'type': 'string', 'minLength': 1, 'maxLength': 500},
        'description': _DESCRIPTION_SCHEMA,
        'status': {'type': 'string', 'enum': list(TASK_STATUSES)},
        'deadline': _DEADLINE_SCHEMA,
    },
    'required': ['task_id'],
    'additionalProperties': False,
}

_UPDATE_FIELDS = ('title', 'description', 'status', 'deadline')


class GipCreateTaskTool(_GipTool):
    """Создание задачи в проекте GIP (только после approve человека)."""

    name = GIP_TOOL_CREATE_TASK
    description = (
        'Создаёт задачу в проекте GIP. Опасный инструмент: выполняется '
        'только после одобрения человека approve. Поля: title (обязателен), '
        'description, status (NOT_STARTED/IN_PROGRESS/REVIEW/REWORK/DONE/'
        'CANCELLED), deadline (YYYY-MM-DD). Проект — из контекста запуска.'
    )
    scope = SCOPE_TASKS_WRITE
    method = 'POST'
    idempotent = False
    dangerous = True
    requires_approval = True
    input_schema = _CREATE_TASK_SCHEMA

    def _path_and_body(self, arguments):
        body: dict[str, Any] = {'title': arguments['title']}
        for field in ('description', 'status', 'deadline'):
            if field in arguments:
                body[field] = arguments[field]
        self._check_deadline(body.get('deadline'))
        return f'/projects/{self._project_segment()}/tasks', body


class GipUpdateTaskTool(_GipTool):
    """Изменение задачи проекта GIP (только после approve человека)."""

    name = GIP_TOOL_UPDATE_TASK
    description = (
        'Изменяет задачу проекта GIP (task_id обязателен; title, description, '
        'status, deadline — хотя бы одно поле). Опасный инструмент: '
        'выполняется только после одобрения человека approve. Проект — из '
        'контекста запуска.'
    )
    scope = SCOPE_TASKS_WRITE
    method = 'PATCH'
    idempotent = False
    dangerous = True
    requires_approval = True
    input_schema = _UPDATE_TASK_SCHEMA

    def _path_and_body(self, arguments):
        body = {
            field: arguments[field]
            for field in _UPDATE_FIELDS
            if field in arguments
        }
        if not body:
            raise ToolArgumentError(
                'укажите хотя бы одно поле: title, description, status, '
                'deadline',
                path='arguments',
            )
        self._check_deadline(body.get('deadline'))
        task = self._task_segment(arguments)
        return f'/projects/{self._project_segment()}/tasks/{task}', body


_GIP_TOOL_CLASSES = (
    GipGetProjectTool,
    GipListTasksTool,
    GipGetTaskTool,
    GipListOverdueRfisTool,
    GipCreateTaskTool,
    GipUpdateTaskTool,
)


def build_gip_tools(
    *,
    project_external_id: str | None = None,
    approval_provider: Callable[[], Any] | None = None,
    run_id: int | None = None,
    config: GipToolsConfig | None = None,
    transport: httpx.BaseTransport | None = None,
) -> list[Tool]:
    """Собрать инструменты GIP или пустой список (fail-closed, без сети).

    Инструменты создаются только при включённой и настроенной интеграции
    (флаг, базовый URL, сервисный токен) и непустом ``project_external_id``
    из контекста запуска. В список попадают только инструменты, чей scope
    входит в ``scopes`` настроек (иначе объявление не показывается, а вызов
    отклоняется кодом ``tool_unavailable``).
    """
    effective = config if config is not None else load_gip_config()
    project = str(project_external_id or '').strip()
    if not effective.ready or not project:
        return []
    return [
        cls(
            project,
            config=effective,
            transport=transport,
            approval_provider=approval_provider,
            run_id=run_id,
        )
        for cls in _GIP_TOOL_CLASSES
        if cls.scope in effective.scopes
    ]
