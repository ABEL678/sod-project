"""Единый конверт ошибок REST-спайна (П4, docs/SPINE_CONTRACTS_K1_K5.md §2.2).

Один формат на весь ``/api/v1/``::

    {"status": "error", "code": "...", "error": "...", "details": {...},
     "errors": {...}}

``details`` необязателен. Ключ ``errors`` — переходное дублирование старого
содержимого для потребителей 4A–4D (одна редакция контракта); ГИП читает
``error``. Токен и текст исключения в тело не попадают.
"""

from rest_framework.exceptions import APIException
from rest_framework.response import Response
from rest_framework.views import exception_handler

# Коды §2.3 контракта. Всё остальное — из таблицы статусов ниже.
CONTRACT_ERROR_CODES = frozenset({
    'validation_error',
    'unauthorized',
    'forbidden',
    'not_found',
    'idempotency_conflict',
    'state_conflict',
    'payload_rejected',
    'version_rollback',
    'rate_limited',
    'internal_error',
    'unavailable',
    'not_implemented',
    # Коды К7 «Конструктор агентов» (§5.1 SPINE_CONTRACTS_K7_AGENT_BUILDER.md):
    # расширяют перечень §2.3, К0–К6 не затрагивают.
    'graph_not_found',
    'graph_version_not_found',
    'run_not_found',
    'project_not_found',
    'invalid_graph',
    'human_timeout',
})

STATUS_CODES = {
    400: 'validation_error',
    401: 'unauthorized',
    403: 'forbidden',
    404: 'not_found',
    405: 'validation_error',
    406: 'validation_error',
    409: 'state_conflict',
    415: 'validation_error',
    429: 'rate_limited',
    500: 'internal_error',
    501: 'not_implemented',
    503: 'unavailable',
}

DEFAULT_MESSAGES = {
    400: 'Запрос не прошёл проверку схемы',
    401: 'Требуется действующий API-токен',
    403: 'У токена нет требуемого scope',
    404: 'Объект не найден',
    405: 'Метод не поддерживается',
    429: 'Превышен предел частоты обращений',
    500: 'Внутренняя ошибка сервера',
    501: 'Возможность объявлена контрактом, но не реализована',
    503: 'Сервис недоступен',
}


class NotSupportedError(APIException):
    """Контракт объявлен, источника данных в СОД нет (П3, §2.3)."""

    status_code = 501
    default_detail = (
        'Контракт объявлен, но источника данных в СОД ещё нет'
    )
    default_code = 'not_implemented'


class SnapshotLimitExceeded(APIException):
    """Превышен предел полного снимка — сигнал ошибки данных (§3.1)."""

    status_code = 500
    default_detail = 'Предел полного снимка превышен — ошибка данных'
    default_code = 'internal_error'


def error_payload(code: str, error: str, *, details=None, errors=None) -> dict:
    """Собирает тело ошибки в едином конверте (плюс переходный ``errors``)."""
    payload = {'status': 'error', 'code': code, 'error': error}
    if details is not None:
        payload['details'] = details
    payload['errors'] = errors if errors is not None else {'non_field_errors': [error]}
    return payload


def error_response(
    code: str,
    error: str,
    *,
    status: int = 400,
    details=None,
    errors=None,
) -> Response:
    """Готовый ``Response`` в едином конверте для ручных отказов во views."""
    return Response(
        error_payload(code, error, details=details, errors=errors),
        status=status,
    )


def flatten_serializer_errors(errors, prefix=None) -> str:
    """«Человеческий текст» из ошибок сериализатора для поля ``error`` (§2.2).

    Вложенные объекты схемы (``goal_candidate`` К2, §5.2) разворачиваются
    рекурсией с префиксом поля: ``goal_candidate.formulation: Это поле не может
    быть пустым.`` Прежняя версия отдавала вложенное значение ``repr``-ом
    ``ErrorDetail`` — не человеческим текстом (MINOR-4 аудита С4+С12).

    Живёт здесь, а не в ``views``: это сборка текста конверта §2.2, и рядом с
    ``_error_message`` ей место; заодно ``views.py`` вернулся под правило
    «файл ≤ 800 строк» (AGENTS.md 1.4).
    """
    parts = []
    items = errors.items() if isinstance(errors, dict) else [(None, errors)]
    for field, value in items:
        name = None if field in (None, 'non_field_errors') else field
        if prefix and name is not None:
            name = f'{prefix}.{name}'
        elif prefix:
            name = prefix
        if isinstance(value, dict):
            nested = flatten_serializer_errors(value, prefix=name)
            if nested:
                parts.append(nested)
            continue
        messages = value if isinstance(value, (list, tuple)) else [value]
        for message in messages:
            text = str(message)
            parts.append(text if name is None else f'{name}: {text}')
    return '; '.join(part for part in parts if part)


def _error_code(exc, status: int) -> str:
    code = getattr(exc, 'default_code', '') or ''
    if code in CONTRACT_ERROR_CODES:
        return code
    return STATUS_CODES.get(status, 'internal_error' if status >= 500 else 'validation_error')


def _error_message(data, status: int) -> str:
    """Человеческий текст из ответа DRF; токены и тексты исключений не берём."""
    if isinstance(data, dict):
        detail = data.get('detail')
        if detail:
            return str(detail)
        parts = []
        for field, value in data.items():
            if isinstance(value, (list, tuple)):
                text = '; '.join(str(item) for item in value)
            else:
                text = str(value)
            parts.append(text if field == 'non_field_errors' else f'{field}: {text}')
        if parts:
            return '; '.join(parts)
    elif isinstance(data, (list, tuple)):
        text = '; '.join(str(item) for item in data)
        if text:
            return text
    elif data:
        return str(data)
    return DEFAULT_MESSAGES.get(status, 'Ошибка запроса')


def api_exception_handler(exc, context):
    """Единый конверт ошибок ``/api/v1/``: ``{status, code, error, ...}``."""
    response = exception_handler(exc, context)
    if response is None:
        return None

    status = response.status_code
    details = getattr(exc, 'details', None)
    response.data = error_payload(
        _error_code(exc, status),
        _error_message(response.data, status),
        details=details,
        errors=response.data,
    )
    return response
