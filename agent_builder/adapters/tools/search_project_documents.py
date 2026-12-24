"""Инструмент ``search_project_documents``: поиск по документам через RAG СОД (4.3).

Реализует порт ``agent_builder.ports.tool.Tool`` и переиспользует
существующий сервис ИИ-контура СОД — ``ai_checks.domain.services.rag_answer``
(эмбеддинг вопроса → векторный поиск по ``ProjectDocumentChunk`` и
``InternalChunk`` с tenant-фильтрами → синтез ответа LLM с цитатами).
Сервис импортируется лениво (в момент вызова), чтобы модуль адаптера
импортировался без ИИ-контура.

Аргументы (``input_schema``): ``query`` (строка 1..1000, обязательна),
``limit`` (целое 1..20, необязательно; по умолчанию 4 — ``top_k``
RAG-поиска). Компания/проект/пользователь берутся ТОЛЬКО из контекста
конструктора (``company_id``/``project_id``/``user``), а не из аргументов
вызова: LLM не может подменить tenant-фильтр.

DI-параметры конструктора (``embedding_service``, ``vector_backend``,
``project_backend``, ``llm_provider``, ``search_fn``) — швы тестов и
смены адаптеров; передаются в ``rag_answer`` как есть. Без них работает
штатный путь ``rag_answer`` (настройки компании/системы, PostgreSQL
pgvector).

Результат: ``ok=True``, ``output = {"answer": str, "sources": list}``,
где ``sources`` — источники RAG в формате СОД (``type``,
``document_title``, ``section_code``, ``page``, ``text``, ``score``,
``chunk_id``, ``tenant_scope``). ``output`` — недоверенные данные.

Ошибки (исключения наружу не поднимаются):
- ``invalid_arguments`` — аргументы не по схеме/пустой query;
- ``tool_unavailable`` — сервис поиска отсутствует или недоступен:
  ImportError/ModuleNotFoundError при импорте ``rag_answer``,
  ``NotImplementedError`` (векторный поиск недоступен, напр. не
  PostgreSQL), ``AIProviderConfigError``/``AISecretKeyError`` (не
  настроены эмбеддинги/ключи), а также если ``search_fn`` не передан и
  не импортируется;
- ``tool_error`` — прочая ошибка сервиса (сеть, неожиданный результат).

Инструмент идемпотентен (только чтение), не опасен, подтверждения не
требует. Таймаут: ``rag_answer`` не принимает timeout — адаптер фиксирует
``timeout_ms`` в контракте, фактическое ограничение времени обеспечивает
рантайм (волна 5) и таймауты httpx внутри провайдеров.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any, Callable

from agent_builder.ports.tool import (
    ERROR_INVALID_ARGUMENTS,
    ERROR_TOOL_ERROR,
    ERROR_TOOL_UNAVAILABLE,
    Tool,
    ToolArgumentError,
    ToolResult,
)

__all__ = [
    'DEFAULT_LIMIT',
    'MAX_LIMIT',
    'SearchProjectDocumentsTool',
]

DEFAULT_LIMIT = 4
MAX_LIMIT = 20
MAX_QUERY_LENGTH = 1000


def _load_default_search() -> Callable[..., dict]:
    """Лениво импортировать существующий RAG-сервис СОД."""
    from ai_checks.domain.services import rag_answer

    return rag_answer


def _unavailable_error_types() -> tuple[type[BaseException], ...]:
    """Типы исключений, означающие недоступность сервиса поиска."""
    types: list[type[BaseException]] = [
        ImportError,
        ModuleNotFoundError,
        NotImplementedError,
        AttributeError,
    ]
    try:
        from ai_checks.domain.ai_settings import AIProviderConfigError
        types.append(AIProviderConfigError)
    except ImportError:  # pragma: no cover — окружение без ИИ-контура
        pass
    try:
        from ai_checks.domain.crypto import AISecretKeyError
        types.append(AISecretKeyError)
    except ImportError:  # pragma: no cover — окружение без ИИ-контура
        pass
    return tuple(types)


class SearchProjectDocumentsTool(Tool):
    """Поиск по документам проекта/базе знаний через RAG СОД."""

    name = 'search_project_documents'
    description = (
        'Ищет ответ и фрагменты в документах проекта и базе знаний СОД '
        '(RAG). Аргументы: query (строка), limit (1..20, по умолчанию 4). '
        'Компания и проект задаются контекстом запуска.'
    )
    idempotent = True
    dangerous = False
    requires_approval = False
    timeout_ms = 60_000
    input_schema = {
        'type': 'object',
        'properties': {
            'query': {
                'type': 'string',
                'minLength': 1,
                'maxLength': MAX_QUERY_LENGTH,
            },
            'limit': {
                'type': 'integer',
                'minimum': 1,
                'maximum': MAX_LIMIT,
            },
        },
        'required': ['query'],
        'additionalProperties': False,
    }

    def __init__(
        self,
        *,
        project_id: int | None = None,
        company_id: int | None = None,
        user: Any = None,
        source_type: str | None = None,
        embedding_service: Any = None,
        vector_backend: Any = None,
        project_backend: Any = None,
        llm_provider: Any = None,
        search_fn: Callable[..., dict] | None = None,
    ) -> None:
        self.project_id = project_id
        self.company_id = company_id
        self._user = user
        self._source_type = source_type
        self._embedding_service = embedding_service
        self._vector_backend = vector_backend
        self._project_backend = project_backend
        self._llm_provider = llm_provider
        self._search_fn = search_fn

    def _resolve_search(self) -> Callable[..., dict]:
        if self._search_fn is not None:
            return self._search_fn
        return _load_default_search()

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
        query = args['query'].strip()
        if not query:
            return _fail(ERROR_INVALID_ARGUMENTS,
                         'arguments.query: пустой поисковый запрос')
        if timeout_ms is not None:
            try:
                self.resolve_timeout_ms(timeout_ms)
            except ValueError as exc:
                return _fail(ERROR_INVALID_ARGUMENTS, str(exc))
        limit = int(args.get('limit') or DEFAULT_LIMIT)

        unavailable = _unavailable_error_types()
        try:
            search_fn = self._resolve_search()
        except unavailable as exc:
            return _fail(
                ERROR_TOOL_UNAVAILABLE,
                'сервис поиска по документам недоступен '
                f'({type(exc).__name__})',
            )
        except Exception as exc:  # noqa: BLE001 — наружу не поднимаем
            return _fail(
                ERROR_TOOL_ERROR,
                f'сервис поиска по документам недоступен '
                f'({type(exc).__name__})',
            )
        if not callable(search_fn):
            return _fail(
                ERROR_TOOL_UNAVAILABLE,
                'сервис поиска по документам недоступен (rag_answer не '
                'является вызываемым)',
            )

        kwargs: dict[str, Any] = {
            'question': query,
            'project_id': self.project_id,
            'company_id': self.company_id,
            'user': self._user,
            'top_k': limit,
        }
        if self._source_type is not None:
            kwargs['source_type'] = self._source_type
        if self._embedding_service is not None:
            kwargs['embedding_service'] = self._embedding_service
        if self._vector_backend is not None:
            kwargs['vector_backend'] = self._vector_backend
        if self._project_backend is not None:
            kwargs['project_backend'] = self._project_backend
        if self._llm_provider is not None:
            kwargs['llm_provider'] = self._llm_provider

        try:
            result = search_fn(**kwargs)
        except unavailable as exc:
            return _fail(
                ERROR_TOOL_UNAVAILABLE,
                f'сервис поиска по документам недоступен '
                f'({type(exc).__name__})',
            )
        except Exception as exc:  # noqa: BLE001 — наружу не поднимаем
            return _fail(
                ERROR_TOOL_ERROR,
                f'ошибка сервиса поиска по документам '
                f'({type(exc).__name__})',
            )

        if not isinstance(result, Mapping):
            return _fail(
                ERROR_TOOL_ERROR,
                'сервис поиска по документам вернул неожиданный результат',
            )
        sources = result.get('sources') or []
        if not isinstance(sources, list):
            sources = []
        output = {
            'answer': result.get('answer') or '',
            'sources': sources,
        }
        return ToolResult.success(
            output, duration_ms=_elapsed(), attempts=1,
        )
