"""Координатор исполнения скиллов (S-31a MVP): FSM, очередь, лимиты, трассы.

Django/Celery, состояние — в БД (``SkillRun``/``SkillRunStep``). Выделенный
Python/asyncio-сервис не используется (это S-31b, позже).

Жизненный цикл ``SkillRun``::

    queued ──claim──▶ running ──все шаги done──▶ done
      │                 ├─ ошибка шага (попытки шага остались) ──▶ повтор шага
      │                 ├─ попытки шага/провайдер/лимит/таймаут/deny ─▶ failed (+manual)
      │                 ├─ аренда истекла (S-14 recover) ──▶ queued (повтор из pending-шагов)
      │                 └─ cancel ──▶ canceled
      └─ cancel ──▶ canceled

Шаги версии скилла копируются в ``SkillRunStep`` при создании прогона
(снимок состава). Перед каждым шагом контекст заново собирается только из
действующей выдачи ``SkillGrant`` (active) утверждённой версии скилла
должности и объявленных скиллом входов (``build_step_context``); неизвестный
шаг/невыданный скилл/инструмент — deny. Детерминированные шаги исполняют
зарегистрированные обработчики (``handlers``), модельные — существующий
конвейер ``ai_checks.domain.llm_journal.complete_and_log`` (LLMProvider +
LLMCallLog + лимиты S-01/S-02) с ``correlation_id`` прогона. Модель —
только ``Position.primary_model`` выданной должности; подмена/тихий fallback
запрещены (несовпадение модели = стоп + ручная проверка).

Интеграция S-14: ``coordinator_executor(task)`` вызывается диспетчером как
executor (настройка ``INSTITUTE_REVIEW_EXECUTOR`` или
``INSTITUTE_COORDINATOR_ENABLED=True`` при пустом executor). S-14 владеет
захватом/арендой ``ReviewTask``; координатор зеркалит аренду прогона на
``lease_expires_at`` задачи. Терминальный успех прогона → диспетчер
завершает задачу ``done``; стоп/ошибка → ``NonRetryableReviewError`` →
задача ``failed`` + ``manual_review_required``. ``Issue``/``Document`` не
изменяются (И1): только собственные таблицы института и журнал LLM.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.module_loading import import_string

from institute.domain import invariants
from institute.domain.invariants import InvariantViolation, ensure_agent_action_allowed
from institute.domain.models import (
    GrantStatus,
    ReviewTask,
    SkillGrant,
    SkillStep,
)
from institute.domain.coordinator_models import (
    SkillRun,
    SkillRunStatus,
    SkillRunStep,
    SkillRunStepStatus,
)
from institute.domain.services.dispatch_checks import (
    _format_violations,
    _lease_seconds,
    _new_worker_id,
    validate_review_task,
)
from institute.domain.services.handlers import get_handler
from institute.domain.services.coordinator_heartbeat import (
    LeaseHeartbeat,
    heartbeat_interval_seconds,
)
from institute.domain.services.coordinator_llm_policy import (
    mark_llm_invocation_started,
    reconcile_stale_llm_step,
)

logger = logging.getLogger(__name__)

DEFAULT_STEP_MAX_ATTEMPTS = 3
DEFAULT_STEP_TIMEOUT_SECONDS = 300

def _step_max_attempts() -> int:
    value = getattr(settings, 'INSTITUTE_COORDINATOR_STEP_MAX_ATTEMPTS', DEFAULT_STEP_MAX_ATTEMPTS)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return DEFAULT_STEP_MAX_ATTEMPTS
    return value


def _step_timeout_seconds() -> int:
    value = getattr(settings, 'INSTITUTE_COORDINATOR_STEP_TIMEOUT_SECONDS', DEFAULT_STEP_TIMEOUT_SECONDS)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return DEFAULT_STEP_TIMEOUT_SECONDS
    return value


def _prompt_version_for_log(prompt_ref: str) -> str:
    """Версия промпта в LLMCallLog (≤50): длинный ref — префикс + sha256, без молчаливого слияния."""
    ref = prompt_ref or ''
    if len(ref) <= 50:
        return ref
    digest = hashlib.sha256(ref.encode('utf-8')).hexdigest()[:16]
    return f'{ref[:33]}:{digest}'



# --------------------------------------------------------------------------
# Владение прогоном/шагом (блокировки БД)
# --------------------------------------------------------------------------

def _owned(run: SkillRun, worker: str, attempt: int) -> bool:
    return bool(
        run.status == SkillRunStatus.RUNNING
        and run.worker_id == worker
        and run.attempts == attempt
    )


def _fail_run_in_tx(run: SkillRun, reason: str, error: str, now) -> None:
    """Стоп прогона (внутри транзакции): failed + ручная проверка, хвост отменяется."""
    run.status = SkillRunStatus.FAILED
    run.manual_review_required = True
    run.failure_reason = (reason or 'failed')[:40]
    run.last_error = (error or '')[:4000]
    run.finished_at = now
    run.lease_expires_at = None
    run.worker_id = ''
    run.save()
    SkillRunStep.objects.filter(
        run=run, status__in=[SkillRunStepStatus.PENDING, SkillRunStepStatus.RUNNING],
    ).update(
        status=SkillRunStepStatus.CANCELED, finished_at=now,
        lease_expires_at=None, worker_id='', updated_at=now,
    )


def _reset_running_steps(run: SkillRun, now) -> bool:
    """Сбросить шаги, оставшиеся running после падения воркера (внутри транзакции).

    Модельный шаг, для которого зафиксировано намерение вызвать LLM
    (``llm_invocation_started_at``), не переисполняется: at-most-once →
    ``failed`` + ручная проверка, журнал вызова (если есть) учитывается один раз.
    """
    steps = list(
        SkillRunStep.objects.select_for_update().filter(
            run=run, status=SkillRunStepStatus.RUNNING,
        ).order_by('order', 'pk')
    )
    fatal: tuple[str, str] | None = None
    for step in steps:
        step.worker_id = ''
        step.lease_expires_at = None
        if step.kind == SkillRunStep.Kind.LLM and step.llm_invocation_started_at is not None:
            reason, error = reconcile_stale_llm_step(run, step)
            step.status = SkillRunStepStatus.FAILED
            step.finished_at = now
            step.stop_reason = reason
            step.error = error[:2000]
            step.save()
            if fatal is None:
                fatal = (reason, f'Шаг {step.step_id}: {error}')
            continue
        if step.attempts >= step.max_attempts:
            step.status = SkillRunStepStatus.FAILED
            step.finished_at = now
            step.stop_reason = 'worker_lost'
            step.error = step.error or 'Попытка шага прервана (потеря воркера), лимит попыток исчерпан.'
            if fatal is None:
                fatal = (
                    'step_attempts_exhausted',
                    f'Шаг {step.step_id}: попытки исчерпаны после потери воркера — требуется проверка человеком.',
                )
        else:
            step.status = SkillRunStepStatus.PENDING
            step.started_at = None
            step.finished_at = None
        step.save()
    if fatal is not None:
        _fail_run_in_tx(run, fatal[0], fatal[1], now)
        return False
    return True


def _claim_run(run_id: int, worker_id: str, lease_until, now) -> SkillRun | None:
    """Захват прогона под блокировкой строки: queued/просроченный running → running."""
    with transaction.atomic():
        run = SkillRun.objects.select_for_update().filter(pk=run_id).first()
        if run is None:
            return None
        if run.status not in (SkillRunStatus.QUEUED, SkillRunStatus.RUNNING):
            return run
        if run.status == SkillRunStatus.RUNNING:
            if run.lease_expires_at is not None and run.lease_expires_at > now:
                return None  # аренда жива — прогон уже исполняется другим воркером
            logger.warning('SkillRun #%s: аренда истекла, перехват воркером %s', run.pk, worker_id)
        if not _reset_running_steps(run, now):
            return run
        run.status = SkillRunStatus.RUNNING
        run.attempts += 1
        run.worker_id = worker_id
        run.lease_expires_at = lease_until
        run.started_at = run.started_at or now
        run.failure_reason = ''
        run.manual_review_required = False
        run.save(update_fields=[
            'status', 'attempts', 'worker_id', 'lease_expires_at', 'started_at',
            'failure_reason', 'manual_review_required', 'updated_at',
        ])
        return run


def _claim_step(run: SkillRun, step: SkillRunStep, worker_id: str, lease_until, now):
    with transaction.atomic():
        fresh = SkillRun.objects.select_for_update().filter(pk=run.pk).first()
        s = SkillRunStep.objects.select_for_update().filter(pk=step.pk).first()
        if fresh is None or s is None or not _owned(fresh, worker_id, run.attempts):
            return None
        if s.status != SkillRunStepStatus.PENDING:
            return None
        s.status = SkillRunStepStatus.RUNNING
        s.attempts += 1
        s.worker_id = worker_id
        s.started_at = now
        s.finished_at = None
        s.lease_expires_at = lease_until
        s.error = ''
        s.stop_reason = ''
        s.save(update_fields=[
            'status', 'attempts', 'worker_id', 'started_at', 'finished_at',
            'lease_expires_at', 'error', 'stop_reason', 'updated_at',
        ])
        return s


def _charge_run(run: SkillRun, log) -> None:
    if log is None:
        return
    run.prompt_tokens = int(run.prompt_tokens or 0) + int(getattr(log, 'prompt_tokens', 0) or 0)
    run.completion_tokens = int(run.completion_tokens or 0) + int(getattr(log, 'completion_tokens', 0) or 0)
    if getattr(log, 'cost_status', '') == 'priced' and getattr(log, 'cost_est', None) is not None:
        run.cost_spent = (run.cost_spent or Decimal('0')) + log.cost_est
    elif getattr(log, 'cost_status', '') == 'unknown':
        run.cost_unknown = True


def _limit_reason(run: SkillRun, now, *, timeout_exceeded: bool = False) -> tuple[str, str] | None:
    if timeout_exceeded:
        return 'step_timeout', f'Шаг превысил лимит длительности ({_step_timeout_seconds()} с) — остановка, требуется проверка человеком.'
    if run.cost_limit is not None:
        if run.cost_unknown:
            return 'cost_unknown', 'Цена вызова неизвестна при заданном лимите стоимости прогона — остановка (И8), без подмены модели.'
        if run.cost_spent is not None and run.cost_spent > run.cost_limit:
            return 'cost_limit_exceeded', f'Израсходовано {run.cost_spent} USD > лимит прогона {run.cost_limit} USD — остановка (И8), требуется проверка человеком.'
    if run.time_limit_seconds and run.started_at:
        elapsed = (now - run.started_at).total_seconds()
        if elapsed > run.time_limit_seconds:
            return 'time_limit_exceeded', f'Длительность прогона {elapsed:.1f} с > лимита {run.time_limit_seconds} с — остановка (И8), требуется проверка человеком.'
    return None


def _complete_step_ok(
    run_id: int, step_pk: int, worker_id: str, attempt: int, *, now,
    fields: dict | None, output: dict, charge=None, timeout_exceeded: bool = False,
) -> SkillRun:
    with transaction.atomic():
        run = SkillRun.objects.select_for_update().get(pk=run_id)
        step = SkillRunStep.objects.select_for_update().get(pk=step_pk)
        if not _owned(run, worker_id, attempt) or step.run_id != run.pk or step.status != SkillRunStepStatus.RUNNING or step.worker_id != worker_id:
            logger.warning('SkillRun #%s: результат шага %s отброшен (владение потеряно).', run_id, step.step_id)
            return run
        for name, value in (fields or {}).items():
            setattr(step, name, value)
        step.status = SkillRunStepStatus.DONE
        step.worker_id = ''
        step.lease_expires_at = None
        step.finished_at = now
        step.output = output or {}
        step.stop_reason = ''
        step.error = ''
        step.save()
        _charge_run(run, charge)
        reason = _limit_reason(run, now, timeout_exceeded=timeout_exceeded)
        if reason is not None:
            _fail_run_in_tx(run, reason[0], reason[1], now)
        else:
            run.save(update_fields=[
                'prompt_tokens', 'completion_tokens', 'cost_spent', 'cost_unknown', 'updated_at',
            ])
        return run


def _record_step_fail(
    run_id: int, step_pk: int, worker_id: str, attempt: int, *, now,
    retryable: bool, reason: str, error: str, fields: dict | None = None, charge=None,
) -> SkillRun:
    with transaction.atomic():
        run = SkillRun.objects.select_for_update().get(pk=run_id)
        step = SkillRunStep.objects.select_for_update().get(pk=step_pk)
        if not _owned(run, worker_id, attempt) or step.run_id != run.pk or step.status != SkillRunStepStatus.RUNNING or step.worker_id != worker_id:
            logger.warning('SkillRun #%s: ошибка шага %s отброшена (владение потеряно).', run_id, step.step_id)
            return run
        for name, value in (fields or {}).items():
            setattr(step, name, value)
        step.error = (error or '')[:2000]
        step.stop_reason = (reason or '')[:32]
        step.worker_id = ''
        step.lease_expires_at = None
        _charge_run(run, charge)
        if retryable and step.attempts < step.max_attempts:
            step.status = SkillRunStepStatus.PENDING
            step.started_at = None
            step.finished_at = None
            step.save()
            run.save(update_fields=[
                'prompt_tokens', 'completion_tokens', 'cost_spent', 'cost_unknown', 'updated_at',
            ])
            return run
        step.status = SkillRunStepStatus.FAILED
        step.finished_at = now
        step.save()
        _fail_run_in_tx(
            run, (reason or 'step_failed')[:40],
            (error or '')[:4000] or f'Шаг {step.step_id} остановлен — требуется проверка человеком.', now,
        )
        return run


# --------------------------------------------------------------------------
# Исполнение шагов
# --------------------------------------------------------------------------

def _llm_step_fields(log) -> dict:
    if log is None:
        return {}
    return {
        'model': (getattr(log, 'model', '') or '')[:128],
        'provider': (getattr(log, 'provider', '') or '')[:50],
        'prompt_tokens': int(getattr(log, 'prompt_tokens', 0) or 0),
        'completion_tokens': int(getattr(log, 'completion_tokens', 0) or 0),
        'cost_est': getattr(log, 'cost_est', None),
        'cost_status': getattr(log, 'cost_status', '') or '',
        'latency_ms': getattr(log, 'latency_ms', None),
        'llm_call': log,
    }


def _resolve_provider(expected_model: str, company_id):
    """LLMProvider: фабрика из настройки (тесты/адаптеры) или штатная S-01."""
    path = getattr(settings, 'INSTITUTE_LLM_PROVIDER_FACTORY', '')
    if isinstance(path, str) and path.strip():
        factory = import_string(path.strip())
    else:
        from ai_checks.adapters.llm_http import get_llm_provider as factory
    return factory(model=expected_model, company=company_id)


def _build_messages(ctx: dict) -> list[dict]:
    step = ctx['step']
    skill = ctx['skill']
    system = (
        f"Утверждённый скилл {skill['code']} v{skill['version']}, шаг {step['step_id']} "
        f"(версия промпта: {step['prompt_ref']}). Используй только переданный контекст."
    )
    if step.get('description'):
        system += '\n' + step['description']
    payload = {'inputs': ctx.get('inputs', {}), 'previous_outputs': ctx.get('previous_outputs', {})}
    return [
        {'role': 'system', 'content': system},
        {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)},
    ]


def _execute_deterministic(run, step, worker, attempt, ctx, now_fn, step_timeout, heartbeat=None):
    if heartbeat is not None and heartbeat.lost:
        return None  # владение потеряно — не начинаем и не пишем результат
    handler = get_handler(step.action)
    if handler is None:
        return _record_step_fail(
            run.pk, step.pk, worker, attempt, now=now_fn(), retryable=False,
            reason='handler_not_found',
            error=f'Шаг {step.step_id}: обработчик действия {step.action!r} не зарегистрирован — deny.',
        )
    action = 'call_tool' if (step.skill_step.tools or []) else 'propose_artifact'
    try:
        ensure_agent_action_allowed(action)
    except InvariantViolation as exc:
        return _record_step_fail(
            run.pk, step.pk, worker, attempt, now=now_fn(), retryable=False,
            reason='invariant_violation', error=str(exc),
        )
    try:
        result = handler(ctx)
    except Exception as exc:  # noqa: BLE001 — ошибка handler фиксируется в трассе шага
        if heartbeat is not None and not heartbeat.confirm_alive():
            return None
        logger.exception('SkillRun #%s: handler шага %s упал', run.pk, step.step_id)
        return _record_step_fail(
            run.pk, step.pk, worker, attempt, now=now_fn(), retryable=True,
            reason='handler_error', error=f'{type(exc).__name__}: {exc}',
        )
    if heartbeat is not None and not heartbeat.confirm_alive():
        return None  # результат не фиксируем: аренда/владение потеряны
    if result is None:
        result = {}
    valid = isinstance(result, dict)
    if valid:
        try:
            json.dumps(result, allow_nan=False)
        except (TypeError, ValueError):
            valid = False
    if not valid:
        return _record_step_fail(
            run.pk, step.pk, worker, attempt, now=now_fn(), retryable=False,
            reason='handler_invalid_output',
            error=f'Шаг {step.step_id}: обработчик вернул не JSON-объект.',
        )
    now = now_fn()
    elapsed = (now - step.started_at).total_seconds() if step.started_at else 0.0
    if heartbeat is not None and not heartbeat.confirm_alive():
        return None
    return _complete_step_ok(
        run.pk, step.pk, worker, attempt, now=now,
        fields={'latency_ms': max(int(elapsed * 1000), 0)},
        output=result, timeout_exceeded=elapsed > step_timeout,
    )


def _execute_llm(run, step, worker, attempt, ctx, now_fn, step_timeout, heartbeat=None):
    from ai_checks.domain import llm_journal
    from ai_checks.domain.models import LLMCallLog

    if heartbeat is not None and heartbeat.lost:
        return None
    expected = (ctx.get('model') or '').strip()
    if not expected:
        return _record_step_fail(
            run.pk, step.pk, worker, attempt, now=now_fn(), retryable=False,
            reason='model_missing', error='У должности не задана основная модель (И4).',
        )
    try:
        ensure_agent_action_allowed('use_llm')
    except InvariantViolation as exc:
        return _record_step_fail(
            run.pk, step.pk, worker, attempt, now=now_fn(), retryable=False,
            reason='invariant_violation', error=str(exc),
        )
    task = ReviewTask.objects.select_related('document__project').get(pk=run.task_id)
    company_id = task.document.project.company_id if task.version_id else None
    try:
        provider = _resolve_provider(expected, company_id)
    except Exception as exc:  # noqa: BLE001 — конфигурация провайдера
        return _record_step_fail(
            run.pk, step.pk, worker, attempt, now=now_fn(), retryable=False,
            reason='provider_unavailable', error=f'{type(exc).__name__}: {exc}',
        )
    if provider is None:
        return _record_step_fail(
            run.pk, step.pk, worker, attempt, now=now_fn(), retryable=False,
            reason='model_unavailable', error='LLMProvider не доступен — тихий fallback запрещён.',
        )
    provider_model = (getattr(provider, 'model', '') or '').strip()
    if provider_model != expected:
        return _record_step_fail(
            run.pk, step.pk, worker, attempt, now=now_fn(), retryable=False,
            reason='model_mismatch',
            error=f'Провайдер {getattr(provider, "name", "?")!r} вернёт модель {provider_model!r} вместо назначенной {expected!r} — подмена модели запрещена.',
        )
    # At-most-once: durable-намерение ДО обращения к провайдеру. Если маркер
    # не записан (владение потеряно/вызов уже начинался) — провайдер не зовём.
    if heartbeat is not None and heartbeat.lost:
        return None
    if not mark_llm_invocation_started(run, step, worker, attempt, now_fn()):
        return None
    log, response, violation, error = llm_journal.complete_and_log(
        provider,
        _build_messages(ctx),
        purpose=LLMCallLog.Purpose.SKILL_STEP,
        prompt_version=_prompt_version_for_log(step.prompt_ref),
        model_arg=expected,
        company_id=company_id,
        correlation_id=run.correlation_id,
    )
    if heartbeat is not None and not heartbeat.confirm_alive():
        return None  # результат отброшен; намерение в БД → recovery не повторит вызов
    now = now_fn()
    elapsed = (now - step.started_at).total_seconds() if step.started_at else 0.0
    base = _llm_step_fields(log)
    if violation is not None:
        fields = dict(base)
        fields['error'] = violation.message[:1000]
        fields['stop_reason'] = violation.code
        return _record_step_fail(
            run.pk, step.pk, worker, attempt, now=now, retryable=False,
            reason=violation.code, error=f'Лимит: {violation.message}', fields=fields, charge=log,
        )
    if error is not None:
        fields = dict(base)
        fields['error'] = f'{type(error).__name__}: {error}'[:1000]
        fields['stop_reason'] = 'provider_error'
        # Вызов уже ушёл провайдеру: исход неопределён/ошибка → только ручная
        # проверка, без автоматического повторного платного вызова.
        return _record_step_fail(
            run.pk, step.pk, worker, attempt, now=now, retryable=False,
            reason='provider_error', error=fields['error'], fields=fields, charge=log,
        )
    actual = (getattr(response, 'model', '') or '').strip()
    if actual != expected:
        fields = dict(base)
        if actual:
            fields['error'] = f'Ответ получен от модели {actual!r} вместо назначенной {expected!r} — подмена запрещена.'
        else:
            fields['error'] = f'Ответ получен без указания модели (пусто) вместо назначенной {expected!r} — подмена/непрозрачный ответ запрещены.'
        fields['stop_reason'] = 'model_mismatch'
        return _record_step_fail(
            run.pk, step.pk, worker, attempt, now=now, retryable=False,
            reason='model_mismatch', error=fields['error'], fields=fields, charge=log,
        )
    text = getattr(response, 'text', '') or ''
    output = {'sha256': hashlib.sha256(text.encode('utf-8')).hexdigest(), 'length': len(text)}
    return _complete_step_ok(
        run.pk, step.pk, worker, attempt, now=now, fields=base, output=output,
        charge=log, timeout_exceeded=elapsed > step_timeout,
    )


def _finish_run_success(run_id: int, worker: str, attempt: int, now_fn) -> SkillRun:
    with transaction.atomic():
        run = SkillRun.objects.select_for_update().select_related('position', 'skill').get(pk=run_id)
        if not _owned(run, worker, attempt):
            return run
        steps = list(SkillRunStep.objects.filter(run=run).order_by('order', 'pk'))
        if not steps or any(s.status != SkillRunStepStatus.DONE for s in steps):
            _fail_run_in_tx(run, 'internal_error', 'Не все шаги завершены при подведении итога прогона.', now_fn())
            return run
        now = now_fn()
        run.status = SkillRunStatus.DONE
        run.finished_at = now
        run.lease_expires_at = None
        run.worker_id = ''
        run.manual_review_required = False
        run.failure_reason = ''
        run.last_error = ''
        run.artifact = {
            'contract': 'skill_run.v1',
            'run_id': run.pk,
            'task_id': run.task_id,
            'correlation_id': run.correlation_id,
            'position_code': run.position.code,
            'skill': f'{run.skill.code}@v{run.skill.version}',
            'steps': [
                {
                    'step_id': s.step_id, 'kind': s.kind, 'action': s.action,
                    'prompt_ref': s.prompt_ref, 'status': s.status, 'attempts': s.attempts,
                    'model': s.model, 'provider': s.provider,
                    'prompt_tokens': s.prompt_tokens, 'completion_tokens': s.completion_tokens,
                    'cost_est': None if s.cost_est is None else str(s.cost_est),
                    'cost_status': s.cost_status, 'latency_ms': s.latency_ms,
                    'llm_call_id': s.llm_call_id, 'output': s.output,
                }
                for s in steps
            ],
            'totals': {
                'prompt_tokens': run.prompt_tokens, 'completion_tokens': run.completion_tokens,
                'cost_spent': str(run.cost_spent), 'cost_unknown': run.cost_unknown,
            },
        }
        run.save()
        return run


def process_skill_run(
    run_id: int, *, worker_id: str | None = None, lease_seconds: int | None = None,
    lease_expires_at=None, now_fn=None, task_claim: tuple[int, str, int] | None = None,
) -> SkillRun | None:
    """Одна попытка продвинуть прогон: захват → шаги по порядку → итог.

    Захват под ``SELECT ... FOR UPDATE``: живая аренда → ``None`` (двойного
    исполнения нет); просроченная аренда running-прогона → перехват с
    повторным исполнением только незавершённых шагов. ``lease_expires_at``
    (аренда ReviewTask) зеркалится в аренду прогона/шагов.

    Пока исполняется handler/LLM-шаг, фоновый ``LeaseHeartbeat`` продлевает
    аренду прогона/шагов, а при ``task_claim=(task_id, worker_id, attempt)``
    также аренду ``ReviewTask``. Потеря владения (``lost``) останавливает
    исполнение без записи результата; поток всегда останавливается в ``finally``.
    """
    now_fn = now_fn or timezone.now
    lease = _lease_seconds(lease_seconds)
    worker = (worker_id or _new_worker_id())[:128]
    now = now_fn()
    lease_until = lease_expires_at or (now + timedelta(seconds=lease))
    run = _claim_run(run_id, worker, lease_until, now)
    if run is None or run.status != SkillRunStatus.RUNNING:
        return run
    attempt = run.attempts
    step_timeout = _step_timeout_seconds()
    lease_ttl = float(lease)
    if lease_expires_at is not None:
        lease_ttl = max((lease_expires_at - now).total_seconds(), 1.0)
    heartbeat = LeaseHeartbeat(
        run_id=run.pk, run_worker=worker, run_attempt=attempt,
        lease_seconds=lease_ttl, interval_seconds=heartbeat_interval_seconds(lease_ttl),
        task_claim=task_claim,
    ).start()
    try:
        while True:
            run = SkillRun.objects.filter(pk=run_id).first()
            if run is None or not _owned(run, worker, attempt) or heartbeat.lost:
                return run
            now = now_fn()
            reason = _limit_reason(run, now)
            if reason is not None:
                with transaction.atomic():
                    locked = SkillRun.objects.select_for_update().get(pk=run_id)
                    if _owned(locked, worker, attempt):
                        _fail_run_in_tx(locked, reason[0], reason[1], now)
                        return locked
                continue
            step = (
                SkillRunStep.objects.filter(run=run, status=SkillRunStepStatus.PENDING)
                .select_related('skill_step').order_by('order', 'pk').first()
            )
            if step is None:
                return _finish_run_success(run_id, worker, attempt, now_fn)
            lease_until = now + timedelta(seconds=lease_ttl)
            claimed = _claim_step(run, step, worker, lease_until, now)
            if claimed is None:
                continue
            try:
                violations = validate_review_task(run.task)
            except Exception as exc:  # noqa: BLE001 — сбой проверки = стоп, не исполняем шаг
                logger.exception('SkillRun #%s: проверка инвариантов перед шагом %s упала', run_id, step.step_id)
                if not heartbeat.lost:
                    _record_step_fail(
                        run_id, claimed.pk, worker, attempt, now=now_fn(), retryable=False,
                        reason='internal_error', error=f'{type(exc).__name__}: {exc}',
                    )
                continue
            if violations:
                _record_step_fail(
                    run_id, claimed.pk, worker, attempt, now=now_fn(), retryable=False,
                    reason='invariant_violation', error=_format_violations(violations),
                )
                continue
            try:
                ctx = build_step_context(run, claimed.step_id)
            except CoordinatorDenied as exc:
                _record_step_fail(
                    run_id, claimed.pk, worker, attempt, now=now_fn(), retryable=False,
                    reason='denied', error=f'{exc.code}: {exc.message}',
                )
                continue
            ctx['previous_outputs'] = {
                s.step_id: s.output
                for s in SkillRunStep.objects.filter(run=run, status=SkillRunStepStatus.DONE).order_by('order', 'pk')
            }
            if claimed.kind == SkillRunStep.Kind.DETERMINISTIC:
                _execute_deterministic(
                    run, claimed, worker, attempt, ctx, now_fn, step_timeout, heartbeat=heartbeat,
                )
            elif claimed.kind == SkillRunStep.Kind.LLM:
                _execute_llm(
                    run, claimed, worker, attempt, ctx, now_fn, step_timeout, heartbeat=heartbeat,
                )
            else:
                _record_step_fail(
                    run_id, claimed.pk, worker, attempt, now=now_fn(), retryable=False,
                    reason='denied', error=f'Неизвестный вид шага {claimed.kind!r} — deny.',
                )
            if heartbeat.lost:
                return SkillRun.objects.filter(pk=run_id).first()
    finally:
        heartbeat.stop()


# --------------------------------------------------------------------------
# Создание прогона и интеграция с S-14
# --------------------------------------------------------------------------

def _get_or_create_run(task: ReviewTask) -> SkillRun:
    from institute.domain.services.dispatcher import NonRetryableReviewError

    with transaction.atomic():
        # Без select_related: nullable-FK outer join несовместим с FOR UPDATE в PostgreSQL.
        locked_task = ReviewTask.objects.select_for_update().filter(pk=task.pk).first()
        if locked_task is None:
            raise NonRetryableReviewError(f'ReviewTask #{task.pk} не найдена.')
        existing = SkillRun.objects.filter(task_id=locked_task.pk).order_by('pk').first()
        if existing is not None:
            return existing
        violations = validate_review_task(locked_task)
        if violations:
            raise NonRetryableReviewError('Нарушение инвариантов перед прогоном: ' + _format_violations(violations))
        position = locked_task.position
        skill = locked_task.skill
        if position is None or skill is None:
            raise NonRetryableReviewError('У задачи не заданы должность/версия скилла.')
        grant = SkillGrant.objects.filter(
            position=position, skill=skill, status=GrantStatus.ACTIVE,
        ).first()
        if grant is None:
            raise NonRetryableReviewError('Нет действующей (active) выдачи этой версии скилла должности (И6).')
        if getattr(settings, 'INSTITUTE_ROUTE_ENFORCEMENT', False):
            # S-36 (opt-in): маршрут задачи строится из действующих звеньев
            # (человек + агент + объект); нет маршрута/должность-выдача вне
            # маршрута — стоп с ручной проверкой, без молчаливого fallback.
            from institute.domain.services.links import (
                RouteNotFound,
                assert_task_route_allows,
            )

            try:
                assert_task_route_allows(locked_task, position=position, grant=grant)
            except RouteNotFound as exc:
                raise NonRetryableReviewError(
                    f'Маршрут задачи из звеньев не подтверждает исполнение (S-36): {exc}'
                ) from exc
        cost_limit = locked_task.cost_limit if locked_task.cost_limit is not None else position.task_cost_limit
        time_limit = locked_task.time_limit_seconds if locked_task.time_limit_seconds is not None else position.task_time_limit_seconds
        run = SkillRun.objects.create(
            task=locked_task, position=position, skill=skill, grant=grant,
            correlation_id=str(uuid.uuid4()), cost_limit=cost_limit, time_limit_seconds=time_limit,
        )
        skill_steps = list(SkillStep.objects.filter(skill=skill).order_by('order', 'pk'))
        if not skill_steps:
            raise NonRetryableReviewError('У версии скилла нет шагов (И4).')
        max_attempts = _step_max_attempts()
        SkillRunStep.objects.bulk_create([
            SkillRunStep(
                run=run, skill_step=s, step_id=s.step_id, order=s.order, kind=s.kind,
                action=s.action or '', prompt_ref=s.prompt_ref or '',
                max_attempts=max_attempts, correlation_id=run.correlation_id,
            )
            for s in skill_steps
        ])
        return run


def coordinator_executor(task: ReviewTask) -> None:
    """Executor для S-14: довести SkillRun задачи до терминального статуса.

    Успех (``done``) → возврат без исключения (диспетчер завершит задачу).
    Стоп/ошибка/отмена прогона → ``NonRetryableReviewError`` (задача
    ``failed`` + ручная проверка). Активная аренда чужого воркера →
    ``ReviewExecutionError`` (повтор по правилам S-14).
    """
    from institute.domain.services.dispatcher import (
        NonRetryableReviewError, ReviewExecutionError,
    )

    try:
        run = _get_or_create_run(task)
    except NonRetryableReviewError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ReviewExecutionError(f'Не удалось подготовить прогон: {type(exc).__name__}: {exc}') from exc
    if run.status == SkillRunStatus.DONE:
        return None
    if run.status in (SkillRunStatus.FAILED, SkillRunStatus.CANCELED):
        raise NonRetryableReviewError(
            f'SkillRun #{run.pk} уже остановлен ({run.status}: {run.failure_reason}) — требуется проверка человеком.'
        )
    worker = f'task:{task.pk}:attempt:{task.attempts}'[:128]
    task_claim = (task.pk, task.worker_id, task.attempts) if task.worker_id else None
    result = process_skill_run(
        run.pk, worker_id=worker, lease_expires_at=getattr(task, 'lease_expires_at', None),
        task_claim=task_claim,
    )
    if result is None:
        raise ReviewExecutionError('SkillRun уже исполняется другим воркером (аренда жива).')
    if result.status == SkillRunStatus.DONE:
        return None
    if result.status == SkillRunStatus.FAILED:
        raise NonRetryableReviewError(
            f'SkillRun #{run.pk} остановлен: {result.failure_reason}: {result.last_error}'[:1000]
        )
    if result.status == SkillRunStatus.CANCELED:
        raise NonRetryableReviewError(f'SkillRun #{run.pk} отменён.')
    raise ReviewExecutionError('SkillRun не завершён за попытку.')


from institute.domain.services.coordinator_context import (  # noqa: E402 — реэкспорт API
    CoordinatorDenied,
    build_step_context,
)
from institute.domain.services.coordinator_recovery import (  # noqa: E402 — реэкспорт API
    RunRecoveryReport,
    cancel_runs_for_task,
    cancel_skill_run,
    extend_run_lease,
    fail_runs_for_task,
    recover_stale_runs,
)
