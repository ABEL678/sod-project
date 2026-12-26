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
    'narrow_by_skill_steps',
    'effective_tools',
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


def narrow_by_skill_steps(allowlist, skill_step_tools=()) -> tuple[str, ...]:
    """Сузить allowlist должности инструментами шагов навыков (волна 4).

    Инструменты ``SkillStep.tools`` могут только сузить allowlist должности
    (пересечение), но не расширить его: имя шага, которого нет в allowlist
    должности, отбрасывается. Пустой перечень шагов — allowlist без изменений.
    """
    base = normalize_allowlist(allowlist)
    declared = normalize_allowlist(skill_step_tools)
    if not declared:
        return base
    declared_set = set(declared)
    return tuple(name for name in base if name in declared_set)


def effective_tools(position_code, declared_tools, skill_step_tools=()):
    """Фактический allowlist должности (волна 4): политика ∩ шаги навыков.

    Возвращает ``(allowed, ignored, declared_step_tools)``; ``ignored`` —
    имена, отброшенные политикой должности (fail-closed, без секретов).
    """
    from institute.domain.agent_tools import effective_tools as policy_tools

    allowed, ignored = policy_tools(position_code, declared_tools)
    declared_steps = normalize_allowlist(skill_step_tools)
    narrowed = narrow_by_skill_steps(allowed, declared_steps)
    return narrowed, ignored, declared_steps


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
    primary_model: str = '',
    fallback_model: str = '',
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
        # Волна 4: модель должности подставляется только если узел не задаёт
        # модель явно; fallback в рантайме agent_builder не поддерживается —
        # остаётся политикой должности (см. справку, ограничения).
        if not str(data.get('model') or '').strip():
            model = str(primary_model or fallback_model or '').strip()
            if model:
                data['model'] = model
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
