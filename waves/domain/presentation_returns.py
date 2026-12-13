"""Возврат замечаний предъявления в состав работ следующего цикла (R8-часть 2).

Источник: ``docs/MASTER_SPEC_4.0.md`` §Ф2.1 — «R8-часть 2 — возврат замечаний
предъявления в состав работ следующего цикла (журнал возврата)»;
``docs/ТЗ_4.0.md`` R8 — «Модель Issue не меняется».

Публичный API:

* ``next_cycle(wave)`` — предложение следующего цикла (номер больше, тот же
  проект); отдельного понятия «следующий цикл» в СОД не было, единственный
  существующий порядок — ``Wave.number`` внутри проекта (``create_wave``:
  ``max + 1``, ``Meta.ordering = ['number']``);
* ``return_grounds(record)`` — исходы протокола, дающие возврат;
* ``returnable_issues(record)`` — замечания протокола (``Issue.presentation``);
* ``return_remarks(...)`` — **единственный** писатель журнала возврата;
* чтение — ``remark_returns(project)``, ``returns_for_record(record)``,
  ``returned_issue_ids(record)`` (пометка «возвращено» без правки ``Issue``).

Почему это отдельное действие, а не побочный эффект ``record_outcome``.
Возврат требует решения человека: **какие** замечания возвращать и **в какой**
цикл. Автоматический возврат всех замечаний протокола при записи исхода
отправлял бы в работу то, что ГИП считает несущественным, и делал бы это без
спроса. Поэтому сервис вызывается явным действием, а по умолчанию только
**предлагает** цикл.

Почему замечание остаётся замечанием. ТЗ запрещает менять модель ``Issue``,
а состав работ в СОД — приёмная сторона К1 (``SpineBacklogItem``): элементы
создаёт ГИП, владелец ``external_id`` — ГИП (контракт §7.2). Поэтому возврат —
факт журнала, а не новый элемент состава работ и не новое поле замечания.
"""

import logging

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction

from issues.models import Issue
from storage.domain.models import Project, User

from waves.domain.increments import (
    MANAGE_INCREMENTS_ERROR,
    can_manage_increments,
)
from waves.domain.models import Wave
from waves.domain.presentation_models import (
    PresentationOutcome,
    PresentationRecord,
)
from waves.domain.presentation_return_models import (
    RETURN_BASIS_VALUES,
    PresentationRemarkReturn,
    RemarkReturnWriteError,
    write_remark_return,
)

logger = logging.getLogger(__name__)

#: Исход протокола → основание возврата. ``accepted`` возврата не даёт:
#: комплект принят без замечаний, возвращать в следующий цикл нечего.
#: Набор берётся из модели (``RETURN_BASIS_VALUES``), чтобы список допустимых
#: оснований был один и у писателя, и у ``choices`` поля.
RETURN_BASIS_BY_OUTCOME = {
    PresentationOutcome.Outcome(value): PresentationOutcome.Outcome(value)
    for value in RETURN_BASIS_VALUES
}

#: Сила основания при смешанном протоколе: отклонение старше «принят с
#: замечаниями». Правило исполнителя (в спеке его нет) — названо в записке
#: ``_analysis/sod_r8_remarks.md`` §1.1.
BASIS_STRENGTH = (
    PresentationOutcome.Outcome.REJECTED,
    PresentationOutcome.Outcome.ACCEPTED_WITH_REMARKS,
)

NO_GROUNDS_ERROR = (
    'Возврат замечаний возможен только после исхода «Отклонён» или '
    '«Принят с замечаниями»'
)
NO_ISSUES_ERROR = 'У протокола нет замечаний для возврата'
NO_SELECTION_ERROR = (
    'Выберите хотя бы одно замечание для возврата: возврат «всех замечаний '
    'протокола» по умолчанию не выполняется'
)
UNKNOWN_ISSUE_ERROR = 'Замечание не относится к этому протоколу'
NO_NEXT_CYCLE_ERROR = (
    'Следующего цикла у протокола нет: укажите цикл возврата вручную'
)
SELF_CYCLE_ERROR = 'Возврат в цикл протокола не оформляется: нужен следующий цикл'
BACKWARD_CYCLE_ERROR = (
    'Цикл возврата должен быть позже цикла протокола (номер больше)'
)
FOREIGN_CYCLE_ERROR = 'Цикл возврата относится к другому проекту'
CLOSED_CYCLE_ERROR = (
    'Цикл закрыт: возврат замечаний в закрытый цикл не оформляется'
)
COMMENT_MAX_LENGTH = 255

#: Статусы цикла, в которые возврат осмыслен. ``closed`` (и любой иной статус
#: вне набора) не предлагается и не принимается: возврат в закрытый цикл —
#: отправка работы туда, где её не ждут (аудит R8-части 2, I-2).
RETURN_CYCLE_STATUSES = (
    Wave.Status.PLANNED,
    Wave.Status.IN_PROGRESS,
    Wave.Status.REVIEW,
)


# =====================================================================
# Чтение
# =====================================================================


def next_cycle(wave: Wave):
    """Следующий цикл проекта: минимальный номер больше номера ``wave``.

    Рассматриваются только циклы в статусах ``RETURN_CYCLE_STATUSES``: закрытый
    цикл — не «следующий», возвращать в него нечего, поэтому он не предлагается
    (аудит R8-части 2, I-2 — проба показала, что предложение закрытого цикла
    проходило в возврат и предвыбиралось в форме).
    """
    if wave is None or wave.pk is None:
        return None
    return (
        Wave.objects.filter(
            project_id=wave.project_id,
            number__gt=wave.number,
            status__in=RETURN_CYCLE_STATUSES,
        )
        .order_by('number')
        .first()
    )


def return_grounds(record: PresentationRecord) -> dict:
    """Исходы протокола, дающие возврат: ``{increment_id: outcome}``."""
    return {
        outcome.increment_id: outcome.outcome
        for outcome in record.outcomes.filter(
            outcome__in=list(RETURN_BASIS_BY_OUTCOME),
        )
    }


def return_basis(record: PresentationRecord):
    """Основание возврата по протоколу или ``None``, если возврата нет.

    При смешанном протоколе побеждает самый строгий исход (``rejected``):
    если хотя бы один комплект отклонён, протокол в целом не принят.
    """
    grounds = set(return_grounds(record).values())
    for basis in BASIS_STRENGTH:
        if basis in grounds:
            return basis
    return None


def returnable_issues(record: PresentationRecord):
    """Замечания протокола — источник возврата (``Issue.presentation``)."""
    return (
        Issue.objects.filter(presentation=record)
        .select_related('document', 'version', 'author')
        .order_by('document__section__order', 'document__code', 'created_at')
    )


def remark_returns(project: Project):
    """Журнал возврата проекта — свежие записи первыми."""
    return (
        PresentationRemarkReturn.objects.filter(record__project=project)
        .select_related(
            'record', 'record__wave', 'issue', 'issue__document',
            'target_wave', 'returned_by',
        )
        .order_by('-created_at', '-id')
    )


def returns_for_record(record: PresentationRecord):
    """Записи журнала по протоколу (для карточки протокола)."""
    return (
        PresentationRemarkReturn.objects.filter(record=record)
        .select_related('issue', 'issue__document', 'target_wave',
                        'returned_by')
        .order_by('-created_at', '-id')
    )


def returned_issue_ids(record: PresentationRecord) -> set:
    """Идентификаторы замечаний, уже возвращённых по протоколу — пометка «возвращено»."""
    return set(
        PresentationRemarkReturn.objects.filter(record=record)
        .values_list('issue_id', flat=True)
    )


# =====================================================================
# Запись
# =====================================================================


def _resolve_target_wave(record: PresentationRecord, target_wave):
    """Целевой цикл возврата: по умолчанию следующий, иначе — проверка входа.

    Номер цикла протокола перечитывается из БД: у переданного объекта
    ``record.wave`` значение может быть устаревшим (кэш FK), а сравнение
    «позже/раньше» решается именно номером.
    """
    source = record.wave
    source_number = (
        Wave.objects.filter(pk=source.pk)
        .values_list('number', flat=True)
        .first()
    )
    if source_number is None:
        raise ValueError('Цикл протокола не найден')
    if target_wave is None:
        target = (
            Wave.objects.filter(
                project_id=source.project_id,
                number__gt=source_number,
                status__in=RETURN_CYCLE_STATUSES,
            )
            .order_by('number')
            .first()
        )
        if target is None:
            raise ValueError(NO_NEXT_CYCLE_ERROR)
        return target
    if target_wave.pk is None:
        raise ValueError('Цикл возврата не найден')
    if target_wave.project_id != source.project_id:
        raise ValueError(FOREIGN_CYCLE_ERROR)
    if target_wave.pk == source.pk:
        raise ValueError(SELF_CYCLE_ERROR)
    target_row = (
        Wave.objects.filter(pk=target_wave.pk)
        .values_list('number', 'status')
        .first()
    )
    if target_row is None:
        raise ValueError('Цикл возврата не найден')
    target_number, target_status = target_row
    if target_number <= source_number:
        raise ValueError(BACKWARD_CYCLE_ERROR)
    # Статус читается из БД: у переданного объекта он может быть устаревшим, а
    # «возврат в закрытый цикл» — именно то, что запрещено (аудит R8-части 2, I-2).
    if target_status not in RETURN_CYCLE_STATUSES:
        raise ValueError(CLOSED_CYCLE_ERROR)
    return target_wave


def _resolve_issues(
    record: PresentationRecord, issue_ids, all_issues: bool = False,
) -> list:
    """Отобрать замечания протокола; пустой отбор — отказ, а не «все подряд».

    Отсутствие выбора (``issue_ids is None``) — **не** «все замечания протокола»,
    а отказ: массовый возврат выполняется только явным флагом ``all_issues``.
    Проверка стоит в сервисе, а не только во вьюхах: иначе любая новая форма или
    API-вызов без ``issue_ids`` тихо возвращала бы весь протокол (аудит
    R8-части 2, I-1 — проба: POST без единой галочки вернул 2 строки).
    """
    available = list(returnable_issues(record))
    if not available:
        raise ValueError(NO_ISSUES_ERROR)
    if issue_ids is None:
        if not all_issues:
            raise ValueError(NO_SELECTION_ERROR)
        return available
    wanted = []
    for raw in issue_ids:
        try:
            value = int(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError('Некорректное замечание в возврате') from exc
        if value not in wanted:
            wanted.append(value)
    if not wanted:
        raise ValueError(NO_SELECTION_ERROR)
    by_pk = {issue.pk: issue for issue in available}
    missing = [pk for pk in wanted if pk not in by_pk]
    if missing:
        raise ValueError(UNKNOWN_ISSUE_ERROR)
    return [by_pk[pk] for pk in wanted]


def return_remarks(
    user: User,
    record: PresentationRecord,
    target_wave=None,
    issue_ids=None,
    comment: str = '',
    all_issues: bool = False,
) -> list:
    """Вернуть замечания протокола в состав работ следующего цикла.

    Инварианты: ГИП проекта или администратор (как у предъявления); у протокола
    есть исход, дающий возврат (``rejected`` / ``accepted_with_remarks``);
    замечания выбраны явно (``issue_ids``) либо их возврат запрошен осознанно
    флагом ``all_issues``; целевой цикл — того же проекта, позже цикла
    протокола и не закрыт.

    Идемпотентность: возврат по тройке «протокол — замечание — цикл»
    уникален, поэтому повторный вызов **не дублирует** уже возвращённые
    замечания, а возвращает существующие записи вместе с новыми.
    """
    if record is None or record.pk is None:
        raise ValueError('Протокол предъявления не найден')
    if user is None:
        raise PermissionDenied(MANAGE_INCREMENTS_ERROR)
    project = record.project
    if not can_manage_increments(user, project):
        raise PermissionDenied(MANAGE_INCREMENTS_ERROR)

    basis = return_basis(record)
    if basis is None:
        raise ValueError(NO_GROUNDS_ERROR)
    issues = _resolve_issues(record, issue_ids, all_issues=all_issues)
    target = _resolve_target_wave(record, target_wave)
    text = (comment or '').strip()
    if len(text) > COMMENT_MAX_LENGTH:
        raise ValueError(
            f'Комментарий не должен превышать {COMMENT_MAX_LENGTH} символов',
        )

    written = []
    with transaction.atomic():
        for issue in issues:
            existing = PresentationRemarkReturn.objects.filter(
                record=record, issue=issue, target_wave=target,
            ).first()
            if existing is not None:
                # Повтор не дублирует: возвращаем уже существующую запись.
                written.append(existing)
                continue
            try:
                with transaction.atomic():
                    written.append(
                        write_remark_return(
                            record, issue, target, basis, user, text,
                        ),
                    )
            except IntegrityError as exc:
                # Гонка двух возвратов одной тройки: ограничение
                # ``uniq_remark_return_once`` (или триггер БД) не даёт второй
                # строки, наружу уходит доменный отказ, а не 500.
                raise ValueError(
                    'Замечание уже возвращено в этот цикл по этому протоколу',
                ) from exc

    logger.info(
        'return_remarks: user=%s record=%s target_wave=%s basis=%s issues=%s',
        user.pk, record.pk, target.pk, basis, len(written),
    )
    return written


__all__ = [
    'BASIS_STRENGTH',
    'CLOSED_CYCLE_ERROR',
    'NO_SELECTION_ERROR',
    'RETURN_BASIS_BY_OUTCOME',
    'RETURN_CYCLE_STATUSES',
    'RemarkReturnWriteError',
    'next_cycle',
    'remark_returns',
    'return_basis',
    'return_grounds',
    'return_remarks',
    'returnable_issues',
    'returned_issue_ids',
    'returns_for_record',
]
