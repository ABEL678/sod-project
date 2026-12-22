"""Структурированные нарушения инвариантов и стоп-исключение (S-13).

Чистый домен: без Django/ORM. Нарушение инварианта — стоп и эскалация
человеку; сервисные хуки вызывают ``ensure_valid(...)`` до записи в БД.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Violation:
    """Структурированное нарушение инварианта."""

    code: str
    invariant: str
    message: str
    field: str = ''

    def as_dict(self) -> dict:
        return {
            'code': self.code,
            'invariant': self.invariant,
            'message': self.message,
            'field': self.field,
        }


class InvariantViolation(Exception):
    """Стоп-исключение валидатора: операция/конфигурация нарушает инвариант."""

    def __init__(self, violations):
        self.violations = tuple(violations)
        super().__init__(
            '; '.join(
                f'[{v.invariant}] {v.code}: {v.message}' for v in self.violations
            ),
        )

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(v.code for v in self.violations)

    def as_list(self) -> list[dict]:
        return [v.as_dict() for v in self.violations]


def ensure_valid(violations) -> None:
    """Бросает ``InvariantViolation``, если передан список непуст."""
    violations = list(violations)
    if violations:
        raise InvariantViolation(violations)
