"""Общие метки и безопасное представление трасс (S-44, FR-24).

Никаких сырых ответов LLM, промптов, секретов и персональных данных:
- статусы и причины остановки переводятся в понятные подписи;
- текст ошибки проходит ``humanize_error`` (маскирование секретов и почты,
  схлопывание пробелов, ограничение длины) до попадания в модель/шаблон;
- выход шага (``SkillRunStep.output``) содержит только sha256/длину и в
  трассу не выводится вовсе.
"""

from __future__ import annotations

import re

from institute.domain.coordinator_models import (
    SkillRunStatus,
    SkillRunStepStatus,
)
from institute.domain.models import ReviewTaskFailureReason, ReviewTaskStatus

RUN_STATUS_LABELS = dict(SkillRunStatus.choices)
STEP_STATUS_LABELS = dict(SkillRunStepStatus.choices)
TASK_STATUS_LABELS = dict(ReviewTaskStatus.choices)

COST_STATUS_LABELS = {
    'priced': 'Рассчитана',
    'unknown': 'Цена неизвестна',
    'not_applicable': 'Без тарификации (вызов не выполнен)',
    '': 'Цена неизвестна',
}

STEP_KIND_LABELS = {
    'deterministic': 'Детерминированный шаг',
    'llm': 'Модельный шаг',
}

#: Понятные подписи кодов ``SkillRun.failure_reason``,
#: ``SkillRunStep.stop_reason`` и ``LLMCallLog.stop_reason``.
STOP_REASON_LABELS = {
    'step_timeout': 'Таймаут шага — нужна проверка человеком',
    'cost_unknown': 'Цена вызова неизвестна при лимите стоимости — остановка',
    'cost_limit_exceeded': 'Превышен лимит стоимости прогона',
    'time_limit_exceeded': 'Превышен лимит длительности прогона',
    'invariant_violation': 'Нарушение инвариантов',
    'handler_error': 'Ошибка обработчика шага',
    'provider_unavailable': 'Провайдер недоступен',
    'model_unavailable': 'Модель недоступна — тихий резерв запрещён',
    'provider_error': 'Ошибка вызова провайдера',
    'model_mismatch': 'Провайдер вернул другую модель — подмена запрещена',
    'denied': 'Операция запрещена политикой',
    'internal_error': 'Внутренняя ошибка координатора',
    'step_attempts_exhausted': 'Исчерпан лимит попыток шага',
    'worker_lost': 'Потеряна аренда шага',
    'llm_result_lost': 'Результат платного вызова потерян — нужна проверка человеком',
    'llm_outcome_unknown': 'Исход платного вызова неизвестен — нужна проверка человеком',
    'cost_call': 'Лимит стоимости вызова',
    'cost_company': 'Дневной лимит стоимости компании',
    'duration_call': 'Лимит длительности вызова',
    'duration_company': 'Дневной лимит длительности компании',
    'cost_limit': 'Лимит стоимости',
    'execution_error': 'Ошибка исполнения',
    'attempts_exhausted': 'Исчерпан лимит попыток',
    'completeness_lost': 'Комплектность утрачена',
    'lease_expired': 'Аренда истекла — возврат в очередь',
    'enqueue_failed': 'Не удалось отправить в очередь',
    'canceled': 'Отменена',
    'manual_review': 'Требуется проверка человеком',
}

_REASON_ALIASES: dict = {}

#: Маски секретов/персональных данных в тексте ошибки.
_MASKS = (
    (re.compile(r'(?i)\b(bearer)\s+[A-Za-z0-9._\-]+'), r'\1 [скрыто]'),
    (
        re.compile(r'(?i)\b(api[_-]?key|access[_-]?token|token|secret|password|authorization)\s*[:=]\s*\S+'),
        r'\1=[скрыто]',
    ),
    (re.compile(r'(?i)\b(sk|pk|rk)-[A-Za-z0-9_\-]{6,}'), '[ключ скрыт]'),
    (
        re.compile(r'[A-Za-z0-9_.+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+'),
        '[почта скрыта]',
    ),
    (re.compile(r'(?<!\d)(?:\+7|8)[\s\-()]*\d{3}[\s\-()]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}(?!\d)'), '[телефон скрыт]'),
)

_WHITESPACE = re.compile(r'\s+')
_CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')

ERROR_PREVIEW_LIMIT = 240


def stop_reason_label(code: str) -> str:
    """Понятная подпись машинного кода причины; неизвестный код — как есть."""
    raw = (code or '').strip()
    if not raw:
        return ''
    if raw in STOP_REASON_LABELS:
        return STOP_REASON_LABELS[raw]
    if raw in _REASON_ALIASES:
        return _REASON_ALIASES[raw]
    return raw[:80]


def failure_reason_label(code: str) -> str:
    """Подпись причины остановки задачи сверки (S-14)."""
    raw = (code or '').strip()
    if not raw:
        return ''
    choices = dict(ReviewTaskFailureReason.choices)
    if raw in choices:
        return choices[raw]
    return stop_reason_label(raw)


def humanize_error(text: str, *, limit: int = ERROR_PREVIEW_LIMIT) -> str:
    """Безопасный для показа фрагмент текста ошибки (без секретов/ПД)."""
    if not text:
        return ''
    value = _CONTROL.sub(' ', str(text))
    value = _WHITESPACE.sub(' ', value).strip()
    for pattern, replacement in _MASKS:
        value = pattern.sub(replacement, value)
    if len(value) > limit:
        value = value[: limit - 1].rstrip() + '…'
    return value


def format_usd(value) -> str:
    """Стоимость в USD с 4 знаками (Decimal/None → без ложного нуля)."""
    if value is None:
        return ''
    try:
        return f'{value:.4f} USD'
    except (TypeError, ValueError):
        return str(value)
