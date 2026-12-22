"""Диспетчер задач сверки (S-14, FR-2, И8).

Жизненный цикл ``ReviewTask``::

    queued ──claim──▶ running ──успех──▶ done
      │                 ├─ ошибка, attempts < max_attempts ──▶ queued (повтор)
      │                 ├─ ошибка, attempts == max_attempts ─▶ failed (ручная проверка)
      │                 ├─ аренда истекла (recover) ─────────▶ queued / failed
      │                 └─ cancel ───────────────────────────▶ canceled
      ├─ cancel ─▶ canceled
      └─ стоп валидатора (конфигурация/комплектность) ──────▶ failed (ручная проверка)

Переходы выполняются только сервисами модуля. ``attempts`` увеличивается в
момент захвата (claim) до запуска исполнителя; ``lease_expires_at`` — аренда
попытки. ``recover_stale_tasks`` возвращает просроченные running-задачи в
очередь (пока есть попытки) или переводит их в ``failed`` с
``manual_review_required=True`` — бесконечной генерации нет.

Исполнитель шага — порт ``executor(task)``: по умолчанию
``placeholder_executor`` (S-14 не собирает контекст/LLM/FSM — это S-31a).
Реальный исполнитель подключается настройкой ``INSTITUTE_REVIEW_EXECUTOR``
(dotted path) или аргументом ``executor`` у ``process_review_task``.

Хуки валидатора S-13: перед постановкой вызывается
``validate_task_submission`` (внутри ``create_review_task``), перед стартом —
``validate_review_task`` (конфигурация должности/скилла/выдачи/лимитов и
инструментов + ``validate_agent_action``). Нарушение — задача не идёт,
``failed`` + ``manual_review_required`` + ``failure_reason``/``last_error``.

Проверки комплектности, хук ``validate_review_task`` и порт исполнителя —
в ``dispatch_checks.py`` (лимит 800 строк на файл).

И1: модуль не пишет в ``Issue``/``Document``/``DocumentVersion`` — только
читает через связи и пишет собственные таблицы ``institute``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from institute.domain import invariants
from institute.domain.invariants import Violation, ensure_valid
from institute.domain.models import (
    Position,
    ReviewTask,
    ReviewTaskFailureReason,
    ReviewTaskStatus,
)
from institute.domain.services.dispatch_checks import (
    OPEN_ISSUE_STATUSES,
    _default_max_attempts,
    _declared_tools,
    _format_violations,
    _lease_seconds,
    _new_worker_id,
    collect_completeness_violations,
    dispatch_target_violations,
    get_executor,
    validate_review_task,
)
from institute.domain.services.dispatch_checks import (  # noqa: F401 — реэкспорт API
    placeholder_executor,
)
from institute.domain.services.review import create_review_task

logger = logging.getLogger(__name__)

#: Допустимые переходы статусов (недопустимый — ``TaskStateError`` или
#: отсутствие эффекта у условных ``finish_*``/``claim_*``).
ALLOWED_TRANSITIONS = {
    ReviewTaskStatus.QUEUED: frozenset({
        ReviewTaskStatus.RUNNING,
        ReviewTaskStatus.CANCELED,
        ReviewTaskStatus.FAILED,
    }),
    ReviewTaskStatus.RUNNING: frozenset({
        ReviewTaskStatus.DONE,
        ReviewTaskStatus.FAILED,
        ReviewTaskStatus.QUEUED,
        ReviewTaskStatus.CANCELED,
    }),
    ReviewTaskStatus.DONE: frozenset(),
    ReviewTaskStatus.FAILED: frozenset(),
    ReviewTaskStatus.CANCELED: frozenset(),
}


class DispatchError(ValidationError):
    """Отказ диспетчера с машинным кодом причины (``code``)."""


class DispatchRejected(DispatchError):
    """Задача не создана: нарушена комплектность или уже есть активный дубль.

    ``violations`` — структурированные причины (``Violation.code``);
    ``reason_code`` — код первой причины.
    """

    def __init__(self, violations, message: str | None = None):
        self.violations = tuple(violations)
        self.reason_code = self.violations[0].code if self.violations else 'rejected'
        text = message or '; '.join(
            f'{violation.code}: {violation.message}'
            for violation in self.violations
        ) or 'Задача отклонена диспетчером.'
        super().__init__(text, code=self.reason_code)


class TaskStateError(DispatchError):
    """Недопустимый переход статуса ``ReviewTask``."""

    def __init__(self, task, to_status: str, message: str | None = None):
        self.task_id = task.pk
        self.from_status = task.status
        self.to_status = str(to_status)
        super().__init__(
            message or (
                f'Недопустимый переход задачи #{task.pk}: '
                f'{task.status!r} → {str(to_status)!r}.'
            ),
            code='invalid_transition',
        )


class ReviewExecutionError(Exception):
    """Исполнитель задачи сообщил об ошибке (по умолчанию повторяемой)."""


class NonRetryableReviewError(ReviewExecutionError):
    """Ошибка исполнения без повтора: задача сразу на проверку человеку."""


class ManualReviewRequired(ReviewExecutionError):
    """Шаг исполнен, но результат требует проверки человеком (S-16).

    Исполнитель сохраняет находку-кандидата (``insufficient_data``) и
    поднимает это исключение: задача переходит в ``failed`` с
    ``manual_review_required=True``, ``failure_reason='manual_review'``,
    без повторов. И1 не нарушается — Issue/Document не меняются.
    """


@dataclass(frozen=True)
class RecoveryReport:
    """Итог восстановления зависших running-задач."""

    requeued: tuple[int, ...] = ()
    failed: tuple[int, ...] = ()
    recovered_at: object | None = None


# --------------------------------------------------------------------------
# Постановка
# --------------------------------------------------------------------------

def enqueue_review_task(
    *,
    position: Position,
    skill,
    document,
    version,
    issue,
    tools=None,
    max_attempts: int | None = None,
    estimated_cost=Decimal('0'),
    estimated_duration_seconds: int = 0,
    enqueue: bool = True,
) -> ReviewTask:
    """Создать ``ReviewTask`` по паре «документ + его открытое замечание».

    Только при полноте комплектности и без активного дубля (та же связка
    должность/скилл/документ/версия/замечание в queued/running). Валидатор
    S-13 вызывается внутри ``create_review_task`` (``validate_task_submission``);
    его нарушение — ``InvariantViolation``, задача не создаётся. Возврат —
    созданная задача в ``queued``; при ``enqueue=True`` после фиксации
    транзакции задача отправляется в Celery (``institute.run_review_task``).
    """
    ensure_valid(invariants.validate_agent_action('create_review_task'))
    targets = dispatch_target_violations(position, skill)
    if targets:
        raise DispatchRejected(targets)
    completeness = collect_completeness_violations(
        document=document, version=version, issue=issue,
    )
    if completeness:
        raise DispatchRejected(completeness)
    max_attempts = _default_max_attempts(max_attempts)
    if tools is None:
        tools = _declared_tools(skill)
    with transaction.atomic():
        locked_position = (
            Position.objects.select_for_update().filter(pk=position.pk).first()
        )
        if locked_position is None:
            raise DispatchRejected([Violation(
                'position_missing', 'COMPLETENESS',
                f'Должность #{position.pk} не найдена.', 'position',
            )])
        duplicate = ReviewTask.objects.filter(
            position=locked_position,
            document_id=document.pk,
            version_id=version.pk,
            issue_id=issue.pk,
            skill_id=skill.pk,
            status__in=[ReviewTaskStatus.QUEUED, ReviewTaskStatus.RUNNING],
        ).exists()
        if duplicate:
            raise DispatchRejected([Violation(
                'duplicate_active_task', 'COMPLETENESS',
                f'Уже есть активная задача для документа #{document.pk}, '
                f'версии #{version.pk}, замечания #{issue.pk}.',
                'issue',
            )])
        task = create_review_task(
            position=locked_position,
            document=document,
            version=version,
            skill=skill,
            issue=issue,
            tools=tuple(tools),
            estimated_cost=estimated_cost,
            estimated_duration_seconds=estimated_duration_seconds,
            max_attempts=max_attempts,
        )
        if enqueue:
            task_id = task.pk
            transaction.on_commit(lambda pk=task_id: _schedule_run(pk))
    return task


def dispatch_document_review(
    *,
    document,
    version,
    position: Position,
    skill,
    issues=None,
    tools=None,
    max_attempts: int | None = None,
    estimated_cost=Decimal('0'),
    estimated_duration_seconds: int = 0,
    enqueue: bool = True,
) -> list[ReviewTask]:
    """Поставить задачи на документ: по одной на каждое открытое замечание.

    ``issues=None`` — берутся все открытые замечания документа (каноническое
    множество ``OPEN_ISSUE_STATUSES``). Пустой список/нет открытых замечаний —
    ``DispatchRejected('no_open_issues')``, не молчаливый пропуск. Все задачи
    создаются атомарно: отказ на одной откатывает весь пакет.
    """
    if document is None or not document.pk:
        raise DispatchRejected([Violation(
            'document_missing', 'COMPLETENESS',
            'Документ не указан или не сохранён.', 'document',
        )])
    target_violations = dispatch_target_violations(position, skill)
    if target_violations:
        raise DispatchRejected(target_violations)
    if issues is None:
        issue_list = list(
            document.issues.filter(status__in=OPEN_ISSUE_STATUSES).order_by('pk')
        )
    else:
        issue_list = list(issues)
    if not issue_list:
        raise DispatchRejected([Violation(
            'no_open_issues', 'COMPLETENESS',
            f'У документа #{document.pk} нет открытых замечаний — задача не создаётся.',
            'issue',
        )])
    created: list[ReviewTask] = []
    with transaction.atomic():
        for issue in issue_list:
            created.append(enqueue_review_task(
                position=position,
                skill=skill,
                document=document,
                version=version,
                issue=issue,
                tools=tools,
                max_attempts=max_attempts,
                estimated_cost=estimated_cost,
                estimated_duration_seconds=estimated_duration_seconds,
                enqueue=enqueue,
            ))
    return created


# --------------------------------------------------------------------------
# Захват, исполнение, завершение, повтор
# --------------------------------------------------------------------------

def _stop_task(task: ReviewTask, *, reason, violations, now) -> None:
    """Стоп по валидатору S-13: failed + ручная проверка, без запуска шага."""
    task.status = ReviewTaskStatus.FAILED
    task.manual_review_required = True
    task.failure_reason = str(reason)
    task.last_error = _format_violations(violations)
    task.finished_at = now
    task.lease_expires_at = None
    task.worker_id = ''
    task.save(update_fields=[
        'status', 'manual_review_required', 'failure_reason', 'last_error',
        'finished_at', 'lease_expires_at', 'worker_id', 'updated_at',
    ])
    logger.warning(
        'ReviewTask #%s остановлена до старта: %s (%s)',
        task.pk, task.failure_reason, _format_violations(violations),
    )


@transaction.atomic
def claim_review_task(
    task_id: int,
    *,
    worker_id: str | None = None,
    lease_seconds: int | None = None,
    now=None,
) -> ReviewTask | None:
    """Захватить queued-задачу: queued → running, attempts += 1, аренда.

    Возвращает ``None``, если задачи нет или она не в ``queued`` (значит,
    её уже захватил другой воркер либо она отменена/завершена) — двойного
    выполнения нет. Перед стартом повторно проверяет комплектность и
    валидатор S-13; при нарушении задача переходит в ``failed`` с
    ``manual_review_required=True`` и структурированной причиной
    (``completeness_lost``/``invariant_violation``), исполнитель не
    запускается (``attempts`` не растёт).
    """
    now = now or timezone.now()
    lease_seconds = _lease_seconds(lease_seconds)
    task = (
        ReviewTask.objects.select_for_update()
        .filter(pk=task_id)
        .first()
    )
    if task is None or task.status != ReviewTaskStatus.QUEUED:
        return None
    if task.attempts >= task.max_attempts:
        task.status = ReviewTaskStatus.FAILED
        task.manual_review_required = True
        task.failure_reason = ReviewTaskFailureReason.ATTEMPTS_EXHAUSTED
        task.last_error = 'Лимит попыток исчерпан до захвата задачи; требуется проверка человеком.'
        task.finished_at = now
        task.lease_expires_at = None
        task.worker_id = ''
        task.save(update_fields=[
            'status', 'manual_review_required', 'failure_reason', 'last_error',
            'finished_at', 'lease_expires_at', 'worker_id', 'updated_at',
        ])
        return task
    completeness = collect_completeness_violations(
        document=task.document, version=task.version, issue=task.issue,
    )
    if completeness:
        _stop_task(
            task, reason=ReviewTaskFailureReason.COMPLETENESS_LOST,
            violations=completeness, now=now,
        )
        return task
    violations = validate_review_task(task, lock_position=True)
    if violations:
        _stop_task(
            task, reason=ReviewTaskFailureReason.INVARIANT_VIOLATION,
            violations=violations, now=now,
        )
        return task
    task.status = ReviewTaskStatus.RUNNING
    task.attempts += 1
    task.started_at = task.started_at or now
    task.worker_id = (worker_id or _new_worker_id())[:128]
    task.lease_expires_at = now + timedelta(seconds=lease_seconds)
    task.failure_reason = ''
    task.manual_review_required = False
    task.save(update_fields=[
        'status', 'attempts', 'started_at', 'worker_id', 'lease_expires_at',
        'failure_reason', 'manual_review_required', 'updated_at',
    ])
    return task


def _owned_by_claim(task: ReviewTask, worker_id: str, attempt: int) -> bool:
    return bool(
        worker_id
        and task.status == ReviewTaskStatus.RUNNING
        and task.worker_id == worker_id
        and task.attempts == attempt
    )


@transaction.atomic
def finish_success(task_id: int, *, worker_id: str, attempt: int, now=None) -> ReviewTask | None:
    """Успех попытки: running → done. Чужой/устаревший результат отбрасывается."""
    now = now or timezone.now()
    task = ReviewTask.objects.select_for_update().filter(pk=task_id).first()
    if task is None:
        return None
    if not _owned_by_claim(task, worker_id, attempt):
        logger.warning(
            'ReviewTask #%s: успех попытки %s от %s отброшен (статус %s, попыток %s).',
            task_id, attempt, worker_id, task.status, task.attempts,
        )
        return task
    task.status = ReviewTaskStatus.DONE
    task.finished_at = now
    task.lease_expires_at = None
    task.last_error = ''
    task.failure_reason = ''
    task.manual_review_required = False
    task.save(update_fields=[
        'status', 'finished_at', 'lease_expires_at', 'last_error',
        'failure_reason', 'manual_review_required', 'updated_at',
    ])
    return task


@transaction.atomic
def finish_failure(
    task_id: int,
    *,
    worker_id: str,
    attempt: int,
    error: str = '',
    retryable: bool = True,
    failure_reason=None,
    now=None,
    schedule_retry: bool = True,
) -> ReviewTask | None:
    """Ошибка попытки: повтор в ``queued`` или ``failed`` + ручная проверка.

    Пока ``attempts < max_attempts`` и ошибка повторяемая — задача
    возвращается в ``queued`` (после фиксации транзакции — снова в Celery).
    Лимит исчерпан или ошибка неповторяемая — ``failed``,
    ``manual_review_required=True``, причина в ``failure_reason`` (код) и
    ``last_error`` (текст). Чужой/устаревший результат отбрасывается.
    """
    now = now or timezone.now()
    task = ReviewTask.objects.select_for_update().filter(pk=task_id).first()
    if task is None:
        return None
    if not _owned_by_claim(task, worker_id, attempt):
        logger.warning(
            'ReviewTask #%s: ошибка попытки %s от %s отброшена (статус %s, попыток %s).',
            task_id, attempt, worker_id, task.status, task.attempts,
        )
        return task
    task.last_error = (error or '').strip() or 'Исполнитель завершился с ошибкой без описания.'
    task.lease_expires_at = None
    task.worker_id = ''
    exhausted = retryable and task.attempts >= task.max_attempts
    if (not retryable) or exhausted:
        task.status = ReviewTaskStatus.FAILED
        task.manual_review_required = True
        task.failure_reason = (
            ReviewTaskFailureReason.ATTEMPTS_EXHAUSTED
            if exhausted
            else (failure_reason or ReviewTaskFailureReason.EXECUTION_ERROR)
        )
        task.finished_at = now
        task.save(update_fields=[
            'status', 'manual_review_required', 'failure_reason', 'last_error',
            'finished_at', 'lease_expires_at', 'worker_id', 'updated_at',
        ])
        # S-31a: терминальный стоп задачи останавливает и активный прогон скилла.
        from institute.domain.services.coordinator import fail_runs_for_task
        fail_runs_for_task(
            task, reason=task.failure_reason, error=task.last_error, now=now,
        )
        return task
    task.status = ReviewTaskStatus.QUEUED
    task.manual_review_required = False
    task.failure_reason = failure_reason or ReviewTaskFailureReason.EXECUTION_ERROR
    task.finished_at = None
    task.save(update_fields=[
        'status', 'manual_review_required', 'failure_reason', 'last_error',
        'finished_at', 'lease_expires_at', 'worker_id', 'updated_at',
    ])
    if schedule_retry:
        task_id_to_retry = task.pk
        transaction.on_commit(lambda pk=task_id_to_retry: _schedule_run(pk))
    return task


def process_review_task(
    task_id: int,
    *,
    executor=None,
    worker_id: str | None = None,
    lease_seconds: int | None = None,
    now=None,
) -> ReviewTask | None:
    """Одна попытка исполнения задачи: claim → executor → finish.

    Вход Celery-задачи ``institute.run_review_task``. Исполнитель вызывается
    вне транзакции захвата; любое исключение (кроме ``NonRetryableReviewError``)
    считается повторяемой ошибкой и обрабатывается ``finish_failure``.
    Исполнитель разрешается до ``claim``: ошибка настройки
    (``ImproperlyConfigured``) переводит queued-задачу в ``failed`` +
    ``manual_review_required`` без списания попытки (``attempts`` не растёт).
    """
    if executor is None:
        try:
            executor = get_executor()
        except ImproperlyConfigured as exc:
            logger.error(
                'ReviewTask #%s: исполнитель не настроен (%s) — ручная проверка.',
                task_id, exc,
            )
            return _fail_unconfigured_executor(task_id, exc, now=now)
    task = claim_review_task(
        task_id, worker_id=worker_id, lease_seconds=lease_seconds, now=now,
    )
    if task is None or task.status != ReviewTaskStatus.RUNNING:
        return task
    run = executor
    attempt = task.attempts
    claimed_by = task.worker_id
    try:
        run(task)
    except ManualReviewRequired as exc:
        logger.warning('ReviewTask #%s: требуется проверка человеком: %s', task_id, exc)
        return finish_failure(
            task_id, worker_id=claimed_by, attempt=attempt,
            error=f'{type(exc).__name__}: {exc}',
            retryable=False,
            failure_reason=ReviewTaskFailureReason.MANUAL_REVIEW,
        )
    except NonRetryableReviewError as exc:
        logger.warning('ReviewTask #%s: неисправимая ошибка исполнения: %s', task_id, exc)
        return finish_failure(
            task_id, worker_id=claimed_by, attempt=attempt,
            error=f'{type(exc).__name__}: {exc}',
            retryable=False,
            failure_reason=ReviewTaskFailureReason.EXECUTION_ERROR,
        )
    except Exception as exc:  # noqa: BLE001 — ошибка исполнителя фиксируется в задаче
        logger.exception('ReviewTask #%s: попытка %s завершилась ошибкой', task_id, attempt)
        return finish_failure(
            task_id, worker_id=claimed_by, attempt=attempt,
            error=f'{type(exc).__name__}: {exc}',
            retryable=True,
            failure_reason=ReviewTaskFailureReason.EXECUTION_ERROR,
        )
    return finish_success(task_id, worker_id=claimed_by, attempt=attempt)


def _fail_unconfigured_executor(task_id: int, exc: Exception, *, now=None) -> ReviewTask | None:
    """Ошибка настройки исполнителя до захвата: failed + ручная проверка."""
    now = now or timezone.now()
    with transaction.atomic():
        task = ReviewTask.objects.select_for_update().filter(pk=task_id).first()
        if task is None or task.status != ReviewTaskStatus.QUEUED:
            return None
        task.status = ReviewTaskStatus.FAILED
        task.manual_review_required = True
        task.failure_reason = ReviewTaskFailureReason.EXECUTION_ERROR
        task.last_error = f'ImproperlyConfigured: {exc}'
        task.finished_at = now
        task.lease_expires_at = None
        task.worker_id = ''
        task.save(update_fields=[
            'status', 'manual_review_required', 'failure_reason', 'last_error',
            'finished_at', 'lease_expires_at', 'worker_id', 'updated_at',
        ])
        return task


def extend_lease(
    task_id: int,
    *,
    worker_id: str,
    attempt: int,
    lease_seconds: int | None = None,
    now=None,
) -> bool:
    """Продлить аренду активной попытки (heartbeat для долгих шагов S-31a)."""
    now = now or timezone.now()
    lease_seconds = _lease_seconds(lease_seconds)
    new_expiry = now + timedelta(seconds=lease_seconds)
    updated = ReviewTask.objects.filter(
        pk=task_id,
        status=ReviewTaskStatus.RUNNING,
        worker_id=worker_id,
        attempts=attempt,
    ).update(
        lease_expires_at=new_expiry,
        updated_at=now,
    )
    if updated:
        from institute.domain.services.coordinator import extend_run_lease
        extend_run_lease(task_id, attempt=attempt, lease_expires_at=new_expiry)
    return bool(updated)


# --------------------------------------------------------------------------
# Отмена, восстановление, повторная отправка
# --------------------------------------------------------------------------

@transaction.atomic
def cancel_review_task(
    task_id: int,
    *,
    reason: str = '',
    by: str = '',
    now=None,
) -> ReviewTask:
    """Отменить queued/running задачу: → ``canceled``.

    Отменённая задача не захватывается и не исполняется; результат уже
    запущенной попытки отбрасывается (условный ``finish_*`` видит статус
    ``canceled``). Терминальные ``done``/``failed``/``canceled`` не
    отменяются — ``TaskStateError``.
    """
    now = now or timezone.now()
    task = ReviewTask.objects.select_for_update().filter(pk=task_id).first()
    if task is None:
        raise DispatchError(f'Задача сверки #{task_id} не найдена.', code='task_not_found')
    if task.status not in (ReviewTaskStatus.QUEUED, ReviewTaskStatus.RUNNING):
        raise TaskStateError(task, ReviewTaskStatus.CANCELED)
    note = (reason or '').strip()
    if by:
        note = f'{note} (кто: {by})'.strip()
    task.status = ReviewTaskStatus.CANCELED
    task.finished_at = now
    task.lease_expires_at = None
    task.worker_id = ''
    task.manual_review_required = False
    task.failure_reason = ReviewTaskFailureReason.CANCELED
    task.last_error = note
    task.save(update_fields=[
        'status', 'finished_at', 'lease_expires_at', 'worker_id',
        'manual_review_required', 'failure_reason', 'last_error', 'updated_at',
    ])
    # S-31a: отмена задачи отменяет активный прогон скилла (шаги → canceled).
    from institute.domain.services.coordinator import cancel_runs_for_task
    cancel_runs_for_task(task, reason=note, by='')
    return task


@transaction.atomic
def recover_stale_tasks(
    *,
    now=None,
    limit: int = 100,
    enqueue: bool = True,
) -> RecoveryReport:
    """Восстановить running-задачи с истёкшей арендой (падение воркера).

    Просроченная аренда (или ``NULL`` у running) означает потерю воркера.
    Если попытки остались — задача возвращается в ``queued``
    (``failure_reason='lease_expired'``) и при ``enqueue=True`` повторно
    отправляется в Celery; если ``attempts >= max_attempts`` — ``failed`` +
    ``manual_review_required=True`` + ``attempts_exhausted``. Идемпотентно и
    безопасно при параллельном вызове (блокировка строки + повторная проверка).
    ``ReviewTask``/``Issue``/документы не удаляются и не пересоздаются.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValidationError('limit должен быть целым числом >= 1.')
    now = now or timezone.now()
    stale_ids = list(
        ReviewTask.objects.filter(status=ReviewTaskStatus.RUNNING)
        .filter(Q(lease_expires_at__lt=now) | Q(lease_expires_at__isnull=True))
        .order_by('lease_expires_at', 'pk')
        .values_list('pk', flat=True)[:limit]
    )
    requeued: list[int] = []
    failed: list[int] = []
    for stale_id in stale_ids:
        task = ReviewTask.objects.select_for_update().filter(pk=stale_id).first()
        if task is None or task.status != ReviewTaskStatus.RUNNING:
            continue
        if task.lease_expires_at is not None and task.lease_expires_at >= now:
            continue
        lost_worker = task.worker_id or 'неизвестен'
        task.lease_expires_at = None
        task.worker_id = ''
        if task.attempts >= task.max_attempts:
            task.status = ReviewTaskStatus.FAILED
            task.manual_review_required = True
            task.failure_reason = ReviewTaskFailureReason.ATTEMPTS_EXHAUSTED
            task.finished_at = now
            task.last_error = (
                f'Аренда задачи истекла (воркер {lost_worker} не завершил попытку); '
                'лимит попыток исчерпан — требуется проверка человеком.'
            ).strip()
            task.save(update_fields=[
                'status', 'manual_review_required', 'failure_reason', 'last_error',
                'finished_at', 'lease_expires_at', 'worker_id', 'updated_at',
            ])
            failed.append(stale_id)
            continue
        task.status = ReviewTaskStatus.QUEUED
        task.manual_review_required = False
        task.failure_reason = ReviewTaskFailureReason.LEASE_EXPIRED
        task.finished_at = None
        task.last_error = (
            f'Аренда задачи истекла (воркер {lost_worker} не завершил попытку); '
            'задача возвращена в очередь.'
        )
        task.save(update_fields=[
            'status', 'manual_review_required', 'failure_reason', 'last_error',
            'finished_at', 'lease_expires_at', 'worker_id', 'updated_at',
        ])
        requeued.append(stale_id)
    if enqueue and requeued:
        retry_ids = tuple(requeued)
        transaction.on_commit(
            lambda ids=retry_ids: [_schedule_run(pk) for pk in ids]
        )
    return RecoveryReport(
        requeued=tuple(requeued), failed=tuple(failed), recovered_at=now,
    )


def dispatch_queued_tasks(*, limit: int = 100) -> tuple[int, ...]:
    """Повторно отправить queued-задачи в Celery (потеря сообщения брокера)."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValidationError('limit должен быть целым числом >= 1.')
    ids = tuple(
        ReviewTask.objects.filter(status=ReviewTaskStatus.QUEUED)
        .order_by('created_at', 'pk')
        .values_list('pk', flat=True)[:limit]
    )
    for task_id in ids:
        _schedule_run(task_id)
    return ids


def redispatch_queued_review_tasks(*, limit: int = 100) -> tuple[int, ...]:
    """Beat: повторно отправить queued-задачи, застрявшие с ``enqueue_failed``.

    Берёт только ``status=queued`` и ``failure_reason='enqueue_failed'``
    (обычные queued-задачи не трогает), не более ``limit`` за вызов. Повторная
    ошибка брокера остаётся в задаче (``enqueue_failed`` + ``last_error``);
    успешная отправка снимает причину. Дубли сообщений безопасны: ``claim``
    захватывает строку под блокировкой и второй воркер получает ``None``.
    Частоту ограничивают расписание beat (120 с) и ``limit`` — без шторма.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValidationError('limit должен быть целым числом >= 1.')
    ids = tuple(
        ReviewTask.objects.filter(
            status=ReviewTaskStatus.QUEUED,
            failure_reason=ReviewTaskFailureReason.ENQUEUE_FAILED,
        )
        .order_by('created_at', 'pk')
        .values_list('pk', flat=True)[:limit]
    )
    redispatched: list[int] = []
    for task_id in ids:
        if _schedule_run(task_id):
            redispatched.append(task_id)
    return tuple(redispatched)


def _schedule_run(task_id: int) -> bool:
    """Отправить queued-задачу в Celery; ошибка брокера фиксируется в задаче.

    Возвращает ``True`` при успешной отправке; тогда же снимается прежняя
    причина ``enqueue_failed`` у всё ещё queued-задачи (в eager-режиме задача
    могла уже завершиться — её статус не трогаем).
    """
    from institute.tasks import run_review_task

    try:
        run_review_task.delay(task_id)
    except Exception as exc:  # noqa: BLE001 — брокер недоступен: фиксируем причину
        logger.exception('ReviewTask #%s: не удалось отправить задачу в Celery', task_id)
        ReviewTask.objects.filter(
            pk=task_id, status=ReviewTaskStatus.QUEUED,
        ).update(
            failure_reason=ReviewTaskFailureReason.ENQUEUE_FAILED,
            last_error=f'{type(exc).__name__}: {exc}',
            updated_at=timezone.now(),
        )
        return False
    ReviewTask.objects.filter(
        pk=task_id,
        status=ReviewTaskStatus.QUEUED,
        failure_reason=ReviewTaskFailureReason.ENQUEUE_FAILED,
    ).update(
        failure_reason='',
        last_error='',
        updated_at=timezone.now(),
    )
    return True
