"""Привязка запуска к должности института (волна 3 ``institute-agent-skills``).

Если граф запуска привязан к должности (``AgentGraph.position``), исполнение
получает контекст должности: проект → стадия → активные разделы → дисциплины →
навыки должности (матрица v2 ∩ активные аттестованные выдачи). Без доступных
навыков запуск переводится в ``failed`` с кодом отказа (не 500); текст промптов
навыков, лимиты и allowlist инструментов должности подставляются в рантайм.

Аудит: событие запуска ``position.context`` (должность, навыки, выдачи, стадия,
дисциплины) и запись ``AgentAuditLog`` ``position.run_started``; попытка вызова
инструмента вне allowlist — ``position.tool_denied``. Графы без должности этой
логикой не затрагиваются (``build_position_runtime`` → ``None``).
"""

from __future__ import annotations

from django.db import transaction

from agent_builder.models import AgentAuditLog, AgentGraph, AgentRun, AgentRunEvent
from agent_builder.services.events import append_events

__all__ = [
    'AUDIT_POSITION_RUN_STARTED',
    'AUDIT_POSITION_TOOL_DENIED',
    'AUDIT_POSITION_TOOLS_GRANTED',
    'EVENT_POSITION_CONTEXT',
    'PositionRuntimeError',
    'build_position_runtime',
    'record_position_start',
    'record_tool_denied',
]

AUDIT_POSITION_RUN_STARTED = 'position.run_started'
AUDIT_POSITION_TOOL_DENIED = 'position.tool_denied'
AUDIT_POSITION_TOOLS_GRANTED = 'position.tools_granted'
EVENT_POSITION_CONTEXT = 'position.context'


class PositionRuntimeError(Exception):
    """Отказ исполнения запуска должности: ``code`` — машинный код, текст — человеку."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _position_for_run(run):
    version = getattr(run, 'graph_version', None)
    if version is None:
        return None
    graph = (
        AgentGraph.objects.select_related('position')
        .filter(pk=version.graph_id).first()
    )
    return graph.position if graph is not None else None


def build_position_runtime(run, graph_json):
    """Эффективный граф и политика должности для запуска; ``None`` — граф без должности."""
    position = _position_for_run(run)
    if position is None:
        return None
    from institute.domain.agent_run_policy import (
        apply_position_policy,
        effective_tools as effective_position_tools,
    )
    from institute.domain.services.agent_position_runs import (
        PositionRunError,
        build_prompt_block,
        resolve_position_run_context,
    )

    if run.project_id is None:
        raise PositionRuntimeError(
            'project_required',
            'Запуск агента должности требует проект: проект не задан.',
        )
    try:
        context = resolve_position_run_context(position, run.project)
    except PositionRunError as exc:
        raise PositionRuntimeError(exc.code, exc.message) from exc
    declared_step_tools = sorted({
        name for entry in context['skills'] for name in entry.get('tools') or ()
    })
    allowed_tools, ignored_tools, narrowed_step_tools = (
        effective_position_tools(
            position.code, list(position.tools or []), declared_step_tools,
        )
    )
    policy = apply_position_policy(
        graph_json,
        skills_block=build_prompt_block(context),
        tools_allowlist=list(allowed_tools),
        cost_limit=position.task_cost_limit,
        time_limit_seconds=position.task_time_limit_seconds,
        primary_model=getattr(position, 'primary_model', '') or '',
        fallback_model=getattr(position, 'fallback_model', '') or '',
    )
    return {
        'graph_json': policy['graph'],
        'allowed_tools': frozenset(policy['tools']),
        'limits': policy['limits'],
        'context': context,
        'tools_ignored': [dict(item) for item in ignored_tools],
        'declared_step_tools': list(narrowed_step_tools),
    }


def position_payload(runtime: dict) -> dict:
    """Безопасный снимок контекста должности для события/аудита."""
    context = runtime['context']
    return {
        'position_code': context['position_code'],
        'position_title': context['position_title'],
        'stage': context['stage'],
        'section_codes': list(context['section_codes']),
        'disciplines': list(context['disciplines']),
        'skill_codes': [item['code'] for item in context['skills']],
        'skills': [
            {
                'code': item['code'],
                'title': item['title'],
                'function': item['function'],
                'discipline': item['discipline'],
                'skill_version': item['skill_version'],
                'grant_id': item['grant_id'],
                'prompt_refs': list(item['prompt_refs']),
            }
            for item in context['skills']
        ],
        'granted_skill_codes': list(context['granted_skill_codes']),
        'grants': list(context['grants']),
        'tools_allowlist': sorted(runtime['allowed_tools']),
        'tools_ignored': [dict(item) for item in runtime.get('tools_ignored', ())],
        'declared_step_tools': list(runtime.get('declared_step_tools', ())),
        'limits': dict(runtime['limits']),
    }


def record_position_start(run, runtime: dict) -> None:
    """Аудит запуска должности: событие ``position.context`` + ``AgentAuditLog``."""
    if AgentRunEvent.objects.filter(
        run_id=run.pk, type=EVENT_POSITION_CONTEXT,
    ).exists():
        # Возобновление после HITL пересобирает движок — контекст уже записан.
        return
    payload = position_payload(runtime)
    with transaction.atomic():
        AgentRun.objects.select_for_update(of=('self',)).filter(pk=run.pk).first()
        append_events(run.pk, [{
            'type': EVENT_POSITION_CONTEXT, 'node_id': None, 'payload': payload,
        }])
        AgentAuditLog.objects.create(
            company_id=run.company_id, run_id=run.pk,
            actor_id=getattr(run, 'created_by_id', None),
            action=AUDIT_POSITION_RUN_STARTED, details=payload,
        )
        # Аудит выдачи инструментов должности: только имена/причины, без секретов.
        AgentAuditLog.objects.create(
            company_id=run.company_id, run_id=run.pk,
            actor_id=getattr(run, 'created_by_id', None),
            action=AUDIT_POSITION_TOOLS_GRANTED,
            details={
                'position_code': payload['position_code'],
                'allowed_tools': payload['tools_allowlist'],
                'ignored_tools': payload['tools_ignored'],
                'declared_step_tools': payload['declared_step_tools'],
                'policy': 'institute-v2-minimal-allowlist',
            },
        )


def record_tool_denied(run, tool_name, node_id='') -> None:
    """Аудит попытки вызова инструмента вне allowlist должности (fail-closed)."""
    AgentAuditLog.objects.create(
        company_id=run.company_id, run_id=run.pk, actor=None,
        action=AUDIT_POSITION_TOOL_DENIED,
        details={
            'tool_name': str(tool_name or '')[:120],
            'node_id': str(node_id or '')[:120],
            'reason': 'tool_not_in_position_allowlist',
        },
    )
