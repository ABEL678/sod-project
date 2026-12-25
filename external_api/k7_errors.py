"""Конверт ошибок К7 «Конструктор агентов» (волна 2.1B).

Переводит ошибки доменных сервисов ``agent_builder`` в единый конверт
спайна §2.2 ``{status, code, error, details?, errors}`` с кодами К7
(``docs/SPINE_CONTRACTS_K7_AGENT_BUILDER.md`` §5.1): ``graph_not_found``,
``graph_version_not_found``, ``run_not_found``, ``project_not_found``,
``invalid_graph``, ``idempotency_conflict``, ``state_conflict``,
``human_timeout``, ``validation_error``.
"""

from __future__ import annotations

from external_api.exceptions import error_response

__all__ = [
    'K7ValidationError',
    'validation_error',
    'not_found',
    'state_conflict',
    'agent_builder_error_response',
]


class K7ValidationError(Exception):
    """Ошибка схемы запроса К7: ``reason``, ``field`` и карта ``errors``."""

    def __init__(self, message, *, reason='invalid_request', field=None, errors=None):
        self.message = str(message)
        self.reason = str(reason)
        self.field = field
        self.errors = dict(errors or ({field: [self.message]} if field else {}))
        super().__init__(self.message)


def validation_error(exc):
    """``422 validation_error`` с ``details.reason``/``field`` и ``errors``."""
    details = {'reason': exc.reason}
    if exc.field:
        details['field'] = exc.field
    return error_response(
        'validation_error', exc.message, status=422, details=details,
        errors=exc.errors or {'non_field_errors': [exc.message]},
    )


def not_found(code, message):
    return error_response(
        code, message, status=404, errors={'non_field_errors': [message]},
    )


def state_conflict(reason, message, **extra):
    details = {'reason': reason, **extra}
    return error_response(
        'state_conflict', message, status=409, details=details,
        errors={'non_field_errors': [message]},
    )


def _issues_errors(issues):
    """``errors`` для ``invalid_graph`` — список замечаний конструктора (§5.1)."""
    return [dict(item) for item in (issues or [])]


def agent_builder_error_response(exc):
    """Ответ-ошибка К7 для исключения сервиса ``agent_builder`` (или ``None``)."""
    from agent_builder.services.errors import (
        GraphNotFoundError,
        GraphServiceError,
        GraphVersionConflictError,
        GraphVersionNotFoundError,
        HumanTimeoutError,
        InvalidContextError,
        InvalidGraphError,
        InvalidRunStateError,
        RunNotFoundError,
        RunServiceError,
    )

    if isinstance(exc, InvalidGraphError):
        issues = _issues_errors(getattr(exc, 'issues', None))
        return error_response(
            'invalid_graph', str(exc), status=422,
            details={'reason': 'invalid_graph', 'issues': issues},
            errors=issues,
        )
    if isinstance(exc, HumanTimeoutError):
        return error_response(
            'human_timeout', str(exc), status=409,
            details={'reason': 'human_timeout'},
            errors={'non_field_errors': [str(exc)]},
        )
    if isinstance(exc, InvalidRunStateError):
        code = str(getattr(exc, 'code', '') or 'invalid_state')
        if code == 'run_terminal':
            return state_conflict('run_terminal', str(exc))
        if code == 'run_not_paused':
            return state_conflict('run_not_paused', str(exc))
        return error_response(
            'validation_error', str(exc), status=422,
            details={'reason': code}, errors={'non_field_errors': [str(exc)]},
        )
    if isinstance(exc, InvalidContextError):
        return error_response(
            'validation_error', str(exc), status=422,
            details={'reason': 'invalid_context', 'field': 'context'},
            errors={'context': [str(exc)]},
        )
    if isinstance(exc, RunNotFoundError):
        code = str(getattr(exc, 'code', '') or 'run_not_found')
        if code not in ('graph_version_not_found', 'run_not_found'):
            code = 'run_not_found'
        return not_found(code, str(exc))
    if isinstance(exc, GraphVersionNotFoundError):
        return not_found('graph_version_not_found', str(exc))
    if isinstance(exc, GraphNotFoundError):
        return not_found('graph_not_found', str(exc))
    if isinstance(exc, GraphVersionConflictError):
        current = (getattr(exc, 'details', None) or {}).get('current_version')
        return state_conflict(
            'version_conflict', str(exc), current_version=current,
        )
    if isinstance(exc, GraphServiceError):
        code = str(getattr(exc, 'code', '') or 'graph_error')
        if code in ('project_not_found', 'project_forbidden'):
            return not_found('project_not_found', 'Проект не найден.')
        if code == 'version_conflict':
            return state_conflict('version_conflict', str(exc))
        return error_response(
            'validation_error', str(exc), status=422,
            details={'reason': code}, errors={'non_field_errors': [str(exc)]},
        )
    if isinstance(exc, RunServiceError):
        return error_response(
            'validation_error', str(exc), status=422,
            details={'reason': str(getattr(exc, 'code', '') or 'run_error')},
            errors={'non_field_errors': [str(exc)]},
        )
    return None
