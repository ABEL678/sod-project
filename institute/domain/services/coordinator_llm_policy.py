"""Политика at-most-once для платного модельного шага (S-31a, MAJOR-3).

Перед вызовом провайдера в ``SkillRunStep.llm_invocation_started_at``
durable фиксируется намерение вызвать модель (в той же строке шага уже есть
номер попытки ``attempts`` — это и есть attempt id). После этого автоматический
повтор платного вызова запрещён: падение воркера после записи
``LLMCallLog(ok)``, но до фиксации ``SkillRunStep.done``, либо неопределённый
исход вызова переводят шаг и прогон в ``failed`` + ``manual_review_required``
с явной причиной. Сырой ответ модели по-прежнему не хранится (FR-9).

Если журнал ``LLMCallLog`` уже содержит запись этого вызова, она
привязывается к шагу и ровно один раз учитывается в итогах прогона.
"""

from __future__ import annotations

from django.db import transaction

from institute.domain.coordinator_models import (
    SkillRun,
    SkillRunStatus,
    SkillRunStep,
    SkillRunStepStatus,
)

LLM_RESULT_LOST = 'llm_result_lost'
LLM_OUTCOME_UNKNOWN = 'llm_outcome_unknown'


def mark_llm_invocation_started(run, step, worker_id: str, attempt: int, now) -> bool:
    """Durable-маркер намерения вызвать LLM (до обращения к провайдеру)."""
    with transaction.atomic():
        fresh = SkillRun.objects.select_for_update().filter(pk=run.pk).first()
        current = SkillRunStep.objects.select_for_update().filter(pk=step.pk).first()
        if fresh is None or current is None:
            return False
        if not (
            fresh.status == SkillRunStatus.RUNNING
            and fresh.worker_id == worker_id
            and fresh.attempts == attempt
        ):
            return False
        if (
            current.run_id != fresh.pk
            or current.status != SkillRunStepStatus.RUNNING
            or current.worker_id != worker_id
            or current.llm_invocation_started_at is not None
        ):
            return False
        current.llm_invocation_started_at = now
        current.save(update_fields=['llm_invocation_started_at', 'updated_at'])
        return True


def _find_invocation_log(run, step):
    """Не привязанная к шагам прогона запись журнала этого вызова (если есть)."""
    from ai_checks.domain.models import LLMCallLog

    linked = SkillRunStep.objects.filter(
        run_id=run.pk, llm_call__isnull=False,
    ).values_list('llm_call_id', flat=True)
    return (
        LLMCallLog.objects.filter(
            correlation_id=run.correlation_id,
            purpose=LLMCallLog.Purpose.SKILL_STEP,
        )
        .exclude(pk__in=linked)
        .order_by('-pk')
        .first()
    )


def reconcile_stale_llm_step(run, step) -> tuple[str, str]:
    """Шаг с зафиксированным намерением не переисполняется; учесть вызов один раз.

    Мутирует ``step`` (поля трассы/статус) и ``run`` (агрегаты стоимости);
    сохранение выполняет вызывающий код в своей транзакции.
    """
    from ai_checks.domain.models import LLMCallLog
    from institute.domain.services.coordinator import _charge_run, _llm_step_fields

    log = _find_invocation_log(run, step)
    if log is not None:
        for name, value in _llm_step_fields(log).items():
            setattr(step, name, value)
        _charge_run(run, log)
        if getattr(log, 'status', '') in (LLMCallLog.Status.OK, LLMCallLog.Status.STOPPED):
            reason = LLM_RESULT_LOST
            error = (
                f'Платный вызов LLM уже выполнен (журнал #{log.pk}, статус {log.status}), '
                'но результат шага не зафиксирован до потери воркера. Повторный вызов '
                'запрещён политикой at-most-once — требуется проверка человеком.'
            )
        else:
            reason = LLM_OUTCOME_UNKNOWN
            error = (
                f'Вызов LLM завершился ошибкой/неопределённо (журнал #{log.pk}, статус '
                f'{log.status!r}); результат шага не зафиксирован. Повторный платный '
                'вызов запрещён политикой at-most-once — требуется проверка человеком.'
            )
    else:
        reason = LLM_OUTCOME_UNKNOWN
        error = (
            'Вызов LLM был начат (намерение зафиксировано до обращения к провайдеру), '
            'но запись журнала и результат шага не найдены. Исход неизвестен; '
            'повторный платный вызов запрещён политикой at-most-once — требуется '
            'проверка человеком.'
        )
    return reason, error
