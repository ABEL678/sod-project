"""S-45 (FR-25): сервис реестра покрытия разделов проекта.

Правила покрытия (``compute_coverage``):

* ``covered`` — позиция действующая, назначены должность, версия скилла и
  выдача, должность ``active``, скилл ``approved``, выдача ``active`` и
  принадлежит этой паре должность×скилл, инструменты (необходимые позиции и
  объявленные шагами скилла) входят в allowlist должности; звено (если
  задано) действующее и той же компании/проекта/раздела/должности;
* ``human_only`` — явное действующее решение «только человек»: ответственный
  человек, роль, обязанность, обоснование и срок в будущем (не истёк);
* ``partial`` — назначение неполное/недействительное (выдача отозвана,
  скилл не утверждён, должность не active, инструмент не выдан, звено
  в архиве, срок «только человек» истёк);
* ``uncovered`` — нет ни назначения, ни решения;
* ``archived`` — позиция или запись реестра в архиве (не покрытие).

«Незакрытая позиция требует решения»: позиции со статусом не ``covered`` и
не ``human_only`` перечисляет ``uncovered_items``; закрыть их можно только
решением уполномоченного (``assign_skill_unit`` / ``human_only``). Простой
«пометить covered» функции нет — статус не хранится, а вычисляется.

Решения — только через сервис (``assign_skill_unit``, ``decide_human_only``,
``reopen_item``, ``archive_item``); проверка прав — ``access`` (admin/gip/
superuser или владелец записи; обычный viewer — только чтение). Каждое
изменение — новая строка append-only журнала ``CoverageDecision``; повтор
того же решения идемпотентен (новая строка не создаётся). Сервис не пишет
в ``Issue``/``Document``/``DocumentVersion``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from institute.domain import access
from institute.domain.coverage_models import (
    CoverageDecision,
    CoverageDecisionAction,
    CoverageItem,
    CoverageRecordStatus,
    CoverageSection,
    CoverageStatus,
)
from institute.domain.models import (
    GrantStatus,
    PositionStatus,
    SkillGrant,
    SkillStatus,
)

MAX_TEXT = 4000
_UNSET = object()


# --------------------------------------------------------------------------
# Расчёт покрытия
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class CoverageResult:
    """Вычисленный статус позиции и причины (без хранения в БД)."""

    status: str
    reasons: tuple[str, ...] = ()
    tools_granted: tuple[str, ...] = ()
    tools_missing: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        return CoverageStatus(self.status).label

    @property
    def requires_decision(self) -> bool:
        return self.status not in (CoverageStatus.COVERED, CoverageStatus.HUMAN_ONLY)


@dataclass(frozen=True)
class CoverageEntry:
    """Позиция реестра + вычисленный статус (для панели/списков)."""

    item: CoverageItem
    result: CoverageResult

    @property
    def requires_decision(self) -> bool:
        return self.result.status not in (
            CoverageStatus.COVERED, CoverageStatus.HUMAN_ONLY,
        )


def _tools_of_position(position) -> tuple[str, ...]:
    if position is None:
        return ()
    return tuple(sorted({
        str(tool).strip() for tool in (position.tools or ())
        if str(tool).strip()
    }))


def _tools_of_skill(skill) -> tuple[str, ...]:
    if skill is None:
        return ()
    tools: set[str] = set()
    for step in skill.steps.all():
        for tool in (step.tools or ()):
            value = str(tool).strip()
            if value:
                tools.add(value)
    return tuple(sorted(tools))


def _human_zone_complete(item: CoverageItem) -> bool:
    return bool(
        item.human_owner_id
        and (item.human_role or '').strip()
        and (item.human_duty or '').strip()
        and (item.human_reason or '').strip()
        and item.human_due_date is not None
    )


def _human_zone_empty(item: CoverageItem) -> bool:
    return not (
        item.human_owner_id
        or (item.human_role or '').strip()
        or (item.human_duty or '').strip()
        or (item.human_reason or '').strip()
        or item.human_due_date is not None
    )


def _assignment_empty(item: CoverageItem) -> bool:
    return not (item.position_id or item.skill_id or item.grant_id or item.link_id)


def compute_coverage(
    item: CoverageItem, *, today: date | None = None,
) -> CoverageResult:
    """Вычислить статус покрытия позиции (см. правила в модуле)."""
    section = item.section
    if (
        item.status == CoverageRecordStatus.ARCHIVED
        or section.status == CoverageRecordStatus.ARCHIVED
    ):
        return CoverageResult(CoverageStatus.ARCHIVED, ('archived',))
    today = today or timezone.localdate()

    if _human_zone_complete(item):
        if item.human_due_date < today:
            return CoverageResult(CoverageStatus.PARTIAL, ('human_due_expired',))
        if item.grant_id or item.position_id or item.skill_id:
            # Обе зоны одновременно недопустимы — не молчаливое покрытие.
            return CoverageResult(CoverageStatus.PARTIAL, ('ambiguous_zone',))
        return CoverageResult(CoverageStatus.HUMAN_ONLY, ('human_only_decision',))
    if not _human_zone_empty(item):
        return CoverageResult(CoverageStatus.PARTIAL, ('human_zone_incomplete',))
    if _assignment_empty(item):
        return CoverageResult(CoverageStatus.UNCOVERED, ('no_decision',))

    reasons: list[str] = []
    position = item.position
    skill = item.skill
    grant = item.grant
    if not item.position_id or not item.skill_id:
        reasons.append('assignment_incomplete')
    if grant is None:
        reasons.append('grant_missing')
    else:
        if grant.status != GrantStatus.ACTIVE:
            reasons.append('grant_not_active')
        if item.position_id and grant.position_id != item.position_id:
            reasons.append('grant_position_mismatch')
        if item.skill_id and grant.skill_id != item.skill_id:
            reasons.append('grant_skill_mismatch')
    if position is not None and position.status != PositionStatus.ACTIVE:
        reasons.append('position_not_active')
    if skill is not None and skill.status != SkillStatus.APPROVED:
        reasons.append('skill_not_approved')
    if item.link_id:
        link = item.link
        if getattr(link, 'status', '') != 'active':
            reasons.append('link_not_active')
        if link.company_id != section.company_id:
            reasons.append('link_foreign_company')
        if link.project_id != section.project_id:
            reasons.append('link_foreign_project')
        if item.position_id and link.agent_position_id != item.position_id:
            reasons.append('link_position_mismatch')
        if (
            section.section_id
            and link.section_id
            and link.section_id != section.section_id
        ):
            reasons.append('link_section_mismatch')

    granted = _tools_of_position(position)
    declared = _tools_of_skill(skill)
    required = {
        str(tool).strip() for tool in (item.required_tools or ())
        if str(tool).strip()
    }
    missing = tuple(sorted((required | set(declared)) - set(granted)))
    if missing and position is not None:
        reasons.append('tools_not_granted')

    if reasons:
        return CoverageResult(
            CoverageStatus.PARTIAL,
            tuple(dict.fromkeys(reasons)),
            tools_granted=granted,
            tools_missing=missing,
        )
    return CoverageResult(
        CoverageStatus.COVERED,
        ('active_skill_unit',),
        tools_granted=granted,
        tools_missing=(),
    )


def make_entry(item: CoverageItem, *, today: date | None = None) -> CoverageEntry:
    return CoverageEntry(item=item, result=compute_coverage(item, today=today))


def build_coverage_entries(items, *, today: date | None = None) -> list[CoverageEntry]:
    """Список позиций с вычисленным покрытием (порядок — code, pk)."""
    today = today or timezone.localdate()
    return [make_entry(item, today=today) for item in items]


def uncovered_items(items=None, *, today: date | None = None) -> list[CoverageEntry]:
    """Незакрытые позиции (требуют решения уполномоченного).

    Если ``items`` не передан — все позиции реестра (для панели фильтр по
    доступным проектам применяет вызывающая сторона).
    """
    if items is None:
        items = CoverageItem.objects.select_related(
            'section', 'position', 'skill', 'grant', 'grant__skill',
            'link', 'human_owner',
        ).all()
    entries = build_coverage_entries(items, today=today)
    return [entry for entry in entries if entry.requires_decision]


def summarize(entries) -> dict[str, int]:
    """Счётчики по статусам покрытия (для панели/отчёта)."""
    counts = {value: 0 for value, _ in CoverageStatus.choices}
    for entry in entries:
        counts[entry.result.status] = counts.get(entry.result.status, 0) + 1
    counts['requires_decision'] = sum(1 for e in entries if e.requires_decision)
    return counts


# --------------------------------------------------------------------------
# Служебные помощники
# --------------------------------------------------------------------------

def _clean_text(value, *, field_name: str, required: bool, label: str, max_len=MAX_TEXT) -> str:
    text = (value or '').strip()
    if required and not text:
        raise ValidationError({field_name: f'{label} обязательно.'})
    if len(text) > max_len:
        raise ValidationError(
            {field_name: f'{label} слишком длинное (максимум {max_len} символов).'},
        )
    return text


def _actor_role(actor) -> str:
    profile = getattr(actor, 'userprofile', None)
    return (getattr(profile, 'role', '') or '')[:32]


def _actor_name(actor) -> str:
    getter = getattr(actor, 'get_full_name', None)
    full = getter() if callable(getter) else ''
    return ((full or getattr(actor, 'username', '') or '')).strip()[:150]


def _locked_item(item: CoverageItem) -> CoverageItem:
    # Только строка позиции под блокировкой: nullable-связи (должность/скилл/
    # выдача/звено/человек) подгружаются лениво — FOR UPDATE по outer join
    # PostgreSQL не допускает.
    current = CoverageItem.objects.select_for_update().filter(pk=item.pk).first()
    if current is None:
        raise ValidationError('Позиция реестра покрытия не найдена.')
    return current


def _ensure_decide(actor, section: CoverageSection) -> None:
    access.ensure_decide_coverage(actor, section)
    access.ensure_company_registry_access(actor, section.company_id)


def _ensure_active(item: CoverageItem) -> None:
    if item.status != CoverageRecordStatus.ACTIVE:
        raise ValidationError(
            'Позиция в архиве — сначала выполните пересмотр (reopen), '
            'затем принимайте новое решение.',
        )
    if item.section.status != CoverageRecordStatus.ACTIVE:
        raise ValidationError(
            'Запись реестра в архиве — решения по её позициям недоступны.',
        )


def _decision(
    *, item: CoverageItem, actor, action: str, reason: str, payload: dict,
) -> CoverageDecision:
    return CoverageDecision.objects.create(
        item=item,
        action=str(action),
        reason=reason,
        actor=actor,
        actor_name=_actor_name(actor),
        actor_role=_actor_role(actor),
        payload=payload,
    )


def _item_snapshot(item: CoverageItem) -> dict:
    return {
        'item_id': item.pk,
        'status': item.status,
        'position_id': item.position_id,
        'skill_id': item.skill_id,
        'grant_id': item.grant_id,
        'link_id': item.link_id,
        'required_tools': list(item.required_tools or ()),
        'human_owner_id': item.human_owner_id,
        'human_role': item.human_role,
        'human_duty': item.human_duty,
        'human_reason': item.human_reason,
        'human_due_date': (
            item.human_due_date.isoformat() if item.human_due_date else ''
        ),
    }


def _save_fields(item: CoverageItem, names) -> None:
    item.save(update_fields=[*names, 'updated_at'])


# --------------------------------------------------------------------------
# Создание/загрузка реестра
# --------------------------------------------------------------------------

@transaction.atomic
def create_coverage_section(
    *,
    actor,
    company,
    project,
    code: str,
    title: str,
    section=None,
    document=None,
    description: str = '',
    owner=None,
    source: str = 'manual',
) -> CoverageSection:
    """Создать (идемпотентно) запись реестра по разделу/подразделу/документу.

    Создавать запись вправе только admin/gip/superuser своей компании;
    владелец записи (``owner``) получает право решений по ней.
    """
    access.ensure_manage_coverage(actor)
    access.ensure_company_registry_access(actor, getattr(company, 'pk', None))
    code = _clean_text(code, field_name='code', required=True, label='Код записи', max_len=64)
    title = _clean_text(title, field_name='title', required=True, label='Название', max_len=255)
    description = _clean_text(description, field_name='description', required=False,
                              label='Описание')
    source = _clean_text(source, field_name='source', required=False, label='Источник',
                         max_len=128) or 'manual'
    if getattr(project, 'company_id', None) != getattr(company, 'pk', None):
        raise ValidationError({'project': 'Проект не принадлежит указанной компании.'})
    if section is not None and section.project_id != project.pk:
        raise ValidationError({'section': 'Раздел не принадлежит указанному проекту.'})
    if document is not None:
        if section is None:
            raise ValidationError({'document': 'Документ указывается только вместе с разделом.'})
        if document.project_id != project.pk or document.section_id != section.pk:
            raise ValidationError({'document': 'Документ не принадлежит указанному разделу/проекту.'})

    existing = CoverageSection.objects.filter(
        company=company, project=project, section=section, document=document, code=code,
    ).first()
    if existing is not None:
        if existing.title == title and existing.description == description:
            return existing
        raise ValidationError(
            {'code': 'Запись с таким кодом уже есть в этом разделе/проекте.'},
        )

    obj = CoverageSection(
        company=company, project=project, section=section, document=document,
        code=code, title=title, description=description,
        owner=owner or actor, source=source, created_by=actor,
    )
    obj.full_clean()
    obj.save()
    return obj


@transaction.atomic
def add_coverage_item(
    *,
    actor,
    section: CoverageSection,
    code: str,
    title: str,
    description: str = '',
    required_tools=(),
    owner=None,
    source: str = 'manual',
) -> CoverageItem:
    """Добавить функцию/работу в раздел реестра (идемпотентно по коду).

    Добавлять позиции вправе admin/gip/superuser или владелец записи.
    """
    _ensure_decide(actor, section)
    code = _clean_text(code, field_name='code', required=True, label='Код позиции', max_len=64)
    title = _clean_text(title, field_name='title', required=True, label='Функция/работа',
                        max_len=255)
    description = _clean_text(description, field_name='description', required=False,
                              label='Описание')
    source = _clean_text(source, field_name='source', required=False, label='Источник',
                         max_len=128) or 'manual'
    tools = sorted({str(tool).strip() for tool in (required_tools or ()) if str(tool).strip()})
    existing = CoverageItem.objects.filter(section=section, code=code).first()
    if existing is not None:
        if existing.title == title and existing.description == description:
            return existing
        raise ValidationError(
            {'code': 'Позиция с таким кодом уже есть в этом разделе реестра.'},
        )
    obj = CoverageItem(
        section=section, code=code, title=title, description=description,
        required_tools=tools, owner=owner or actor, source=source, created_by=actor,
    )
    obj.full_clean()
    obj.save()
    return obj


def get_section_items(section: CoverageSection):
    """Позиции раздела реестра с предзагрузкой связей для расчёта покрытия."""
    return (
        section.items.select_related(
            'section', 'position', 'skill', 'grant', 'grant__skill',
            'grant__position', 'link', 'human_owner',
        )
        .prefetch_related('skill__steps')
        .order_by('code', 'pk')
    )


def section_entries(section: CoverageSection, *, today: date | None = None):
    return build_coverage_entries(get_section_items(section), today=today)


# --------------------------------------------------------------------------
# Решения
# --------------------------------------------------------------------------

def _missing_tools(item: CoverageItem, position, skill) -> tuple[str, ...]:
    granted = set(_tools_of_position(position))
    required = {
        str(tool).strip() for tool in (item.required_tools or ())
        if str(tool).strip()
    }
    declared = set(_tools_of_skill(skill))
    return tuple(sorted((required | declared) - granted))


@transaction.atomic
def assign_skill_unit(
    item: CoverageItem,
    *,
    actor,
    skill=None,
    position=None,
    grant: SkillGrant | None = None,
    link=None,
    reason: str = '',
) -> CoverageItem:
    """Решение «назначить скилл + звено/должность».

    Нужна действующая выдача ``SkillGrant`` (``active``), утверждённая
    версия скилла (``approved``) и действующая должность (``active``);
    инструменты скилла/позиции — в allowlist должности. ``grant`` можно
    передать явно (тогда он и назначается) либо выводится из пары
    должность+скилл. ``link`` (звено S-36) необязателен, но если задан —
    обязан быть действующим и той же компании/проекта/раздела/должности.
    """
    section = item.section
    _ensure_decide(actor, section)
    reason = _clean_text(reason, field_name='reason', required=False, label='Обоснование')

    if grant is not None:
        if position is not None and grant.position_id != position.pk:
            raise ValidationError({'grant': 'Выдача выдана другой должности.'})
        if skill is not None and grant.skill_id != skill.pk:
            raise ValidationError({'grant': 'Выдача выдана другому скиллу.'})
        position = grant.position
        skill = skill or grant.skill
    if position is None and link is not None:
        position = link.agent_position
    if position is None:
        raise ValidationError({'position': 'Нужна должность (или звено с должностью).'})
    if skill is None:
        raise ValidationError({'skill': 'Нужна версия скилла.'})
    if link is not None:
        if getattr(link, 'status', '') != 'active':
            raise ValidationError({'link': 'Звено в архиве — назначить его нельзя.'})
        if link.agent_position_id != position.pk:
            raise ValidationError({'link': 'Звено относится к другой должности агента.'})

    current = _locked_item(item)
    _ensure_active(current)
    if position.status != PositionStatus.ACTIVE:
        raise ValidationError(
            {'position': 'Должность не действующая (нужен статус active).'},
        )
    if skill.status != SkillStatus.APPROVED:
        raise ValidationError(
            {'skill': 'Версия скилла не утверждена (нужен статус approved).'},
        )

    if grant is None:
        grant = (
            SkillGrant.objects.filter(
                position=position, skill=skill, status=GrantStatus.ACTIVE,
            )
            .select_related('position', 'skill')
            .first()
        )
    if grant is None or grant.status != GrantStatus.ACTIVE:
        raise ValidationError(
            {'grant': 'Нет действующей аттестованной выдачи (active SkillGrant) '
                      'для выбранных должности и скилла.'},
        )
    if grant.position_id != position.pk or grant.skill_id != skill.pk:
        raise ValidationError(
            {'grant': 'Выдача не соответствует выбранным должности и скиллу.'},
        )
    if link is not None:
        if link.company_id != section.company_id:
            raise ValidationError({'link': 'Звено другой компании.'})
        if link.project_id != section.project_id:
            raise ValidationError({'link': 'Звено другого проекта.'})
        if section.section_id and link.section_id not in (None, section.section_id):
            raise ValidationError({'link': 'Звено другого раздела.'})
    missing = _missing_tools(current, position, skill)
    if missing:
        raise ValidationError(
            {'grant': 'Инструменты не выданы должностью (allowlist): '
                      + ', '.join(missing) + '.'},
        )

    link_id = link.pk if link is not None else None
    same_assignment = (
        current.status == CoverageRecordStatus.ACTIVE
        and current.position_id == position.pk
        and current.skill_id == skill.pk
        and current.grant_id == grant.pk
        and current.link_id == link_id
    )
    if same_assignment and _human_zone_empty(current):
        return current

    before = _item_snapshot(current)
    current.position = position
    current.skill = skill
    current.grant = grant
    current.link = link
    current.human_owner = None
    current.human_role = ''
    current.human_duty = ''
    current.human_reason = ''
    current.human_due_date = None
    current.status = CoverageRecordStatus.ACTIVE
    _save_fields(current, [
        'position', 'skill', 'grant', 'link', 'human_owner', 'human_role',
        'human_duty', 'human_reason', 'human_due_date', 'status',
    ])
    _decision(
        item=current, actor=actor, action=CoverageDecisionAction.ASSIGN_SKILL_UNIT,
        reason=reason,
        payload={
            'before': before,
            'after': _item_snapshot(current),
            'grant_id': grant.pk,
            'position_id': position.pk,
            'skill_id': skill.pk,
            'link_id': link_id,
            'tools_granted': list(_tools_of_position(position)),
        },
    )
    return current


@transaction.atomic
def decide_human_only(
    item: CoverageItem,
    *,
    actor,
    responsible=None,
    role: str = '',
    duty: str = '',
    reason: str = '',
    due_date: date | str | None = None,
) -> CoverageItem:
    """Решение «только человек»: ответственный, роль, обязанность, обоснование, срок.

    Без ответственного/обоснования/срока решение не принимается (нельзя
    закрыть позицию голословно). Ответственный — действующий пользователь
    компании записи.
    """
    section = item.section
    _ensure_decide(actor, section)
    role = _clean_text(role, field_name='role', required=True, label='Роль ответственного',
                       max_len=64)
    duty = _clean_text(duty, field_name='duty', required=True, label='Обязанность')
    reason = _clean_text(reason, field_name='reason', required=True, label='Обоснование')
    if responsible is None:
        raise ValidationError({'responsible': 'Нужен ответственный человек.'})
    if not getattr(responsible, 'is_authenticated', False) or not getattr(responsible, 'is_active', True):
        raise ValidationError({'responsible': 'Ответственный должен быть действующим пользователем.'})
    profile = getattr(responsible, 'userprofile', None)
    if profile is None or profile.company_id != section.company_id:
        if not getattr(responsible, 'is_superuser', False):
            raise ValidationError(
                {'responsible': 'Ответственный должен принадлежать компании записи.'},
            )
    if due_date in (None, ''):
        raise ValidationError({'due_date': 'Нужен срок пересмотра (дата).'})
    if isinstance(due_date, str):
        try:
            due_date = date.fromisoformat(due_date.strip())
        except ValueError as exc:
            raise ValidationError({'due_date': 'Некорректная дата срока (ГГГГ-ММ-ДД).'}) from exc
    if due_date < timezone.localdate():
        raise ValidationError({'due_date': 'Срок пересмотра не может быть в прошлом.'})

    current = _locked_item(item)
    _ensure_active(current)
    same = (
        current.status == CoverageRecordStatus.ACTIVE
        and _assignment_empty(current)
        and current.human_owner_id == responsible.pk
        and current.human_role == role
        and current.human_duty == duty
        and current.human_reason == reason
        and current.human_due_date == due_date
    )
    if same:
        return current

    before = _item_snapshot(current)
    current.position = None
    current.skill = None
    current.grant = None
    current.link = None
    current.human_owner = responsible
    current.human_role = role
    current.human_duty = duty
    current.human_reason = reason
    current.human_due_date = due_date
    current.status = CoverageRecordStatus.ACTIVE
    _save_fields(current, [
        'position', 'skill', 'grant', 'link', 'human_owner', 'human_role',
        'human_duty', 'human_reason', 'human_due_date', 'status',
    ])
    _decision(
        item=current, actor=actor, action=CoverageDecisionAction.HUMAN_ONLY,
        reason=reason,
        payload={
            'before': before,
            'after': _item_snapshot(current),
            'responsible_id': responsible.pk,
            'responsible_name': _actor_name(responsible),
            'role': role,
            'duty': duty,
            'due_date': due_date.isoformat(),
        },
    )
    return current


@transaction.atomic
def reopen_item(item: CoverageItem, *, actor, reason: str = '') -> CoverageItem:
    """Пересмотр/повторное открытие: снять назначение и зону человека.

    Позиция снова требует решения; история решений сохраняется. Повторное
    открытие уже открытой позиции идемпотентно (новая строка не пишется).
    """
    _ensure_decide(actor, item.section)
    reason = _clean_text(reason, field_name='reason', required=True, label='Причина пересмотра')
    current = _locked_item(item)
    if (
        current.status == CoverageRecordStatus.ACTIVE
        and _assignment_empty(current)
        and _human_zone_empty(current)
    ):
        return current
    before = _item_snapshot(current)
    current.position = None
    current.skill = None
    current.grant = None
    current.link = None
    current.human_owner = None
    current.human_role = ''
    current.human_duty = ''
    current.human_reason = ''
    current.human_due_date = None
    current.status = CoverageRecordStatus.ACTIVE
    _save_fields(current, [
        'position', 'skill', 'grant', 'link', 'human_owner', 'human_role',
        'human_duty', 'human_reason', 'human_due_date', 'status',
    ])
    _decision(
        item=current, actor=actor, action=CoverageDecisionAction.REOPEN,
        reason=reason,
        payload={'before': before, 'after': _item_snapshot(current)},
    )
    return current


@transaction.atomic
def archive_item(item: CoverageItem, *, actor, reason: str = '') -> CoverageItem:
    """Вывести позицию в архив (нужна причина): архив — не покрытие."""
    _ensure_decide(actor, item.section)
    reason = _clean_text(reason, field_name='reason', required=True, label='Причина архивации')
    current = _locked_item(item)
    if current.status == CoverageRecordStatus.ARCHIVED:
        return current
    before = _item_snapshot(current)
    current.status = CoverageRecordStatus.ARCHIVED
    _save_fields(current, ['status'])
    _decision(
        item=current, actor=actor, action=CoverageDecisionAction.ARCHIVE,
        reason=reason,
        payload={'before': before, 'after': _item_snapshot(current)},
    )
    return current


# --------------------------------------------------------------------------
# Журнал и выборки для панели
# --------------------------------------------------------------------------

def get_decisions(item: CoverageItem):
    """История решений по позиции: новые сверху."""
    return (
        CoverageDecision.objects.filter(item=item)
        .select_related('actor')
        .order_by('-decided_at', '-pk')
    )


def available_grants():
    """Действующие выдачи утверждённых скиллов действующих должностей (для формы)."""
    return (
        SkillGrant.objects.filter(
            status=GrantStatus.ACTIVE,
            position__status=PositionStatus.ACTIVE,
            skill__status=SkillStatus.APPROVED,
        )
        .select_related('position', 'skill')
        .order_by('position__code', 'skill__code', 'skill__version', 'pk')
    )


def available_links(section: CoverageSection):
    """Действующие звенья компании/проекта, покрывающие раздел записи."""
    from institute.domain.link_models import Link, LinkStatus

    links = Link.objects.filter(
        company_id=section.company_id,
        project_id=section.project_id,
        status=LinkStatus.ACTIVE,
    ).select_related('agent_position', 'human_user', 'agent_grant')
    if section.section_id:
        links = links.filter(Q(section__isnull=True) | Q(section_id=section.section_id))
    return links.order_by('pk')
