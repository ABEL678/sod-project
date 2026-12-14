"""Порт сервиса эмбеддингов (ARCHITECTURE.md 5.4, Этап 19).

Реализации (T5 плана v2): ``CloudRuEmbedding``, ``GigaChatEmbedding``,
``OpenAICompatibleEmbedding`` и офлайн-фолбэк ``BgeM3OnnxEmbedding``
(ONNX int8, CPU, локально, AI_EMBEDDING_PROVIDER=onnx). Единственная
точка входа — фабрика
``ai_checks.adapters.embedding_factory.get_embedding_service(company=None)``
(системные настройки или настройки ИИ компании); адаптеры дополнительно
несут свойство ``space`` — канонический идентификатор векторного
пространства (R1, план v2 §2.3).
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class EmbeddingService(Protocol):
    """Контракт сервиса эмбеддингов."""

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Возвращает вектор для каждого текста (порядок сохраняется)."""
        ...

    @property
    def dim(self) -> int:
        """Размерность вектора: 1024 (bge-m3 dense)."""
        ...

    @property
    def model_version(self) -> str:
        """Идентификатор версии модели для InternalDocument.embedding_model."""
        ...
