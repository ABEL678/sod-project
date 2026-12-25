"""Ошибки сервисов запусков agent_builder (волна 5B, шаги 5.1, 5.7–5.9).

Единый тип :class:`RunServiceError` с машинным ``code`` и подсказкой
``http_status`` для будущих API-эндпоинтов (волна 6). Сервисы не пробрасывают
наружу ``AgentRun.DoesNotExist``/``IntegrityError``.
"""

from __future__ import annotations

__all__ = [
    'RunServiceError',
    'RunNotFoundError',
    'InvalidGraphError',
    'InvalidRunStateError',
    'HumanTimeoutError',
    'InvalidContextError',
    'GraphServiceError',
    'GraphNotFoundError',
    'GraphVersionNotFoundError',
    'GraphVersionConflictError',
]


class RunServiceError(Exception):
    """Ошибка сервиса запусков: ``code`` — машинный код, ``http_status`` — подсказка API."""

    code = 'run_error'
    http_status = 400

    def __init__(self, message, *, code=None, http_status=None, details=None):
        if code is not None:
            self.code = code
        if http_status is not None:
            self.http_status = http_status
        self.message = str(message)
        self.details = dict(details or {})
        super().__init__(self.message)


class RunNotFoundError(RunServiceError):
    """Запуск (или версия графа) не найден."""

    code = 'run_not_found'
    http_status = 404


class InvalidGraphError(RunServiceError):
    """Граф/версия не прошли повторную валидацию — запуск не создаётся."""

    code = 'invalid_graph'
    http_status = 422

    def __init__(self, message, *, code=None, http_status=None, issues=None):
        self.issues = list(issues or [])
        super().__init__(
            message, code=code, http_status=http_status,
            details={'issues': self.issues},
        )


class InvalidRunStateError(RunServiceError):
    """Операция недопустима для текущего статуса запуска (терминальный/не paused)."""

    code = 'invalid_run_state'
    http_status = 409

    def __init__(self, message, *, code=None, http_status=None, current=None,
                 target=None):
        self.current = current
        self.target = target
        super().__init__(
            message, code=code, http_status=http_status,
            details={'current': current, 'target': target},
        )


class HumanTimeoutError(InvalidRunStateError):
    """Ожидание человека истекло — запуск переведён в failed/human_timeout."""

    code = 'human_timeout'


class InvalidContextError(RunServiceError):
    """Контекст внешнего запуска недопустим (неизвестный source и т.п.) — 422."""

    code = 'validation_error'
    http_status = 422

    def __init__(self, message, *, code=None, http_status=None,
                 field='context.source'):
        self.issues = [{
            'severity': 'error', 'code': 'invalid_field',
            'message': str(message), 'node_id': None, 'path': field,
        }]
        super().__init__(
            message, code=code, http_status=http_status,
            details={'issues': self.issues},
        )


class GraphServiceError(Exception):
    """Ошибка сервиса графов: ``code`` — машинный код, ``http_status`` — подсказка API."""

    code = 'graph_error'
    http_status = 400

    def __init__(self, message, *, code=None, http_status=None, details=None):
        if code is not None:
            self.code = code
        if http_status is not None:
            self.http_status = http_status
        self.message = str(message)
        self.details = dict(details or {})
        super().__init__(self.message)


class GraphNotFoundError(GraphServiceError):
    """Граф не найден (или принадлежит другой компании — без раскрытия)."""

    code = 'graph_not_found'
    http_status = 404


class GraphVersionNotFoundError(GraphNotFoundError):
    """Версия графа не найдена (или граф чужой компании)."""

    code = 'graph_version_not_found'


class GraphVersionConflictError(GraphServiceError):
    """``base_version`` не совпадает с текущей версией графа (409)."""

    code = 'version_conflict'
    http_status = 409
