"""Комплект без ``external_id``: отчёт и предохранитель снимка К3 (§4, `К3-6`).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.6 (**дополнение
2.6**, 15.12.2026): §1.2 (идентификатор присваивает сторона-источник; формат
`inc:{project_code}:{number}` — рекомендация), §2.3 (`409 state_conflict` на
чтении, `details.reason="increment_external_id_missing"`), §4 (схема строки
`increments[]`: `external_id` обязателен и непуст) и §7.2 (реестр
`spine_external_id` — единственный источник истины о соответствии, поле
`Increment.external_id` — денормализация и резерв).

**Зачем модуль.** С пакетом К3-6 идентификатор присваивается при создании
комплекта и пишется в реестр (`waves/domain/models.py`, `Increment.save`;
`waves/domain/increment_registry.py`), поэтому состояние «комплект без
идентификатора» через контракт недостижимо. Достижимо оно мимо контракта:
легаси-данные до миграции, ручная правка в админке, `UPDATE`/`loaddata` в обход
`save()`, отказ реестра с мягким WARNING-ом. Такие комплекты обязан **называть**
отчёт (этот модуль), а снимок К3 — **честно отказывать** вместо `null` или
молча выкинутой строки: `null` приёмник отклоняет целиком, а выкинутая строка
превращается в ложь о покрытии (`increments_count` падает, `has_gap` становится
`true`, и приёмник читает «раздел не отгружается» вместо «данные СОД неполны»).

Домен чистый: только модели и доменные сервисы реестра — ни вьюх, ни схем
запросов, ни вывода в stdout (вывод отчёта — management-команда
`report_increment_external_id_gaps`).
"""

import logging

from storage.domain.spine_models import SpineExternalId
from storage.domain.services import list_external_ids
from waves.domain.models import Increment

logger = logging.getLogger(__name__)

# `details.reason` отказа снимка (§2.3, §4 дополнения 2.6). Строка одна на обе
# стороны: приёмник разбирает её как машинный признак, а не как текст ошибки.
MISSING_EXTERNAL_ID_REASON = 'increment_external_id_missing'

# Тип объекта реестра для комплекта (§7.2).
REGISTRY_OBJECT_TYPE_INCREMENT = SpineExternalId.ObjectType.INCREMENT


class IncrementExternalIdMissing(Exception):
    """Снимок К3 или К5 невозможен: у комплектов нет ``external_id`` (§4).

    ``increments`` — перечень комплектов (``increment_id``, ``number``,
    ``project_code``). Исключение доменное, без привязки к DRF: HTTP-конверт
    (`409 state_conflict` + ``details``) собирает вьюха
    (``external_api/views_k3.py``, ``external_api/views_k5.py``), потому что
    конверт ошибок — часть транспортного слоя (§2.2).
    """

    def __init__(self, increments):
        self.increments = list(increments)
        super().__init__(
            'снимок не отдан: у {} комплектов нет external_id (§4)'.format(
                len(self.increments),
            ),
        )


def gap_row(increment) -> dict:
    """Один комплект в перечне отказа — минимум для адресации человеком.

    ``external_id`` в строке нет по определению: его отсутствие и есть причина
    отказа. ``increment_id`` (PK СОД) нужен, чтобы дефект можно было найти в
    админке, ``number``/``project_code`` — чтобы назвать его человеку.
    """
    return {
        'increment_id': increment.pk,
        'number': increment.number,
        'project_code': increment.project.code,
    }


def registry_external_ids(project, increments) -> dict:
    """``external_id`` комплектов из реестра (§7.2) — ключ: PK комплекта строкой.

    Читается только **активная** строка: закрытая строка (комплект удалён,
    `is_active=False`) идентификатором не является — реестр append-only, и
    `list_external_ids(active_only=True)` показывает действующие соответствия.
    Поэтому «запись реестра закрыта или удалена» — это не отказ снимка: он
    возвращается к денормализации, а отказом становится только пустое значение
    в обоих источниках.
    """
    keys = [str(increment.pk) for increment in increments]
    if not keys:
        return {}
    rows = list_external_ids(
        project=project,
        object_type=REGISTRY_OBJECT_TYPE_INCREMENT,
        active_only=True,
    ).filter(object_id__in=keys)
    return {row.object_id: row.external_id for row in rows}


def snapshot_gaps(increments, registry) -> list:
    """Комплекты, у которых нет идентификатора **ни** в реестре, **ни** в поле.

    Порядок источника — как в снимке К3 (§7.2): реестр, затем денормализация.
    Пустая строка приравнивается к отсутствию: приёмник отклоняет снимок и на
    `""` тоже, потому что схема строки требует непустого значения (§4).
    """
    gaps = []
    for increment in increments:
        resolved = (
            registry.get(str(increment.pk)) or increment.external_id or ''
        )
        if str(resolved).strip():
            continue
        gaps.append(gap_row(increment))
    return gaps


def collect_gaps(project=None) -> list:
    """Отчётный запрос: «есть ли комплекты без ``external_id`` сейчас».

    Читает **весь** проект (или все проекты), а не только этап: дефект данных
    принадлежит комплекту, а не этапу — иначе один и тот же комплект пришлось
    бы искать по каждому этапу отдельно. Ничего не пишет, ничего не чинит:
    исправление — бэкфилл/повторное присвоение, а не отчёт.
    """
    queryset = (
        Increment.objects
        .select_related('project')
        .order_by('project__code', 'number')
    )
    if project is not None:
        queryset = queryset.filter(project=project)
    increments = list(queryset)

    by_project = {}
    for increment in increments:
        by_project.setdefault(increment.project_id, []).append(increment)

    gaps = []
    for items in by_project.values():
        registry = registry_external_ids(items[0].project, items)
        gaps.extend(snapshot_gaps(items, registry))
    return gaps


__all__ = [
    'IncrementExternalIdMissing',
    'MISSING_EXTERNAL_ID_REASON',
    'collect_gaps',
    'gap_row',
    'registry_external_ids',
    'snapshot_gaps',
]
