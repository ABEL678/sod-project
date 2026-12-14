"""OpenAI-совместимый LLM-провайдер (план v2, шаг T5, §2.7).

Отдельный от GigaChat адаптер: клиент подключает **свой** OpenAI-совместимый
endpoint (любой хост), авторизация — статический API-ключ в заголовке
``Authorization: Bearer``, без OAuth. Протокол: ``POST {base}/chat/completions``
с телом ``{model, messages}`` (и ``response_format`` только при
``json_mode=True``); ответ разбирается как ``choices[0].message.content`` и
``usage``.

Правила безопасности (план §2.7, §4 R3, R10):

- ``base_url`` — базовый URL, включающий версию (``https://host/v1``);
  проверяется ``net_guard``: синтаксис/allowlist при создании адаптера и
  полная проверка с DNS-резолвом **перед каждым HTTP-вызовом**
  (``ensure_url_allowed``) — запрос на непубличный адрес не выполняется;
- ``follow_redirects=False``: редирект не уводит запрос на другой хост;
- аргумент ``model`` методу ``complete()`` **игнорируется**: модель — из
  конфигурации компании (R10). UI-список моделей GigaChat к чужому
  endpoint неприменим — отправка ``GigaChat-3-Pro`` сломала бы вызов;
- 401/402/403 — без ретраев (ключ, баланс, доступ); остальные ошибки —
  ``retries`` попыток с паузой;
- тексты ошибок безопасны: ни API-ключ, ни тело ответа в них не попадают
  (ключ живёт только в заголовке, тело ответа не подставляется).

Ключ без значения (пустой ``api_key``) — ``RuntimeError`` при создании
адаптера: fail-fast, тихих заглушек нет (заглушка — только у системного
пути без ключа GigaChat, см. ``llm_http.get_llm_provider``).
"""

from __future__ import annotations

import time

import httpx

from ai_checks.adapters.net_guard import ensure_url_allowed, validate_base_url
from ai_checks.ports.llm import LLMResponse

# Статусы, при которых повтор запроса бессмысленен (ключ/баланс/доступ).
NO_RETRY_STATUSES = (401, 402, 403)

# Пауза между попытками: 0.5 с, 1.0 с, … (как у GigaChat/Cloud.ru).
RETRY_PAUSE_SECONDS = 0.5

__all__ = ['OpenAICompatibleProvider']


class OpenAICompatibleProvider:
    """LLM любого OpenAI-совместимого провайдера (Bearer-ключ, без OAuth).

    Контракт порта ``LLMProvider``: ``complete(messages, *, model, json_mode)``
    возвращает ``LLMResponse``. ``name`` — метка провайдера для журналов и
    ответов пробы (T8).
    """

    name = 'openai-compatible'

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str,
        timeout: float = 60.0,
        verify_ssl: bool = True,
        retries: int = 2,
    ) -> None:
        key = (api_key or '').strip()
        if not key:
            raise RuntimeError(
                'OpenAI-совместимый LLM не настроен: не задан API-ключ '
                'провайдера. Укажите ключ в настройках ИИ компании или '
                'выберите системный провайдер.',
            )
        model_name = (model or '').strip()
        if not model_name:
            raise RuntimeError(
                'OpenAI-совместимый LLM не настроен: не задана модель '
                'провайдера.',
            )
        self.api_key = key
        self.model = model_name
        # Синтаксис и allowlist — сразу; DNS-проверка — перед каждым вызовом.
        self.base_url = validate_base_url(base_url, resolve=False)
        self.timeout = float(timeout)
        self.verify_ssl = bool(verify_ssl)
        self.retries = max(1, int(retries))

    def complete(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        """Запрос ``/chat/completions``; ``model`` из аргумента игнорируется.

        Сообщения и ответы в БД не пишутся (приватность) — только метаданные
        ``LLMResponse`` и ``usage``.
        """
        del model  # R10: модель — только из конфигурации компании.
        payload: dict = {'model': self.model, 'messages': messages}
        if json_mode:
            payload['response_format'] = {'type': 'json_object'}

        last_error: Exception | None = None
        for attempt in range(self.retries):
            # SSRF: адрес проверяется заново перед каждым HTTP-вызовом.
            ensure_url_allowed(self.base_url)
            started = time.monotonic()
            try:
                with httpx.Client(
                    timeout=self.timeout,
                    verify=self.verify_ssl,
                    follow_redirects=False,
                ) as client:
                    response = client.post(
                        f'{self.base_url}/chat/completions',
                        headers={
                            'Authorization': f'Bearer {self.api_key}',
                            'Content-Type': 'application/json',
                        },
                        json=payload,
                    )
                    if response.status_code in NO_RETRY_STATUSES:
                        raise RuntimeError(
                            'OpenAI-совместимый LLM: HTTP '
                            f'{response.status_code}. Проверьте API-ключ, '
                            'баланс и доступ к модели у провайдера.',
                        )
                    response.raise_for_status()
                    data = response.json()
                latency_ms = int((time.monotonic() - started) * 1000)
                usage = data.get('usage') or {}
                return LLMResponse(
                    text=str(data['choices'][0]['message']['content'] or ''),
                    model=str(data.get('model') or payload['model']),
                    prompt_tokens=int(usage.get('prompt_tokens') or 0),
                    completion_tokens=int(
                        usage.get('completion_tokens') or 0,
                    ),
                    latency_ms=latency_ms,
                    raw={'id': data.get('id'), 'provider': self.name},
                )
            except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
                # Текст исключения httpx не содержит тела ответа и ключа
                # (ключ — только в заголовке запроса), поэтому безопасен.
                last_error = exc
                if attempt < self.retries - 1:
                    time.sleep(RETRY_PAUSE_SECONDS * (attempt + 1))
        raise RuntimeError(
            f'OpenAI-совместимый LLM-запрос не удался: {last_error}',
        )
