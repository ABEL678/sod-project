"""Машина статусов запуска (шаг 5.2, design.md §7).

Чистый модуль (только stdlib). Статусы совпадают с ``AgentRun.Status``
(модели) — домен сам модели не импортирует. Переходы однонаправленные:
из терминального статуса запуск не возвращается в активный (resume
отменённого/завершённого запрещён).

Допустимые переходы::

    queued        -> running | cancelled | failed
    running       -> paused_human | succeeded | failed | cancelled
                     | budget_exceeded | guardrail_blocked
    paused_human  -> running (после решения человека) | failed | cancelled
    succeeded, failed, cancelled, budget_exceeded, guardrail_blocked -> (нет)
"""

from __future__ import annotations

__all__ = [
    'RUN_STATUSES',
    'ACTIVE_STATUSES',
    'TERMINAL_STATUSES',
    'ALLOWED_TRANSITIONS',
    'InvalidTransition',
    'can_transition',
    'transition',
]

STATUS_QUEUED = 'queued'
STATUS_RUNNING = 'running'
STATUS_PAUSED_HUMAN = 'paused_human'
STATUS_SUCCEEDED = 'succeeded'
STATUS_FAILED = 'failed'
STATUS_CANCELLED = 'cancelled'
STATUS_BUDGET_EXCEEDED = 'budget_exceeded'
STATUS_GUARDRAIL_BLOCKED = 'guardrail_blocked'

RUN_STATUSES = (
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_PAUSED_HUMAN,
    STATUS_SUCCEEDED,
    STATUS_FAILED,
    STATUS_CANCELLED,
    STATUS_BUDGET_EXCEEDED,
    STATUS_GUARDRAIL_BLOCKED,
)

ACTIVE_STATUSES = (STATUS_QUEUED, STATUS_RUNNING, STATUS_PAUSED_HUMAN)

TERMINAL_STATUSES = (
    STATUS_SUCCEEDED,
    STATUS_FAILED,
    STATUS_CANCELLED,
    STATUS_BUDGET_EXCEEDED,
    STATUS_GUARDRAIL_BLOCKED,
)

ALLOWED_TRANSITIONS = {
    STATUS_QUEUED: frozenset({STATUS_RUNNING, STATUS_CANCELLED, STATUS_FAILED}),
    STATUS_RUNNING: frozenset({
        STATUS_PAUSED_HUMAN,
        STATUS_SUCCEEDED,
        STATUS_FAILED,
        STATUS_CANCELLED,
        STATUS_BUDGET_EXCEEDED,
        STATUS_GUARDRAIL_BLOCKED,
    }),
    STATUS_PAUSED_HUMAN: frozenset({
        STATUS_RUNNING,
        STATUS_FAILED,
        STATUS_CANCELLED,
    }),
    STATUS_SUCCEEDED: frozenset(),
    STATUS_FAILED: frozenset(),
    STATUS_CANCELLED: frozenset(),
    STATUS_BUDGET_EXCEEDED: frozenset(),
    STATUS_GUARDRAIL_BLOCKED: frozenset(),
}


class InvalidTransition(ValueError):
    """Недопустимый переход статуса запуска.

    Атрибуты: ``current`` (исходный статус), ``target`` (целевой статус).
    """

    def __init__(self, current, target):
        self.current = current
        self.target = target
        super().__init__(
            f'Недопустимый переход статуса запуска: {current!r} → {target!r}.',
        )


def can_transition(current, target):
    """Разрешён ли переход ``current -> target`` (bool)."""
    if current not in ALLOWED_TRANSITIONS or target not in RUN_STATUSES:
        return False
    return target in ALLOWED_TRANSITIONS[current]


def transition(current, target):
    """Выполнить переход статуса; вернуть ``target``.

    Raises:
        InvalidTransition: неизвестный статус или запрещённый переход
            (в том числе из терминального).
    """
    if not can_transition(current, target):
        raise InvalidTransition(current, target)
    return target
