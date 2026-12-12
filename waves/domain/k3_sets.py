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
"""

import hashlib
import logging
from collections import defaultdict

from django.utils import timezone

from storage.domain.spine_models import SpineExternalId
from storage.domain.services import canonical_json, iso_z, list_external_ids
from waves.domain.models import Increment, IncrementItem, Wave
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
    """Строка ``increments[]``. Текущее состояние, не история (§5.6)."""
    return {
        'external_id': registry.get(str(increment.pk)) or increment.external_id,
        'number': increment.number,
        'name': increment.name,
        'status': increment.status,
    }


def build_increments_snapshot(project, stage):
    """Снимок К3 для этапа ``stage`` проекта ``project`` (§4, §5.6).

    ``payload_version`` считается **на факт** (§7.1): версия зависит от состава
    комплектов и (с пакетом С13) от блока покрытия, но не от момента вызова —
    поэтому ``generated_at`` в хеш не входит. Два вызова подряд по неизменному
    факту дают одну версию.
    """
    wave_ids = stage_wave_ids(project, stage.external_id)
    increments = _stage_increments(project, wave_ids)
    registry = _registry_external_ids(
        project, [str(increment.pk) for increment in increments],
    )
    rows = [_increment_row(increment, registry) for increment in increments]
    unassigned = unassigned_increments(project)

    fact = {
        'schema_version': SCHEMA_SETS,
        'release_stage_external_id': stage.external_id,
        'project_code': project.code,
        'increments': rows,
        'unassigned_increments': unassigned,
    }
    payload = dict(fact)
    payload['payload_version'] = f'{SCHEMA_SETS}.{_digest12(fact)}'
    payload['generated_at'] = iso_z(timezone.now())
    return payload


__all__ = [
    'REGISTRY_OBJECT_TYPE_INCREMENT',
    'SCHEMA_SETS',
    'build_increments_snapshot',
    'stage_wave_ids',
    'unassigned_increments',
]
