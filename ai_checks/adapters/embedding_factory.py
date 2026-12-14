"""Фабрика EmbeddingService: выбор провайдера и конфигурации (T5 плана v2).

Конфигурацию отдаёт резолвер ``ai_checks.domain.ai_settings``
(``resolve_embedding_config(company)``), поэтому фабрика — единственная
точка входа и для системного пути (``company=None``), и для компании.
Провайдеры:

- ``cloudru`` → ``CloudRuEmbedding`` (Cloud.ru Foundation Models; базовый
  URL без ``/v1`` — правило Cloud.ru сохраняется);
- ``gigachat`` → ``GigaChatEmbedding`` (GigaChat Embeddings, OAuth; свой
  контур компании передаётся как ``api_base_url``);
- ``openai_compatible`` → ``OpenAICompatibleEmbedding`` (любой
  OpenAI-совместимый хост, Bearer-ключ, проверка URL ``net_guard``);
- ``onnx`` → ``BgeM3OnnxEmbedding`` (локальный ONNX) — **только системный
  путь**: компанией ONNX не настраивается, резолвер отклоняет его ошибкой
  конфигурации (``AIProviderConfigError``).

``company=None`` (или нет записи / ``embedding_use_system=True``) —
системные значения из ``settings.AI_*``, поведение прежнее: неизвестный
``AI_EMBEDDING_PROVIDER`` → ошибка конфигурации с именем провайдера
(``AIProviderConfigError`` — потомок ``RuntimeError``), пустой ключ —
fail-fast самого адаптера. Мёртвая копия фабрики в
``embedding_gigachat.py`` удалена (R11).

Все адаптеры имеют свойство ``space`` — канонический идентификатор
векторного пространства (R1), согласованный с ``EmbeddingConfig.space``.

Правка по аудиту P1 (M-1): признак ``cfg.base_url_from_company`` передаётся
в адаптеры ``cloudru``/``gigachat`` — их URL компании проходит ``net_guard``
(``openai_compatible`` валидирует URL всегда, он бывает только у компании).
Системные URL из ``settings`` не валидируются.
"""

from __future__ import annotations

from ai_checks.domain.ai_settings import resolve_embedding_config
from ai_checks.ports.embedding import EmbeddingService as EmbeddingServicePort

__all__ = ['get_embedding_service']


def get_embedding_service(company=None) -> EmbeddingServicePort:
    """Фабрика EmbeddingService: системная конфигурация или конфигурация компании.

    ``company=None`` — ``settings.AI_EMBEDDING_PROVIDER`` (``cloudru`` /
    ``gigachat`` / ``onnx``) и системные ключ/URL/модель/таймауты.
    ``company`` — значения компании из ``CompanyAISettings`` (fail-closed:
    ошибки конфигурации — ``AIProviderConfigError`` без отката на системный
    ключ); ``onnx`` компанией не настраивается.
    """
    cfg = resolve_embedding_config(company)

    if cfg.provider == 'cloudru':
        from ai_checks.adapters.embedding_onnx import CloudRuEmbedding

        return CloudRuEmbedding(
            api_key=cfg.api_key,
            base_url=cfg.base_url,
            model=cfg.model,
            dim=cfg.dim,
            timeout=cfg.timeout,
            verify_ssl=cfg.verify_ssl,
            base_url_from_company=cfg.base_url_from_company,
        )

    if cfg.provider == 'gigachat':
        from ai_checks.adapters.embedding_gigachat import GigaChatEmbedding

        return GigaChatEmbedding(
            authorization_key=cfg.api_key,
            model=cfg.model,
            dim=cfg.dim,
            timeout=cfg.timeout,
            batch_size=cfg.batch_size,
            verify_ssl=cfg.verify_ssl,
            api_base_url=cfg.base_url,
            base_url_from_company=cfg.base_url_from_company,
        )

    if cfg.provider == 'openai_compatible':
        from ai_checks.adapters.embedding_openai import (
            OpenAICompatibleEmbedding,
        )

        return OpenAICompatibleEmbedding(
            api_key=cfg.api_key,
            base_url=cfg.base_url,
            model=cfg.model,
            dim=cfg.dim,
            timeout=cfg.timeout,
            batch_size=cfg.batch_size,
            verify_ssl=cfg.verify_ssl,
        )

    if cfg.provider == 'onnx':
        # Только системный путь: компанией ONNX не настраивается (резолвер
        # уже отклоняет его для компании ошибкой конфигурации).
        from ai_checks.adapters.embedding_onnx import BgeM3OnnxEmbedding

        return BgeM3OnnxEmbedding(dim=cfg.dim)

    # Резолвер перечисляет только известные провайдеры — сюда не попадаем.
    raise RuntimeError(
        f'AI_EMBEDDING_PROVIDER={cfg.provider!r} не поддерживается: '
        "используйте 'cloudru' (Cloud.ru), 'gigachat' (GigaChat), "
        "'openai_compatible' (OpenAI-совместимый) или 'onnx' (локальный bge-m3).",
    )
