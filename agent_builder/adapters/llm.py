"""LLM-адаптер рантайма конструктора ИИ-агентов (шаг 4.4, design.md §7).

Адаптер (не домен): ``agent_builder`` → ``ai_checks``. Вызывает существующую
фабрику ``get_llm_provider(model=..., company=...)``, преобразует
``LLMResponse`` в :class:`LLMCallResult` и пишет метаданные вызова в
``LLMCallLog`` через единую точку журнала
:func:`ai_checks.domain.llm_journal.record_call`
(``purpose=LLMCallLog.Purpose.AGENT_BUILDER``).

Приватность: тексты сообщений и ответа модели НЕ сохраняются — в журнале
только провайдер/модель/токены/латентность/статус и оценка стоимости
(``record_call`` считает ``cost_est``/``cost_status`` по
``AI_LLM_PRICE_TABLE``). Текст ошибки усечён до 300 символов и маскирован
(``agent_builder.domain.masking.mask_secrets``), тела промптов и ответа модели
в журнал не пишутся.

Ошибки (рантайм волны 5 переводит запуск в ``failed`` с кодом):
- :class:`AIConfigError` (``code='ai_config_error'``) — сломанная конфигурация
  ИИ компании/системы: ``AIProviderConfigError``, ``AISecretKeyError``,
  ``UnsafeURL`` (из резолвера, фабрики или провайдера). В журнал пишется
  запись ``status='error'`` (провайдер ``unknown``, если фабрика не дала
  провайдера; иначе — имя провайдера).
- :class:`LLMProviderError` (``code='llm_error'``) — прочий сбой провайдера
  (сеть, HTTP, неожиданный ответ). Запись ``status='error'``.

Модель LLM-узла графа **игнорируется**: и фабрика, и провайдер получают
единый выбор компании/системы (``resolve_llm_config(company).model``).
Аргумент ``model`` остаётся в сигнатуре ``call_llm`` для совместимости и
используется только для диагностики, если провайдер не сообщил модель.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable

from ai_checks.adapters.llm_http import get_llm_provider
from ai_checks.domain.ai_settings import AIProviderConfigError
from ai_checks.domain.crypto import AISecretKeyError
from ai_checks.domain.llm_journal import record_call
from ai_checks.domain.models import LLMCallLog
from ai_checks.domain.url_rules import UnsafeURL

from agent_builder.domain.masking import mask_secrets

__all__ = [
    'ERROR_AI_CONFIG',
    'ERROR_LLM',
    'LLMCallResult',
    'LLMAdapterError',
    'AIConfigError',
    'LLMProviderError',
    'call_llm',
]

ERROR_AI_CONFIG = 'ai_config_error'
ERROR_LLM = 'llm_error'

#: Исключения конфигурации ИИ (fail-closed) — код ``ai_config_error``.
CONFIG_ERRORS = (AIProviderConfigError, AISecretKeyError, UnsafeURL)

#: Длина текста ошибки провайдера в журнале (без текстов промптов/ответов).
MAX_ERROR_LENGTH = 300


@dataclass(frozen=True)
class LLMCallResult:
    """Результат шага LLM: текст ответа и метаданные вызова.

    ``text`` живёт только в памяти рантайма и в трассу/журнал не пишется.
    ``cost_estimate``/``cost_status`` — из записи ``LLMCallLog`` (``None`` и
    ``'unknown'``, если цена модели неизвестна).
    """

    text: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: int | None = None
    cost_estimate: Decimal | None = None
    cost_status: str = 'unknown'


class LLMAdapterError(RuntimeError):
    """Ошибка вызова LLM с машинным кодом (``ai_config_error``/``llm_error``)."""

    code = ERROR_LLM

    def __init__(
        self,
        message: str,
        *,
        provider: str = 'unknown',
        model: str = '',
        latency_ms: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.provider = provider
        self.model = model
        self.latency_ms = latency_ms


class AIConfigError(LLMAdapterError):
    """Сломанная конфигурация ИИ компании/системы (код ``ai_config_error``)."""

    code = ERROR_AI_CONFIG


class LLMProviderError(LLMAdapterError):
    """Прочий сбой провайдера LLM (код ``llm_error``)."""

    code = ERROR_LLM


def _safe_error(exc: BaseException) -> str:
    """Безопасный текст ошибки: класс + маскированное сообщение (без секретов)."""
    raw = f'{type(exc).__name__}: {exc}'
    return mask_secrets(raw, max_length=MAX_ERROR_LENGTH)


def _record(
    *,
    provider: str,
    model: str,
    company_id,
    user,
    correlation_id: str,
    status: str,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    latency_ms: int | None = None,
    error_message: str = '',
):
    """Записать метаданные вызова в ``LLMCallLog`` через ``record_call``."""
    return record_call(
        purpose=LLMCallLog.Purpose.AGENT_BUILDER,
        provider=provider or 'unknown',
        model=model or 'unknown',
        user=user,
        company_id=company_id,
        correlation_id=correlation_id,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        latency_ms=latency_ms,
        status=status,
        error_message=error_message,
    )


def _provider_name(provider: Any) -> str:
    name = getattr(provider, 'name', None)
    if isinstance(name, str) and name.strip():
        return name.strip()
    return type(provider).__name__.lower()


def _int_tokens(value: Any) -> int:
    try:
        return max(int(value or 0), 0)
    except (TypeError, ValueError):
        return 0


def call_llm(
    messages: list[dict],
    *,
    company=None,
    model: str | None = None,
    json_mode: bool = False,
    user=None,
    correlation_id: str = '',
    provider: Any = None,
    provider_factory: Callable[..., Any] | None = None,
) -> LLMCallResult:
    """Вызвать LLM для шага рантайма и записать ``LLMCallLog`` без текстов.

    ``provider`` — внедрение зависимости (тесты/fake); иначе берётся
    ``provider_factory`` (по умолчанию ``get_llm_provider``) с аргументами
    ``model=<нормализованная модель или None>`` и ``company=<компания>``.
    """
    requested_model = (model or '').strip() or None
    company_id = getattr(company, 'pk', None) if company is not None else None
    factory = provider_factory or get_llm_provider

    if provider is None:
        try:
            provider = factory(model=requested_model, company=company)
        except CONFIG_ERRORS as exc:
            message = _safe_error(exc)
            _record(
                provider='unknown',
                model=requested_model or 'unknown',
                company_id=company_id,
                user=user,
                correlation_id=correlation_id,
                status=LLMCallLog.Status.ERROR,
                error_message=message,
            )
            raise AIConfigError(
                message, model=requested_model or '',
            ) from exc
        except Exception as exc:  # noqa: BLE001 — ошибка фабрики → llm_error
            message = _safe_error(exc)
            _record(
                provider='unknown',
                model=requested_model or 'unknown',
                company_id=company_id,
                user=user,
                correlation_id=correlation_id,
                status=LLMCallLog.Status.ERROR,
                error_message=message,
            )
            raise LLMProviderError(
                message, model=requested_model or '',
            ) from exc

    provider_name = _provider_name(provider)
    default_model = (
        getattr(provider, 'model', None)
        or requested_model
        or 'unknown'
    )
    try:
        response = provider.complete(
            messages, model=None, json_mode=bool(json_mode),
        )
    except CONFIG_ERRORS as exc:
        message = _safe_error(exc)
        _record(
            provider=provider_name,
            model=default_model,
            company_id=company_id,
            user=user,
            correlation_id=correlation_id,
            status=LLMCallLog.Status.ERROR,
            error_message=message,
        )
        raise AIConfigError(
            message, provider=provider_name, model=requested_model or '',
        ) from exc
    except Exception as exc:  # noqa: BLE001 — любой сбой провайдера → llm_error
        message = _safe_error(exc)
        _record(
            provider=provider_name,
            model=default_model,
            company_id=company_id,
            user=user,
            correlation_id=correlation_id,
            status=LLMCallLog.Status.ERROR,
            error_message=message,
        )
        raise LLMProviderError(
            message, provider=provider_name, model=requested_model or '',
        ) from exc

    try:
        text = response.text if isinstance(response.text, str) else ''
        response_model = (
            getattr(response, 'model', '')
            or getattr(provider, 'model', '')
            or requested_model
            or 'unknown'
        )
        prompt_tokens = _int_tokens(getattr(response, 'prompt_tokens', 0))
        completion_tokens = _int_tokens(
            getattr(response, 'completion_tokens', 0),
        )
        latency_ms = getattr(response, 'latency_ms', None)
        if latency_ms is not None:
            latency_ms = max(int(latency_ms), 0)
    except (AttributeError, TypeError, ValueError) as exc:
        message = _safe_error(exc)
        _record(
            provider=provider_name,
            model=default_model,
            company_id=company_id,
            user=user,
            correlation_id=correlation_id,
            status=LLMCallLog.Status.ERROR,
            error_message=message,
        )
        raise LLMProviderError(
            message, provider=provider_name, model=requested_model or '',
        ) from exc

    log = _record(
        provider=provider_name,
        model=response_model,
        company_id=company_id,
        user=user,
        correlation_id=correlation_id,
        status=LLMCallLog.Status.OK,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        latency_ms=latency_ms,
    )
    return LLMCallResult(
        text=text,
        model=response_model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        latency_ms=latency_ms,
        cost_estimate=log.cost_est,
        cost_status=log.cost_status,
    )
