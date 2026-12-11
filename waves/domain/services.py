"""Бизнес-логика контура циклов (веха Ф0, пакет Ф0.1).

Публичный API модуля — функции ниже; вызывающие (вьюхи, тесты) не
меняют статусы цикла и не создают записи напрямую: у цикла единственная
точка переходов — эти сервисы, каждый переход пишет ``WaveStatusLog``.
Вьюхи тонкие: разбор ввода и рендер.

Права (спека 4.0, §2.1):
- создание цикла и переходы статусов — ГИП проекта или администратор;
- просмотр — участники проекта, кроме заказчика (заказчик вкладку и
  карточки циклов не видит вовсе);
- привязка задания к циклу — по существующему праву правки задания
  (``check_write_permission`` по разделу-источнику, ГИП/админ);
- назначение руководителя группы на раздел — ГИП/админ; назначение
  действует только в рамках пары (проект × раздел).

Три обязанности руководителя группы (решение владельца): выдача
замечаний, подготовка человеко-часов по своей группе/дисциплине,
согласование заданий смежникам. В Ф0.1 реализуется модель роли и
назначение на раздел (``SectionAssignment``); обязанности подключаются
в Ф0.2–Ф0.3 — заготовок в коде нет.
"""

import logging

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Count, Max
from django.db.models.deletion import ProtectedError
from django.utils import timezone

from storage.domain.models import DesignTask, Project, Section, User
from storage.domain.services import check_write_permission, get_accessible_projects

from waves.domain.models import Wave, WaveStatusLog


logger = logging.getLogger(__name__)

# Подписи и Bootstrap-классы статус-чипов (UI-подсказка, не права).
WAVE_STATUS_BADGES = {
    Wave.Status.PLANNED: 'text-bg-secondary',
    Wave.Status.IN_PROGRESS: 'text-bg-primary',
    Wave.Status.REVIEW: 'text-bg-warning',
    Wave.Status.CLOSED: 'text-bg-success',
}

# Раздел, для которого допустим вариант подписи «ГАП» (решение владельца,
# ТЗ 4.0 R22). Код раздела в структуре проекта — кириллический «АР»
# (storage/domain/project_templates.py); латинские варианты вроде «AR»
# встречаются только в старых тестовых фикстурах и здесь не допускаются.
GAP_SECTION_CODE = 'АР'

# Статусы задания, считающиеся незакрытыми при завершении цикла.
OPEN_TASK_STATUSES = (
    DesignTask.Status.DRAFT,
    DesignTask.Status.ISSUED,
    DesignTask.Status.IN_PROGRESS,
    DesignTask.Status.ON_HOLD,
    DesignTask.Status.COMPLETED,
    DesignTask.Status.REVIEW,
    DesignTask.Status.RETURNED,
)


# =====================================================================
# Предикаты прав
# =====================================================================


def _profile(user):
    return getattr(user, 'userprofile', None)


def can_view_cycles(user: User, project: Project) -> bool:
    """Может ли пользователь видеть циклы проекта.

    Участники проекта видят циклы; заказчик — не видит вовсе (негатив
    приёмки, спека §5). Проверка доступа к проекту — общая граница
    компании (``get_accessible_projects``).
    """
    if user is None or not user.is_authenticated:
        return False
    if project is None:
        return False
    if user.is_superuser:
        return True
    if not get_accessible_projects(user).filter(pk=project.pk).exists():
        return False
    profile = _profile(user)
    if profile is None:
        return False
    return profile.role != 'customer'


def can_manage_cycles(user: User, project: Project) -> bool:
    """Создание цикла и переходы статусов: ГИП проекта или админ."""
    if user is None or not user.is_authenticated or project is None:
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
    if project.gip_id == user.pk:
        return True
    # ГИП проекта определяется составом проекта (ProjectMembership).
    return project.memberships.filter(
        user=user, role_in_project='gip',
    ).exists()


def _ensure_can_manage(user: User, project: Project) -> None:
    if not can_manage_cycles(user, project):
        raise PermissionDenied(
            'Создавать циклы и менять их статусы может ГИП проекта '
            'или администратор'
        )


def can_assign_task_wave(user: User, design_task: DesignTask) -> bool:
    """Право привязки задания к циклу — та же проверка, что в assign_task."""
    if user is None or not user.is_authenticated or design_task is None:
        return False
    if can_manage_cycles(user, design_task.project):
        return True
    return check_write_permission(user, design_task.source_section)


def is_section_leader(user: User, project: Project, section: Section) -> bool:
    """Хелпер прав: пользователь — руководитель группы раздела проекта.

    Используется всеми проверками роли (Ф0.2: приёмка работ, задания
    своего раздела). Право складывается из двух условий сразу, как в
    ``storage.domain.services.check_write_permission``:
    роль профиля ``group_leader`` **и** назначение ``SectionAssignment``
    на пару (проект × раздел). Ни одно из условий по отдельности прав
    не даёт: назначение на раздел без роли флагом прав не считается,
    а роль без назначения не действует ни в одном разделе.
    """
    if user is None or not user.is_authenticated:
        return False
    if project is None or section is None:
        return False
    if section.project_id != project.pk:
        return False
    profile = _profile(user)
    if profile is None or profile.role != 'group_leader':
        return False
    return section.section_assignments.filter(user=user).exists()


# =====================================================================
# Чтение (списки и счётчики)
# =====================================================================


def list_project_waves(project: Project):
    """Циклы проекта для вкладки: счётчик заданий одним запросом.

    ``Count`` аннотирует число привязанных заданий; ``select_related``
    убирает N+1 по создателю. Сортировка — номер цикла (хронология
    планирования), номер уникален внутри проекта.
    """
    return (
        Wave.objects.filter(project=project)
        .select_related('created_by')
        .annotate(tasks_count=Count('design_tasks'))
        .order_by('number')
    )


def list_section_leaders(project: Project):
    """Назначения руководителей групп проекта (для проверок и отчётов)."""
    from storage.domain.models import SectionAssignment

    return (
        SectionAssignment.objects.filter(project=project)
        .select_related('section', 'user', 'created_by')
        .order_by('section__order', 'section__code')
    )


def waves_for_task_assignment(project: Project):
    """Циклы, к которым можно привязать задание (planned / in_progress)."""
    return (
        Wave.objects.filter(
            project=project,
            status__in=(Wave.Status.PLANNED, Wave.Status.IN_PROGRESS),
        )
        .order_by('number')
    )


def open_tasks_for_wave(wave: Wave):
    """Незакрытые задания цикла (для комментария при завершении)."""
    return (
        DesignTask.objects.filter(wave=wave, status__in=OPEN_TASK_STATUSES)
        .select_related('source_section', 'target_section', 'assignee')
        .order_by('due_date', 'pk')
    )


# =====================================================================
# Сервисы цикла
# =====================================================================


def _validate_goal(goal: str) -> str:
    cleaned = (goal or '').strip()
    if not cleaned:
        raise ValueError(
            'Цель цикла обязательна: одно предложение о том, что предъявляем'
        )
    if len(cleaned) > 500:
        raise ValueError('Цель цикла не должна превышать 500 символов')
    return cleaned


def _validate_dates(start_date, end_date) -> None:
    if start_date is None or end_date is None:
        raise ValueError('Укажите даты начала и окончания цикла')
    if end_date < start_date:
        raise ValueError('Дата окончания не может быть раньше даты начала')


def _log_status_change(
    wave: Wave,
    old_status: str,
    new_status: str,
    user: User,
    comment: str = '',
) -> None:
    WaveStatusLog.objects.create(
        wave=wave,
        old_status=old_status,
        new_status=new_status,
        changed_by=user,
        comment=comment or '',
    )


def _active_overlap_warning(project: Project, start_date, end_date, exclude_pk=None):
    """Предупреждение о пересечении дат с активным циклом (не блокирует).

    Активные циклы — «Планируется» и «В работе». Интервалы дат
    считаются **включительно** (замкнутые отрезки): цикл A пересекается
    с B, если A.start <= B.end и A.end >= B.start, то есть общий день
    на границе — уже пересечение (08–14 и 14–20 предупредят, 08–14 и
    15–20 — нет). Спека §2.1 длину интервала не оговаривает, поэтому
    поведение оставлено как есть, а формулировка приведена к факту.
    """
    overlaps = Wave.objects.filter(
        project=project,
        status__in=(Wave.Status.PLANNED, Wave.Status.IN_PROGRESS),
        start_date__lte=end_date,
        end_date__gte=start_date,
    )
    if exclude_pk is not None:
        overlaps = overlaps.exclude(pk=exclude_pk)
    first = overlaps.order_by('number').first()
    if first is None:
        return None
    return (
        f'Даты пересекаются с активным циклом №{first.number} '
        f'({first.start_date:%d.%m.%Y}–{first.end_date:%d.%m.%Y}). '
        'Пересечение не блокирует создание.'
    )


def _allocate_wave_number(project: Project) -> int:
    """Номер нового цикла: ``max(number) + 1`` под блокировкой проекта.

    ``select_for_update()`` по строке проекта сериализует выдачу
    номеров: два одновременных ``create_wave`` одного проекта встают в
    очередь на этой строке и получают разные номера, а не нарушение
    ``uniq_wave_number_per_project``. Вызывать только внутри
    ``transaction.atomic()`` — иначе PostgreSQL снимает блокировку сразу
    (и выдаёт предупреждение).
    """
    Project.objects.select_for_update().filter(pk=project.pk).exists()
    last_number = (
        Wave.objects.filter(project=project).aggregate(
            last=Max('number'),
        )['last']
        or 0
    )
    return last_number + 1


def create_wave(
    user: User,
    project: Project,
    goal: str,
    start_date,
    end_date,
) -> Wave:
    """Создание цикла в статусе «Планируется» (спека 4.0, §2.1).

    Инварианты: цель непустая (после strip), end_date >= start_date,
    номер = max(project)+1 (выдача под блокировкой строки проекта).
    Возвращает Wave; предупреждение о пересечении дат с активным
    циклом кладётся в транзиентный атрибут ``wave.date_overlap_notice``
    (None — пересечения нет): сигнатура ``-> Wave`` сохранена, а
    предупреждение не блокирует создание.
    """
    _ensure_can_manage(user, project)
    cleaned_goal = _validate_goal(goal)
    _validate_dates(start_date, end_date)

    with transaction.atomic():
        number = _allocate_wave_number(project)
        try:
            # Вложенный atomic (= SAVEPOINT): конфликт номера откатывает
            # только вставку, а не транзакцию целиком.
            with transaction.atomic():
                wave = Wave.objects.create(
                    project=project,
                    number=number,
                    goal=cleaned_goal,
                    start_date=start_date,
                    end_date=end_date,
                    status=Wave.Status.PLANNED,
                    created_by=user,
                )
        except IntegrityError as exc:
            raise ValueError(
                'Номер цикла уже занят другим циклом проекта — '
                'повторите создание'
            ) from exc
        notice = _active_overlap_warning(
            project, start_date, end_date, exclude_pk=wave.pk,
        )
    wave.date_overlap_notice = notice
    logger.info(
        "create_wave: user=%s project=%s wave=%s number=%s overlap=%s",
        user.pk, project.pk, wave.pk, wave.number, bool(notice),
    )
    return wave


def _ensure_transition(wave: Wave, expected_status: str, error: str) -> None:
    if wave.status != expected_status:
        raise ValueError(error)


def start_cycle(user: User, wave: Wave) -> Wave:
    """Запуск цикла: planned → in_progress.

    Цель проверяется повторно: цикл без цели не стартует, даже если
    запись повреждена мимо формы создания.
    """
    _ensure_can_manage(user, wave.project)
    _ensure_transition(
        wave,
        Wave.Status.PLANNED,
        'Запустить можно только цикл в статусе «Планируется»',
    )
    _validate_goal(wave.goal)
    _validate_dates(wave.start_date, wave.end_date)

    old_status = wave.status
    with transaction.atomic():
        wave.status = Wave.Status.IN_PROGRESS
        wave.save(update_fields=['status', 'updated_at'], allow_status_change=True)
        _log_status_change(wave, old_status, wave.status, user)
    logger.info("start_cycle: user=%s wave=%s", user.pk, wave.pk)
    return wave


def move_cycle_to_review(user: User, wave: Wave) -> Wave:
    """Объявление комплектов на предъявлении: in_progress → review."""
    _ensure_can_manage(user, wave.project)
    _ensure_transition(
        wave,
        Wave.Status.IN_PROGRESS,
        'На ревью можно перевести только цикл в статусе «В работе»',
    )

    old_status = wave.status
    with transaction.atomic():
        wave.status = Wave.Status.REVIEW
        wave.save(update_fields=['status', 'updated_at'], allow_status_change=True)
        _log_status_change(wave, old_status, wave.status, user)
    logger.info("move_cycle_to_review: user=%s wave=%s", user.pk, wave.pk)
    return wave


def close_cycle(user: User, wave: Wave, comment: str = '') -> list:
    """Закрытие цикла: review → closed.

    Незакрытые задания фиксируются фактом в комментарии журнала и не
    блокируют завершение. Возвращает список незакрытых заданий — вьюха
    показывает их ГИПу для комментария.
    """
    _ensure_can_manage(user, wave.project)
    _ensure_transition(
        wave,
        Wave.Status.REVIEW,
        'Завершить можно только цикл в статусе «На ревью»',
    )
    open_tasks = list(open_tasks_for_wave(wave))

    old_status = wave.status
    with transaction.atomic():
        wave.status = Wave.Status.CLOSED
        wave.save(update_fields=['status', 'updated_at'], allow_status_change=True)
        _log_status_change(
            wave, old_status, wave.status, user, comment=comment,
        )
    logger.info(
        "close_cycle: user=%s wave=%s open_tasks=%s",
        user.pk, wave.pk, len(open_tasks),
    )
    return open_tasks


def remove_planned_cycle(user: User, wave: Wave) -> dict:
    """Снятие с планирования: физическое удаление только из «Планируется».

    Возвращает данные для записи в PROGRESS.md (спека §3: снятие
    разрешено только в planned, факт фиксируется в журнале проекта).
    Привязанные задания открепляются (FK SET_NULL) — их число входит
    в возвращаемые данные.

    ``Increment.wave`` — ``PROTECT`` (спека §2.2): комплект ссылается на
    цикл, поэтому цикл с комплектами физически не удаляется. Вместо
    ``ProtectedError`` → 500 сервис отдаёт ``ValueError`` с текстом «что
    мешает и что делать» — вьюха показывает его сообщением.
    """
    _ensure_can_manage(user, wave.project)
    _ensure_transition(
        wave,
        Wave.Status.PLANNED,
        'Снять с планирования можно только цикл в статусе «Планируется»',
    )
    increments_count = wave.increments.count()
    if increments_count:
        raise ValueError(
            f'Снять цикл с планирования нельзя: в нём есть предъявляемые '
            f'комплекты ({increments_count}). Удалите черновики комплектов '
            'или оставьте цикл в работе.'
        )
    data = {
        'project': wave.project.code,
        'number': wave.number,
        'goal': wave.goal,
        'start_date': wave.start_date.isoformat(),
        'end_date': wave.end_date.isoformat(),
        'detached_tasks': wave.design_tasks.count(),
        'removed_at': timezone.now().isoformat(timespec='seconds'),
    }
    wave_pk = wave.pk
    try:
        with transaction.atomic():
            wave.delete()
    except ProtectedError as exc:
        # Вторая линия защиты: PROTECT может сработать и на связи, о
        # которой сервис не знает (новый FK на цикл из другого пакета).
        raise ValueError(
            'Снять цикл с планирования нельзя: на него ссылаются '
            'связанные объекты. Удалите их и повторите снятие.'
        ) from exc
    logger.info(
        "remove_planned_cycle: user=%s wave=%s project=%s number=%s",
        user.pk, wave_pk, data['project'], data['number'],
    )
    return data


# =====================================================================
# Привязка задания к циклу
# =====================================================================


def assign_task(user: User, design_task: DesignTask, wave) -> DesignTask:
    """Привязка задания к циклу или открепление (wave=None).

    Права — существующая проверка правки задания: ГИП/админ проекта или
    write-доступ к разделу-источнику. Цикл должен быть в том же проекте
    и в статусе planned / in_progress (в review и closed состав работ
    фиксирован). Открепление разрешено всегда, когда есть право правки.
    """
    if design_task is None:
        raise ValueError('Задание не найдено')
    if not can_assign_task_wave(user, design_task):
        raise PermissionDenied('Нет прав изменять цикл этого задания')

    updating_fields = ['wave', 'updated_at']
    if wave is None:
        design_task.wave = None
        design_task.save(update_fields=updating_fields)
        logger.info(
            "assign_task: user=%s task=%s wave=None",
            user.pk, design_task.pk,
        )
        return design_task

    if wave.project_id != design_task.project_id:
        raise ValueError('Цикл относится к другому проекту')
    if wave.status not in (Wave.Status.PLANNED, Wave.Status.IN_PROGRESS):
        raise ValueError(
            'Привязать задание можно только к циклу в статусе '
            '«Планируется» или «В работе»'
        )
    design_task.wave = wave
    design_task.save(update_fields=updating_fields)
    logger.info(
        "assign_task: user=%s task=%s wave=%s",
        user.pk, design_task.pk, wave.pk,
    )
    return design_task


# =====================================================================
# Руководитель группы: назначение на раздел
# =====================================================================


def _ensure_participant(project: Project, target: User) -> None:
    is_member = project.memberships.filter(user=target).exists()
    if not is_member and project.gip_id != target.pk:
        raise ValueError('Руководитель группы должен быть участником проекта')


def _invalidate_assignment_cache(user: User, project: Project) -> None:
    """Сбрасывает кэш назначений раздела на инстансе пользователя.

    storage.domain.services.permissions кэширует набор разделов
    руководителя группы на время запроса; после назначения/снятия в том
    же запросе права должны читаться заново.
    """
    cache = getattr(user, '_sod_assigned_sections_cache', None)
    if cache is not None:
        cache.pop(project.pk, None)


def _validate_gap(section: Section, is_gap: bool) -> None:
    if is_gap and (section.code or '').strip().upper() != GAP_SECTION_CODE:
        raise ValueError('Подпись ГАП допустима только для раздела АР')


def assign_section_leader(
    user: User,
    project: Project,
    section: Section,
    target: User,
    is_gap: bool = False,
):
    """Назначение руководителя группы на раздел проекта (проект × раздел).

    Заменяет существующее назначение на раздел (один руководитель на
    раздел — UniqueConstraint(project, section)). ``is_gap`` — вариант
    подписи «ГАП», допустим только для раздела АР. Руководителем может
    быть участник проекта.

    **Права даёт только пара «роль + назначение».** Назначение на
    раздел само по себе прав не даёт: если у пользователя роль профиля
    не ``group_leader`` (или роль снята), ни ``is_section_leader``, ни
    ``check_write_permission`` прав не подтвердят — назначение
    останется зафиксированным участником без прав (например, его мог
    создать администратор через админку в обход сервиса). Роль
    ``group_leader`` назначается в профиле администратором; назначение
    на раздел не расширяет права на другие разделы проекта.
    """
    from storage.domain.models import SectionAssignment

    _ensure_can_manage(user, project)
    if target is None:
        raise ValueError('Укажите руководителя группы')
    if section is None or section.project_id != project.pk:
        raise ValueError('Раздел должен принадлежать проекту')
    _ensure_participant(project, target)
    _validate_gap(section, is_gap)

    with transaction.atomic():
        assignment = SectionAssignment.objects.filter(
            project=project, section=section,
        ).first()
        if assignment is None:
            assignment = SectionAssignment.objects.create(
                project=project,
                section=section,
                user=target,
                is_gap=is_gap,
                created_by=user,
            )
        else:
            assignment.user = target
            assignment.is_gap = is_gap
            assignment.save(update_fields=['user', 'is_gap'])
    _invalidate_assignment_cache(target, project)
    logger.info(
        "assign_section_leader: user=%s project=%s section=%s target=%s gap=%s",
        user.pk, project.pk, section.pk, target.pk, is_gap,
    )
    return assignment


def remove_section_leader(user: User, project: Project, section: Section) -> bool:
    """Снятие назначения руководителя группы с раздела.

    Возвращает True, если назначение было снято, False — если его не было.
    """
    from storage.domain.models import SectionAssignment

    _ensure_can_manage(user, project)
    if section is None or section.project_id != project.pk:
        raise ValueError('Раздел должен принадлежать проекту')
    removed_user = (
        SectionAssignment.objects.filter(project=project, section=section)
        .select_related('user')
        .first()
    )
    deleted, _ = SectionAssignment.objects.filter(
        project=project, section=section,
    ).delete()
    if removed_user is not None:
        _invalidate_assignment_cache(removed_user.user, project)
    logger.info(
        "remove_section_leader: user=%s project=%s section=%s deleted=%s",
        user.pk, project.pk, section.pk, deleted,
    )
    return bool(deleted)
