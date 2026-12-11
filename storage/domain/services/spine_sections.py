"""К0 спайна: снимки состава разделов (К0-a) и пресетов (К0-b).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.1, §3.1–3.3.
Домен не знает про Django views и DRF: модуль собирает словари фактов,
а валидацию формы держат контрактные тесты (`external_api/tests`).

Что отдаётся снимком, а не хранится:

* ``state`` раздела — сегодня у ``Section`` нет поля состояния (архивация
  вместо удаления вводится шагом С3 контракта, §3.2). Пока механизма
  архивации нет, любая существующая строка — ``active``.
* ``origin`` раздела — выводится по факту: код есть в пресете пары
  «стадия + тип объекта» → ``preset``, иначе ``manual``. Это производная
  величина (диагностика, не права), а не поле модели.
* ``updated_at`` строки — ``Section`` не хранит времени изменения
  (появится вместе с С3); строка отдаёт момент наблюдения факта.
* ``parent_code`` строки — иерархии разделов в ``Section`` нет: подразделы
  пресета живут папками внутри папки раздела. Поэтому в К0-a значение
  ``null`` (факт модели), а в К0-b подразделы ИОС идут отдельными строками с
  ``parent_code='ИОС'`` — тем же кодом, каким их связывает развёртывание
  (``subsection_code``), чтобы пресет и проект не расходились.
* ``object_type`` / ``preset_key`` конверта — если у проекта тип объекта не
  заполнен, оба поля приходят как ``null`` (ключи в конверте остаются).
  Пустая строка запрещена: ``''`` не входит в ``OBJECT_TYPE_CHOICES`` и
  отклонялась приёмником как «пустое значение» — весь снимок К0-a не
  применялся, проект не синхронизировался вовсе. К0-b для такого проекта
  недоступен (нет пары «стадия + тип»), и это нормально.
"""

import hashlib
import json
from datetime import timezone as dt_timezone

from django.utils import timezone

from storage.domain.models import Project, Section
from storage.domain.project_templates import (
    CANONICAL_MARKS,
    PRESETS,
    subsection_code,
)
from storage.domain.stages import STAGE_PD, STAGE_PP, STAGE_RD, normalize_stage

SCHEMA_SECTIONS = 'k0-sections-v1'
SCHEMA_PRESET = 'k0-preset-v1'

# Предел полного снимка К0-a: разделов ≤ ~60, пагинация ломает свойство
# «один снимок = один словарь»; превышение — сигнал ошибки данных (§3.1).
MAX_SNAPSHOT_SECTIONS = 200

SECTION_CODE_MAX_LENGTH = 20
SECTION_NAME_MAX_LENGTH = 255
CANONICAL_MARK_MAX_LENGTH = 10

STATE_ACTIVE = 'active'
STATE_ARCHIVED = 'archived'
ORIGIN_PRESET = 'preset'
ORIGIN_MANUAL = 'manual'

# Какой шаблон состава отвечает стадии (§3.3): ПП и ПД — ПП № 87, РД — ГОСТ.
# У стадии ПП собственных разделов нет: структура берётся из ПД в облегчённом
# объёме (§1.3.1), поэтому шаблон тот же ``PD_87``.
TEMPLATE_BY_STAGE = {
    STAGE_PP: 'PD_87',
    STAGE_PD: 'PD_87',
    STAGE_RD: 'RD_GOST',
}

_CANONICAL_MARK_CODES = frozenset(item['mark'] for item in CANONICAL_MARKS)


class SectionSnapshotOverflow(ValueError):
    """Состав проекта превышает предел полного снимка (§3.1)."""


class PresetNotFound(LookupError):
    """Пары «стадия + тип объекта» нет в матрице PRESETS (§3.3)."""


def canonical_json(data) -> str:
    """Канонический JSON спайна: ключи сортированы, без пробелов, UTF-8."""
    return json.dumps(
        data,
        sort_keys=True,
        separators=(',', ':'),
        ensure_ascii=False,
    )


def _digest12(data) -> str:
    return hashlib.sha256(canonical_json(data).encode('utf-8')).hexdigest()[:12]


def _payload_version(schema: str, fact) -> str:
    return f'{schema}.{_digest12(fact)}'


def iso_z(moment) -> str:
    """ISO-8601 UTC с суффиксом ``Z`` (формат времени спайна, §2)."""
    if timezone.is_naive(moment):
        moment = timezone.make_aware(moment, dt_timezone.utc)
    return moment.astimezone(dt_timezone.utc).isoformat().replace('+00:00', 'Z')


def canonical_mark(code: str):
    """Марка по ``CANONICAL_MARKS`` либо ``None``, если соответствия нет."""
    value = (code or '').strip()
    return value if value in _CANONICAL_MARK_CODES else None


def preset_key(stage, object_type):
    """Ключ пресета ``PD:residential``; у неполной пары — ``None``.

    Стадия нормализуется (legacy-код ПД ``P`` → ``PD``, §1.3 правило 4):
    наружу отдаётся только канонический код, ``P:…`` в контракте запрещён.
    Пустая строка здесь запрещена: ``PD:`` — не ключ матрицы ``PRESETS``,
    а «честное отсутствие» (контракт §2.3, П3) передаётся ``null``.
    """
    stage = normalize_stage(stage)
    if not stage or not object_type:
        return None
    return f'{stage}:{object_type}'


def _preset_codes(stage, object_type) -> frozenset:
    preset = PRESETS.get((normalize_stage(stage), object_type)) or ()
    return frozenset(item['mark'] for item in preset)


def section_state(section: Section) -> str:
    """Состояние раздела на снимок (до появления поля ``state`` — active)."""
    return STATE_ACTIVE


def section_origin(section: Section, codes: frozenset) -> str:
    """Происхождение раздела: из предустановки или добавлен вручную."""
    return ORIGIN_PRESET if section.code in codes else ORIGIN_MANUAL


def build_section_row(
    section: Section,
    *,
    preset_codes: frozenset,
    observed_at,
) -> dict:
    """Строка ``sections[]`` снимка К0-a (§3.2)."""
    fact = {
        'code': section.code,
        'name': section.name,
        'order': int(section.order or 0),
        'full_code': section.full_code or None,
        'parent_code': None,
        'canonical_mark': canonical_mark(section.code),
        'state': section_state(section),
        'origin': section_origin(section, preset_codes),
    }
    row = dict(fact)
    row['payload_version'] = _payload_version(SCHEMA_SECTIONS, fact)
    row['updated_at'] = iso_z(observed_at)
    return row


def build_sections_snapshot(project: Project) -> dict:
    """Снимок актуального состава разделов проекта — К0-a (§3.1)."""
    observed_at = timezone.now()
    preset_codes = _preset_codes(project.stage, project.object_type)
    sections = list(project.sections.order_by('order', 'code'))
    if len(sections) > MAX_SNAPSHOT_SECTIONS:
        raise SectionSnapshotOverflow(
            f'Состав проекта {project.code} превышает предел снимка '
            f'({MAX_SNAPSHOT_SECTIONS} строк)'
        )

    rows = [
        build_section_row(
            section,
            preset_codes=preset_codes,
            observed_at=observed_at,
        )
        for section in sections
    ]
    fact = {
        'schema_version': SCHEMA_SECTIONS,
        'project_code': project.code,
        # Стадия — канонический код: у проекта с legacy-значением `P` в базе
        # наружу уходит `PD` (миграция 0057 переименовывает значения, но
        # снимок обязан быть корректным и до неё — §1.3, правило 4).
        'project_stage': normalize_stage(project.stage) or '',
        # Тип объекта не задан → null, а не '': пустая строка не входит в
        # перечень OBJECT_TYPE_CHOICES и не является фактом, поэтому приёмник
        # отклонял весь снимок (живой прогон 12.12.2026, §3.1, §2.3/П3).
        # Ключ при этом остаётся в конверте: отсутствие ключа неотличимо от
        # ошибки сериализации, null — это факт «у проекта тип не заполнен».
        'object_type': project.object_type or None,
        'preset_key': preset_key(project.stage, project.object_type),
        'sections': rows,
    }
    # Версия считается по фактам строк, без момента наблюдения: у Section
    # пока нет своего updated_at (С3), иначе версия менялась бы на каждый вызов.
    stable_fact = dict(
        fact,
        sections=[
            {key: value for key, value in row.items() if key != 'updated_at'}
            for row in rows
        ],
    )
    snapshot = dict(fact)
    snapshot['payload_version'] = _payload_version(SCHEMA_SECTIONS, stable_fact)
    snapshot['generated_at'] = iso_z(observed_at)
    return snapshot


def build_preset_row(
    item: dict,
    order: int,
    parent_code: str | None = None,
) -> dict:
    """Строка ``sections[]`` снимка К0-b (§3.3).

    ``parent_code`` — код раздела пресета, внутри которого лежит подраздел
    (для строк верхнего уровня — ``None``). Правила полей одни и те же: код и
    наименование — из справочника стадии, ``canonical_mark`` — по
    ``CANONICAL_MARKS`` (``None``, если соответствия нет: коды разделов ПП № 87
    и подразделы ИОС марками ГОСТ не являются), ``note`` — примечание СОД.
    """
    return {
        'code': item['mark'],
        'name': item['name'],
        'order': order,
        'parent_code': parent_code,
        'canonical_mark': canonical_mark(item['mark']),
        'note': item.get('note', ''),
    }


def _preset_rows(preset) -> list[dict]:
    """Строки ``sections[]`` пресета: разделы и подразделы ИОС под ними.

    Подразделы не дублируются отдельными кодами пресета (пять кодов ПП и 13
    кодов ПД остаются прежними): они приходят из элемента ``ИОС``
    (``subsections``) и отдаются строками с ``parent_code='ИОС'``. Код, имя и
    порядок берутся так же, как при развёртывании
    (``services.project_templates._populate_presets``): ядро схемы —
    ``subsection_code``, порядок — порядок справочника ПД (5.1 … 5.6).
    """
    rows: list[dict] = []
    for item in preset:
        rows.append(build_preset_row(item, len(rows) + 1))
        for subsection in item.get('subsections', ()):
            rows.append(
                build_preset_row(
                    {
                        'mark': subsection_code(item['mark'], subsection),
                        'name': subsection['name'],
                    },
                    len(rows) + 1,
                    parent_code=item['mark'],
                )
            )
    return rows


def build_preset_snapshot(stage: str, object_type: str) -> dict:
    """Снимок пресета-образца по паре «стадия + тип объекта» — К0-b (§3.3).

    Стадия из пути нормализуется: legacy ``P`` адресует пресет ПД (К0-b —
    чтение, а ``P`` — допустимый алиас на чтении, §1.3 правило 4), но в
    конверте отдаётся только ``PD``.
    """
    stage = normalize_stage(stage)
    preset = PRESETS.get((stage, object_type))
    if preset is None:
        raise PresetNotFound(
            f'Пресет для стадии {stage!r} и типа объекта {object_type!r} '
            'не задан'
        )

    rows = _preset_rows(preset)
    fact = {
        'schema_version': SCHEMA_PRESET,
        'preset_key': preset_key(stage, object_type),
        'stage': stage,
        'object_type': object_type,
        'template': TEMPLATE_BY_STAGE[stage],
        'sections': rows,
    }
    snapshot = dict(fact)
    snapshot['payload_version'] = _payload_version(SCHEMA_PRESET, fact)
    snapshot['generated_at'] = iso_z(timezone.now())
    return snapshot
