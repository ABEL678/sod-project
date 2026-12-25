"""Сервисы запусков и графов agent_builder (волны 5B и 6).

Слой приложения: связывает доменный рантайм (``domain/runtime``), модели
запусков, адаптеры LLM/инструментов и Celery. Публичный API:

* ``create_run(graph_version, input, *, user=None, company=None, project=None)``
  — создать запуск ``queued`` и поставить ``execute_run`` после коммита (5.1);
* ``cancel_run(run_id, actor)`` — кооперативная отмена активного запуска (5.7);
* ``resume_run(run_id, decision, actor)`` — HITL-решение approve/reject/edit (5.8);
* ``sweep_runs(now=None)`` — сторож: ``human_timeout`` и ``worker_lost`` (5.9);
* ``execute_run(run_id)`` — исполнить запуск пошагово с чекпоинтом (5.11).
"""

from .errors import (
    GraphNotFoundError,
    GraphServiceError,
    GraphVersionConflictError,
    GraphVersionNotFoundError,
    HumanTimeoutError,
    InvalidContextError,
    InvalidGraphError,
    InvalidRunStateError,
    RunNotFoundError,
    RunServiceError,
)
from .execution import execute_run
from .graphs import (
    create_graph,
    export_graph,
    get_graph,
    get_version,
    graph_versions,
    import_graph,
    list_graphs,
    resolve_project,
    save_version,
    validate_document,
)
from .queries import get_run, list_runs, read_events, trace_payload
from .retention import purge_traces, retention_days
from .runs import cancel_run, create_run, resume_run
from .sweep import sweep_runs

__all__ = [
    'RunServiceError',
    'RunNotFoundError',
    'InvalidGraphError',
    'InvalidRunStateError',
    'HumanTimeoutError',
    'InvalidContextError',
    'GraphServiceError',
    'GraphNotFoundError',
    'GraphVersionNotFoundError',
    'GraphVersionConflictError',
    'create_run',
    'cancel_run',
    'resume_run',
    'sweep_runs',
    'purge_traces',
    'retention_days',
    'execute_run',
    'validate_document',
    'list_graphs',
    'get_graph',
    'graph_versions',
    'get_version',
    'create_graph',
    'save_version',
    'export_graph',
    'import_graph',
    'resolve_project',
    'get_run',
    'list_runs',
    'read_events',
    'trace_payload',
]
