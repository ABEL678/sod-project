"""OpenAI-совместимые эмбеддинги (план v2, шаг T5, §2.7, R1).

Клиент подключает свою модель эмбеддингов по протоколу OpenAI: ``POST
{base}/embeddings`` с ``Authorization: Bearer`` и телом ``{model, input}``.
Ответ мапится по полю ``index`` (порядок сохраняется независимо от порядка
строк в ``data``).

Правила (план §2.7, §2.3, R1):

- ``base_url`` — базовый URL с версией (``https://host/v1``); проверяется
  ``net_guard``: синтаксис/allowlist при создании и полная проверка с
  DNS-резолвом перед каждым HTTP-вызовом (``ensure_url_allowed``);
  ``follow_redirects=False``;
- без API-ключа адаптер не создаётся (``RuntimeError`` при создании) —
  fail-fast, тихих заглушек нет;
- **размерность:** векторы разных моделей несравнимы, а колонки pgvector
  зафиксированы на 1024 (``VectorField(dimensions=1024)``). Поэтому
  ``len(vector) == dim`` проверяется на каждом батче: иная размерность —
  ``RuntimeError`` с подсказкой «нужна модель, отдающая dim измерений, и
  переиндексация» (произвольные размерности — вне v1, план §9 / C1);
- ``model_version = 'openai:{model}:v1'`` (тег для
  ``InternalDocument.embedding_model``), ``space`` — канонический
  идентификатор пространства ``openai-embeddings:{model}:{dim}``
  (``embedding_space()``, план §2.3.1: даже bge-m3 у клиента — отдельное
  пространство, имена моделей у разных хостов не гарантируют те же веса);
- 401/402/403 — без ретраев; тексты ошибок без API-ключа и тела ответа.

Нормализация не применяется: векторы возвращаются как их отдал провайдер
(косинусная метрика pgvector инвариантна к масштабу, а «домашняя»
нормировка искажала бы модель, которая нормирует иначе).
"""

from __future__ import annotations

import logging
import time

import httpx

from ai_checks.adapters.net_guard import ensure_url_allowed, validate_base_url
from ai_checks.domain.ai_settings import embedding_space
from ai_checks.ports.embedding import EmbeddingService as EmbeddingServicePort

logger = logging.getLogger(__name__)

# Статусы, при которых повтор запроса бессмысленен (ключ/баланс/доступ).
NO_RETRY_STATUSES = (401, 402, 403)

# Попытки на батч: индексация идёт в Celery-задаче, синхронного бюджета
# gunicorn здесь нет, поэтому таймаут полный (AI_EMBEDDING_TIMEOUT).
RETRIES = 3

# Пауза между попытками: 0.5 с, 1.0 с, … (как у GigaChat/Cloud.ru).
RETRY_PAUSE_SECONDS = 0.5

__all__ = ['OpenAICompatibleEmbedding']


class OpenAICompatibleEmbedding(EmbeddingServicePort):
    """Эмбеддинги OpenAI-совместимого провайдера (Bearer-ключ, без OAuth)."""

    name = 'openai-compatible-embeddings'

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        dim: int = 1024,
        timeout: float = 60.0,
        batch_size: int = 8,
        verify_ssl: bool = True,
    ) -> None:
        key = (api_key or '').strip()
        if not key:
            raise RuntimeError(
                'Эмбеддинги OpenAI-совместимого провайдера не настроены: '
                'не задан API-ключ. Системный ключ не подставляется '
                '(fail-closed).',
            )
        model_name = (model or '').strip()
        if not model_name:
            raise RuntimeError(
                'Эмбеддинги OpenAI-совместимого провайдера не настроены: '
                'не задана модель эмбеддингов.',
            )
        self._api_key = key
        self._model = model_name
        # Синтаксис и allowlist — сразу; DNS-проверка — перед каждым вызовом.
        self.base_url = validate_base_url(base_url, resolve=False)
        self._dim = int(dim)
        self.timeout = float(timeout)
        self.batch_size = max(1, int(batch_size))
        self.verify_ssl = bool(verify_ssl)

    # --- контракт EmbeddingService -------------------------------------

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Векторы для каждого текста: батчи → API → маппинг по ``index``."""
        if not texts:
            return []
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = list(texts[start:start + self.batch_size])
            vectors.extend(self._embed_batch(batch))
        if len(vectors) != len(texts):
            raise ValueError(
                'Эмбеддинги OpenAI-совместимого провайдера: число векторов '
                f'{len(vectors)} != число текстов {len(texts)}',
            )
        for vector in vectors:
            if len(vector) != self._dim:
                raise RuntimeError(
                    'Эмбеддинги OpenAI-совместимого провайдера: размерность '
                    f'вектора {len(vector)} != ожидалась {self._dim}. '
                    f'Модель {self._model} несовместима с индексом: нужна '
                    f'модель, отдающая {self._dim} измерений, затем '
                    'переиндексация документов и базы знаний '
                    '(«Переиндексировать проект»).',
                )
        return vectors

    @property
    def dim(self) -> int:
        return self._dim

    @property
    def model_version(self) -> str:
        return f'openai:{self._model}:v1'

    @property
    def space(self) -> str:
        """Каноническое векторное пространство (план §2.3.1)."""
        return embedding_space('openai_compatible', self._model, self._dim)

    # --- HTTP ------------------------------------------------------------

    def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        """Один запрос ``/embeddings``: ``{model, input}`` → ``data[].embedding``."""
        payload = {'model': self._model, 'input': list(batch)}
        last_error: Exception | None = None
        for attempt in range(RETRIES):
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
                        f'{self.base_url}/embeddings',
                        headers={
                            'Authorization': f'Bearer {self._api_key}',
                            'Content-Type': 'application/json',
                        },
                        json=payload,
                    )
                    if response.status_code in NO_RETRY_STATUSES:
                        raise RuntimeError(
                            'Эмбеддинги OpenAI-совместимого провайдера: HTTP '
                            f'{response.status_code}. Проверьте API-ключ, '
                            'баланс и доступ к модели у провайдера.',
                        )
                    response.raise_for_status()
                    data = response.json()
                rows = sorted(
                    data['data'],
                    key=lambda item: int(item.get('index') or 0),
                )
                vectors = [
                    [float(value) for value in row['embedding']]
                    for row in rows
                ]
                logger.info(
                    'OpenAICompatibleEmbedding: батч из %d текстов, %.2f с '
                    '(модель %s)',
                    len(batch),
                    (time.monotonic() - started),
                    self._model,
                )
                return vectors
            except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
                last_error = exc
                if attempt < RETRIES - 1:
                    time.sleep(RETRY_PAUSE_SECONDS * (attempt + 1))
        raise RuntimeError(
            'Запрос эмбеддингов OpenAI-совместимого провайдера не удался: '
            f'{last_error}',
        )
