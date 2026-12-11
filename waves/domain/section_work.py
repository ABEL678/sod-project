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
    Пустой набор у роли без назначений: роль без назначения прав не даёт.
    """
    if user is None or not user.is_authenticated or project is None:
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
