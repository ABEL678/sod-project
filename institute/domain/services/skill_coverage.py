"""Покрытие «должность × дисциплина × стадия × функция» (волна 4, шаг 4.3).

Только чтение. Источник состава — матрица v2 (``agent_skills``): каждый навык
назначен одной или нескольким должностям (ведущие дисциплин — разработка,
ролевые должности — расчёт/чертёж/нормоконтроль/проверка). Источник факта —
реестр БД: последняя версия ``Skill`` по коду, выдачи ``SkillGrant``
(активная выдача = ``grant.status='active'`` на ``Skill.status='approved'``).

Статусы строки (по убыванию приоритета):
``active`` — активная аттестованная выдача; ``approved`` — версия утверждена,
но активной выдачи должности нет; ``draft`` — черновик; ``retired`` — выведен;
``missing`` — навыка нет в реестре БД (в матрице есть, в БД не заведён).

Панель не пишет в БД и не аттестует: переаттестация — только человеческий
путь (интерфейс института «Выдачи навыков» / «Навыки и аттестация», ссылки
видны администратору). Kept-должности прода хранятся с прод-кодами — слой
алиасов ``position_aliases`` сопоставляет их с каноническими slug-ами v2.
"""

from __future__ import annotations

from institute.domain import agent_skills as matrix
from institute.domain.models import Position, Skill, SkillGrant
from institute.domain.position_aliases import (
    canonical_position_code,
    position_code_variants,
)

STATUS_LABELS = {
    'missing': 'нет в реестре (draft)',
    'draft': 'черновик (draft)',
    'approved': 'утверждён, выдачи нет',
    'active': 'активная выдача',
    'retired': 'выведен (retired)',
}
FILTER_STATUSES = (
    'active', 'approved', 'draft', 'missing', 'retired', 'not_attested',
)
STATUS_ORDER = ('active', 'approved', 'draft', 'retired', 'missing')
MANAGEMENT_HINT = (
    'Аттестация, выдача и переаттестация — только человеком (И6): администратор '
    'института в интерфейсе института — «Выдачи навыков» (SkillGrant) и '
    '«Навыки и аттестация» (Skill). '
    'Автоматических подтверждений нет.'
)


def clean_filters(params) -> dict:
    params = params or {}
    position = canonical_position_code(
        str(params.get('position') or '').strip()[:64],
    )
    if position not in matrix.POSITION_BY_CODE:
        position = ''
    discipline = str(params.get('discipline') or '').strip().upper()
    if discipline not in matrix.DISCIPLINE_BY_CODE:
        discipline = ''
    stage = str(params.get('stage') or '').strip().upper()
    if stage not in matrix.STAGES:
        stage = ''
    function = str(params.get('function') or '').strip()
    if function not in matrix.FUNCTIONS:
        function = ''
    status = str(params.get('status') or '').strip()
    if status not in FILTER_STATUSES:
        status = ''
    return {
        'position': position, 'discipline': discipline, 'stage': stage,
        'function': function, 'status': status,
    }


def _grant_row(grant):
    return {
        'pk': grant.pk,
        'status': grant.status,
        'status_label': grant.get_status_display(),
        'skill_version': grant.skill.version,
        'attested_by': grant.attested_by or '',
        'attested_at': grant.attested_at,
        'attestation_ref': grant.attestation_ref or '',
        'eval_ref': grant.eval_ref or '',
        'owner': grant.owner or '',
    }


def _load_facts(skill_codes):
    latest: dict[str, Skill] = {}
    for skill in Skill.objects.filter(code__in=list(skill_codes)).order_by(
        'code', '-version',
    ):
        latest.setdefault(skill.code, skill)
    grants_by_key: dict[tuple[str, str], list] = {}
    for grant in (
        SkillGrant.objects.filter(skill__code__in=list(skill_codes))
        .select_related('skill', 'position')
        .order_by('pk')
    ):
        grants_by_key.setdefault(
            (canonical_position_code(grant.position.code), grant.skill.code), [],
        ).append(grant)
    return latest, grants_by_key


def build_coverage(raw_filters=None) -> dict:
    """Строки покрытия, итоги и фильтры; ничего не пишет."""
    filters = clean_filters(raw_filters)
    latest, grants_by_key = _load_facts(matrix.SKILL_CODES)
    variant_to_canonical: dict[str, str] = {}
    for code in matrix.POSITION_CODES:
        for variant in position_code_variants(code):
            variant_to_canonical.setdefault(variant, code)
    positions: dict[str, Position] = {}
    for position in Position.objects.filter(code__in=list(variant_to_canonical)):
        canonical = variant_to_canonical.get(position.code)
        if canonical is None:
            continue
        if canonical not in positions or position.code == canonical:
            positions[canonical] = position
    rows = []
    all_counts = {key: 0 for key in STATUS_ORDER}
    for spec in matrix.SKILLS:
        skill = latest.get(spec.code)
        for position_code in spec.positions:
            grants = grants_by_key.get((position_code, spec.code), [])
            active = [
                grant for grant in grants
                if grant.status == 'active' and grant.skill.status == 'approved'
            ]
            latest_grant = grants[-1] if grants else None
            if skill is None:
                status = 'missing'
            elif active:
                status = 'active'
            elif skill.status == 'retired':
                status = 'retired'
            elif skill.status == 'approved':
                status = 'approved'
            else:
                status = 'draft'
            all_counts[status] += 1
            if filters['position'] and position_code != filters['position']:
                continue
            if filters['discipline'] and spec.discipline != filters['discipline']:
                continue
            if filters['stage'] and spec.stage != filters['stage']:
                continue
            if filters['function'] and spec.function != filters['function']:
                continue
            if filters['status'] == 'not_attested' and status == 'active':
                continue
            if filters['status'] and filters['status'] != 'not_attested' \
                    and status != filters['status']:
                continue
            position = positions.get(position_code)
            rows.append({
                'position_code': position_code,
                'position_title': (
                    position.title if position else
                    matrix.POSITION_BY_CODE[position_code].title
                ),
                'position_in_registry': position is not None,
                'discipline': spec.discipline,
                'discipline_title': matrix.DISCIPLINE_BY_CODE[spec.discipline].title,
                'stage': spec.stage,
                'stage_label': matrix.STAGE_LABELS[spec.stage],
                'function': spec.function,
                'function_title': matrix.FUNCTION_TITLES[spec.function],
                'skill_code': spec.code,
                'skill_title': spec.title,
                'status': status,
                'status_label': STATUS_LABELS[status],
                'in_registry': skill is not None,
                'skill_version': skill.version if skill else None,
                'eval_ref': (skill.eval_ref or '') if skill else '',
                'owner': (skill.owner or '') if skill else '',
                'active_grant': _grant_row(active[0]) if active else None,
                'latest_grant': _grant_row(latest_grant) if latest_grant else None,
            })
    shown_counts = {key: 0 for key in STATUS_ORDER}
    for row in rows:
        shown_counts[row['status']] += 1
    missing_codes = sorted({
        spec.code for spec in matrix.SKILLS if spec.code not in latest
    })
    counts_global = {
        'pairs_total': sum(all_counts.values()),
        'rows': len(rows),
        'skills_total': len(matrix.SKILLS),
        'skills_in_registry': len(latest),
        'missing_skill_codes': len(missing_codes),
        'by_status': all_counts,
        'shown_by_status': shown_counts,
        'active_grants': all_counts['active'],
        'not_attested_rows': sum(
            count for key, count in all_counts.items() if key != 'active'
        ),
    }
    return {
        'filters': filters,
        'rows': rows,
        'counts': counts_global,
        'missing_codes': missing_codes[:50],
        'missing_preview_truncated': len(missing_codes) > 50,
        'status_choices': [
            {'code': code, 'label': STATUS_LABELS[code]}
            for code in STATUS_ORDER
        ] + [{'code': 'not_attested', 'label': 'не аттестовано (любой не active)'}],
        'position_choices': [
            {'code': item.code, 'title': item.title} for item in matrix.POSITIONS
        ],
        'discipline_choices': [
            {'code': item.code, 'title': item.title} for item in matrix.DISCIPLINES
        ],
        'stage_choices': [
            {'code': code, 'label': matrix.STAGE_LABELS[code]}
            for code in matrix.STAGES
        ],
        'function_choices': [
            {'code': code, 'title': matrix.FUNCTION_TITLES[code]}
            for code in matrix.FUNCTIONS
        ],
        'has_filters': any(filters.values()),
        'management_hint': MANAGEMENT_HINT,
    }
