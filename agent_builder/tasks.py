"""Celery-задачи agent_builder (волна 5B, шаги 5.1, 5.7–5.11).

Задачи тонкие: только вызов сервисов из ``agent_builder.services``. Вся
логика запуска (валидация, шаги движка, чекпоинт, события, отмена, HITL,
сторож) живёт в сервисах.
"""

from celery import shared_task


@shared_task(ignore_result=True, name='agent_builder.execute_run')
def execute_run(run_id):
    """Исполнить запуск: шаги движка, события и чекпоинт — сервис ``execute_run``."""
    from agent_builder.services import execute_run as execute_run_service

    run = execute_run_service(run_id)
    return run.pk if run is not None else None


@shared_task(ignore_result=True, name='agent_builder.sweep_runs')
def sweep_runs():
    """Сторож запусков (beat раз в минуту): human_timeout и worker_lost."""
    from agent_builder.services import sweep_runs as sweep_runs_service

    return sweep_runs_service()


@shared_task(ignore_result=True, name='agent_builder.purge_traces')
def purge_traces():
    """Ретеншн трасс (beat раз в сутки): события/спаны старше срока хранения."""
    from agent_builder.services import purge_traces as purge_traces_service

    return purge_traces_service()
