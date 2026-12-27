"""Запуск агента должности (волна 3 ``institute-agent-skills``): контекст и запуск.

Резолв контекста запуска: проект → стадия → активные разделы/папка →
дисциплины → навыки должности (матрица v2 ∩ активные аттестованные выдачи
``SkillGrant.status='active'`` на ``Skill.status='approved'``). Навыки без
выдач не открываются; если доступных навыков нет — запуск отклоняется
``PositionRunError`` с понятной диагностикой (не 500).

Тексты промптов навыков берутся только из факта реестра БД: ``Skill.description``
и LLM-шаги ``SkillStep`` (``prompt_ref``/``description``) выданной версии.
Никакие нормативные положения не выдумываются: пустой текст остаётся пустым.

Запуск идёт через существующий ``agent_builder.services.runs.create_run``
(та же валидация, HITL, отмена, fencing); граф — привязанный к должности
(``AgentGraph.position``) в компании проекта. Идемпотентность — по
необязательному ``idempotency_key`` (повтор возвращает существующий запуск).
"""

from __future__ import annotations

from institute.domain import agent_skills as matrix
from institute.domain.position_aliases import canonical_position_code, find_position
from institute.domain import access
from institute.domain.models import Position, SkillGrant
from institute.domain.services import agent_skills as adapter

__all__ = [
    'PositionRunError',
    'resolve_position_run_context',
    'build_prompt_block',
    'launch_position_run',
    'bound_graph',
]


class PositionRunError(Exception):
    """Отказ запуска агента должности: ``code`` — машинный код, текст — человеку."""

    http_status = 400

    def __init__(self, code, message, http_status=None, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        if http_status is not None:
            self.http_status = http_status


def _no_skills_message(position, project, *, stage, disciplines, matrix_codes,
                       granted_codes) -> str:
    stage_label = matrix.STAGE_LABELS.get(stage, stage)
    return (
        f'Запуск невозможен: у должности «{position.title}» ({position.code}) нет '
        f'ни одного доступного навыка для проекта «{project.code}» '
        f'(стадия {stage_label}, дисциплины активных разделов: '
        f'{", ".join(disciplines) or "—"}). Матрица v2 допускает для должности '
        f'в этом контексте: {", ".join(matrix_codes) or "—"}; активных '
        f'аттестованных выдач должности: {len(granted_codes)}'
        f'{(" (" + ", ".join(sorted(granted_codes)) + ")") if granted_codes else ""}. '
        'Навык открывается только при активной аттестованной выдаче '
        '(SkillGrant active на approved-версию Skill).'
    )


def resolve_position_run_context(position, project, *, section_code=None,
                                 folder=None) -> dict:
    """Резолв контекста запуска; без доступных навыков — :class:`PositionRunError`.

    Код должности принимается в любой форме: канонический slug v2 или
    прод-код kept-должности (алиас ``position_aliases``); в контекст
    попадает канонический код.
    """
    canonical_code = canonical_position_code(getattr(position, 'code', ''))
    spec = matrix.POSITION_BY_CODE.get(canonical_code)
    if position is None or getattr(position, 'pk', None) is None:
        raise PositionRunError(
            'position_not_registered',
            'Должность не заведена в реестре БД (Position): запуск невозможен. '
            'Сначала импортируйте реестр v2 (institute_seed) — автоматических '
            'заведений должностей нет.',
        )
    if spec is None:
        raise PositionRunError(
            'position_unknown',
            f'Код должности {position.code!r} не входит в каноническую матрицу v2: '
            'запуск агента должности невозможен.',
        )
    try:
        stage = matrix.normalize_stage(getattr(project, 'stage', ''))
    except ValueError as exc:
        raise PositionRunError('stage_invalid', str(exc)) from exc
    refs = adapter.project_section_refs(
        project, section_code=(section_code or None), folder=folder,
    )
    if not refs:
        raise PositionRunError(
            'no_active_sections',
            f'У проекта «{project.code}» нет активных разделов'
            + (f' (выбран раздел {section_code!r})' if section_code else '')
            + ': дисциплины навыков не определяются, запуск невозможен.',
        )
    disciplines = list(matrix.resolve_project_disciplines(refs))
    matrix_codes = [
        match.code for match in matrix.resolve_skills(canonical_code, stage, refs)
    ]
    grants = list(
        SkillGrant.objects.filter(
            position=position, status='active', skill__status='approved',
        )
        .select_related('skill')
        .prefetch_related('skill__steps')
        .order_by('skill__code', '-skill__version', 'pk')
    )
    granted_codes = {grant.skill.code for grant in grants}
    best_grant = {}
    for grant in grants:
        best_grant.setdefault(grant.skill.code, grant)
    matches = adapter.resolve_available_skills(
        project, position, section_code=(section_code or None), folder=folder,
    )
    if not matches:
        raise PositionRunError(
            'no_available_skills',
            _no_skills_message(
                position, project, stage=stage, disciplines=disciplines,
                matrix_codes=matrix_codes, granted_codes=granted_codes,
            ),
            details={
                'stage': stage, 'disciplines': disciplines,
                'matrix_skill_codes': matrix_codes,
                'granted_skill_codes': sorted(granted_codes),
            },
        )
    entries = []
    for match in matches:
        grant = best_grant.get(match.code)
        if grant is None:  # pragma: no cover - защита от рассинхрона выборок
            continue
        skill = grant.skill
        steps = [
            {
                'step_id': step.step_id,
                'prompt_ref': step.prompt_ref,
                'description': (step.description or '').strip(),
                'tools': [
                    str(name).strip() for name in (step.tools or ())
                    if str(name or '').strip()
                ],
            }
            for step in skill.steps.all()
            if step.kind == 'llm'
        ]
        entries.append({
            'code': match.code,
            'title': match.title,
            'function': match.function,
            'discipline': match.discipline,
            'stage': match.stage,
            'leading': match.leading,
            'linear': match.linear,
            'skill_version': skill.version,
            'skill_status': skill.status,
            'grant_id': grant.pk,
            'prompt_refs': [step['prompt_ref'] for step in steps],
            'tools': sorted({name for step in steps for name in step['tools']}),
            'description': (skill.description or '').strip(),
            'steps': steps,
        })
    return {
        'position_code': canonical_code,
        'position_title': getattr(spec, 'title', None) or position.title,
        'stage': stage,
        'stage_label': matrix.STAGE_LABELS.get(stage, stage),
        'section_codes': [ref.code for ref in refs],
        'disciplines': disciplines,
        'matrix_skill_codes': matrix_codes,
        'granted_skill_codes': sorted(granted_codes),
        'grants': [
            {'skill_code': g.skill.code, 'skill_version': g.skill.version, 'grant_id': g.pk}
            for g in grants
        ],
        'skills': entries,
    }


def build_prompt_block(context: dict) -> str:
    """Блок «Навыки должности» для системного промпта LLM-узлов (факт реестра)."""
    stage_label = context.get('stage_label') or matrix.STAGE_LABELS.get(
        context.get('stage', ''), context.get('stage', ''),
    )
    disciplines = ', '.join(context.get('disciplines') or ()) or '—'
    lines = [
        'НАВЫКИ ДОЛЖНОСТИ (подгружены по контексту запуска: '
        f'должность {context.get("position_code", "")}, стадия {stage_label}, '
        f'дисциплины: {disciplines}).',
        'Тексты навыков — фактические версии из реестра (approved-версия Skill '
        'с активной аттестованной выдачей). Статусы документов и замечаний не '
        'меняй: агент только предлагает результат или отчёт.',
    ]
    for entry in context.get('skills') or ():
        lines.append('')
        lines.append(
            f'### Навык {entry["code"]} — {entry["title"]} '
            f'(функция: {matrix.FUNCTION_TITLES.get(entry["function"], entry["function"])}; '
            f'Skill v{entry["skill_version"]}, статус {entry["skill_status"]})'
        )
        refs = entry.get('prompt_refs') or []
        if refs:
            lines.append('prompt_ref: ' + ', '.join(refs))
        if entry.get('description'):
            lines.append(entry['description'])
        else:
            lines.append(
                'Текст промпта навыка в реестре не заполнен — опирайся только на '
                'название и профиль навыка; нормативные положения не выдумывай.'
            )
        for step in entry.get('steps') or ():
            prefix = f'Шаг {step["step_id"]} [{step["prompt_ref"]}]'
            if step.get('description'):
                lines.append(f'{prefix}: {step["description"]}')
            else:
                lines.append(prefix)
    return '\n'.join(lines)


def bound_graph(position, company):
    """Привязанный к должности граф компании (последний изменённый) или ``None``."""
    from agent_builder.models import AgentGraph

    if position is None or getattr(position, 'pk', None) is None:
        return None
    return (
        AgentGraph.objects.filter(position=position, company_id=company.pk)
        .order_by('-updated_at', '-pk').first()
    )


def launch_position_run(position_code, project_id, *, user, section_code=None,
                        input=None, idempotency_key=None):
    """Создать запуск агента должности (идемпотентно по ключу); вернуть ``AgentRun``."""
    from agent_builder.services import runs as run_services
    from agent_builder.services.errors import RunServiceError

    position = find_position(position_code)
    if position is None:
        raise PositionRunError(
            'position_not_registered',
            f'Должность с кодом {position_code!r} не заведена в реестре БД '
            '(Position): запуск невозможен до импорта реестра v2.',
        )
    try:
        project_pk = int(project_id)
    except (TypeError, ValueError):
        raise PositionRunError('project_required', 'Выберите проект для запуска.') from None
    # Проект берём только из доступных пользователю (Company/superuser ядра) —
    # без импорта storage в institute (граница домена: предикат ядра в access).
    project = access.accessible_projects(user).filter(pk=project_pk).first()
    if project is None:
        raise PositionRunError(
            'project_forbidden',
            'Проект не найден или недоступен для вашей компании.', http_status=403,
        )
    graph = bound_graph(position, project.company)
    if graph is None:
        raise PositionRunError(
            'graph_not_bound',
            f'К должности «{position.title}» не привязан граф агента в компании '
            'проекта: привяжите граф (поле «Должность института») в админке '
            '«Графы агентов» или создайте граф из шаблона должности.',
        )
    version = graph.versions.order_by('-version').first()
    if version is None:
        raise PositionRunError(
            'graph_version_missing',
            f'У графа «{graph.name}» нет ни одной версии — запуск невозможен.',
        )
    resolve_position_run_context(
        position, project, section_code=(section_code or None),
    )
    run_input = input if isinstance(input, dict) else {'query': str(input or '')}
    try:
        return run_services.create_run(
            version, run_input, user=user, company=project.company,
            project=project, created_by=user, idempotency_key=idempotency_key,
        )
    except RunServiceError as exc:
        raise PositionRunError(
            exc.code or 'run_rejected', str(exc), http_status=exc.http_status,
        ) from exc
