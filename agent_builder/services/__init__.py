"""Сервисы запусков agent_builder (волна 5B, шаги 5.1, 5.7–5.11).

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
    HumanTimeoutError,
    InvalidGraphError,
    InvalidRunStateError,
    RunNotFoundError,
    RunServiceError,
)
from .execution import execute_run
from .runs import cancel_run, create_run, resume_run
from .sweep import sweep_runs

__all__ = [
    'RunServiceError',
    'RunNotFoundError',
    'InvalidGraphError',
    'InvalidRunStateError',
    'HumanTimeoutError',
    'create_run',
    'cancel_run',
    'resume_run',
    'sweep_runs',
    'execute_run',
]
