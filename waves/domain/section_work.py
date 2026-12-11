"""Руководитель группы: приёмка работ и задания своего раздела (R22-2).

Спека 4.0, §2.2 (пакет Ф0.2), сервисы ``accept_section_work`` и
``create_section_task``. Права роли складываются из пары «роль профиля
``group_leader`` + проектное назначение на раздел» — проверка
``waves.domain.services.is_section_leader``; назначение действует только
в рамках пары (проект × раздел), чужие разделы недоступны.

Приёмка работы: руководитель группы **раздела-цели** задания (поле
``target_section`` — так задаёт нормативная таблица сервисов §2.2 п. 4)
переводит работу в «Принято», фиксируя себя в журнале задания
(``DesignTaskStatusLog``) и в полях ``accepted_at``/``closed_by`` —
журнал ведётся как прежде.

**Расхождение спеки (вынесено в отчёт пакета).** §2.2 говорит о переходе
``COMPLETED → ACCEPTED`` «по существующей матрице DesignTask», но в
матрице ``storage.domain.services.design_tasks._DESIGN_TASK_TRANSITIONS``
такого перехода нет: там ``COMPLETED → REVIEW`` и ``REVIEW → ACCEPTED``,
и оба доступны автору/ГИПу. Матрицу пакет не меняет; приёмка
руководителем раздела выполняется из статусов «Выполнено» и «На
проверке» тем же набором эффектов (статус, журнал, уведомление).

Второе расхождение: сценарий §2.2 показывает, что Иванов (АР) и создаёт
задание своего раздела, и сам его принимает; при приёмке «по
разделу-цели» заказчик работы (раздел-источник) приёмку не выполняет,
её делает руководитель раздела, который работу исполнял. Реализовано по
нормативной таблице §4; если владелец выберет сценарий, достаточно
заменить ``target_section`` на ``source_section`` в
``can_accept_section_work``.
"""

import logging

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from storage.domain.models import (
    DesignTask,
    DesignTaskStatusLog,
    Project,
    Section,
    User,
)
from storage.domain.services import create_task
from storage.domain.services.design_tasks import _notify_task

from waves.domain.services import is_section_leader

logger = logging.getLogger(__name__)

# Статусы, из которых руководитель группы принимает работу.
ACCEPT_ALLOWED_STATUSES = (
    DesignTask.Status.COMPLETED,
    DesignTask.Status.REVIEW,
)

ACCEPT_WORK_ERROR = (
    'Принимать работу раздела может его руководитель группы, ГИП или '
    'администратор'
)
CREATE_SECTION_TASK_ERROR = (
    'Создавать задания раздела может руководитель группы этого раздела'
)
# Сервис назначения исполнителя в §2.2 п. 4 отсутствует, но кнопка §5
# («Назначить исполнителя» в карточке задания для руководителя группы)
# без него недостижима в UI — восполнение пробела спеки, отмечено в
# отчёте пакета.
ASSIGNEE_RIGHTS_ERROR = (
    'Назначать исполнителя может руководитель группы раздела-источника, '
    'ГИП или администратор'
)
ASSIGNEE_FINAL_ERROR = (
    'У принятого или отменённого задания исполнитель не меняется'
)
ASSIGNEE_MEMBER_ERROR = 'Исполнитель должен быть участником проекта'

# Статусы задания, в которых исполнителя уже не назначают.
ASSIGNEE_LOCKED_STATUSES = (
    DesignTask.Status.ACCEPTED,
    DesignTask.Status.CANCELLED,
)


def _profile(user):
    return getattr(user, 'userprofile', None)


def _is_gip_or_admin(user: User, project: Project) -> bool:
    """ГИП проекта или администратор (технический суперпользователь)."""
    if user is None or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    profile = _profile(user)
    if profile is None:
        return False
    if profile.role == 'admin':
        return True
    if profile.role != 'gip':
        return False
    return project.memberships.filter(
        user=user, role_in_project='gip',
    ).exists()


def my_sections(user: User, project: Project):
    """Разделы проекта, где пользователь — руководитель группы.

    Основа блока «Мои разделы» и фильтра «задания моего раздела» в UI.
    Право складывается из пары «роль профиля ``group_leader`` +
    назначение на раздел» — та же доктрина, что в
    ``waves.domain.services.is_section_leader`` и в
    ``storage.domain.services.permissions``: назначение без роли прав не
    даёт, роль без назначения не действует ни в одном разделе. Иначе
    фильтр ``?mine=1`` отдавал бы задания раздела в обход ACL вкладки
    «Задания» (``list_tasks`` в режиме ``incoming``).
    """
    if user is None or not user.is_authenticated or project is None:
        return Section.objects.none()
    profile = _profile(user)
    if profile is None or profile.role != 'group_leader':
        return Section.objects.none()
    return Section.objects.filter(
        project=project, section_assignments__user=user,
    ).order_by('order', 'code')


def has_section_assignments(user: User, project: Project) -> bool:
    """Есть ли у пользователя хотя бы один раздел в проекте (для UI)."""
    return my_sections(user, project).exists()


def section_tasks(user: User, project: Project):
    """Задания моего раздела: раздел участвует как источник или цель.

    Руководитель группы ведёт задания своего раздела в обе стороны:
    выдаёт смежникам (раздел-источник) и получает работы (раздел-цель).
    """
    sections = my_sections(user, project)
    return (
        DesignTask.objects.filter(project=project)
        .filter(
            Q(source_section__in=sections) | Q(target_section__in=sections)
        )
        .select_related(
            'source_section', 'target_section', 'assignee', 'author', 'wave',
        )
        .order_by('-created_at')
    )


def can_accept_section_work(user: User, design_task: DesignTask) -> bool:
    """Право приёмки: руководитель группы раздела-цели или ГИП/админ."""
    if user is None or not user.is_authenticated or design_task is None:
        return False
    project = design_task.project
    if _is_gip_or_admin(user, project):
        return True
    return is_section_leader(user, project, design_task.target_section)


def accept_section_work(user: User, design_task: DesignTask) -> DesignTask:
    """Принять работу раздела: «Выполнено»/«На проверке» → «Принято».

    Права — ``can_accept_section_work``; переход пишется в журнал задания
    (``DesignTaskStatusLog``) с указанием раздела, приёмщик фиксируется в
    ``closed_by`` и ``accepted_at``, исполнитель получает уведомление.
    """
    if design_task is None:
        raise ValueError('Задание не найдено')
    if not can_accept_section_work(user, design_task):
        raise PermissionDenied(ACCEPT_WORK_ERROR)
    if design_task.status not in ACCEPT_ALLOWED_STATUSES:
        raise ValueError(
            'Принять работу можно только у задания в статусе «Выполнено» '
            'или «На проверке»'
        )

    old_status = design_task.status
    is_leader_of_target = is_section_leader(
        user, design_task.project, design_task.target_section,
    )
    with transaction.atomic():
        design_task.status = DesignTask.Status.ACCEPTED
        design_task.accepted_at = timezone.now()
        design_task.closed_by = user
        design_task.save(update_fields=[
            'status', 'accepted_at', 'closed_by', 'updated_at',
        ])
        DesignTaskStatusLog.objects.create(
            task=design_task,
            old_status=old_status,
            new_status=DesignTask.Status.ACCEPTED,
            changed_by=user,
            comment=(
                'Принято руководителем группы раздела '
                f'{design_task.target_section.code}'
                if is_leader_of_target
                else ''
            ),
        )
        _notify_task(
            design_task,
            design_task.assignee,
            user,
            f'Задание #{design_task.pk} принято: {design_task.title}',
        )
    logger.info(
        "accept_section_work: user=%s task=%s %s→%s",
        user.pk, design_task.pk, old_status, design_task.status,
    )
    return design_task


def create_section_task(
    user: User,
    source_section: Section,
    target_section: Section,
    title: str,
    description: str,
    due_date=None,
    assignee: User | None = None,
) -> DesignTask:
    """Задание руководителя группы от своего раздела (спека §4).

    Права: роль руководителя группы с назначением на раздел-источник.
    Валидации — те же, что у обычного создания задания (``create_task``):
    разделы одного проекта, write-доступ к разделу-источнику, приоритет
    по умолчанию. ГИП и администратор выдают задания общим путём.
    """
    if source_section is None:
        raise ValueError('Укажите раздел-источник задания')
    if target_section is None:
        raise ValueError('Укажите раздел-цель задания')
    project = source_section.project
    if not is_section_leader(user, project, source_section):
        raise PermissionDenied(CREATE_SECTION_TASK_ERROR)

    task = create_task(
        user,
        project,
        source_section,
        target_section,
        title=title,
        description=description,
        due_date=due_date,
        assignee=assignee,
    )
    logger.info(
        "create_section_task: user=%s task=%s section=%s",
        user.pk, task.pk, source_section.code,
    )
    return task


# =====================================================================
# Назначение исполнителя задания (кнопка §5 «Назначить исполнителя»)
# =====================================================================


def can_assign_task_assignee(user: User, design_task: DesignTask) -> bool:
    """Право назначить исполнителя: руководитель раздела-источника/ГИП/админ.

    Руководитель группы выдаёт работы **от своего раздела** — поэтому
    право считается по разделу-источнику задания (в отличие от приёмки,
    которая идёт по разделу-цели: принимает тот, кто работу исполнял).
    """
    if user is None or not user.is_authenticated or design_task is None:
        return False
    project = design_task.project
    if _is_gip_or_admin(user, project):
        return True
    return is_section_leader(user, project, design_task.source_section)


def task_assignee_choices(design_task: DesignTask):
    """Участники проекта — кандидаты в исполнители (для списка в карточке)."""
    from django.contrib.auth import get_user_model

    project = design_task.project
    members = (
        project.memberships.select_related('user')
        .order_by('user__last_name', 'user__first_name', 'user__username')
    )
    choices = []
    seen = set()
    for membership in members:
        if membership.user_id in seen:
            continue
        seen.add(membership.user_id)
        choices.append(membership.user)
    gip = project.gip
    if gip is not None and gip.pk not in seen:
        choices.append(gip)
    return choices


def assign_task_assignee(
    user: User,
    design_task: DesignTask,
    assignee: User | None,
) -> DesignTask:
    """Назначить (или снять) исполнителя задания — кнопка §5.

    Смена исполнителя не является переходом статуса, поэтому журнал
    ``DesignTaskStatusLog`` не пишется: журнал хранит статусы, а не
    поля задания (запись «статус → тот же статус» исказила бы историю).
    Исполнитель получает уведомление (``verb='assigned'``), как при
    выдаче задания.
    """
    if design_task is None:
        raise ValueError('Задание не найдено')
    if not can_assign_task_assignee(user, design_task):
        raise PermissionDenied(ASSIGNEE_RIGHTS_ERROR)
    if design_task.status in ASSIGNEE_LOCKED_STATUSES:
        raise ValueError(ASSIGNEE_FINAL_ERROR)
    if assignee is not None:
        is_member = design_task.project.memberships.filter(
            user=assignee,
        ).exists()
        if not is_member and design_task.project.gip_id != assignee.pk:
            raise ValueError(ASSIGNEE_MEMBER_ERROR)

    with transaction.atomic():
        design_task.assignee = assignee
        design_task.save(update_fields=['assignee', 'updated_at'])
        if assignee is not None:
            _notify_task(
                design_task,
                assignee,
                user,
                f'Задание #{design_task.pk} назначено вам: {design_task.title}',
                verb='assigned',
            )
    logger.info(
        "assign_task_assignee: user=%s task=%s assignee=%s",
        user.pk, design_task.pk, assignee.pk if assignee else None,
    )
    return design_task
