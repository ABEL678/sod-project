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
