"""Адаптер локальной LLM-сортировки писем (P-5, Спека P5).

Решение владельца: **классификация почты — только локальная модель**
(данные не покидают контур, ПП № 614). Поэтому для P-5 отдельная
фабрика, а не ``ai_checks.adapters.llm_http.get_llm_provider`` (там
GigaChat — облачный контур, он для черновиков ответов, не для
сортировки).

Транспорт — OpenAI-совместимый API (vLLM или аналог, ТЗ 7.4):
``POST {base_url}/chat/completions``, температура 0 (P-5g: настройка
``MAIL_CLASSIFY_LLM_TEMPERATURE``, по умолчанию 0 — воспроизводимость
прогонов), JSON-ответ (``response_format=json_object``). Адрес, модель,
ключ и таймаут — ``settings.MAIL_CLASSIFY_LLM_*`` (окружение); без адреса
фабрика возвращает ``None`` — очередь копится, письма остаются в ``new``
(критерий P5), внешняя модель не вызывается.

Контракт провайдера — ``ai_checks.ports.llm.LLMProvider``
(``complete(messages, model=None, json_mode=False) -> LLMResponse``).
"""

from __future__ import annotations

import time

import httpx
from django.conf import settings

from ai_checks.ports.llm import LLMResponse

# P-5h: одна повторная попытка при ReadTimeout/сбое связи. Пауза 2.5 с —
# «короткая» по требованию; вторая неудача — RuntimeError (письмо
# пропускается, подсказка не пишется, В12 не ослабляется).
MAIL_CLASSIFY_RETRY_ATTEMPTS = 2
MAIL_CLASSIFY_RETRY_DELAY = 2.5

# Ошибки транспорта, при которых имеет смысл ровно один повтор.
RETRYABLE_LLM_ERRORS = (httpx.TimeoutException, httpx.TransportError)

#: S-33: имя провайдера локального контура в реестре маршрутизации.
MAIL_CLASSIFY_PROVIDER = 'local-vllm'
MAIL_CLASSIFY_DEFAULT_MODEL = 'qwen2.5-7b-instruct'


def route_mail_classify(*, company_id=None):
    """S-33: маршрут локальной классификации письма (РФ-only, local-контур).

    Провайдер фиксирован ``local-vllm``: данные писем не покидают контур
    (ПП № 614), модель — ``MAIL_CLASSIFY_LLM_MODEL``. Возвращает
    ``(RouteDecision | None, dict | None)``: решение либо отказ
    ``{'code','message','reasons'}`` (``RouteDenied`` не поднимается наружу:
    письмо остаётся человеку, журнал LLMCallLog не пишется).
    """
    model = str(
        getattr(settings, 'MAIL_CLASSIFY_LLM_MODEL', '') or MAIL_CLASSIFY_DEFAULT_MODEL
    ).strip()
    from institute.domain.llm_routing import RouteDenied
    from institute.domain.services.llm_routing_gate import route_for_plain_call

    try:
        decision = route_for_plain_call(
            purpose='mail_classification',
            primary_model=model,
            fallback_model='',
            company_id=company_id,
            provider=MAIL_CLASSIFY_PROVIDER,
        )
    except RouteDenied as exc:
        return None, {
            'code': exc.code, 'message': exc.message,
            'reasons': list(exc.reasons),
        }
    return decision, None


class MailClassifyLLMError(RuntimeError):
    """Сбой локальной модели с признаком «можно повторить»."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


def is_retryable_llm_error(exc: Exception) -> bool:
    """ReadTimeout/сбой связи (в т.ч. обёрнутый адаптером) — можно повторить."""
    return bool(
        isinstance(exc, RETRYABLE_LLM_ERRORS)
        or getattr(exc, 'retryable', False)
    )


def complete_with_retry(
    provider,
    messages: list[dict],
    *,
    json_mode: bool = True,
    on_attempt_error=None,
):
    """Вызов провайдера с одной повторной попыткой при сбое связи.

    ``on_attempt_error(attempt, exc, latency_ms)`` вызывается перед паузой
    и повтором — домен пишет отдельную запись журнала LLMCallLog, чтобы
    попытки различались. Вторая неудача поднимает RuntimeError.
    """
    last_error: Exception | None = None
    for attempt in range(1, MAIL_CLASSIFY_RETRY_ATTEMPTS + 1):
        started = time.monotonic()
        try:
            return provider.complete(messages, json_mode=json_mode)
        except Exception as exc:  # noqa: BLE001 — решение ниже по типу
            latency_ms = int((time.monotonic() - started) * 1000)
            last_error = exc
            retryable = is_retryable_llm_error(exc)
            if not retryable or attempt >= MAIL_CLASSIFY_RETRY_ATTEMPTS:
                if retryable and not isinstance(exc, RuntimeError):
                    raise RuntimeError(
                        'Локальная LLM-сортировка недоступна: '
                        f'{type(exc).__name__}',
                    ) from exc
                raise
            if on_attempt_error is not None:
                on_attempt_error(attempt, exc, latency_ms)
            time.sleep(MAIL_CLASSIFY_RETRY_DELAY)
    raise RuntimeError(
        'Локальная LLM-сортировка недоступна: '
        f'{type(last_error).__name__}',
    )


class LocalLLMClassifier:
    """OpenAI-совместимый локальный LLM (vLLM/аналог) для классификации.

    Только классификация: температура 0, никаких «творческих» настроек.
    Ошибки транспорта/формата поднимаются как RuntimeError — домен
    записывает их в журнал LLM (status=error) и оставляет письмо без
    подсказки (критерий P5: сбой модели не роняет обработку).
    """

    name = 'local-vllm'

    def __init__(
        self,
        base_url: str,
        model: str = 'qwen2.5-7b-instruct',
        api_key: str = '',
        timeout: float = 30.0,
        temperature: float = 0.0,
        retries: int = 1,
    ) -> None:
        self.base_url = (base_url or '').rstrip('/')
        self.model = model
        self.api_key = api_key
        self.timeout = float(timeout)
        self.temperature = float(temperature)
        self.retries = max(int(retries), 1)

    def complete(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        payload = {
            'model': model or self.model,
            'messages': messages,
            'temperature': self.temperature,
        }
        if json_mode:
            payload['response_format'] = {'type': 'json_object'}
        headers = {'Content-Type': 'application/json'}
        if self.api_key:
            headers['Authorization'] = f'Bearer {self.api_key}'

        last_error: Exception | None = None
        for attempt in range(self.retries):
            started = time.monotonic()
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    response = client.post(
                        f'{self.base_url}/chat/completions',
                        headers=headers,
                        json=payload,
                    )
                    response.raise_for_status()
                    data = response.json()
                latency_ms = int((time.monotonic() - started) * 1000)
                content = data['choices'][0]['message']['content']
                usage = data.get('usage') or {}
                return LLMResponse(
                    text=content,
                    model=data.get('model') or payload['model'],
                    prompt_tokens=int(usage.get('prompt_tokens') or 0),
                    completion_tokens=int(
                        usage.get('completion_tokens') or 0,
                    ),
                    latency_ms=latency_ms,
                )
            except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
                last_error = exc
                if attempt < self.retries - 1:
                    time.sleep(0.5 * (attempt + 1))
        # В текст ошибки не попадают ни тело письма, ни промпт, ни ключ.
        raise MailClassifyLLMError(
            'Локальная LLM-сортировка недоступна: '
            f'{type(last_error).__name__}',
            retryable=isinstance(last_error, RETRYABLE_LLM_ERRORS),
        )


def get_mail_classify_provider():
    """Фабрика локального классификатора по настройкам окружения.

    ``None`` — локальная модель не настроена: домен не вызывает LLM,
    очередь «Подтвердить»/new копится (критерий P5). Внешний LLM
    (GigaChat) здесь принципиально не используется (ПП № 614).

    S-02: если задан лимит длительности вызова
    ``AI_LLM_MAX_CALL_DURATION_SECONDS`` (>0), таймаут дополнительно
    ограничивается им — вызов не ждёт дольше лимита.
    """
    base_url = (
        getattr(settings, 'MAIL_CLASSIFY_LLM_BASE_URL', '') or ''
    ).strip()
    if not base_url:
        return None
    timeout = float(
        getattr(settings, 'MAIL_CLASSIFY_LLM_TIMEOUT', 30) or 30,
    )
    try:
        duration_cap = float(
            getattr(settings, 'AI_LLM_MAX_CALL_DURATION_SECONDS', 0) or 0,
        )
    except (TypeError, ValueError):
        duration_cap = 0.0
    if duration_cap > 0:
        timeout = min(timeout, duration_cap)
    return LocalLLMClassifier(
        base_url=base_url,
        model=getattr(
            settings, 'MAIL_CLASSIFY_LLM_MODEL', 'qwen2.5-7b-instruct',
        ),
        api_key=getattr(settings, 'MAIL_CLASSIFY_LLM_API_KEY', '') or '',
        timeout=timeout,
        temperature=float(
            getattr(settings, 'MAIL_CLASSIFY_LLM_TEMPERATURE', 0) or 0,
        ),
        retries=1,
    )
