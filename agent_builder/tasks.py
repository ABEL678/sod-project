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


@shared_task(ignore_result=True, name='agent_builder.conveyor_dispatch_tick')
def conveyor_dispatch_tick():
    """Тик диспетчера конвейера (beat раз в минуту): пакеты semi/auto → старт.

    Все пакеты ``status='running'``, ``mode in ('semi','auto')`` →
    ``dispatch_batch`` каждый. Возвращает число запущенных задач.
    """
    from agent_builder.models import AgentTaskBatch
    from agent_builder.services.conveyor import dispatch_batch

    started = 0
    batch_ids = list(
        AgentTaskBatch.objects.filter(
            status=AgentTaskBatch.BatchStatus.RUNNING,
            mode__in=(AgentTaskBatch.BatchMode.SEMI, AgentTaskBatch.BatchMode.AUTO),
        ).order_by('pk').values_list('pk', flat=True)
    )
    for batch_id in batch_ids:
        batch = AgentTaskBatch.objects.get(pk=batch_id)
        started += dispatch_batch(batch)
    return started


@shared_task(ignore_result=True, name='agent_builder.conveyor_sync_tick')
def conveyor_sync_tick():
    """Сверочный тик конвейера (beat раз в минуту).

    Все пакеты ``status='running'`` (любой режим) → ``sync_batch_tasks``
    (подберёт итоги запусков и retry), затем ``dispatch_batch`` для
    ``semi``/``auto`` (поднимет retry и следующую волну). Возвращает число
    запущенных задач.
    """
    from agent_builder.models import AgentTaskBatch
    from agent_builder.services.conveyor import (
        dispatch_batch,
        sync_batch_tasks,
    )

    started = 0
    batch_ids = list(
        AgentTaskBatch.objects.filter(
            status=AgentTaskBatch.BatchStatus.RUNNING,
        ).order_by('pk').values_list('pk', flat=True)
    )
    for batch_id in batch_ids:
        batch = AgentTaskBatch.objects.get(pk=batch_id)
        sync_batch_tasks(batch)
        batch.refresh_from_db()
        if batch.mode in (
            AgentTaskBatch.BatchMode.SEMI, AgentTaskBatch.BatchMode.AUTO,
        ):
            started += dispatch_batch(batch)
    return started


@shared_task(ignore_result=True, name='agent_builder.conveyor_on_run_finished')
def conveyor_on_run_finished(run_id):
    """Колбэк конвейера на завершение запуска (хук ``append_events``)."""
    from agent_builder.services.conveyor import (
        conveyor_on_run_finished as conveyor_on_run_finished_service,
    )

    return conveyor_on_run_finished_service(run_id)


@shared_task(ignore_result=True, name='agent_builder.conveyor_run_vor_task')
def conveyor_run_vor_task(vor_task_id):
    """Исполнение задачи ВОР конвейера (сетевой вызов Вор-билдера вне тика)."""
    from agent_builder.services.conveyor_adapters import run_vor_task

    task = run_vor_task(vor_task_id)
    return task.pk if task is not None else None
