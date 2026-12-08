"""Напоминания о сроках заданий (beat/Celery).

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

from datetime import datetime, timedelta
from django.db.models import QuerySet
from django.utils import timezone
from storage.domain.models import DesignTask
from issues.models import Notification

from storage.domain.services.common import logger
from storage.domain.services.access import (
    _is_project_participant,
    _project_gip_user_id,
)
from storage.domain.services.design_tasks import _design_task_url


# --- Этап 5: напоминания о сроках (Celery-задачи storage/tasks.py) ------

# Открытые статусы для напоминаний «срок скоро/сегодня» (спека Этап 5):
# ISSUED, IN_PROGRESS, ON_HOLD, REVIEW.
_OPEN_TASK_STATUSES = [
    DesignTask.Status.ISSUED,
    DesignTask.Status.IN_PROGRESS,
    DesignTask.Status.ON_HOLD,
    DesignTask.Status.REVIEW,
]

# Не-терминальные статусы для напоминания о просрочке: всё, кроме
# COMPLETED / ACCEPTED / CANCELLED (черновик и «возвращено» тоже
# считаются незакрытыми — просрочка не исчезает от смены статуса).
_NOT_CLOSED_TASK_STATUSES = [
    DesignTask.Status.DRAFT,
    DesignTask.Status.ISSUED,
    DesignTask.Status.IN_PROGRESS,
    DesignTask.Status.ON_HOLD,
    DesignTask.Status.REVIEW,
    DesignTask.Status.RETURNED,
]


def _deadline_tasks(target_date, statuses, overdue: bool = False) -> QuerySet:
    """Выборка заданий для напоминаний — ОДИН запрос (производительность).

    select_related тянет проект (компания, ГИП), исполнителя и автора
    вместе с их профилями (компания нужна проверке участника), .only()
    ограничивает столбцы полями, которые реально читает рассылка.
    """
    queryset = DesignTask.objects.filter(status__in=statuses)
    queryset = (
        queryset.filter(due_date__lt=target_date)
        if overdue
        else queryset.filter(due_date=target_date)
    )
    return queryset.select_related(
        'project',
        'assignee', 'assignee__userprofile',
        'author', 'author__userprofile',
    ).prefetch_related(
        'project__memberships',
    ).only(
        'id', 'title', 'due_date',
        'project_id', 'project__id', 'project__company_id',
        'assignee_id', 'assignee__id', 'assignee__is_superuser',
        'assignee__userprofile__id', 'assignee__userprofile__company_id',
        'author_id', 'author__id', 'author__is_superuser',
        'author__userprofile__id', 'author__userprofile__company_id',
    )


def _reminder_recipients(task: DesignTask, include_author: bool) -> set[int]:
    """user_id получателей напоминания: исполнитель (просрочка — ещё автор и ГИП).

    Кандидаты-участники (исполнитель, автор) проверяются через
    _is_project_participant — уведомления не уходят за пределы проекта
    (спека Этап 5). ГИП берётся из состава и участник по определению,
    поэтому обязательный получатель просрочки всегда попадает в набор.
    """
    # Бюджет запросов — константа, от числа задач не зависит:
    # 1 (задания) + 1 (состав проекта, prefetch) + 1 (идемпотентность) +
    # 1 (bulk_create) = 4. Объекты пользователей состава не загружаются:
    # получатели — user_id; исполнитель и автор уже приходят из
    # select_related с профилями.
    candidates = {task.assignee_id: task.assignee}
    if include_author:
        candidates[task.author_id] = task.author
    recipient_ids = {
        user_id
        for user_id, user in candidates.items()
        if user_id is not None and _is_project_participant(user, task.project)
    }
    if include_author:
        gip_id = _project_gip_user_id(task.project)
        if gip_id is not None:
            recipient_ids.add(gip_id)
    return recipient_ids


def _send_task_deadline_notifications(tasks, today, recipients_of, message_of) -> int:
    """Массовая рассылка напоминаний с идемпотентностью и bulk_create.

    Идемпотентность (спека Этап 5): пара (recipient, url, message)
    уже встречалась СЕГОДНЯ → уведомление не дублируется. Ретрай
    Celery или повторный запуск beat в течение суток безопасны.
    Возвращает число созданных уведомлений.
    """
    tasks = list(tasks)
    if not tasks:
        return 0

    day_start = timezone.make_aware(datetime.combine(today, datetime.min.time()))
    url_set = {_design_task_url(task) for task in tasks}
    existing = set(
        Notification.objects.filter(
            url__in=url_set,
            created_at__gte=day_start,
        ).values_list('recipient_id', 'url', 'message')
    )

    rows = []
    for task in tasks:
        url = _design_task_url(task)
        message = message_of(task)[:300]
        for recipient_id in recipients_of(task):
            if (recipient_id, url, message) in existing:
                continue
            rows.append(Notification(
                recipient_id=recipient_id,
                actor=None,
                project_id=task.project_id,
                verb='status_changed',
                message=message,
                url=url,
            ))
    if rows:
        Notification.objects.bulk_create(rows)
    logger.info(
        "notify deadline batch: tasks=%s created=%s",
        len(tasks), len(rows),
    )
    return len(rows)


def notify_tasks_due_soon() -> int:
    """Напоминание за 2 дня до срока (спека Этап 5, notify_task_due_soon).

    Статусы ISSUED/IN_PROGRESS/ON_HOLD/REVIEW, срок == сегодня+2.
    Получатель — исполнитель. Возвращает число созданных уведомлений.
    """
    today = timezone.localdate()
    tasks = _deadline_tasks(today + timedelta(days=2), _OPEN_TASK_STATUSES)
    return _send_task_deadline_notifications(
        tasks,
        today,
        recipients_of=lambda task: _reminder_recipients(task, include_author=False),
        message_of=lambda task: (
            f'Задание #{task.pk} «{task.title}»: срок через 2 дня '
            f'({task.due_date:%d.%m.%Y})'
        ),
    )


def notify_tasks_due_today() -> int:
    """Напоминание в день срока (спека Этап 5, notify_task_due_today).

    Те же открытые статусы, срок == сегодня. Получатель — исполнитель.
    """
    today = timezone.localdate()
    tasks = _deadline_tasks(today, _OPEN_TASK_STATUSES)
    return _send_task_deadline_notifications(
        tasks,
        today,
        recipients_of=lambda task: _reminder_recipients(task, include_author=False),
        message_of=lambda task: (
            f'Задание #{task.pk} «{task.title}»: срок истекает сегодня '
            f'({task.due_date:%d.%m.%Y})'
        ),
    )


def notify_tasks_overdue() -> int:
    """Напоминание о просрочке (спека Этап 5, notify_task_overdue).

    Срок < сегодня и статус ещё не COMPLETED/ACCEPTED/CANCELLED.
    Получатели — исполнитель, автор и ГИП (просрочка важна всем
    сторонам; автор и ГИП = source задания). Идемпотентность за сутки:
    beat запускает задачу раз в час, дубликаты в пределах дня не
    создаются.
    """
    today = timezone.localdate()
    tasks = _deadline_tasks(today, _NOT_CLOSED_TASK_STATUSES, overdue=True)
    return _send_task_deadline_notifications(
        tasks,
        today,
        recipients_of=lambda task: _reminder_recipients(task, include_author=True),
        message_of=lambda task: (
            f'Задание #{task.pk} «{task.title}»: просрочено, '
            f'срок был {task.due_date:%d.%m.%Y}'
        ),
    )
