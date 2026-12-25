"""Контекст внешнего запуска агента (К7, волна 2.1A, задачи 1.4–1.5).

Чистый домен (только stdlib): от контекста зависят доступные инструменты,
аудит и записи ``AgentAuditLog``. Источник исполнения ограничен перечнем
``ALLOWED_SOURCES``; неизвестный — :class:`ExecutionContextError` (API
отвечает 422 ``validation_error``).

Контекст НЕ входит в чекпоинт ``AgentRun.state`` (state-контракт 5A/5B не
меняется): он хранится полями ``AgentRun`` и передаётся в движок отдельно.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

__all__ = [
    'ALLOWED_SOURCES',
    'SOURCE_GIP',
    'SOURCE_SOD',
    'ExecutionContext',
    'ExecutionContextError',
    'tool_allowed_for_source',
]

SOURCE_SOD = 'sod'
SOURCE_GIP = 'gip'
ALLOWED_SOURCES = (SOURCE_SOD, SOURCE_GIP)

_TEXT_LIMITS = {
    'project_external_id': 100,
    'actor_external_id': 100,
    'on_behalf_of': 255,
}
_TEXT_FIELDS = tuple(_TEXT_LIMITS)


class ExecutionContextError(ValueError):
    """Недопустимый контекст исполнения (неизвестный source, неверный тип поля)."""


def tool_allowed_for_source(tool, source):
    """Доступен ли инструмент при данном ``source``.

    ``sources`` инструмента — перечень источников, которым он доступен
    (``None`` или пусто — инструмент нейтрален и доступен везде). Например,
    GIP-инструмент объявляет ``sources = ('gip',)`` и при ``source='sod'``
    отфильтровывается и из ``specs()``, и из ``tool_call``.
    """
    allowed = getattr(tool, 'sources', None)
    if not allowed:
        return True
    return source in tuple(allowed)


@dataclass(frozen=True)
class ExecutionContext:
    """Контекст запуска: ``source`` + внешние идентификаторы (nullable)."""

    source: str = SOURCE_SOD
    project_external_id: str | None = None
    actor_external_id: str | None = None
    on_behalf_of: str | None = None

    def __post_init__(self):
        if not isinstance(self.source, str) or self.source not in ALLOWED_SOURCES:
            allowed = ', '.join(ALLOWED_SOURCES)
            raise ExecutionContextError(
                f'Неизвестный source контекста исполнения: {self.source!r}. '
                f'Допустимые значения: {allowed}.',
            )
        for name in _TEXT_FIELDS:
            value = getattr(self, name)
            if value is None:
                continue
            if not isinstance(value, str):
                raise ExecutionContextError(
                    f'Поле {name} контекста исполнения должно быть строкой или null.',
                )
            if len(value) > _TEXT_LIMITS[name]:
                raise ExecutionContextError(
                    f'Поле {name} контекста исполнения длиннее '
                    f'{_TEXT_LIMITS[name]} символов.',
                )

    @property
    def is_external(self):
        """Запуск инициирован внешним продуктом (не СОД)."""
        return self.source != SOURCE_SOD

    def allows_tool(self, tool):
        """Доступен ли инструмент при данном источнике."""
        return tool_allowed_for_source(tool, self.source)

    def to_dict(self):
        """JSON-представление контекста (все поля)."""
        return {
            'source': self.source,
            'project_external_id': self.project_external_id,
            'actor_external_id': self.actor_external_id,
            'on_behalf_of': self.on_behalf_of,
        }

    @classmethod
    def from_data(cls, data=None):
        """Построить контекст из ``None``/dict/контекста; ошибки — ``ExecutionContextError``."""
        if data is None:
            return cls()
        if isinstance(data, cls):
            return data
        if not isinstance(data, Mapping):
            raise ExecutionContextError(
                'Контекст исполнения должен быть JSON-объектом.',
            )
        unknown = sorted(set(data) - {'source', *_TEXT_FIELDS})
        if unknown:
            raise ExecutionContextError(
                'Неизвестные поля контекста исполнения: ' + ', '.join(unknown) + '.',
            )
        return cls(
            source=data.get('source', SOURCE_SOD),
            project_external_id=data.get('project_external_id'),
            actor_external_id=data.get('actor_external_id'),
            on_behalf_of=data.get('on_behalf_of'),
        )
