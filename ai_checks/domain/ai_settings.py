"""Доменные правила настроек ИИ компании (план v2, шаг T3).

Модуль чистый: только стандартная библиотека Python, без импортов Django
(резолверы конфигурации и сохранение настроек — шаг T4 — добавляются сюда
же; они читают ``settings`` лениво внутри функций, чтобы этот модуль
оставался импортируемым без настроенного Django).

Пространство эмбеддингов (R1, план v2 §2.3): векторы разных моделей
несравнимы даже при одинаковой размерности, поэтому каждый чанк помечается
канонической строкой «модель:размерность», а поиск фильтруется по ней.
"""

from __future__ import annotations

# Модели bge-m3, которые Cloud.ru (cloudru) и локальный ONNX (onnx) отдают
# одним и тем же пространством: адаптеры уже заявлены сравнимыми.
BGE_M3_MODELS = frozenset({'bge-m3', 'baai/bge-m3'})


def embedding_space(provider: str, model: str, dim: int) -> str:
    """Канонический идентификатор векторного пространства (план v2 §2.3.1).

    Правила:
    - ``cloudru``/``onnx`` с bge-m3 → ``bge-m3:<dim>`` (один индекс);
    - ``gigachat`` → ``gigachat-embeddings:<model>:<dim>``;
    - ``openai_compatible`` → ``openai-embeddings:<model>:<dim>``
      (консервативно: даже bge-m3 у клиента — отдельное пространство);
    - иначе → ``<provider>:<model>:<dim>``.

    Функция детерминирована: одинаковые аргументы всегда дают одну строку.
    """
    provider_key = (provider or '').strip().lower()
    model_key = (model or '').strip()
    size = int(dim)
    if provider_key in {'cloudru', 'onnx'} and model_key.lower() in BGE_M3_MODELS:
        return f'bge-m3:{size}'
    if provider_key == 'gigachat':
        return f'gigachat-embeddings:{model_key}:{size}'
    if provider_key == 'openai_compatible':
        return f'openai-embeddings:{model_key}:{size}'
    return f'{provider_key}:{model_key}:{size}'
