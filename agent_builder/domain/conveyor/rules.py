"""Retry-политика и лимиты диспетчера конвейера ИИ-задач (шаг 1.1).

Чистый домен (без Django-моделей). Правила детерминированны и не зависят
от LLM: повтор разрешён только для транзиентных кодов ошибок и в пределах
лимита попыток; неизвестный код — запрет (fail-closed, не угадывать).
"""

from django.core.exceptions import ValidationError

__all__ = [
    'TRANSIENT_ERROR_CODES',
    'NO_RETRY_ERROR_CODES',
    'DEFAULT_MAX_PARALLEL',
    'DEFAULT_MAX_RETRIES',
    'DEFAULT_TASK_TIMEOUT_S',
    'MAX_PARALLEL_RANGE',
    'MAX_RETRIES_RANGE',
    'TASK_TIMEOUT_RANGE',
    'can_retry',
    'validate_limits',
]

TRANSIENT_ERROR_CODES = frozenset({'timeout', 'unavailable', '5xx', 'rate_limited'})
NO_RETRY_ERROR_CODES = frozenset({'guardrail_violation', 'verification_failed', 'invalid_input', 'tool_not_allowed'})

DEFAULT_MAX_PARALLEL = 5      # диапазон 1..20
DEFAULT_MAX_RETRIES = 2       # диапазон 0..5
DEFAULT_TASK_TIMEOUT_S = 900  # диапазон 60..3600

MAX_PARALLEL_RANGE = (1, 20)
MAX_RETRIES_RANGE = (0, 5)
TASK_TIMEOUT_RANGE = (60, 3600)


def can_retry(error_code: str, attempts: int, max_retries: int) -> bool:
    """Разрешён ли повтор после ошибки ``error_code``.

    ``True`` только если код входит в ``TRANSIENT_ERROR_CODES`` и число
    сделанных попыток ``attempts`` меньше ``max_retries``. Коды из
    ``NO_RETRY_ERROR_CODES`` и неизвестные коды — ``False`` (fail-closed).
    """
    if error_code not in TRANSIENT_ERROR_CODES:
        return False
    return attempts < max_retries


def _in_range(value, low: int, high: int) -> bool:
    """Значение — целое число (не bool) в закрытом диапазоне ``low..high``."""
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and low <= value <= high
    )


def validate_limits(max_parallel: int, max_retries: int, task_timeout_s: int) -> None:
    """Проверить лимиты пакета; нарушение — ``ValidationError('limits_invalid')``.

    В сообщении — какие поля и допустимые диапазоны нарушены.
    """
    violations = []
    checks = (
        ('max_parallel', max_parallel, *MAX_PARALLEL_RANGE),
        ('max_retries', max_retries, *MAX_RETRIES_RANGE),
        ('task_timeout_s', task_timeout_s, *TASK_TIMEOUT_RANGE),
    )
    for field, value, low, high in checks:
        if not _in_range(value, low, high):
            violations.append(f'{field}={value!r} (допустимо {low}..{high})')
    if violations:
        raise ValidationError(
            'Лимиты пакета вне диапазона: ' + '; '.join(violations),
            code='limits_invalid',
        )
