"""К2 спайна: приём этапа выпуска (§5 контракта) и валидация области (С12).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5: §5.1–5.5 (кто
создаёт этап, схема, шаги приёма, жизненный цикл, ответ на повтор), §5.2.1
(валидация ``section_scope``, пакет С12), §7.1–7.3 (версия факта, реестр,
поведение при повторе), §9 строки С4/С12. Модуль держит **всю** доменную
логику входящего маршрута ``POST /api/v1/projects/{code}/release-stage/sync/``:
маршрут, сериализатор и конверт ошибок — ``external_api``, здесь — правила,
запись и отказы.

Что такое этап в СОД (§5, П2). Этап выпуска — **управленческое решение**,
которое формирует ГИП и передаёт в СОД для отработки. СОД его не изобретает и
не переопределяет: запись этапа тонкая (идентификатор ГИП + снимок
реквизитов), а группировка циклов по этапу — отдельный пакет (С5,
``Wave.release_stage_external_id``). Отсюда: таблица ``spine_release_stage``,
``section_scope`` — список кодов в этой записи, **не** FK на ``Section``.

Порядок шагов §5.3 в терминах модуля (``project`` уже найден и принадлежит
компании токена — изоляцию проекта выполняет маршрут, иначе чужой проект давал
бы ``403`` вместо честного ``404 not_found``):

==============================================  =============================
вход                                             ответ
==============================================  =============================
конверт не проходит схему §5.2 (шаг 1)           :class:`ReleaseStageRejected`
                                                 (``422 payload_rejected``)
``stage`` вне ``PP``/``PD``/``RD`` (шаг 1)       :class:`ReleaseStageUnknownStage`
                                                 (``422``, ``unknown_stage``)
``section_scope: []`` (шаг 4)                    :class:`ReleaseStageEmptyScope`
                                                 (``422``, ``empty_section_scope``)
кода нет в актуальном составе проекта (шаг 4)    :class:`ReleaseStageUnknownSections`
                                                 (``409``, ``unknown_section_codes``)
тот же ``external_id`` + тот же хеш факта (шаг 6) ``duplicate``, записи нет
та же версия факта, другой хеш                   :class:`ExternalIdConflict`
                                                 (``409 idempotency_conflict``)
версия старее активной (откат)                   :class:`ExternalIdVersionRollback`
                                                 (``422 version_rollback``)
часть вех отклонена (шаг 3)                      ``partial`` + запись этапа
новая версия факта                               ``ok`` + запись в реестр
==============================================  =============================

**Атомарность (§5.3).** Любой `4xx/5xx` — ноль записи. Поэтому валидация
области (С12) стоит **до** любой записи, а запись этапа и регистрация в
реестре идут в одной транзакции: отказ реестра откатывает и запись этапа.
``partial`` — единственный неполный успех, и он относится только к вехам:
запись этапа при нём выполняется полностью.

**Что считается «фактом» этапа.** Канонический JSON реквизитов §5.2
(``name``, ``stage``, ``status``, четыре даты, ``created_by_label``,
``approved_at``, ``notified_by_owner``, ``goal_candidate``, нормализованный
``section_scope`` и снимок вех с их состояниями) — по §7.1 версия факта
``<schema>.<sha256(canonical_json)[:12]>``. ``created_at``/``updated_at`` в хеш
не входят: это поля наблюдения, а не факт. ``section_scope`` входит в факт
наравне с прочими реквизитами — поэтому смена области даёт **новую версию того
же этапа**, а не новый этап (§7.1), и откат области к прежнему значению
распознаётся реестром как ``version_rollback``.

**``payload_version`` в теле — имя схемы, а не версия факта.** Таблица §5.2
требует ровно ``k2-stage-v1``; версию факта считает СОД (иначе приёмник
объявлял бы версию факта, которого ещё не принял). Незнакомая схема —
``422 payload_rejected`` (§2.3, «схема не поддержана»).

**Вехи: отдельная таблица, приём поштучный (§5.3 шаг 3).** Приходит **полный**
набор вех, а живут они строками ``spine_release_stage_milestone`` (решение
владельца 15.12.2026 — «отдельная таблица вех»; до пакета С4-Б это был снимок
JSON в записи этапа). Новая веха создаётся со ``state="active"``, изменённая
обновляется, пропавшая из полного набора переводится в ``state="cancelled"`` и
**не удаляется** — так «этап не исчезает бесследно» (§5.4) выполняется и для
вех. Веха, которую нельзя принять (нет ``external_id``/``formulation``,
испорченная дата), попадает в ``rejected[]``, а не роняет весь конверт:
``partial`` — штатный ответ §5.3 шага 6. Снимок удалён вместе с колонкой
(миграция ``0063`` переносит данные): два источника правды о вехах
недопустимы, после появления строк снимок устаревал бы молча.

**``section_scope`` валидируется по факту, а не по справочнику (§5.2.1).**
Сверка идёт с актуальным составом К0-a — строками ``Section`` проекта,
**включая архивные**: архив (§3.5, «архив вместо удаления») код в проекте
сохраняет, поэтому архивный код принимается, но попадает в
``details.warnings[]`` (``archived_section_in_scope``) — «запрещать нельзя, но
и молчать нельзя». Справочники ``PD_SECTION_CODES``/``RD_SECTION_CODES`` — про
пресеты и шире любого проекта, для области они не источник истины (§3.3.1).
Неизвестный код — отказ **всего конверта** ``409 state_conflict`` со списком
**всех** неизвестных кодов: выбросить неизвестный код и принять остаток
значило бы принять этап с другой областью, чем объявил ГИП, и отчитаться по
ней как по полной.
"""

import hashlib
import logging
from dataclasses import dataclass, field

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date

from storage.domain.models import Project
from storage.domain.spine_models import (
    SpineExternalId,
    SpineReleaseStage,
    SpineReleaseStageMilestone,
)
from storage.domain.stages import STAGE_CODES
from storage.domain.services.spine_external_ids import (
    STATUS_DUPLICATE,
    STATUS_OK,
    ExternalIdConflict,
    ExternalIdRegistryError,
    ExternalIdVersionRollback,
    get_external_id,
    register_external_id,
)
from storage.domain.services.spine_sections import canonical_json, iso_z
from storage.domain.services.spine_stage_scope import (
    REASON_EMPTY_SECTION_SCOPE,
    WARNING_ARCHIVED_SECTION,
    ReleaseStageEmptyScope,
    ReleaseStageRejected,
    ReleaseStageUnknownSections,
    normalize_section_scope,
    scope_warnings,
    validate_section_scope,
)

logger = logging.getLogger(__name__)

# Имя схемы К2 (§5.2; переименовано с ``k2-frame-v1`` решением В9, путь тот же).
SCHEMA_STAGE = 'k2-stage-v1'

# Сторона, присвоившая ``external_id``: ``gip-stage-<hex16>`` присваивает ГИП,
# а ГИП в терминах §7.1 — ``assistant``.
SOURCE_ASSISTANT = 'assistant'

# Границы полей §5.2 дословно.
EXTERNAL_ID_MAX_LENGTH = 100
NAME_MAX_LENGTH = 255
CREATED_BY_LABEL_MAX_LENGTH = 255
MILESTONE_EXTERNAL_ID_MAX_LENGTH = 100
MILESTONE_FORMULATION_MAX_LENGTH = 500
MILESTONE_TYPE_MAX_LENGTH = 40

# ``details.reason`` конверта ошибок (§2.3): значение зафиксировано §5.2/§1.3.
REASON_UNKNOWN_STAGE = 'unknown_stage'

# Перечень состояний этапа §5.2 (``ReleaseStageStatus`` в ГИП).
STATUSES = tuple(code for code, _ in SpineReleaseStage.STATUS_CHOICES)

# ``partial`` — статус §5.3 шага 6 для конверта с отклонёнными вехами.
STATUS_PARTIAL = 'partial'

MILESTONE_ACTIVE = SpineReleaseStageMilestone.STATE_ACTIVE
MILESTONE_CANCELLED = SpineReleaseStageMilestone.STATE_CANCELLED

# Поля-даты реквизитов §5.2: плановая рамка — границы этапа, фактическая рамка.
DATE_FIELDS = (
    'planned_start_date',
    'planned_end_date',
    'actual_start_date',
    'actual_end_date',
)


@dataclass(frozen=True)
class MilestoneMerge:
    """Итог поэлементного приёма вех (§5.3 шаг 3) и счётчики ответа §5.3 шага 6.

    ``milestones`` — полный набор вех **после** приёма (активные и отменённые),
    отсортированный по ``external_id``: он входит в факт этапа и в его хеш.

    Счётчики считаются **по вехам**, а не по конверту (одна веха = единица):

    * ``accepted`` — веха, которая записана в таблицу этим приёмом: новая,
      изменённая (формулировка/тип/дата) и повторно присланная отменённая;
    * ``duplicates`` — веха, которая уже лежит такой же и активной: ни записи,
      ни изменения ``updated_at``; сюда же попадает повтор ``external_id``
      внутри одного присланного набора (адресация строки — по нему, поэтому
      второй экземпляр того же факта — повтор, а не новая веха);
    * ``rejected`` — веха, которую нельзя принять (нет ``external_id`` или
      ``formulation``, испорченная дата): ``partial`` + запись этапа (§5.3).

    Отмена (веха пропала из полного набора) в счётчики **не входит**: это
    состояние вехи, а не принятый элемент конверта; она видна в
    ``milestones[*].state="cancelled"`` и в журнале строк.
    """

    milestones: list
    accepted: int
    duplicates: int
    rejected: list = field(default_factory=list)

    @property
    def status(self):
        """``partial`` — только при отклонённых вехах (§5.3)."""
        return STATUS_PARTIAL if self.rejected else STATUS_OK


@dataclass(frozen=True)
class ReleaseStageOutcome:
    """Итог приёма этапа: статус §7.3 и диагностика §5.2.1.

    ``payload_version`` — версия **принятого** факта. У ``duplicate`` это
    версия активной строки реестра (той же, что и в предыдущем ответе): повтор
    не создаёт версию, и клиент не должен думать иначе.
    """

    status: str
    accepted: int
    duplicates: int
    payload_version: str
    rejected: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    archived_section_codes: list = field(default_factory=list)
    section_scope: list | None = None


class ReleaseStageUnknownStage(ReleaseStageRejected):
    """Стадия вне ``PP``/``PD``/``RD`` → ``422``, ``details.reason="unknown_stage"``.

    Отдельный класс, а не флаг: §5.2 и §1.3 различают «схема не сошлась» и
    «стадия не принимается» разными ``details.reason``, и маршрут обязан
    отдать именно второй — ``EP`` не должен выглядеть как ошибка формы.
    """


def _text(name, value, limit, *, allow_blank=False):
    """Непустая строка в пределах поля §5.2; ``None`` трактуется как пусто."""
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise ReleaseStageRejected(f'{name}: ожидалась строка')
    value = value.strip()
    if not value:
        if allow_blank:
            return ''
        raise ReleaseStageRejected(f'{name}: пустое значение')
    if len(value) > limit:
        raise ReleaseStageRejected(
            f'{name}: длина {len(value)} больше {limit} (§5.2)'
        )
    return value


def _stage(value):
    """Стадия этапа — только ``PP``/``PD``/``RD`` (§5.2, §1.3).

    Legacy-алиас ``P`` здесь **не** принимается: §1.3 правило 4 объявляет его
    алиасом «только на чтении», а К2 — запись. ``EP`` исключён полностью.
    """
    value = _text('stage', value, 2)
    if value not in STAGE_CODES:
        raise ReleaseStageUnknownStage(
            f'stage: {value!r} не принимается; допустимые значения: '
            f'{", ".join(STAGE_CODES)} (§1.3)'
        )
    return value


def _status(value):
    """Состояние этапа — из закрытого перечня §5.2."""
    value = _text('status', value, 20)
    if value not in STATUSES:
        raise ReleaseStageRejected(
            f'status: {value!r} нет в перечне §5.2 ({", ".join(STATUSES)})'
        )
    return value


def _moment(name, value):
    """Момент с часовым поясом (§2): наивное значение не угадывается."""
    if value is None:
        return None
    if timezone.is_naive(value):
        raise ReleaseStageRejected(
            f'{name}: ожидался момент с часовым поясом (§2 — ISO-8601 UTC)'
        )
    return value


def _goal_candidate(value):
    """Кандидат цели цикла: ``{formulation, approved_at}`` (§5.2).

    Это **кандидат**, а не цель: ``Wave.goal`` фиксирует СОД по своей
    процедуре (§5.7), поэтому здесь только перенос реквизитов.
    """
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ReleaseStageRejected('goal_candidate: ожидался объект')
    formulation = _text(
        'goal_candidate.formulation',
        value.get('formulation'),
        500,
    )
    approved_at = _moment('goal_candidate.approved_at', value.get('approved_at'))
    return {
        'formulation': formulation,
        'approved_at': iso_z(approved_at) if approved_at else None,
    }


def _milestones_input(value):
    """Сырой полный набор вех (§5.2): список объектов, не более.

    Поэлементные правила проверяются в :func:`merge_milestones`, а не здесь:
    отклонённая веха — ``partial``, а не отказ конверта (§5.3 шаг 3).
    """
    if value is None:
        raise ReleaseStageRejected(
            'milestones: полный набор вех обязателен (§5.2)'
        )
    if not isinstance(value, (list, tuple)):
        raise ReleaseStageRejected('milestones: ожидался список вех')
    return list(value)


def clean_stage_input(
    *,
    external_id,
    name,
    stage,
    status,
    planned_start_date=None,
    planned_end_date=None,
    actual_start_date=None,
    actual_end_date=None,
    created_by_label='',
    approved_at=None,
    milestones=None,
    goal_candidate=None,
    notified_by_owner=None,
    section_scope=None,
    payload_version=SCHEMA_STAGE,
):
    """Проверка реквизитов этапа по таблице §5.2 (шаг 1).

    Единая точка правил: её вызывает и сериализатор маршрута, поэтому отказ
    формы и отказ домена не могут разойтись. Возвращает нормализованный
    словарь реквизитов; проверка **существования** кодов раздела сюда не
    входит — она требует БД и даёт ``409``, а не ``422``
    (:func:`validate_section_scope`).
    """
    if payload_version != SCHEMA_STAGE:
        raise ReleaseStageRejected(
            f'payload_version: схема {payload_version!r} не поддержана, '
            f'ожидалась {SCHEMA_STAGE!r} (§2.3)'
        )
    if notified_by_owner is None:
        raise ReleaseStageRejected(
            'notified_by_owner: признак уведомления владельца обязателен (§5.2)'
        )
    if not isinstance(notified_by_owner, bool):
        raise ReleaseStageRejected('notified_by_owner: ожидалось true/false')
    dates = {
        'planned_start_date': planned_start_date,
        'planned_end_date': planned_end_date,
        'actual_start_date': actual_start_date,
        'actual_end_date': actual_end_date,
    }
    for field_name, moment in dates.items():
        if moment is not None and not hasattr(moment, 'isoformat'):
            raise ReleaseStageRejected(
                f'{field_name}: ожидалась дата YYYY-MM-DD (§2)'
            )
    return {
        'external_id': _text(
            'external_id', external_id, EXTERNAL_ID_MAX_LENGTH,
        ),
        'name': _text('name', name, NAME_MAX_LENGTH),
        'stage': _stage(stage),
        'status': _status(status),
        'planned_start_date': planned_start_date,
        'planned_end_date': planned_end_date,
        'actual_start_date': actual_start_date,
        'actual_end_date': actual_end_date,
        'created_by_label': _text(
            'created_by_label',
            created_by_label,
            CREATED_BY_LABEL_MAX_LENGTH,
            allow_blank=True,
        ),
        'approved_at': _moment('approved_at', approved_at),
        'milestones': _milestones_input(milestones),
        'goal_candidate': _goal_candidate(goal_candidate),
        'notified_by_owner': notified_by_owner,
        'section_scope': normalize_section_scope(section_scope),
        'payload_version': payload_version,
    }


def merge_milestones(existing, incoming):
    """Поэлементный приём вех над строками таблицы (§5.3 шаг 3).

    ``existing`` — факты вех, уже лежащих строками
    (``milestone_facts(stage.milestones.all())``), ``incoming`` — присланный
    **полный** набор §5.2. Функция чистая: ничего не пишет и не читает БД,
    поэтому её результат — это и факт для хеша версии (§7.1), и план записи.

    Правила: новая веха добавляется (``accepted``), изменённая обновляется
    (``accepted``), совпавшая не пишется (``duplicates``), а веха, которой нет
    в очередном **полном** наборе, переводится в ``state="cancelled"`` и
    остаётся строкой — удаления нет, как и у самого этапа (§5.4). Отмена в
    счётчики ``accepted``/``duplicates`` не входит: это состояние вехи, а не
    принятый элемент конверта. Повторно присланная отменённая веха снова
    становится ``active`` (``accepted``): отмена — состояние, а не приговор.

    Отклонённая веха (нет ``external_id``/``formulation``, испорченная дата) не
    роняет конверт: она попадает в ``rejected[]`` со своим индексом в
    присланном списке, а остальные вехи принимаются — ``partial`` (§5.3 шаг 6).
    """
    merged = []
    seen = set()
    rejected = []
    accepted = 0
    duplicates = 0

    for index, item in enumerate(incoming):
        try:
            milestone = _clean_milestone(item)
        except ReleaseStageRejected as exc:
            rejected.append({
                'index': index,
                'external_id': (
                    item.get('external_id')
                    if isinstance(item, dict)
                    and isinstance(item.get('external_id'), str)
                    else None
                ),
                'reason': str(exc),
            })
            continue
        key = milestone['external_id']
        if key in seen:
            # Дубль вехи в одном наборе: первый уже принят, второй — тот же
            # факт (строки адресуются по ``external_id``), поэтому это не
            # запись, а повтор.
            duplicates += 1
            continue
        seen.add(key)
        merged.append(milestone)

    by_id = {}
    for item in existing or ():
        key = item.get('external_id')
        if not isinstance(key, str) or not key:
            continue
        by_id[key] = {
            'external_id': key,
            'formulation': item.get('formulation') or '',
            'milestone_type': item.get('milestone_type'),
            'planned_date': item.get('planned_date'),
            'state': item.get('state') or MILESTONE_ACTIVE,
        }

    result = []
    for milestone in merged:
        key = milestone['external_id']
        previous = by_id.get(key)
        if previous is None:
            accepted += 1
            result.append(dict(milestone, state=MILESTONE_ACTIVE))
            continue
        same_fact = (
            previous['formulation'] == milestone['formulation']
            and previous['milestone_type'] == milestone['milestone_type']
            and previous['planned_date'] == milestone['planned_date']
            and previous['state'] == MILESTONE_ACTIVE
        )
        if same_fact:
            duplicates += 1
            result.append(previous)
        else:
            accepted += 1
            result.append(dict(milestone, state=MILESTONE_ACTIVE))

    # Вехи, пропавшие из полного набора, не удаляются: ``cancelled`` (§5.3).
    for key, previous in by_id.items():
        if key in seen:
            continue
        if previous['state'] == MILESTONE_CANCELLED:
            result.append(previous)
        else:
            result.append(dict(previous, state=MILESTONE_CANCELLED))

    result.sort(key=lambda item: item['external_id'])
    return MilestoneMerge(result, accepted, duplicates, rejected)


def _clean_milestone(item):
    """Одна веха по §5.2: ``{external_id, formulation, milestone_type,
    planned_date}``.

    ``planned_date`` принимается и датой, и строкой ``YYYY-MM-DD``: элемент
    вехи разбирается в сервисе (а не сериализатором), потому что отклонённая
    веха — это ``partial``, а не отказ конверта. Испорченная дата — отказ
    **элемента**.
    """
    if not isinstance(item, dict):
        raise ReleaseStageRejected('веха: ожидался объект')
    planned_date = _milestone_date(item.get('planned_date'))
    milestone_type = item.get('milestone_type')
    if milestone_type is not None:
        milestone_type = _text(
            'milestone_type',
            milestone_type,
            MILESTONE_TYPE_MAX_LENGTH,
            allow_blank=True,
        )
    return {
        'external_id': _text(
            'milestone.external_id',
            item.get('external_id'),
            MILESTONE_EXTERNAL_ID_MAX_LENGTH,
        ),
        'formulation': _text(
            'milestone.formulation',
            item.get('formulation'),
            MILESTONE_FORMULATION_MAX_LENGTH,
        ),
        'milestone_type': milestone_type or None,
        'planned_date': planned_date,
    }


def _milestone_date(value):
    """Дата вехи строкой ``YYYY-MM-DD`` либо ``None`` (§2)."""
    if value is None:
        return None
    if isinstance(value, str) and value.strip():
        parsed = parse_date(value.strip())
        if parsed is None:
            raise ReleaseStageRejected(
                f'milestone.planned_date: {value!r} не дата YYYY-MM-DD (§2)'
            )
        return parsed.isoformat()
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    raise ReleaseStageRejected(
        'milestone.planned_date: ожидалась дата YYYY-MM-DD (§2)'
    )


def milestone_fact(row):
    """Факт вехи из строки таблицы — та же форма, что у элемента §5.2.

    Возвращает ровно признаки схемы (``external_id``, ``formulation``,
    ``milestone_type``, ``planned_date``) плюс ``state`` — состояние вехи
    входит в факт этапа, поэтому смена ``active``/``cancelled`` меняет версию
    факта (§7.1, «версия на факт»).
    """
    return {
        'external_id': row.external_id,
        'formulation': row.formulation,
        'milestone_type': row.milestone_type,
        'planned_date': (
            row.planned_date.isoformat() if row.planned_date else None
        ),
        'state': row.state or MILESTONE_ACTIVE,
    }


def milestone_facts(rows):
    """Факты вех этапа в каноническом порядке (по ``external_id``, §5.3 шаг 3).

    Порядок фиксирован: он входит в канонический JSON факта этапа и в хеш
    версии (§7.1), поэтому набор вех, присланный в другом порядке, не должен
    выглядеть новой версией.
    """
    return sorted(
        (milestone_fact(row) for row in rows or ()),
        key=lambda item: item['external_id'],
    )


def milestone_payload_hash(fact):
    """SHA-256 канонического JSON факта вехи (§7.1, на факт).

    Версия вехи отдельным ``object_type`` в реестр §7.2 не пишется: типы
    объектов реестра перечислены, и вех среди них нет. Хеш держит строку
    проверяемой на месте, а версионируется этап.
    """
    return hashlib.sha256(
        canonical_json(fact).encode('utf-8'),
    ).hexdigest()


def _sync_milestone_rows(stage, facts, *, rows_by_id, payload_version):
    """Привести строки вех этапа к результату приёма (§5.3 шаг 3).

    Три операции и ни одной четвёртой: создать новую строку, обновить
    изменённую, перевести пропавшую в ``cancelled``. Удаления нет — «этап не
    исчезает бесследно» (§5.4) распространяется на его вехи. Неизменённые
    строки не перезаписываются: ``updated_at`` остаётся моментом последнего
    реального изменения, иначе отмена вехи была бы неотличима от повтора.
    """
    written = {'created': 0, 'updated': 0, 'cancelled': 0}
    for fact in facts:
        payload_hash = milestone_payload_hash(fact)
        row = rows_by_id.get(fact['external_id'])
        if row is None:
            SpineReleaseStageMilestone.objects.create(
                stage=stage,
                external_id=fact['external_id'],
                formulation=fact['formulation'],
                milestone_type=fact['milestone_type'],
                planned_date=_date_value(fact['planned_date']),
                state=fact['state'],
                payload_version=payload_version,
                payload_hash=payload_hash,
            )
            written['created'] += 1
            continue

        unchanged = (
            row.formulation == fact['formulation']
            and row.milestone_type == fact['milestone_type']
            and _date_value(fact['planned_date']) == row.planned_date
            and row.state == fact['state']
        )
        if unchanged:
            continue

        was_active = row.state != MILESTONE_CANCELLED
        row.formulation = fact['formulation']
        row.milestone_type = fact['milestone_type']
        row.planned_date = _date_value(fact['planned_date'])
        row.state = fact['state']
        row.payload_version = payload_version
        row.payload_hash = payload_hash
        row.save(
            update_fields=[
                'formulation',
                'milestone_type',
                'planned_date',
                'state',
                'payload_version',
                'payload_hash',
                'updated_at',
            ],
        )
        written['updated'] += 1
        if was_active and fact['state'] == MILESTONE_CANCELLED:
            written['cancelled'] += 1

    return written


def _date_value(value):
    """Дата строкой ``YYYY-MM-DD`` → ``date`` (или ``None``) для записи."""
    return parse_date(value) if value else None


def build_stage_fact(*, project_code, attributes, milestones):
    """Канонический факт этапа (§5.2) и его версия (§7.1).

    В факт входят ровно реквизиты схемы: всё, что меняет решение, и ничего из
    полей наблюдения. ``section_scope`` — нормализованный (``None`` либо
    отсортированный дедуплицированный список), поэтому порядок кодов от ГИП
    версию не меняет; смена области версию меняет, и это ровно то, что нужно
    §7.1 («версия на факт, не на пакет»).
    """
    fact = {
        'schema_version': SCHEMA_STAGE,
        'project_code': project_code,
        'external_id': attributes['external_id'],
        'name': attributes['name'],
        'stage': attributes['stage'],
        'status': attributes['status'],
        'planned_start_date': _date_or_none(
            attributes['planned_start_date'],
        ),
        'planned_end_date': _date_or_none(attributes['planned_end_date']),
        'actual_start_date': _date_or_none(attributes['actual_start_date']),
        'actual_end_date': _date_or_none(attributes['actual_end_date']),
        'created_by_label': attributes['created_by_label'] or None,
        'approved_at': (
            iso_z(attributes['approved_at'])
            if attributes['approved_at'] else None
        ),
        'notified_by_owner': attributes['notified_by_owner'],
        'goal_candidate': attributes['goal_candidate'],
        'section_scope': attributes['section_scope'],
        'milestones': list(milestones),
    }
    payload_hash = hashlib.sha256(
        canonical_json(fact).encode('utf-8'),
    ).hexdigest()
    payload_version = f'{SCHEMA_STAGE}.{payload_hash[:12]}'
    return fact, payload_hash, payload_version


def _date_or_none(value):
    """Дата факта строкой ``YYYY-MM-DD`` либо ``None`` (§2)."""
    return value.isoformat() if value is not None else None


def _apply_record(record, *, attributes, payload_version, payload_hash):
    """Записать активный факт этапа в тонкую запись (§5.3 шаг 2).

    Пишутся все реквизиты: переименование, смена границ, статуса и области —
    штатные версии одной записи (§5.4), а не новый этап. История версий
    остаётся в реестре (§7.2), здесь — только активный факт. Вех здесь нет:
    они живут строками (:func:`_sync_milestone_rows`), снимок удалён
    миграцией ``0063``.
    """
    record.name = attributes['name']
    record.stage = attributes['stage']
    record.status = attributes['status']
    record.planned_start_date = attributes['planned_start_date']
    record.planned_end_date = attributes['planned_end_date']
    record.actual_start_date = attributes['actual_start_date']
    record.actual_end_date = attributes['actual_end_date']
    record.created_by_label = attributes['created_by_label']
    record.approved_at = attributes['approved_at']
    record.section_scope = attributes['section_scope']
    record.goal_candidate = attributes['goal_candidate']
    record.notified_by_owner = attributes['notified_by_owner']
    record.payload_version = payload_version
    record.payload_hash = payload_hash
    record.save()
    return record


def apply_release_stage(*, project, attributes, call_key=''):
    """Принять этап по шагам §5.3 и вернуть итог.

    Порядок: валидация области (С12, шаг 4) — **до** любой записи, затем
    повтор по реестру (§7.3), затем запись этапа (шаг 2) с поэлементным
    приёмом вех (шаг 3, строки ``spine_release_stage_milestone``) и
    регистрация версии в реестре (шаг 6) в одной транзакции. Шаг 5
    (группировка циклов) — пакет С5, здесь не выполняется:
    ``Wave.release_stage_external_id`` этим пакетом не заводится.

    Атомарность (§5.3): любое исключение из этого метода откатывает и запись
    этапа, и строки вех, и регистрацию, поэтому отказ «не оставляет»
    половинчатого этапа. Проверка повтора (§7.3) стоит **до** любой записи
    строк: повтор того же факта не двигает ``updated_at`` ни у этапа, ни у вех.
    """
    if project is None or getattr(project, 'pk', None) is None:
        raise ReleaseStageRejected('project: не указан проект')

    external_id = attributes['external_id']
    scope = attributes['section_scope']
    # Шаг 4 (§5.2.1): область сверяется с фактом до записи — при отказе
    # записи не будет вовсе, а не «будет, но без области».
    archived_codes = validate_section_scope(project, scope)

    with transaction.atomic():
        # Строка проекта сериализует приём этапов в его пределах: две
        # параллельные «первые» версии одного этапа не могут обе увидеть
        # пустую историю (то же решение, что в реестре §7.3).
        Project.objects.select_for_update().only('pk').get(pk=project.pk)

        stored = (
            SpineReleaseStage.objects
            .select_for_update()
            .filter(project=project, external_id=external_id)
            .first()
        )
        rows = list(
            SpineReleaseStageMilestone.objects.select_for_update().filter(
                stage=stored,
            )
        ) if stored is not None else []
        merge = merge_milestones(
            milestone_facts(rows),
            attributes['milestones'],
        )
        _fact, payload_hash, payload_version = build_stage_fact(
            project_code=project.code,
            attributes=attributes,
            milestones=merge.milestones,
        )

        # §7.3: точный повтор активной версии — ответ без записи и без новой
        # строки реестра. Проверяется до записи этапа и вех, иначе повтор менял
        # бы ``updated_at`` и выглядел бы принятым заново.
        active = get_external_id(
            project=project,
            source=SOURCE_ASSISTANT,
            external_id=external_id,
        )
        if active is not None and active.payload_hash == payload_hash:
            logger.info(
                'этап %r проекта %s: повтор того же факта — duplicate',
                external_id, project.code,
            )
            return ReleaseStageOutcome(
                status=STATUS_DUPLICATE,
                accepted=0,
                duplicates=len(merge.milestones),
                payload_version=active.payload_version,
                warnings=scope_warnings(archived_codes),
                archived_section_codes=archived_codes,
                section_scope=scope,
            )

        record = stored or SpineReleaseStage(
            project=project,
            external_id=external_id,
        )
        _apply_record(
            record,
            attributes=attributes,
            payload_version=payload_version,
            payload_hash=payload_hash,
        )

        # Шаг 3: вехи поштучно — новые создаются, изменённые обновляются,
        # отсутствующие в полном наборе отменяются (не удаляются).
        written = _sync_milestone_rows(
            record,
            merge.milestones,
            rows_by_id={row.external_id: row for row in rows},
            payload_version=payload_version,
        )

        # Шаг 6: версия факта в реестре (§7.2). Отказ реестра
        # (``idempotency_conflict`` — та же версия с другим хешем,
        # ``version_rollback`` — откат) откатывает запись этапа целиком.
        register_external_id(
            project=project,
            source=SOURCE_ASSISTANT,
            external_id=external_id,
            object_type=SpineExternalId.ObjectType.RELEASE_STAGE,
            object_id=str(record.pk),
            payload_version=payload_version,
            payload_hash=payload_hash,
            call_key=call_key or '',
        )
        logger.info(
            'этап %r проекта %s принят: %s/%s, версия %s, вех %s '
            '(принято %s, повторов %s, отклонено %s; строк: +%s ~%s −%s)',
            external_id, project.code, attributes['stage'],
            attributes['status'], payload_version, len(merge.milestones),
            merge.accepted, merge.duplicates, len(merge.rejected),
            written['created'], written['updated'], written['cancelled'],
        )

    return ReleaseStageOutcome(
        status=merge.status,
        accepted=merge.accepted,
        duplicates=merge.duplicates,
        payload_version=payload_version,
        rejected=merge.rejected,
        warnings=scope_warnings(archived_codes),
        archived_section_codes=archived_codes,
        section_scope=scope,
    )


def list_release_stages(project):
    """Принятые этапы проекта — от свежих к старым."""
    return SpineReleaseStage.objects.filter(project=project)


def get_release_stage(project, external_id):
    """Запись принятого этапа по ``external_id`` либо ``None`` (§2.3)."""
    return SpineReleaseStage.objects.filter(
        project=project,
        external_id=external_id,
    ).first()


__all__ = [
    'DATE_FIELDS',
    'MILESTONE_ACTIVE',
    'MILESTONE_CANCELLED',
    'REASON_EMPTY_SECTION_SCOPE',
    'REASON_UNKNOWN_STAGE',
    'SCHEMA_STAGE',
    'STATUSES',
    'STATUS_PARTIAL',
    'WARNING_ARCHIVED_SECTION',
    'ExternalIdConflict',
    'ExternalIdRegistryError',
    'ExternalIdVersionRollback',
    'MilestoneMerge',
    'ReleaseStageEmptyScope',
    'ReleaseStageOutcome',
    'ReleaseStageRejected',
    'ReleaseStageUnknownSections',
    'ReleaseStageUnknownStage',
    'apply_release_stage',
    'build_stage_fact',
    'clean_stage_input',
    'get_release_stage',
    'list_release_stages',
    'merge_milestones',
    'milestone_fact',
    'milestone_facts',
    'milestone_payload_hash',
    'normalize_section_scope',
    'validate_section_scope',
]
