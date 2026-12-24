"""Таймаут ожидания решения человека (шаги 5.8–5.9).

Эффективный порог ``approval_timeout_ms``: значение узла (сохранено в
``state.pending_human.approval_timeout_ms``) → значение графа
(``graph_json.settings.approval_timeout_ms``) → настройка
``AGENT_BUILDER_HUMAN_TIMEOUT_SECONDS`` (секунды, по умолчанию 3600).
Момент постановки на паузу — ``created_at`` последнего события
``human.requested`` (пишется в одной транзакции с чекпоинтом паузы).
"""

from __future__ import annotations

from django.conf import settings

from agent_builder.models import AgentRunEvent

__all__ = [
    'DEFAULT_HUMAN_TIMEOUT_SECONDS',
    'HUMAN_TIMEOUT_MESSAGE',
    'effective_approval_timeout_ms',
    'paused_at',
    'human_timeout_expired',
]

DEFAULT_HUMAN_TIMEOUT_SECONDS = 3600
HUMAN_TIMEOUT_MESSAGE = 'Истёк таймаут ожидания решения человека.'


def _ms(value):
    """Положительное число миллисекунд из значения графа/узла (иначе ``None``)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _graph_setting(run, key):
    version = run.graph_version
    if version is None:
        return None
    graph_json = version.graph_json
    if not isinstance(graph_json, dict):
        return None
    graph_settings = graph_json.get('settings')
    if not isinstance(graph_settings, dict):
        return None
    return graph_settings.get(key)


def _default_timeout_ms():
    raw = getattr(
        settings, 'AGENT_BUILDER_HUMAN_TIMEOUT_SECONDS',
        DEFAULT_HUMAN_TIMEOUT_SECONDS,
    )
    try:
        value = int(float(raw) * 1000)
    except (TypeError, ValueError):
        return DEFAULT_HUMAN_TIMEOUT_SECONDS * 1000
    return value if value > 0 else DEFAULT_HUMAN_TIMEOUT_SECONDS * 1000


def effective_approval_timeout_ms(run):
    """Порог ожидания человека (мс): узел → граф → настройка по умолчанию."""
    state = run.state if isinstance(run.state, dict) else {}
    pending = state.get('pending_human')
    pending = pending if isinstance(pending, dict) else {}
    candidates = (
        pending.get('approval_timeout_ms'),
        _graph_setting(run, 'approval_timeout_ms'),
    )
    for candidate in candidates:
        value = _ms(candidate)
        if value is not None:
            return value
    return _default_timeout_ms()


def paused_at(run):
    """Момент постановки на паузу: ``created_at`` последнего ``human.requested``."""
    event = (
        AgentRunEvent.objects.filter(run_id=run.pk, type='human.requested')
        .order_by('-seq').only('created_at').first()
    )
    if event is not None:
        return event.created_at
    return run.heartbeat_at


def human_timeout_expired(run, now):
    """Истёк ли срок ожидания решения человека на момент ``now``."""
    timeout_ms = effective_approval_timeout_ms(run)
    anchor = paused_at(run)
    if timeout_ms is None or anchor is None:
        return False
    return (now - anchor).total_seconds() * 1000 >= timeout_ms
