"""Встроенные шаблоны графов для К7 ``GET templates/`` (волна 2.1B).

Загрузчик перенесён в ``agent_builder.services.templates`` (волна 7), чтобы
страница «Графы агентов» и внешний К7 API использовали один источник.
Здесь — реэкспорт без изменения поведения К7: глобальные встроенные шаблоны
из библиотеки острова, недоступный каталог → пустой список с предупреждением.
"""

from __future__ import annotations

from agent_builder.services.templates import builtin_templates

__all__ = ['builtin_templates']
