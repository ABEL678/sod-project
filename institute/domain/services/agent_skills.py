"""ORM-адаптер резолвера навыков института (матрица v2, волна 1).

Тонкая обёртка над чистым ``institute.domain.agent_skills``: читает фактические
активные разделы проекта (``Section``: ``code``, ``canonical_mark``,
``parent_code``, ``state``), стадию проекта (``Project.stage``) и активные
выдачи должности (``SkillGrant.status='active'`` на утверждённую версию
скилла). Ничего не пишет в БД и не импортирует ``storage`` — разделы проекта
приходят через отношения модели (границы ``institute`` сохранены).

Правила:

* навыки проекта = дисциплины его активных разделов × стадия проекта;
* навык доступен должности, только если он есть в матрице для этой должности
  и у должности есть активная (аттестованная) выдача на код навыка;
* ``folder`` сужает контекст до раздела папки (``Folder.section``);
  ``section_code`` — до одного раздела проекта;
* неопределённая/неизвестная стадия — ``ValueError`` (не тихий пустой набор).
"""

from __future__ import annotations

from institute.domain import agent_skills as matrix
from institute.domain.models import SkillGrant


def section_refs_from_sections(sections) -> tuple[matrix.SectionRef, ...]:
    """Ссылки ``SectionRef`` по активным разделам (архивные пропускаются)."""
    refs: list[matrix.SectionRef] = []
    for section in sections:
        if str(getattr(section, 'state', 'active') or 'active') != 'active':
            continue
        refs.append(matrix.SectionRef(
            code=str(getattr(section, 'code', '') or ''),
            canonical_mark=getattr(section, 'canonical_mark', None),
            parent_code=getattr(section, 'parent_code', None),
            state='active',
        ))
    return tuple(refs)


def project_section_refs(project, *, section_code: str | None = None, folder=None):
    """Активные разделы проекта (или один раздел / раздел папки) → ``SectionRef``."""
    queryset = project.sections.filter(state='active')
    if folder is not None:
        section_id = getattr(folder, 'section_id', None)
        if section_id is None:
            return ()
        queryset = queryset.filter(pk=section_id)
    elif section_code:
        queryset = queryset.filter(code=section_code)
    return section_refs_from_sections(queryset)


def granted_skill_codes(position) -> frozenset[str]:
    """Коды навыков с активной аттестованной выдачей должности."""
    if position is None or getattr(position, 'pk', None) is None:
        return frozenset()
    return frozenset(
        SkillGrant.objects.filter(
            position=position,
            status='active',
            skill__status='approved',
        ).values_list('skill__code', flat=True)
    )


def project_skill_catalog(
    project, *, section_code: str | None = None, folder=None,
) -> tuple[matrix.SkillSpec, ...]:
    """Все навыки матрицы, доступные проекту: дисциплины разделов × стадия."""
    stage = matrix.normalize_stage(getattr(project, 'stage', ''))
    refs = project_section_refs(project, section_code=section_code, folder=folder)
    disciplines = set(matrix.resolve_project_disciplines(refs))
    return tuple(
        spec for spec in matrix.SKILLS
        if spec.stage == stage and spec.discipline in disciplines
    )


def resolve_available_skills(
    project,
    position,
    *,
    section_code: str | None = None,
    folder=None,
    require_grant: bool = True,
) -> tuple[matrix.SkillMatch, ...]:
    """Навыки должности в контексте проекта (по умолчанию — только аттестованные).

    ``require_grant=False`` — матричный резолвер без фильтра по выдачам
    (предпросмотр «что доступно должности в этом контексте»).
    """
    stage = matrix.normalize_stage(getattr(project, 'stage', ''))
    refs = project_section_refs(project, section_code=section_code, folder=folder)
    granted = granted_skill_codes(position) if require_grant else None
    return matrix.resolve_skills(
        position.code, stage, refs, granted_skill_codes=granted,
    )
