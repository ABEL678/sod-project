"""S-35: чистый доменный автомат цикла аттестации (без Django/ORM).

Цикл аттестации одной выдачи и одной модели (``provider`` + ``model``)
проходит только разрешённые переходы:

    scheduled -> in_progress -> passed | failed | blocked
    scheduled -> cancelled
    in_progress -> cancelled
    passed -> rolled_back

Красный результат (``failed``/``blocked``) не является допуском: выдача
остаётся заблокированной до нового цикла с PASS S-35a. Повторный запуск с тем
же ``idempotency_key`` возвращает существующий цикл (идемпотентность), новый
цикл получает следующий номер (история).
"""

from __future__ import annotations

from dataclasses import dataclass

CYCLE_SCHEDULED = 'scheduled'
CYCLE_IN_PROGRESS = 'in_progress'
CYCLE_PASSED = 'passed'
CYCLE_FAILED = 'failed'
CYCLE_BLOCKED = 'blocked'
CYCLE_CANCELLED = 'cancelled'
CYCLE_ROLLED_BACK = 'rolled_back'

CYCLE_STATUSES = (
    CYCLE_SCHEDULED, CYCLE_IN_PROGRESS, CYCLE_PASSED,
    CYCLE_FAILED, CYCLE_BLOCKED, CYCLE_CANCELLED, CYCLE_ROLLED_BACK,
)
OPEN_CYCLE_STATUSES = (CYCLE_SCHEDULED, CYCLE_IN_PROGRESS)
RED_CYCLE_STATUSES = (CYCLE_FAILED, CYCLE_BLOCKED)

TRIGGER_HIRE = 'hire'
TRIGGER_TRANSFER = 'transfer'
TRIGGER_PERIODIC = 'periodic'
TRIGGER_MODEL_CHANGE = 'model_change'
TRIGGER_PROVIDER_CHANGE = 'provider_change'
TRIGGER_SKILL_VERSION = 'skill_version'
TRIGGER_ROLLBACK = 'rollback'
TRIGGER_MANUAL = 'manual'

TRIGGERS = (
    TRIGGER_HIRE, TRIGGER_TRANSFER, TRIGGER_PERIODIC, TRIGGER_MODEL_CHANGE,
    TRIGGER_PROVIDER_CHANGE, TRIGGER_SKILL_VERSION, TRIGGER_ROLLBACK,
    TRIGGER_MANUAL,
)

TRANSITIONS: dict[str, frozenset[str]] = {
    CYCLE_SCHEDULED: frozenset({CYCLE_IN_PROGRESS, CYCLE_CANCELLED}),
    CYCLE_IN_PROGRESS: frozenset({
        CYCLE_PASSED, CYCLE_FAILED, CYCLE_BLOCKED, CYCLE_CANCELLED,
    }),
    CYCLE_PASSED: frozenset({CYCLE_ROLLED_BACK}),
    CYCLE_FAILED: frozenset(),
    CYCLE_BLOCKED: frozenset(),
    CYCLE_CANCELLED: frozenset(),
    CYCLE_ROLLED_BACK: frozenset(),
}


class AttestationStateError(ValueError):
    """Недопустимый переход состояния цикла аттестации."""


def can_transition(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(current, frozenset())


def ensure_transition(current: str, target: str) -> str:
    if not can_transition(current, target):
        raise AttestationStateError(
            f'Недопустимый переход цикла аттестации: {current!r} → {target!r}.'
        )
    return target


def red_status_from_admission(admission: dict) -> str:
    """Структурный статус допуска S-35a → статус цикла (без подделки PASS)."""
    if admission.get('allowed'):
        return CYCLE_PASSED
    status = str(admission.get('status') or '')
    if status in ('fail', 'degraded'):
        return CYCLE_FAILED
    reason = str(admission.get('reason') or '')
    if reason.startswith('status:fail') or reason.startswith('status:degraded'):
        return CYCLE_FAILED
    return CYCLE_BLOCKED


@dataclass(frozen=True)
class OwnerCheck:
    ok: bool
    label: str = ''
    reason: str = ''


def validate_human_owner(label: str, *, position_codes=()) -> OwnerCheck:
    """Владелец выдачи — человек (непустая подпись, не код агентской должности)."""
    text = (label or '').strip()
    if not text:
        return OwnerCheck(False, reason='owner_required')
    lowered = text.lower()
    if lowered.startswith('agent:') or lowered.startswith('position:'):
        return OwnerCheck(False, reason='owner_must_be_human')
    if text in set(position_codes or ()):
        return OwnerCheck(False, reason='owner_must_not_be_position')
    return OwnerCheck(True, label=text)
