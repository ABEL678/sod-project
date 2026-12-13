"""К1 вниз: приём состава работ и оценок нормо-часов (ГИП → СОД, §1.1, §13).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.6:

* §1.1 — состав работ и оценки нормо-часов: источник — ГИП (``BacklogItem``),
  приёмник — СОД, ключ обмена — ``external_id`` ГИП, границы — «по проекту»;
* §3.5 и §13 (строка «К1 вниз») — ``section_code`` валидируется по **актуальному
  составу К0-a**, и ошибка по коду — **отклонение одного элемента пакета**, а не
  ``422``/``409`` на весь конверт: «приём поэлементный,
  ``accepted/duplicates/rejected``; ``section_code`` валидируется по К0-a;
  реестр заполняется»;
* §7.1–7.3 — версия факта (``<schema>.<sha256(canonical_json факта)[:12]>``),
  реестр ``spine_external_id`` и поведение при повторе;
* §2.3 — единый конверт ошибок и правило «честного отсутствия»: пустой успешный
  ответ не используется (П3).

Модуль держит **всю** доменную логику маршрута
``POST /api/v1/projects/{code}/backlog/sync/`` (схема ``k1-backlog-v1``):
маршрут, сериализатор и конверт ошибок — ``external_api``, здесь — правила,
запись и отказы.

**Модели состава работ в СОД до этого пакета не было вовсе** (проверено по
``storage/domain/models.py`` и ``storage/domain/spine_models.py``: ни
``BacklogItem``, ни ``WorkItem``, ни ``Estimate``). Источник состава работ —
ГИП (§1.1), поэтому приём — не «маршрут поверх модели», а новый приём с новым
хранилищем :class:`storage.domain.spine_models.SpineBacklogItem`.

Порядок приёма в терминах модуля (``project`` уже найден и принадлежит компании
токена — изоляцию выполняет маршрут, иначе чужой проект давал бы ``403`` вместо
честного ``404 not_found``):

==============================================  ============================
вход                                             ответ
==============================================  ============================
схема не ``k1-backlog-v1``                        :class:`BacklogRejected`
                                                 (``422 payload_rejected``)
``items: []`` (П3 — пустой успех запрещён)        :class:`BacklogEmptyItems`
                                                 (``422``, ``empty_items``)
элемент не проходит форму (нет ``external_id``,   элемент в ``rejected[]``
``formulation``, плохая оценка, приоритет вне     (``partial``), остальные
1–5, испорченный ``implementation_plan``)         принимаются
``external_id`` повторён внутри пакета (§1.2)     первое вхождение
                                                 принимается, каждое
                                                 следующее — в ``rejected[]``
                                                 (``idempotency_conflict``)
``section_code`` нет в актуальном составе К0-a    элемент в ``rejected[]``
(§3.5)                                            (``unknown_section_code``)
``section_code`` архивного раздела (§3.5)         ``200``, элемент принимается,
                                                 ``details.warnings`` —
                                                 ``archived_section_code``
тот же ``external_id`` + тот же хеш факта         ``duplicates++``, записи нет
тот же ``external_id`` + новый хеш                новая версия: строка
                                                 обновляется, в реестре
                                                 прежняя строка закрывается
версия уже виденного, но закрытого факта          элемент в ``rejected[]``
(откат, §7.1)                                     (``version_rollback``)
``external_id`` уже связан с другим объектом      элемент в ``rejected[]``
(§7.1)                                            (``object_mismatch``)
все элементы приняты/повторены                    ``ok`` либо ``duplicate``
часть отклонена                                   ``partial`` + принятые
                                                 элементы записаны
==============================================  ============================

**Атомарность.** Принятые элементы, строки хранилища и регистрация версий в
реестре идут в **одной** транзакции (§7.2). Отклонение одного элемента не
отменяет остальные (§3.5): внутри транзакции запись каждого элемента обёрнута
собственным savepoint, поэтому отказ реестра по одному элементу откатывает
только его строку, а не весь пакет. Отказ **конверта** (схема, пустой ``items``)
случается до открытия транзакции — «ноль записи» на нём выполняется тем, что
запись не начиналась.

**Почему конфликты реестра — по элементу, а не ``409`` на конверт.** §7.3
описывает коды ответа для приёма, где единица обмена — объект (К2, К6). К1
явно поэлементен (§13), и «один плохой элемент не отбрасывает пакет» — правило
§3.5, сформулированное для ``section_code``, но вытекающее из неделимости
единицы обмена: конверт К1 несёт **набор независимых** элементов, а не одно
решение. Поэтому конфликт версии/личности по элементу попадает в ``rejected[]``
с ``details.reason``, а остальные элементы принимаются. Это **выбор приёмника**
(контракт код ответа на конфликт версии отдельного элемента К1 прямо не
называет) — вопрос вынесен в записку ``_analysis/sod_k1_backlog.md``.

**Повтор и идемпотентность (§7.3).** Ключ идемпотентности читается и пишется в
``spine_external_id.call_key`` (диагностика, §7.2). Отдельного журнала ответов,
как у К2 (``spine_release_stage_call``), здесь нет и он не нужен: ответ К1
**выводится из тела запроса и из реестра**, поэтому повтор того же тела в окне
24 ч даёт тот же ``200`` — те же ``duplicates`` и тот же ``rejected[]``
(перечень отклонённых элементов вычисляется из самого конверта, а не хранится).
Исключение — состав проекта: если раздел завели после первого отказа, повтор
даст ``accepted`` вместо ``rejected``; это изменение **факта** СОД, а не потеря
ответа.

**``payload_version`` в теле — имя схемы, а не версия факта (§5.2 аналогия).**
Версию факта считает СОД (``<schema>.<sha256(canonical_json факта)[:12]>``,
§7.1) — и по элементу, и по конверту целиком: ``payload_version`` ответа — это
версия **набора** принятых фактов, чтобы ГИП видел, что именно СОД приняла.

**Что считается фактом элемента.** Канонический JSON реквизитов конверта ГИП
(сверено с отправителем ``spine_sync_service._element_payload`` в репозитории
``gip-assistant``): ``external_id``, ``section_code``, ``formulation``,
``estimate_norm_hours`` (строка с двумя знаками), ``priority``,
``order_index``, ``state``, ``implementation_plan``. Поля наблюдения
(``created_at``/``updated_at``) в хеш не входят. ``release_stage_external_id``
в факт **элемента** не входит: это реквизит размещения из конверта, этап
принимается отдельным потоком (К2), и его смена не делает элемент другим
фактом.
"""

import hashlib
import logging
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from django.db import transaction

from storage.domain.models import Project, Section
from storage.domain.spine_models import SpineBacklogItem, SpineExternalId
from storage.domain.services.spine_external_ids import (
    ExternalIdConflict,
    ExternalIdObjectMismatch,
    ExternalIdRegistryError,
    ExternalIdVersionRollback,
    get_external_id,
    register_external_id,
)
from storage.domain.services.spine_sections import canonical_json

logger = logging.getLogger(__name__)

# Имя схемы К1 вниз (§4 контракта, строка «К1 вниз»).
SCHEMA_BACKLOG = 'k1-backlog-v1'

# Сторона, присвоившая ``external_id``: ``gip-backlog-<hex16>`` присваивает
# ГИП, а ГИП в терминах §7.1 — ``assistant``.
SOURCE_ASSISTANT = 'assistant'

# Статусы ответа §13/§7.3 (``ok`` | ``duplicate``) и §3.5 (``partial`` —
# часть элементов отклонена, остальные приняты).
STATUS_OK = 'ok'
STATUS_DUPLICATE = 'duplicate'
STATUS_PARTIAL = 'partial'

# ``details.reason`` конверта §2.3, которые ставятся **по элементу**.
REASON_UNKNOWN_SECTION_CODE = 'unknown_section_code'
REASON_PAYLOAD_REJECTED = 'payload_rejected'
REASON_IDEMPOTENCY_CONFLICT = 'idempotency_conflict'
REASON_VERSION_ROLLBACK = 'version_rollback'
REASON_OBJECT_MISMATCH = 'object_mismatch'

# ``details.reason`` конверта на отказ **всего** конверта (П3, §2.3).
REASON_EMPTY_ITEMS = 'empty_items'

# Замечание приёма (§5.2.1 аналогия для §3.5): архивный раздел — не отказ.
WARNING_ARCHIVED_SECTION = 'archived_section_code'

# Границы полей — по ширине полей хранилища и конверта ГИП.
EXTERNAL_ID_MAX_LENGTH = 100
SECTION_CODE_MAX_LENGTH = 20
# ``formulation``: 1000, а не 500 (правка по аудиту B2). Правда о составе работ —
# ГИП (§1.1), а его собственный предел — 1000: API
# ``application/dto/spine.py::BacklogItemCreate`` (``max_length=1000``) и поле
# модели ``adapters/db/models/backlog_item.py`` (``String(1000)``). Предел 500 у
# приёмника означал бы **вечный** отказ на легальных данных ГИП (§3.5: отказ
# элемента, но отправитель отклонённые элементы не перечитывает), поэтому
# принимающая граница приведена к границе источника истины. Граница подлежит
# закреплению в контракте (ревизия 2.7, вопрос 1 записки
# ``_analysis/sod_k1_backlog.md``).
FORMULATION_MAX_LENGTH = 1000
STATE_MAX_LENGTH = 20
RELEASE_STAGE_EXTERNAL_ID_MAX_LENGTH = 100
# Длина одного критерия готовности (DoD) из ``implementation_plan`` — **отдельная**
# граница, а не ``FORMULATION_MAX_LENGTH`` (правка по аудиту I4): у отправителя
# длина критерия не ограничена вовсе (JSONB ``list[str]``), в контракте предел не
# назван. Приёмник ограничивает её ради воспроизводимости контракта приёма;
# значение выбрано равным пределу формулировки, чтобы правка одного предела не
# меняла смысл другого молча. Вопрос — на ревизию 2.7.
DOD_CRITERION_MAX_LENGTH = 1000
# ``estimate_norm_hours`` — ``DecimalField(max_digits=10, decimal_places=2)``:
# предел целой части 10 - 2 = 8 разрядов, дробная часть — ровно два знака.
ESTIMATE_MAX_INTEGER_DIGITS = 8
ESTIMATE_DECIMAL_PLACES = 2
# Приоритет — 1–5 (контракт ГИП: ``BacklogItem.priority``).
PRIORITY_MIN = 1
PRIORITY_MAX = 5

PLAN_DATE_FIELDS = ('plan_start_date', 'plan_end_date')
PLAN_FIELDS = ('plan_start_date', 'plan_end_date', 'man_hours', 'dod_criteria')


class BacklogRejected(ValueError):
    """Конверт К1 не принят целиком (``422 payload_rejected``, §2.3)."""


class BacklogEmptyItems(BacklogRejected):
    """``items`` пуст: пустой успешный ответ запрещён (П3, §2.3)."""

    reason = REASON_EMPTY_ITEMS


class BacklogItemRejected(ValueError):
    """Один элемент конверта не принят; остальные принимаются (§3.5).

    ``reason`` — значение ``details.reason`` в строке ``rejected[]``: перечень
    §2.3, уточнённый для поэлементного приёма (``unknown_section_code``,
    ``payload_rejected``, ``idempotency_conflict``, ``version_rollback``,
    ``object_mismatch``).
    """

    def __init__(self, message, reason=REASON_PAYLOAD_REJECTED):
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class BacklogOutcome:
    """Итог приёма К1: счётчики §13 и перечень отклонённых элементов."""

    status: str
    accepted: int
    duplicates: int
    rejected: list
    payload_version: str
    warnings: list = field(default_factory=list)
    archived_section_codes: list = field(default_factory=list)
    release_stage_external_id: str = ''

    def as_payload(self):
        """Тело ответа ``200`` (§13: ``accepted/duplicates/rejected``)."""
        return {
            'status': self.status,
            'accepted': self.accepted,
            'duplicates': self.duplicates,
            'rejected': list(self.rejected),
            'payload_version': self.payload_version,
            'details': {
                'warnings': list(self.warnings),
                'archived_section_codes': list(self.archived_section_codes),
                'release_stage_external_id': self.release_stage_external_id,
            },
        }


def _text(name, value, limit, *, allow_blank=False):
    """Непустая строка в пределах поля конверта; ``None`` — это пусто."""
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise BacklogItemRejected(f'{name}: ожидалась строка')
    value = value.strip()
    if not value:
        if allow_blank:
            return ''
        raise BacklogItemRejected(f'{name}: пустое значение')
    if len(value) > limit:
        raise BacklogItemRejected(
            f'{name}: длина {len(value)} больше {limit} (§1.1)'
        )
    return value


def _estimate(value):
    """``estimate_norm_hours`` — Decimal ≥ 0, ровно ≤ 2 знака после точки.

    ГИП отправляет строку (``str(Decimal(...))``): float здесь значил бы
    двоичную погрешность в нормо-часах, а ``None``/пустая строка — «оценки
    нет», хотя оценка — обязательный реквизит элемента (§1.1). Отказ по
    элементу, а не по конверту.
    """
    if value is None or value == '':
        raise BacklogItemRejected('estimate_norm_hours: оценка обязательна (§1.1)')
    if isinstance(value, bool):
        raise BacklogItemRejected('estimate_norm_hours: ожидалось число')
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise BacklogItemRejected(
            'estimate_norm_hours: ожидалось число нормо-часов'
        ) from None
    if not number.is_finite():
        raise BacklogItemRejected('estimate_norm_hours: ожидалось конечное число')
    if number < 0:
        raise BacklogItemRejected('estimate_norm_hours: отрицательная оценка')
    exponent = number.as_tuple().exponent
    if exponent < -ESTIMATE_DECIMAL_PLACES:
        raise BacklogItemRejected(
            f'estimate_norm_hours: больше {ESTIMATE_DECIMAL_PLACES} знаков '
            f'после точки'
        )
    number = number.quantize(Decimal(1).scaleb(-ESTIMATE_DECIMAL_PLACES))
    if len(str(int(number)).lstrip('-')) > ESTIMATE_MAX_INTEGER_DIGITS:
        raise BacklogItemRejected(
            f'estimate_norm_hours: целая часть больше '
            f'{ESTIMATE_MAX_INTEGER_DIGITS} разрядов'
        )
    return number


def _priority(value):
    """Приоритет 1–5 (``BacklogItem.priority`` в ГИП)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise BacklogItemRejected('priority: ожидалось целое 1–5')
    if not PRIORITY_MIN <= value <= PRIORITY_MAX:
        raise BacklogItemRejected(
            f'priority: {value} вне перечня {PRIORITY_MIN}–{PRIORITY_MAX}'
        )
    return value


def _order_index(value):
    """Порядок в составе: неотрицательное целое, по умолчанию 0."""
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int):
        raise BacklogItemRejected('order_index: ожидалось целое')
    if value < 0:
        raise BacklogItemRejected('order_index: отрицательное значение')
    return value


def _implementation_plan(value):
    """Необязательный блок конверта: план решения по элементу.

    Принимается **как пришёл** (нормализуется только структура): это
    реквизит ГИП, а не модель СОД, и заводить под него поля значило бы
    повторять чужую модель. Структура проверяется по перечню полей конверта
    (``plan_start_date``, ``plan_end_date``, ``man_hours``, ``dod_criteria``),
    потому что «любой JSON» сделал бы версию факта невоспроизводимой.
    """
    if value is None:
        return None
    if not isinstance(value, dict):
        raise BacklogItemRejected('implementation_plan: ожидался объект')
    unknown = sorted(set(value) - set(PLAN_FIELDS))
    if unknown:
        raise BacklogItemRejected(
            'implementation_plan: неизвестные поля ' + ', '.join(unknown)
        )
    plan = {}
    for name in PLAN_DATE_FIELDS:
        moment = value.get(name)
        plan[name] = _text(name, moment, 10) if moment else None
    man_hours = value.get('man_hours')
    plan['man_hours'] = str(_estimate(man_hours)) if man_hours is not None else None
    dod = value.get('dod_criteria')
    if dod is None:
        plan['dod_criteria'] = []
    elif isinstance(dod, (list, tuple)):
        # Номер критерия в причине: длина — единственная проверка списка, и без
        # позиции ГИПу пришлось бы искать длинную строку самому (I4).
        plan['dod_criteria'] = [
            _text(f'dod_criteria[{position}]', item, DOD_CRITERION_MAX_LENGTH)
            for position, item in enumerate(dod)
        ]
    else:
        raise BacklogItemRejected('implementation_plan.dod_criteria: ожидался список')
    return plan


def clean_item_input(item):
    """Один элемент ``items[]`` по полям конверта ГИП (§1.1).

    Возвращает нормализованный словарь; отказ всегда
    :class:`BacklogItemRejected` — элемент уходит в ``rejected[]``, конверт
    продолжает приниматься (§3.5).
    """
    if not isinstance(item, dict):
        raise BacklogItemRejected('элемент: ожидался объект')
    estimate = _estimate(item.get('estimate_norm_hours'))
    return {
        'external_id': _text(
            'external_id', item.get('external_id'), EXTERNAL_ID_MAX_LENGTH,
        ),
        'section_code': _text(
            'section_code', item.get('section_code'), SECTION_CODE_MAX_LENGTH,
        ),
        'formulation': _text(
            'formulation', item.get('formulation'), FORMULATION_MAX_LENGTH,
        ),
        'estimate_norm_hours': estimate,
        'priority': _priority(item.get('priority')),
        'order_index': _order_index(item.get('order_index')),
        'state': _text('state', item.get('state'), STATE_MAX_LENGTH),
        'implementation_plan': _implementation_plan(
            item.get('implementation_plan'),
        ),
    }


def clean_backlog_envelope(*, payload_version, items):
    """Конверт целиком: имя схемы и непустой ``items`` (П3, §2.3).

    Единица отклонения различается сознательно: схема и пустой набор —
    отказ **всего** конверта (принимать нечего, а ``200`` с нулями был бы
    «пустым успехом», запрещённым П3), поля элемента — отказ элемента (§3.5).
    """
    if payload_version != SCHEMA_BACKLOG:
        raise BacklogRejected(
            f'payload_version: схема {payload_version!r} не поддержана, '
            f'ожидалась {SCHEMA_BACKLOG!r} (§2.3)'
        )
    if not isinstance(items, (list, tuple)):
        raise BacklogRejected('items: ожидался список элементов')
    if not items:
        raise BacklogEmptyItems(
            'items: пустой состав работ — пустой успешный ответ запрещён (П3)'
        )
    return list(items)


def section_state_map(project, codes):
    """Состояния кодов разделов проекта по актуальному составу К0-a (§3.5).

    Один запрос на пакет: ``{code: state}``, включая архивные — архив (§3.5)
    код в проекте сохраняет, поэтому «кода нет» и «раздел в архиве» —
    разные факты. Отсутствие кода в словаре — «кода нет в составе».
    """
    wanted = {code for code in codes if code}
    if not wanted:
        return {}
    return dict(
        Section.objects
        .filter(project=project, code__in=wanted)
        .values_list('code', 'state')
    )


def build_item_fact(*, project_code, item):
    """Канонический факт элемента и его хеш (``§7.1``)."""
    fact = {
        'schema_version': SCHEMA_BACKLOG,
        'project_code': project_code,
        'external_id': item['external_id'],
        'section_code': item['section_code'],
        'formulation': item['formulation'],
        'estimate_norm_hours': str(item['estimate_norm_hours']),
        'priority': item['priority'],
        'order_index': item['order_index'],
        'state': item['state'],
        'implementation_plan': item['implementation_plan'],
    }
    payload_hash = hashlib.sha256(
        canonical_json(fact).encode('utf-8'),
    ).hexdigest()
    return fact, payload_hash


def build_envelope_version(*, project_code, release_stage_external_id, facts):
    """Версия факта **набора**: ``k1-backlog-v1.<sha256[:12]>`` (§7.1).

    Порядок элементов в конверте версию не меняет (сортировка по
    ``external_id``): для ГИП это тот же принятый набор. Служит ответу
    ``payload_version`` — по нему видно, что именно СОД приняла.
    """
    payload = {
        'schema_version': SCHEMA_BACKLOG,
        'project_code': project_code,
        'release_stage_external_id': release_stage_external_id,
        'items': sorted(facts, key=lambda fact: fact['external_id']),
    }
    digest = hashlib.sha256(
        canonical_json(payload).encode('utf-8'),
    ).hexdigest()
    return f'{SCHEMA_BACKLOG}.{digest[:12]}'


def _rejected_entry(index, external_id, reason, message):
    """Строка ``rejected[]``: позиция в конверте и причина.

    Форма строки контрактом для К1 не зафиксирована (открытый вопрос записки
    ``_analysis/sod_k1_backlog.md``): выбраны ``index`` + ``external_id`` +
    ``reason`` + ``detail``, чтобы ГИП мог починить элемент, не сверяя тело
    запроса заново.
    """
    return {
        'index': index,
        'external_id': external_id,
        'reason': reason,
        'detail': message,
    }


def _registry_reason(exc):
    """Доменное исключение реестра → ``details.reason`` строки ``rejected[]``."""
    if isinstance(exc, ExternalIdConflict):
        return REASON_IDEMPOTENCY_CONFLICT
    if isinstance(exc, ExternalIdVersionRollback):
        return REASON_VERSION_ROLLBACK
    if isinstance(exc, ExternalIdObjectMismatch):
        return REASON_OBJECT_MISMATCH
    return REASON_PAYLOAD_REJECTED


def _store_item(*, project, release_stage_external_id, item, payload_hash,
                payload_version, call_key):
    """Записать элемент и его версию в реестр одной транзакцией (§7.2).

    Порядок важен: сначала строка хранилища (``object_id`` реестра — её PK),
    затем регистрация. Отказ реестра откатывает и строку — потому вызывающий
    оборачивает вызов в собственный savepoint (см. :func:`apply_backlog`).
    Возвращает ``'accepted'`` либо ``'duplicate'``.
    """
    active = get_external_id(
        project=project,
        source=SOURCE_ASSISTANT,
        external_id=item['external_id'],
    )
    if active is not None and active.payload_hash == payload_hash:
        # §7.3: тот же факт уже активен — записи нет, строка не двигается.
        return 'duplicate'
    row = (
        SpineBacklogItem.objects
        .select_for_update()
        .filter(project=project, external_id=item['external_id'])
        .first()
    )
    if row is None:
        row = SpineBacklogItem(
            project=project,
            external_id=item['external_id'],
        )
    row.release_stage_external_id = release_stage_external_id
    row.section_code = item['section_code']
    row.formulation = item['formulation']
    row.estimate_norm_hours = item['estimate_norm_hours']
    row.priority = item['priority']
    row.order_index = item['order_index']
    row.state = item['state']
    row.implementation_plan = item['implementation_plan']
    row.payload_version = payload_version
    row.payload_hash = payload_hash
    row.save()
    register_external_id(
        project=project,
        source=SOURCE_ASSISTANT,
        external_id=item['external_id'],
        object_type=SpineExternalId.ObjectType.BACKLOG_ITEM,
        object_id=str(row.pk),
        payload_version=payload_version,
        payload_hash=payload_hash,
        call_key=call_key,
    )
    return 'accepted'


def apply_backlog(*, project, payload_version, release_stage_external_id,
                  items, call_key=''):
    """Принять состав работ К1 и вернуть итог (§13, §3.5, §7.1–7.3).

    Шаги: конверт (схема, непустой набор) → поэлементная форма → отсев
    повторов ``external_id`` внутри пакета (первое вхождение побеждает) →
    сверка ``section_code`` с актуальным составом К0-a **одним запросом** →
    запись принятых элементов и регистрация версий в одной транзакции.

    Сверка состава идёт **до** транзакции: она только читает ``Section``, а
    отказ по ней — отклонение элемента, а не откат пакета. Окно «раздел
    заархивирован между сверкой и записью» допустимо той же ценой, что и в К2
    (§5.2.1): цена ошибки — невыставленное замечание об архиве, а не неверный
    факт.
    """
    if project is None or getattr(project, 'pk', None) is None:
        raise BacklogRejected('project: не указан проект')

    raw_items = clean_backlog_envelope(
        payload_version=payload_version, items=items,
    )
    release_stage_external_id = (
        _text(
            'release_stage_external_id',
            release_stage_external_id,
            RELEASE_STAGE_EXTERNAL_ID_MAX_LENGTH,
        )
        if release_stage_external_id else ''
    )

    cleaned = []
    rejected = []
    for index, raw in enumerate(raw_items):
        try:
            cleaned.append((index, clean_item_input(raw)))
        except BacklogItemRejected as exc:
            rejected.append(_rejected_entry(
                index,
                raw.get('external_id') if isinstance(raw, dict) else None,
                exc.reason,
                str(exc),
            ))

    # Дубль ``external_id`` **внутри** одного пакета (I5): §1.2 запрещает
    # переиспользовать идентификатор, а приёмник раньше молча принимал оба
    # элемента — второй перезаписывал строку, давал вторую версию в реестре и
    # ``accepted`` на один факт, итог зависел от порядка в ``items[]``.
    # Правило приёмника: побеждает **первое** вхождение по порядку конверта,
    # каждое последующее — ``rejected[]`` с ``idempotency_conflict`` (перечень
    # ``details.reason`` §2.3 не расширяется). Правило стоит **до** сверки
    # разделов: личность элемента от состава проекта не зависит, поэтому
    # решение не меняется от того, завели ли раздел между вызовами.
    seen = {}
    unique = []
    for index, item in cleaned:
        first_index = seen.get(item['external_id'])
        if first_index is not None:
            rejected.append(_rejected_entry(
                index,
                item['external_id'],
                REASON_IDEMPOTENCY_CONFLICT,
                f'external_id {item["external_id"]!r} повторён в конверте '
                f'(первое вхождение — index {first_index}); идентификатор не '
                f'переиспользуется в одном пакете (§1.2)',
            ))
            continue
        seen[item['external_id']] = index
        unique.append((index, item))
    cleaned = unique

    states = section_state_map(project, [item['section_code'] for _, item in cleaned])
    archived_codes = []
    known = []
    for index, item in cleaned:
        state = states.get(item['section_code'])
        if state is None:
            rejected.append(_rejected_entry(
                index,
                item['external_id'],
                REASON_UNKNOWN_SECTION_CODE,
                f'section_code {item["section_code"]!r} нет в актуальном '
                f'составе проекта (§3.5 — сверка по К0-a)',
            ))
            continue
        if state == Section.STATE_ARCHIVED and item['section_code'] not in archived_codes:
            archived_codes.append(item['section_code'])
        known.append((index, item))

    warnings = [WARNING_ARCHIVED_SECTION] if archived_codes else []
    facts = []
    accepted = 0
    duplicates = 0
    # Ключи элементов, которые в этом пакете дошли до хранилища: по ним
    # обновляется снимок оценки ГИП у оценок СОД (хук I-4, см. ниже).
    stored_external_ids = []

    with transaction.atomic():
        # Строка проекта сериализует приём состава в его пределах: две
        # параллельные «первые» версии одного элемента не могут обе увидеть
        # пустую историю (то же решение, что в реестре §7.3).
        Project.objects.select_for_update().only('pk').get(pk=project.pk)
        for index, item in known:
            fact, payload_hash = build_item_fact(
                project_code=project.code, item=item,
            )
            facts.append(fact)
            version = f'{SCHEMA_BACKLOG}.{payload_hash[:12]}'
            try:
                with transaction.atomic():
                    result = _store_item(
                        project=project,
                        release_stage_external_id=release_stage_external_id,
                        item=item,
                        payload_hash=payload_hash,
                        payload_version=version,
                        call_key=call_key,
                    )
            except ExternalIdRegistryError as exc:
                # Запись элемента откатилась вместе с savepoint: пакет не
                # теряет остальные элементы (§3.5), а причина видна ГИПу.
                logger.info(
                    'состав работ проекта %s: элемент %r отклонён реестром: %s',
                    project.code, item['external_id'], exc,
                )
                rejected.append(_rejected_entry(
                    index, item['external_id'], _registry_reason(exc), str(exc),
                ))
                continue
            if result == 'duplicate':
                duplicates += 1
            else:
                accepted += 1
            stored_external_ids.append(item['external_id'])

        # Ф2.1 (R4): переприём К1 обновляет снимок оценки ГИП у оценок СОД,
        # привязанных к этим элементам (``gip_norm_hours``), но не трогает
        # локальное значение — расхождение «ГИП прислал X, СОД поставил Y»
        # остаётся видимым. Шаг только пишет строку истории, контракт К1
        # (ответ, состав, статусы) не меняется. Локальный импорт — чтобы
        # сервис приёма не тянул модель оценок при обычном приёме.
        from storage.domain.services import task_estimates

        task_estimates.sync_gip_snapshots(project, stored_external_ids)

    if rejected and (accepted or duplicates):
        status = STATUS_PARTIAL
    elif rejected:
        # Все элементы отклонены: принято ноль, но перечень причин непуст —
        # это не «пустой успех» (П3), а отказ по каждому элементу.
        status = STATUS_PARTIAL
    elif duplicates and not accepted:
        status = STATUS_DUPLICATE
    else:
        status = STATUS_OK

    return BacklogOutcome(
        status=status,
        accepted=accepted,
        duplicates=duplicates,
        rejected=rejected,
        payload_version=build_envelope_version(
            project_code=project.code,
            release_stage_external_id=release_stage_external_id,
            facts=facts,
        ),
        warnings=warnings,
        archived_section_codes=archived_codes,
        release_stage_external_id=release_stage_external_id,
    )


def list_backlog_items(*, project, section_code=None):
    """Принятый состав работ проекта, по порядку в составе.

    Чтение для внутренних потребителей (отчёты Ф2.1): маршрута К1 вверх
    контракт не вводит без вызывающего (§13), поэтому функция не отдаёт
    снимок, а лишь читает строки.
    """
    if project is None or getattr(project, 'pk', None) is None:
        raise BacklogRejected('project: не указан проект')
    queryset = SpineBacklogItem.objects.filter(project=project)
    if section_code:
        queryset = queryset.filter(section_code=section_code)
    return queryset.order_by('order_index', 'id')


__all__ = [
    'BacklogEmptyItems',
    'BacklogItemRejected',
    'BacklogOutcome',
    'BacklogRejected',
    'DOD_CRITERION_MAX_LENGTH',
    'EXTERNAL_ID_MAX_LENGTH',
    'FORMULATION_MAX_LENGTH',
    'REASON_EMPTY_ITEMS',
    'REASON_IDEMPOTENCY_CONFLICT',
    'REASON_OBJECT_MISMATCH',
    'REASON_PAYLOAD_REJECTED',
    'REASON_UNKNOWN_SECTION_CODE',
    'REASON_VERSION_ROLLBACK',
    'SCHEMA_BACKLOG',
    'STATUS_DUPLICATE',
    'STATUS_OK',
    'STATUS_PARTIAL',
    'WARNING_ARCHIVED_SECTION',
    'apply_backlog',
    'build_envelope_version',
    'build_item_fact',
    'clean_backlog_envelope',
    'clean_item_input',
    'list_backlog_items',
    'section_state_map',
]
