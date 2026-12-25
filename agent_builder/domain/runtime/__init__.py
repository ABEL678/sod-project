"""Доменный рантайм графа (волна 5A, шаги 5.2–5.6).

Публичный API реэкспортируется в :mod:`agent_builder.domain.services`.
"""

from .conditions import (
    ConditionError,
    evaluate_condition,
    is_default_condition,
)
from .context import (
    ALLOWED_SOURCES,
    SOURCE_GIP,
    SOURCE_SOD,
    ExecutionContext,
    ExecutionContextError,
    tool_allowed_for_source,
)
from .engine import (
    AGENT_ACTIONS,
    AGENT_PROTOCOL_VERSION,
    DEFAULT_RETRY_BACKOFF_MS,
    HUMAN_DECISIONS,
    TRANSIENT_ERROR_CODES,
    GraphRuntimeError,
    RuntimeEngine,
    StepOutcome,
    apply_human_decision,
)
from .outcome import (
    KIND_BUDGET_EXCEEDED,
    KIND_CONTINUE,
    KIND_FAILED,
    KIND_FINISHED,
    KIND_GUARDRAIL_BLOCKED,
    KIND_PAUSED_HUMAN,
    STATUS_BY_KIND,
    STEP_KINDS,
)
from .state import (
    REQUIRED_STATE_KEYS,
    STATE_SCHEMA_VERSION,
    StateError,
    initial_state,
    restore_state,
    state_from_json,
    state_to_json,
)
from .statuses import (
    ACTIVE_STATUSES,
    ALLOWED_TRANSITIONS,
    RUN_STATUSES,
    TERMINAL_STATUSES,
    InvalidTransition,
    can_transition,
    transition,
)

__all__ = [
    'AGENT_ACTIONS',
    'AGENT_PROTOCOL_VERSION',
    'DEFAULT_RETRY_BACKOFF_MS',
    'HUMAN_DECISIONS',
    'TRANSIENT_ERROR_CODES',
    'GraphRuntimeError',
    'RuntimeEngine',
    'StepOutcome',
    'apply_human_decision',
    'ConditionError',
    'evaluate_condition',
    'is_default_condition',
    'ALLOWED_SOURCES',
    'SOURCE_GIP',
    'SOURCE_SOD',
    'ExecutionContext',
    'ExecutionContextError',
    'tool_allowed_for_source',
    'KIND_BUDGET_EXCEEDED',
    'KIND_CONTINUE',
    'KIND_FAILED',
    'KIND_FINISHED',
    'KIND_GUARDRAIL_BLOCKED',
    'KIND_PAUSED_HUMAN',
    'STATUS_BY_KIND',
    'STEP_KINDS',
    'REQUIRED_STATE_KEYS',
    'STATE_SCHEMA_VERSION',
    'StateError',
    'initial_state',
    'restore_state',
    'state_from_json',
    'state_to_json',
    'ACTIVE_STATUSES',
    'ALLOWED_TRANSITIONS',
    'RUN_STATUSES',
    'TERMINAL_STATUSES',
    'InvalidTransition',
    'can_transition',
    'transition',
]
