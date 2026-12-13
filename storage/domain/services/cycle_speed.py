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
  комплекта в поле попадают нормо-часы **всех** заданий цикла.
* **имя говорит правду о приближении.** Поле называется
  ``norm_hours_cycles_with_acceptance`` — «н/ч циклов, в которых есть
  приёмка», а не «принятые нормо-часы»: это объём, а не темп, и он
  систематически завышен (только вверх; при ``K`` комплектах в цикле и одном
  принятом — до ``(K−1)/K`` лишнего). Рядом в ``summary`` стоят явные признаки
  — ``approximation: True`` и ``basis: 'cycles_with_acceptance'``, — чтобы
  потребитель API (ГИП, К4, панель Ф2.2) не смог прочитать приближение как
  точное значение. Плюс ``not_implemented`` в JSON-API перечисляет
  ``task_level_acceptance``: «принятость» на уровне задания не реализована.
  Когда связь «задание ↔ комплект» появится, уточняется здесь (одна точка),
  а не у потребителей;
* **проверяемость**: рядом с суммой отдаётся число принятых комплектов, всех
  комплектов, циклов и заданий — по ним значение можно пересчитать вручную.

Остаток требования К4 (прогноз, burn-up, отклонение от плана) в этот шаг не
входит — в ``docs/MASTER_SPEC_4.0.md`` это отмечено как R8-часть 2 и R20.

**Отдача этапу (К4 спайна, ``waves.domain.k4_speed``).** Необязательный
параметр ``wave_ids`` ограничивает расчёт набором циклов этапа — это тот же
фильтр по группировке, что у К3 (:func:`waves.domain.k3_sets.stage_wave_ids`),
а не второй его вариант. Без параметра поведение прежнее: скорость по всему
проекту для интерфейса СОД.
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


def current_increment_statuses(increments) -> dict:
    """Текущий статус комплектов: последняя запись журнала, иначе поле.

    Правило §5.8.1 п. 9 (``К3-1``): «журнал → резерв на поле». Комплект,
    заведённый в обход сервиса смены статуса (импорт, фикстура, скрипт), не
    имеет записей ``IncrementStatusLog`` — без резерва он молча выпал бы из
    скорости, хотя факт приёмки у него есть.

    Функция **публичная** с шага Ф2.2 (R5-часть 2): правило «журнал → резерв на
    поле» нужно и панели цикла (``waves.domain.cycle_panel``) — второй копии
    этого правила в репозитории быть не должно, иначе понятие «принят»
    разъедется между скоростью и burn-up.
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


def _increment_counters(project, wave_ids=None) -> tuple:
    """Счётчики комплектов по циклам: ``(принятые, все)``.

    ``wave_ids`` — ограничение набором циклов (фильтр по группировке этапа,
    К4 спайна). ``None`` — весь проект (интерфейс СОД), пустой список — «циклов
    нет»: это разные вещи, поэтому проверка ``is not None``, а не «истинность».
    """
    from waves.domain.models import Increment

    queryset = Increment.objects.filter(project=project)
    if wave_ids is not None:
        queryset = queryset.filter(wave_id__in=wave_ids)
    increments = list(queryset.only('pk', 'wave_id', 'status'))
    statuses = current_increment_statuses(increments)
    accepted = Counter()
    total = Counter()
    for increment in increments:
        total[increment.wave_id] += 1
        if statuses[increment.pk] in ACCEPTED_INCREMENT_STATUSES:
            accepted[increment.wave_id] += 1
    return accepted, total


def _estimate_totals(project, wave_ids=None) -> dict:
    """Суммы оценок и число заданий по циклам — один запрос.

    ``wave_ids`` — то же ограничение, что у :func:`_increment_counters`:
    скорость этапа не должна видеть оценки чужих циклов.
    """
    queryset = TaskEstimate.objects.filter(
        project=project, task__wave__isnull=False,
    )
    if wave_ids is not None:
        queryset = queryset.filter(task__wave_id__in=wave_ids)
    rows = (
        queryset
        .values('task__wave_id')
        .annotate(total=Sum('norm_hours'), tasks=Count('task_id'))
    )
    return {row['task__wave_id']: row for row in rows}


def cycle_speed(project, wave_ids=None) -> dict:
    """Скорость по циклам проекта: строки циклов плюс сводка.

    ``wave_ids`` — необязательное ограничение набором циклов: фильтр **по
    группировке циклов** (``Wave.release_stage_external_id``), тот же, что у
    К3. Задаёт его вызывающий через ``waves.domain.k3_sets.stage_wave_ids`` —
    второй реализации этого фильтра не заводится. ``None`` — весь проект
    (интерфейс СОД); пустой список — у этапа нет циклов, поэтому пустая
    сводка, а не «все циклы проекта».

    **С заданным набором строки строятся по всем циклам набора**, включая
    циклы без комплектов и без оценок (строка с нулями, ``cycles_total`` их
    считает): выпадать из знаменателя цикл этапа не должен (§4.1, §4.5).

    Строка цикла: ``norm_hours`` (сумма оценок заданий цикла),
    ``tasks_count``, ``increments_count``, ``accepted_increments_count``,
    ``is_accepted`` («есть принятый комплект») и
    ``norm_hours_cycles_with_acceptance`` — вклад цикла в скорость: нормо-часы
    этого цикла, если в нём есть приёмка, иначе ноль. **Это приближение**
    (задание ↔ комплект невыразимо): в значение входят оценки всех заданий
    цикла, а не только тех, что вошли в принятый комплект.

    Сводка ``summary``: ``approximation`` (всегда ``True``) и
    ``basis='cycles_with_acceptance'`` — признаки базы расчёта для
    потребителя API; ``cycles_total`` / ``cycles_accepted``,
    ``increments_count`` / ``accepted_increments_count`` — счётчики, по
    которым цифру видно насквозь; ``norm_hours_cycles_with_acceptance`` —
    сумма по циклам с приёмкой; ``norm_hours_per_accepted_cycle`` —
    производная «нормо-часы на принятый цикл» (``None``, если принятых
    циклов нет — ноль здесь означал бы «работали мгновенно», а не «данных
    нет»).
    """
    from waves.domain.models import Wave

    accepted, total = _increment_counters(project, wave_ids)
    totals = _estimate_totals(project, wave_ids)

    if wave_ids is not None:
        # Ограничение задано — строки строятся по **всем** циклам этапа, а не
        # только по тем, у которых есть комплект или оценка. Иначе вновь
        # созданный цикл этапа молча выпадал бы из ``cycles[]`` и из
        # ``cycles_total``, и знаменатель «сколько всего циклов» был бы меньше
        # факта (§4.1: ``cycles_total`` — знаменатель; §4.5: ноль обязан быть
        # отличим от «величины нет»). Строка такого цикла честно нулевая:
        # ``increments_count: 0``, ``tasks_count: 0``, ``norm_hours: "0.00"`` —
        # это и есть «оценок не заводили», а не отсутствие источника.
        ids = set(wave_ids)
    else:
        # Без ограничения (интерфейс СОД) поведение прежнее: строка цикла
        # появляется только там, где есть что показать.
        ids = set(accepted) | set(total) | set(totals)
    rows = []
    for wave in (
        Wave.objects.filter(project=project, pk__in=ids).order_by('number')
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
            'norm_hours_cycles_with_acceptance': (
                hours if accepted_count else Decimal('0')
            ),
        })

    accepted_rows = [row for row in rows if row['is_accepted']]
    accepted_hours = sum(
        (
            row['norm_hours_cycles_with_acceptance']
            for row in accepted_rows
        ),
        Decimal('0'),
    )
    per_cycle = None
    if accepted_rows:
        per_cycle = (accepted_hours / len(accepted_rows)).quantize(
            NORM_HOURS_QUANTUM,
        )

    return {
        'cycles': rows,
        'summary': {
            # Признаки приближения рядом с числом, а не только в докстринге:
            # иначе потребитель читает сумму как «принятые нормо-часы».
            'approximation': True,
            'basis': 'cycles_with_acceptance',
            'cycles_total': len(rows),
            'cycles_accepted': len(accepted_rows),
            'increments_count': sum(total.values()),
            'accepted_increments_count': sum(
                row['accepted_increments_count'] for row in accepted_rows
            ),
            'norm_hours_cycles_with_acceptance': accepted_hours,
            'norm_hours_per_accepted_cycle': per_cycle,
        },
    }


def _decimal_str(value) -> str | None:
    if value is None:
        return None
    return str(value.quantize(NORM_HOURS_QUANTUM))


def speed_payload(data: dict) -> dict:
    """Представление для JSON-API: числа строками, без потери точности.

    Признаки приближения (``approximation`` / ``basis``) и счётчики сводки
    проходят через это представление без изменений — потребитель видит базу
    расчёта рядом с числом.
    """
    summary = data['summary']
    return {
        'summary': summary | {
            'norm_hours_cycles_with_acceptance': _decimal_str(
                summary['norm_hours_cycles_with_acceptance'],
            ),
            'norm_hours_per_accepted_cycle': _decimal_str(
                summary['norm_hours_per_accepted_cycle'],
            ),
        },
        'cycles': [
            row | {
                'norm_hours': _decimal_str(row['norm_hours']),
                'norm_hours_cycles_with_acceptance': _decimal_str(
                    row['norm_hours_cycles_with_acceptance'],
                ),
            }
            for row in data['cycles']
        ],
    }
