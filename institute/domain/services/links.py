"""S-36 (FR-23): сервисы звеньев (``Link``) и маршрутизация из выдач звена.

Звено связывает человека (``human_user``) с агентом-должностью
(``agent_position``/``agent_grant``) на проект/раздел/объект. Маршрут задачи
строится автоматически из действующих звеньев и только из действующих
(``active``) выдач ``SkillGrant`` утверждённых версий скиллов; человек и
агент не смешиваются (человек — субъект, должность/выдача — исполнитель).

Правила маршрута:
- только своя компания (``Link.company_id == company`` запроса), только
  ``Link.status == active``, должность ``active``, человек — член компании и
  не деактивирован, выдача ``SkillGrant`` — ``active``, скилл — ``approved``;
- архивированные/отозванные/чужие звенья, должности и выдачи не участвуют;
- инструменты — только явный allowlist должности ``Position.tools``; шаговые
  инструменты скилла вне allowlist не выдаются (цель исключается с причиной
  ``tool_not_granted``);
- приоритет/перекрытие детерминированы: побеждает более точная область
  (объект ``Issue``/``Document`` > раздел > проект), внутри одной точности —
  меньшее число ``priority``; равные по точности и приоритету звенья
  складываются (несколько агентов на одну область). Проигравшие перекрытия
  перечислены в ``RouteDecision.overridden`` — молчаливого выбора нет;
- нет маршрута — явный результат ``RouteDecision(routed=False, code=...)``;
  ``route_task``/``RouteDecision.require()`` поднимают ``RouteNotFound``.

Сервис ничего не пишет в ``Issue``/``Document``/``DocumentVersion``: только
собственные таблицы института (``Link``/``Brigade*``/``LinkAuditEvent``).
"""

from __future__ import annotations

from dataclasses import dataclass

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from institute.domain import access
from institute.domain.link_models import (
    OBJECT_DEPTH,
    AuditAction,
    Brigade,
    BrigadeMember,
    BrigadeStatus,
    Link,
    LinkAuditEvent,
    LinkStatus,
    object_scope,
)
from institute.domain.models import (
    GrantStatus,
    Position,
    SkillGrant,
    SkillStatus,
)
from institute.domain.route_types import (
    RouteDecision,
    RouteNotFound,
    RouteTarget,
)

LINK_EDITABLE_FIELDS = frozenset({
    'human_role', 'priority', 'agent_grant', 'project', 'section',
})
_UNSET = object()


# --------------------------------------------------------------------------
# Журнал аудита
# --------------------------------------------------------------------------

def _actor_authenticated(actor):
    if actor is not None and getattr(actor, 'is_authenticated', False):
        return actor
    return None


def _actor_label(actor) -> str:
    if actor is None:
        return ''
    getter = getattr(actor, 'get_username', None)
    if callable(getter):
        return str(getter())[:150]
    return str(getattr(actor, 'username', '') or '')[:150]


def record_audit(
    *, action, link=None, brigade=None, actor=None, payload=None,
) -> LinkAuditEvent:
    """Записать событие журнала звеньев/бригад (журнал не удаляется)."""
    return LinkAuditEvent.objects.create(
        link=link,
        brigade=brigade,
        action=str(action),
        actor=_actor_authenticated(actor),
        actor_label=_actor_label(actor),
        payload=dict(payload or {}),
    )


def _link_snapshot(link: Link) -> dict:
    content_type = link.object_content_type if link.object_content_type_id else None
    return {
        'link_id': link.pk,
        'company_id': link.company_id,
        'human_user_id': link.human_user_id,
        'human_role': link.human_role,
        'agent_position_id': link.agent_position_id,
        'agent_grant_id': link.agent_grant_id,
        'project_id': link.project_id,
        'section_id': link.section_id,
        'object_type': (
            f'{content_type.app_label}.{content_type.model}' if content_type else ''
        ),
        'object_id': link.object_id,
        'priority': link.priority,
        'status': str(link.status),
    }


def _locked_link(link) -> Link:
    current = Link.objects.select_for_update().filter(pk=link.pk).first()
    if current is None:
        raise ValidationError('Звено не найдено.')
    return current


# --------------------------------------------------------------------------
# CRUD звеньев
# --------------------------------------------------------------------------

@transaction.atomic
def create_link(
    *,
    actor,
    company,
    human_user,
    agent_position,
    project,
    owner=None,
    section=None,
    obj=None,
    agent_grant=None,
    human_role: str = '',
    priority: int = 100,
) -> Link:
    """Создать звено: человек + агент (должность/выдача) + проект/раздел/объект."""
    access.ensure_manage_links(actor)
    access.ensure_company_registry_access(actor, getattr(company, 'pk', None))
    link = Link(
        company=company,
        human_user=human_user,
        human_role=(human_role or '').strip(),
        agent_position=agent_position,
        agent_grant=agent_grant,
        project=project,
        section=section,
        owner=owner or actor,
        created_by=actor,
        priority=priority,
    )
    if obj is not None:
        link.object = obj
    link.full_clean()
    link.save()
    record_audit(
        action=AuditAction.LINK_CREATED, link=link, actor=actor,
        payload=_link_snapshot(link),
    )
    return link


@transaction.atomic
def update_link(link: Link, *, actor, obj=_UNSET, **changes) -> Link:
    """Изменить область/приоритет/подпись звена (человек и агент неизменяемы)."""
    access.ensure_manage_links(actor)
    access.ensure_company_registry_access(actor, link.company_id)
    unknown = set(changes) - LINK_EDITABLE_FIELDS
    if unknown:
        raise ValueError(f'Поля звена не редактируются сервисом: {sorted(unknown)}')
    current = _locked_link(link)
    before = _link_snapshot(current)
    for name, value in changes.items():
        if name == 'human_role':
            value = (value or '').strip()
        setattr(current, name, value)
    if obj is not _UNSET:
        current.object = obj
    current.full_clean()
    current.save()
    record_audit(
        action=AuditAction.LINK_UPDATED, link=current, actor=actor,
        payload={'before': before, 'after': _link_snapshot(current)},
    )
    return current


@transaction.atomic
def archive_link(link: Link, *, actor, reason: str = '') -> Link:
    """Архивировать звено (только admin/gip/superuser); архив не маршрутизируется."""
    access.ensure_manage_links(actor)
    access.ensure_company_registry_access(actor, link.company_id)
    current = _locked_link(link)
    if current.status == LinkStatus.ARCHIVED:
        raise ValidationError('Звено уже в архиве.')
    current.status = LinkStatus.ARCHIVED
    current.archived_at = timezone.now()
    current.archived_by = _actor_authenticated(actor)
    current.archive_reason = (reason or '').strip()
    current.save(update_fields=[
        'status', 'archived_at', 'archived_by', 'archive_reason', 'updated_at',
    ])
    record_audit(
        action=AuditAction.LINK_ARCHIVED, link=current, actor=actor,
        payload={'reason': current.archive_reason, 'link': _link_snapshot(current)},
    )
    return current


@transaction.atomic
def restore_link(link: Link, *, actor) -> Link:
    """Восстановить архивное звено в active (полная перевалидация)."""
    access.ensure_manage_links(actor)
    access.ensure_company_registry_access(actor, link.company_id)
    current = _locked_link(link)
    if current.status != LinkStatus.ARCHIVED:
        raise ValidationError('Восстановить можно только архивное звено.')
    current.status = LinkStatus.ACTIVE
    current.archived_at = None
    current.archived_by = None
    current.archive_reason = ''
    current.full_clean()
    current.save()
    record_audit(
        action=AuditAction.LINK_RESTORED, link=current, actor=actor,
        payload=_link_snapshot(current),
    )
    return current


@transaction.atomic
def delete_link(link: Link, *, actor) -> None:
    """Удалить архивное звено (admin/gip/superuser); журнал сохраняется.

    Действующее звено не удаляется (сначала архивация). Звено, входящее в
    бригаду, не удаляется, пока не исключено из неё (явный шаг).
    """
    access.ensure_manage_links(actor)
    access.ensure_company_registry_access(actor, link.company_id)
    current = _locked_link(link)
    if current.status != LinkStatus.ARCHIVED:
        raise ValidationError('Удалить можно только архивное звено (сначала архивация).')
    if BrigadeMember.objects.filter(link_id=current.pk).exists():
        raise ValidationError(
            'Звено входит в бригаду — сначала исключите его из бригады.',
        )
    snapshot = _link_snapshot(current)
    current.delete()
    record_audit(
        action=AuditAction.LINK_DELETED, link=None, actor=actor, payload=snapshot,
    )


def link_history(link: Link, *, actor=None):
    """История звена (события аудита), новые сверху."""
    if actor is not None:
        access.ensure_company_registry_access(actor, link.company_id)
    return LinkAuditEvent.objects.filter(link_id=link.pk).order_by('-created_at', '-pk')


# --------------------------------------------------------------------------
# Маршрутизация
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class _RouteRequest:
    company_id: int | None
    project_id: int | None
    section_id: int | None
    object_refs: frozenset
    task_id: int | None
    label: str


def _ct_key(obj) -> tuple[int, int] | None:
    if obj is None or not getattr(obj, 'pk', None):
        return None
    return (ContentType.objects.get_for_model(obj).pk, obj.pk)


def _chain_refs(obj) -> frozenset:
    """Ссылки (ContentType, id) объекта и его объемлющих сущностей."""
    if obj is None:
        return frozenset()
    if object_scope(obj) is None:
        return frozenset()
    label = f'{obj._meta.app_label}.{obj._meta.model_name}'
    if label == 'storage.project':
        items = [obj]
    elif label == 'storage.section':
        items = [obj, obj.project]
    elif label == 'storage.document':
        items = [obj, obj.section, obj.project]
    else:  # issues.issue
        source = obj.document
        items = [obj, source, source.section, source.project]
    return frozenset(key for key in (_ct_key(item) for item in items) if key)


def _request_from_task(task) -> _RouteRequest:
    source = task.document
    project = source.project
    label = f'review_task:{task.pk}'
    if not task.pk or not project:
        return _RouteRequest(None, None, None, frozenset(), getattr(task, 'pk', None), label)
    refs = set(_chain_refs(source))
    if task.issue_id:
        refs.update(_chain_refs(task.issue))
    return _RouteRequest(
        company_id=project.company_id,
        project_id=project.pk,
        section_id=source.section_id,
        object_refs=frozenset(refs),
        task_id=task.pk,
        label=label,
    )


def _request_from_objects(*, project=None, section=None, obj=None, company=None) -> _RouteRequest:
    company_id = getattr(company, 'pk', None) if company is not None else None
    project_id = getattr(project, 'pk', None) if project is not None else None
    section_id = getattr(section, 'pk', None) if section is not None else None
    if project is not None and project_id:
        if company_id is None:
            company_id = project.company_id
        if project.company_id != company_id:
            raise ValidationError('Проект маршрута принадлежит другой компании.')
    if section is not None and section.pk:
        if company_id is None:
            company_id = section.project.company_id
        if section.project.company_id != company_id:
            raise ValidationError('Раздел маршрута принадлежит другой компании.')
        if project_id is None:
            project_id = section.project_id
        elif section.project_id != project_id:
            raise ValidationError('Раздел маршрута принадлежит другому проекту.')
    refs = set()
    if obj is not None:
        scope = object_scope(obj)
        if scope is None:
            raise ValidationError(
                'Тип объекта маршрута не поддерживается (Project/Section/Document/Issue).',
            )
        if company_id is None:
            company_id = scope['company_id']
        if scope['company_id'] != company_id:
            raise ValidationError('Объект маршрута принадлежит другой компании.')
        if project_id is None:
            project_id = scope['project_id']
        elif scope['project_id'] != project_id:
            raise ValidationError('Объект маршрута принадлежит другому проекту.')
        if section_id is None:
            section_id = scope['section_id']
        elif scope['section_id'] is not None and scope['section_id'] != section_id:
            raise ValidationError('Объект маршрута принадлежит другому разделу.')
        refs = set(_chain_refs(obj))
    if section is not None and section.pk:
        refs.add(_ct_key(section))
    if project is not None and project.pk:
        refs.add(_ct_key(project))
    refs.discard(None)
    if obj is not None:
        label = f'{obj._meta.app_label}.{obj._meta.model_name}:{obj.pk}'
    elif section is not None:
        label = f'storage.section:{section.pk}'
    elif project is not None:
        label = f'storage.project:{project.pk}'
    else:
        label = f'company:{company_id}'
    return _RouteRequest(company_id, project_id, section_id, frozenset(refs), None, label)


def _specificity(link: Link) -> int:
    spec = 1
    if link.section_id:
        spec = 2
    if link.object_content_type_id:
        content_type = link.object_content_type
        label = f'{content_type.app_label}.{content_type.model}'
        spec = max(spec, OBJECT_DEPTH.get(label, 1))
    return spec


def _match_specificity(link: Link, request: _RouteRequest) -> int | None:
    """Точность совпадения звена с запросом; None — звено не подходит."""
    if link.project_id != request.project_id:
        return None
    if link.section_id and link.section_id != request.section_id:
        return None
    if link.object_content_type_id:
        key = (link.object_content_type_id, link.object_id)
        if key not in request.object_refs:
            return None
    return _specificity(link)


def _granted_tools(position: Position) -> tuple[str, ...]:
    return tuple(sorted({
        str(tool).strip() for tool in (position.tools or ()) if str(tool).strip()
    }))


def _skill_tools(skill) -> tuple[str, ...]:
    return tuple(sorted({
        str(tool).strip()
        for step in skill.steps.all()
        for tool in (step.tools or ())
        if str(tool).strip()
    }))


def _expand_link(link: Link, *, company_id: int, excluded: list) -> list[RouteTarget]:
    """Развернуть звено в цели по действующим выдачам; недействующее — в excluded."""
    human = link.human_user
    profile = getattr(human, 'userprofile', None)
    if profile is None or profile.company_id != company_id:
        excluded.append({'link_id': link.pk, 'reason': 'human_foreign_company'})
        return []
    if not human.is_active:
        excluded.append({'link_id': link.pk, 'reason': 'human_not_active'})
        return []
    position = link.agent_position
    if position.status != 'active':
        excluded.append({'link_id': link.pk, 'reason': 'position_not_active'})
        return []
    if link.agent_grant_id:
        grant = link.agent_grant
        if (
            grant.status != GrantStatus.ACTIVE
            or grant.position_id != position.pk
            or grant.skill.status != SkillStatus.APPROVED
        ):
            excluded.append({
                'link_id': link.pk, 'grant_id': grant.pk,
                'reason': 'grant_not_active',
            })
            return []
        grants = [grant]
    else:
        grants = list(
            SkillGrant.objects.filter(
                position_id=position.pk,
                status=GrantStatus.ACTIVE,
                skill__status=SkillStatus.APPROVED,
            )
            .select_related('skill')
            .order_by('skill__code', 'skill__version', 'pk')
        )
        if not grants:
            excluded.append({'link_id': link.pk, 'reason': 'no_active_grant'})
            return []
    allowed = _granted_tools(position)
    spec = _specificity(link)
    targets: list[RouteTarget] = []
    for grant in grants:
        skill = grant.skill
        declared = _skill_tools(skill)
        missing = tuple(tool for tool in declared if tool not in allowed)
        if missing:
            excluded.append({
                'link_id': link.pk, 'grant_id': grant.pk,
                'reason': 'tool_not_granted', 'tools': list(missing),
            })
            continue
        targets.append(RouteTarget(
            link=link, human=human, position=position, grant=grant, skill=skill,
            tools=allowed, skill_tools=declared,
            priority=link.priority, specificity=spec,
        ))
    return targets


def resolve_route(
    *,
    task=None,
    project=None,
    section=None,
    obj=None,
    company=None,
    actor=None,
) -> RouteDecision:
    """Маршрут по задаче/разделу/объекту: действующие звенья и их выдачи.

    Нет маршрута — явный ``RouteDecision(routed=False, code=..., reason=...)``.
    ``actor`` (если передан) проверяется на доступ к задаче/компании.
    """
    if task is not None:
        if project is not None or section is not None or obj is not None:
            raise ValueError('Маршрут задачи не смешивается с явными project/section/obj.')
        if actor is not None and not access.can_see_task(actor, task):
            raise PermissionDenied('Задача недоступна пользователю — маршрут не раскрывается.')
        request = _request_from_task(task)
    else:
        if project is None and section is None and obj is None:
            raise ValueError('Не задан объект маршрута: task/project/section/obj.')
        request = _request_from_objects(
            project=project, section=section, obj=obj, company=company,
        )
        if actor is not None and request.company_id is not None:
            access.ensure_company_registry_access(actor, request.company_id)
    return _resolve_request(request)


def _resolve_request(request: _RouteRequest) -> RouteDecision:
    if request.company_id is None or request.project_id is None:
        return RouteDecision(
            routed=False, code='no_route',
            reason='Не заданы компания/проект маршрута — маршрут не строится.',
            company_id=request.company_id, task_id=request.task_id,
            object_label=request.label,
        )
    links = list(
        Link.objects.filter(
            company_id=request.company_id,
            project_id=request.project_id,
            status=LinkStatus.ACTIVE,
        )
        .select_related(
            'human_user__userprofile', 'agent_position',
            'agent_grant__skill', 'agent_grant__position',
            'object_content_type', 'project', 'section',
        )
        .order_by('pk')
    )
    matched: list[tuple[Link, int]] = []
    for link in links:
        spec = _match_specificity(link, request)
        if spec is not None:
            matched.append((link, spec))
    if not matched:
        return RouteDecision(
            routed=False, code='no_route',
            reason=(
                f'Нет действующих звеньев на {request.label} в компании '
                f'#{request.company_id} (проект #{request.project_id}).'
            ),
            company_id=request.company_id, task_id=request.task_id,
            object_label=request.label,
        )
    top_specificity = max(spec for _, spec in matched)
    bucket = [(link, spec) for link, spec in matched if spec == top_specificity]
    min_priority = min(link.priority for link, _ in bucket)
    winners = [link for link, _ in bucket if link.priority == min_priority]
    winner_ids = {link.pk for link in winners}
    overridden = tuple(
        {
            'link_id': link.pk, 'priority': link.priority, 'specificity': spec,
            'reason': 'overridden_by_specificity_or_priority',
        }
        for link, spec in matched
        if link.pk not in winner_ids
    )
    targets: list[RouteTarget] = []
    excluded: list[dict] = []
    for link in winners:
        targets.extend(_expand_link(
            link, company_id=request.company_id, excluded=excluded,
        ))
    targets.sort(key=lambda t: (
        -t.specificity, t.priority, t.link.pk,
        t.skill.code, t.skill.version, t.grant.pk,
    ))
    if not targets:
        return RouteDecision(
            routed=False, code='no_route',
            reason=(
                'Звенья найдены, но ни одно не даёт действующей выдачи '
                'утверждённого скилла с выданными инструментами.'
            ),
            overridden=overridden, excluded=tuple(excluded),
            company_id=request.company_id, task_id=request.task_id,
            object_label=request.label,
        )
    return RouteDecision(
        routed=True, code='ok', reason='',
        targets=tuple(targets), overridden=overridden, excluded=tuple(excluded),
        company_id=request.company_id, task_id=request.task_id,
        object_label=request.label,
    )


def resolve_brigade_route(brigade: Brigade, *, actor=None) -> RouteDecision:
    """Маршрут бригады: только её действующие звенья и их действующие выдачи.

    Статус/компания/проект бригады перечитываются из БД: устаревший объект
    (например, заархивированной бригады) не должен давать маршрут.
    """
    label = f'brigade:{brigade.pk}'
    current = Brigade.objects.filter(pk=brigade.pk).values(
        'status', 'company_id', 'project_id',
    ).first()
    if current is None:
        return RouteDecision(
            routed=False, code='no_route',
            reason='Бригада не найдена — маршрут не строится.', object_label=label,
        )
    company_id = current['company_id']
    project_id = current['project_id']
    if actor is not None:
        access.ensure_company_registry_access(actor, company_id)
    if current['status'] != BrigadeStatus.ACTIVE:
        return RouteDecision(
            routed=False, code='no_route',
            reason='Бригада в архиве — маршрут не строится.',
            company_id=company_id, object_label=label,
        )
    members = list(
        BrigadeMember.objects.filter(brigade_id=brigade.pk)
        .select_related(
            'link__human_user__userprofile', 'link__agent_position',
            'link__agent_grant__skill', 'link__agent_grant__position',
            'link__object_content_type', 'link__project', 'link__section',
        )
        .order_by('link__priority', 'link__pk', 'pk')
    )
    targets: list[RouteTarget] = []
    excluded: list[dict] = []
    for member in members:
        link = member.link
        if link.status != LinkStatus.ACTIVE:
            excluded.append({'link_id': link.pk, 'reason': 'link_archived'})
            continue
        if link.company_id != company_id:
            excluded.append({'link_id': link.pk, 'reason': 'link_foreign_company'})
            continue
        if project_id and link.project_id != project_id:
            excluded.append({'link_id': link.pk, 'reason': 'link_foreign_project'})
            continue
        targets.extend(_expand_link(link, company_id=company_id, excluded=excluded))
    targets.sort(key=lambda t: (
        -t.specificity, t.priority, t.link.pk,
        t.skill.code, t.skill.version, t.grant.pk,
    ))
    if not targets:
        return RouteDecision(
            routed=False, code='no_route',
            reason='В бригаде нет действующих звеньев с действующими выдачами.',
            excluded=tuple(excluded), company_id=company_id, object_label=label,
        )
    return RouteDecision(
        routed=True, code='ok', targets=tuple(targets),
        excluded=tuple(excluded), company_id=company_id, object_label=label,
    )


def route_task(task, *, actor=None) -> RouteDecision:
    """Маршрут задачи сверки; нет маршрута — исключение ``RouteNotFound``."""
    decision = resolve_route(task=task, actor=actor)
    return decision.require()


def route_allows(decision: RouteDecision, *, position, grant) -> bool:
    """Входит ли пара «должность + выдача» в маршрут (для координатора)."""
    return any(
        target.position.pk == position.pk and target.grant.pk == grant.pk
        for target in decision.targets
    )


def assert_task_route_allows(task, *, position, grant) -> RouteDecision:
    """Координатор (opt-in, ``INSTITUTE_ROUTE_ENFORCEMENT``): задача обязана
    иметь маршрут из звеньев, а её должность/выдача — входить в этот маршрут.
    """
    decision = resolve_route(task=task)
    if not decision.routed:
        raise RouteNotFound(decision.code, decision.reason)
    if not route_allows(decision, position=position, grant=grant):
        raise RouteNotFound(
            'route_mismatch',
            'Должность/выдача задачи не входит в маршрут действующих звеньев (S-36).',
        )
    return decision


def enqueue_from_route(
    decision: RouteDecision,
    *,
    document,
    version,
    issue=None,
    enqueue: bool = True,
) -> list:
    """S-14: поставить задачи по целям маршрута (только действующие выдачи).

    Одинаковые пары «должность + скилл» (разные люди-звенья на одну область)
    ставятся один раз. Всё в одной транзакции: ошибка цели откатывает пакет.
    ``document``/``version``/``issue`` только читаются диспетчером.
    """
    decision.require()
    from institute.domain.services import dispatcher

    created: list = []
    seen: set[tuple[int, int]] = set()
    with transaction.atomic():
        for target in decision.targets:
            key = (target.position.pk, target.skill.pk)
            if key in seen:
                continue
            seen.add(key)
            created.append(dispatcher.enqueue_review_task(
                position=target.position,
                skill=target.skill,
                document=document,
                version=version,
                issue=issue,
                tools=tuple(sorted(set(target.skill_tools))),
                enqueue=enqueue,
            ))
    return created
