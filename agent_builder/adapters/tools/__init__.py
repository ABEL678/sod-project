"""Встроенные инструменты приложения agent_builder (волна 4A).

Пакет адаптеров: ``http_request``, ``calculator``,
``search_project_documents``. Реестр — ``agent_builder.adapters.tools.registry``.
"""

from .http_request import HttpRequestTool

__all__ = ['HttpRequestTool']
