"""Политика запуска агента должности (волна 3): чистые преобразования графа.

Без Django/ORM: на вход — канонический ``graph_json`` (dict) и политика
должности (``Position.tools``, ``task_cost_limit``, ``task_time_limit_seconds``),
на выход — новый документ графа для рантайма ``agent_builder``:

* в системный промпт каждого LLM-узла добавляется блок «Навыки должности»
  (фактические тексты ``Skill``/``SkillStep`` из реестра, подставленные
  адаптером) — роль-промпт узла сохраняется;
* лимиты должности наследуются: ``timeout_ms`` и ``max_cost`` берутся как
  более строгий из лимита графа и лимита должности (лимит должности ``None`` —
  без изменений); ``max_steps``/``max_tokens`` не трогаются;
* allowlist инструментов должности сужает список инструментов узлов
  ``agent``/``multi-agent`` (``data.tools``); пустой allowlist — пустой список
  (fail-closed). Жёсткий запрет вызова инструмента вне allowlist обеспечивает
  адаптер исполнения (реестр инструментов и ``tool_call``), а не только узел.
"""

from __future__ import annotations

import copy
from decimal import Decimal, InvalidOperation

__all__ = [
    'ALLOWLIST_EMPTY_DIAGNOSTIC',
    'normalize_allowlist',
    'effective_limits',
    'apply_position_policy',
]

ALLOWLIST_EMPTY_DIAGNOSTIC = (
    'Инструменты должности не выданы (allowlist пуст) — доступ к инструментам закрыт.'
)

DEFAULT_TIMEOUT_MS = 60000


def normalize_allowlist(tools) -> tuple[str, ...]:
    """Allowlist инструментов должности: непустые строки без дублей (порядок стабилен)."""
    result: list[str] = []
    for item in tools or ():
        name = str(item or '').strip()
        if name and name not in result:
            result.append(name)
    return tuple(result)


def _cost(value):
    if value is None or value == '':
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return parsed if parsed.is_finite() and parsed > 0 else None


def effective_limits(settings, *, cost_limit=None, time_limit_seconds=None) -> dict:
    """Более строгие из лимитов графа и должности: ``timeout_ms``, ``max_cost``."""
    settings = settings if isinstance(settings, dict) else {}
    timeout_ms = settings.get('timeout_ms')
    try:
        timeout_ms = int(timeout_ms) if timeout_ms is not None else DEFAULT_TIMEOUT_MS
    except (TypeError, ValueError):
        timeout_ms = DEFAULT_TIMEOUT_MS
    if time_limit_seconds:
        try:
            candidate = int(time_limit_seconds) * 1000
        except (TypeError, ValueError):
            candidate = 0
        if candidate > 0:
            timeout_ms = min(timeout_ms, candidate)
    graph_cost = _cost(settings.get('max_cost'))
    position_cost = _cost(cost_limit)
    candidates = [value for value in (graph_cost, position_cost) if value is not None]
    max_cost = str(min(candidates)) if candidates else None
    return {'timeout_ms': timeout_ms, 'max_cost': max_cost}


def apply_position_policy(
    graph_json,
    *,
    skills_block: str = '',
    tools_allowlist=(),
    cost_limit=None,
    time_limit_seconds=None,
) -> dict:
    """Вернуть ``{'graph': новый graph_json, 'limits': {...}, 'tools': [...]}``.

    Исходный документ не изменяется (глубокая копия).
    """
    graph = copy.deepcopy(graph_json) if isinstance(graph_json, dict) else {}
    allowlist = normalize_allowlist(tools_allowlist)
    allowset = set(allowlist)
    block = str(skills_block or '').strip()
    for node in graph.get('nodes') or ():
        if not isinstance(node, dict) or node.get('type') != 'llm':
            continue
        data = node.get('data')
        if not isinstance(data, dict):
            data = {}
            node['data'] = data
        if block:
            role = str(data.get('system_prompt') or '').strip()
            data['system_prompt'] = f'{role}\n\n{block}' if role else block
        if graph.get('mode') in ('agent', 'multi-agent') and isinstance(
            data.get('tools'), (list, tuple)
        ):
            data['tools'] = [name for name in data['tools'] if name in allowset]
    settings = graph.get('settings')
    if not isinstance(settings, dict):
        settings = {}
        graph['settings'] = settings
    limits = effective_limits(
        settings, cost_limit=cost_limit, time_limit_seconds=time_limit_seconds,
    )
    settings['timeout_ms'] = limits['timeout_ms']
    settings['max_cost'] = limits['max_cost']
    return {'graph': graph, 'limits': limits, 'tools': list(allowlist)}
