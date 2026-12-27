"""Навыки должности для страницы редактора графа (только чтение).

Граф может быть привязан к должности института (``AgentGraph.position``).
В этом случае шаблон редактора показывает справочный блок «Навыки должности»:
перечень навыков матрицы v2, назначенных этой должности (по каноническому
slug и алиасам kept-должностей), с применимостью и числом активных выдач.

Блок — справочный: он не меняет граф и не является частью рантайма.
Рантайм подгружает применимые активные навыки из реестра при запуске агента
должности (проект + стадия + фактические разделы); здесь показывается полный
набор должности по матрице. Запросы: ровно один агрегат по выдачам (без N+1).
"""

from __future__ import annotations

from django.db.models import Count

from institute.domain import agent_skills as matrix
from institute.domain.position_aliases import canonical_position_code

__all__ = ['position_skills_overview']

#: Сколько навыков показывать развёрнуто; длиннее — прокручиваемая таблица.
_LONG_LIST_THRESHOLD = 10


def _active_grant_counts(position) -> dict[str, int]:
    """Число активных (аттестованных) выдач по коду навыка — один запрос."""
    from institute.domain.models import GrantStatus, SkillGrant

    rows = (
        SkillGrant.objects
        .filter(position=position, status=GrantStatus.ACTIVE)
        .values_list('skill__code')
        .annotate(total=Count('id'))
    )
    return {code: total for code, total in rows}


def position_skills_overview(position):
    """Справочные данные для блока «Навыки должности»; ``None`` — блока нет.

    Возвращает словарь:
    ``code``/``title`` — код и название должности как в карточке;
    ``rows`` — навыки матрицы, назначенные должности (код, название,
    дисциплина/стадия/функция, метка применимости, число активных выдач);
    ``is_long`` — список длинный (шаблон включает прокрутку).
    ``all_skills_count`` — всего навыков матрицы v2 (для ссылки «Все навыки (258)»).
    """
    if position is None:
        return None
    canonical = canonical_position_code(position.code)
    counts = _active_grant_counts(position)
    rows = []
    for spec in matrix.SKILLS:
        if canonical not in spec.positions:
            continue
        rows.append({
            'code': spec.code,
            'title': spec.title,
            'discipline': spec.discipline,
            'discipline_title': matrix.DISCIPLINE_BY_CODE[spec.discipline].title,
            'stage': spec.stage,
            'stage_label': matrix.STAGE_LABELS.get(spec.stage, spec.stage),
            'function': spec.function,
            'function_title': matrix.FUNCTION_TITLES.get(spec.function, spec.function),
            'applicability': matrix.APPLICABILITY_MARKS[spec.applicability],
            'active_grants': counts.get(spec.code, 0),
        })
    return {
        'code': position.code,
        'title': position.title,
        'rows': rows,
        'is_long': len(rows) > _LONG_LIST_THRESHOLD,
        'all_skills_count': len(matrix.SKILLS),
    }
