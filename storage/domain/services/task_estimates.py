"""Оценки заданий в нормо-часах — бизнес-логика (Ф2.1, R4, шаг 1).

Правила шага (``docs/MASTER_SPEC_4.0.md``, Ф2.1, R4):

* источник оценки — элемент состава работ ГИП (``BacklogItem``, приём К1 вниз),
  ключ обмена — ``external_id``;
* оценку можно **локально скорректировать**, и по каждой правке видно, кто и
  когда поменял и какое значение было до этого;
* менять оценки может ГИП проекта или администратор компании — тот же круг,
  кто ведёт цикл (``can_manage_project_participants``); остальные участники
  видят оценки, но не меняют;
* данные должны быть пригодны для расчёта скорости цикла (К4) — сам расчёт
  ведёт другой модуль (``storage.domain.services.cycle_speed``, шаг 2), а здесь
  считаются суммы по циклам: :func:`norm_hours_totals_by_cycle_all` — «сырая»
  сумма всех оценок цикла, :func:`norm_hours_totals_by_cycle_accepted` —
  исторический агрегат по **закрытым** циклам (``Wave.Status.CLOSED``); с шага 2
  он входом в скорость К4 **не является** — там принятость считается по статусу
  комплекта.

Привязка к К1 не теряется молча (правка по B-1):

* аргумент ``backlog_external_id`` не передан (``UNSET_BINDING``) — привязка и
  снимок оценки ГИП у существующей оценки **сохраняются**;
* передан пустой ``''`` — это явное открепление, и оно пишется в историю
  отдельной записью ``kind='binding'``;
* любая смена привязки или снимка ГИП — отдельная запись истории с автором,
  временем и прежним значением.

Модуль без Django-представлений: вьюхи только переводят исключения в ответы.
"""

import logging
from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Count, F, Sum
from django.utils import timezone

from storage.domain.estimate_models import (
    NORM_HOURS_MAX,
    NORM_HOURS_MIN,
    NORM_HOURS_QUANTUM,
    TaskEstimate,
    TaskEstimateChange,
)
from storage.domain.models import DesignTask, Project, User
from storage.domain.services.access import can_manage_project_participants

logger = logging.getLogger(__name__)

# Границы — из модели (единственный источник для сервиса, модели и миграции).
MIN_NORM_HOURS = NORM_HOURS_MIN
MAX_NORM_HOURS = NORM_HOURS_MAX

# Длины — по контракту К1 (``external_id`` 100) и по полю комментария.
BACKLOG_EXTERNAL_ID_MAX_LENGTH = 100
COMMENT_MAX_LENGTH = 255


class _UnsetBinding:
    """Маркер «привязка в запросе не передана» (≠ «передана пустой»)."""

    def __repr__(self) -> str:
        return 'UNSET_BINDING'


UNSET_BINDING = _UnsetBinding()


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

    Большие конечные числа (``1e100``) раньше роняли ``quantize`` в
    ``InvalidOperation`` — наружу уходил 500. Теперь это внятный отказ:
    такие числа заведомо больше предела поля, и отказ не зависит от того,
    на каком шаге их заметили.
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
    # Верхняя граница проверяется до квантования: на больших конечных числах
    # quantize поднимает InvalidOperation, а не возвращает значение.
    if value > MAX_NORM_HOURS:
        raise EstimateInputInvalid(f'оценка: максимум {MAX_NORM_HOURS} нормо-часов')
    try:
        value = value.quantize(NORM_HOURS_QUANTUM)
    except InvalidOperation:
        raise EstimateInputInvalid(
            f'оценка: ожидалось конечное число в пределах поля '
            f'({MIN_NORM_HOURS}…{MAX_NORM_HOURS})'
        ) from None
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


def _record_change(
    estimate: TaskEstimate,
    *,
    kind: str,
    author: User | None,
    comment: str = '',
    actor_kind: str = TaskEstimateChange.ActorKind.USER,
    norm_hours_old=None,
    norm_hours_new=None,
    external_old: str = '',
    external_new: str = '',
    gip_old=None,
    gip_new=None,
) -> TaskEstimateChange:
    """Записать строку истории (append-only, см. ``TaskEstimateChange``)."""
    return TaskEstimateChange.objects.create(
        estimate=estimate,
        kind=kind,
        actor_kind=actor_kind,
        # Для записей о привязке/снимке значение нормо-часов не менялось —
        # фиксируется текущее, чтобы строка оставалась читаемой.
        norm_hours_old=norm_hours_old,
        norm_hours_new=estimate.norm_hours if norm_hours_new is None else norm_hours_new,
        backlog_external_id_old=external_old,
        backlog_external_id_new=external_new,
        gip_norm_hours_old=gip_old,
        gip_norm_hours_new=gip_new,
        author=author,
        comment=comment,
    )


def set_estimate(
    *,
    actor: User | None,
    project: Project,
    task: DesignTask,
    norm_hours,
    backlog_external_id=UNSET_BINDING,
    comment='',
) -> TaskEstimate:
    """Задать или локально скорректировать оценку задания (одна транзакция).

    ``backlog_external_id``:

    * не передан (:data:`UNSET_BINDING`) — привязка к элементу состава работ
      и снимок оценки ГИП у существующей оценки **не меняются** (правка
      значения не может молча отвязать оценку от К1 — B-1);
    * передан пустой ``''`` — явное открепление: пишется отдельная запись
      истории ``kind='binding'``;
    * передан непустой — привязка к элементу состава работ проекта; ссылка на
      элемент другого проекта отклоняется.

    Побочные эффекты: строка текущей оценки (с автором, прежним значением и
    оценкой ГИП на момент изменения) плюс строки истории: значение, привязка,
    снимок ГИП — каждая только при фактическом изменении. Повторное
    сохранение того же значения и той же привязки идемпотентно: ни изменений,
    ни строки истории не появляется.
    """
    _ensure_can_manage(actor, project)
    if task is None:
        raise EstimateInputInvalid('задание: не указано')
    if task.project_id != project.pk:
        raise EstimateInputInvalid('задание: относится к другому проекту')

    value = parse_norm_hours(norm_hours)
    binding_given = backlog_external_id is not UNSET_BINDING
    requested_external_id = (
        _normalize_backlog_external_id(backlog_external_id)
        if binding_given else ''
    )
    note = _normalize_comment(comment)

    with transaction.atomic():
        estimate = (
            TaskEstimate.objects.select_for_update()
            .filter(project=project, task=task)
            .first()
        )
        old_value = None if estimate is None else estimate.norm_hours
        old_external_id = '' if estimate is None else estimate.backlog_external_id
        old_gip = None if estimate is None else estimate.gip_norm_hours
        # «Не передан» — берём текущую привязку строки; «передан пустой» —
        # явное открепление (B-1).
        external_id = requested_external_id if binding_given else old_external_id
        gip_value = _gip_norm_hours(project, external_id)

        value_changed = estimate is None or old_value != value
        binding_changed = (
            estimate is not None and binding_given
            and external_id != old_external_id
        )
        gip_changed = estimate is not None and old_gip != gip_value

        if estimate is not None and not (
            value_changed or binding_changed or gip_changed
        ):
            # Идемпотентный повтор: ничего не изменилось, автора и истории
            # не трогаем — иначе журнал перестал бы отражать факты.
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
            # Прежнее значение — только при фактической правке числа: смена
            # привязки не должна показывать «было 8» без правки значения.
            if value_changed:
                estimate.previous_norm_hours = old_value
                # Новая локальная правка — новое положение дел: прежнее
                # решение по расхождению с ГИП к этому числу не относится.
                _clear_gip_decision(estimate)
            estimate.gip_norm_hours = gip_value
            estimate.backlog_external_id = external_id
            estimate.source = source
            estimate.author = actor
            estimate.save()

        if value_changed:
            _record_change(
                estimate,
                kind=TaskEstimateChange.Kind.VALUE,
                author=actor,
                comment=note,
                norm_hours_old=old_value,
                norm_hours_new=value,
            )
        if binding_changed:
            _record_change(
                estimate,
                kind=TaskEstimateChange.Kind.BINDING,
                author=actor,
                comment=note,
                external_old=old_external_id,
                external_new=external_id,
            )
        if gip_changed:
            _record_change(
                estimate,
                kind=TaskEstimateChange.Kind.GIP_SNAPSHOT,
                author=actor,
                comment=note,
                gip_old=old_gip,
                gip_new=gip_value,
            )

    logger.info(
        'Оценка задания %s проекта %s: %s → %s н/ч (автор %s, привязка %r)',
        task.pk, project.pk, old_value, value,
        getattr(actor, 'pk', None), external_id,
    )
    return estimate


def _load_estimate_for_update(project: Project, task: DesignTask) -> TaskEstimate:
    """Текущая оценка задания под блокировкой или внятный отказ."""
    if task is None:
        raise EstimateInputInvalid('задание: не указано')
    if task.project_id != project.pk:
        raise EstimateInputInvalid('задание: относится к другому проекту')
    estimate = (
        TaskEstimate.objects.select_for_update()
        .filter(project=project, task=task)
        .first()
    )
    if estimate is None:
        raise EstimateInputInvalid('оценка: у задания ещё нет оценки')
    return estimate


GIP_DECISION_FIELDS = [
    'gip_decision', 'gip_decision_gip_value', 'gip_decision_by',
    'gip_decision_at', 'gip_decision_comment',
]


def _clear_gip_decision(estimate: TaskEstimate) -> list:
    """Снять пометку решения: она относилась к прежнему снимку/значению."""
    estimate.gip_decision = TaskEstimate.GipDecision.NONE
    estimate.gip_decision_gip_value = None
    estimate.gip_decision_by = None
    estimate.gip_decision_at = None
    estimate.gip_decision_comment = ''
    return GIP_DECISION_FIELDS


def accept_gip_estimate(
    *, actor: User | None, project: Project, task: DesignTask, comment='',
) -> TaskEstimate:
    """**Принять значение ГИП** вместо локальной оценки (ручное действие).

    Замена с записью в append-only историю (``kind='gip_accepted'``): кто,
    когда, что было и что стало, почему (комментарий). Автоматики нет —
    снимок ГИП сам локальное значение не перетирает (решение владельца
    23.12.2026); здесь его применяет человек.

    Права — те же, что на правку оценки (ГИП проекта или администратор).
    Повторное принятие того же значения идемпотентно: ни изменений, ни
    записей истории не появляется.
    """
    _ensure_can_manage(actor, project)
    note = _normalize_comment(comment)

    with transaction.atomic():
        estimate = _load_estimate_for_update(project, task)
        if estimate.gip_norm_hours is None:
            raise EstimateInputInvalid(
                'снимок оценки ГИП: у оценки нет значения ГИП — принимать нечего'
            )
        gip_value = estimate.gip_norm_hours
        old_value = estimate.norm_hours
        already = (
            old_value == gip_value
            and estimate.gip_decision == TaskEstimate.GipDecision.ACCEPTED_GIP
        )
        if already:
            return estimate

        estimate.previous_norm_hours = old_value
        estimate.norm_hours = gip_value
        estimate.source = TaskEstimate.Source.GIP
        estimate.author = actor
        estimate.gip_decision = TaskEstimate.GipDecision.ACCEPTED_GIP
        estimate.gip_decision_gip_value = gip_value
        estimate.gip_decision_by = actor
        estimate.gip_decision_at = timezone.now()
        estimate.gip_decision_comment = note
        estimate.save()

        _record_change(
            estimate,
            kind=TaskEstimateChange.Kind.GIP_ACCEPTED,
            author=actor,
            comment=note,
            norm_hours_old=old_value,
            norm_hours_new=gip_value,
            gip_old=gip_value,
            gip_new=gip_value,
        )

    logger.info(
        'Оценка задания %s проекта %s: принято значение ГИП %s (было %s), автор %s',
        task.pk, project.pk, gip_value, old_value, getattr(actor, 'pk', None),
    )
    return estimate


def keep_local_estimate(
    *, actor: User | None, project: Project, task: DesignTask, comment='',
) -> TaskEstimate:
    """**Оставить локальное значение**, отклонив снимок ГИП (ручное действие).

    Значения не меняются — фиксируется само решение: пометка на строке
    оценки плюс запись ``kind='gip_rejected'`` в append-only историю (кто,
    когда, какое локальное значение оставлено, какой снимок ГИП отклонён,
    почему). После этого расхождение считается разрешённым и не показывается
    как неразрешённое; новый снимок К1 или новая правка значения пометку
    снимают — тогда расхождение открывается заново.

    Повторное отклонение того же снимка идемпотентно.
    """
    _ensure_can_manage(actor, project)
    note = _normalize_comment(comment)

    with transaction.atomic():
        estimate = _load_estimate_for_update(project, task)
        if estimate.gip_norm_hours is None:
            raise EstimateInputInvalid(
                'расхождение: снимка оценки ГИП нет — отклонять нечего'
            )
        if estimate.norm_hours == estimate.gip_norm_hours:
            raise EstimateInputInvalid(
                'расхождение: локальная оценка уже совпадает со снимком ГИП'
            )
        gip_value = estimate.gip_norm_hours
        if (
            estimate.gip_decision == TaskEstimate.GipDecision.KEPT_LOCAL
            and estimate.gip_decision_gip_value == gip_value
        ):
            return estimate

        estimate.gip_decision = TaskEstimate.GipDecision.KEPT_LOCAL
        estimate.gip_decision_gip_value = gip_value
        estimate.gip_decision_by = actor
        estimate.gip_decision_at = timezone.now()
        estimate.gip_decision_comment = note
        estimate.save()

        _record_change(
            estimate,
            kind=TaskEstimateChange.Kind.GIP_REJECTED,
            author=actor,
            comment=note,
            norm_hours_old=estimate.norm_hours,
            norm_hours_new=estimate.norm_hours,
            gip_old=gip_value,
            gip_new=gip_value,
        )

    logger.info(
        'Оценка задания %s проекта %s: оставлено локальное %s, снимок ГИП %s '
        'отклонён вручную, автор %s',
        task.pk, project.pk, estimate.norm_hours, gip_value,
        getattr(actor, 'pk', None),
    )
    return estimate


def _is_open_discrepancy(row) -> bool:
    """То же правило, что ``TaskEstimate.has_open_discrepancy``, но по словарю."""
    if row['gip_norm_hours'] is None or row['norm_hours'] == row['gip_norm_hours']:
        return False
    return row['gip_decision'] != TaskEstimate.GipDecision.KEPT_LOCAL


def discrepancy_counts(project: Project) -> dict:
    """Счётчики расхождений с ГИП по проекту: всего / неразрешённых.

    «Расхождение» — снимок ГИП не равен локальной оценке; «неразрешённое» —
    по нему ещё не принято решение человека. Счётчики нужны интерфейсу,
    чтобы пометка была видимой, а не «где-то в истории».
    """
    rows = list(
        TaskEstimate.objects.filter(
            project=project, gip_norm_hours__isnull=False,
        )
        .exclude(norm_hours=F('gip_norm_hours'))
        .values('norm_hours', 'gip_norm_hours', 'gip_decision')
    )
    return {
        'discrepancies_total': len(rows),
        'discrepancies_open': sum(1 for row in rows if _is_open_discrepancy(row)),
    }


def discrepancy_counts_by_cycle(project: Project) -> dict:
    """То же по циклам: ``{wave_id: {'total': n, 'open': m}}``."""
    rows = (
        TaskEstimate.objects.filter(
            project=project,
            gip_norm_hours__isnull=False,
            task__wave__isnull=False,
        )
        .exclude(norm_hours=F('gip_norm_hours'))
        .values('norm_hours', 'gip_norm_hours', 'gip_decision', 'task__wave_id')
    )
    result = {}
    for row in rows:
        bucket = result.setdefault(
            row['task__wave_id'], {'total': 0, 'open': 0},
        )
        bucket['total'] += 1
        if _is_open_discrepancy(row):
            bucket['open'] += 1
    return result


def sync_gip_snapshots(project: Project, external_ids, *, actor: User | None = None) -> int:

    """Обновить снимок оценки ГИП у оценок, привязанных к принятым элементам.

    Хук переприёма К1 (I-4): когда ГИП присылает элемент с новой
    ``estimate_norm_hours``, СОД обновляет ``gip_norm_hours`` у оценок с этим
    ``backlog_external_id`` и пишет строку истории ``kind='gip_snapshot'``.
    Локальное значение (``norm_hours``), автор правки и прежнее значение
    **не трогаются** — локальная корректировка остаётся и видна как
    расхождение с новым снимком ГИП. ``source`` пересчитывается по тому же
    правилу, что и в :func:`set_estimate` (значение равно снимку ГИП —
    ``gip``, иначе ``local``), иначе метка «локально» врёт в обе стороны.

    Возвращает число обновлённых оценок. Вызывается из приёма К1
    (:func:`storage.domain.services.spine_backlog.apply_backlog`).
    """
    ids = [external_id for external_id in external_ids if external_id]
    if not ids:
        return 0
    from storage.domain.spine_models import SpineBacklogItem

    items = {
        row.external_id: row.estimate_norm_hours.quantize(NORM_HOURS_QUANTUM)
        for row in SpineBacklogItem.objects.filter(
            project=project, external_id__in=ids,
        ).only('external_id', 'estimate_norm_hours')
    }
    if not items:
        return 0

    changed = 0
    with transaction.atomic():
        rows = list(
            TaskEstimate.objects.select_for_update().filter(
                project=project, backlog_external_id__in=list(items),
            )
        )
        for estimate in rows:
            new_gip = items[estimate.backlog_external_id]
            if estimate.gip_norm_hours == new_gip:
                continue
            old_gip = estimate.gip_norm_hours
            estimate.gip_norm_hours = new_gip
            estimate.source = (
                TaskEstimate.Source.GIP
                if new_gip == estimate.norm_hours
                else TaskEstimate.Source.LOCAL
            )
            # Новый снимок ГИП — новое расхождение: прежнее решение человека
            # относилось к другому числу и по нему не действует. Локальное
            # значение при этом не меняется (приём К1 его не перетирает).
            update_fields = ['gip_norm_hours', 'source', 'updated_at']
            if estimate.gip_decision != TaskEstimate.GipDecision.NONE:
                update_fields.extend(_clear_gip_decision(estimate))
            estimate.save(update_fields=update_fields)
            _record_change(
                estimate,
                kind=TaskEstimateChange.Kind.GIP_SNAPSHOT,
                author=actor,
                actor_kind=TaskEstimateChange.ActorKind.SYSTEM_K1,
                comment='Приём К1: оценка ГИП обновлена',
                gip_old=old_gip,
                gip_new=new_gip,
            )
            changed += 1
    if changed:
        logger.info(
            'Приём К1: обновлён снимок оценки ГИП у %s оценок проекта %s',
            changed, project.pk,
        )
    return changed


def backlog_choices(project: Project) -> list:
    """Элементы принятого состава работ ГИП для выбора привязки (I-5).

    Один запрос на страницу: список ``SpineBacklogItem`` проекта по порядку в
    составе. Пустой ``external_id`` у оценки означает «без привязки», поэтому
    отдельный пункт «не привязано» добавляет шаблон, а не сервис.
    """
    from storage.domain.spine_models import SpineBacklogItem

    return [
        {
            'external_id': item.external_id,
            'formulation': item.formulation,
            'gip_norm_hours': item.estimate_norm_hours,
        }
        for item in SpineBacklogItem.objects.filter(project=project)
        .only('external_id', 'formulation', 'estimate_norm_hours')
        .order_by('order_index', 'id')
    ]


def _cycle_totals(project: Project, queryset) -> list:
    """Собрать строки сумм по циклам из подготовленного queryset оценок."""
    from waves.domain.models import Wave

    rows = (
        queryset.values('task__wave_id')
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


def norm_hours_totals_by_cycle_all(project: Project) -> list:
    """**Сырая** сумма оценок по циклам проекта — все оценки, без статусов.

    Прежнее имя ``norm_hours_totals_by_cycle`` читалось как «сумма для
    скорости цикла (К4)» и вводило в заблуждение: скорость цикла считается
    по нормо-часам **принятых** комплектов, а здесь попадают все оценки
    цикла, включая ещё не предъявленные работы (I-6). Это **не** вход в
    скорость К4: скорость с шага 2 считает
    :func:`storage.domain.services.cycle_speed.cycle_speed` по статусу
    комплекта; :func:`norm_hours_totals_by_cycle_accepted` — отдельный
    исторический агрегат по закрытым циклам.
    """
    return _cycle_totals(
        project,
        TaskEstimate.objects.filter(project=project, task__wave__isnull=False),
    )


def norm_hours_totals_by_cycle_accepted(project: Project) -> list:
    """Сумма оценок по циклам в статусе «завершён» — **исторический** агрегат.

    Фильтр — оценки заданий циклов в статусе ``Wave.Status.CLOSED``. Это
    определение «принято» **по циклу**, а не по комплекту: закрытый цикл ≠
    принятый комплект.

    С шага 2 Ф2.1 (К4) в скорость цикла эта функция **не входит**: скорость
    считает :func:`storage.domain.services.cycle_speed.cycle_speed` по статусу
    **комплекта** (``accepted`` / ``accepted_with_remarks``) и отдаёт поле
    ``norm_hours_cycles_with_acceptance``. Два разных понятия названы разными
    именами, чтобы «одно имя» не означало два разных числа; имя
    ``..._by_cycle_accepted`` здесь читается буквально — «по циклам, у которых
    статус = принят/закрыт».

    Точнее «принятость» на уровне задания невыразима: связи ``DesignTask`` ↔
    ``Increment`` в СОД нет, ``DesignTask`` привязан к циклу (``wave``).
    """
    from waves.domain.models import Wave

    return _cycle_totals(
        project,
        TaskEstimate.objects.filter(
            project=project,
            task__wave__isnull=False,
            task__wave__status=Wave.Status.CLOSED,
        ),
    )
