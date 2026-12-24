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

from agent_builder.ports.tool import Tool

from .calculator import CalculatorTool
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
) -> ToolRegistry:
    """Реестр встроенных инструментов с контекстом запуска."""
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
        registry.register(tool)
    return registry


def get_tool(
    name: str,
    *,
    project_id: int | None = None,
    company_id: int | None = None,
    user: Any = None,
) -> Tool:
    """Встроенный инструмент по имени (``ValueError`` для неизвестного)."""
    return build_default_tools(
        project_id=project_id,
        company_id=company_id,
        user=user,
    ).require(name)
