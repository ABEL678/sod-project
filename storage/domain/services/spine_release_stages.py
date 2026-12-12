"""К2 спайна: приём этапа выпуска (§5 контракта) и валидация области (С12).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5: §5.1–5.5 (кто
создаёт этап, схема, шаги приёма, жизненный цикл, ответ на повтор), §5.2.1
(валидация ``section_scope``, пакет С12), §7.1–7.3 (версия факта, реестр,
поведение при повторе), §9 строки С4/С12. Модуль держит **всю** доменную
логику входящего маршрута ``POST /api/v1/projects/{code}/release-stage/sync/``:
маршрут, сериализатор и конверт ошибок — ``external_api``, здесь — правила,
запись и отказы.

Тема разбита правилом репозитория «файл ≤ 800 строк» (AGENTS.md 1.4):

* :mod:`storage.domain.services.spine_release_stage_fields` — проверки полей
  §5.2 и их границы (нижний слой, без БД);
* :mod:`storage.domain.services.spine_release_stage_milestones` — вехи:
  поэлементный приём §5.3 шага 3, состояния, факт и хеш вехи;
* здесь — реквизиты этапа, факт и версия (§7.1), запись (§5.3 шаги 2, 4, 6),
  повтор (§7.3) и воспроизведение ответа по ``Idempotency-Key``.

Публичные имена прежнего единого модуля реэкспортируются из этого файла и из
``storage.domain.services``, поэтому вызывающий код (``external_api``) не
менялся.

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
запись этапа при нём выполняется полностью. Допуск этого порядка (MINOR-2
аудита С4+С12): сверка области читает ``Section`` до открытия транзакции, то
есть по снимку состава, снятому вне блокировки строки проекта. «Ноль записи»
это не нарушает (отказ случается ещё раньше), а окно «раздел заархивирован
между сверкой и записью» признано допустимым: состав разделов меняет человек,
и цена ошибки — невыставленное замечание ``archived_section_in_scope``, а не
неверная область.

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
``partial`` — штатный ответ §5.3 шага 6, и **уже принятые вехи она не гасит**
(правила — ``spine_release_stage_milestones``). Снимок удалён вместе с колонкой
(миграция ``0063`` переносит данные): два источника правды о вехах
недопустимы, после появления строк снимок устаревал бы молча.

**Повтор по ``Idempotency-Key`` (§7.3, окно 24 ч).** Заголовок сохраняется в
``spine_external_id.call_key`` (диагностика, §7.2) **и** в журнал ответов
``spine_release_stage_call``: повтор того же ключа с тем же ``payload_hash``
получает **тот же сохранённый ответ** — включая ``partial`` с его
``rejected[]``, без которых ГИПу нечем чинить заявку. Воспроизведение не
пишет ничего: ни этап, ни вехи, ни реестр. Пустой ключ не сохраняется и ничего
не воспроизводит (отсутствие заголовка не отвергается — совместимость 4A–4D).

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
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from storage.domain.models import Project
from storage.domain.spine_models import (
    SpineExternalId,
    SpineReleaseStage,
    SpineReleaseStageCall,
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
from storage.domain.services.spine_release_stage_fields import (
    CREATED_BY_LABEL_MAX_LENGTH,
    EXTERNAL_ID_MAX_LENGTH,
    NAME_MAX_LENGTH,
    _text,
)
from storage.domain.services.spine_release_stage_milestones import (
    MILESTONE_ACTIVE,
    MILESTONE_CANCELLED,
    STATUS_PARTIAL,
    MilestoneMerge,
    _sync_milestone_rows,
    merge_milestones,
    milestone_fact,
    milestone_facts,
    milestone_payload_hash,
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
# Шаг 5 §5.3 — группировка циклов (пакет С5). Связь «этап → цикл» принадлежит
# домену циклов, поэтому сервис отнесения живёт в ``waves.domain``. Цикла
# зависимостей нет: тот модуль читает модели ``waves``/``storage``, не сервисы.
from waves.domain.release_stage_grouping import group_waves

logger = logging.getLogger(__name__)

# Имя схемы К2 (§5.2; переименовано с ``k2-frame-v1`` решением В9, путь тот же).
SCHEMA_STAGE = 'k2-stage-v1'

# Сторона, присвоившая ``external_id``: ``gip-stage-<hex16>`` присваивает ГИП,
# а ГИП в терминах §7.1 — ``assistant``.
SOURCE_ASSISTANT = 'assistant'

# ``details.reason`` конверта ошибок (§2.3): значение зафиксировано §5.2/§1.3.
REASON_UNKNOWN_STAGE = 'unknown_stage'

# Перечень состояний этапа §5.2 (``ReleaseStageStatus`` в ГИП).
STATUSES = tuple(code for code, _ in SpineReleaseStage.STATUS_CHOICES)

# Окно воспроизведения ответа по ``Idempotency-Key`` (§7.3: «в течение 24 ч»).
CALL_REPLAY_WINDOW = timedelta(hours=24)

# Поля-даты реквизитов §5.2: плановая рамка — границы этапа, фактическая рамка.
DATE_FIELDS = (
    'planned_start_date',
    'planned_end_date',
    'actual_start_date',
    'actual_end_date',
)


@dataclass(frozen=True)
class ReleaseStageOutcome:
    """Итог приёма этапа: статус §7.3 и диагностика §5.2.1.

    ``payload_version`` — версия **принятого** факта. У ``duplicate`` это
    версия активной строки реестра (той же, что и в предыдущем ответе): повтор
    не создаёт версию, и клиент не должен думать иначе.

    :meth:`as_payload` / :meth:`from_payload` — сериализация в журнал ответов
    ``Idempotency-Key`` (§7.3): сохраняется ровно тело ``200``, поэтому
    воспроизведение не может разойтись с первым ответом.
    """

    status: str
    accepted: int
    duplicates: int
    payload_version: str
    rejected: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    archived_section_codes: list = field(default_factory=list)
    section_scope: list | None = None

    def as_payload(self):
        """Тело ответа ``200`` (§5.3 шаг 6) для журнала ``Idempotency-Key``."""
        return {
            'status': self.status,
            'accepted': self.accepted,
            'duplicates': self.duplicates,
            'rejected': list(self.rejected),
            'payload_version': self.payload_version,
            'warnings': list(self.warnings),
            'archived_section_codes': list(self.archived_section_codes),
            'section_scope': self.section_scope,
        }

    @classmethod
    def from_payload(cls, payload):
        """Восстановить итог из сохранённого тела ответа (§7.3).

        Читается только то, что записал :meth:`as_payload`: неизвестные ключи
        игнорируются, отсутствующие получают значения по умолчанию — строка
        журнала не должна ронять приём из-за расхождения версий записи.
        """
        payload = payload or {}
        return cls(
            status=payload.get('status', STATUS_OK),
            accepted=payload.get('accepted', 0),
            duplicates=payload.get('duplicates', 0),
            payload_version=payload.get('payload_version', ''),
            rejected=list(payload.get('rejected') or []),
            warnings=list(payload.get('warnings') or []),
            archived_section_codes=list(
                payload.get('archived_section_codes') or []
            ),
            section_scope=payload.get('section_scope'),
        )


class ReleaseStageUnknownStage(ReleaseStageRejected):
    """Стадия вне ``PP``/``PD``/``RD`` → ``422``, ``details.reason="unknown_stage"``.

    Отдельный класс, а не флаг: §5.2 и §1.3 различают «схема не сошлась» и
    «стадия не принимается» разными ``details.reason``, и маршрут обязан
    отдать именно второй — ``EP`` не должен выглядеть как ошибка формы.
    """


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


def replay_release_stage_call(*, project, external_id, call_key, payload_hash):
    """Сохранённый ответ прежнего приёма по тому же ``Idempotency-Key`` (§7.3).

    Возвращает :class:`ReleaseStageOutcome` либо ``None``: ``None`` — «ключа
    нет, ключ другой, факт другой или окно 24 ч истекло», и приём идёт обычным
    порядком §5.3. Только чтение: ни записи, ни изменения ``updated_at``
    (повтор не должен выглядеть принятым заново).

    Почему по ``payload_hash``, а не только по ключу: ключ идемпотентности ГИП
    считает по телу запроса, но СОД не обязана верить, что клиент не переиспользовал
    ключ для другого тела. Тот же ключ с другим фактом — не повтор, а новая
    отправка (§7.3: воспроизведение — «при повторе того же ключа **с тем же**
    ``payload_hash``»).
    """
    if not call_key:
        return None
    row = (
        SpineReleaseStageCall.objects
        .filter(
            project=project,
            external_id=external_id,
            call_key=call_key,
        )
        .first()
    )
    if row is None:
        return None
    if row.payload_hash != payload_hash:
        logger.info(
            'этап %r проекта %s: ключ %r повторён с другим фактом — '
            'воспроизведения нет',
            external_id, project.code, call_key,
        )
        return None
    if row.updated_at < timezone.now() - CALL_REPLAY_WINDOW:
        logger.info(
            'этап %r проекта %s: ключ %r старше 24 ч — воспроизведения нет',
            external_id, project.code, call_key,
        )
        return None
    logger.info(
        'этап %r проекта %s: повтор по ключу %r — отдан сохранённый ответ %r',
        external_id, project.code, call_key, row.response.get('status'),
    )
    return ReleaseStageOutcome.from_payload(row.response)


def _remember_release_stage_call(
    *, project, external_id, call_key, payload_hash, outcome,
):
    """Сохранить тело ответа ``200`` под ``Idempotency-Key`` (§7.3).

    Пишется только при непустом ключе: пустой ключ — «заголовка не было»
    (совместимость 4A–4D), и складывать такие ответы некуда — они не
    адресуются. Один ключ + один ``external_id`` = одна отправка, поэтому
    повтор с тем же фактом перезаписывает ту же строку (окно 24 ч считается по
    ``updated_at``), а не плодит журнал.
    """
    if not call_key:
        return
    SpineReleaseStageCall.objects.update_or_create(
        project=project,
        external_id=external_id,
        call_key=call_key,
        defaults={
            'payload_hash': payload_hash,
            'response': outcome.as_payload(),
        },
    )


def apply_release_stage(*, project, attributes, call_key=''):
    """Принять этап по шагам §5.3 и вернуть итог.

    Порядок: валидация области (С12, шаг 4) — **до** любой записи, затем
    повтор по реестру (§7.3), затем запись этапа (шаг 2) с поэлементным
    приёмом вех (шаг 3, строки ``spine_release_stage_milestone``), затем
    группировка циклов (шаг 5, ``waves.domain.release_stage_grouping``) и
    регистрация версии в реестре (шаг 6) — всё в одной транзакции.

    Шаг 5 выполняется **только здесь** (В4): отдельного пересчёта вне приёма
    контракт не вводит. Он не выполняется при ``duplicate`` (метод выходит
    раньше записи) и при отказе конверта/области/реестра (ноль записи, §5.3);
    при ``partial`` по вехам — выполняется: запись этапа состоялась.

    Повтор по ``Idempotency-Key`` проверяется **первым** среди повторов: повтор
    ``partial``-приёма обязан вернуть прежний ``rejected[]``, а не ``duplicate``
    с пустым перечнем (§7.3).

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

        # §7.3: повтор того же ``Idempotency-Key`` — отдать тот же сохранённый
        # ответ, включая ``partial`` с его ``rejected[]``. Стоит до ветки
        # ``duplicate``: иначе повтор ``partial`` вернул бы ``duplicate`` без
        # перечня отклонённых вех.
        replayed = replay_release_stage_call(
            project=project,
            external_id=external_id,
            call_key=call_key,
            payload_hash=payload_hash,
        )
        if replayed is not None:
            return replayed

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
                'этап %r проекта %s: повтор того же факта — %s',
                external_id, project.code,
                STATUS_PARTIAL if merge.rejected else STATUS_DUPLICATE,
            )
            duplicate = ReleaseStageOutcome(
                # Факт не изменился, но элементы конверта отклонены — ответ
                # обязан их назвать (§5.3 шаг 6): ГИП по ``rejected[]`` чинит
                # заявку. Молчаливый ``duplicate`` с пустым перечнем — ровно
                # тот дефект, из-за которого повтор ``partial`` терял
                # отклонённые вехи (M-1/M-3 аудита С4+С12).
                status=STATUS_PARTIAL if merge.rejected else STATUS_DUPLICATE,
                accepted=0,
                # Счётчик повтора считается по **активным** вехам: отменённая
                # веха — состояние строки, а не принятый элемент конверта.
                duplicates=merge.active_count,
                payload_version=active.payload_version,
                rejected=merge.rejected,
                warnings=scope_warnings(archived_codes),
                archived_section_codes=archived_codes,
                section_scope=scope,
            )
            _remember_release_stage_call(
                project=project,
                external_id=external_id,
                call_key=call_key,
                payload_hash=payload_hash,
                outcome=duplicate,
            )
            return duplicate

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

        # Шаг 5 (§5.3): группировка циклов. Стоит после всех проверок повтора
        # (при ``duplicate`` и повторе ``Idempotency-Key`` метод выходит
        # раньше — привязки не пересчитываются) и внутри транзакции приёма:
        # отказ реестра ниже откатывает привязки вместе с этапом и вехами,
        # ``partial`` по вехам шаг 5 не отменяет — запись этапа состоялась.
        # Рамка — плановые даты конверта (В1: нет дат — группировки нет, но
        # замечание в ответе и запись в журнал).
        grouping = group_waves(
            project=project,
            external_id=external_id,
            status=attributes['status'],
            planned_start_date=attributes['planned_start_date'],
            planned_end_date=attributes['planned_end_date'],
            section_scope=scope,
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
            '(принято %s, повторов %s, отклонено %s; строк: +%s ~%s −%s); '
            'циклов отнесено %s, отвязано %s',
            external_id, project.code, attributes['stage'],
            attributes['status'], payload_version, len(merge.milestones),
            merge.accepted, merge.duplicates, len(merge.rejected),
            written['created'], written['updated'], written['cancelled'],
            grouping.grouped_count, grouping.detached_count,
        )

        outcome = ReleaseStageOutcome(
            status=merge.status,
            accepted=merge.accepted,
            duplicates=merge.duplicates,
            payload_version=payload_version,
            rejected=merge.rejected,
            # Замечания приёма: архивный раздел в области (С12, §5.2.1) и
            # «рамка не задана — циклы не отнесены» (В1, шаг 5).
            warnings=scope_warnings(archived_codes) + grouping.warning_list(),
            archived_section_codes=archived_codes,
            section_scope=scope,
        )
        # Журнал ответов по ключу (§7.3) — в той же транзакции: отказ реестра
        # выше не оставляет ни записи ответа, ни этапа.
        _remember_release_stage_call(
            project=project,
            external_id=external_id,
            call_key=call_key,
            payload_hash=payload_hash,
            outcome=outcome,
        )

    return outcome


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
    'CALL_REPLAY_WINDOW',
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
    'replay_release_stage_call',
    'validate_section_scope',
]
