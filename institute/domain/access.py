"""RBAC и Company-изоляция панели «Институт» (S-19, FR-8).

Правила доступа не копируются: используются предикаты ядра
(``storage.domain.services``): ``get_accessible_projects``,
``_check_company_access``, ``get_readable_documents``/``check_read_permission``,
``allowed_issue_statuses`` (матрица ролей замечаний) и ``UserProfile.role``.

Границы:
- просмотр панели/задач/находок — только пользователь, привязанный к
  компании (или superuser), и только по документам, которые ему реально
  разрешено читать (Company + роль + членство в проекте + разделы смежника);
- чужая компания/документ/задача/находка не раскрываются: выборка по
  ID идёт из уже отфильтрованного queryset-а, отсутствие → ``Http404``;
- решение по находке — только уполномоченная роль: для находки со ссылкой на
  ``Issue`` действует матрица замечаний (``allowed_issue_statuses`` непуст),
  для находки вне замечания — тот же круг ролей, которому матрица замечаний
  выдаёт хотя бы один статус; наблюдатель (``viewer``), смежник
  (``contractor``), руководитель (``manager``), руководитель группы
  (``group_leader``) — только чтение;
- удаление/архивирование задач сверки — только ``admin``/``gip`` (superuser);
  в S-17 таких маршрутов нет (админка института только для чтения), предикат
  оставлен для будущих действий.
"""

from __future__ import annotations

from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import Http404

from institute.domain.coordinator_models import SkillRun
from institute.domain.coverage_models import CoverageItem, CoverageSection
from institute.domain.link_models import Brigade, Link
from institute.domain.models import Finding, ReviewTask
from storage.domain.services import (
    _check_company_access,
    allowed_issue_statuses,
    check_read_permission,
    get_accessible_projects,
    get_readable_documents,
)

#: Роли, которым матрица замечаний выдаёт хотя бы один статус:
#: admin/gip (все), developer (IN_PROGRESS/DISCUSSION/DONE),
#: checker/normocontrol/customer (REJECTED/CLOSED/CANCELLED).
#: Для находки без Issue (статус замечания менять нечего) — тот же круг.
#: Источник истины — ``storage.domain.services.issues.allowed_issue_statuses``;
#: тест ``institute.tests.test_s17_access`` сверяет круг с матрицей.
FINDING_DECISION_ROLES = frozenset({
    'admin', 'gip', 'developer', 'checker', 'normocontrol', 'customer',
})
#: Роли запуска сверки (S-14/S-15) — тот же круг уполномоченных ролей.
#: Маршрута запуска в S-17 нет: предикат для сервисов/будущих действий.
REVIEW_RUNNER_ROLES = FINDING_DECISION_ROLES


def _role(user) -> str | None:
    profile = getattr(user, 'userprofile', None) if user is not None else None
    return profile.role if profile is not None else None


def can_view_panel(user) -> bool:
    """Может ли пользователь открыть панель находок (чтение в рамках компании)."""
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, 'userprofile', None)
    if profile is None or profile.company_id is None:
        return False
    return _check_company_access(user, profile.company_id)


def ensure_panel_access(user) -> None:
    """403 для аутентифицированного пользователя без компании/профиля."""
    if not can_view_panel(user):
        raise PermissionDenied(
            'Панель находок недоступна: пользователь не привязан к компании.',
        )


def accessible_projects(user):
    """Проекты для фильтра панели — предикат ядра (Company/superuser)."""
    return get_accessible_projects(user).order_by('code', 'pk')


def accessible_documents(user):
    """Документы, которые пользователю реально разрешено читать."""
    return get_readable_documents(user).order_by('code', 'pk')


def accessible_review_tasks(user):
    """Задачи сверки только по читаемым документам (Company + роль ядра)."""
    docs = get_readable_documents(user)
    return ReviewTask.objects.filter(document_id__in=docs.values('pk'))


def accessible_findings(user):
    """Находки только по читаемым документам (задачи и замечания-источника)."""
    docs = get_readable_documents(user)
    return (
        Finding.objects.filter(task__document_id__in=docs.values('pk'))
        .filter(
            Q(issue__isnull=True)
            | Q(issue__document_id__in=docs.values('pk'))
        )
    )


def get_visible_task(user, task_id):
    """Задача сверки по ID из доступного queryset-а; иначе 404 (без утечки)."""
    task = (
        accessible_review_tasks(user)
        .select_related(
            'document', 'document__project', 'document__section',
            'version', 'issue', 'position', 'skill',
        )
        .filter(pk=task_id)
        .first()
    )
    if task is None:
        raise Http404('Задача сверки не найдена.')
    return task


def get_visible_finding(user, finding_id):
    """Находка по ID из доступного queryset-а; иначе 404 (без утечки)."""
    finding = (
        accessible_findings(user)
        .select_related(
            'task', 'task__document', 'task__document__project',
            'task__document__section', 'task__version', 'task__issue',
            'task__position', 'task__skill',
            'issue', 'issue__document', 'collector_position',
            'verifier_position', 'collector_skill', 'verifier_skill',
            'collector_step', 'verifier_step',
        )
        .filter(pk=finding_id)
        .first()
    )
    if finding is None:
        raise Http404('Находка не найдена.')
    return finding


def can_see_task(user, task) -> bool:
    """Читает ли пользователь задачу (повторная проверка на сервере)."""
    if not check_read_permission(user, task.document):
        return False
    if task.issue_id and not check_read_permission(user, task.issue.document):
        return False
    return True


def can_decide_finding(user, finding) -> bool:
    """Вправе ли пользователь принять человеческое решение по находке.

    Сервер — источник правды: шаблон лишь скрывает форму, а запись решения
    всегда проходит эту проверку в ``record_finding_decision``.
    """
    if user is None or not getattr(user, 'is_authenticated', False):
        return False

    task = finding.task
    if not check_read_permission(user, task.document):
        return False

    issue = finding.issue
    if issue is not None:
        # Матрица ролей замечаний ядра: если роли не выдан ни один статус —
        # решение по находке недоступно (наблюдатель, смежник и т.п.).
        if not check_read_permission(user, issue.document):
            return False
        return bool(allowed_issue_statuses(user, issue))

    if user.is_superuser:
        return True
    return _role(user) in FINDING_DECISION_ROLES


def ensure_decide_finding(user, finding) -> None:
    """403, если роль не вправе решать по находке."""
    if not can_decide_finding(user, finding):
        raise PermissionDenied(
            'Нет прав принимать решение по этой находке.',
        )


def can_run_review_task(user, task=None) -> bool:
    """Вправе ли пользователь запускать сверку (S-14/S-15).

    Маршрута запуска в S-17 нет; предикат — для сервисов/будущих действий.
    """
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    if task is not None and not can_see_task(user, task):
        return False
    return _role(user) in REVIEW_RUNNER_ROLES


def can_manage_review_tasks(user) -> bool:
    """Удаление/архивирование задач сверки — только admin/gip (superuser).

    В S-17 маршрутов удаления/архивации нет; админка института — только
    чтение. Предикат оставлен для будущих действий и покрыт тестом.
    """
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    return _role(user) in ('admin', 'gip')


# --------------------------------------------------------------------------
# S-36: звенья (Link) и бригады (Brigade)
# --------------------------------------------------------------------------

def can_manage_links(user) -> bool:
    """Создание/изменение/архивация/удаление звеньев и бригад.

    Тот же круг, что и у служебных действий S-19: admin/gip (superuser).
    Обычные роли (developer, checker, viewer, contractor, ...) только
    читают в пределах своей компании; сервисы звеньев проверяют предикат
    сами (UI не является источником правды).
    """
    return can_manage_review_tasks(user)


def ensure_manage_links(user) -> None:
    if not can_manage_links(user):
        raise PermissionDenied(
            'Управление звеньями и бригадами доступно только роли admin/gip.',
        )


# --------------------------------------------------------------------------
# S-35: кадровый контур/аттестация — только admin/gip (superuser), своя компания
# --------------------------------------------------------------------------

def can_manage_attestation(user) -> bool:
    """Найм/перевод/архивация/реаттестация/откат — admin/gip или superuser."""
    return can_manage_review_tasks(user)


def ensure_manage_attestation(user) -> None:
    if not can_manage_attestation(user):
        raise PermissionDenied(
            'Кадровый контур/аттестация доступны только роли admin/gip.',
        )


def can_manage_skill_registry(user) -> bool:
    """Одобрение версий навыков, выдача/аттестация/приостановка/отзыв выдачи.

    Тот же круг, что и у ссылок управления в карточке должности/покрытии:
    staff (доступ в административный контур института) + право управления
    аттестацией (admin/gip или superuser). Сервисы реестра проверяют
    инварианты сами, но UI-маршруты закрыты этим предикатом (POST → 403).
    """
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    return bool(
        getattr(user, 'is_staff', False) and can_manage_attestation(user)
    )


def ensure_manage_skill_registry(user) -> None:
    if not can_manage_skill_registry(user):
        raise PermissionDenied(
            'Управление выдачами и аттестацией навыков доступно только '
            'администратору института (staff с правом аттестации).',
        )


# --------------------------------------------------------------------------
# Волна 5: выдачи навыков и должности института — Company через PositionEmployment
# --------------------------------------------------------------------------

def _company_position_ids(user):
    """ID должностей компании пользователя (superuser — все) или None.

    Должность привязана к компании через ``PositionEmployment`` (S-35).
    Должности без кадровой привязки не видны company-bound пользователям
    (fail-closed); superuser видит все.
    """
    from institute.domain.attestation_models import PositionEmployment

    if user is None or not getattr(user, 'is_authenticated', False):
        return PositionEmployment.objects.none().values_list('position_id', flat=True)
    if user.is_superuser:
        return None
    profile = getattr(user, 'userprofile', None)
    if (
        profile is None
        or profile.company_id is None
        or not _check_company_access(user, profile.company_id)
    ):
        return PositionEmployment.objects.none().values_list('position_id', flat=True)
    return PositionEmployment.objects.filter(
        company_id=profile.company_id,
    ).values_list('position_id', flat=True)


def accessible_institute_positions(user):
    """Должности института для выдачи/аттестации навыков: своя компания или все (superuser)."""
    from institute.domain.models import Position

    position_ids = _company_position_ids(user)
    if position_ids is None:
        return Position.objects.all()
    return Position.objects.filter(pk__in=position_ids)


def accessible_skill_grants(user):
    """Выдачи навыков по доступным должностям: своя компания или все (superuser)."""
    from institute.domain.models import SkillGrant

    position_ids = _company_position_ids(user)
    if position_ids is None:
        return SkillGrant.objects.all()
    return SkillGrant.objects.filter(position_id__in=position_ids)


def ensure_attestation_company_access(user, company_id) -> None:
    """Кадровое действие только в своей компании (superuser — любая)."""
    ensure_manage_attestation(user)
    if user.is_superuser:
        return
    profile = getattr(user, 'userprofile', None)
    if (
        company_id is None
        or profile is None
        or profile.company_id != company_id
        or not _check_company_access(user, company_id)
    ):
        raise PermissionDenied(
            'Кадровое действие над должностью/выдачей другой компании запрещено.',
        )


def can_view_company_registry(user, company_id) -> bool:
    """Чтение звеньев/бригад компании: своя компания или superuser."""
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    if company_id is None:
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, 'userprofile', None)
    if profile is None or profile.company_id != company_id:
        return False
    return _check_company_access(user, company_id)


def ensure_company_registry_access(user, company_id) -> None:
    if not can_view_company_registry(user, company_id):
        raise PermissionDenied(
            'Звенья и бригады другой компании недоступны.',
        )


def accessible_links(user):
    """Звенья только своей компании (superuser — все); иначе пусто."""
    if user is None or not getattr(user, 'is_authenticated', False):
        return Link.objects.none()
    if user.is_superuser:
        return Link.objects.all()
    profile = getattr(user, 'userprofile', None)
    if profile is None or profile.company_id is None:
        return Link.objects.none()
    if not _check_company_access(user, profile.company_id):
        return Link.objects.none()
    return Link.objects.filter(company_id=profile.company_id)


def accessible_brigades(user):
    """Бригады только своей компании (superuser — все); иначе пусто."""
    if user is None or not getattr(user, 'is_authenticated', False):
        return Brigade.objects.none()
    if user.is_superuser:
        return Brigade.objects.all()
    profile = getattr(user, 'userprofile', None)
    if profile is None or profile.company_id is None:
        return Brigade.objects.none()
    if not _check_company_access(user, profile.company_id):
        return Brigade.objects.none()
    return Brigade.objects.filter(company_id=profile.company_id)


# --------------------------------------------------------------------------
# S-44: трассы прогонов скиллов (наблюдаемость)
# --------------------------------------------------------------------------

def accessible_runs(user):
    """Прогоны скиллов только по задачам читаемых документов (S-19).

    Доступ к самой трассе — тот же, что к панели находок: Company +
    читаемость документа задачи; чужая компания/задача не раскрываются.
    """
    tasks = accessible_review_tasks(user)
    return SkillRun.objects.filter(task_id__in=tasks.values('pk'))


# --------------------------------------------------------------------------
# Волна 4: запуски агентов должностей (agent_builder.AgentRun) — Company
# --------------------------------------------------------------------------

def accessible_agent_runs(user):
    """Запуски агентов (AgentRun) только своей компании (superuser — все)."""
    from agent_builder.models import AgentRun

    if user is None or not getattr(user, 'is_authenticated', False):
        return AgentRun.objects.none()
    if user.is_superuser:
        return AgentRun.objects.all()
    profile = getattr(user, 'userprofile', None)
    if profile is None or profile.company_id is None:
        return AgentRun.objects.none()
    if not _check_company_access(user, profile.company_id):
        return AgentRun.objects.none()
    return AgentRun.objects.filter(company_id=profile.company_id)


def get_visible_agent_run(user, run_id):
    """Запуск агента по ID из доступного компании queryset-а; иначе 404."""
    run = (
        accessible_agent_runs(user)
        .select_related('graph_version__graph__position', 'project')
        .filter(pk=run_id)
        .first()
    )
    if run is None:
        raise Http404('Запуск агента не найден.')
    return run


def get_visible_run(user, run_id):
    """Прогон по ID из доступного queryset-а; иначе 404 (без утечки)."""
    run = (
        accessible_runs(user)
        .select_related('task', 'position', 'skill', 'task__document',
                        'task__document__project')
        .filter(pk=run_id)
        .first()
    )
    if run is None:
        raise Http404('Прогон скилла не найден.')
    return run


# --------------------------------------------------------------------------
# S-45 (FR-25): реестр покрытия разделов
# --------------------------------------------------------------------------

def can_manage_coverage(user) -> bool:
    """Создание записей реестра покрытия — только admin/gip (superuser)."""
    return can_manage_review_tasks(user)


def ensure_manage_coverage(user) -> None:
    if not can_manage_coverage(user):
        raise PermissionDenied(
            'Создание реестра покрытия доступно только роли admin/gip.',
        )


def can_decide_coverage(user, section) -> bool:
    """Право решений по позициям покрытия: admin/gip/superuser или владелец записи.

    Владелец — только в пределах своей компании; обычный viewer/developer
    (не владелец) получает только чтение.
    """
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    if section is None:
        return False
    if not can_view_company_registry(user, section.company_id):
        return False
    if can_manage_coverage(user):
        return True
    return bool(section.owner_id and section.owner_id == user.pk)


def ensure_decide_coverage(user, section) -> None:
    if not can_decide_coverage(user, section):
        raise PermissionDenied(
            'Решение по покрытию доступно только admin/gip или владельцу записи.',
        )


def accessible_coverage_sections(user):
    """Записи реестра покрытия по доступным проектам (Company + S-19)."""
    if user is None or not getattr(user, 'is_authenticated', False):
        return CoverageSection.objects.none()
    if user.is_superuser:
        return CoverageSection.objects.all()
    profile = getattr(user, 'userprofile', None)
    if profile is None or profile.company_id is None:
        return CoverageSection.objects.none()
    if not _check_company_access(user, profile.company_id):
        return CoverageSection.objects.none()
    project_ids = get_accessible_projects(user).values('pk')
    return CoverageSection.objects.filter(
        company_id=profile.company_id, project_id__in=project_ids,
    )


def get_visible_coverage_section(user, section_id):
    """Запись реестра по ID из доступного queryset-а; иначе 404 (без утечки)."""
    section = (
        accessible_coverage_sections(user)
        .select_related('project', 'section', 'document', 'owner')
        .filter(pk=section_id)
        .first()
    )
    if section is None:
        raise Http404('Запись реестра покрытия не найдена.')
    return section


def get_visible_coverage_item(user, item_id):
    """Позиция реестра по ID из доступных проектов; иначе 404 (без утечки)."""
    sections = accessible_coverage_sections(user)
    item = (
        CoverageItem.objects.select_related(
            'section', 'section__owner', 'position', 'skill', 'grant',
            'grant__skill', 'grant__position', 'link', 'human_owner',
        )
        .filter(section_id__in=sections.values('pk'), pk=item_id)
        .first()
    )
    if item is None:
        raise Http404('Позиция реестра покрытия не найдена.')
    return item
