"""Стоимость вызовов LLM: конфигурируемая таблица цен provider/model (S-01).

Требования FR-9/И4/И8/FR-24: ``cost_est`` либо рассчитан из фактического
usage (токенов) и заданных владельцем ставок, либо явно помечен как
«цена неизвестна». Ноль как «факт» при неизвестной цене не пишется —
``cost_est`` остаётся ``NULL``, а ``cost_status='unknown'``.

Таблица цен — ``settings.AI_LLM_PRICE_TABLE`` (можно задать JSON-ом в env
``AI_LLM_PRICE_TABLE``)::

    {
        "gigachat/GigaChat-2-Max": {
            "input_per_1k": "0.50", "output_per_1k": "1.00"
        }
    }

Ключ — ``provider/model`` (регистр и пробелы не важны), ставки — USD за
1000 токенов (колонка ``LLMCallLog.cost_est`` исторически в USD).
Валюта иная, чем USD, отрицательные/нечисловые ставки и отсутствие ключа
означают «цена неизвестна» — тарифы провайдеров в коде не зашиты и не
выдумываются: пустая таблица по умолчанию = «неизвестно».

Модуль чистый (без ORM/сети); Django settings читаются лениво внутри
функции, чтобы модуль импортировался без настроенного Django.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

# Колонка cost_est: Decimal(max_digits=10, decimal_places=4).
COST_QUANT = Decimal('0.0001')
MAX_COST = Decimal('999999.9999')
TOKEN_UNIT = Decimal('1000')
COST_CURRENCY = 'USD'


class CostStatus:
    """Статус стоимости вызова (значения для ``LLMCallLog.cost_status``)."""

    PRICED = 'priced'
    UNKNOWN = 'unknown'
    # Вызов не выполнялся (отказ/стоп до вызова или ошибка без usage) —
    # cost_est=None, это не «ноль как факт».
    NOT_APPLICABLE = 'not_applicable'

    CHOICES = (
        (PRICED, 'Рассчитана по таблице цен'),
        (UNKNOWN, 'Цена неизвестна'),
        (NOT_APPLICABLE, 'Не применимо (вызов не выполнен)'),
    )


@dataclass(frozen=True)
class TokenPrice:
    """Ставки за 1000 токенов (USD)."""

    input_per_1k: Decimal
    output_per_1k: Decimal
    currency: str = COST_CURRENCY


@dataclass(frozen=True)
class CostEstimate:
    """Результат оценки стоимости: число + статус + пояснение."""

    cost_est: Decimal | None
    cost_status: str
    detail: str = ''


def price_key(provider: str, model: str) -> str:
    """Нормализованный ключ таблицы цен: ``provider/model`` (lower)."""
    return (
        f'{(provider or "").strip().lower()}/'
        f'{(model or "").strip().lower()}'
    )


def _price_table() -> dict:
    """Сырая таблица цен из settings (не dict/пусто → пустая)."""
    from django.conf import settings

    table = getattr(settings, 'AI_LLM_PRICE_TABLE', None)
    if not isinstance(table, dict):
        return {}
    return table


def _parse_price(raw) -> TokenPrice | None:
    """Разобрать запись тарифа; некорректная запись = цены нет."""
    if isinstance(raw, TokenPrice):
        return raw if _price_valid(raw) else None
    if not isinstance(raw, dict):
        return None
    try:
        input_per_1k = Decimal(str(raw['input_per_1k']))
        output_per_1k = Decimal(str(raw['output_per_1k']))
    except (KeyError, InvalidOperation, TypeError, ValueError):
        return None
    currency = str(raw.get('currency') or COST_CURRENCY).strip().upper()
    price = TokenPrice(
        input_per_1k=input_per_1k,
        output_per_1k=output_per_1k,
        currency=currency,
    )
    return price if _price_valid(price) else None


def _price_valid(price: TokenPrice) -> bool:
    if price.currency != COST_CURRENCY:
        return False
    values = (price.input_per_1k, price.output_per_1k)
    for value in values:
        if not isinstance(value, Decimal) or not value.is_finite():
            return False
        if value < 0:
            return False
    return True


def resolve_price(provider: str, model: str) -> TokenPrice | None:
    """Тариф ``provider/model`` или ``None`` («цена неизвестна»).

    Точное совпадение нормализованного ключа; никаких догадок по
    семейству модели — иначе стоимость считалась бы по чужому тарифу.
    """
    key = price_key(provider, model)
    if not provider or not model or key == '/':
        return None
    for raw_key, raw_price in _price_table().items():
        if str(raw_key).strip().lower() != key:
            continue
        return _parse_price(raw_price)
    return None


def estimate_call_cost(
    provider: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
) -> CostEstimate:
    """Оценить стоимость вызова по usage и таблице цен.

    - тариф найден и валиден → ``cost_est`` (USD, 4 знака) и
      ``cost_status='priced'``;
    - тарифа нет/он некорректен → ``cost_est=None``, ``'unknown'``.
    """
    price = resolve_price(provider, model)
    if price is None:
        return CostEstimate(
            cost_est=None,
            cost_status=CostStatus.UNKNOWN,
            detail=(
                f'нет тарифа для {provider}/{model} '
                'в AI_LLM_PRICE_TABLE'
            ),
        )
    try:
        prompt_count = max(int(prompt_tokens or 0), 0)
        completion_count = max(int(completion_tokens or 0), 0)
    except (TypeError, ValueError):
        prompt_count, completion_count = 0, 0
    raw_cost = (
        Decimal(prompt_count) / TOKEN_UNIT * price.input_per_1k
        + Decimal(completion_count) / TOKEN_UNIT * price.output_per_1k
    )
    cost = raw_cost.quantize(COST_QUANT, rounding=ROUND_HALF_UP)
    if cost > MAX_COST:
        return CostEstimate(
            cost_est=None,
            cost_status=CostStatus.UNKNOWN,
            detail='расчётная стоимость не вмещается в cost_est',
        )
    return CostEstimate(
        cost_est=cost,
        cost_status=CostStatus.PRICED,
        detail='',
    )
