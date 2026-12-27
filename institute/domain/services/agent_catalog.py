"""Каталог «Агенты института» (волна 2): витрина 28 должностей и карточка.

Только чтение. Источник состава — каноническая матрица v2
(``institute.domain.agent_skills``): 28 должностей, 258 навыков, применимость,
ведущие/ролевые. Источник факта — реестр БД (``Position``, ``Skill``,
``SkillGrant``): отдел и статус должности, статус версии навыка, выдачи и
аттестации. Если должность/навык в БД не заведены (прод-коды не совпадают с
каноническими — см. ``openspec/changes/institute-agent-skills/mapping-v2.md``),
витрина показывает матрицу v2, а статус — «в реестре не заведён (draft)».
Ничего не пишет и не меняет статусы (И1/И6: аттестация и выдачи — человек).
"""

from __future__ import annotations

from institute.domain import agent_registry
from institute.domain import agent_skills as matrix
from institute.domain import agent_tools
from institute.domain.models import Position, Skill, SkillGrant
from institute.domain.position_aliases import find_position, position_code_variants

ORIGIN_LABELS = {
    matrix.POSITION_KEPT: 'сохранена',
    matrix.POSITION_RENAMED: 'переименована',
    matrix.POSITION_MERGED: 'объединена',
    matrix.POSITION_NEW: 'новая',
}
APPLICABILITY_LABELS = {
    matrix.APPLICABILITY_YES: 'есть',
    matrix.APPLICABILITY_PARTIAL: 'по применимости',
    matrix.APPLICABILITY_NONE: 'нет',
}
DEFAULT_DEPARTMENT = agent_registry.POSITION_DEPARTMENT
STATUS_NOT_REGISTERED = 'в реестре не заведена'
SKILL_STATUS_LABELS = {
    'draft': 'черновик (draft)',
    'approved': 'утверждён (approved)',
    'retired': 'выведен (retired)',
}
SKILL_NOT_REGISTERED_LABEL = 'в реестре не заведён (draft)'
QUERY_MAX_LENGTH = 100

#: Навыки матрицы по коду должности (детерминированно, порядок матрицы).
SKILLS_BY_POSITION: dict[str, tuple[matrix.SkillSpec, ...]] = {
    position.code: tuple(
        skill for skill in matrix.SKILLS if position.code in skill.positions
    )
    for position in matrix.POSITIONS
}


def clean_filters(params) -> dict:
    """Нормализовать GET-фильтры: неизвестные значения отбрасываются."""
    params = params or {}
    stage = str(params.get('stage') or '').strip().upper()
    if stage not in matrix.STAGES:
        stage = ''
    discipline = str(params.get('discipline') or '').strip().upper()
    if discipline not in matrix.DISCIPLINE_BY_CODE:
        discipline = ''
    query = str(params.get('q') or '').strip()[:QUERY_MAX_LENGTH]
    return {'stage': stage, 'discipline': discipline, 'q': query}


def _skill_matches(skill: matrix.SkillSpec, filters: dict) -> bool:
    if filters['stage'] and skill.stage != filters['stage']:
        return False
    if filters['discipline'] and skill.discipline != filters['discipline']:
        return False
    return True


def _title_matches(spec: matrix.PositionSpec, query: str) -> bool:
    if not query:
        return True
    needle = query.casefold()
    return needle in spec.title.casefold() or needle in spec.code.casefold()


def _registry_positions(codes) -> dict[str, Position]:
    """Должности реестра БД по каноническим кодам (отсутствующие не выдумываются).

    Kept-должности прода хранятся с прод-кодами (алиасы v2 slug → прод-код):
    должность находится по любой форме кода, ключ результата — канонический
    slug. Если в БД есть и канонический код, и прод-алиас, предпочтение —
    каноническому (собственная должность v2).
    """
    by_code: dict[str, Position] = {
        position.code: position
        for position in Position.objects.filter(
            code__in=[
                variant for code in codes for variant in position_code_variants(code)
            ],
        )
    }
    found: dict[str, Position] = {}
    for code in codes:
        position = by_code.get(code)
        if position is None:
            for variant in position_code_variants(code):
                position = by_code.get(variant)
                if position is not None:
                    break
        if position is not None:
            found[code] = position
    return found


def build_catalog(filters: dict | None = None) -> dict:
    """Витрина должностей: фильтры «стадия × дисциплина» и поиск по названию."""
    active = clean_filters(filters)
    has_skill_filter = bool(active['stage'] or active['discipline'])
    registry = _registry_positions(matrix.POSITION_CODES)
    rows = []
    for spec in matrix.POSITIONS:
        skills = SKILLS_BY_POSITION[spec.code]
        matched = [skill for skill in skills if _skill_matches(skill, active)]
        if has_skill_filter and not matched:
            continue
        if not _title_matches(spec, active['q']):
            continue
        position = registry.get(spec.code)
        rows.append({
            'code': spec.code,
            'title': spec.title,
            'department': position.department if position else DEFAULT_DEPARTMENT,
            'origin': spec.origin,
            'origin_label': ORIGIN_LABELS.get(spec.origin, spec.origin),
            'skills_count': len(skills),
            'matched_count': len(matched),
            'in_registry': position is not None,
            'registry_status': position.status if position else '',
            'registry_status_label': (
                position.get_status_display() if position else STATUS_NOT_REGISTERED
            ),
        })
    return {
        'rows': rows,
        'total': len(matrix.POSITIONS),
        'shown': len(rows),
        'filters': active,
        'has_filters': bool(has_skill_filter or active['q']),
        'registry_count': sum(1 for row in rows if row['in_registry']),
    }


def _skill_row(spec: matrix.SkillSpec, skill: Skill | None) -> dict:
    in_registry = skill is not None
    status = skill.status if in_registry else 'draft'
    if in_registry:
        status_label = SKILL_STATUS_LABELS.get(status, status)
    else:
        status_label = SKILL_NOT_REGISTERED_LABEL
    return {
        'code': spec.code,
        'title': spec.title,
        'discipline': spec.discipline,
        'stage': spec.stage,
        'stage_label': matrix.STAGE_LABELS[spec.stage],
        'function': spec.function,
        'function_title': matrix.FUNCTION_TITLES[spec.function],
        'applicability': spec.applicability,
        'applicability_mark': matrix.APPLICABILITY_MARKS[spec.applicability],
        'applicability_label': APPLICABILITY_LABELS[spec.applicability],
        'leading': spec.leading,
        'linear': spec.linear,
        'status': status,
        'status_label': status_label,
        'in_registry': in_registry,
        'version': skill.version if in_registry else None,
        'skill_title': skill.title if in_registry else '',
    }


def _grant_row(grant: SkillGrant) -> dict:
    return {
        'pk': grant.pk,
        'skill_code': grant.skill.code,
        'skill_version': grant.skill.version,
        'skill_status': grant.skill.status,
        'status': grant.status,
        'status_label': grant.get_status_display(),
        'granted_by': grant.granted_by,
        'granted_at': grant.granted_at,
        'attested_at': grant.attested_at,
        'attested_by': grant.attested_by,
        'attestation_ref': grant.attestation_ref,
        'eval_ref': grant.eval_ref,
        'revoked_at': grant.revoked_at,
        'revoked_by': grant.revoked_by,
        'revoke_reason': grant.revoke_reason,
    }


def _policy(position: Position | None, position_code: str = '') -> dict:
    """Политика должности: факт из БД, иначе — проект v2 (ждёт владельца)."""
    if position is not None:
        allowed, ignored = agent_tools.effective_tools(
            position.code, list(position.tools or ()),
        )
        return {
            'source': 'registry',
            'source_label': 'реестр БД (факт)',
            'primary_model': position.primary_model,
            'fallback_model': position.fallback_model,
            'task_cost_limit': position.task_cost_limit,
            'task_time_limit_seconds': position.task_time_limit_seconds,
            'parallel_tasks': position.parallel_tasks,
            'tools': list(allowed),
            'tools_ignored': [dict(item) for item in ignored],
            'propose_artifacts': list(position.propose_artifacts or ()),
            'proposal': False,
        }
    return {
        'source': 'proposal',
        'source_label': 'проект v2 (требует подтверждения владельца)',
        'primary_model': agent_registry.PROPOSAL_PRIMARY_MODEL,
        'fallback_model': agent_registry.PROPOSAL_FALLBACK_MODEL,
        'task_cost_limit': agent_registry.PROPOSAL_TASK_COST_LIMIT,
        'task_time_limit_seconds': agent_registry.PROPOSAL_TASK_TIME_LIMIT_SECONDS,
        'parallel_tasks': agent_registry.PROPOSAL_PARALLEL_TASKS,
        'tools': list(agent_tools.POSITION_TOOLS.get(position_code, ())),
        'tools_ignored': [],
        'propose_artifacts': list(agent_registry.PROPOSAL_ARTIFACTS),
        'proposal': True,
    }


def build_detail(position_code: str) -> dict | None:
    """Карточка должности по каноническому коду; неизвестный код → ``None``."""
    spec = matrix.POSITION_BY_CODE.get(str(position_code or ''))
    if spec is None:
        return None
    skills = SKILLS_BY_POSITION[spec.code]
    codes = [skill.code for skill in skills]
    position = find_position(spec.code)
    latest: dict[str, Skill] = {}
    if codes:
        for skill in Skill.objects.filter(code__in=codes).order_by('code', '-version'):
            latest.setdefault(skill.code, skill)
    skill_rows = [_skill_row(item, latest.get(item.code)) for item in skills]
    grants = []
    if position is not None:
        grants = [
            _grant_row(grant)
            for grant in SkillGrant.objects.filter(position=position)
            .select_related('skill')
            .order_by('skill__code', 'skill__version', 'pk')
        ]
    function_codes = [
        function for function in matrix.FUNCTIONS
        if any(skill.function == function for skill in skills)
    ]
    discipline_codes = [
        discipline.code for discipline in matrix.DISCIPLINES
        if any(skill.discipline == discipline.code for skill in skills)
    ]
    stage_codes = [
        stage for stage in matrix.STAGES
        if any(skill.stage == stage for skill in skills)
    ]
    status_counts = {'draft': 0, 'approved': 0, 'retired': 0}
    for row in skill_rows:
        status_counts[row['status']] = status_counts.get(row['status'], 0) + 1
    leading = any(skill.leading for skill in skills)
    if leading:
        role_label = 'ведущая должность (разработка)'
    elif skills:
        role_label = 'ролевая должность'
    else:
        role_label = 'без навыков в матрице v2'
    return {
        'position': {
            'code': spec.code,
            'title': spec.title,
            'origin': spec.origin,
            'origin_label': ORIGIN_LABELS.get(spec.origin, spec.origin),
            'replaces': list(spec.replaces),
            'note': spec.note,
            'department': position.department if position else DEFAULT_DEPARTMENT,
            'in_registry': position is not None,
            'registry_status': position.status if position else '',
            'registry_status_label': (
                position.get_status_display() if position else STATUS_NOT_REGISTERED
            ),
        },
        'functions': [
            {'code': code, 'title': matrix.FUNCTION_TITLES[code]}
            for code in function_codes
        ],
        'disciplines': [
            {'code': code, 'title': matrix.DISCIPLINE_BY_CODE[code].title}
            for code in discipline_codes
        ],
        'stages': [
            {'code': code, 'label': matrix.STAGE_LABELS[code]}
            for code in stage_codes
        ],
        'leading': leading,
        'role_label': role_label,
        'skills': skill_rows,
        'skills_count': len(skill_rows),
        'status_counts': status_counts,
        'grants': grants,
        'active_grants': [row for row in grants if row['status'] == 'active'],
        'attestation_history': grants,
        'policy': _policy(position, spec.code),
        'position_pk': position.pk if position is not None else None,
    }
