"""Лимиты стоимости и длительности вызовов LLM (S-02, FR-9/И8).

Лимиты — конфигурация владельца (``settings``/env), не выдуманные бюджеты:

- ``AI_LLM_MAX_CALL_COST_USD`` — потолок стоимости одного вызова (USD);
- ``AI_LLM_MAX_COMPANY_DAILY_COST_USD`` — суточный потолок компании (USD);
- ``AI_LLM_MAX_CALL_DURATION_SECONDS`` — потолок длительности вызова (с);
- ``AI_LLM_MAX_COMPANY_DAILY_DURATION_SECONDS`` — суточный потолок
  длительности компании (с).

Значение ``0``/пусто = лимит НЕ задан (явное поведение по умолчанию: не
блокировать, но стоимость всё равно честно пишется в журнал). Заданный
лимит (>0) обязателен к исполнению. Отрицательное, NaN/Inf или
нечисловое значение — **некорректная конфигурация**, а не «лимит не
задан»: пишется ERROR в лог, а вызов отклоняется до провайдера
(fail-closed, ``stop_reason='invalid_limit'``, сообщение «Некорректный
лимит …»), пока настройку не исправят.

Правила:

- **До вызова** (``pre_call_violation``): если суточный потолок компании
  уже исчерпан — вызов отклоняется; если задан любой лимит стоимости, а
  тариф ``provider/model`` неизвестен — вызов отклоняется (fail-closed:
  нельзя проверить бюджет по неизвестной цене).
- **После вызова** (``post_call_violation``): превышение потолка
  стоимости/длительности вызова или суточного потолка компании —
  результат не отдаётся потребителю (стоп), запись журнала получает
  статус ``stopped``, причину и код причины; следующий вызов той же
  компании отклоняется до ручного разбора/эскалации.
- Подмена модели дешёвой/внешней при превышении не выполняется: вызов
  либо обслуживается штатной конфигурацией в пределах лимита, либо
  останавливается.
- Изоляция арендаторов: суточные суммы считаются строго по
  ``company_id`` журнала; вызовы без компании (системный контур) под
  потолок компании не попадают, но лимиты на вызов к ним применяются.

Модуль читает ``django.conf.settings`` и ORM лениво внутри функций —
чистые проверки (``_pre_call_violation``/``_post_call_violation``) не
ходят в БД и тестируются без базы.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime, time as dt_time, timedelta
from decimal import Decimal, InvalidOperation

from ai_checks.domain import pricing

logger = logging.getLogger(__name__)

# Коды причин останова (пишутся в LLMCallLog.stop_reason).
COST_CALL = 'cost_call'
COST_COMPANY = 'cost_company'
COST_UNKNOWN = 'cost_unknown'
DURATION_CALL = 'duration_call'
DURATION_COMPANY = 'duration_company'
INVALID_LIMIT = 'invalid_limit'

MANUAL_NOTE = 'Требуется ручная доработка/эскалация.'

# Имена настроек — единый источник для settings.py и резолвера.
SETTING_CALL_COST = 'AI_LLM_MAX_CALL_COST_USD'
SETTING_COMPANY_COST = 'AI_LLM_MAX_COMPANY_DAILY_COST_USD'
SETTING_CALL_DURATION = 'AI_LLM_MAX_CALL_DURATION_SECONDS'
SETTING_COMPANY_DURATION = 'AI_LLM_MAX_COMPANY_DAILY_DURATION_SECONDS'


@dataclass(frozen=True)
class LLMLimits:
    """Разрешённые лимиты: ``None`` — лимит не задан.

    ``invalid_settings`` — имена настроек с некорректным значением
    (отрицательное/NaN/Inf/нечисловое). Непустой кортеж означает
    fail-closed: любой вызов отклоняется до провайдера.
    """

    max_call_cost_usd: Decimal | None = None
    max_company_daily_cost_usd: Decimal | None = None
    max_call_duration_seconds: float | None = None
    max_company_daily_duration_seconds: float | None = None
    invalid_settings: tuple[str, ...] = ()

    @property
    def has_invalid(self) -> bool:
        return bool(self.invalid_settings)

    @property
    def has_cost_limit(self) -> bool:
        return (
            self.max_call_cost_usd is not None
            or self.max_company_daily_cost_usd is not None
        )

    @property
    def is_empty(self) -> bool:
        return (
            not self.has_invalid
            and not self.has_cost_limit
            and self.max_call_duration_seconds is None
            and self.max_company_daily_duration_seconds is None
        )


@dataclass(frozen=True)
class LimitViolation:
    """Нарушение лимита: код причины + явное сообщение пользователю."""

    code: str
    message: str


class LLMLimitStop(RuntimeError):
    """Остановка операции лимитом (прерывает ретраи до следующего вызова)."""

    def __init__(self, violation: LimitViolation, *, run=None) -> None:
        super().__init__(violation.message)
        self.violation = violation
        # Уже записанная строка журнала попытки (если вызывающий её создал),
        # чтобы не плодить вторую запись на ту же попытку.
        self.run = run


# --- разбор настроек (чистый, без БД) --------------------------------------


class _InvalidLimit:
    """Маркер некорректного значения настройки лимита."""

    __slots__ = ()


_INVALID = _InvalidLimit()


def _is_unset(value) -> bool:
    """``None`` или пустая/пробельная строка — лимит не задан."""
    if value is None:
        return True
    return isinstance(value, str) and not value.strip()


def _positive_decimal(value, name: str) -> Decimal | None | _InvalidLimit:
    if _is_unset(value):
        return None
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, TypeError, ValueError):
        logger.error(
            '%s=%r — некорректный лимит (не число); вызов будет отклонён '
            '(fail-closed)', name, value,
        )
        return _INVALID
    if not number.is_finite():
        logger.error(
            '%s=%r — некорректный лимит (NaN/Inf); вызов будет отклонён '
            '(fail-closed)', name, value,
        )
        return _INVALID
    if number == 0:
        return None
    if number < 0:
        logger.error(
            '%s=%r — некорректный лимит (отрицательное значение); вызов '
            'будет отклонён (fail-closed)', name, value,
        )
        return _INVALID
    return number


def _positive_float(value, name: str) -> float | None | _InvalidLimit:
    if _is_unset(value):
        return None
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        logger.error(
            '%s=%r — некорректный лимит (не число); вызов будет отклонён '
            '(fail-closed)', name, value,
        )
        return _INVALID
    if not math.isfinite(number):
        logger.error(
            '%s=%r — некорректный лимит (NaN/Inf); вызов будет отклонён '
            '(fail-closed)', name, value,
        )
        return _INVALID
    if number == 0:
        return None
    if number < 0:
        logger.error(
            '%s=%r — некорректный лимит (отрицательное значение); вызов '
            'будет отклонён (fail-closed)', name, value,
        )
        return _INVALID
    return number


def resolve_limits(values: dict | None = None) -> LLMLimits:
    """Собрать ``LLMLimits`` из словаря/настроек.

    ``values`` — уже прочитанные значения (тесты/чистые проверки); ``None``
    — читать ``django.conf.settings``. ``0``/пусто → лимит не задан
    (``None``); отрицательное/NaN/Inf/нечисловое → настройка попадает в
    ``invalid_settings`` (исключение не поднимается: Django check/settings
    не должны падать на старте, отказ происходит при вызове).
    """
    if values is None:
        from django.conf import settings

        values = {
            'call_cost': getattr(settings, SETTING_CALL_COST, None),
            'company_cost': getattr(settings, SETTING_COMPANY_COST, None),
            'call_duration': getattr(settings, SETTING_CALL_DURATION, None),
            'company_duration': getattr(
                settings, SETTING_COMPANY_DURATION, None,
            ),
        }
    parsed = {
        SETTING_CALL_COST: _positive_decimal(
            values.get('call_cost'), SETTING_CALL_COST,
        ),
        SETTING_COMPANY_COST: _positive_decimal(
            values.get('company_cost'), SETTING_COMPANY_COST,
        ),
        SETTING_CALL_DURATION: _positive_float(
            values.get('call_duration'), SETTING_CALL_DURATION,
        ),
        SETTING_COMPANY_DURATION: _positive_float(
            values.get('company_duration'), SETTING_COMPANY_DURATION,
        ),
    }
    invalid = tuple(
        name for name, value in parsed.items()
        if isinstance(value, _InvalidLimit)
    )
    return LLMLimits(
        max_call_cost_usd=(
            None if isinstance(parsed[SETTING_CALL_COST], _InvalidLimit)
            else parsed[SETTING_CALL_COST]
        ),
        max_company_daily_cost_usd=(
            None if isinstance(parsed[SETTING_COMPANY_COST], _InvalidLimit)
            else parsed[SETTING_COMPANY_COST]
        ),
        max_call_duration_seconds=(
            None if isinstance(parsed[SETTING_CALL_DURATION], _InvalidLimit)
            else parsed[SETTING_CALL_DURATION]
        ),
        max_company_daily_duration_seconds=(
            None if isinstance(parsed[SETTING_COMPANY_DURATION], _InvalidLimit)
            else parsed[SETTING_COMPANY_DURATION]
        ),
        invalid_settings=invalid,
    )


def get_llm_limits() -> LLMLimits:
    """Действующие лимиты из настроек (единая точка чтения)."""
    return resolve_limits()


# --- суточные суммы компании (ORM, ленивый импорт) -------------------------


def _local_day_bounds():
    """Границы текущих календарных суток в зоне проекта (aware datetime)."""
    from django.utils import timezone

    today = timezone.localdate()
    start = timezone.make_aware(
        datetime.combine(today, dt_time.min),
        timezone.get_current_timezone(),
    )
    return start, start + timedelta(days=1)


def _company_daily_calls(company_id):
    from ai_checks.domain.models import LLMCallLog

    start, end = _local_day_bounds()
    return LLMCallLog.objects.filter(
        company_id=company_id,
        created_at__gte=start,
        created_at__lt=end,
    )


def company_daily_cost(company_id) -> Decimal:
    """Стоимость вызовов компании за текущие сутки (только priced)."""
    from django.db.models import Sum

    if company_id is None:
        return Decimal('0')
    total = _company_daily_calls(company_id).filter(
        cost_status=pricing.CostStatus.PRICED,
        cost_est__isnull=False,
    ).aggregate(total=Sum('cost_est'))['total']
    return total if isinstance(total, Decimal) else Decimal(str(total or 0))


def company_daily_duration_ms(company_id) -> int:
    """Суммарная длительность вызовов компании за сутки, мс."""
    from django.db.models import Sum

    if company_id is None:
        return 0
    total = _company_daily_calls(company_id).filter(
        latency_ms__isnull=False,
    ).aggregate(total=Sum('latency_ms'))['total']
    return int(total or 0)


# --- чистые проверки -------------------------------------------------------


def _fmt_decimal(value: Decimal) -> str:
    text = format(value.normalize(), 'f')
    return text


def _fmt_seconds(ms: int) -> str:
    return f'{ms / 1000:.1f}'.rstrip('0').rstrip('.')


def _invalid_limit_violation(limits: LLMLimits) -> LimitViolation:
    names = ', '.join(limits.invalid_settings)
    return LimitViolation(
        code=INVALID_LIMIT,
        message=(
            f'Некорректный лимит в настройках: {names} — ожидается '
            'положительное число (0/пусто = лимит не задан). '
            'Вызов отклонён (fail-closed). ' + MANUAL_NOTE
        ),
    )


def _pre_call_violation(
    limits: LLMLimits,
    *,
    provider: str,
    model: str,
    company_id=None,
    company_cost: Decimal | None = None,
    company_duration_ms: int | None = None,
) -> LimitViolation | None:
    """Проверка до вызова (чистая; суммы передаются аргументами)."""
    if limits.has_invalid:
        return _invalid_limit_violation(limits)
    if limits.is_empty:
        return None
    if (
        limits.max_company_daily_cost_usd is not None
        and company_id is not None
        and company_cost is not None
        and company_cost >= limits.max_company_daily_cost_usd
    ):
        return LimitViolation(
            code=COST_COMPANY,
            message=(
                'Суточный лимит стоимости компании исчерпан: '
                f'{_fmt_decimal(company_cost)} USD >= '
                f'{_fmt_decimal(limits.max_company_daily_cost_usd)} USD. '
                + MANUAL_NOTE
            ),
        )
    if (
        limits.max_company_daily_duration_seconds is not None
        and company_duration_ms is not None
        and company_duration_ms
        >= limits.max_company_daily_duration_seconds * 1000
    ):
        return LimitViolation(
            code=DURATION_COMPANY,
            message=(
                'Суточный лимит длительности компании исчерпан: '
                f'{_fmt_seconds(company_duration_ms)} с >= '
                f'{limits.max_company_daily_duration_seconds:g} с. '
                + MANUAL_NOTE
            ),
        )
    if limits.has_cost_limit and pricing.resolve_price(provider, model) is None:
        return LimitViolation(
            code=COST_UNKNOWN,
            message=(
                'Задан лимит стоимости, но тариф '
                f'{provider}/{model} неизвестен (нет в AI_LLM_PRICE_TABLE) — '
                'вызов отклонён (fail-closed). ' + MANUAL_NOTE
            ),
        )
    return None


def _post_call_violation(
    limits: LLMLimits,
    *,
    elapsed_ms: int,
    cost_est,
    cost_status: str,
    provider: str,
    model: str,
    company_id=None,
    company_cost: Decimal | None = None,
    company_duration_ms: int | None = None,
) -> LimitViolation | None:
    """Проверка после вызова (чистая; суммы передаются аргументами)."""
    if limits.has_invalid:
        return _invalid_limit_violation(limits)
    if limits.is_empty:
        return None
    if (
        limits.max_call_duration_seconds is not None
        and elapsed_ms > limits.max_call_duration_seconds * 1000
    ):
        return LimitViolation(
            code=DURATION_CALL,
            message=(
                'Превышен лимит длительности вызова: '
                f'{_fmt_seconds(elapsed_ms)} с > '
                f'{limits.max_call_duration_seconds:g} с. ' + MANUAL_NOTE
            ),
        )
    if limits.has_cost_limit and cost_status != pricing.CostStatus.PRICED:
        return LimitViolation(
            code=COST_UNKNOWN,
            message=(
                'Задан лимит стоимости, но тариф '
                f'{provider}/{model} неизвестен (нет в AI_LLM_PRICE_TABLE) — '
                'результат остановлен (fail-closed). ' + MANUAL_NOTE
            ),
        )
    if (
        limits.max_call_cost_usd is not None
        and cost_est is not None
        and cost_est > limits.max_call_cost_usd
    ):
        return LimitViolation(
            code=COST_CALL,
            message=(
                'Превышен лимит стоимости вызова: '
                f'{_fmt_decimal(cost_est)} USD > '
                f'{_fmt_decimal(limits.max_call_cost_usd)} USD. '
                + MANUAL_NOTE
            ),
        )
    if (
        limits.max_company_daily_cost_usd is not None
        and company_id is not None
        and company_cost is not None
        and company_cost > limits.max_company_daily_cost_usd
    ):
        return LimitViolation(
            code=COST_COMPANY,
            message=(
                'Превышен суточный лимит стоимости компании: '
                f'{_fmt_decimal(company_cost)} USD > '
                f'{_fmt_decimal(limits.max_company_daily_cost_usd)} USD. '
                + MANUAL_NOTE
            ),
        )
    if (
        limits.max_company_daily_duration_seconds is not None
        and company_duration_ms is not None
        and company_duration_ms
        > limits.max_company_daily_duration_seconds * 1000
    ):
        return LimitViolation(
            code=DURATION_COMPANY,
            message=(
                'Превышен суточный лимит длительности компании: '
                f'{_fmt_seconds(company_duration_ms)} с > '
                f'{limits.max_company_daily_duration_seconds:g} с. '
                + MANUAL_NOTE
            ),
        )
    return None


# --- проверки с чтением сумм из журнала ------------------------------------


def pre_call_violation(*, provider: str, model: str, company_id=None):
    """Проверить лимиты до внешнего вызова; ``None`` — можно вызывать."""
    limits = get_llm_limits()
    if limits.has_invalid:
        return _invalid_limit_violation(limits)
    if limits.is_empty:
        return None
    company_cost = None
    company_duration_ms = None
    if company_id is not None:
        if limits.max_company_daily_cost_usd is not None:
            company_cost = company_daily_cost(company_id)
        if limits.max_company_daily_duration_seconds is not None:
            company_duration_ms = company_daily_duration_ms(company_id)
    return _pre_call_violation(
        limits,
        provider=provider,
        model=model,
        company_id=company_id,
        company_cost=company_cost,
        company_duration_ms=company_duration_ms,
    )


def post_call_violation(
    log,
    *,
    elapsed_ms: int,
    provider: str,
    model: str,
    company_id=None,
):
    """Проверить лимиты после вызова с учётом только что записанного лога."""
    limits = get_llm_limits()
    if limits.has_invalid:
        return _invalid_limit_violation(limits)
    if limits.is_empty:
        return None
    company_cost = None
    company_duration_ms = None
    if company_id is not None:
        if limits.max_company_daily_cost_usd is not None:
            company_cost = company_daily_cost(company_id)
        if limits.max_company_daily_duration_seconds is not None:
            company_duration_ms = company_daily_duration_ms(company_id)
    return _post_call_violation(
        limits,
        elapsed_ms=int(elapsed_ms or 0),
        cost_est=log.cost_est,
        cost_status=log.cost_status,
        provider=provider,
        model=model,
        company_id=company_id,
        company_cost=company_cost,
        company_duration_ms=company_duration_ms,
    )


def retry_violation(
    *,
    provider: str,
    model: str,
    company_id=None,
    elapsed_ms: int = 0,
) -> LimitViolation | None:
    """Проверка перед повторной попыткой вызова (ретраи классификации).

    Возвращает нарушение, если уже превышен лимит длительности вызова или
    исчерпан суточный потолок компании/неизвестна цена при лимите
    стоимости — повторный вызов не выполняется.
    """
    limits = get_llm_limits()
    if limits.has_invalid:
        return _invalid_limit_violation(limits)
    if limits.is_empty:
        return None
    if (
        limits.max_call_duration_seconds is not None
        and int(elapsed_ms or 0) > limits.max_call_duration_seconds * 1000
    ):
        return LimitViolation(
            code=DURATION_CALL,
            message=(
                'Превышен лимит длительности вызова: '
                f'{_fmt_seconds(int(elapsed_ms))} с > '
                f'{limits.max_call_duration_seconds:g} с. ' + MANUAL_NOTE
            ),
        )
    return pre_call_violation(
        provider=provider, model=model, company_id=company_id,
    )
