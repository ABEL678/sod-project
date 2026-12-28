"""Allowlist инструментов должностей института v2 (волна 4, шаг 4.2).

Минимальные наборы по функциям и дисциплинам — только реально существующие
адаптеры ``agent_builder`` (сверено с ``agent_builder.adapters.tools.registry``:
``calculator``, ``search_project_documents``, ``http_request``):

* чтение проекта — ``search_project_documents`` (поиск по документам проекта
  через RAG СОД, tenant-фильтр по компании/проекту);
* расчёт — ``calculator`` для расчётчиков (должность ``calculator``) и
  сметчиков (``cost-engineer``, функция «Расчёт» по смете);
* нормативная база — отдельного адаптера нет: нормы ищутся тем же
  ``search_project_documents`` по документам проекта, отдельный инструмент
  не выдумывается;
* CAD/Office — адаптеров нет (имена ``mcp-cad-autocad.read``,
  ``mcp-office.build`` и т.п. в коде отсутствуют) — не выдаются;
* ``http_request`` (внешняя сеть, опасный) агентам должностей не выдаётся;
* должности без навыков (диспетчер бригады, контроль лимитов, экспертиза
  чужих проектов, независимый верификатор) получают пустой allowlist —
  fail-closed.

Неизвестные имена, имена вне минимального набора должности и пустые строки
отбрасываются (fail-closed); функция ``effective_tools`` возвращает и
отброшенные имена с причиной — для аудита без секретов.
"""

from __future__ import annotations

from institute.domain import agent_skills as matrix
from institute.domain.position_aliases import canonical_position_code

#: Реальные адаптеры рантайма agent_builder (BUILTIN_TOOL_NAMES).
RUNTIME_ADAPTER_TOOLS = frozenset({
    'calculator', 'search_project_documents', 'http_request',
})
#: Что можно выдать агенту должности (http_request — не выдаётся).
GRANTABLE_TOOLS = frozenset({'calculator', 'search_project_documents'})
TOOL_TITLES = {
    'calculator': 'арифметический расчёт (без сети)',
    'search_project_documents': 'поиск по документам проекта (RAG СОД)',
}
#: Имена, встречавшиеся в старых описаниях реестра, но отсутствующие в коде:
#: не включаются (fail-closed) до появления реальных адаптеров.
ABSENT_ADAPTER_NAMES = frozenset({
    'mcp-sod.read', 'mcp-norms.search', 'mcp-cad-autocad.read',
    'mcp-calc-lira.read', 'mcp-office.build',
})

#: Навыки по должности (коды), из матрицы v2.
_SKILLS_BY_POSITION: dict[str, tuple[matrix.SkillSpec, ...]] = {
    position.code: tuple(
        skill for skill in matrix.SKILLS if position.code in skill.positions
    )
    for position in matrix.POSITIONS
}


def position_functions(position_code: str) -> tuple[str, ...]:
    """Функции, которые должность реально исполняет в матрице v2."""
    position_code = canonical_position_code(position_code)
    skills = _SKILLS_BY_POSITION.get(position_code, ())
    return tuple(
        function for function in matrix.FUNCTIONS
        if any(skill.function == function for skill in skills)
    )


def _minimal_tools(position_code: str) -> tuple[str, ...]:
    if not _SKILLS_BY_POSITION.get(position_code):
        return ()
    tools: list[str] = ['search_project_documents']
    if position_code in ('calculator', 'cost-engineer'):
        tools.append('calculator')
    return tuple(tools)


#: Минимальный allowlist должности (все 28 должностей матрицы v2).
POSITION_TOOLS: dict[str, tuple[str, ...]] = {
    position.code: _minimal_tools(position.code)
    for position in matrix.POSITIONS
}
#: Все имена, которые политика v2 вообще может выдать.
GRANTED_TOOL_NAMES = tuple(sorted({
    name for tools in POSITION_TOOLS.values() for name in tools
}))


def effective_tools(position_code: str, declared_tools) -> tuple[tuple[str, ...], tuple[dict, ...]]:
    """Фактический allowlist должности и отброшенные имена с причиной.

    Пересечение: объявленные в реестре/БД инструменты ∩ минимальный набор
    должности ∩ реальные выдаваемые адаптеры. Неизвестное имя не попадает в
    allowlist (fail-closed) и фиксируется отдельно для аудита.
    Код должности принимается в любой форме (v2 slug или прод-код kept).
    """
    position_code = canonical_position_code(position_code)
    allowed_for_position = POSITION_TOOLS.get(str(position_code or ''), ())
    allowed: list[str] = []
    ignored: list[dict] = []
    seen: set[str] = set()
    for raw in declared_tools or ():
        name = str(raw or '').strip()
        if not name or name in seen:
            continue
        seen.add(name)
        if name in allowed_for_position and name in GRANTABLE_TOOLS:
            allowed.append(name)
            continue
        if name in ABSENT_ADAPTER_NAMES or name not in RUNTIME_ADAPTER_TOOLS:
            reason = 'adapter_absent'
        elif name == 'http_request':
            reason = 'external_network_not_granted'
        else:
            reason = 'not_in_position_minimal_allowlist'
        ignored.append({
            'name': name[:120],
            'reason': reason,
            'known_adapter': name in RUNTIME_ADAPTER_TOOLS,
        })
    return tuple(allowed), tuple(ignored)


def validate_position_tools(position_code: str, tools) -> list[str]:
    """Ошибки политики инструментов должности (для валидатора реестра).

    Допустимы только имена из минимального набора должности; пустой список
    допустим (fail-closed). Неизвестные/лишние имена — ошибка.
    """
    position_code = canonical_position_code(position_code)
    errors: list[str] = []
    if not isinstance(tools, (list, tuple)):
        return [f'Должность {position_code}: tools должен быть списком']
    allowed = set(POSITION_TOOLS.get(position_code, ()))
    for raw in tools:
        name = str(raw or '').strip()
        if not name:
            errors.append(f'Должность {position_code}: пустое имя инструмента')
        elif name not in RUNTIME_ADAPTER_TOOLS and name not in GRANTABLE_TOOLS:
            errors.append(
                f'Должность {position_code}: неизвестный инструмент {name!r} '
                '(адаптер отсутствует — fail-closed)'
            )
        elif name not in allowed:
            errors.append(
                f'Должность {position_code}: инструмент {name!r} не входит в '
                'минимальный allowlist должности'
            )
    return errors


def validate_skill_step_tools(position_codes, tools) -> list[str]:
    """Ошибки ``SkillStep.tools``: только ``GRANTABLE_TOOLS ∩ POSITION_TOOLS[position]``.

    Навык может принадлежать нескольким должностям; имя шага обязано быть
    разрешено для каждой из них (fail-closed). Неизвестные, пустые и
    неразрешённые имена — ошибка валидации реестра/утверждения навыка.
    """
    if not isinstance(tools, (list, tuple)):
        return ['SkillStep.tools должен быть списком']
    codes = [canonical_position_code(code) for code in position_codes or ()]
    allowed_by_code = [
        (code, set(POSITION_TOOLS.get(code, ())) & GRANTABLE_TOOLS)
        for code in codes
    ]
    errors: list[str] = []
    for raw in tools:
        name = str(raw or '').strip()
        if not name:
            errors.append('SkillStep.tools: пустое имя инструмента')
            continue
        if name not in GRANTABLE_TOOLS:
            errors.append(
                f'SkillStep.tools: инструмент {name!r} не разрешён '
                '(не входит в GRANTABLE_TOOLS)'
            )
            continue
        for code, allowed in allowed_by_code:
            if name not in allowed:
                errors.append(
                    f'SkillStep.tools: инструмент {name!r} не входит в '
                    f'POSITION_TOOLS должности {code}'
                )
    return errors


def tools_audit_payload(position_code: str, declared_tools) -> dict:
    """Безопасный снимок выдачи инструментов должности (без секретов)."""
    position_code = canonical_position_code(position_code)
    allowed, ignored = effective_tools(position_code, declared_tools)
    return {
        'position_code': str(position_code or ''),
        'allowed_tools': list(allowed),
        'ignored_tools': [dict(item) for item in ignored],
        'policy': 'institute-v2-minimal-allowlist',
    }
