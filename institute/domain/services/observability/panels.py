"""Панели звеньев и бригад: нагрузка, стоимость, участники (S-44, FR-24).

Опирается на реестр S-36 (``Link``/``Brigade``/``BrigadeMember``) и права
S-19 (``institute.domain.access``): пользователю видны только задачи по
читаемым документам и только звенья/бригады его компании (superuser — все).

Атрибуция задачи звену
======================

Задача ``ReviewTask`` относится к звену, если выполнены все условия:

* компания звена = компания проекта документа задачи;
* ``Link.agent_position`` = ``ReviewTask.position`` (должность-исполнитель);
* ``Link.project`` = проект документа задачи;
* раздел звена пуст или совпадает с разделом документа задачи;
* объект звена (если задан): документ/замечание/раздел/проект совпадает с
  соответствующим объектом задачи.

Если подходят несколько звеньев, задача достаётся **ровно одному** —
детерминированно: действующее (active) раньше архивного, затем более
точное по области (объект > раздел > проект), затем меньший ``priority``,
затем меньший ``pk``. Поэтому стоимость задачи не двоится между звеньями.
Архивные звенья участвуют в атрибуции истории (прошлый расход не исчезает
из панели), но никогда не перебивают действующие.

Стоимость звена = сумма стоимостей атрибутированных ему задач (по
``LLMCallLog`` задачи, см. ``costs.attribute_calls``). Стоимость бригады =
сумма стоимостей её звеньев-участников. Одно звено может входить в
несколько бригад — итог бригады по построению не является разбиением
общего расхода и не суммируется с другими бригадами.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.db.models import Count

from institute.domain import access
from institute.domain.coordinator_models import SkillRun
from institute.domain.link_models import BrigadeMember

from .costs import CostSummary, EMPTY_SUMMARY, attribute_calls, combine

LINK_STATUS_LABELS = {'active': 'Действует', 'archived': 'В архиве'}
BRIGADE_STATUS_LABELS = {'active': 'Действует', 'archived': 'В архиве'}

_OBJECT_MODELS = {'project', 'section', 'document', 'issue'}


@dataclass(frozen=True)
class LinkPanel:
    link_id: int
    company_id: int
    human: str
    human_role: str
    agent_position_id: int | None
    agent_code: str
    agent_title: str
    grant_label: str
    status: str
    status_label: str
    project_code: str
    project_name: str
    section_code: str
    section_name: str
    priority: int
    tasks_count: int
    runs_count: int
    cost: CostSummary
    last_activity: object


@dataclass(frozen=True)
class BrigadeMemberRow:
    link_id: int
    human: str
    human_role: str
    agent_code: str
    agent_title: str
    role_in_brigade: str
    status: str
    tasks_count: int
    runs_count: int
    cost: CostSummary


@dataclass(frozen=True)
class BrigadePanel:
    brigade_id: int
    name: str
    task: str
    status: str
    status_label: str
    coordinator: str
    coordinator_role: str
    project_code: str
    project_name: str
    members: tuple
    links_count: int
    tasks_count: int
    runs_count: int
    cost: CostSummary


def _link_matches(link: dict, task: dict) -> bool:
    if link['company_id'] != task['document__project__company_id']:
        return False
    if task['position_id'] is None or link['agent_position_id'] != task['position_id']:
        return False
    if link['project_id'] != task['document__project_id']:
        return False
    if link['section_id'] is not None and link['section_id'] != task['document__section_id']:
        return False
    if link['object_id'] is not None:
        model = link.get('object_content_type__model') or ''
        if model not in _OBJECT_MODELS:
            return False
        if model == 'document' and link['object_id'] != task['document_id']:
            return False
        if model == 'issue':
            if task['issue_id'] is None or link['object_id'] != task['issue_id']:
                return False
        if model == 'section' and link['object_id'] != task['document__section_id']:
            return False
        if model == 'project' and link['object_id'] != task['document__project_id']:
            return False
    return True


def _link_rank(link: dict) -> tuple:
    specificity = 1
    if link['section_id'] is not None:
        specificity += 1
    if link['object_id'] is not None:
        specificity += 1
    return (
        0 if link['status'] == 'active' else 1,
        -specificity,
        link['priority'] if link['priority'] is not None else 100,
        link['pk'],
    )


def assign_tasks_to_links(task_rows, link_rows) -> dict:
    """Задача → ровно одно звено (детерминированный выбор); иначе не в словаре."""
    links_by_position: dict = {}
    for link in link_rows:
        links_by_position.setdefault(link['agent_position_id'], []).append(link)
    ordered = {
        position_id: sorted(items, key=_link_rank)
        for position_id, items in links_by_position.items()
    }
    result = {}
    for task in task_rows:
        candidates = ordered.get(task['position_id']) or []
        for link in candidates:
            if _link_matches(link, task):
                result[task['pk']] = link['pk']
                break
    return result


def _link_rows(user) -> list:
    return list(
        access.accessible_links(user)
        .order_by('company_id', 'priority', 'pk')
        .values(
            'pk', 'company_id', 'human_user__username', 'human_role',
            'agent_position_id', 'agent_position__code', 'agent_position__title',
            'agent_grant_id', 'agent_grant__skill__code',
            'agent_grant__skill__version',
            'project_id', 'project__code', 'project__name',
            'section_id', 'section__code', 'section__name',
            'object_content_type__model', 'object_id', 'priority', 'status',
        )
    )


def _task_rows(user) -> list:
    return list(
        access.accessible_review_tasks(user).order_by()
        .values(
            'pk', 'position_id', 'document_id', 'document__section_id',
            'document__project_id', 'document__project__company_id',
            'issue_id', 'created_at',
        )
    )


def build_panels(user, attribution=None) -> dict:
    """Панели звеньев/бригад пользователя: ``{'links': [...], 'brigades': [...]}``.

    ``attribution`` можно передать уже суженной фильтрами (``build_dashboard``
    делает это): тогда стоимость/токены/латентность звеньев и бригад считаются
    по тому же отфильтрованному набору вызовов, что и остальные разрезы.
    Без аргумента — полная атрибуция доступных пользователю задач.
    """
    links = _link_rows(user)
    tasks = _task_rows(user)
    task_ids = [row['pk'] for row in tasks]

    if attribution is None:
        attribution = attribute_calls(task_ids)
    run_counts = {
        row['task_id']: row['runs']
        for row in (
            SkillRun.objects.filter(task_id__in=task_ids)
            .order_by().values('task_id').annotate(runs=Count('pk'))
        )
    }

    assignment = assign_tasks_to_links(tasks, links)
    tasks_by_link: dict = {}
    for task in tasks:
        link_id = assignment.get(task['pk'])
        if link_id is not None:
            tasks_by_link.setdefault(link_id, []).append(task)

    link_panels = []
    panels_by_link: dict = {}
    for link in links:
        owned = tasks_by_link.get(link['pk'], [])
        cost = combine(*(attribution.task_summary(t['pk']) for t in owned))
        last_activity = max((t['created_at'] for t in owned), default=None)
        grant_label = ''
        if link['agent_grant_id']:
            grant_label = (
                f"{link.get('agent_grant__skill__code') or ''} "
                f"v{link.get('agent_grant__skill__version') or ''}"
            ).strip()
        panel = LinkPanel(
            link_id=link['pk'],
            company_id=link['company_id'],
            human=link.get('human_user__username') or '—',
            human_role=link.get('human_role') or '',
            agent_position_id=link['agent_position_id'],
            agent_code=link.get('agent_position__code') or '—',
            agent_title=link.get('agent_position__title') or '',
            grant_label=grant_label,
            status=link['status'],
            status_label=LINK_STATUS_LABELS.get(link['status'], link['status']),
            project_code=link.get('project__code') or '',
            project_name=link.get('project__name') or '',
            section_code=link.get('section__code') or '',
            section_name=link.get('section__name') or '',
            priority=link['priority'],
            tasks_count=len(owned),
            runs_count=sum(run_counts.get(t['pk'], 0) for t in owned),
            cost=cost,
            last_activity=last_activity,
        )
        link_panels.append(panel)
        panels_by_link[panel.link_id] = panel

    brigade_panels = _brigade_panels(user, panels_by_link)
    return {'links': link_panels, 'brigades': brigade_panels}


def _brigade_panels(user, panels_by_link: dict) -> list:
    brigades = list(
        access.accessible_brigades(user)
        .order_by('company_id', 'name', 'pk')
        .values(
            'pk', 'name', 'task', 'status', 'coordinator__username',
            'coordinator_role', 'project__code', 'project__name',
        )
    )
    if not brigades:
        return []
    brigade_ids = [row['pk'] for row in brigades]
    membership_rows = list(
        BrigadeMember.objects.filter(brigade_id__in=brigade_ids)
        .order_by('brigade_id', 'pk')
        .values('brigade_id', 'link_id', 'role_in_brigade')
    )
    members_by_brigade: dict = {}
    for row in membership_rows:
        members_by_brigade.setdefault(row['brigade_id'], []).append(row)

    result = []
    for brigade in brigades:
        member_rows = []
        panels = []
        for membership in members_by_brigade.get(brigade['pk'], ()):
            panel = panels_by_link.get(membership['link_id'])
            if panel is None:
                continue
            panels.append(panel)
            member_rows.append(BrigadeMemberRow(
                link_id=panel.link_id,
                human=panel.human,
                human_role=panel.human_role,
                agent_code=panel.agent_code,
                agent_title=panel.agent_title,
                role_in_brigade=membership.get('role_in_brigade') or '',
                status=panel.status,
                tasks_count=panel.tasks_count,
                runs_count=panel.runs_count,
                cost=panel.cost,
            ))
        cost = combine(*(p.cost for p in panels)) if panels else EMPTY_SUMMARY
        result.append(BrigadePanel(
            brigade_id=brigade['pk'],
            name=brigade['name'],
            task=brigade['task'],
            status=brigade['status'],
            status_label=BRIGADE_STATUS_LABELS.get(brigade['status'], brigade['status']),
            coordinator=brigade.get('coordinator__username') or '—',
            coordinator_role=brigade.get('coordinator_role') or '',
            project_code=brigade.get('project__code') or '',
            project_name=brigade.get('project__name') or '',
            members=tuple(member_rows),
            links_count=len(member_rows),
            tasks_count=sum(p.tasks_count for p in panels),
            runs_count=sum(p.runs_count for p in panels),
            cost=cost,
        ))
    return result
