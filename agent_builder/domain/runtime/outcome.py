"""Результат одного шага рантайма (:class:`StepOutcome`)."""

from __future__ import annotations

from dataclasses import dataclass, field

__all__ = ['KIND_CONTINUE', 'KIND_FINISHED', 'KIND_PAUSED_HUMAN',
           'KIND_FAILED', 'KIND_GUARDRAIL_BLOCKED', 'KIND_BUDGET_EXCEEDED',
           'STEP_KINDS', 'STATUS_BY_KIND', 'StepOutcome']

KIND_CONTINUE = 'continue'
KIND_FINISHED = 'finished'
KIND_PAUSED_HUMAN = 'paused_human'
KIND_FAILED = 'failed'
KIND_GUARDRAIL_BLOCKED = 'guardrail_blocked'
KIND_BUDGET_EXCEEDED = 'budget_exceeded'
KIND_CANCELLED = 'cancelled'

STEP_KINDS = (
    KIND_CONTINUE,
    KIND_FINISHED,
    KIND_PAUSED_HUMAN,
    KIND_FAILED,
    KIND_GUARDRAIL_BLOCKED,
    KIND_BUDGET_EXCEEDED,
)

#: Статус запуска после шага с данным kind.
STATUS_BY_KIND = {
    KIND_CONTINUE: 'running',
    KIND_FINISHED: 'succeeded',
    KIND_PAUSED_HUMAN: 'paused_human',
    KIND_FAILED: 'failed',
    KIND_GUARDRAIL_BLOCKED: 'guardrail_blocked',
    KIND_BUDGET_EXCEEDED: 'budget_exceeded',
}


@dataclass(frozen=True)
class StepOutcome:
    """Итог одного вызова :meth:`RuntimeEngine.step`.

    ``kind`` — ``continue`` | ``finished`` | ``paused_human`` | ``failed`` |
    ``guardrail_blocked`` | ``budget_exceeded``; ``state`` — новое состояние
    (входное не изменяется); ``events`` — события шага (список dict
    ``{"type", "node_id", "payload"}``); ``code``/``message`` — машинный код
    и безопасный текст ошибки/остановки; ``details`` — безопасные детали
    (например, ``{"limit": "max_steps", "rule": "injection_defense"}``).
    """

    kind: str
    state: dict
    events: list = field(default_factory=list)
    code: str = ''
    message: str = ''
    details: dict = field(default_factory=dict)
