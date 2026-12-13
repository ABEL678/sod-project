"""Снимок К5 «исходы предъявлений» — §4, §4.2, §4.4, §4.5 контракта спайна.

**Статус: включён в маршрут с ревизии 2.7** (решение владельца «включить оба
сразу»): ``GET /api/v1/projects/{code}/presentations/`` отдаёт этот снимок как
**частичный** ``200`` с обязательным ``not_implemented[]``
(:class:`external_api.views_k5.ProjectPresentationsView`). Прежнее требование
С10 («``501`` на весь роут») редакцией 2.7 снято: пакет Ф0.3 приземлил модели
источника, и К5 наполняется фактом, а не догадкой.

**Источник (проверен по коду, не предположен):**

* ``PresentationRecord`` — протокол предъявления: ``project``, ``wave``,
  ``number``, ``external_id`` (реестр §7.2, формат-рекомендация
  ``pres:{project_code}:{number}``), ``date``, ``participants``;
* ``PresentationOutcome`` — исход по комплекту протокола
  (``accepted`` / ``accepted_with_remarks`` / ``rejected``), единственный
  писатель — ``waves.domain.presentations.record_outcome``;
* ``Issue.presentation`` — замечания **протокола** (не замечания документов
  комплекта): это другой предмет, и подстановка вторых была бы догадкой;
* отнесение к этапу — ``PresentationRecord.wave → Wave.release_stage_external_id``,
  тот же фильтр ``stage_wave_ids``, что у К3 и К4 (второго правила нет).

**Строка ``presentations[]`` — протокол, а не комплект.** У протокола
собственная идентичность (§1.2), у комплекта своя; строки с одним и тем же
``external_id`` в перечне не повторяются, а состав протокола лежит внутри
строки в ``increments[]``.

**Чего в снимке нет и почему (``not_implemented[]``, §4.3 п. 2):**

* ``backlog_item_external_ids`` — связи «работа ↔ протокол» в СОД нет;
* ``remark_severity_grading`` — градации «существенное» в данных нет: есть
  только флаг ``Issue.is_blocking``, поэтому ``severity`` отдаётся как
  ``blocking`` | ``minor`` и означает «блокирующее / неблокирующее», а не
  оценку тяжести.

**Чего снимок заведомо не делает:** не выдумывает исход. Протокол без
записанных исходов — это промежуточное состояние «на согласовании» (§4.4
п. 4), он попадает в ``summary.presentations_without_outcome``, но **не** в
``presentations[]``: строка без ``outcome`` нарушила бы схему, а придуманный
исход был бы чужой правдой о факте. Протокол без единственного комплекта не
получает ``increment_external_id``: ``null`` вместо подстановки первого.

**Комплект без ``external_id`` — честный отказ, а не ``null``.** Поле
``increments[].external_id`` объявлено §4.2 **непустым**; ``null`` в нём
приёмник отклоняет снимок целиком. Поэтому состояние «у комплекта строки нет
идентификатора ни в реестре, ни в поле» (легаси-данные, правка в админке,
импорт мимо ``Increment.save``) останавливает снимок так же, как снимок К3
(дополнение 2.6, `К3-6`): :class:`waves.domain.increment_id_gaps.
IncrementExternalIdMissing` → ``409 state_conflict`` с перечнем в
``details.increments[]``. Правило источника идентификатора — то же, что у К3
(реестр §7.2, затем денормализация ``Increment.external_id``): второй копии
этого правила нет.

**Модуль доменный** — только модели и один явный вход
:func:`build_presentations_snapshot`; ни вьюх, ни разбора query-параметров.
"""

import hashlib
import logging
from collections import Counter, defaultdict

from django.utils import timezone

from issues.models import Issue
from storage.domain.outcomes import (
    ACTIVE_ISSUE_STATUSES,
    STATUS_A,
    STATUS_ANNULLED,
    STATUS_B,
    STATUS_C,
    STATUS_IN_REVIEW,
    aggregate_status,
)
from storage.domain.services import canonical_json, iso_z
from waves.domain.increment_id_gaps import (
    IncrementExternalIdMissing,
    registry_external_ids,
    snapshot_gaps,
)
from waves.domain.models import Increment, Wave
from waves.domain.presentation_models import (
    PresentationOutcome,
    PresentationRecord,
)
from waves.domain.presentation_registry import SCHEMA_PRESENTATIONS
from waves.domain.presentation_statuses import increment_status, outcome_status
from waves.domain.presentations import stage_presentation_records
from waves.domain.release_stage_grouping import no_stage_binding

logger = logging.getLogger(__name__)

#: Имя схемы §4. Путь и имя зафиксированы контрактом: их уже вызывает ГИП
#: (`PULL_PATHS[K5]`), переименование возможно только через `-v2`.
SCHEMA_PRESENTATIONS_WIRE = SCHEMA_PRESENTATIONS

#: Статус А/В/С и промежуточные состояния на проводе (§4.4 п. 1 и п. 4).
#: Внутреннее имя СОД `in_review` отдаётся как `under_review`: приёмник ГИП
#: уже знает это значение, и заводить второе имя одного состояния запрещено.
WIRE_SET_STATUS = {
    STATUS_A: 'A',
    STATUS_B: 'B',
    STATUS_C: 'C',
    STATUS_IN_REVIEW: 'under_review',
    STATUS_ANNULLED: 'annulled',
}

#: Обратное отображение «статус → исход протокола» (§4.4 п. 2): исход строки —
#: это **наихудший записанный** исход её комплектов, приведённый к перечню,
#: который разбирает приёмник. Перечень не расширяется.
OUTCOME_BY_STATUS = {
    STATUS_A: PresentationOutcome.Outcome.ACCEPTED,
    STATUS_B: PresentationOutcome.Outcome.ACCEPTED_WITH_REMARKS,
    STATUS_C: PresentationOutcome.Outcome.REJECTED,
}

#: Тяжесть замечания на проводе: флаг «блокирующее» и «всё остальное».
#: Средней градации в СОД нет — это объявлено в `NOT_IMPLEMENTED`.
SEVERITY_BLOCKING = 'blocking'
SEVERITY_NON_BLOCKING = 'minor'

#: Объявлено предметом К5, но не отдаётся (§4.2).
NOT_IMPLEMENTED = (
    (
        'backlog_item_external_ids',
        'связи «работа ↔ протокол предъявления» в СОД нет: К1 вниз даёт '
        'состав работ, но связь работы с конкретным протоколом не хранится '
        'ни в одной модели',
    ),
    (
        'remark_severity_grading',
        'градации тяжести замечания («существенное») в СОД нет: хранится '
        'только флаг is_blocking, поэтому severity отдаётся как blocking | '
        'minor и означает «блокирующее / неблокирующее», а не оценку тяжести',
    ),
)


def _digest12(data) -> str:
    """Первые 12 символов sha256 канонического JSON — форма §7.1."""
    return hashlib.sha256(canonical_json(data).encode('utf-8')).hexdigest()[:12]


def not_implemented_rows() -> list:
    """Перечень «объявлено, но не отдаётся» — по строке на величину."""
    return [
        {'field': field, 'reason': reason}
        for field, reason in NOT_IMPLEMENTED
    ]


def wire_set_status(status: str | None) -> str | None:
    """Статус А/В/С и промежуточные состояния — в термины провода (§4.4).

    ``''`` (статуса нет: черновик, «готов», ни один документ не оценён)
    превращается в ``None``: пустая строка вместо ``null`` запрещена §4.2.
    Неизвестное значение — ``ValueError`` (fail-closed, не «молча А»).
    """
    if not status:
        return None
    try:
        return WIRE_SET_STATUS[status]
    except KeyError:
        raise ValueError(f'Неизвестный статус рассмотрения: {status}') from None


def unassigned_presentations(project) -> int:
    """Протоколы проекта, чей цикл не отнесён ни к одному этапу — §4.2.

    Считается **по проекту**, как ``unassigned_increments`` К3 и
    ``unassigned_cycles`` К4: без него исходы вне этапа не видит никто, а
    группировка делает их невидимыми молча.
    """
    unassigned_waves = (
        Wave.objects.filter(project=project).filter(no_stage_binding())
    )
    return PresentationRecord.objects.filter(
        project=project, wave__in=unassigned_waves,
    ).count()


def _outcomes_by_record(records) -> dict:
    """Исходы протоколов одним запросом (без N+1)."""
    ids = [record.pk for record in records]
    if not ids:
        return {}
    grouped = defaultdict(list)
    outcomes = (
        PresentationOutcome.objects
        .filter(record_id__in=ids)
        .select_related('increment')
        .order_by('increment__number')
    )
    for outcome in outcomes:
        grouped[outcome.record_id].append(outcome)
    return grouped


def _increments_by_record(records) -> dict:
    """Комплекты протоколов одним запросом (без N+1)."""
    ids = [record.pk for record in records]
    if not ids:
        return {}
    grouped = defaultdict(list)
    increments = (
        Increment.objects
        .filter(presentation_record_id__in=ids)
        .order_by('number')
    )
    for increment in increments:
        grouped[increment.presentation_record_id].append(increment)
    return grouped


def _remarks_by_record(records) -> dict:
    """Замечания протоколов одним запросом, в порядке раздела и кода документа."""
    ids = [record.pk for record in records]
    if not ids:
        return {}
    grouped = defaultdict(list)
    issues = (
        Issue.objects
        .filter(presentation_id__in=ids)
        .select_related('document', 'document__section')
        .order_by('document__section__order', 'document__code', 'created_at')
    )
    for issue in issues:
        grouped[issue.presentation_id].append(issue)
    return grouped


def _remark_row(issue) -> dict:
    """Строка замечания протокола (§4.2)."""
    document = issue.document
    section = getattr(document, 'section', None) if document else None
    return {
        'formulation': issue.description or '',
        'severity': SEVERITY_BLOCKING if issue.is_blocking else SEVERITY_NON_BLOCKING,
        'external_id': issue.external_id or None,
        'section_code': getattr(section, 'code', None) or None,
        'due_date': issue.due_date.isoformat() if issue.due_date else None,
        'is_open': issue.status in ACTIVE_ISSUE_STATUSES,
    }


def _increment_row(increment, outcome: PresentationOutcome | None,
                   registry: dict) -> dict:
    """Комплект внутри строки протокола (§4.2, ``presentations[].increments[]``).

    ``external_id`` берётся из реестра (§7.2 — единственный источник истины о
    соответствии), ``Increment.external_id`` — денормализация и резерв; то же
    правило, что у снимка К3. Пустое значение сюда не доходит: снимок
    отказывает раньше (:func:`_row_registry`), потому что ``null`` в
    обязательном непустом поле отклоняется приёмником целиком.
    """
    return {
        'external_id': (
            registry.get(str(increment.pk)) or increment.external_id
        ),
        'name': increment.name,
        'outcome': outcome.outcome if outcome is not None else None,
        'set_status': wire_set_status(increment_status(increment)),
    }


def _record_row(record, increments, outcomes, remarks, registry,
                worst_by_increment) -> dict:
    """Строка протокола (§4.2) плюс накопление счётчиков сводки."""
    by_increment = {outcome.increment_id: outcome for outcome in outcomes}
    increment_rows = [
        _increment_row(increment, by_increment.get(increment.pk), registry)
        for increment in increments
    ]
    # Наихудший записанный исход протокола — правило §4.4 п. 3. Пустой набор
    # невозможен: протоколы без исходов в перечень не попадают.
    worst = aggregate_status(
        outcome_status(outcome.outcome) for outcome in outcomes
    )
    # Счётчики `summary` считают **комплекты**, а не записи исходов (§4.2):
    # один комплект учитывается один раз — по наихудшему записанному исходу
    # (§4.4 п. 3), даже если он предъявлялся дважды и исходы разные. Иначе
    # `increments_with_outcome` был бы числом исходов, а три поля «из них»
    # перестали бы складываться в него.
    for outcome in outcomes:
        worst_by_increment[outcome.increment_id] = aggregate_status((
            worst_by_increment.get(outcome.increment_id, ''),
            outcome_status(outcome.outcome),
        ))
    return {
        'external_id': record.external_id,
        'number': record.number,
        'presented_at': f'{record.date.isoformat()}T00:00:00Z',
        'outcome': OUTCOME_BY_STATUS[worst],
        'set_status': wire_set_status(
            aggregate_status(
                increment_status(increment) for increment in increments
            ),
        ),
        'increment_external_id': (
            increment_rows[0]['external_id']
            if len(increment_rows) == 1
            else None
        ),
        'increments': increment_rows,
        'remarks': [_remark_row(issue) for issue in remarks],
    }


def _row_registry(project, row_records, increments_by_record) -> dict:
    """``external_id`` комплектов **строк снимка** из реестра §7.2 — или отказ.

    Проверяются комплекты, которые действительно попадут в ``presentations[]``
    (у их протоколов исход записан). Комплекты протоколов без исхода в ответе
    не появляются, поэтому их идентификатор снимок не ломает: их видно
    счётчиком ``presentations_without_outcome``, и отказ здесь скрыл бы этот
    честный факт.

    Состояние «идентификатора нет ни в реестре, ни в поле» — не повод для
    ``null`` (§4.2 требует непустое значение) и не повод молча выкинуть
    строку (это ложь о покрытии). Поэтому оно останавливает снимок так же, как
    снимок К3: ``IncrementExternalIdMissing`` → ``409 state_conflict``.
    """
    emitted = [
        increment
        for record in row_records
        for increment in increments_by_record.get(record.pk, [])
    ]
    registry = registry_external_ids(project, emitted)
    gaps = snapshot_gaps(emitted, registry)
    if gaps:
        logger.warning(
            'К5: снимок не отдан — у %s комплектов этапа нет external_id '
            '(проект %s) — §4, дрейф данных',
            len(gaps), project.code,
        )
        raise IncrementExternalIdMissing(gaps)
    return registry


def build_presentations_snapshot(project, stage) -> dict:
    """Снимок К5 для этапа ``stage`` проекта ``project`` (§4, §4.2).

    ``payload_version`` считается **на факт** (§7.1): в канонический JSON
    входит весь конверт, кроме ``generated_at`` и самого ``payload_version``
    (``schema_version``, ``release_stage_external_id``, ``project_code``,
    ``summary``, ``presentations[]``, ``unassigned_presentations``,
    ``not_implemented[]``) — два вызова подряд по неизменному факту дают одну
    версию.

    Честно пустой этап (протоколов нет) — ``200`` с ``presentations: []`` и
    нулевыми счётчиками (§4.5): ноль протоколов у этапа — **факт**, а не
    отсутствие источника, и он виден насквозь по знаменателю
    ``presentations_total``.

    :raises IncrementExternalIdMissing: у комплекта строки нет ``external_id``
        ни в реестре, ни в поле (§4.2 требует непустое значение) — снимок не
        отдаётся, вьюха отвечает ``409 state_conflict`` с перечнем.
    """
    records = list(stage_presentation_records(project, stage.external_id))
    outcomes = _outcomes_by_record(records)
    increments = _increments_by_record(records)
    remarks = _remarks_by_record(records)

    # Строки — только протоколы с записанным исходом: придуманный исход был бы
    # чужой правдой о факте (§4.4 п. 4), остальные видны счётчиком.
    row_records = [record for record in records if outcomes.get(record.pk)]
    registry = _row_registry(project, row_records, increments)

    worst_by_increment = {}
    rows = []
    for record in row_records:
        rows.append(
            _record_row(
                record,
                increments.get(record.pk, []),
                outcomes[record.pk],
                remarks.get(record.pk, []),
                registry,
                worst_by_increment,
            ),
        )
    by_status = Counter(worst_by_increment.values())

    fact = {
        'schema_version': SCHEMA_PRESENTATIONS_WIRE,
        'release_stage_external_id': stage.external_id,
        'project_code': project.code,
        'summary': {
            'presentations_total': len(records),
            'presentations_with_outcome': len(rows),
            'presentations_without_outcome': len(records) - len(rows),
            'increments_with_outcome': len(worst_by_increment),
            'increments_accepted': by_status[STATUS_A],
            'increments_accepted_with_remarks': by_status[STATUS_B],
            'increments_rejected': by_status[STATUS_C],
        },
        'presentations': rows,
        'unassigned_presentations': unassigned_presentations(project),
        'not_implemented': not_implemented_rows(),
    }
    payload = dict(fact)
    payload['payload_version'] = f'{SCHEMA_PRESENTATIONS_WIRE}.{_digest12(fact)}'
    payload['generated_at'] = iso_z(timezone.now())
    return payload


__all__ = [
    'NOT_IMPLEMENTED',
    'OUTCOME_BY_STATUS',
    'SCHEMA_PRESENTATIONS_WIRE',
    'WIRE_SET_STATUS',
    'build_presentations_snapshot',
    'not_implemented_rows',
    'unassigned_presentations',
    'wire_set_status',
]
