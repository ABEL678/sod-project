"""Оценки заданий в нормо-часах — бизнес-логика (Ф2.1, R4, шаг 1).

Правила шага (``docs/MASTER_SPEC_4.0.md``, Ф2.1, R4):

* источник оценки — элемент состава работ ГИП (``BacklogItem``, приём К1 вниз),
  ключ обмена — ``external_id``;
* оценку можно **локально скорректировать**, и по каждой правке видно, кто и
  когда поменял и какое значение было до этого;
* менять оценки может ГИП проекта или администратор компании — тот же круг,
  кто ведёт цикл (``can_manage_project_participants``); остальные участники
  видят оценки, но не меняют;
* данные должны быть пригодны для расчёта скорости цикла (К4) — сам расчёт в
  этом шаге не выполняется, но суммы по циклам уже считаются
  (:func:`norm_hours_totals_by_cycle`).

Модуль без Django-представлений: вьюхи только переводят исключения в ответы.
"""

import logging
from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Count, Sum

from storage.domain.estimate_models import TaskEstimate, TaskEstimateChange
from storage.domain.models import DesignTask, Project, User
from storage.domain.services.access import can_manage_project_participants

logger = logging.getLogger(__name__)

# Границы оценки. Нижняя — шаг квантования поля (``decimal_places=2``),
# верхняя — предел ``DecimalField(max_digits=10, decimal_places=2)``: больше
# в поле физически не влезет, и «принять и обрезать» здесь хуже, чем отказать.
MIN_NORM_HOURS = Decimal('0.01')
MAX_NORM_HOURS = Decimal('99999.99')
NORM_HOURS_QUANTUM = Decimal('0.01')

# Длины — по контракту К1 (``external_id`` 100) и по полю комментария.
BACKLOG_EXTERNAL_ID_MAX_LENGTH = 100
COMMENT_MAX_LENGTH = 255


class EstimateInputInvalid(ValueError):
    """Недопустимое значение оценки, адресат изменения или привязка к К1."""


class EstimateAccessDenied(PermissionDenied):
    """Нет прав на изменение оценки."""


class EstimateConflict(EstimateInputInvalid):
    """Оценку одновременно создал другой пользователь (повторите запрос)."""


def can_manage_estimates(user: User | None, project: Project) -> bool:
    """Может ли пользователь менять оценки заданий проекта.

    Круг прав — ГИП проекта или администратор компании: оценки заданий
    попадают в скорость цикла и в форму 10, поэтому их правит тот, кто ведёт
    цикл. Руководитель группы и исполнитель видят оценки, но не меняют.
    """
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    return can_manage_project_participants(user, project)


def _ensure_can_manage(user: User | None, project: Project) -> None:
    if not can_manage_estimates(user, project):
        raise EstimateAccessDenied('Нет прав на изменение оценок проекта')


def parse_norm_hours(raw) -> Decimal:
    """Привести входное значение к нормо-часам с проверкой границ.

    Принимает число, ``Decimal`` или строку; запятая как разделитель
    допускается (обычная русская запись в форме). Отказ — на пустое значение,
    нечисло, ``NaN``/``inf``, ноль, отрицательное, меньше шага и больше
    предела поля.
    """
    if isinstance(raw, Decimal):
        value = raw
    elif isinstance(raw, bool):
        raise EstimateInputInvalid('оценка: ожидалось число')
    elif isinstance(raw, int):
        value = Decimal(raw)
    elif isinstance(raw, float):
        value = Decimal(str(raw))
    elif isinstance(raw, str):
        text = raw.strip().replace(',', '.')
        if not text:
            raise EstimateInputInvalid('оценка: пустое значение')
        try:
            value = Decimal(text)
        except InvalidOperation:
            raise EstimateInputInvalid('оценка: ожидалось число') from None
    else:
        raise EstimateInputInvalid('оценка: ожидалось число')

    if not value.is_finite():
        raise EstimateInputInvalid('оценка: ожидалось конечное число')
    value = value.quantize(NORM_HOURS_QUANTUM)
    if value <= 0:
        raise EstimateInputInvalid('оценка: должна быть больше нуля')
    if value < MIN_NORM_HOURS:
        raise EstimateInputInvalid(
            f'оценка: минимум {MIN_NORM_HOURS} нормо-часа'
        )
    if value > MAX_NORM_HOURS:
        raise EstimateInputInvalid(f'оценка: максимум {MAX_NORM_HOURS} нормо-часов')
    return value


def _normalize_backlog_external_id(raw) -> str:
    if raw is None:
        return ''
    if not isinstance(raw, str):
        raise EstimateInputInvalid('external_id элемента состава работ: ожидалась строка')
    text = raw.strip()
    if len(text) > BACKLOG_EXTERNAL_ID_MAX_LENGTH:
        raise EstimateInputInvalid(
            'external_id элемента состава работ: длиннее '
            f'{BACKLOG_EXTERNAL_ID_MAX_LENGTH} символов'
        )
    return text


def _normalize_comment(raw) -> str:
    if raw is None:
        return ''
    if not isinstance(raw, str):
        raise EstimateInputInvalid('комментарий: ожидалась строка')
    text = raw.strip()
    if len(text) > COMMENT_MAX_LENGTH:
        raise EstimateInputInvalid(f'комментарий: длиннее {COMMENT_MAX_LENGTH} символов')
    return text


def _gip_norm_hours(project: Project, external_id: str) -> Decimal | None:
    """Оценка ГИП по элементу состава работ проекта (К1) или ``None``.

    Пустой ``external_id`` — задание без элемента состава работ (оценка
    локальная). Непустой, но не найденный в проекте — отказ: ссылка на
    элемент чужого или несуществующего состава работ не должна попадать в
    оценку (изоляция проекта, §7.2 контракта).
    """
    if not external_id:
        return None
    # Локальный импорт: модуль моделей К1 тянет реестр external_id, а он не
    # нужен модулю оценок при чтении простых списков.
    from storage.domain.spine_models import SpineBacklogItem

    item = SpineBacklogItem.objects.filter(
        project=project, external_id=external_id,
    ).only('estimate_norm_hours').first()
    if item is None:
        raise EstimateInputInvalid(
            f'external_id: элемент состава работ «{external_id}» '
            'не найден в проекте'
        )
    return item.estimate_norm_hours.quantize(NORM_HOURS_QUANTUM)


def estimate_for_task(task: DesignTask | int) -> TaskEstimate | None:
    """Текущая оценка задания или ``None``."""
    task_id = task if isinstance(task, int) else task.pk
    return TaskEstimate.objects.select_related('author').filter(task_id=task_id).first()


def estimates_by_task(task_ids) -> dict:
    """Оценки по списку заданий: ``{task_id: TaskEstimate}`` (один запрос)."""
    ids = [pk for pk in task_ids if pk is not None]
    if not ids:
        return {}
    rows = TaskEstimate.objects.select_related('author').filter(task_id__in=ids)
    return {row.task_id: row for row in rows}


def estimates_for_project(project: Project, cycle=None):
    """Оценки проекта; ``cycle`` — результат :func:`parse_cycle_filter`.

    ``None`` — все оценки проекта, ``'none'`` — задания без цикла, ``int`` —
    задания указанного цикла.
    """
    from storage.domain.services.task_cycle_filter import filter_estimates_by_cycle

    queryset = TaskEstimate.objects.select_related('author', 'task').filter(
        project=project,
    ).order_by('task__wave__number', 'task_id')
    return filter_estimates_by_cycle(queryset, cycle)


def history_for_estimate(estimate: TaskEstimate):
    """История изменений оценки — новые сверху."""
    return estimate.changes.select_related('author').all()


def set_estimate(
    *,
    actor: User | None,
    project: Project,
    task: DesignTask,
    norm_hours,
    backlog_external_id='',
    comment='',
) -> TaskEstimate:
    """Задать или локально скорректировать оценку задания (одна транзакция).

    Побочные эффекты: строка текущей оценки (с автором, прежним значением и
    оценкой ГИП на момент изменения) плюс строка истории. Повторное сохранение
    того же значения и той же привязки идемпотентно: ни изменений, ни строки
    истории не появляется.
    """
    _ensure_can_manage(actor, project)
    if task is None:
        raise EstimateInputInvalid('задание: не указано')
    if task.project_id != project.pk:
        raise EstimateInputInvalid('задание: относится к другому проекту')

    value = parse_norm_hours(norm_hours)
    external_id = _normalize_backlog_external_id(backlog_external_id)
    note = _normalize_comment(comment)
    gip_value = _gip_norm_hours(project, external_id)

    with transaction.atomic():
        estimate = (
            TaskEstimate.objects.select_for_update()
            .filter(project=project, task=task)
            .first()
        )
        old_value = None if estimate is None else estimate.norm_hours

        if estimate is not None and (
            old_value == value
            and estimate.backlog_external_id == external_id
            and estimate.gip_norm_hours == gip_value
        ):
            # Идемпотентный повтор: значение не изменилось, автора и истории
            # не трогаем — иначе журнал перестал бы отражать фактические правки.
            return estimate

        source = (
            TaskEstimate.Source.GIP
            if gip_value is not None and gip_value == value
            else TaskEstimate.Source.LOCAL
        )

        if estimate is None:
            estimate = TaskEstimate(project=project, task=task)
            estimate.norm_hours = value
            estimate.previous_norm_hours = None
            estimate.gip_norm_hours = gip_value
            estimate.backlog_external_id = external_id
            estimate.source = source
            estimate.author = actor
            try:
                with transaction.atomic():
                    estimate.save()
            except IntegrityError:
                raise EstimateConflict(
                    'оценка задания уже создана, повторите запрос'
                ) from None
        else:
            estimate.norm_hours = value
            estimate.previous_norm_hours = old_value
            estimate.gip_norm_hours = gip_value
            estimate.backlog_external_id = external_id
            estimate.source = source
            estimate.author = actor
            estimate.save()

        TaskEstimateChange.objects.create(
            estimate=estimate,
            norm_hours_old=old_value,
            norm_hours_new=value,
            author=actor,
            comment=note,
        )

    logger.info(
        'Оценка задания %s проекта %s: %s → %s н/ч (автор %s)',
        task.pk, project.pk, old_value, value, getattr(actor, 'pk', None),
    )
    return estimate


def norm_hours_totals_by_cycle(project: Project) -> list:
    """Суммы оценок по циклам проекта — заготовка скорости цикла (К4).

    Расчёт скорости (нормо-часы **принятых** комплектов / длительность цикла)
    — следующий шаг Ф2.1/Ф2.2. Здесь только агрегат по оценкам заданий,
    привязанных к циклу, чтобы следующий шаг не заводил второй источник сумм.
    """
    from waves.domain.models import Wave

    rows = (
        TaskEstimate.objects.filter(project=project, task__wave__isnull=False)
        .values('task__wave_id')
        .annotate(total=Sum('norm_hours'), tasks=Count('task_id'))
        .order_by('task__wave_id')
    )
    totals = {row['task__wave_id']: row for row in rows}
    result = []
    waves = Wave.objects.filter(project=project, pk__in=list(totals)).order_by('number')
    for wave in waves:
        row = totals.get(wave.pk, {})
        result.append({
            'wave_id': wave.pk,
            'wave_number': wave.number,
            'status': wave.status,
            'total_norm_hours': str(row.get('total') or Decimal('0')),
            'tasks_count': row.get('tasks') or 0,
        })
    return result
