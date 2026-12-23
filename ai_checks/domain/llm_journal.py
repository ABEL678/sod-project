"""Единая точка журнала вызовов LLM (S-01/S-02): LLMCallLog.

Все внешние вызовы LLM СОД (RAG-ответ, отчёт ГИПу, классификация почты)
пишут журнал через этот модуль:

- ``record_call`` — запись вызова: провайдер/модель, назначение, токены,
  latency, ``prompt_version``, ``correlation_id`` (один на операцию),
  компания (для потолка компании) и стоимость: ``cost_est`` числом, если
  тариф известен из ``AI_LLM_PRICE_TABLE`` (``cost_status='priced'``),
  либо явное «цена неизвестна» (``cost_est=None``, ``'unknown'``).
- ``guard_call`` — проверка лимитов ДО вызова (S-02): при нарушении
  пишет запись статуса ``stopped`` с кодом причины и сообщением «требуется
  ручная доработка/эскалация», сам вызов не выполняется.
- ``apply_post_call_limits`` — проверка лимитов ПОСЛЕ вызова: превышение
  помечает запись как ``stopped`` (результат потребителю не отдаётся,
  следующий вызов компании не выполняется).

Протокол/поля существующего LLMCallLog не ломаются: новые поля
(``correlation_id``, ``company``, ``cost_status``, ``stop_reason``) имеют
безопасные значения по умолчанию. Тексты промптов/ответов, тела писем в
журнал не попадают — только метаданные.
"""

from __future__ import annotations

import logging
import time
import uuid

from ai_checks.domain import llm_limits, pricing

logger = logging.getLogger(__name__)

__all__ = [
    'apply_post_call_limits',
    'complete_and_log',
    'complete_routed',
    'guard_call',
    'new_correlation_id',
    'record_call',
]


def new_correlation_id() -> str:
    """Новый идентификатор операции (RAG-ответ/отчёт/письмо/прогон).

    Один вызов операции = один ``correlation_id`` (в т.ч. для ретраев
    классификации письма); будущая привязка к ``ReviewTask`` пойдёт по
    этому же полю/FK.
    """
    return str(uuid.uuid4())


def record_call(
    *,
    purpose: str,
    provider: str,
    model: str,
    prompt_version: str = '',
    user=None,
    company_id=None,
    correlation_id: str = '',
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    latency_ms: int | None = None,
    status: str | None = None,
    error_message: str = '',
    stop_reason: str = '',
):
    """Записать вызов в ``LLMCallLog`` и вернуть созданную запись.

    Для ``status='ok'`` стоимость считается из usage и таблицы цен
    (``priced``/``unknown``). Для иного статуса (ошибка, отказ/стоп до
    вызова) вызов не дал тарифицируемого результата: ``cost_est=None``,
    ``cost_status='not_applicable'`` — это не «ноль как факт». Стоп после
    состоявшегося вызова проставляется ``apply_post_call_limits`` — там
    стоимость вызова сохраняется как факт.
    """
    from ai_checks.domain.models import LLMCallLog

    status = status or LLMCallLog.Status.OK
    if status == LLMCallLog.Status.OK:
        estimate = pricing.estimate_call_cost(
            provider, model, prompt_tokens, completion_tokens,
        )
        cost_est = estimate.cost_est
        cost_status = estimate.cost_status
    else:
        cost_est = None
        cost_status = pricing.CostStatus.NOT_APPLICABLE
    return LLMCallLog.objects.create(
        provider=provider or 'unknown',
        model=model or 'unknown',
        purpose=purpose,
        prompt_tokens=max(int(prompt_tokens or 0), 0),
        completion_tokens=max(int(completion_tokens or 0), 0),
        cost_est=cost_est,
        cost_status=cost_status,
        latency_ms=latency_ms,
        status=status,
        error_message=error_message or '',
        stop_reason=stop_reason or '',
        prompt_version=prompt_version or '',
        user=user,
        company_id=company_id,
        correlation_id=correlation_id or new_correlation_id(),
    )


def guard_call(
    *,
    purpose: str,
    provider: str,
    model: str,
    prompt_version: str = '',
    user=None,
    company_id=None,
    correlation_id: str = '',
):
    """Проверить лимиты перед вызовом.

    Возвращает ``(log, violation)``: если нарушений нет — ``(None, None)``;
    если есть — запись журнала статуса ``stopped`` и ``LimitViolation``.
    """
    from ai_checks.domain.models import LLMCallLog

    violation = llm_limits.pre_call_violation(
        provider=provider, model=model, company_id=company_id,
    )
    if violation is None:
        return None, None
    log = record_call(
        purpose=purpose,
        provider=provider,
        model=model,
        prompt_version=prompt_version,
        user=user,
        company_id=company_id,
        correlation_id=correlation_id,
        status=LLMCallLog.Status.STOPPED,
        error_message=violation.message,
        stop_reason=violation.code,
    )
    return log, violation


def apply_post_call_limits(
    log,
    *,
    elapsed_ms: int,
    provider: str,
    model: str,
    company_id=None,
):
    """Проверить лимиты после успешного вызова; вернуть нарушение или None.

    При нарушении запись журнала переводится в ``stopped`` с кодом причины
    и сообщением; стоимость/токены/латентность при этом сохраняются как
    факт состоявшегося вызова.
    """
    from ai_checks.domain.models import LLMCallLog

    violation = llm_limits.post_call_violation(
        log,
        elapsed_ms=elapsed_ms,
        provider=provider,
        model=model,
        company_id=company_id,
    )
    if violation is None:
        return None
    log.status = LLMCallLog.Status.STOPPED
    log.stop_reason = violation.code
    log.error_message = violation.message
    log.save(update_fields=['status', 'stop_reason', 'error_message'])
    return violation


def complete_and_log(
    provider,
    messages: list[dict],
    *,
    purpose: str,
    prompt_version: str,
    model_arg: str | None = None,
    user=None,
    company_id=None,
    correlation_id: str = '',
):
    """Единый конвейер вызова LLM: guard → complete → журнал → лимиты.

    Возвращает кортеж ``(log, response, violation, error)``:

    - ``violation`` не ``None`` — вызов отклонён/остановлен лимитом
      (``response`` = ``None``, результат потребителю не отдаётся);
    - ``error`` не ``None`` — провайдер упал, записан ``status='error'``;
    - иначе — ``response`` и запись журнала ``status='ok'`` (либо
      ``'stopped'``, если сработал лимит после вызова).

    Один ``correlation_id`` — на всю операцию (вызов/ретраи/записи).
    """
    from ai_checks.domain.models import LLMCallLog

    provider_name = getattr(provider, 'name', 'unknown')
    requested_model = (
        getattr(provider, 'model', '') or model_arg or 'unknown'
    )
    correlation_id = correlation_id or new_correlation_id()
    log, violation = guard_call(
        purpose=purpose,
        provider=provider_name,
        model=requested_model,
        prompt_version=prompt_version,
        user=user,
        company_id=company_id,
        correlation_id=correlation_id,
    )
    if violation is not None:
        return log, None, violation, None

    started = time.monotonic()
    try:
        response = provider.complete(messages, model=model_arg)
    except Exception as exc:  # noqa: BLE001 — решение о статусе ниже
        logger.exception('Вызов LLM (%s) упал: %s', purpose, exc)
        log = record_call(
            purpose=purpose,
            provider=provider_name,
            model=requested_model,
            prompt_version=prompt_version,
            user=user,
            company_id=company_id,
            correlation_id=correlation_id,
            status=LLMCallLog.Status.ERROR,
            error_message=str(exc)[:1000],
        )
        return log, None, None, exc

    elapsed_ms = max(
        int((time.monotonic() - started) * 1000),
        int(getattr(response, 'latency_ms', None) or 0),
    )
    log = record_call(
        purpose=purpose,
        provider=provider_name,
        model=response.model or 'unknown',
        prompt_version=prompt_version,
        user=user,
        company_id=company_id,
        correlation_id=correlation_id,
        prompt_tokens=response.prompt_tokens,
        completion_tokens=response.completion_tokens,
        latency_ms=response.latency_ms,
        status=LLMCallLog.Status.OK,
    )
    violation = apply_post_call_limits(
        log,
        elapsed_ms=elapsed_ms,
        provider=provider_name,
        model=log.model,
        company_id=company_id,
    )
    return log, response, violation, None


def complete_routed(
    provider_factory,
    messages: list[dict],
    *,
    route=None,
    provider=None,
    purpose: str,
    prompt_version: str,
    model_arg: str | None = None,
    user=None,
    company_id=None,
    company=None,
    correlation_id: str = '',
):
    """S-33: routed-вызов для путей вне института (RAG/отчёты/почта).

    Два режима (``complete_and_log`` остаётся единственным исполнителем):

    - production: ``route`` — решение ``route_for_plain_call`` (``RouteDecision``:
      ``model``/``provider``); отказ маршрута (``RouteDenied``) поднимается
      вызывающим ДО вызова провайдера. Фабрика провайдера получает выбранную
      модель (``company`` — аргумент фабрики, по умолчанию ``company_id``);
      далее — guard лимитов S-02 → complete → LLMCallLog → пост-лимиты.
    - DI-шов (тесты/команды): ``route=None`` и явно переданный ``provider`` —
      адаптер выбран вызывающим кодом, маршрутизация не применяется; журнал и
      лимиты те же. ``route`` и ``provider`` взаимоисключающие; без обоих —
      ``ValueError`` (тихого выбора провайдера нет).
    """
    if route is None:
        if provider is None:
            raise ValueError(
                'complete_routed: нужен route (маршрут S-33) или явный provider (DI).'
            )
        return complete_and_log(
            provider,
            messages,
            purpose=purpose,
            prompt_version=prompt_version,
            model_arg=model_arg,
            user=user,
            company_id=company_id,
            correlation_id=correlation_id,
        )
    if provider is not None:
        raise ValueError(
            'complete_routed: route и явный provider взаимоисключающие.'
        )
    provider = provider_factory(
        model=route.model,
        company=company_id if company is None else company,
    )
    return complete_and_log(
        provider,
        messages,
        purpose=purpose,
        prompt_version=prompt_version,
        model_arg=route.model,
        user=user,
        company_id=company_id,
        correlation_id=correlation_id,
    )
