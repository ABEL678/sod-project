"""Единый конверт ошибок внутреннего API agent_builder (design.md §5).

Все ошибки — JSON ``{"code": str, "message": str, "issues": [...]}`` (``issues``
всегда список; у ошибок валидации графа — замечания доменного формата
``severity/code/message/node_id/path``). Ошибки сервисов
(``RunServiceError``/``GraphServiceError``) несут ``code``/``http_status``/
``issues`` и транслируются как есть. DRF-исключения (неверный JSON, метод,
CSRF, права) приводятся к тому же конверту.
"""

from __future__ import annotations

import json

from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from agent_builder.services.errors import GraphServiceError, RunServiceError

__all__ = [
    'APIRequestError',
    'error_response',
    'agent_builder_api_exception_handler',
]

STATUS_DEFAULT_CODES = {
    400: 'invalid_request',
    401: 'not_authenticated',
    403: 'permission_denied',
    404: 'not_found',
    405: 'method_not_allowed',
    406: 'not_acceptable',
    409: 'conflict',
    415: 'unsupported_media_type',
    429: 'throttled',
    500: 'internal_error',
}


class APIRequestError(Exception):
    """Ошибка запроса на уровне API (неверный ввод/права): ``status`` и ``issues``."""

    def __init__(self, message, *, code='invalid_request', status=400, issues=None):
        self.message = str(message)
        self.code = str(code)
        self.status = int(status)
        self.issues = list(issues or [])
        super().__init__(self.message)


def error_response(code, message, *, status, issues=None):
    """Ответ-ошибка единого формата ``{code, message, issues[]}``."""
    return Response(
        {'code': str(code), 'message': str(message), 'issues': list(issues or [])},
        status=status,
    )


def _detail_text(detail):
    if isinstance(detail, (list, dict)):
        return json.dumps(detail, ensure_ascii=False, default=str)
    return str(detail)


def agent_builder_api_exception_handler(exc, context):
    """Обработчик исключений API agent_builder (подключён в базовой вьюхе)."""
    if isinstance(exc, APIRequestError):
        return error_response(
            exc.code, exc.message, status=exc.status, issues=exc.issues,
        )
    if isinstance(exc, (RunServiceError, GraphServiceError)):
        issues = getattr(exc, 'issues', None)
        if issues is None:
            issues = (getattr(exc, 'details', None) or {}).get('issues') or []
        return error_response(
            getattr(exc, 'code', 'error'), getattr(exc, 'message', str(exc)),
            status=getattr(exc, 'http_status', 400), issues=issues,
        )
    response = drf_exception_handler(exc, context)
    if response is None:
        return None
    code = getattr(exc, 'default_code', '') or STATUS_DEFAULT_CODES.get(
        response.status_code, 'error',
    )
    if code in ('parse_error', 'invalid'):
        code = 'invalid_json' if code == 'parse_error' else 'invalid_request'
    detail = getattr(exc, 'detail', None)
    message = (
        _detail_text(detail) if detail is not None
        else STATUS_DEFAULT_CODES.get(response.status_code, 'error')
    )
    headers = {
        key: value for key, value in dict(response.headers).items()
        if key.lower() != 'content-type'
    }
    return Response(
        {'code': code, 'message': message, 'issues': []},
        status=response.status_code, headers=headers,
    )
