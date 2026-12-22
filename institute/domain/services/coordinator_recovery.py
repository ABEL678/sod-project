"""Отмена, терминальные хуки и восстановление прогонов скиллов (S-31a).

Вынесено из coordinator.py (лимит 800 строк). Восстановление опирается на
аренду ReviewTask (S-14): просроченная аренда → повтор незавершённых шагов
или failed + ручная проверка. Завершённые шаги не переисполняются.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from institute.domain.coordinator_models import (
    SkillRun,
    SkillRunStatus,
    SkillRunStep,
    SkillRunStepStatus,
)
from institute.domain.models import ReviewTask, ReviewTaskStatus
from institute.domain.services.coordinator import (
    _fail_run_in_tx,
    _reset_running_steps,
)


@dataclass(frozen=True)
class RunRecoveryReport:
    """Итог восстановления зависших прогонов (по аренде S-14)."""

    requeued_tasks: tuple[int, ...] = ()
    failed_tasks: tuple[int, ...] = ()
    requeued_runs: tuple[int, ...] = ()
    failed_runs: tuple[int, ...] = ()



# --------------------------------------------------------------------------
# Отмена, терминальные хуки, восстановление
# --------------------------------------------------------------------------

def cancel_skill_run(run_id: int, *, reason: str = '', by: str = '', now=None) -> SkillRun | None:
    """Отменить queued/running прогон (идемпотентно); шаги в работе → canceled."""
    now = now or timezone.now()
    with transaction.atomic():
        run = SkillRun.objects.select_for_update().filter(pk=run_id).first()
        if run is None:
            return None
        if run.status not in (SkillRunStatus.QUEUED, SkillRunStatus.RUNNING):
            return run
        note = (reason or '').strip()
        if by:
            note = f'{note} (кто: {by})'.strip()
        run.status = SkillRunStatus.CANCELED
        run.finished_at = now
        run.lease_expires_at = None
        run.worker_id = ''
        run.manual_review_required = False
        run.failure_reason = 'canceled'
        run.last_error = note[:4000]
        run.save()
        SkillRunStep.objects.filter(
            run=run, status__in=[SkillRunStepStatus.PENDING, SkillRunStepStatus.RUNNING],
        ).update(
            status=SkillRunStepStatus.CANCELED, finished_at=now,
            lease_expires_at=None, worker_id='', updated_at=now,
        )
        return run


def cancel_runs_for_task(task: ReviewTask, *, reason: str = '', by: str = '') -> tuple[int, ...]:
    """Отменить все активные прогоны задачи (хук S-14 cancel)."""
    ids = list(
        SkillRun.objects.filter(
            task_id=task.pk, status__in=[SkillRunStatus.QUEUED, SkillRunStatus.RUNNING],
        ).values_list('pk', flat=True)
    )
    for run_id in ids:
        cancel_skill_run(run_id, reason=reason, by=by)
    return tuple(ids)


def fail_runs_for_task(task: ReviewTask, *, reason: str, error: str, now=None) -> tuple[int, ...]:
    """Терминальный стоп задачи S-14 → активные прогоны failed + ручная проверка."""
    now = now or timezone.now()
    stopped: list[int] = []
    with transaction.atomic():
        runs = list(
            SkillRun.objects.select_for_update().filter(
                task_id=task.pk, status__in=[SkillRunStatus.QUEUED, SkillRunStatus.RUNNING],
            )
        )
        for run in runs:
            _fail_run_in_tx(run, reason or 'task_failed', error, now)
            stopped.append(run.pk)
    return tuple(stopped)


def extend_run_lease(task_id: int, *, attempt: int, lease_expires_at) -> int:
    """Heartbeat S-14: продлить аренду активного прогона/шага этой попытки."""
    worker = f'task:{task_id}:attempt:{attempt}'[:128]
    now = timezone.now()
    updated = SkillRun.objects.filter(
        task_id=task_id, status=SkillRunStatus.RUNNING, worker_id=worker,
    ).update(lease_expires_at=lease_expires_at, updated_at=now)
    SkillRunStep.objects.filter(
        run__task_id=task_id, status=SkillRunStepStatus.RUNNING, worker_id=worker,
    ).update(lease_expires_at=lease_expires_at, updated_at=now)
    return updated


def recover_stale_runs(*, now=None, limit: int = 100, enqueue: bool = True) -> RunRecoveryReport:
    """Восстановление после падения воркера: аренда S-14 → перехват прогонов.

    Порядок (MAJOR-2): снимок токенов потерянных попыток → S-14
    ``recover_stale_tasks(enqueue=False)`` возвращает задачи в очередь БЕЗ
    отправки в брокер → нормализация прогонов под блокировкой строки задачи и
    прогона → только затем ``on_commit``-отправка requeued-задач.

    Нормализуется только реально потерянный прогон: задача всё ещё ``queued``
    с тем же ``attempts`` и пустым владельцем, а прогон — ``running`` с
    прежними ``attempts``/``worker_id`` (токен попытки) и истёкшей/пустой
    арендой. Свежий running-прогон, уже перехваченный новым claim/новым
    lease, не сбрасывается. requeued-задача → прогон ``queued``, running-шаги
    → ``pending`` (либо failed: исчерпание попыток / at-most-once LLM);
    failed-задача → активный прогон ``failed`` + ручная проверка. Повторный
    вызов идемпотентен: терминальные/уже нормализованные прогоны не трогаются.
    """
    from institute.domain.services.dispatcher import _schedule_run, recover_stale_tasks

    now = now or timezone.now()
    stale_rows = list(
        ReviewTask.objects.filter(status=ReviewTaskStatus.RUNNING)
        .filter(Q(lease_expires_at__lt=now) | Q(lease_expires_at__isnull=True))
        .order_by('lease_expires_at', 'pk')
        .values('pk', 'attempts', 'worker_id', 'lease_expires_at')[:limit]
    )
    tokens: dict[int, dict] = {}
    for row in stale_rows:
        run = (
            SkillRun.objects.filter(task_id=row['pk'], status=SkillRunStatus.RUNNING)
            .order_by('pk').first()
        )
        tokens[row['pk']] = {
            'task_attempt': row['attempts'],
            'run_pk': run.pk if run is not None else None,
            'run_attempt': run.attempts if run is not None else None,
            'run_worker': run.worker_id if run is not None else '',
        }
    # S-14 только фиксирует queued/failed; отправка в брокер — после нормализации.
    report = recover_stale_tasks(now=now, limit=limit, enqueue=False)
    requeued_runs: list[int] = []
    failed_runs: list[int] = []
    for task_id in report.requeued:
        token = tokens.get(task_id)
        if token is None or token['run_pk'] is None:
            continue
        with transaction.atomic():
            task = ReviewTask.objects.select_for_update().filter(pk=task_id).first()
            if (
                task is None
                or task.status != ReviewTaskStatus.QUEUED
                or task.attempts != token['task_attempt']
                or task.worker_id
            ):
                continue  # задачу уже перехватил новый воркер (или она изменилась)
            run = (
                SkillRun.objects.select_for_update()
                .filter(pk=token['run_pk'], task_id=task_id).first()
            )
            if run is None or run.status != SkillRunStatus.RUNNING:
                continue
            if (
                run.attempts != token['run_attempt']
                or run.worker_id != token['run_worker']
            ):
                continue  # токен попытки сменился — это уже не потерянный прогон
            if run.lease_expires_at is not None and run.lease_expires_at >= now:
                continue  # свежая аренда running-прогона не сбрасывается
            run.worker_id = ''
            run.lease_expires_at = None
            if _reset_running_steps(run, now):
                run.status = SkillRunStatus.QUEUED
                run.save(update_fields=['status', 'worker_id', 'lease_expires_at', 'updated_at'])
                requeued_runs.append(run.pk)
            else:
                failed_runs.append(run.pk)
    for task_id in report.failed:
        with transaction.atomic():
            task = ReviewTask.objects.select_for_update().filter(pk=task_id).first()
            if (
                task is None
                or task.status != ReviewTaskStatus.FAILED
                or task.failure_reason != 'attempts_exhausted'
            ):
                continue
            runs = list(
                SkillRun.objects.select_for_update().filter(
                    task_id=task_id, status__in=[SkillRunStatus.QUEUED, SkillRunStatus.RUNNING],
                )
            )
            for run in runs:
                _fail_run_in_tx(
                    run, 'attempts_exhausted',
                    'Аренда истекла / попытки ReviewTask исчерпаны — требуется проверка человеком.', now,
                )
                failed_runs.append(run.pk)
    if enqueue and report.requeued:
        retry_ids = tuple(report.requeued)
        transaction.on_commit(
            lambda ids=retry_ids: [_schedule_run(pk) for pk in ids]
        )
    return RunRecoveryReport(
        requeued_tasks=tuple(report.requeued), failed_tasks=tuple(report.failed),
        requeued_runs=tuple(requeued_runs), failed_runs=tuple(failed_runs),
    )
