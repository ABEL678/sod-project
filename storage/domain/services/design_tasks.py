"""Задания (DesignTask): создание, выдача, статусы, матрица.

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

from datetime import timedelta
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Prefetch, Q, QuerySet
from django.db import transaction
from django.utils import timezone
from storage.domain.models import (
    DesignTask,
    DesignTaskAttachment,
    DesignTaskChecklistItem,
    DesignTaskStatusLog,
    Document,
    Project,
    Section,
    TaskTemplate,
    User,
)
from issues.notify import create_notification
from issues.services import ACTIVE_ISSUE_STATUSES
from storage.domain.tasks_matrix import (
    CELL_CANCELLED_STATUSES,
    CELL_DONE_STATUSES,
    CELL_IN_PROGRESS_STATUSES,
    CELL_OVERDUE_STATUSES,
    CELL_REVIEW_STATUSES,
    CELL_REWORK_STATUSES,
    CELL_WAITING_INFO_STATUSES,
    COUNTER_KEYS,
    compute_cell_status,
)

from storage.domain.services.common import logger
from storage.domain.services.access import (
    _ensure_project_access,
    _is_gip_or_admin,
    _is_project_participant,
    _is_task_participant,
    _project_gip_user,
)
from storage.domain.services.permissions import check_write_permission


# =====================================================================
# Модуль «Задания» (DesignTask) — Этап 2, спека
# docs/DESIGN_TASKS_SPEC.md v1.0, раздел 3. Модели — Этап 1 (models.py),
# UI — Этапы 3–4. Бизнес-логика заданий живёт ТОЛЬКО здесь.
# =====================================================================

# URL карточки задания. Роут появится на Этапе 3 (спека 4.3:
# /projects/<id>/tasks/<task_id>/); до тех пор ссылка в уведомлениях
# ведёт на этот канонический адрес.
def _design_task_url(task: DesignTask) -> str:
    return f'/projects/{task.project_id}/tasks/{task.pk}/'


def _notify_task(
    task: DesignTask,
    recipient: User | None,
    actor: User,
    message: str,
    verb: str = 'status_changed',
) -> None:
    """Уведомление по заданию через существующий Notification.

    Verb'ы DesignTask в Notification.VERB_CHOICES отсутствуют (модель
    issues не расширялась — Этап 2 не трогает существующие модели),
    поэтому используются ближайшие по смыслу: 'assigned' при выдаче,
    'status_changed' при переходах и напоминаниях. create_notification
    сам не шлёт уведомление актору и молча переживает ошибки; перед
    созданием проверяется принадлежность получателя проекту
    (_is_project_participant, Этап 5, безопасность).
    """
    if not _is_project_participant(recipient, task.project):
        return
    create_notification(
        recipient=recipient,
        actor=actor,
        verb=verb,
        project=task.project,
        message=message,
        url=_design_task_url(task),
    )


def _log_status_change(
    task: DesignTask,
    old_status: str,
    new_status: str,
    user: User,
    comment: str = '',
) -> None:
    DesignTaskStatusLog.objects.create(
        task=task,
        old_status=old_status,
        new_status=new_status,
        changed_by=user,
        comment=comment or '',
    )


def create_task(
    user: User,
    project: Project,
    source_section: Section,
    target_section: Section,
    title: str,
    description: str,
    due_date=None,
    assignee: User | None = None,
    template: TaskTemplate | None = None,
    priority: str = 'normal',
) -> DesignTask:
    """Создание задания со статусом DRAFT (спека 3, create_task).

    Права: user должен иметь write-доступ к source_section
    (check_write_permission) — инициатором может быть любой представитель
    отдела-источника, не обязательно ГИП. При template копируется
    чек-лист; если срок не задан — берётся template.default_duration_days.
    """
    if source_section.project_id != project.pk or target_section.project_id != project.pk:
        raise ValueError("Разделы должны принадлежать проекту задания")
    if not check_write_permission(user, source_section):
        raise PermissionDenied("Нет прав на выдачу задания от этого раздела")
    if priority not in DesignTask.Priority.values:
        raise ValueError(f"Неизвестный приоритет: {priority}")
    if assignee is not None and assignee.pk == user.pk:
        # Себе задание «через себя» — допустимо? Спека не запрещает;
        # автор одновременно исполнитель — не блокируем.
        pass

    with transaction.atomic():
        if due_date is None and template is not None:
            due_date = timezone.localdate() + timedelta(
                days=template.default_duration_days
            )
        task = DesignTask.objects.create(
            project=project,
            source_section=source_section,
            target_section=target_section,
            author=user,
            assignee=assignee,
            template=template,
            title=title,
            description=description,
            due_date=due_date,
            status=DesignTask.Status.DRAFT,
            priority=priority,
        )
        if template is not None and template.checklist:
            DesignTaskChecklistItem.objects.bulk_create(
                DesignTaskChecklistItem(task=task, text=str(item))
                for item in template.checklist
            )
    logger.info(
        "create_task: user=%s task=%s project=%s %s→%s template=%s",
        user.pk, task.pk, project.code,
        source_section.code, target_section.code,
        template.pk if template else None,
    )
    return task


def issue_task(user: User, task: DesignTask) -> DesignTask:
    """Выдача задания: DRAFT → ISSUED (спека 3, issue_task).

    Права: только author или gip/admin. Заполняет issued_at, пишет лог и
    уведомляет исполнителя.
    """
    if task.status != DesignTask.Status.DRAFT:
        raise ValueError("Выдать можно только задание в статусе DRAFT")
    if task.author_id != user.pk and not _is_gip_or_admin(user, task.project):
        raise PermissionDenied("Выдать задание может автор, ГИП или админ")

    old_status = task.status
    with transaction.atomic():
        task.status = DesignTask.Status.ISSUED
        task.issued_at = timezone.now()
        task.save(update_fields=['status', 'issued_at', 'updated_at'])
        _log_status_change(task, old_status, DesignTask.Status.ISSUED, user)
        if task.assignee is not None:
            _notify_task(
                task,
                task.assignee,
                user,
                f'Вам выдано задание #{task.pk}: {task.title}',
                verb='assigned',
            )
    logger.info(
        "issue_task: user=%s task=%s assignee=%s",
        user.pk, task.pk, task.assignee_id,
    )
    return task


# Матрица переходов (спека 3): (old_status, new_status) → кто разрешён.
# Роли: A=assignee, AU=author, G=gip/admin. Условия (обязательный
# комментарий, output-attachment) проверяются отдельно.
_DESIGN_TASK_TRANSITIONS = {
    (DesignTask.Status.ISSUED, DesignTask.Status.IN_PROGRESS): {'A'},
    (DesignTask.Status.IN_PROGRESS, DesignTask.Status.ON_HOLD): {'A'},
    (DesignTask.Status.ON_HOLD, DesignTask.Status.IN_PROGRESS): {'A'},
    (DesignTask.Status.IN_PROGRESS, DesignTask.Status.COMPLETED): {'A'},
    (DesignTask.Status.COMPLETED, DesignTask.Status.REVIEW): {'AU', 'G'},
    (DesignTask.Status.REVIEW, DesignTask.Status.ACCEPTED): {'AU', 'G'},
    (DesignTask.Status.REVIEW, DesignTask.Status.RETURNED): {'AU', 'G'},
    (DesignTask.Status.RETURNED, DesignTask.Status.IN_PROGRESS): {'A'},
}

# Переходы «Любой → CANCELLED»: author/gip/admin, с комментарием.
# Терминальные статусы отменять нельзя: ACCEPTED уже закрыт заданием,
# CANCELLED — повторная отмена бессмысленна (интерпретация «Любой»,
# см. отчёт аудита).
_DESIGN_TASK_FINAL_STATUSES = {
    DesignTask.Status.ACCEPTED,
    DesignTask.Status.CANCELLED,
}

# Переходы, требующие непустого комментария (колонка «Условие» матрицы).
_COMMENT_REQUIRED = {
    DesignTask.Status.ON_HOLD,
    DesignTask.Status.RETURNED,
    DesignTask.Status.CANCELLED,
}


def update_task_status(
    user: User,
    task: DesignTask,
    new_status: str,
    comment: str = '',
) -> DesignTask:
    """Смена статуса по матрице переходов (спека 3, update_task_status).

    Права — по матрице (assignee / author / gip / admin). Недопустимый
    переход или нарушенное условие → ValidationError; отсутствие прав →
    PermissionDenied. Каждый переход пишется в DesignTaskStatusLog;
    переходы уведомляют противоположную сторону (Этап 5): действия
    исполнителя (принято в работу, приостановлено, возобновлено,
    выполнено) видят автор/ГИП, действия автора/ГИПа (на проверку,
    доработка, принято, отмена) видит исполнитель (+ автор при отмене).
    """
    if new_status not in DesignTask.Status.values:
        raise ValueError(f"Неизвестный статус: {new_status}")
    if new_status == task.status:
        raise ValueError("Новый статус совпадает с текущим")

    old_status = task.status

    if new_status == DesignTask.Status.CANCELLED:
        if old_status in _DESIGN_TASK_FINAL_STATUSES:
            raise ValidationError(
                f"Нельзя отменить задание в статусе {old_status}"
            )
        if task.author_id != user.pk and not _is_gip_or_admin(user, task.project):
            raise PermissionDenied("Отменить задание может автор, ГИП или админ")
    else:
        allowed = _DESIGN_TASK_TRANSITIONS.get((old_status, new_status))
        if allowed is None:
            raise ValidationError(
                f"Переход {old_status} → {new_status} запрещён матрицей"
            )
        if not (
            ('A' in allowed and task.assignee_id == user.pk)
            or ('AU' in allowed and task.author_id == user.pk)
            or ('G' in allowed and _is_gip_or_admin(user, task.project))
        ):
            raise PermissionDenied(
                f"Переход {old_status} → {new_status} недоступен вашей роли"
            )

    comment = (comment or '').strip()
    if new_status in _COMMENT_REQUIRED and not comment:
        raise ValidationError(
            f"Переход в статус {new_status} требует комментария"
        )

    if (
        new_status == DesignTask.Status.COMPLETED
        and not task.attachments.filter(kind=DesignTaskAttachment.Kind.OUTPUT).exists()
    ):
        raise ValidationError(
            "Перед отметкой выполнения приложите результат (output)"
        )

    with transaction.atomic():
        task.status = new_status
        update_fields = ['status', 'updated_at']
        if new_status == DesignTask.Status.ACCEPTED:
            task.accepted_at = timezone.now()
            task.closed_by = user
            update_fields += ['accepted_at', 'closed_by']
        task.save(update_fields=update_fields)
        _log_status_change(task, old_status, new_status, user, comment)

        # Уведомления (Этап 5): ключевые переходы сообщают заинтересованной
        # стороне. Получатель — противоположная по роли сторона: действия
        # исполнителя видят автор/ГИП (create_notification не уведомляет
        # актора), действия автора/ГИПа видит исполнитель. Длинная причина
        # обрезается до 200 знаков (полный текст — в DesignTaskStatusLog).
        if new_status == DesignTask.Status.COMPLETED:
            for recipient in {task.author, _project_gip_user(task.project)} - {None, user}:
                _notify_task(
                    task,
                    recipient,
                    user,
                    f'Задание #{task.pk} ожидает проверки',
                )
        elif new_status == DesignTask.Status.IN_PROGRESS:
            # ISSUED → IN_PROGRESS («принято в работу») и
            # ON_HOLD → IN_PROGRESS («возобновлено») — оба делает
            # исполнитель, уведомляем автора и ГИПа.
            message = (
                f'Задание #{task.pk} принято в работу'
                if old_status == DesignTask.Status.ISSUED
                else f'Задание #{task.pk} возобновлено'
            )
            for recipient in {task.author, _project_gip_user(task.project)} - {None, user}:
                _notify_task(task, recipient, user, message)
        elif new_status == DesignTask.Status.ON_HOLD:
            for recipient in {task.author, _project_gip_user(task.project)} - {None, user}:
                _notify_task(
                    task,
                    recipient,
                    user,
                    f'Задание #{task.pk} приостановлено. '
                    f'Причина: {comment[:200]}',
                )
        elif new_status == DesignTask.Status.RETURNED:
            _notify_task(
                task,
                task.assignee,
                user,
                f'Задание #{task.pk} возвращено на доработку. '
                f'Причина: {comment[:200]}',
            )
        elif new_status == DesignTask.Status.REVIEW:
            _notify_task(
                task,
                task.assignee,
                user,
                f'Задание #{task.pk} отправлено на проверку',
            )
        elif new_status == DesignTask.Status.ACCEPTED:
            _notify_task(
                task,
                task.assignee,
                user,
                f'Задание #{task.pk} принято: {task.title}',
            )
        elif new_status == DesignTask.Status.CANCELLED:
            for recipient in {task.assignee, task.author} - {None, user}:
                _notify_task(
                    task,
                    recipient,
                    user,
                    f'Задание #{task.pk} отменено. Причина: {comment[:200]}',
                )

    logger.info(
        "update_task_status: user=%s task=%s %s→%s",
        user.pk, task.pk, old_status, new_status,
    )
    return task


def add_task_attachment(
    user: User,
    task: DesignTask,
    kind: str,
    document: Document | None = None,
    file=None,
) -> DesignTaskAttachment:
    """Вложение к заданию (спека 3, add_task_attachment).

    Права по kind: input — author или gip/admin (передача исходных
    данных), output — только assignee (результат, только в статусе
    IN_PROGRESS), comment — любые участники. Требуется хотя бы одно из
    document/file.
    """
    if kind not in DesignTaskAttachment.Kind.values:
        raise ValueError(f"Неизвестный тип вложения: {kind}")
    if document is None and file is None:
        raise ValidationError("Вложение требует документ или файл")

    is_gip_or_admin = _is_gip_or_admin(user, task.project)
    if kind == DesignTaskAttachment.Kind.INPUT:
        if task.author_id != user.pk and not is_gip_or_admin:
            raise PermissionDenied(
                "Входные данные добавляет автор задания, ГИП или админ"
            )
    elif kind == DesignTaskAttachment.Kind.OUTPUT:
        if task.assignee_id != user.pk:
            raise PermissionDenied("Результат добавляет только исполнитель")
        if task.status != DesignTask.Status.IN_PROGRESS:
            raise ValidationError(
                "Результат можно прикладывать только в статусе В работе"
            )
    else:  # comment
        if not _is_task_participant(user, task):
            raise PermissionDenied(
                "Комментарии оставляют только участники задания"
            )

    attachment = DesignTaskAttachment.objects.create(
        task=task,
        document=document,
        file=file,
        kind=kind,
        uploaded_by=user,
    )
    logger.info(
        "add_task_attachment: user=%s task=%s kind=%s attachment=%s",
        user.pk, task.pk, kind, attachment.pk,
    )
    return attachment


def toggle_checklist_item(
    user: User,
    item: DesignTaskChecklistItem,
) -> DesignTaskChecklistItem:
    """Отметка/снятие пункта чек-листа (спека 3, toggle_checklist_item).

    Права: только assignee или gip/admin. При выполнении фиксируются
    done_by/done_at; при снятии — сбрасываются.
    """
    task = item.task
    if task.assignee_id != user.pk and not _is_gip_or_admin(user, task.project):
        raise PermissionDenied("Чек-лист отмечает исполнитель, ГИП или админ")

    item.is_done = not item.is_done
    if item.is_done:
        item.done_by = user
        item.done_at = timezone.now()
    else:
        item.done_by = None
        item.done_at = None
    item.save(update_fields=['is_done', 'done_by', 'done_at'])
    logger.info(
        "toggle_checklist_item: user=%s item=%s is_done=%s",
        user.pk, item.pk, item.is_done,
    )
    return item


# Не-терминальные статусы заданий (спека 4.4, Этап 6): всё, кроме
# ACCEPTED / CANCELLED. Определяют «просрочено» в сводке ГИПа и состав
# открытых заданий в экспорте дашборда: «выполнено» (COMPLETED) и
# «возвращено» (RETURNED) тоже считаются незакрытыми — просрочка не
# исчезает от смены статуса (семантика сводки Этапа 2 сохранена;
# _NOT_CLOSED_TASK_STATUSES Этапа 5 не трогается — другой состав).
_NOT_TERMINAL_TASK_STATUSES = [
    DesignTask.Status.DRAFT,
    DesignTask.Status.ISSUED,
    DesignTask.Status.IN_PROGRESS,
    DesignTask.Status.ON_HOLD,
    DesignTask.Status.COMPLETED,
    DesignTask.Status.REVIEW,
    DesignTask.Status.RETURNED,
]


def task_summary_for_gip(project: Project) -> dict:
    """Сводка по заданиям проекта для дашборда ГИПа (спека 3, 4.4).

    overdue: due_date < сегодня и статус не в терминальных
    (ACCEPTED, CANCELLED) — см. _NOT_TERMINAL_TASK_STATUSES.
    awaiting_review: статус REVIEW.
    """
    today = timezone.localdate()
    queryset = DesignTask.objects.filter(project=project)
    by_status_counts = queryset.values('status').annotate(total=Count('id'))
    by_status = {row['status']: row['total'] for row in by_status_counts}
    return {
        'total': queryset.count(),
        'by_status': by_status,
        'overdue': queryset.filter(
            due_date__lt=today,
            status__in=_NOT_TERMINAL_TASK_STATUSES,
        ).count(),
        'on_hold': by_status.get(DesignTask.Status.ON_HOLD, 0),
        'awaiting_review': by_status.get(DesignTask.Status.REVIEW, 0),
    }


def tasks_requiring_attention(project: Project) -> list[DesignTask]:
    """Задания «Требуют внимания» для дашборда ГИПа (спека 4.4, Этап 6).

    Просроченные (due_date < сегодня, статус не-терминальный),
    ожидающие проверки (REVIEW), на уточнении (ON_HOLD) и задания,
    заблокированные активными замечаниями (blocking_issues__status__in
    ACTIVE_ISSUE_STATUSES). Один запрос с select_related, как в list_tasks
    (производительность); задание попадает в результат один раз —
    причина выбирается по приоритету overdue → blocked → review → on_hold.
    Сортировка: группа по приоритету причины, внутри группы due_date
    по возрастанию (без срока — в конец), затем pk.
    """
    from issues.models import Issue

    today = timezone.localdate()
    active_issue_statuses = ACTIVE_ISSUE_STATUSES
    rows = (
        DesignTask.objects.filter(project=project)
        .filter(
            Q(status__in=(
                DesignTask.Status.REVIEW,
                DesignTask.Status.ON_HOLD,
            ))
            | Q(due_date__lt=today,
                status__in=_NOT_TERMINAL_TASK_STATUSES)
            | Q(blocking_issues__status__in=active_issue_statuses)
        )
        .select_related(
            'project', 'source_section', 'target_section',
            'author', 'assignee', 'template',
        )
        .prefetch_related(
            Prefetch(
                'blocking_issues',
                queryset=Issue.objects.filter(status__in=active_issue_statuses),
                to_attr='_active_blocking',
            ),
        )
        .distinct()
    )
    reason_rank = {'overdue': 0, 'blocked': 1, 'review': 2, 'on_hold': 3}
    decorated = []
    for task in rows:
        is_overdue = bool(
            task.due_date
            and task.due_date < today
            and task.status in _NOT_TERMINAL_TASK_STATUSES
        )
        if is_overdue:
            reason = 'overdue'
        elif len(task._active_blocking) > 0:
            reason = 'blocked'
        elif task.status == DesignTask.Status.REVIEW:
            reason = 'review'
        else:
            reason = 'on_hold'
        task.is_overdue = is_overdue
        task.attention_reason = reason
        task.overdue_days = (today - task.due_date).days if is_overdue else 0
        decorated.append(
            (reason_rank[reason], task.due_date is None,
             task.due_date or today, task.pk, task)
        )
    decorated.sort(key=lambda row: row[:4])
    return [row[-1] for row in decorated]


def tasks_matrix_for_project(project: Project, today=None) -> dict:
    """Матрица заданий проекта: агрегированный статус по парам разделов.

    Источник — существующие DesignTask (К2): ноль новых моделей, ноль
    миграций. Оси — Section проекта без COMMON (прецедент
    get_sections_with_counts, :550–551), порядок (order, code). Ячейка
    показывает 7-статусную цепочку К1 (compute_cell_status) и четыре
    честных счётчика К3/Ф3.

    Запросы: один на оси + один GROUP BY по
    (source_section_id, target_section_id) — префикс индекса
    design_task_proj_src_tgt_idx (models.py:807–814).

    Права не проверяет: гейт — во вьюхе, как у task_summary_for_gip
    (прецедент views.py:1885–1888).
    """
    if today is None:
        today = timezone.localdate()

    sections = list(
        Section.objects.filter(project=project)
        .exclude(code='COMMON')
        .order_by('order', 'code')
    )
    section_ids = {section.pk for section in sections}

    not_cancelled = ~Q(status__in=CELL_CANCELLED_STATUSES)
    rows = (
        DesignTask.objects.filter(project=project)
        .values('source_section_id', 'target_section_id')
        .annotate(
            non_cancelled=Count('id', filter=not_cancelled),
            done=Count('id', filter=Q(status__in=CELL_DONE_STATUSES)),
            overdue=Count(
                'id',
                filter=Q(
                    due_date__lt=today,
                    status__in=CELL_OVERDUE_STATUSES,
                ),
            ),
            returned=Count('id', filter=Q(status__in=CELL_REWORK_STATUSES)),
            on_hold=Count('id', filter=Q(status__in=CELL_WAITING_INFO_STATUSES)),
            review=Count('id', filter=Q(status__in=CELL_REVIEW_STATUSES)),
            in_progress=Count('id', filter=Q(status__in=CELL_IN_PROGRESS_STATUSES)),
        )
    )

    cells = {}
    for row in rows:
        source_id = row['source_section_id']
        target_id = row['target_section_id']
        # Пары с разделом вне осей (COMMON) в решётку не попадают.
        if source_id not in section_ids or target_id not in section_ids:
            continue
        counters = {key: row[key] for key in COUNTER_KEYS}
        # Ячейка — dict (З2: без NamedTuple); в шаблоне работает и как
        # cell.status, и как cell['status'].
        # Служебные ключи — не для шаблона (внутренние счётчики правил 1/3/4/5):
        #   non_cancelled, returned, on_hold, review.
        # Отображаемых счётчиков ровно 4 (К3, план §3.2): total, in_progress, overdue, done.
        cells[(source_id, target_id)] = {
            'source_section_id': source_id,
            'target_section_id': target_id,
            'status': compute_cell_status(counters),
            'total': counters['non_cancelled'],
            'in_progress': counters['in_progress'],
            'overdue': counters['overdue'],
            'done': counters['done'],
            'non_cancelled': counters['non_cancelled'],
            'returned': counters['returned'],
            'on_hold': counters['on_hold'],
            'review': counters['review'],
        }

    return {'sections': sections, 'cells': cells, 'today': today}


def can_view_all_tasks(user: User, project: Project) -> bool:
    """Видит ли пользователь все задания проекта (спека 3, list_tasks 'all').

    Тонкая обёртка над _is_gip_or_admin — тот же предикат, что и
    PermissionDenied-гейт внутри list_tasks('all'). Нужна вкладке
    «Задания» (спека 4.1, Этап 3): сегмент-контрол «Все / Входящие /
    Исходящие» показывает сегмент «Все» только тем, кого сервис не
    отклонит, — UI и права не расходятся. Новая функция, существующие
    сервисы Этапа 2 не изменены.
    """
    return _is_gip_or_admin(user, project)


def list_tasks(
    project: Project,
    user: User,
    role_filter: str = 'all',
) -> QuerySet:
    """Список заданий проекта (спека 3, list_tasks).

    role_filter: 'incoming' — назначенные мне; 'outgoing' — созданные
    мной; 'all' — все задания (только gip/admin проекта, иначе
    PermissionDenied). Доступ к проекту обязателен для всех вариантов.
    """
    _ensure_project_access(user, project)
    if role_filter not in ('incoming', 'outgoing', 'all'):
        raise ValueError(f"Неизвестный role_filter: {role_filter}")
    if role_filter == 'all' and not _is_gip_or_admin(user, project):
        raise PermissionDenied(
            "Все задания проекта видит только ГИП или админ"
        )
    queryset = (
        DesignTask.objects.filter(project=project)
        .select_related(
            'project', 'source_section', 'target_section',
            'author', 'assignee', 'template',
        )
    )
    if role_filter == 'incoming':
        queryset = queryset.filter(assignee=user)
    elif role_filter == 'outgoing':
        queryset = queryset.filter(author=user)
    return queryset.order_by('-created_at')
