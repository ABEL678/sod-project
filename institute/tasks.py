"""Celery-задачи диспетчера задач сверки (S-14, FR-2, И8).

Тонкие адаптеры: бизнес-логика и переходы статусов — в
``institute.domain.services.dispatcher``. Живой брокер для тестов не нужен:
``CELERY_TASK_ALWAYS_EAGER=True`` по умолчанию (sod_core.settings).
"""

from celery import shared_task


@shared_task(ignore_result=True, name='institute.run_review_task')
def run_review_task(task_id: int) -> None:
    """Одна попытка исполнения ReviewTask: claim → placeholder/executor → finish."""
    from institute.domain.services.dispatcher import process_review_task

    process_review_task(task_id)


@shared_task(ignore_result=True, name='institute.recover_stale_review_tasks')
def recover_stale_review_tasks(limit: int = 100) -> dict:
    """Вернуть в очередь running-задачи с истёкшей арендой (или failed по лимиту)."""
    from institute.domain.services.dispatcher import recover_stale_tasks

    report = recover_stale_tasks(limit=limit)
    return {'requeued': list(report.requeued), 'failed': list(report.failed)}


@shared_task(ignore_result=True, name='institute.redispatch_queued_review_tasks')
def redispatch_queued_review_tasks(limit: int = 100) -> dict:
    """Beat: повторно отправить queued-задачи, застрявшие с ``enqueue_failed``."""
    from institute.domain.services.dispatcher import (
        redispatch_queued_review_tasks as redispatch,
    )

    ids = redispatch(limit=limit)
    return {'redispatched': list(ids)}


@shared_task(ignore_result=True, name='institute.run_skill_run')
def run_skill_run(run_id: int) -> None:
    """S-31a: продвинуть прогон скилла (Celery-адаптер тонкий)."""
    from institute.domain.services.coordinator import process_skill_run

    process_skill_run(run_id)


@shared_task(ignore_result=True, name='institute.recover_stale_skill_runs')
def recover_stale_skill_runs(limit: int = 100) -> dict:
    """S-31a: восстановление прогонов по аренде S-14 (перехват/эскалация)."""
    from institute.domain.services.coordinator import recover_stale_runs

    report = recover_stale_runs(limit=limit)
    return {
        'requeued_tasks': list(report.requeued_tasks),
        'failed_tasks': list(report.failed_tasks),
        'requeued_runs': list(report.requeued_runs),
        'failed_runs': list(report.failed_runs),
    }
