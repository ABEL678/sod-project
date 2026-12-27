"""HTTP-адаптеры LLMProvider (Этап 19, Ф4) + заглушка без API-ключа.

Рабочий провайдер:
- GigaChat (Сбер, работа из РФ) — OAuth + OpenAI-совместимый API;
  ключ — AI_GIGACHAT_AUTH_KEY (Authorization Key, Base64).

Cloud.ru Foundation Models поддерживает только эмбеддинги
(/v1/embeddings), LLM-запросы (/chat/completions) недоступны.

T5 плана v2 (§2.7): фабрика ``get_llm_provider(model=None, company=None)``
берёт конфигурацию из резолвера ``ai_checks.domain.ai_settings``
(``company=None`` — системные значения 1:1 как раньше) и, кроме GigaChat,
умеет отдать **OpenAI-совместимый** адаптер ``OpenAICompatibleProvider``
(``ai_checks.adapters.llm_openai``, свой хост компании + Bearer-ключ, с
проверкой URL ``net_guard``). Для ``openai_compatible`` аргумент ``model``
игнорируется — модель берётся из конфигурации компании (R10: UI-список
моделей GigaChat к чужому endpoint неприменим).

Правка по аудиту P1 (M-1): компания может задать свой ``api_base_url`` и для
**GigaChat** — такой URL (``base_url_from_company=True``, флаг из резолвера)
проходит ``net_guard``: синтаксис/allowlist при создании провайдера и полная
проверка с DNS перед **каждым** HTTP-вызовом (``ensure_base_url_allowed``).
Системный путь (``base_url_from_company=False``) не валидируется — поведение
1:1 как раньше. ``GigaChatEmbedding`` использует тот же метод провайдера,
поэтому проверка одна и не теряется.

Тексты промптов/ответов в БД не пишутся (приватность) — только
метаданные в LLMCallLog. Retry ×2, таймаут ≤ 12 с (ARCHITECTURE.md 5.3,
бюджет синхронного вызова < 30 с воркера gunicorn).
"""

from __future__ import annotations

import threading
import time
import uuid

import httpx
from django.conf import settings

from ai_checks.adapters.net_guard import ensure_url_allowed, validate_base_url
from ai_checks.ports.llm import LLMResponse


class StubLLMProvider:
    """Заглушка без API-ключа: формирует связный ответ из контекста.

    Когда LLM недоступен, сервис форматирует найденные чанки в читаемый
    ответ с указанием источников — не просто склейку, а структурированный
    текст, который пользователь поймёт.
    """

    name = 'stub'

    def complete(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        # Извлекаем вопрос и контекст из сообщений.
        question = ''
        context_text = ''
        for message in messages:
            role = message.get('role', '')
            content = str(message.get('content') or '')
            if role == 'user':
                # Вопрос идёт первым, затем контекст.
                if 'Вопрос:' in content:
                    parts = content.split('Вопрос:', 1)
                    if 'Фрагменты документов:' in parts[1]:
                        q, ctx = parts[1].split('Фрагменты документов:', 1)
                        question = q.strip()
                        context_text = ctx.strip()
                    else:
                        question = parts[1].strip()
                elif not question:
                    question = content
            elif role == 'system':
                # Системное сообщение игнорируем для извлечения данных.
                pass

        # Формируем связный ответ из фрагментов.
        if context_text:
            # Парсим фрагменты [N] title:\ntext
            fragments = []
            current = None
            for line in context_text.split('\n'):
                if line.startswith('[') and '] ' in line and ':' in line:
                    if current:
                        fragments.append(current)
                    current = line
                elif current is not None:
                    current += '\n' + line
            if current:
                fragments.append(current)

            # Формируем читаемый ответ.
            answer_lines = [
                f'Ответ на вопрос: {question}',
                '',
                'На основе найденных документов:',
            ]
            for i, frag in enumerate(fragments[:3], 1):
                # Извлекаем заголовок и текст фрагмента.
                if '\n' in frag:
                    title, text = frag.split('\n', 1)
                    answer_lines.append(f'{i}. {title}:')
                    answer_lines.append(text[:500])
                    answer_lines.append('')
                else:
                    answer_lines.append(f'{i}. {frag[:500]}')
                    answer_lines.append('')

            answer = '\n'.join(answer_lines)
        else:
            answer = 'Ответ на вопрос: ' + question + '\n\nИнформация не найдена.'

        total_tokens = sum(
            len(str(m.get('content') or '')) for m in messages
        )
        return LLMResponse(
            text=answer,
            model='stub',
            prompt_tokens=total_tokens,
            completion_tokens=len(answer),
            latency_ms=0,
        )


def get_llm_provider(model: str | None = None, company=None):
    """Фабрика провайдера: конфигурация из резолвера (T5 плана v2, §2.7).

    ``company=None`` — системная конфигурация 1:1 как раньше (GigaChat по
    ``AI_GIGACHAT_AUTH_KEY``, без ключа — ``StubLLMProvider``; Cloud.ru
    Foundation Models поддерживает только эмбеддинги, LLM-запросы
    (/chat/completions) недоступны).

    Провайдер из конфигурации компании:

    - ``openai_compatible`` → ``OpenAICompatibleProvider`` (свой хост,
      Bearer-ключ, проверка URL); аргумент ``model`` **игнорируется** —
      модель компании (R10);
    - ``gigachat`` → ``GigaChatProvider``; модель — единый выбор компании
      (``cfg.model``: настройки компании при ``llm_use_system=False``, иначе
      системная ``AI_GIGACHAT_MODEL``). Аргумент ``model`` (модель LLM-узла
      графа / политики должности / UI) **игнорируется** — выбранная в
      настройках компании модель применяется ко всем ИИ и графам;
      URL компании (``cfg.base_url_from_company``) проходит ``net_guard``.

    Синхронный путь: таймаут ``min(cfg.timeout, 12)``, ретраев 2 (источник
    таймаута/``verify_ssl`` — общие настройки провайдера, m-3: у компании
    LLM это ``AI_GIGACHAT_TIMEOUT``/``AI_GIGACHAT_VERIFY_SSL``). Сломанная
    конфигурация компании (ключ/`AI_SECRET_KEY`/обязательные поля) —
    ``AIProviderConfigError`` из резолвера, без отката на системный ключ.

    S-02: если задан лимит длительности вызова
    ``AI_LLM_MAX_CALL_DURATION_SECONDS`` (>0), таймаут дополнительно
    ограничивается им: ``min(cfg.timeout, 12, лимит)`` — вызов не ждёт
    дольше лимита (сигнатура фабрики при этом не меняется).
    """
    from ai_checks.domain.ai_settings import resolve_llm_config

    cfg = resolve_llm_config(company)
    timeout = min(float(cfg.timeout), 12.0)
    try:
        duration_cap = float(
            getattr(settings, 'AI_LLM_MAX_CALL_DURATION_SECONDS', 0) or 0,
        )
    except (TypeError, ValueError):
        duration_cap = 0.0
    if duration_cap > 0:
        timeout = min(timeout, duration_cap)

    if cfg.provider == 'openai_compatible':
        from ai_checks.adapters.llm_openai import OpenAICompatibleProvider

        return OpenAICompatibleProvider(
            api_key=cfg.api_key,
            model=cfg.model,
            base_url=cfg.base_url,
            timeout=timeout,
            verify_ssl=cfg.verify_ssl,
            retries=2,
        )

    if cfg.provider == 'gigachat' and cfg.api_key:
        return GigaChatProvider(
            cfg.api_key,
            model=cfg.model,
            timeout=timeout,
            verify_ssl=cfg.verify_ssl,
            retries=2,
            api_base_url=cfg.base_url,
            base_url_from_company=cfg.base_url_from_company,
        )

    # Fallback: StubLLMProvider — системный путь без ключа GigaChat.
    return StubLLMProvider()


class GigaChatProvider:
    """GigaChat (Сбер) из РФ: Authorization Key → OAuth-токен → API.

    Двухэтапная авторизация: POST на OAuth-эндпоинт с Authorization Key
    (Base64) и RqUID, затем OpenAI-совместимый chat/completions с
    Bearer-токеном. Токен живёт ~30 мин — кэшируем в памяти 25 мин
    (в БД не храним). Документация:
    https://developers.sber.ru/docs/ru/gigachat/guides/compatible-openai
    """

    name = 'gigachat'
    OAUTH_URL = 'https://ngw.devices.sberbank.ru:9443/api/v2/oauth'
    API_BASE_URL = 'https://api.giga.chat/v1'
    TOKEN_TTL_SECONDS = 25 * 60

    def __init__(
        self,
        authorization_key: str,
        model: str = 'GigaChat-2-Max',
        timeout: float = 60.0,
        retries: int = 3,
        verify_ssl: bool = True,
        api_base_url: str | None = None,
        base_url_from_company: bool = False,
    ) -> None:
        self.authorization_key = authorization_key
        self.model = model
        self.timeout = timeout
        self.retries = retries
        self.verify_ssl = verify_ssl
        # Базовый URL OpenAI-совместимого API. Приоритет (план v2 §2.7):
        # аргумент (настройки компании, T5) → AI_GIGACHAT_API_BASE_URL →
        # публичный контур api.giga.chat/v1. OAUTH_URL — константа класса:
        # это свойство GigaChat, а не общий параметр провайдера.
        self.api_base_url = (
            (api_base_url or '').strip()
            or getattr(settings, 'AI_GIGACHAT_API_BASE_URL', '')
            or self.API_BASE_URL
        ).rstrip('/')
        # M-1: URL компании — синтаксис/allowlist сразу; DNS-проверка перед
        # каждым HTTP-вызовом (ensure_base_url_allowed). Системный URL из
        # settings не валидируется (обратная совместимость/dev).
        self._base_url_from_company = bool(base_url_from_company)
        if self._base_url_from_company:
            self.api_base_url = validate_base_url(
                self.api_base_url, resolve=False,
            )
        self._access_token: str | None = None
        self._token_expires_at: float = 0.0
        self._token_lock = threading.Lock()

    def ensure_base_url_allowed(self) -> None:
        """SSRF-проверка URL компании перед HTTP-вызовом (M-1).

        Единая точка для ``complete()`` и ``GigaChatEmbedding``: если URL
        пришёл из настроек компании — полная проверка ``net_guard`` с
        DNS-резолвом (``UnsafeURL`` до запроса); системный URL не трогаем.
        """
        if self._base_url_from_company:
            ensure_url_allowed(self.api_base_url)

    def get_token(self) -> str:
        """OAuth-токен: из кэша (25 мин) или новый запрос.

        Публичный метод: используется и эмбеддингами GigaChat
        (embedding_gigachat.py) — ключ авторизации один на контур.
        """
        with self._token_lock:
            now = time.monotonic()
            if self._access_token and now < self._token_expires_at:
                return self._access_token

            response = httpx.post(
                self.OAUTH_URL,
                headers={
                    'Authorization': f'Bearer {self.authorization_key}',
                    'RqUID': str(uuid.uuid4()),
                    'Content-Type': 'application/x-www-form-urlencoded',
                },
                data={'scope': 'GIGACHAT_API_PERS'},
                timeout=self.timeout,
                verify=self.verify_ssl,
            )
            response.raise_for_status()
            token = response.json()['access_token']
            self._access_token = token
            self._token_expires_at = now + self.TOKEN_TTL_SECONDS
            return token

    def invalidate_token(self) -> None:
        with self._token_lock:
            self._access_token = None
            self._token_expires_at = 0.0

    def complete(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        # Модель — единый выбор компании/системы (``self.model``); аргумент
        # ``model`` (узел графа, политика должности, UI) игнорируется.
        del model
        payload = {
            'model': self.model,
            'messages': messages,
        }
        if json_mode:
            payload['response_format'] = {'type': 'json_object'}

        last_error: Exception | None = None
        for attempt in range(self.retries):
            # M-1: проверка перед каждым HTTP-вызовом (вне try, чтобы
            # UnsafeURL не превратился в ретрай и общий RuntimeError).
            self.ensure_base_url_allowed()
            started = time.monotonic()
            try:
                token = self.get_token()
                with httpx.Client(
                    timeout=self.timeout, verify=self.verify_ssl,
                ) as client:
                    response = client.post(
                        f'{self.api_base_url}/chat/completions',
                        headers={
                            'Authorization': f'Bearer {token}',
                            'Content-Type': 'application/json',
                        },
                        json=payload,
                    )
                    if response.status_code == 401:
                        # Токен отозван/истёк раньше — сбрасываем кэш.
                        self.invalidate_token()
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
                        usage.get('completion_tokens') or 0
                    ),
                    latency_ms=latency_ms,
                    raw={'id': data.get('id')},
                )
            except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
                last_error = exc
                if attempt < self.retries - 1:
                    time.sleep(0.5 * (attempt + 1))
        raise RuntimeError(f'GigaChat-запрос не удался: {last_error}')
