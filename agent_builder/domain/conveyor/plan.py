"""Генератор задач конвейера ИИ-задач (шаг 2.1, change ``agent-task-conveyor``).

Чистый домен без ORM: выборку данных делает сервис
(``agent_builder.services.conveyor``), здесь — только превращение позиций
состава якоря в описания задач. Дубликаты не схлопываются: задача привязана
к позиции состава, поэтому один документ в нескольких комплектах даёт
отдельные задачи. ``input_ref`` — только id (без путей ФС, URL и содержимого
документов).
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ['TaskSpec', 'build_task_specs', 'TASK_KIND_GRAPH_RUN', 'TITLE_PREFIX']

TASK_KIND_GRAPH_RUN = 'graph_run'
TITLE_PREFIX = 'Проверка: '
TITLE_MAX_LENGTH = 255


@dataclass(frozen=True)
class TaskSpec:
    """Описание задачи, готовое к созданию ``AgentTask``."""

    title: str          # «Проверка: <название документа>» (до 255 символов)
    kind: str           # 'graph_run' — единственный вид задач шага 2
    input_ref: dict     # {"document_version_id": <id>, "document_id": <id>}


def build_task_specs(items) -> tuple[TaskSpec, ...]:
    """Построить ``TaskSpec`` по позициям состава якоря.

    ``items`` — итерируемое кортежей ``(document_id, document_title,
    version_id)``; порядок входа сохраняется, дубликаты не схлопываются.
    Пустой вход → ``()`` (ошибку «пустой якорь» решает сервис).
    """
    specs = []
    for document_id, document_title, version_id in items:
        title = f'{TITLE_PREFIX}{document_title or ""}'[:TITLE_MAX_LENGTH]
        specs.append(TaskSpec(
            title=title,
            kind=TASK_KIND_GRAPH_RUN,
            input_ref={
                'document_version_id': version_id,
                'document_id': document_id,
            },
        ))
    return tuple(specs)
