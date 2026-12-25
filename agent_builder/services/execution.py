"""Исполнение запуска: тонкий драйвер поверх доменного рантайма (волна 5B).

Доменной логики здесь нет: переходы — ``domain.runtime.transition`` и
``STATUS_BY_KIND``, решения — движок; сервис только связывает движок с БД,
адаптерами LLM/инструментов и Celery. После каждого ``engine.step(state)``
в одной транзакции (под ``select_for_update`` строки запуска) пишутся события
шага с монотонным ``seq`` и чекпоинт ``AgentRun.state``/поля запуска.
"""

from __future__ import annotations

import json

from django.db import transaction
from django.utils import timezone

from agent_builder.adapters import llm as llm_adapter
from agent_builder.adapters.tools.registry import build_default_tools
from agent_builder.domain.masking import mask_secrets
from agent_builder.domain.runtime import (
    STATUS_BY_KIND,
    TERMINAL_STATUSES,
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
from .spans import record_step_spans

__all__ = ['execute_run']

MAX_TOOL_ERROR = 300
_TERMINAL = frozenset(TERMINAL_STATUSES)


def execute_run(run_id):
    """Выполнить запуск: шаги движка с чекпоинтом после каждого шага.

    Идемпотентно по статусу: терминальный или ``paused_human`` запуск не
    исполняется (пауза возобновляется только ``resume_run``). Возвращает
    свежий ``AgentRun`` или ``None``, если запуска нет.
    """
    claimed = _claim(run_id)
    if claimed is None:
        return AgentRun.objects.filter(pk=run_id).first()
    run, graph_json = claimed
    if graph_json is None:
        return run
    try:
        engine = _build_engine(run, graph_json)
    except GraphRuntimeError as exc:
        return _fail_run(run.pk, exc.code, exc.message)
    if run.state:
        try:
            state = state_from_json(json.dumps(run.state, default=str))
        except StateError as exc:
            return _fail_run(run.pk, 'invalid_state', str(exc))
        if state.get('status') != 'running':
            return _fail_run(
                run.pk, 'invalid_state', 'Чекпоинт не в состоянии running.',
            )
    else:
        state = engine.start(run.input)
    while True:
        fresh = (
            AgentRun.objects.filter(pk=run.pk)
            .values_list('status', 'cancel_requested').first()
        )
        if fresh is None:
            break
        status, cancel_requested = fresh
        # Кооперативная отмена: статус/cancel_requested проверяются ПЕРЕД
        # каждым шагом — новые вызовы LLM/инструментов не инициируются.
        if cancel_requested or status != 'running':
            break
        try:
            outcome = engine.step(state)
        except (StateError, InvalidTransition) as exc:
            return _fail_run(run.pk, 'invalid_state', str(exc))
        saved = _checkpoint(run.pk, outcome)
        if saved is None:
            break
        if outcome.kind != 'continue':
            break
        state = outcome.state
    return AgentRun.objects.filter(pk=run.pk).first()


def _claim(run_id):
    """Захватить запуск: queued → running, heartbeat; вернуть ``(run, graph_json)``."""
    with transaction.atomic():
        run = (
            AgentRun.objects.select_for_update(of=('self',))
            .select_related('graph_version', 'company', 'project', 'created_by')
            .filter(pk=run_id).first()
        )
        if run is None:
            return None
        if run.status in _TERMINAL or run.status == 'paused_human':
            return run, None
        now = timezone.now()
        if run.cancel_requested:
            finalize_run(
                run, target='cancelled', now=now, mark_cancel=True,
                extra_payload={'reason': 'cancel_requested'},
            )
            return run, None
        if run.status == 'queued':
            run.status = transition('queued', 'running')
        run.started_at = run.started_at or now
        run.heartbeat_at = now
        graph_version = run.graph_version
        graph_json = graph_version.graph_json if graph_version is not None else None
        if graph_json is None:
            finalize_run(
                run, target='failed', error_code='graph_version_missing',
                error_message='Версия графа удалена или недоступна.', now=now,
            )
            return run, None
        run.save(update_fields=['status', 'started_at', 'heartbeat_at'])
        return run, graph_json


def _build_engine(run, graph_json):
    """Движок запуска с внедрёнными адаптерами LLM и инструментов."""
    registry = build_default_tools(
        project_id=run.project_id, company_id=run.company_id, user=run.created_by,
    )

    def llm_call(messages, *, model, json_mode):
        # Шаг 5.10: LLM только через adapters.llm.call_llm с компанией запуска
        # (get_llm_provider(company=run.company)); пустая модель узла → None →
        # модель компании/системы; AIConfigError → failed/ai_config_error.
        return llm_adapter.call_llm(
            messages,
            company=run.company,
            model=(model or '').strip() or None,
            json_mode=json_mode,
            user=run.created_by,
            correlation_id=f'agent-run-{run.pk}',
        )

    def tool_call(name, arguments, timeout_ms):
        tool = registry.get(name)
        if tool is None:
            return ToolResult.failure(
                'tool_unavailable', f'Инструмент {name!r} не зарегистрирован.',
            )
        try:
            return tool.call(arguments, timeout_ms=timeout_ms)
        except TimeoutError:
            raise
        except Exception as exc:  # noqa: BLE001 — порт: ошибка инструмента → ToolResult
            return ToolResult.failure(
                'tool_error', mask_secrets(str(exc), max_length=MAX_TOOL_ERROR),
            )

    tool_specs = {spec['name']: spec for spec in registry.specs()}
    return RuntimeEngine(
        graph_json, llm_call=llm_call, tool_call=tool_call, tool_specs=tool_specs,
    )


def _checkpoint(run_id, outcome):
    """Атомарно: события шага (seq MAX+1) + чекпоинт состояния + поля запуска.

    Возвращает обновлённый ``AgentRun`` или ``None``, если запуск уже отменён/
    терминальный/на паузе — тогда шаг отбрасывается (новые шаги не идут).
    """
    with transaction.atomic():
        run = AgentRun.objects.select_for_update().filter(pk=run_id).first()
        if run is None:
            return None
        if (run.cancel_requested or run.status in _TERMINAL
                or run.status == 'paused_human'):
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
        run.state = safe_state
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


def _fail_run(run_id, code, message):
    """Завершить запуск ошибкой компиляции/невалидного чекпоинта (без шагов)."""
    with transaction.atomic():
        run = AgentRun.objects.select_for_update().filter(pk=run_id).first()
        if run is None:
            return None
        finalize_run(
            run, target='failed', error_code=code, error_message=message,
            now=timezone.now(), extra_payload={'reason': code},
        )
        return run
