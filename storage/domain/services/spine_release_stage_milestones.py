"""Вехи этапа выпуска: поэлементный приём §5.3 шага 3 и факт вехи (§7.1).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5, §5.2 (схема
``milestones[]``: ``external_id``, ``formulation``, ``milestone_type``,
``planned_date``), §5.3 шаг 3 (новые создаются, изменённые обновляются,
отсутствующие отменяются, отклонённые попадают в ``rejected[]``), §5.4
(ничего не исчезает бесследно), §7.1 (версия на факт).

Модуль вынесен из ``spine_release_stages`` правилом репозитория «файл ≤ 800
строк» (AGENTS.md 1.4): приём этапа — запись, реестр, область и ответ §5.3, а
вехи — отдельная тема со своими правилами (поштучный разбор, состояния,
отмена), и живут они отдельной таблицей (миграция ``0063``). Публичные имена
реэкспортируются из ``spine_release_stages`` и из ``storage.domain.services``,
поэтому вызывающий код (``external_api``) править не пришлось.

Правила приёма (чистая функция :func:`merge_milestones`, БД не трогает):

* приходит **полный** набор вех; строка адресуется ``external_id``;
* новая веха создаётся ``active`` (``accepted``), изменённая обновляется
  (``accepted``), совпавшая не пишется (``duplicates``), повтор
  ``external_id`` внутри одного набора — тоже повтор;
* веха, **пропавшая из полного набора**, переводится в ``state="cancelled"`` и
  остаётся строкой — это состояние, а не удаление; повторно присланная веха
  снова становится ``active``;
* веха, которую **нельзя разобрать** (нет ``external_id``/``formulation``,
  испорченная дата, слишком длинное поле), не роняет конверт — она попадает в
  ``rejected[]`` со своим индексом, а остальные вехи принимаются (``partial``,
  §5.3 шаг 6).

**Отклонённая веха не отменяет принятую.** ``cancelled`` ставится только тому
``external_id``, которого **нет** в присланном наборе. Если элемент присутствует
в наборе, но не прошёл разбор, основание для отмены не наступило (§5.3:
«отсутствующий ``external_id`` → ``cancelled``»), поэтому такой
``external_id`` защищён от отмены: опечатка в дате одной вехи не должна гасить
реальный факт этапа и двигать его версию (M-1 приёмочного аудита С4+С12).
"""

import hashlib
from dataclasses import dataclass, field

from django.utils.dateparse import parse_date

from storage.domain.services.spine_release_stage_fields import (
    MILESTONE_EXTERNAL_ID_MAX_LENGTH,
    MILESTONE_FORMULATION_MAX_LENGTH,
    MILESTONE_TYPE_MAX_LENGTH,
    _text,
)
from storage.domain.services.spine_external_ids import STATUS_OK
from storage.domain.services.spine_sections import canonical_json
from storage.domain.services.spine_stage_scope import ReleaseStageRejected
from storage.domain.spine_models import SpineReleaseStageMilestone

# ``partial`` — статус §5.3 шага 6 для конверта с отклонёнными вехами.
STATUS_PARTIAL = 'partial'

MILESTONE_ACTIVE = SpineReleaseStageMilestone.STATE_ACTIVE
MILESTONE_CANCELLED = SpineReleaseStageMilestone.STATE_CANCELLED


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

    @property
    def active_count(self):
        """Сколько вех набора активно — счётчик ``duplicates`` у повтора этапа.

        Отменённая веха остаётся строкой, но **принятым элементом конверта не
        является** (см. докстринг выше), поэтому повтор этапа считает повторы
        только по активным вехам: иначе один и тот же ответ смешивал бы два
        правила счёта (M-3 приёмочного аудита С4+С12).
        """
        return sum(
            1 for item in self.milestones
            if item.get('state') == MILESTONE_ACTIVE
        )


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
    Такой ``external_id`` **не отменяется**: он присутствует в наборе, значит
    основание для ``cancelled`` (отсутствие в полном наборе) не наступило.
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

    # ``external_id`` отклонённых элементов защищены от отмены: элемент
    # физически пришёл, отказ — по его форме, а не по отсутствию.
    protected = {
        item['external_id'] for item in rejected
        if isinstance(item.get('external_id'), str) and item['external_id']
    }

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
        if key in protected:
            # ``external_id`` пришёл, но элемент отклонён: основание для
            # отмены (отсутствие в наборе) не наступило — состояние вехи
            # остаётся прежним, в том числе ``active``.
            result.append(previous)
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


__all__ = [
    'MILESTONE_ACTIVE',
    'MILESTONE_CANCELLED',
    'STATUS_PARTIAL',
    'MilestoneMerge',
    'merge_milestones',
    'milestone_fact',
    'milestone_facts',
    'milestone_payload_hash',
]
