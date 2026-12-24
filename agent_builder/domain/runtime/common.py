"""Общие константы и вспомогательные типы рантайма (волна 5A)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from ..masking import DEFAULT_MAX_LENGTH as MASKING_MAX_LENGTH

DEFAULT_RETRY_BACKOFF_MS = 100
AGENT_PROTOCOL_VERSION = 1
AGENT_ACTIONS = ('tool', 'finish', 'handoff')
HUMAN_DECISIONS = ('approve', 'reject', 'edit')
CODE_GUARDRAIL_BLOCKED = 'guardrail_blocked'
CODE_BUDGET_EXCEEDED = 'budget_exceeded'
CODE_INVALID_HANDOFF = 'invalid_handoff'
CODE_NO_MATCHING_EDGE = 'no_matching_edge'
MAX_ERROR_MESSAGE = 300
MAX_OBSERVATION_TEXT = 4000
WORKFLOW_COUNTED_TYPES = frozenset({'llm', 'tool', 'router', 'memory', 'guardrail'})
TRANSIENT_ERROR_CODES = frozenset({'timeout', 'network_error', 'rate_limited'})
MASK_LIMIT = MASKING_MAX_LENGTH
MISSING = object()


class GraphRuntimeError(ValueError):
    """Граф не компилируется рантаймом (``code``, ``message``)."""

    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class _Result:
    kind: str
    code: str = ''
    message: str = ''
    details: dict = field(default_factory=dict)


@dataclass
class _ToolOutcome:
    ok: bool
    output: object = None
    error_code: str = ''
    error_message: str = ''
    duration_ms: int = 0
    attempts: int = 1
    transient: bool = False


@dataclass
class _ToolCall:
    blocked: bool = False
    outcome: object = None
    result: object = None


class _StepContext:
    """Контекст одного шага: состояние, буфер событий, метка времени."""

    __slots__ = ('engine', 'state', 'events', 't0')

    def __init__(self, engine, state, events, t0):
        self.engine = engine
        self.state = state
        self.events = events
        self.t0 = t0

    def emit(self, event_type, node_id, payload):
        self.events.append({
            'type': event_type,
            'node_id': node_id,
            'payload': payload,
        })

    def elapsed_ms(self):
        base = int(self.state['budgets'].get('elapsed_ms', 0) or 0)
        return base + _ms(self.engine._clock() - self.t0)

    def sleep(self, seconds):
        self.engine._sleep(seconds)


def _ms(seconds):
    return int(round(max(0.0, float(seconds)) * 1000))


def _int(value, default=0):
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_text(value):
    """Текст для проверки/наблюдения: str как есть, остальное — JSON."""
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return str(value)


def _safe_text(text, limit=MAX_ERROR_MESSAGE):
    from ..masking import mask_secrets
    return mask_secrets(str(text or ''), max_length=limit)


def _json_safe(value):
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return str(value)


def _lookup(variables, dotted):
    current = variables
    for part in dotted.split('.'):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return MISSING
    return current
