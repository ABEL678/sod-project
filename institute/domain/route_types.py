"""S-36 (FR-23): типы результата маршрутизации из звеньев (RouteDecision).

Вынесено из ``services/links.py`` (лимит 800 строк). Контракт для S-14/S-31a:
``RouteDecision`` несёт явный признак маршрута, цели (звено + человек +
должность + выдача + скилл + выданные инструменты) и отсечённые перекрытия.
"""

from __future__ import annotations

from dataclasses import dataclass

from institute.domain.link_models import Link
from institute.domain.models import Position, SkillGrant


class RouteNotFound(Exception):
    """Маршрут не найден (явная ошибка, не молчаливый fallback)."""

    def __init__(self, code: str = 'no_route', message: str = 'Маршрут не найден.'):
        super().__init__(message)
        self.code = code or 'no_route'
        self.message = message


@dataclass(frozen=True)
class RouteTarget:
    """Один исполнимый маршрут: звено + человек + должность + выдача + скилл."""

    link: Link
    human: object
    position: Position
    grant: SkillGrant
    skill: object
    tools: tuple[str, ...]
    skill_tools: tuple[str, ...]
    priority: int
    specificity: int

    @property
    def human_id(self) -> int:
        return self.human.pk

    @property
    def position_id(self) -> int:
        return self.position.pk

    @property
    def grant_id(self) -> int:
        return self.grant.pk

    @property
    def skill_id(self) -> int:
        return self.skill.pk


@dataclass(frozen=True)
class RouteDecision:
    """Результат маршрутизации: явный признак, цели и отсечённые перекрытия."""

    routed: bool
    code: str = 'ok'
    reason: str = ''
    targets: tuple[RouteTarget, ...] = ()
    company_id: int | None = None
    task_id: int | None = None
    object_label: str = ''
    overridden: tuple[dict, ...] = ()
    excluded: tuple[dict, ...] = ()

    @property
    def primary(self) -> RouteTarget | None:
        return self.targets[0] if self.targets else None

    @property
    def links(self) -> tuple:
        return tuple(dict.fromkeys(t.link for t in self.targets))

    @property
    def positions(self) -> tuple:
        return tuple(dict.fromkeys(t.position for t in self.targets))

    @property
    def humans(self) -> tuple:
        return tuple(dict.fromkeys(t.human for t in self.targets))

    @property
    def grants(self) -> tuple:
        return tuple(dict.fromkeys(t.grant for t in self.targets))

    @property
    def skills(self) -> tuple:
        return tuple(dict.fromkeys(t.skill for t in self.targets))

    @property
    def tools(self) -> tuple[str, ...]:
        ordered: list[str] = []
        for target in self.targets:
            for tool in target.tools:
                if tool not in ordered:
                    ordered.append(tool)
        return tuple(ordered)

    def require(self) -> 'RouteDecision':
        if not self.routed:
            raise RouteNotFound(self.code, self.reason or 'Маршрут не найден.')
        return self
