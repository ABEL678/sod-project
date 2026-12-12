"""Задание сверху: разовое исключение из «правды СОД» (§3.7 контракта).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5: §1.4 (задание —
не поток), §3.7 (атрибуты, шаги 1–6, пометка «задано ГИП», повтор), §7.1–7.3
(идемпотентность и реестр). Модуль держит **всю** доменную логику входящего
маршрута ``POST /api/v1/projects/{code}/assignments/sync/`` (пакет С14):
маршрут и конверт ошибок — ``external_api``, здесь — правила и запись.

Что такое задание (§3.7): единственный вход, в котором ГИП меняет данные
проекта, являющиеся правдой СОД. Задание — не поток: после применения значение
живёт по правилам СОД, помечается признаком «задано ГИП», уходит в ГИП
обычным pull'ом (К0-a) и больше задания не требует. Один вызов — ровно один
объект: тип объекта проекта **или** один раздел/марка.

Порядок шагов §3.7 в терминах этого модуля (``project`` уже найден и принадлежит
компании токена — изоляция проекта выполняется в роуте, иначе чужой проект
давал бы ``403`` вместо честного ``404 not_found``):

===============================================  ==============================
вход                                               ответ
===============================================  ==============================
тело/атрибуты не проходят правила (шаг 1)          :class:`AssignmentRejected`
                                                   (``422 payload_rejected``)
нет ``reason`` (шаг 1)                             :class:`AssignmentReasonRequired`
                                                   (``422``, ``reason_required``)
тот же ``external_id`` + тот же хеш факта          ``duplicate``, записи нет
тот же ``external_id``, другой хеш факта           :class:`ExternalIdConflict`
                                                   (``409 idempotency_conflict``)
значение в СОД уже задано и отличается (шаг 3)     :class:`AssignmentValueAlreadySet`
                                                   (``409``, ``value_already_set``)
значение в СОД уже такое же (шаг 4)                ``duplicate``, записи нет
значения нет (шаг 2) → применяем (шаг 5)           ``ok`` + запись в реестр (шаг 6)
===============================================  ==============================

**Почему проверка реестра идёт до применимости.** Повтор задания — это тот же
``external_id``; его судьбу решает §7.3, а не §3.7 шаг 4. Иначе повтор того же
тела с изменённым ``reason`` вернул бы ``duplicate`` («значение уже такое же»),
хотя факт задания другой, и журнал заданий молча потерял бы расхождение.

**Что считается «фактом» задания.** Канонический JSON восьми атрибутов §3.7
(``external_id``, ``project_code``, ``kind``, ``value``, ``name``, ``reason``,
``initiator_label``, ``assigned_at``, ``payload_version``) — по §7.1 версия
факта ``<schema>.<sha256(canonical_json)[:12]>``. В реестр ``spine_external_id``
задание пишется строкой ``object_type="assignment"`` и ``object_id`` = PK
**проекта**: задание применяется к проекту, а не к отдельной сущности (§7.2),
поэтому отдельной таблицы журнала нет — история читается
``list_external_ids(object_type="assignment")``.

**``payload_version`` в теле — имя схемы, а не версия факта.** Таблица
атрибутов §3.7 требует ровно ``k6-assignment-v1``; версия факта считается
сервисом (иначе приёмник сам объявлял бы версию факта, который ещё не applied).
Незнакомая схема — ``422 payload_rejected``: «схема не поддержана» (§2.3).

**Пометка «задано ГИП»** ставится только на пути применения: у проекта
``object_type_source="gip"`` (§3.1), у раздела ``origin="assigned"`` +
``assigned_by_label`` / ``assigned_at`` (§3.2). Ручная правка значения в СОД
снимает признак — это делают ``update_project`` (тип объекта) и
``rename_section`` (раздел), а не этот модуль.
"""

import hashlib
import logging
import re
from dataclasses import dataclass

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from storage.domain.models import Project, Section
from storage.domain.services.common import generate_gost_code
from storage.domain.services.spine_external_ids import (
    STATUS_DUPLICATE,
    STATUS_OK,
    ExternalIdConflict,
    get_external_id,
    list_external_ids,
    register_external_id,
)
from storage.domain.services.spine_sections import canonical_json, iso_z
from storage.domain.project_templates import canonical_mark
from storage.domain.spine_models import SpineExternalId

logger = logging.getLogger(__name__)

# Имя схемы задания (§3.7, «Транспорт»; утверждено вместе с пакетом С14).
SCHEMA_ASSIGNMENT = 'k6-assignment-v1'

# Сторона, присвоившая ``external_id``: ``gip-assign-<hex16>`` присваивает
# ГИП, а ГИП в терминах §7.1 — ``assistant``.
SOURCE_ASSISTANT = 'assistant'

KIND_OBJECT_TYPE = 'object_type'
KIND_SECTION = 'section'
KINDS = (KIND_OBJECT_TYPE, KIND_SECTION)

# ``details.reason`` конверта ошибок (§2.3): значения зафиксированы §3.7.
REASON_REQUIRED = 'reason_required'
VALUE_ALREADY_SET = 'value_already_set'

# Границы атрибутов §3.7 дословно.
EXTERNAL_ID_MAX_LENGTH = 100
VALUE_MAX_LENGTH = 20
NAME_MAX_LENGTH = 255
REASON_MAX_LENGTH = 500
INITIATOR_LABEL_MAX_LENGTH = 255

# Код раздела/марки для ``kind="section"``: ``^[A-Za-zА-Яа-я0-9_\-]+$`` (§3.7).
SECTION_CODE_RE = re.compile(r'^[A-Za-zА-Яа-я0-9_\-]+$')


class AssignmentRejected(ValueError):
    """Вход не соответствует атрибутам §3.7 → ``422 payload_rejected``."""


class AssignmentReasonRequired(AssignmentRejected):
    """Нет обоснования задания → ``422``, ``details.reason="reason_required"``.

    Отдельный класс, а не флаг: §3.7 различает «схема не сошлась» и «нет
    обоснования» разными ``details.reason``, и маршрут обязан отдать именно
    второй — иначе ГИП не отличит отказ формы от отказа домена.
    """


class AssignmentValueAlreadySet(ValueError):
    """Значение в СОД уже задано и отличается → ``409``, ``value_already_set``.

    Расхождение разбирает человек: СОД свою правду не перезаписывает, даже
    если задание пришло от ГИП (§3.7 шаг 3).
    """

    def __init__(self, message, *, current_value=''):
        super().__init__(message)
        self.current_value = current_value


@dataclass(frozen=True)
class AssignmentOutcome:
    """Итог задания: статус §7.3 и применённое значение (§3.7 шаг 6).

    ``payload_version`` у ``ok`` и у ``duplicate`` по шагу 4 — версия
    **предъявленного** факта (в реестре записи нет, СОД такой версии не
    выдавала), у ``duplicate`` по §7.3 — версия активной строки реестра. Обе
    ветки отвечают ``200 {status:"duplicate"}``; различие осознанное и
    зафиксировано здесь, чтобы клиент не считал вторую версию «версией СОД»
    (INFO-1 аудита С14).
    """

    status: str
    kind: str
    applied_value: str
    payload_version: str

    @property
    def accepted(self):
        """Была ли запись: ``False`` только у ``duplicate`` (§3.7 шаг 4)."""
        return self.status == STATUS_OK


def _text(name, value, limit, *, allow_blank=False):
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise AssignmentRejected(f'{name}: ожидалась строка')
    value = value.strip()
    if not value:
        if allow_blank:
            return ''
        raise AssignmentRejected(f'{name}: пустое значение')
    if len(value) > limit:
        raise AssignmentRejected(
            f'{name}: длина {len(value)} больше {limit} (§3.7)'
        )
    return value


def clean_assignment_input(
    *,
    kind,
    value,
    name='',
    reason='',
    initiator_label='',
    assigned_at=None,
    payload_version=SCHEMA_ASSIGNMENT,
):
    """Проверка атрибутов задания по таблице §3.7 (шаг 1).

    Единая точка правил: её же вызывает сериализатор маршрута, поэтому отказ
    формы и отказ домена не могут разойтись. Возвращает нормализованный словарь
    атрибутов (значения обрезаны по краям, ``name`` — только у раздела).
    """
    if payload_version != SCHEMA_ASSIGNMENT:
        raise AssignmentRejected(
            f'payload_version: схема {payload_version!r} не поддержана, '
            f'ожидалась {SCHEMA_ASSIGNMENT!r} (§2.3)'
        )
    if kind not in KINDS:
        raise AssignmentRejected(
            f'kind: {kind!r} вне перечня §3.7 ({", ".join(KINDS)})'
        )
    value = _text('value', value, VALUE_MAX_LENGTH)
    if kind == KIND_OBJECT_TYPE:
        allowed = {code for code, _ in Project.OBJECT_TYPE_CHOICES}
        if value not in allowed:
            raise AssignmentRejected(
                f'value: {value!r} нет в перечне типов объекта '
                f'({", ".join(sorted(allowed))}) — §3.7'
            )
        return {
            'kind': kind,
            'value': value,
            'name': '',
            'reason': _reason(reason),
            'initiator_label': _initiator_label(initiator_label),
            'assigned_at': _assigned_at(assigned_at),
            'payload_version': payload_version,
        }

    # kind == 'section': код по §3.7 и обязательное наименование по нормативу.
    if not SECTION_CODE_RE.match(value):
        raise AssignmentRejected(
            'value: код раздела должен соответствовать '
            '^[A-Za-zА-Яа-я0-9_\\-]+$ (§3.7)'
        )
    return {
        'kind': kind,
        'value': value,
        'name': _text('name', name, NAME_MAX_LENGTH),
        'reason': _reason(reason),
        'initiator_label': _initiator_label(initiator_label),
        'assigned_at': _assigned_at(assigned_at),
        'payload_version': payload_version,
    }


def _reason(reason):
    """Обоснование задания — обязательный атрибут §3.7."""
    reason = reason if isinstance(reason, str) else ''
    if not reason.strip():
        raise AssignmentReasonRequired(
            'reason: обоснование задания обязательно (§3.7 шаг 1)'
        )
    return _text('reason', reason, REASON_MAX_LENGTH)


def _initiator_label(label):
    """Инициатор — отображаемое имя, не UUID (§3.7)."""
    return _text('initiator_label', label, INITIATOR_LABEL_MAX_LENGTH)


def _assigned_at(moment):
    if moment is None:
        raise AssignmentRejected('assigned_at: момент задания обязателен (§3.7)')
    if timezone.is_naive(moment):
        raise AssignmentRejected(
            'assigned_at: ожидался момент с часовым поясом (§2 — ISO-8601 UTC)'
        )
    return moment


def build_assignment_fact(
    *,
    project_code,
    external_id,
    attributes,
):
    """Канонический факт задания: восемь атрибутов §3.7 и его версия (§7.1)."""
    fact = {
        'external_id': external_id,
        'project_code': project_code,
        'kind': attributes['kind'],
        'value': attributes['value'],
        # У типа объекта наименования нет: поле остаётся в факте, но ``null``,
        # иначе ``object_type`` и ``section`` с пустым именем давали бы один
        # хеш при разных фактах.
        'name': attributes['name'] or None,
        'reason': attributes['reason'],
        'initiator_label': attributes['initiator_label'],
        'assigned_at': iso_z(attributes['assigned_at']),
        'payload_version': attributes['payload_version'],
    }
    payload_hash = hashlib.sha256(
        canonical_json(fact).encode('utf-8'),
    ).hexdigest()
    payload_version = f"{attributes['payload_version']}.{payload_hash[:12]}"
    return fact, payload_hash, payload_version


def _apply_object_type(project, value):
    """Шаг 5 для ``kind="object_type"``: значение + пометка ``gip`` (§3.1)."""
    project.object_type = value
    project.object_type_source = Project.OBJECT_TYPE_SOURCE_GIP
    project.save(update_fields=['object_type', 'object_type_source'])


def _apply_section(project, *, code, name, initiator_label, assigned_at):
    """Шаг 5 для ``kind="section"``: раздел с ``origin="assigned"`` (§3.2).

    Раздел заводится последним в проекте: ``order`` = максимум + 1. Порядок
    подразделов и пересборка пресета заданием не выполняются — задание
    добавляет один раздел и не переписывает состав (§3.7 «чего задание не
    делает»). Шифр и марка считаются теми же правилами, что и при ручном
    создании (``generate_gost_code`` / ``canonical_mark``), поэтому строка
    снимка К0-a выглядит как обычная.

    Подразделы заданием не создаются: ``parent_code`` не выставляется, поэтому
    код вида ``ИОС7`` станет строкой **верхнего** уровня. §3.7 говорит о
    «разделе/марке» и подразделы не регулирует (§3.2 знает ``parent_code``);
    поведение зафиксировано здесь как осознанное (INFO-3 аудита С14).
    """
    max_order = Section.objects.filter(project=project).aggregate(
        Max('order'),
    )['order__max']
    return Section.objects.create(
        project=project,
        code=code,
        full_code=generate_gost_code(project.base_code, code),
        name=name,
        order=int(max_order or 0) + 1,
        origin=Section.ORIGIN_ASSIGNED,
        assigned_by_label=initiator_label,
        assigned_at=assigned_at,
        state=Section.STATE_ACTIVE,
        canonical_mark=canonical_mark(code),
    )


def apply_assignment(
    *,
    project,
    external_id,
    kind,
    value,
    name='',
    reason='',
    initiator_label='',
    assigned_at=None,
    payload_version=SCHEMA_ASSIGNMENT,
    call_key='',
):
    """Применить задание сверху по шагам §3.7 и вернуть итог.

    Границы транзакции: блокировка строки проекта (как в реестре) плюс
    применение значения и запись в реестр — **одна** транзакция. Иначе отказ
    реестра оставлял бы применённое значение без следа в журнале заданий, а
    параллельные задания одному проекту могли бы оба увидеть «значения нет».
    """
    if project is None or getattr(project, 'pk', None) is None:
        raise AssignmentRejected('project: не указан проект')
    external_id = _text(
        'external_id', external_id, EXTERNAL_ID_MAX_LENGTH,
    )
    attributes = clean_assignment_input(
        kind=kind,
        value=value,
        name=name,
        reason=reason,
        initiator_label=initiator_label,
        assigned_at=assigned_at,
        payload_version=payload_version,
    )
    fact, payload_hash, fact_version = build_assignment_fact(
        project_code=project.code,
        external_id=external_id,
        attributes=attributes,
    )
    value = attributes['value']

    with transaction.atomic():
        # Строка проекта сериализует задания в его пределах: два параллельных
        # задания не могут одновременно увидеть «значения нет» (§3.7 шаг 2).
        locked = Project.objects.select_for_update().get(pk=project.pk)

        # Повтор по идентификатору задания (§7.3) — до проверки применимости.
        existing = get_external_id(
            project=project,
            source=SOURCE_ASSISTANT,
            external_id=external_id,
        )
        if existing is not None:
            if existing.payload_hash == payload_hash:
                logger.info(
                    'задание %r проекта %s: повтор того же факта — duplicate',
                    external_id, project.code,
                )
                return AssignmentOutcome(
                    STATUS_DUPLICATE, kind, value, existing.payload_version,
                )
            # Факт задания неизменяем: тот же ``external_id`` с другим
            # содержимым — конфликт версии, а не новое задание (§7.3).
            raise ExternalIdConflict(
                f'задание {external_id!r} уже зарегистрировано с другим '
                f'payload_hash (версия {existing.payload_version})'
            )

        # Шаги 2–4: применимость и «уже такое же».
        if kind == KIND_OBJECT_TYPE:
            current = (locked.object_type or '').strip()
            if current:
                if current == value:
                    return AssignmentOutcome(
                        STATUS_DUPLICATE, kind, value, fact_version,
                    )
                raise AssignmentValueAlreadySet(
                    f'тип объекта проекта {project.code} уже задан '
                    f'({current!r}) и отличается от {value!r}',
                    current_value=current,
                )
            _apply_object_type(locked, value)
        else:
            # ``state`` намеренно не фильтруется: §3.7 шаг 2 говорит «только
            # если кода нет **в проекте**», а архивный раздел (§3.5 — «архив
            # вместо удаления») код в проекте сохраняет. Поэтому архивный код
            # даёт ``409 value_already_set``, а не второй раздел с тем же
            # кодом; решение закреплено тестом (MINOR-4 аудита С14).
            existing_section = Section.objects.filter(
                project=project, code=value,
            ).first()
            if existing_section is not None:
                if (existing_section.name or '').strip() == attributes['name']:
                    return AssignmentOutcome(
                        STATUS_DUPLICATE, kind, value, fact_version,
                    )
                raise AssignmentValueAlreadySet(
                    f'раздел {value!r} в проекте {project.code} уже есть с '
                    f'другим наименованием ({existing_section.name!r})',
                    current_value=existing_section.name,
                )
            _apply_section(
                locked,
                code=value,
                name=attributes['name'],
                initiator_label=attributes['initiator_label'],
                assigned_at=attributes['assigned_at'],
            )

        # Шаг 6: регистрация в реестре как ``assignment`` (§7.2).
        register_external_id(
            project=project,
            source=SOURCE_ASSISTANT,
            external_id=external_id,
            object_type=SpineExternalId.ObjectType.ASSIGNMENT,
            object_id=str(project.pk),
            payload_version=fact_version,
            payload_hash=payload_hash,
            call_key=call_key or '',
        )
        logger.info(
            'задание %r применено к проекту %s: %s=%r, версия %s',
            external_id, project.code, kind, value, fact_version,
        )

    return AssignmentOutcome(STATUS_OK, kind, value, fact_version)


def list_assignments(project):
    """Журнал заданий проекта из реестра (§7.2): ``object_type="assignment"``."""
    return list_external_ids(
        project=project,
        object_type=SpineExternalId.ObjectType.ASSIGNMENT,
    )
