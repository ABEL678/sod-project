"""Исполнение запуска: тонкий драйвер поверх доменного рантайма (волна 5B).

Доменной логики здесь нет: переходы — ``domain.runtime.transition`` и
``STATUS_BY_KIND``, решения — движок; сервис только связывает движок с БД,
адаптерами LLM/инструментов и Celery. После каждого ``engine.step(state)``
в одной транзакции (под ``select_for_update`` строки запуска) пишутся события
шага с монотонным ``seq`` и чекпоинт ``AgentRun.state``/поля запуска.

Fencing (исправление по финальному ревью): при захвате запуска в
``state['execution_token']`` пишется уникальный токен исполнения (служебный
ключ чекпоинта, доменный рантайм его не видит). Повторная доставка задачи
при свежем ``heartbeat_at`` — no-op; ``running`` с устаревшим heartbeat
перехватывается с новым токеном. ``_checkpoint``/``_fail_run`` сверяют токен
под блокировкой: шаг старого воркера отбрасывается без записи событий,
спанов и состояния. Обёртки ``llm_call``/``tool_call`` продлевают heartbeat
до и после внешнего вызова (только если запуск всё ещё ``running`` и токен
совпадает) — долгий шаг не признаётся ``worker_lost``.
"""

from __future__ import annotations

import json
import uuid
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from agent_builder.adapters import llm as llm_adapter
from agent_builder.adapters.tools.registry import ToolRegistry, build_default_tools
from agent_builder.domain.masking import mask_secrets
from agent_builder.domain.runtime import (
    STATUS_BY_KIND,
    TERMINAL_STATUSES,
    ExecutionContextError,
    GraphRuntimeError,
    InvalidTransition,
    RuntimeEngine,
    StateError,
    state_from_json,
    state_to_json,
    transition,
)
from agent_builder.models import AgentRun
from agent_builder.ports.tool import ToolResult

from .audit import record_guardrail_audit
from .events import append_events
from .finalize import decimal_or_none, finalize_run
from .hitl_approvals import resolve_run_approval
from .spans import record_step_spans
from .sweep import heartbeat_timeout_seconds

__all__ = ['execute_run']

MAX_TOOL_ERROR = 300
EXECUTION_TOKEN_KEY = 'execution_token'
_TERMINAL = frozenset(TERMINAL_STATUSES)


class StaleExecution(Exception):
    """Воркер потерял владение запуском: токен перехвачен или запуск завершён."""


def _execution_token(state):
    """Токен исполнения из ``AgentRun.state`` (``None``, если его нет)."""
    if not isinstance(state, dict):
        return None
    return state.get(EXECUTION_TOKEN_KEY)


def _runtime_state(state):
    """Чекпоинт рантайма без служебного ключа токена исполнения."""
    if not isinstance(state, dict):
        return {}
    return {key: value for key, value in state.items() if key != EXECUTION_TOKEN_KEY}


def _with_token(state, token):
    """Копия состояния с токеном исполнения (для записи в ``AgentRun.state``)."""
    result = dict(state) if isinstance(state, dict) else {}
    result[EXECUTION_TOKEN_KEY] = token
    return result


def execute_run(run_id):
    """Выполнить запуск: шаги движка с чекпоинтом после каждого шага.

    Идемпотентно по статусу: терминальный или ``paused_human`` запуск не
    исполняется (пауза возобновляется только ``resume_run``). Запуск,
    уже исполняемый другим воркером (свежий heartbeat), не трогается; шаги
    выполняются только под выданным при захвате токеном. Возвращает свежий
    ``AgentRun`` или ``None``, если запуска нет.
    """
    claimed = _claim(run_id)
    if claimed is None:
        return AgentRun.objects.filter(pk=run_id).first()
    run, graph_json, token = claimed
    if graph_json is None:
        return run
    try:
        engine = _build_engine(run, graph_json, token)
    except GraphRuntimeError as exc:
        return _fail_run(run.pk, exc.code, exc.message, token)
    except ExecutionContextError as exc:
        return _fail_run(run.pk, 'invalid_context', str(exc), token)
    runtime_state = _runtime_state(run.state)
    if runtime_state:
        try:
            state = state_from_json(json.dumps(runtime_state, default=str))
        except StateError as exc:
            return _fail_run(run.pk, 'invalid_state', str(exc), token)
        if state.get('status') != 'running':
            return _fail_run(
                run.pk, 'invalid_state', 'Чекпоинт не в состоянии running.', token,
            )
    else:
        state = engine.start(run.input)
    while True:
        fresh = (
            AgentRun.objects.filter(pk=run.pk)
            .values_list('status', 'cancel_requested', 'state').first()
        )
        if fresh is None:
            break
        status, cancel_requested, stored_state = fresh
        # Кооперативная отмена: статус/cancel_requested проверяются ПЕРЕД
        # каждым шагом — новые вызовы LLM/инструментов не инициируются.
        if cancel_requested or status != 'running':
            break
        # Fencing: запуск мог быть перехвачен другим воркером — тогда этот
        # воркер не инициирует шаги и не пишет чекпоинт.
        if _execution_token(stored_state) != token:
            break
        try:
            outcome = engine.step(state)
        except StaleExecution:
            break
        except (StateError, InvalidTransition) as exc:
            return _fail_run(run.pk, 'invalid_state', str(exc), token)
        saved = _checkpoint(run.pk, outcome, token)
        if saved is None:
            break
        if outcome.kind != 'continue':
            break
        state = outcome.state
    return AgentRun.objects.filter(pk=run.pk).first()


def _claim(run_id):
    """Захватить запуск под блокировкой строки; вернуть ``(run, graph_json, token)``.

    * ``queued`` → ``running`` (первый захват);
    * ``running`` → захват только при устаревшем ``heartbeat_at`` (порог
      ``worker_lost`` сторожа) — восстановление после мёртвого воркера; при
      свежем heartbeat это чужой активный воркер → no-op без шагов;
    * терминальный/``paused_human``/отмена → no-op (``token=None``).

    Каждому захвату выдаётся новый UUID-токен в ``state['execution_token']``;
    ``started_at`` и ``heartbeat_at`` обновляются.
    """
    with transaction.atomic():
        run = (
            AgentRun.objects.select_for_update(of=('self',))
            .select_related('graph_version', 'company', 'project', 'created_by')
            .filter(pk=run_id).first()
        )
        if run is None:
            return None
        if run.status in _TERMINAL or run.status == 'paused_human':
            return run, None, None
        now = timezone.now()
        if run.cancel_requested:
            finalize_run(
                run, target='cancelled', now=now, mark_cancel=True,
                extra_payload={'reason': 'cancel_requested'},
            )
            return run, None, None
        if run.status == 'queued':
            run.status = transition('queued', 'running')
        elif run.status == 'running':
            if _execution_token(run.state) is not None:
                # Владелец уже есть: перехват только при устаревшем heartbeat.
                reference = run.heartbeat_at or run.started_at or run.created_at
                threshold = now - timedelta(seconds=heartbeat_timeout_seconds())
                if reference is not None and reference >= threshold:
                    # Чужой активный воркер: heartbeat свежий — исполнение не наше.
                    return run, None, None
                # heartbeat устарел — перехват с новым токеном (ниже).
            # Без токена (возобновлён resume_run / унаследован) — захват разрешён.
        else:
            return run, None, None
        token = uuid.uuid4().hex
        run.state = _with_token(run.state, token)
        run.started_at = run.started_at or now
        run.heartbeat_at = now
        graph_version = run.graph_version
        graph_json = graph_version.graph_json if graph_version is not None else None
        if graph_json is None:
            finalize_run(
                run, target='failed', error_code='graph_version_missing',
                error_message='Версия графа удалена или недоступна.', now=now,
            )
            return run, None, None
        run.save(update_fields=['status', 'started_at', 'heartbeat_at', 'state'])
        return run, graph_json, token


def _build_engine(run, graph_json, token):
    """Движок запуска с адаптерами LLM/инструментов и heartbeat владения."""
    from agent_builder.services.position_runtime import (
        PositionRuntimeError,
        build_position_runtime,
        record_position_start,
        record_tool_denied,
    )

    context = run.execution_context()
    # Волна 3: граф с привязкой к должности института — контекст должности,
    # промпты навыков, лимиты и allowlist инструментов; без привязки — None.
    position_runtime = None
    try:
        position_runtime = build_position_runtime(run, graph_json)
    except PositionRuntimeError as exc:
        raise GraphRuntimeError(exc.code, exc.message) from exc
    allowed_tools = None
    if position_runtime is not None:
        graph_json = position_runtime['graph_json']
        allowed_tools = position_runtime['allowed_tools']
        record_position_start(run, position_runtime)
    registry = build_default_tools(
        project_id=run.project_id, company_id=run.company_id, user=run.created_by,
        source=context.source,
        project_external_id=context.project_external_id,
        approval_provider=lambda: resolve_run_approval(run.pk),
        run_id=run.pk,
    )
    if allowed_tools is not None:
        # Allowlist должности (fail-closed): в реестре остаются только выданные
        # инструменты; пустой allowlist — пустой реестр.
        registry = ToolRegistry([
            registry.get(name) for name in registry.names() if name in allowed_tools
        ])

    def touch_heartbeat():
        """Продлить heartbeat, только пока запуск наш и не отменён.

        Обновляется одно поле ``heartbeat_at`` (state/счётчики не пишутся).
        Нет владения — :class:`StaleExecution`: шаг будет отброшен.
        """
        updated = AgentRun.objects.filter(
            pk=run.pk, status='running', cancel_requested=False,
            state__execution_token=token,
        ).update(heartbeat_at=timezone.now())
        if not updated:
            raise StaleExecution('Владение запуском потеряно.')

    def llm_call(messages, *, model, json_mode):
        # Шаг 5.10: LLM только через adapters.llm.call_llm с компанией запуска
        # (get_llm_provider(company=run.company)); пустая модель узла → None →
        # модель компании/системы; AIConfigError → failed/ai_config_error.
        touch_heartbeat()
        try:
            return llm_adapter.call_llm(
                messages,
                company=run.company,
                model=(model or '').strip() or None,
                json_mode=json_mode,
                user=run.created_by,
                correlation_id=f'agent-run-{run.pk}',
            )
        finally:
            # Долгий вызов: heartbeat после возврата управления, чтобы сторож
            # не признал живой запуск worker_lost.
            touch_heartbeat()

    def tool_call(name, arguments, timeout_ms):
        touch_heartbeat()
        if allowed_tools is not None and name not in allowed_tools:
            record_tool_denied(run, name)
            return ToolResult.failure(
                'tool_not_allowed',
                f'Инструмент {name!r} не входит в allowlist должности (доступ закрыт).',
            )
        tool = registry.get(name)
        if tool is None:
            return ToolResult.failure(
                'tool_unavailable', f'Инструмент {name!r} не зарегистрирован.',
            )
        try:
            return tool.call(arguments, timeout_ms=timeout_ms)
        except StaleExecution:
            raise
        except TimeoutError:
            raise
        except Exception as exc:  # noqa: BLE001 — порт: ошибка инструмента → ToolResult
            return ToolResult.failure(
                'tool_error', mask_secrets(str(exc), max_length=MAX_TOOL_ERROR),
            )
        finally:
            touch_heartbeat()

    tool_specs = {spec['name']: spec for spec in registry.specs()}
    return RuntimeEngine(
        graph_json, llm_call=llm_call, tool_call=tool_call, tool_specs=tool_specs,
        context=context,
    )


def _checkpoint(run_id, outcome, token):
    """Атомарно: события шага (seq MAX+1) + чекпоинт состояния + поля запуска.

    Возвращает обновлённый ``AgentRun`` или ``None``, если запуск уже отменён/
    терминальный/на паузе или перехвачен другим воркером (токен не совпал) —
    тогда шаг отбрасывается без записи событий/спанов/состояния.
    """
    with transaction.atomic():
        run = AgentRun.objects.select_for_update().filter(pk=run_id).first()
        if run is None:
            return None
        if (run.cancel_requested or run.status in _TERMINAL
                or run.status == 'paused_human'):
            return None
        if _execution_token(run.state) != token:
            return None
        target = STATUS_BY_KIND.get(outcome.kind)
        if target is None:
            return None
        if run.status != target:
            target = transition(run.status, target)
        state = outcome.state
        safe_state = json.loads(state_to_json(state))
        budgets = state.get('budgets') or {}
        now = timezone.now()
        append_events(run.pk, outcome.events)
        record_step_spans(run, outcome.events, now)
        record_guardrail_audit(run, outcome.events)
        run.state = _with_token(safe_state, token)
        run.status = target
        run.error_code = str(state.get('error_code') or '')[:64]
        run.error_message = str(state.get('error_message') or '')
        output = state.get('output')
        run.output = output if isinstance(output, dict) else {}
        run.tokens_in = max(int(budgets.get('tokens_in') or 0), 0)
        run.tokens_out = max(int(budgets.get('tokens_out') or 0), 0)
        run.cost_estimate = decimal_or_none(budgets.get('cost'))
        run.heartbeat_at = now
        if run.started_at is None:
            run.started_at = now
        if target in _TERMINAL and run.finished_at is None:
            run.finished_at = now
        run.save(update_fields=[
            'state', 'status', 'error_code', 'error_message', 'output',
            'tokens_in', 'tokens_out', 'cost_estimate', 'heartbeat_at',
            'started_at', 'finished_at',
        ])
        return run


def _fail_run(run_id, code, message, token):
    """Завершить запуск ошибкой компиляции/невалидного чекпоинта (без шагов).

    Только если запуск всё ещё ``running`` и принадлежит этому воркеру
    (токен совпадает) — иначе чужой/перехваченный запуск не трогается.
    """
    with transaction.atomic():
        run = AgentRun.objects.select_for_update().filter(pk=run_id).first()
        if run is None:
            return None
        if run.status != 'running' or _execution_token(run.state) != token:
            return run
        finalize_run(
            run, target='failed', error_code=code, error_message=message,
            now=timezone.now(), extra_payload={'reason': code},
        )
        return run
