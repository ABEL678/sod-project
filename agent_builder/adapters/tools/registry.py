"""Реестр встроенных инструментов агента (волна 4A, шаги 4.1–4.3).

Единая точка входа для рантайма (волна 5) и LLM-адаптера (4.4):

- ``BUILTIN_TOOL_NAMES`` — имена встроенных инструментов:
  ``calculator``, ``search_project_documents``, ``http_request``;
- ``ToolRegistry`` — именованный набор инструментов (``register``/``get``/
  ``require``/``names``/``specs``);
- ``build_default_tools(project_id=..., company_id=..., user=...)`` —
  новый реестр с тремя встроенными инструментами; контекст компании/
  проекта/пользователя передаётся только в ``search_project_documents``
  (tenant-фильтр RAG), остальные инструменты контекст не используют;
- ``get_tool(name, ...)`` — инструмент по имени из реестра по умолчанию
  (``ValueError`` для неизвестного имени).

Настройки http_request (allowlist и таймаут) читаются адаптером лениво из
Django settings на каждом вызове — реестр их не кэширует.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from agent_builder.domain.runtime.context import (
    SOURCE_GIP,
    SOURCE_SOD,
    tool_allowed_for_source,
)
from agent_builder.ports.tool import Tool

from .calculator import CalculatorTool
from .gip_tools import build_gip_tools
from .http_request import HttpRequestTool
from .search_project_documents import SearchProjectDocumentsTool

__all__ = [
    'BUILTIN_TOOL_NAMES',
    'ToolRegistry',
    'build_default_tools',
    'get_tool',
]

BUILTIN_TOOL_NAMES = (
    'calculator',
    'search_project_documents',
    'http_request',
)


class ToolRegistry:
    """Именованный набор инструментов (порядок регистрации сохраняется)."""

    def __init__(self, tools: Iterable[Tool] | None = None) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools or ():
            self.register(tool)

    def register(self, tool: Tool) -> None:
        """Зарегистрировать инструмент; имя обязательно и уникально."""
        if not isinstance(tool, Tool):
            raise TypeError('в реестр можно регистрировать только Tool')
        name = str(getattr(tool, 'name', '') or '')
        if not name:
            raise ValueError('у инструмента не задано имя')
        if name in self._tools:
            raise ValueError(f'инструмент {name} уже зарегистрирован')
        self._tools[name] = tool

    def get(self, name: str) -> Tool | None:
        """Инструмент по имени или ``None``."""
        return self._tools.get(name)

    def require(self, name: str) -> Tool:
        """Инструмент по имени или ``ValueError`` (нет в реестре)."""
        tool = self._tools.get(name)
        if tool is None:
            raise ValueError(f'инструмент {name} не зарегистрирован')
        return tool

    def names(self) -> tuple[str, ...]:
        return tuple(self._tools.keys())

    def specs(self) -> list[dict[str, Any]]:
        """Объявления инструментов для LLM/UI (см. ``Tool.spec``)."""
        return [tool.spec() for tool in self._tools.values()]

    def for_source(self, source: str) -> 'ToolRegistry':
        """Копия реестра только с инструментами, доступными при ``source``.

        Нейтральные инструменты (``sources is None``) остаются; инструменты с
        перечнем источников (например, ``('gip',)``) при чужом ``source``
        отфильтровываются — и из ``specs()`` (LLM не видит объявления), и из
        ``get()``/``require()`` (``tool_call`` вернёт ``tool_unavailable``).
        """
        return ToolRegistry(
            tool for tool in self._tools.values()
            if tool_allowed_for_source(tool, source)
        )

    def __contains__(self, name: object) -> bool:
        return name in self._tools

    def __len__(self) -> int:
        return len(self._tools)

    def __iter__(self):
        return iter(self._tools.values())


def build_default_tools(
    *,
    project_id: int | None = None,
    company_id: int | None = None,
    user: Any = None,
    extra_tools: Iterable[Tool] = (),
    source: str = SOURCE_SOD,
    project_external_id: str | None = None,
    approval_provider: Any = None,
    run_id: int | None = None,
) -> ToolRegistry:
    """Реестр встроенных инструментов с контекстом запуска.

    ``source`` — источник исполнения (``sod`` | ``gip``): дополнительные
    инструменты с объявленным ``sources`` подключаются только при совпадении.
    GIP-инструменты (``adapters/tools/gip_tools.py``) регистрируются только
    при ``source='gip'``, включённой и настроенной интеграции и непустом
    ``project_external_id`` из контекста запуска (fail-closed: иначе их нет
    в реестре вовсе, сеть не вызывается). ``approval_provider`` и ``run_id``
    передаются пишущим GIP-инструментам (approval_id и Idempotency-Key).
    """
    registry = ToolRegistry([
        CalculatorTool(),
        SearchProjectDocumentsTool(
            project_id=project_id,
            company_id=company_id,
            user=user,
        ),
        HttpRequestTool(),
    ])
    for tool in extra_tools:
        if tool_allowed_for_source(tool, source):
            registry.register(tool)
    if source == SOURCE_GIP:
        gip_tools = build_gip_tools(
            project_external_id=project_external_id,
            approval_provider=approval_provider,
            run_id=run_id,
        )
        for tool in gip_tools:
            if tool.name not in registry:
                registry.register(tool)
    return registry.for_source(source)


def get_tool(
    name: str,
    *,
    project_id: int | None = None,
    company_id: int | None = None,
    user: Any = None,
    source: str = SOURCE_SOD,
    project_external_id: str | None = None,
    approval_provider: Any = None,
    run_id: int | None = None,
) -> Tool:
    """Встроенный инструмент по имени (``ValueError`` для неизвестного)."""
    return build_default_tools(
        project_id=project_id,
        company_id=company_id,
        user=user,
        source=source,
        project_external_id=project_external_id,
        approval_provider=approval_provider,
        run_id=run_id,
    ).require(name)
