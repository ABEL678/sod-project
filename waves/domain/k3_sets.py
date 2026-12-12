"""Снимок К3 «комплекты и покрытие» — §4, §5.6 контракта ред. 2.5 (пакет К3).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5: §4 (путь
``/projects/{code}/increments/``, схема ``k3-sets-v1``, конверт pull-ответов и
обязательный query-параметр ``release_stage_external_id``), §5.1 (этап чужой
компании или неизвестный → ``404``), §5.6 («что готово к этому этапу»: фильтр
по группировке циклов плюс ``unassigned_increments``), §7.1 (версия **на
факт**), §7.2 (реестр ``external_id`` — единственный источник истины о
соответствии), §2.3 (правило «честного отсутствия»).

**Фильтр по этапу — это фильтр по группировке, а не по проектной сущности
(§4, после П2).** Этап в СОД — управленческое решение ГИП, циклы к нему
относит группировка пакета С5 и записывает в ``Wave.release_stage_external_id``.
Поэтому «комплекты этапа» — это комплекты тех циклов, у которых привязка равна
``release_stage_external_id`` этапа; собственной привязки у ``Increment`` нет и
не заводится.

**Покрытие не хранится (правило 5 §5.8.1).** ``section_coverage`` — снимок,
вычисляемый из ``Wave.release_stage_external_id`` + ``Section`` +
``Increment``/``IncrementStatusLog``; ни таблицы, ни миграции под него нет.

**Модуль доменный** — только модели и один явный вход
:func:`build_increments_snapshot`; ни вьюх, ни схем запросов. Отдельный модуль,
а не часть ``waves.domain.services``, по правилу репозитория «файл ≤ 800
строк»: это отдельная тема — снимок спайна, а не статусная машина цикла.

**Отчёт о покрытии (§5.8, пакет С13).** Пять обязательных полей конверта:
``coverage_applied``, ``section_scope`` (эхо применённой области),
``section_coverage[]``, ``uncovered_sections[]``, ``out_of_scope_waves``.
Правила счёта §5.8.1 исполняются здесь, а не во вьюхе:

* мультираздельный цикл засчитывается в **каждый** свой раздел (§5.3.1,
  правило OR) — поэтому сумма ``increments_count`` по строкам может превышать
  число комплектов этапа, а итоги суммированием не выводятся (правило 2);
* ``has_gap`` ⇔ ``increments_count == 0`` (правило 1);
* ``section_state`` трёхзначен с дополнения 2.6 № 2 (пункт К3-4):
  ``active``/``archived`` — состояние раздела из БД, ``missing`` — кода нет в
  актуальном составе проекта (подставлять ``archived`` запрещено, §2.3);
  такой дрейф «область vs состав» не проходит молча — в лог уходит WARNING
  (один на снимок), а порядок строки и арифметика покрытия не меняются;
* ``uncovered_sections`` — ровно коды с ``has_gap=true`` (правило 4);
* покрытие входит в канонический JSON факта, то есть в ``payload_version``
  (правило 3): смена области в ГИП меняет версию снимка, даже если комплекты
  не менялись;
* покрытие не хранится — считается запросом из ``Wave`` + ``Section`` +
  ``Increment``/``IncrementStatusLog`` (правило 5).
"""

import hashlib
import logging
from collections import defaultdict

from django.utils import timezone

from storage.domain.models import Section
from storage.domain.spine_models import SpineExternalId
from storage.domain.services import canonical_json, iso_z, list_external_ids
from waves.domain.increment_id_gaps import (
    IncrementExternalIdMissing,
    snapshot_gaps,
)
from waves.domain.models import Increment, IncrementItem, IncrementStatusLog, Wave
from waves.domain.release_stage_grouping import (
    no_stage_binding,
    section_code_key,
)

logger = logging.getLogger(__name__)

# Имя схемы §4. Путь и имя зафиксированы: их уже вызывает ГИП
# (`PULL_PATHS[K3]`), переименование возможно только через `-v2`.
SCHEMA_SETS = 'k3-sets-v1'

# Тип объекта реестра для комплекта (§7.2).
REGISTRY_OBJECT_TYPE_INCREMENT = SpineExternalId.ObjectType.INCREMENT

# Статусы «принято» (§5.6, §5.8.1: `accepted_count`).
ACCEPTED_STATUSES = frozenset({
    Increment.Status.ACCEPTED,
    Increment.Status.ACCEPTED_WITH_REMARKS,
})

# Ключ сортировки разделов, которых нет в проекте: в конец списка.
_ORDER_MISSING = 10 ** 9

# Третье значение ``section_state`` (дополнение 2.6 № 2, пункт К3-4): код
# объявлен в области этапа, но раздела с таким кодом **нет в актуальном
# составе проекта** — раздел удалён физически (§3.5: пустой раздел без
# документов и назначений удаляется, занятый уходит в архив). Это **не**
# состояние раздела в БД: ``Section.state`` знает только ``active`` и
# ``archived``, а ``missing`` — наблюдение снимка, поэтому константа живёт
# здесь, а не в модели.
SECTION_STATE_MISSING = 'missing'


def _digest12(data) -> str:
    """Первые 12 символов sha256 канонического JSON — форма §7.1."""
    return hashlib.sha256(canonical_json(data).encode('utf-8')).hexdigest()[:12]


def stage_wave_ids(project, external_id):
    """PK циклов, отнесённых к этапу (§5.3 шаг 5, пакет С5)."""
    return list(
        Wave.objects
        .filter(project=project, release_stage_external_id=external_id)
        .values_list('pk', flat=True)
    )


def _stage_increments(project, wave_ids):
    """Комплекты циклов этапа — только они входят в ``increments[]`` (§5.6)."""
    if not wave_ids:
        return []
    return list(
        Increment.objects
        .filter(project=project, wave_id__in=wave_ids)
        .order_by('number')
    )


def _increment_section_keys(increment_ids):
    """Разделы каждого комплекта: коды разделов документов его состава.

    Позиция состава хранит версию документа, а раздел — свойство документа
    (``document_version.document.section``). Коды сравниваются после
    нормализации :func:`section_code_key` — той же, что у группировки (В3),
    поэтому «АР» и « ар » здесь и там один код.
    """
    by_increment = defaultdict(set)
    if not increment_ids:
        return by_increment
    rows = (
        IncrementItem.objects
        .filter(increment_id__in=increment_ids)
        .values_list('increment_id', 'document_version__document__section__code')
    )
    for increment_id, code in rows:
        if code is None:
            continue
        by_increment[increment_id].add(section_code_key(code))
    return by_increment


def _registry_external_ids(project, keys):
    """``external_id`` комплектов из реестра (§7.2) — ключ: PK комплекта строкой.

    Реестр — единственный источник истины о соответствии; поле
    ``Increment.external_id`` остаётся денормализацией (§7.2). Читается только
    активная версия: комплекту нужен **действующий** идентификатор, история
    версий факта в снимок К3 не входит.
    """
    if not keys:
        return {}
    rows = list_external_ids(
        project=project,
        object_type=REGISTRY_OBJECT_TYPE_INCREMENT,
        active_only=True,
    ).filter(object_id__in=list(keys))
    return {row.object_id: row.external_id for row in rows}


def unassigned_increments(project):
    """Комплекты проекта, чей цикл не отнесён ни к одному этапу (§5.6).

    Считается **по проекту**, а не по запрошенному этапу: смысл поля — не дать
    группировке сделать данные невидимыми, поэтому в счётчик попадают и
    комплекты, которые ни один этап не увидит.
    """
    unassigned_waves = (
        Wave.objects
        .filter(project=project)
        .filter(no_stage_binding())
    )
    return (
        Increment.objects
        .filter(project=project, wave__in=unassigned_waves)
        .count()
    )


def _increment_row(increment, registry):
    """Строка ``increments[]``. Текущее состояние, не история (§5.6).

    ``external_id`` берётся из реестра (§7.2 — единственный источник истины о
    соответствии), поле ``Increment.external_id`` — денормализация и работает
    резервом. С ред. 2.6 (``К3-6``) пустым он быть не может: идентификатор
    присваивается при создании комплекта и в той же транзакции регистрируется
    (``waves/domain/increment_registry.py``), а существующие комплекты
    дозаполнены миграцией ``waves.0005``. Это важно не для полноты строки:
    приёмник отклоняет **весь** снимок К3, если у комплекта пустой
    ``external_id`` (§4), то есть одна пустая строка останавливала
    синхронизацию этапа целиком.
    """
    return {
        'external_id': registry.get(str(increment.pk)) or increment.external_id,
        'number': increment.number,
        'name': increment.name,
        'status': increment.status,
    }


def _scope_codes(section_scope):
    """**Эхо** применённой области (§5.8), ``None`` — этап по всем разделам.

    Хранимая область нормализована при приёме К2 (``strip`` + дедупликация +
    сортировка, ``spine_stage_scope.normalize_section_scope``), но **не** по
    правилу группировки: «АР» и « ар » там остаются двумя разными кодами, хотя
    при отнесении цикла к этапу это один код (В3). Поэтому эхо дедуплицируется
    здесь тем же :func:`section_code_key` — второй копии правила нормализации
    не заводится (требование i-1 аудита пакета С5). Порядок сохраняется
    хранимый (он уже отсортирован при приёме), исходное написание кода — тоже:
    §5.8.1 говорит «код из ``section_scope``».

    Пустой список (``[]``) запрещён при приёме (§5.2.1), поэтому трактуется
    как «область не задана»: ``coverage_applied=true`` с пустым перечнем строк
    был бы противоречием сам себе. Состояние недостижимо через контракт, значит
    это дрейф данных мимо приёма — он не проходит молча: WARNING пишет
    вызывающий (:func:`section_coverage`), где известны проект и этап (К3-5).
    """
    if not section_scope:
        return None
    seen, codes = set(), []
    for raw in section_scope:
        key = section_code_key(raw)
        if not key or key in seen:
            continue
        seen.add(key)
        codes.append(str(raw).strip())
    return codes or None


def _sections_by_code(project, codes):
    """Строки разделов проекта по нормализованному коду: ``order`` и ``state``.

    ``order`` — порядок строк покрытия (§5.8: «порядок — ``order`` из К0-a»),
    ``state`` — состояние раздела на момент снимка (§5.8.1: ``active`` либо
    ``archived``). Раздела, которого в проекте нет, в словаре нет вовсе, и
    ``section_coverage()`` отдаёт для него третье значение ``missing`` (К3-4) —
    сама эта выборка подстановок не делает. Выборка идёт по проекту целиком,
    без ``code__in``: разделов в проекте ≤ ~60 (§3.1), а сравнение всё равно
    нормализованное — точное совпадение строк здесь ничего не гарантирует.
    """
    keys = {section_code_key(code) for code in codes}
    result = {}
    rows = (
        Section.objects
        .filter(project=project)
        .values_list('code', 'order', 'state')
    )
    for code, order, state in rows:
        key = section_code_key(code)
        if key in keys and key not in result:
            result[key] = {'order': order, 'state': state}
    return result


def _current_statuses(increments):
    """Текущий статус комплектов: последняя запись ``IncrementStatusLog``.

    §5.8.1 задаёт ``accepted_count`` «по ``IncrementStatusLog``»: журнал —
    история, поэтому берётся **последняя** запись комплекта. Если записей нет
    вовсе (комплект создан сразу в статусе — импорт, фикстура, скрипт), статус
    берётся из поля ``Increment.status``: иначе такой комплект молча выпал бы
    из счётчика, а счётчик обязан быть видимым фактом.
    """
    ids = [increment.pk for increment in increments]
    logged = {}
    if ids:
        rows = (
            IncrementStatusLog.objects
            .filter(increment_id__in=ids)
            .order_by('created_at', 'pk')
            .values_list('increment_id', 'new_status')
        )
        for increment_id, new_status in rows:
            logged[increment_id] = new_status
    return {
        increment.pk: logged.get(increment.pk, increment.status)
        for increment in increments
    }


def section_coverage(project, stage, wave_ids, increments):
    """Блок покрытия §5.8 по этапу ``stage`` — пять обязательных полей.

    Считается **запросом**, не хранится (правило 5 §5.8.1). Вход — уже
    собранные циклы этапа и их комплекты: ``increments`` — строки
    ``increments[]`` снимка, поэтому «покрытие» и «что отгружается» не могут
    разойтись по составу.

    Раздел цикла — разделы документов его комплектов (В3 группировки): правило
    OR §5.3.1 означает, что цикл с разделами «ЭС» и «ИОС» засчитывается
    в **каждый** из них, и это учтено на двух уровнях — ``waves_count``
    (цикл в каждый свой раздел) и ``increments_count`` (комплект в каждый свой
    раздел). Отсюда сумма строк может превышать число комплектов этапа.
    """
    raw_scope = stage.section_scope
    scope = _scope_codes(raw_scope)
    if scope is None and raw_scope is not None:
        # К3-5: поле в БД задано, но кодов в нём нет — через приём такое
        # невозможно (§5.2.1: `[]` → `422 empty_section_scope`), значит список
        # попал в БД мимо контракта. Трактовка остаётся прежней («область не
        # задана», поведение снимка не меняется), но дрейф перестаёт быть
        # бесшумным: молча «объявлено ничего» превратилось бы в «объявлено всё».
        logger.warning(
            'снимок К3: у этапа %r проекта %s хранимая область не пуста по '
            'полю, но кодов в ней нет (%r) — трактуется как «область не '
            'задана»; через приём это недостижимо (§5.2.1), дрейф данных',
            stage.external_id, project.code, raw_scope,
        )
    if scope is None:
        # Область не объявлена: считать не по чему, покрытия нет (§5.8:
        # `section_coverage = null` при `coverage_applied = false`).
        return {
            'coverage_applied': False,
            'section_scope': None,
            'section_coverage': None,
            'uncovered_sections': [],
            'out_of_scope_waves': 0,
        }

    scope_keys = {section_code_key(code) for code in scope}
    sections = _sections_by_code(project, scope)
    missing_codes = [
        code for code in scope if section_code_key(code) not in sections
    ]
    if missing_codes:
        # К3-4: код объявлен в области, но раздела с ним в актуальном составе
        # проекта нет. Это наблюдение снимка, а не диагноз: почему раздела нет,
        # покрытие не знает (сверка section_scope с составом при приёме К2 не
        # выполняется), поэтому причина в логе названа гипотезой. Один WARNING
        # на снимок, с кодом раздела и проектом: иначе исчезнувший раздел молча
        # читался бы как архивный.
        logger.warning(
            'снимок К3: кодов области нет в актуальном составе проекта %s (%s) '
            '— section_state=%s; наблюдаемый факт — раздела с таким кодом в '
            'составе нет, причина не наблюдалась (вероятное объяснение — '
            'удаление раздела по §3.5; сверка области с составом при приёме К2 '
            'не выполняется); порядок строки и арифметика покрытия не меняются '
            '(К3-4)',
            project.code, ', '.join(missing_codes), SECTION_STATE_MISSING,
        )
    increment_keys = _increment_section_keys(
        [increment.pk for increment in increments],
    )
    wave_keys = defaultdict(set)
    for wave_id in wave_ids:
        # Цикл этапа без комплектов остаётся в словаре с пустым множеством:
        # «разделов нет» — не то же, что «цикл вне области» (его не обвиняем).
        wave_keys[wave_id]
    for increment in increments:
        wave_keys[increment.wave_id] |= increment_keys.get(increment.pk, set())
    statuses = _current_statuses(increments)

    indexed = []
    for code in scope:
        key = section_code_key(code)
        hits = [
            increment for increment in increments
            if key in increment_keys.get(increment.pk, ())
        ]
        sections_count = len(hits)
        section = sections.get(key)
        row = {
            'code': code,
            # К3-4: раздела нет в составе проекта — отдаётся ``missing``, а не
            # подставленный ``archived``: архив у несуществующего раздела не
            # наблюдался (§2.3, честное отсутствие).
            'section_state': (
                section['state'] if section else SECTION_STATE_MISSING
            ),
            'waves_count': sum(1 for keys in wave_keys.values() if key in keys),
            'increments_count': sections_count,
            'accepted_count': sum(
                1 for increment in hits
                if statuses.get(increment.pk) in ACCEPTED_STATUSES
            ),
            'has_gap': sections_count == 0,
        }
        order = sections.get(key, {}).get('order', _ORDER_MISSING)
        indexed.append(((order, key), row))
    indexed.sort(key=lambda item: item[0])
    rows = [row for _, row in indexed]

    return {
        'coverage_applied': True,
        'section_scope': scope,
        'section_coverage': rows,
        # Правило 4 §5.8.1: ровно коды с `has_gap=true`, из тех же строк.
        'uncovered_sections': [row['code'] for row in rows if row['has_gap']],
        # §5.3.1: цикл вне области не отвязывается, а диагностируется. Цикл
        # считается вне области, только если разделы у него есть и ни один не
        # входит в область; цикл без разделов не обвиняется — доказательства нет.
        'out_of_scope_waves': sum(
            1 for keys in wave_keys.values()
            if keys and not (keys & scope_keys)
        ),
    }


def build_increments_snapshot(project, stage):
    """Снимок К3 для этапа ``stage`` проекта ``project`` (§4, §5.6).

    ``payload_version`` считается **на факт** (§7.1): версия зависит от состава
    комплектов и (с пакетом С13) от блока покрытия, но не от момента вызова —
    поэтому ``generated_at`` в хеш не входит. Два вызова подряд по неизменному
    факту дают одну версию.

    Raises:
        IncrementExternalIdMissing: в этапе есть комплект без ``external_id``
            (ни в реестре, ни в денормализованном поле). Снимок в этом случае
            **не собирается** — дополнение 2.6 (`К3-6`), §2.3/§4.
    """
    wave_ids = stage_wave_ids(project, stage.external_id)
    increments = _stage_increments(project, wave_ids)
    registry = _registry_external_ids(
        project, [str(increment.pk) for increment in increments],
    )
    # Дополнение 2.6 (`К3-6`, вариант «в»): комплект без `external_id` —
    # честный отказ, а не `null` и не молча выкинутая строка. `null` приёмник
    # отклоняет вместе со всем снимком (§4), а выкинутая строка превращается в
    # ложь о покрытии: `increments_count` падает, `has_gap` становится `true`,
    # и ГИП читает «раздел не отгружается» вместо «данные СОД неполны».
    gaps = snapshot_gaps(increments, registry)
    if gaps:
        logger.warning(
            'снимок К3 не отдан: этап %r проекта %s, комплектов без '
            'external_id: %s (%s) — §4, дрейф данных',
            stage.external_id, project.code, len(gaps),
            ', '.join(str(gap['increment_id']) for gap in gaps),
        )
        raise IncrementExternalIdMissing(gaps)
    rows = [_increment_row(increment, registry) for increment in increments]
    unassigned = unassigned_increments(project)
    coverage = section_coverage(project, stage, wave_ids, increments)

    # Покрытие входит в канонический JSON факта: смена области в ГИП меняет
    # `payload_version` снимка, даже если комплекты не менялись (§5.8.1 п. 3).
    fact = {
        'schema_version': SCHEMA_SETS,
        'release_stage_external_id': stage.external_id,
        'project_code': project.code,
        'increments': rows,
        'unassigned_increments': unassigned,
        'coverage_applied': coverage['coverage_applied'],
        'section_scope': coverage['section_scope'],
        'section_coverage': coverage['section_coverage'],
        'uncovered_sections': coverage['uncovered_sections'],
        'out_of_scope_waves': coverage['out_of_scope_waves'],
    }
    payload = dict(fact)
    payload['payload_version'] = f'{SCHEMA_SETS}.{_digest12(fact)}'
    payload['generated_at'] = iso_z(timezone.now())
    return payload


__all__ = [
    'ACCEPTED_STATUSES',
    'IncrementExternalIdMissing',
    'REGISTRY_OBJECT_TYPE_INCREMENT',
    'SCHEMA_SETS',
    'build_increments_snapshot',
    'section_coverage',
    'stage_wave_ids',
    'unassigned_increments',
]
