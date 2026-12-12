"""К0 спайна: снимки состава разделов (К0-a) и пресетов (К0-b).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5, §3.1–3.3.
Домен не знает про Django views и DRF: модуль собирает словари фактов,
а валидацию формы держат контрактные тесты (`external_api/tests`).

Снимок К0-a — **чтение модели**, без подстановок (пакет С3):

* ``state`` — поле ``Section.state`` (``active``/``archived``, §3.5).
  До С3 снимок отдавал ``active`` всем строкам, потому что поля не было.
* ``origin`` — поле ``Section.origin`` (``preset``/``manual``/``assigned``).
  До С3 значение выводилось из совпадения кода с пресетом: так «добавлен
  вручную» становилось диагнозом по справочнику, а не фактом создания.
* ``parent_code`` / ``canonical_mark`` — поля ``Section.parent_code`` и
  ``Section.canonical_mark`` (у подраздела — код раздела-владельца; марка
  по ``CANONICAL_MARKS``, ``None`` — соответствия нет). До С3 ``parent_code``
  всегда был ``null``, а марка вычислялась из справочника на лету.
* ``updated_at`` — поле ``Section.updated_at`` (момент изменения факта).
  До С3 отдавался момент наблюдения (``timezone.now()``), то есть время
  запроса, а не факт строки.
* ``assigned_by_label`` / ``assigned_at`` (§3.2, с 2.3) — заполнены только
  для ``origin="assigned"``; у остальных происхождений ``null``.
* ``object_type_source`` конверта (§3.1, с 2.3) — поле
  ``Project.object_type_source``: ``sod`` — значение задано человеком в СОД,
  ``gip`` — разовым заданием ГИП (§3.7); ``null``, когда значения нет.

Версия строки и снимка — по §7.1: ``<schema>.<sha256(canonical_json факта)[:12]>``.
``updated_at`` / ``generated_at`` / сами ``payload_version`` в хеш не входят:
это поля наблюдения (диагностика расхождений), а не содержание факта —
иначе версия менялась бы от любого пересохранения строки или от времени
запроса.

Конверт по-прежнему отдаёт ``object_type`` / ``preset_key`` как ``null``,
если у проекта тип объекта не задан (пустая строка запрещена, §3.1.1):
``''`` не входит в ``OBJECT_TYPE_CHOICES`` и отклонялась приёмником как
«пустое значение» — весь снимок К0-a не применялся.
"""

import hashlib
import json
from datetime import timezone as dt_timezone

from django.utils import timezone

from storage.domain.models import Project, Section
from storage.domain.project_templates import (
    PRESETS,
    canonical_mark,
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

STATE_ACTIVE = Section.STATE_ACTIVE
STATE_ARCHIVED = Section.STATE_ARCHIVED
ORIGIN_PRESET = Section.ORIGIN_PRESET
ORIGIN_MANUAL = Section.ORIGIN_MANUAL
ORIGIN_ASSIGNED = Section.ORIGIN_ASSIGNED

# Какой шаблон состава отвечает стадии (§3.3): ПП и ПД — ПП № 87, РД — ГОСТ.
# У стадии ПП собственных разделов нет: структура берётся из ПД в облегчённом
# объёме (§1.3.1), поэтому шаблон тот же ``PD_87``.
TEMPLATE_BY_STAGE = {
    STAGE_PP: 'PD_87',
    STAGE_PD: 'PD_87',
    STAGE_RD: 'RD_GOST',
}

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


def section_state(section: Section) -> str:
    """Состояние раздела — факт модели ``Section.state`` (§3.5)."""
    return section.state


def section_origin(section: Section) -> str:
    """Происхождение раздела — факт модели ``Section.origin`` (§3.2)."""
    return section.origin


def _assigned_fields(section: Section) -> dict:
    """Пара «кто и когда задал» — только для ``origin="assigned"`` (§3.2)."""
    if section.origin != ORIGIN_ASSIGNED:
        return {'assigned_by_label': None, 'assigned_at': None}
    return {
        'assigned_by_label': section.assigned_by_label or None,
        'assigned_at': (
            iso_z(section.assigned_at) if section.assigned_at else None
        ),
    }


def build_section_row(section: Section) -> dict:
    """Строка ``sections[]`` снимка К0-a (§3.2) — чтение полей модели."""
    fact = {
        'code': section.code,
        'name': section.name,
        'order': int(section.order or 0),
        'full_code': section.full_code or None,
        'parent_code': section.parent_code or None,
        'canonical_mark': section.canonical_mark or None,
        'state': section_state(section),
        'origin': section_origin(section),
    }
    fact.update(_assigned_fields(section))
    row = dict(fact)
    row['payload_version'] = _payload_version(SCHEMA_SECTIONS, fact)
    row['updated_at'] = iso_z(section.updated_at)
    return row


def build_sections_snapshot(project: Project) -> dict:
    """Снимок актуального состава разделов проекта — К0-a (§3.1)."""
    sections = list(project.sections.order_by('order', 'code'))
    if len(sections) > MAX_SNAPSHOT_SECTIONS:
        raise SectionSnapshotOverflow(
            f'Состав проекта {project.code} превышает предел снимка '
            f'({MAX_SNAPSHOT_SECTIONS} строк)'
        )

    rows = [build_section_row(section) for section in sections]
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
        # Кем задано значение (§3.1, с 2.3): `sod` — норма, `gip` — разовое
        # задание ГИП (§3.7). `null` — значения нет, поэтому источник тоже
        # отсутствует: признак говорят о происхождении значения, а не о себе.
        'object_type_source': (
            project.object_type_source if project.object_type else None
        ),
        'preset_key': preset_key(project.stage, project.object_type),
        'sections': rows,
    }
    # Версия считается по фактам строк, без полей наблюдения: ``updated_at``
    # строки — время изменения факта, а не сам факт (§7.1); иначе версия
    # снимка менялась бы от любого пересохранения раздела.
    stable_fact = dict(
        fact,
        sections=[
            {key: value for key, value in row.items() if key != 'updated_at'}
            for row in rows
        ],
    )
    snapshot = dict(fact)
    snapshot['payload_version'] = _payload_version(SCHEMA_SECTIONS, stable_fact)
    snapshot['generated_at'] = iso_z(timezone.now())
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
