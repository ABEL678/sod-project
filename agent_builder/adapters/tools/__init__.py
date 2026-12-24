"""Встроенные инструменты приложения agent_builder (волна 4A).

Пакет адаптеров: ``http_request``, ``calculator``,
``search_project_documents`` и реестр ``registry``.
"""

from .calculator import CalculatorTool, evaluate_expression
from .http_request import HttpRequestTool, host_is_allowed
from .registry import (
    BUILTIN_TOOL_NAMES,
    ToolRegistry,
    build_default_tools,
    get_tool,
)
from .search_project_documents import SearchProjectDocumentsTool

__all__ = [
    'BUILTIN_TOOL_NAMES',
    'CalculatorTool',
    'HttpRequestTool',
    'SearchProjectDocumentsTool',
    'ToolRegistry',
    'build_default_tools',
    'evaluate_expression',
    'get_tool',
    'host_is_allowed',
]
