"""Предъявление и исходы протокола (пакет Ф0.3, спека 4.0 §2.2, §7).

Публичный API пакета:

- ``present_increments`` — единственный путь перехода комплектов
  ``ready → presented``: протокол, статусы, ``Increment.presentation_record`` и
  журнал статусов в одной транзакции;
- ``record_outcome`` — **единственный** путь создать исход предъявления (как
  ``upload_document`` для версий документа): проверяет статус комплекта,
  пишет ``PresentationOutcome``, переводит комплект в
  ``accepted``/``accepted_with_remarks``/``rejected`` и журналирует переход;
- ``assign_issue_to_presentation`` — отнести замечание к протоколу (связь
  ``Issue`` ↔ протокол, через неё — с циклом и этапом выпуска);
- чтение — ``presentation_outcomes``, ``presentation_issues``,
  ``stage_presentation_records`` (последняя — готовый фильтр этапа для К5).

Почему исход не пишется напрямую. Аудит К5-A1 показал дефект стража: закрытая
``save()`` не мешала ни ``QuerySet.update()``, ни ``objects.create()`` мимо
сервиса. Здесь запрет стоит на трёх уровнях: ``save()`` требует
``allow_service_write=True``, QuerySet отклоняет ``update``/``delete``/
``bulk_create``, а триггер БД (миграция ``waves.0007``) требует транзакционную
настройку ``sod.presentation_outcome_writer``, которую выставляет только
:func:`record_outcome` и снимает сразу после записи.

Перечень исходов — не выдуман: ``accepted`` / ``accepted_with_remarks`` /
``rejected`` (спека §7, строка ``PresentationOutcome``; то же множество минус
``presented`` в статусной машине комплекта, §2.2).
"""

import logging
from contextlib import contextmanager

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction

from storage.domain.models import Project, User
from issues.models import Issue

from waves.domain.increments import (
    MANAGE_INCREMENTS_ERROR,
    can_manage_increments,
)
from waves.domain.k3_sets import stage_wave_ids
from waves.domain.models import Increment, IncrementStatusLog, Wave
from waves.domain.presentation_models import (
    PresentationOutcome,
    PresentationRecord,
    service_write_permission,
)

logger = logging.getLogger(__name__)

#: Транзакционная настройка, без которой триггер БД не пускает ``INSERT``
#: исхода (миграция ``waves.0007``). Выставляется только сервисом.
OUTCOME_WRITER_SETTING = 'sod.presentation_outcome_writer'

#: Исход → статус комплекта: отображение один-к-одному (спека §2.2).
INCREMENT_STATUS_BY_OUTCOME = {
    PresentationOutcome.Outcome.ACCEPTED: Increment.Status.ACCEPTED,
    PresentationOutcome.Outcome.ACCEPTED_WITH_REMARKS: (
        Increment.Status.ACCEPTED_WITH_REMARKS
    ),
    PresentationOutcome.Outcome.REJECTED: Increment.Status.REJECTED,
}

PRESENTED_ONLY_ERROR = 'Комплект «{name}» не в статусе «Предъявлен»'
NOT_READY_ERROR = 'Комплект «{name}» не в статусе «Готов»'
UNKNOWN_OUTCOME_ERROR = 'Неизвестный исход предъявления: {outcome}'
OUTCOME_ONCE_ERROR = (
    'Исход по комплекту «{name}» в этом протоколе уже записан: смена решения '
    'оформляется новым протоколом'
)
EMPTY_PARTICIPANTS_ERROR = 'Протокол без участников не оформляется'
EMPTY_INCREMENTS_ERROR = 'Укажите хотя бы один предъявляемый комплект'
FOREIGN_INCREMENT_ERROR = 'Комплект не принадлежит циклу протокола'
RECORD_INCREMENT_MISMATCH_ERROR = (
    'Комплект не входит в предъявление этого протокола'
)
ISSUE_PROJECT_MISMATCH_ERROR = (
    'Замечание и протокол должны относиться к одному проекту'
)

PARTICIPANTS_MAX_LENGTH = 2000


@contextmanager
def _outcome_writer():
    """Разрешить ``INSERT`` исхода на время записи и сразу снять разрешение.

    Тонкая обёртка над общим механизмом разрешений (``presentation_models``):
    настройка транзакционная (``is_local=true``), поэтому её не видит ни одно
    другое соединение, а снятие в ``finally`` не даёт остаться разрешению до
    конца транзакции: иначе тест (или код) в той же транзакции мог бы записать
    исход мимо сервиса, и запрет был бы фиктивным.

    Снятие не подменяет исходную ошибку: на прерванной транзакции оно
    пропускается (см. ``presentation_models.reset_permission``) — иначе отказ
    ``INSERT`` превращался бы в ``TransactionManagementError`` и обработка
    конфликта ниже становилась бы недостижимой (правка по аудиту Ф0.3, M-3).
    """
    with service_write_permission(OUTCOME_WRITER_SETTING):
        yield


# =====================================================================
# Права
# =====================================================================


def _ensure_can_present(user: User, project: Project) -> None:
    """Предъявление оформляет ГИП проекта или администратор (спека §4)."""
    if not can_manage_increments(user, project):
        raise PermissionDenied(MANAGE_INCREMENTS_ERROR)


def _clean_text(value, limit, empty_error) -> str:
    text = (value or '').strip()
    if not text:
        raise ValueError(empty_error)
    if len(text) > limit:
        raise ValueError(f'Значение не должно превышать {limit} символов')
    return text


# =====================================================================
# Чтение
# =====================================================================


def presentation_outcomes(record: PresentationRecord):
    """Исходы протокола с комплектами — без N+1 для карточки."""
    return (
        record.outcomes
        .select_related('increment', 'created_by')
        .order_by('increment__number')
    )


def presentation_issues(record: PresentationRecord):
    """Замечания, отнесённые к протоколу (``Issue.presentation``)."""
    return (
        Issue.objects.filter(presentation=record)
        .select_related('document', 'document__section', 'version', 'author',
                        'assignee')
        .order_by('document__section__order', 'document__code', 'created_at')
    )


def stage_presentation_records(project: Project, release_stage_external_id: str):
    """Протоколы этапа выпуска — фильтр К5 (§5.3, как у К3).

    Этап у протокола не хранится: отнесение живёт на цикле
    (``Wave.release_stage_external_id``), поэтому фильтр идёт тем же запросом
    ``stage_wave_ids``, что К3 — второго правила отнесения не появляется.
    """
    wave_ids = stage_wave_ids(project, release_stage_external_id)
    if not wave_ids:
        return PresentationRecord.objects.none()
    return (
        PresentationRecord.objects.filter(project=project, wave_id__in=wave_ids)
        .select_related('wave', 'created_by')
        .order_by('number')
    )


# =====================================================================
# Предъявление
# =====================================================================


def _load_increments(project: Project, wave: Wave, increment_ids) -> list:
    """Комплекты предъявления: того же проекта и цикла, без дублей и повторов."""
    ids = []
    for raw in increment_ids or ():
        try:
            value = int(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError('Некорректный комплект в предъявлении') from exc
        if value not in ids:
            ids.append(value)
    if not ids:
        raise ValueError(EMPTY_INCREMENTS_ERROR)

    found = list(
        Increment.objects.filter(pk__in=ids, project=project).select_related(
            'wave',
        )
    )
    if len(found) != len(ids):
        raise ValueError(FOREIGN_INCREMENT_ERROR)
    by_pk = {increment.pk: increment for increment in found}
    ordered = [by_pk[pk] for pk in ids]
    for increment in ordered:
        if increment.wave_id != wave.pk:
            raise ValueError(FOREIGN_INCREMENT_ERROR)
        if increment.status != Increment.Status.READY:
            raise ValueError(NOT_READY_ERROR.format(name=increment.name))
    return ordered


def present_increments(
    user: User,
    wave: Wave,
    increment_ids,
    date,
    participants: str,
) -> PresentationRecord:
    """Оформить предъявление комплектов цикла (спека §2.2, §7).

    Инварианты: ГИП проекта или администратор; комплекты — того же проекта и
    цикла; каждый комплект в статусе «Готов» (иначе
    ``ValueError('Комплект «X» не в статусе «Готов»')``); участники и дата
    обязательны.

    Одна транзакция: протокол (с номером и ``external_id``, зарегистрированным в
    реестре §7.2) → статусы ``presented`` → ``Increment.presentation_record`` →
    записи журнала статусов. Частичного предъявления не бывает: отказ любого
    шага откатывает всё.
    """
    if wave is None:
        raise ValueError('Укажите цикл предъявления')
    project = wave.project
    _ensure_can_present(user, project)
    if date is None:
        raise ValueError('Укажите дату предъявления')
    participants_text = _clean_text(
        participants, PARTICIPANTS_MAX_LENGTH, EMPTY_PARTICIPANTS_ERROR,
    )
    increments = _load_increments(project, wave, increment_ids)

    with transaction.atomic():
        record = PresentationRecord(
            project=project,
            wave=wave,
            date=date,
            participants=participants_text,
            created_by=user,
        )
        record.save()
        for increment in increments:
            locked = (
                Increment.objects.select_for_update()
                .filter(pk=increment.pk)
                .first()
            )
            if locked is None:
                raise ValueError(FOREIGN_INCREMENT_ERROR)
            if locked.status != Increment.Status.READY:
                raise ValueError(NOT_READY_ERROR.format(name=locked.name))
            old_status = locked.status
            locked.status = Increment.Status.PRESENTED
            locked.presentation_record = record
            locked.save(
                update_fields=['status', 'presentation_record', 'updated_at'],
                allow_status_change=True,
            )
            IncrementStatusLog.objects.create(
                increment=locked,
                old_status=old_status,
                new_status=locked.status,
                changed_by=user,
                comment=f'Предъявление: протокол {record.number}',
            )
            increment.status = locked.status
            increment.presentation_record = record

    logger.info(
        'present_increments: user=%s project=%s wave=%s record=%s '
        'increments=%s external_id=%s',
        user.pk, project.code, wave.pk, record.pk, len(increments),
        record.external_id,
    )
    return record


def record_outcome(
    user: User,
    record: PresentationRecord,
    increment: Increment,
    outcome: str,
    comment: str = '',
) -> PresentationOutcome:
    """Записать исход предъявления по комплекту — единственный писатель.

    Инварианты: ГИП проекта или администратор; комплект входит в протокол и
    находится в статусе «Предъявлен»; исход — из перечня спеки §7; один исход
    на комплект в протоколе.

    Побочные эффекты в той же транзакции: статус комплекта становится
    ``accepted``/``accepted_with_remarks``/``rejected`` (отображение
    один-к-одному, спека §2.2) и переход уходит в ``IncrementStatusLog``.
    """
    if record is None:
        raise ValueError('Протокол предъявления не найден')
    if increment is None:
        raise ValueError('Комплект не найден')
    project = record.project
    _ensure_can_present(user, project)
    if outcome not in INCREMENT_STATUS_BY_OUTCOME:
        raise ValueError(UNKNOWN_OUTCOME_ERROR.format(outcome=outcome))
    if increment.presentation_record_id != record.pk:
        raise ValueError(RECORD_INCREMENT_MISMATCH_ERROR)
    # Порядок проверок: «исход уже есть» важнее «не тот статус» — после записи
    # исхода комплект уже не «Предъявлен», и повторный вызов должен сказать
    # «уже записан», а не «не в статусе».
    if PresentationOutcome.objects.filter(
        record=record, increment=increment,
    ).exists():
        raise ValueError(OUTCOME_ONCE_ERROR.format(name=increment.name))
    if increment.status != Increment.Status.PRESENTED:
        raise ValueError(PRESENTED_ONLY_ERROR.format(name=increment.name))

    with transaction.atomic():
        locked = (
            Increment.objects.select_for_update().filter(pk=increment.pk).first()
        )
        if locked is None:
            raise ValueError('Комплект не найден')
        if locked.presentation_record_id != record.pk:
            raise ValueError(RECORD_INCREMENT_MISMATCH_ERROR)
        if PresentationOutcome.objects.filter(
            record=record, increment=locked,
        ).exists():
            raise ValueError(OUTCOME_ONCE_ERROR.format(name=locked.name))
        if locked.status != Increment.Status.PRESENTED:
            raise ValueError(PRESENTED_ONLY_ERROR.format(name=locked.name))

        # Вставка идёт под savepoint: откат вложенного ``atomic`` возвращает
        # транзакцию в рабочее состояние, поэтому снятие разрешения в
        # ``_outcome_writer`` выполнится на живой транзакции, а ``IntegrityError``
        # дойдёт до обработчика ниже неискажённым. Без savepoint первый же отказ
        # ``INSERT`` делал транзакцию прерванной, снятие разрешения падало, и
        # ветка ``except IntegrityError`` была недостижима (аудит Ф0.3, M-3).
        try:
            with _outcome_writer():
                with transaction.atomic():
                    result = PresentationOutcome(
                        record=record,
                        increment=locked,
                        outcome=outcome,
                        comment=(comment or '').strip(),
                        created_by=user,
                    )
                    result.save(allow_service_write=True)
        except IntegrityError as exc:
            # Гонка двух записей по одному комплекту: ограничение
            # ``uniq_presentation_outcome_once`` (или триггер БД) — вторая
            # строка не появляется, наружу уходит доменный отказ, а не 500.
            raise ValueError(
                OUTCOME_ONCE_ERROR.format(name=locked.name),
            ) from exc

        old_status = locked.status
        locked.status = INCREMENT_STATUS_BY_OUTCOME[outcome]
        locked.save(
            update_fields=['status', 'updated_at'], allow_status_change=True,
        )
        IncrementStatusLog.objects.create(
            increment=locked,
            old_status=old_status,
            new_status=locked.status,
            changed_by=user,
            comment=f'Исход протокола {record.number}: {result.get_outcome_display()}',
        )
        increment.status = locked.status

    logger.info(
        'record_outcome: user=%s record=%s increment=%s outcome=%s',
        user.pk, record.pk, increment.pk, outcome,
    )
    return result


def apply_outcomes(user: User, record: PresentationRecord, outcomes) -> list:
    """Записать исходы протокола пачкой (спека §2.2, функция ``apply_outcomes``).

    Обёртка над :func:`record_outcome`: имя и форма входа — из спеки §7
    (``outcomes`` — последовательность пар «комплект → исход»), а единственным
    писателем остаётся ``record_outcome``, чтобы правило «один исход на
    комплект в протоколе» и запрет обхода жили в одном месте.

    Одна транзакция на всю пачку: отказ любого элемента откатывает все исходы
    и все смены статусов — частичного применения исходов не бывает.

    Элемент ``outcomes`` — либо ``(increment, outcome)``, либо словарь с
    ключами ``increment``/``increment_id``, ``outcome``, ``comment``.
    """
    if record is None:
        raise ValueError('Протокол предъявления не найден')
    _ensure_can_present(user, record.project)
    items = list(outcomes or ())
    if not items:
        raise ValueError('Укажите хотя бы один исход')

    increment_ids = []
    prepared = []
    for item in items:
        if isinstance(item, dict):
            target = item.get('increment') or item.get('increment_id')
            outcome = item.get('outcome')
            comment = item.get('comment', '')
        else:
            target, outcome = item[0], item[1]
            comment = ''
        increment_id = getattr(target, 'pk', target)
        try:
            increment_id = int(increment_id)
        except (TypeError, ValueError) as exc:
            raise ValueError('Некорректный комплект в исходах') from exc
        if increment_id in increment_ids:
            raise ValueError(
                'Комплект указан в исходах дважды: один исход на комплект',
            )
        increment_ids.append(increment_id)
        prepared.append((increment_id, outcome, comment))

    increments_by_pk = {
        increment.pk: increment
        for increment in Increment.objects.filter(
            pk__in=increment_ids, project=record.project,
        )
    }
    if len(increments_by_pk) != len(increment_ids):
        raise ValueError(RECORD_INCREMENT_MISMATCH_ERROR)

    written = []
    with transaction.atomic():
        for increment_id, outcome, comment in prepared:
            written.append(
                record_outcome(
                    user, record, increments_by_pk[increment_id], outcome,
                    comment,
                ),
            )
    logger.info(
        'apply_outcomes: user=%s record=%s outcomes=%s',
        user.pk, record.pk, len(written),
    )
    return written


def assign_issue_to_presentation(
    user: User,
    issue: Issue,
    record: PresentationRecord,
) -> Issue:
    """Отнести замечание к протоколу предъявления (связь К5 с этапом).

    Замечание предъявления — замечание **протокола**, а не документа, вошедшего
    в комплект (разные предметы, дубли между этапами — разведка К5 §2, п. 4).
    Цикл и этап выпуска у замечания появляются через ``record.wave`` —
    отдельного поля этапа у ``Issue`` нет, второй правды об отнесении не
    заводится.
    """
    if issue is None or issue.pk is None:
        raise ValueError('Замечание не найдено')
    if record is None or record.pk is None:
        raise ValueError('Протокол предъявления не найден')
    if issue.document.project_id != record.project_id:
        raise ValueError(ISSUE_PROJECT_MISMATCH_ERROR)
    _ensure_can_present(user, record.project)
    if issue.presentation_id == record.pk:
        return issue
    issue.presentation = record
    issue.save(update_fields=['presentation', 'updated_at'])
    logger.info(
        'assign_issue_to_presentation: user=%s issue=%s record=%s',
        user.pk, issue.pk, record.pk,
    )
    return issue
