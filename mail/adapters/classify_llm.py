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
        raise RuntimeError(
            'Локальная LLM-сортировка недоступна: '
            f'{type(last_error).__name__}',
        )


def get_mail_classify_provider():
    """Фабрика локального классификатора по настройкам окружения.

    ``None`` — локальная модель не настроена: домен не вызывает LLM,
    очередь «Подтвердить»/new копится (критерий P5). Внешний LLM
    (GigaChat) здесь принципиально не используется (ПП № 614).
    """
    base_url = (
        getattr(settings, 'MAIL_CLASSIFY_LLM_BASE_URL', '') or ''
    ).strip()
    if not base_url:
        return None
    return LocalLLMClassifier(
        base_url=base_url,
        model=getattr(
            settings, 'MAIL_CLASSIFY_LLM_MODEL', 'qwen2.5-7b-instruct',
        ),
        api_key=getattr(settings, 'MAIL_CLASSIFY_LLM_API_KEY', '') or '',
        timeout=float(
            getattr(settings, 'MAIL_CLASSIFY_LLM_TIMEOUT', 30) or 30,
        ),
        temperature=float(
            getattr(settings, 'MAIL_CLASSIFY_LLM_TEMPERATURE', 0) or 0,
        ),
        retries=1,
    )
