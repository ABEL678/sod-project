"""Скорость цикла из оценок **принятых** комплектов (Ф2.1, шаг 2, К4).

Требование К4 («скорость и прогноз», ``docs/SPINE_CONTRACTS_K1_K5.md`` §5.6,
§5.8.1): отдавать ГИП «что уже принято» — нормо-часы принятых комплектов.
Контракт спайна здесь **только читается**: сам эндпоинт К4
(``/projects/{code}/speed/``) остаётся объявленным и неподнятым (П3: ``501``
до Ф2.1/Ф2.2), этот модуль — источник данных для него и для интерфейса СОД.

Правила расчёта:

* **принятость** — статус **комплекта** (``Increment``): ``accepted`` или
  ``accepted_with_remarks``. Черновик, готовый, предъявленный и отклонённый
  комплект в скорость не входят. Статус берётся по правилу §5.8.1 п. 9
  (``К3-1``): последняя запись ``IncrementStatusLog``, а если журнала нет
  вовсе — поле ``Increment.status`` («журнал → резерв на поле»);
* **нормо-часы** — оценки заданий цикла (``TaskEstimate``). Точнее «принятость»
  на уровне задания в СОД пока невыразима: связи «задание ↔ комплект»
  (``DesignTask`` ↔ ``Increment``) нет, задание привязано к **циклу**
  (``DesignTask.wave``). Поэтому при наличии в цикле хотя бы одного принятого
  комплекта в скорость цикла идут оценки всех его заданий — это ближайшее
  выразимое приближение, и оно названо честно, а не выдано за точное
  отнесение. Когда связь «задание ↔ комплект» появится, уточняется здесь
  (одна точка), а не у потребителей;
* **проверяемость**: рядом с суммой отдаётся число принятых комплектов и
  число заданий — по ним значение можно пересчитать вручную.

Остаток требования К4 (прогноз, отклонение от плана) в этот шаг не входит —
в ``docs/MASTER_SPEC_4.0.md`` это отмечено как R8-часть 2 и R20.
"""

from collections import Counter
from decimal import Decimal

from django.db.models import Count, Sum

from storage.domain.estimate_models import NORM_HOURS_QUANTUM, TaskEstimate

# Статусы «принято» (§5.6, §5.8.1: ``accepted_count``). Тот же набор, что
# ``waves.domain.k3_sets.ACCEPTED_STATUSES``; равенство проверяется тестом —
# два определения одного понятия не должны разъезжаться молча (импорт оттуда
# сюда тянул бы сборку снимка К3 в домен оценок).
ACCEPTED_INCREMENT_STATUSES = frozenset({'accepted', 'accepted_with_remarks'})


def _current_increment_statuses(increments) -> dict:
    """Текущий статус комплектов: последняя запись журнала, иначе поле.

    Правило §5.8.1 п. 9 (``К3-1``): «журнал → резерв на поле». Комплект,
    заведённый в обход сервиса смены статуса (импорт, фикстура, скрипт), не
    имеет записей ``IncrementStatusLog`` — без резерва он молча выпал бы из
    скорости, хотя факт приёмки у него есть.
    """
    from waves.domain.models import IncrementStatusLog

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


def _increment_counters(project) -> tuple:
    """Счётчики комплектов по циклам: ``(принятые, все)``."""
    from waves.domain.models import Increment

    increments = list(
        Increment.objects.filter(project=project).only('pk', 'wave_id', 'status')
    )
    statuses = _current_increment_statuses(increments)
    accepted = Counter()
    total = Counter()
    for increment in increments:
        total[increment.wave_id] += 1
        if statuses[increment.pk] in ACCEPTED_INCREMENT_STATUSES:
            accepted[increment.wave_id] += 1
    return accepted, total


def _estimate_totals(project) -> dict:
    """Суммы оценок и число заданий по циклам — один запрос."""
    rows = (
        TaskEstimate.objects
        .filter(project=project, task__wave__isnull=False)
        .values('task__wave_id')
        .annotate(total=Sum('norm_hours'), tasks=Count('task_id'))
    )
    return {row['task__wave_id']: row for row in rows}


def cycle_speed(project) -> dict:
    """Скорость по циклам проекта: строки циклов плюс сводка.

    Строка цикла: ``norm_hours`` (сумма оценок заданий цикла),
    ``tasks_count``, ``increments_count``, ``accepted_increments_count``,
    ``is_accepted`` («есть принятый комплект») и ``accepted_norm_hours`` —
    вклад цикла в скорость (ноль, если принятых комплектов нет).

    Сводка ``summary``: число циклов с принятыми комплектами, суммарные
    принятые нормо-часы, число принятых комплектов и производная скорость
    «нормо-часы на принятый цикл» (``None``, если принятых циклов нет —
    ноль здесь означал бы «работали мгновенно», а не «данных нет»).
    """
    from waves.domain.models import Wave

    accepted, total = _increment_counters(project)
    totals = _estimate_totals(project)

    wave_ids = set(accepted) | set(total) | set(totals)
    rows = []
    for wave in (
        Wave.objects.filter(project=project, pk__in=wave_ids).order_by('number')
    ):
        row = totals.get(wave.pk, {})
        hours = row.get('total') or Decimal('0')
        accepted_count = accepted.get(wave.pk, 0)
        rows.append({
            'wave_id': wave.pk,
            'wave_number': wave.number,
            'wave_status': wave.status,
            'increments_count': total.get(wave.pk, 0),
            'accepted_increments_count': accepted_count,
            'tasks_count': row.get('tasks') or 0,
            'norm_hours': hours,
            'is_accepted': accepted_count > 0,
            'accepted_norm_hours': hours if accepted_count else Decimal('0'),
        })

    accepted_rows = [row for row in rows if row['is_accepted']]
    accepted_hours = sum(
        (row['accepted_norm_hours'] for row in accepted_rows), Decimal('0'),
    )
    per_cycle = None
    if accepted_rows:
        per_cycle = (accepted_hours / len(accepted_rows)).quantize(
            NORM_HOURS_QUANTUM,
        )

    return {
        'cycles': rows,
        'summary': {
            'cycles_total': len(rows),
            'cycles_accepted': len(accepted_rows),
            'accepted_increments_count': sum(
                row['accepted_increments_count'] for row in accepted_rows
            ),
            'accepted_norm_hours': accepted_hours,
            'norm_hours_per_accepted_cycle': per_cycle,
        },
    }


def _decimal_str(value) -> str | None:
    if value is None:
        return None
    return str(value.quantize(NORM_HOURS_QUANTUM))


def speed_payload(data: dict) -> dict:
    """Представление для JSON-API: числа строками, без потери точности."""
    summary = data['summary']
    return {
        'summary': summary | {
            'accepted_norm_hours': _decimal_str(summary['accepted_norm_hours']),
            'norm_hours_per_accepted_cycle': _decimal_str(
                summary['norm_hours_per_accepted_cycle'],
            ),
        },
        'cycles': [
            row | {
                'norm_hours': _decimal_str(row['norm_hours']),
                'accepted_norm_hours': _decimal_str(row['accepted_norm_hours']),
            }
            for row in data['cycles']
        ],
    }
