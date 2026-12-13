"""Аналитическая панель цикла — Ф2.2, R5-часть 2 (К4: burn-up, отклонение, прогноз).

Предмет шага — **только аналитика по уже принятым комплектам**. Календарь
событий цикла (R7: планёрка, предъявление, разбор) — отдельный следующий шаг,
здесь его нет и быть не должно.

Источник истины по данным — журнал ``IncrementStatusLog`` и модели проекта; в
этом модуле **нет** второго расчёта скорости: он берёт
:func:`storage.domain.services.cycle_speed.cycle_speed` как есть (со всеми его
маркерами приближения) и добавляет к нему три величины:

1. **burn-up по разделам ПП № 87.** Накопительная динамика приёмки по датам в
   разрезе разделов. Единица — **принятые комплекты**, а не нормо-часы:
   ``TaskEstimate`` привязана к заданию цикла, а связи «задание ↔ комплект» и
   «раздел ↔ нормо-часы» в СОД нет, поэтому «нормо-часы раздела по датам»
   невыразимы. Считать их через долю документов было бы выдумкой, а не
   приближением; поэтому единица названа прямо (``unit='increments'``), а
   нормо-часы по разделам вынесены в ``not_available`` с причиной.
   Дата приёмки комплекта — **первый** переход в принятый статус по журналу
   (комплект, который приняли, вернули и приняли снова, датируется первым
   принятием). Принятый комплект без записи журнала (импорт, фикстура) в ряд
   не попадает: даты у него нет, а придуманная дата хуже отсутствия — он
   учтён в ``undated_accepted`` и в счётчиках, но не в графике.
2. **Отклонение от плана.** Единственная честная база плана **по датам** в
   СОД — ``Wave.end_date``: плановая дата окончания цикла, которую ведёт лид
   (``PLAN_BASIS = 'wave_end_date'``). У отклонения по датам два состояния, и
   они различимы: ``fact`` — цикл принят полностью, дата приёмки известна;
   ``forecast`` — цикл не принят, отклонение считается от прогнозной даты и
   помечено признаком ``approximation``. Плановую дату лид может перенести —
   отклонение считается от **текущего** плана, а не от замороженного базового;
   это сказано в докстринге и в подписи на панели.
   **Отклонение по объёму** (чел-часы) считается с шага «плановый объём по
   разделам»: план вводят руководители разделов (решение владельца), факт —
   оценки заданий (:mod:`storage.domain.services.plan_volume`). Панель берёт
   готовый агрегат этого сервиса (``plan_deviation['volume']``) и снимает
   строку ``planned_norm_hours_volume`` из ``not_available``, как только план
   введён; пока плана нет — строка остаётся с причиной, а не с нулём.
   Этап (``SpineReleaseStage.planned_end_date``) базой дат не выбран: панель
   показывает проект целиком (у проекта может быть несколько этапов), и
   сравнение с планом этапа — предмет К4-снимка, а не этой панели.
3. **Прогноз даты приёмки.** Метод — линейная экстраполяция фактического темпа
   приёмки: темп = (число принятых − 1) / дни между первым и последним
   принятием, дата = последнее принятие + остаток / темп, округлённый вверх.
   Оговорка «при сохранении темпа» встроена в текст метода (``method`` и
   ``note``) и в подпись панели. Данных «мало» — это проверяемое условие, а не
   вежливость: нужно не меньше ``MIN_FORECAST_POINTS`` принятий и не меньше
   ``MIN_FORECAST_WINDOW_DAYS`` дней наблюдаемого окна. Не выполнено — статус
   ``insufficient_data`` с причиной; цифра из воздуха не выдаётся. Время,
   прошедшее с последнего принятия, в темп не входит — консервативно было бы
   его учитывать (темп падает), поэтому оговорка прямо говорит, что темп
   взят по наблюдаемому окну.

Модуль доменный: только модели и один явный вход :func:`cycle_panel`, плюс
:func:`panel_payload` для JSON. Ни вьюх, ни разбора query-параметров.
"""

from collections import Counter, defaultdict
from datetime import timedelta
import math

from django.utils import timezone

from storage.domain.services import (
    ACCEPTED_INCREMENT_STATUSES,
    current_increment_statuses,
)
from storage.domain.services.cycle_speed import cycle_speed
from waves.domain.release_stage_grouping import section_code_key

# База сравнения для «отклонения от плана» — плановая дата окончания цикла.
PLAN_BASIS = 'wave_end_date'

# Метод прогноза — назван, чтобы потребитель не принимал экстраполяцию за факт.
FORECAST_METHOD = 'pace_extrapolation'

# Порог достаточности данных для прогноза (проверяемое условие, не эвристика).
MIN_FORECAST_POINTS = 3
MIN_FORECAST_WINDOW_DAYS = 7

# Ключ «раздел неизвестен»: у документа не заполнен раздел.
NO_SECTION_CODE = None
NO_SECTION_NAME = 'Без раздела'
# Порядок сортировки для разделов, которых нет в составе проекта.
_ORDER_UNKNOWN = 10 ** 8

# Статусы, означающие приёмку, — из одного источника со скоростью (не копия).
_ACCEPTED_STATUSES = frozenset(ACCEPTED_INCREMENT_STATUSES)

# Чего в панели нет и почему. Тот же приём «не реализовано ≠ всё хорошо», что
# в снимке К4 (``waves.domain.k4_speed``): отсутствие величины названо строкой
# с причиной, а не нулём и не молчанием.
NOT_AVAILABLE = (
    (
        'norm_hours_by_section',
        'нормо-часы по разделам не считаются: оценка (TaskEstimate) привязана '
        'к заданию цикла, связи «задание ↔ комплект» и «раздел ↔ нормо-часы» '
        'в СОД нет. Burn-up идёт в принятых комплектах (unit=increments)',
    ),
    (
        'planned_norm_hours_volume',
        'отклонения по объёму нет: плановый объём (нормо-часы «план») не введён '
        'ни одним руководителем раздела — сравнивать не с чем. Отклонение '
        'считается по датам, база — Wave.end_date',
    ),
    (
        'stage_plan_deviation',
        'план этапа (SpineReleaseStage.planned_end_date) базой не выбран: '
        'панель проектная и не выбирает этап; сравнение с планом этапа — '
        'предмет снимка К4',
    ),
)


def not_available_rows() -> list:
    """Перечень «объявлено, но не считается» — по строке на величину."""
    return [
        {'field': field, 'reason': reason}
        for field, reason in NOT_AVAILABLE
    ]


def _with_plan_volume_rows(rows, volume_report) -> list:
    """Строка ``planned_norm_hours_volume`` — только пока плана действительно нет.

    Плановый объём в чел-часах вводят руководители разделов (решение
    владельца), и с этого шага отклонение по объёму **считается**
    (:mod:`storage.domain.services.plan_volume`). Держать запись
    «не считается» при введённом плане было бы враньём, поэтому строка
    снимается, как только план есть хотя бы по одному разделу. Пока плана
    нет — строка остаётся, но с причиной, которая называет это состояние
    (а не прежнюю формулировку «в СОД не хранится»).
    """
    from storage.domain.services import plan_volume

    reason = plan_volume.plan_volume_not_available_reason(volume_report)
    if reason is None:
        return [
            row for row in rows
            if row['field'] != 'planned_norm_hours_volume'
        ]
    return [
        row | {'reason': reason} if row['field'] == 'planned_norm_hours_volume'
        else row
        for row in rows
    ]


def _as_date(value):
    """Дата из ``datetime`` в локальной зоне проекта (наивный — как есть)."""
    if value is None:
        return None
    if timezone.is_aware(value):
        return timezone.localtime(value).date()
    return value.date()


def _first_acceptance_dates(increment_ids) -> dict:
    """Дата **первого** перехода комплекта в принятый статус по журналу.

    Возвращает ``{increment_id: date}`` только для тех комплектов, у которых
    такая запись есть: без даты комплект в ряд не попадает (придуманная дата
    хуже отсутствия) — он попадёт в ``undated_accepted``.
    """
    from waves.domain.models import IncrementStatusLog

    if not increment_ids:
        return {}
    rows = (
        IncrementStatusLog.objects
        .filter(
            increment_id__in=list(increment_ids),
            new_status__in=sorted(_ACCEPTED_STATUSES),
        )
        .order_by('created_at', 'pk')
        .values_list('increment_id', 'created_at')
    )
    first = {}
    for increment_id, created_at in rows:
        if increment_id not in first:
            first[increment_id] = _as_date(created_at)
    return first


def _section_keys_by_increment(increment_ids) -> dict:
    """Коды разделов каждого комплекта (то же правило, что у снимка К3).

    Раздел — свойство документа (``document_version.document.section``), коды
    нормализуются :func:`section_code_key` — второй копии правила нормализации
    здесь нет. Комплект, в котором нет документов с разделом, попадает в
    служебную группу «без раздела».
    """
    from waves.domain.models import IncrementItem

    by_increment = defaultdict(set)
    if not increment_ids:
        return by_increment
    rows = (
        IncrementItem.objects
        .filter(increment_id__in=list(increment_ids))
        .values_list(
            'increment_id',
            'document_version__document__section__code',
        )
    )
    for increment_id, code in rows:
        by_increment[increment_id].add(
            section_code_key(code) if code else NO_SECTION_CODE,
        )
    for increment_id in increment_ids:
        by_increment.setdefault(increment_id, {NO_SECTION_CODE})
    return by_increment


def _section_catalog(project):
    """Разделы проекта по нормализованному коду: ``{key: (code, name, order)}``."""
    from storage.domain.models import Section

    rows = (
        Section.objects
        .filter(project=project)
        .order_by('order', 'code')
        .values_list('code', 'name', 'order')
    )
    catalog = {}
    for code, name, order in rows:
        key = section_code_key(code)
        if key not in catalog:
            catalog[key] = (code, name, order)
    return catalog


def _series(points) -> list:
    """Накопительный ряд из дат приёмки: ``[{date, accepted}]`` по возрастанию."""
    counter = Counter(date for date in points if date is not None)
    series = []
    total = 0
    for day in sorted(counter):
        total += counter[day]
        series.append({'date': day, 'accepted': total})
    return series


def burn_up(project, increments, statuses, accepted_dates=None) -> dict:
    """Burn-up по разделам ПП № 87: накопительная динамика приёмки по датам.

    ``increments`` — комплекты (уже ограниченные набором циклов этапа, если он
    задан), ``statuses`` — их текущие статусы (``{pk: статус}`` по правилу
    «журнал → резерв на поле»). ``accepted_dates`` — уже посчитанные даты
    первого принятия; передаются вызывающим, который считает их для прогноза,
    чтобы один и тот же запрос к журналу не выполнялся дважды за страницу.

    Принятость — та же, что у скорости (:data:`ACCEPTED_INCREMENT_STATUSES`):
    черновик, готовый, предъявленный и отклонённый комплект в ряд не входят.
    Комплект, затронувший несколько разделов, учитывается в каждом из них —
    поэтому сумма по строкам разделов **может превышать** ``total``; ``total``
    считает каждый комплект один раз. Это не погрешность, а правило счёта, и
    оно названо в ответе (``sections_sum_exceeds_total``).
    """
    ids = [increment.pk for increment in increments]
    accepted_ids = [
        increment.pk for increment in increments
        if statuses.get(increment.pk) in _ACCEPTED_STATUSES
    ]
    if accepted_dates is None:
        accepted_dates = _first_acceptance_dates(accepted_ids)
    undated = len(accepted_ids) - len(accepted_dates)
    keys_by_increment = _section_keys_by_increment(ids)
    catalog = _section_catalog(project)

    all_touch = Counter()
    accepted_touch = Counter()
    points_by_section = defaultdict(list)
    for increment in increments:
        keys = keys_by_increment.get(increment.pk) or {NO_SECTION_CODE}
        for key in keys:
            all_touch[key] += 1
        if increment.pk in accepted_ids:
            day = accepted_dates.get(increment.pk)
            for key in keys:
                accepted_touch[key] += 1
                if day is not None:
                    points_by_section[key].append(day)

    section_rows = []
    for key in set(all_touch) | set(accepted_touch):
        code, name, order = catalog.get(
            key, (key, '' if key else NO_SECTION_NAME, _ORDER_UNKNOWN),
        )
        series = _series(points_by_section[key])
        section_rows.append({
            'code': code,
            'name': name,
            'order': order,
            'accepted_count': accepted_touch.get(key, 0),
            'increments_count': all_touch.get(key, 0),
            'series': series,
            'last_accepted_date': series[-1]['date'] if series else None,
        })
    section_rows.sort(key=lambda row: (row['order'], row['code'] or ''))

    total_series = _series(accepted_dates.values())
    total_accepted_all = sum(accepted_touch.values())
    return {
        # Единица названа рядом с рядом: это не нормо-часы (§ not_available).
        'unit': 'increments',
        'basis': 'increment_acceptance_log',
        'sections': section_rows,
        'total': {
            'accepted_count': len(accepted_ids),
            'increments_count': len(increments),
            'undated_accepted': undated,
            'series': total_series,
            'last_accepted_date': (
                total_series[-1]['date'] if total_series else None
            ),
        },
        # Правило счёта видно потребителю, а не выясняется по расхождению сумм.
        'sections_sum_exceeds_total': total_accepted_all > len(accepted_ids),
    }


def forecast(dates, remaining, total) -> dict:
    """Прогноз даты приёмки по фактическому темпу (или честный отказ).

    ``dates`` — даты приёмки (любой порядок), ``remaining`` — сколько
    комплектов ещё не принято, ``total`` — сколько всего.

    Статусы: ``complete`` (приёмка завершена — дата факта, не прогноз),
    ``insufficient_data`` (мало точек/окно короче
    :data:`MIN_FORECAST_WINDOW_DAYS`; причина в ``reason``), ``no_increments``
    (комплектов нет вовсе) и ``ok`` — экстраполяция с оговоркой «при сохранении
    темпа».
    """
    days = sorted(date for date in dates if date is not None)
    if total <= 0:
        return {
            'status': 'no_increments',
            'method': FORECAST_METHOD,
            'forecast_date': None,
            'pace_per_day': None,
            'remaining': 0,
            'points': 0,
            'window_days': 0,
            'reason': 'в расчётном наборе нет ни одного комплекта',
        }
    if remaining <= 0:
        return {
            'status': 'complete',
            'method': FORECAST_METHOD,
            'forecast_date': days[-1] if days else None,
            'pace_per_day': None,
            'remaining': 0,
            'points': len(days),
            'window_days': (
                (days[-1] - days[0]).days if len(days) > 1 else 0
            ),
            'reason': None,
        }

    window_days = (days[-1] - days[0]).days if len(days) > 1 else 0
    if len(days) < MIN_FORECAST_POINTS or window_days < MIN_FORECAST_WINDOW_DAYS:
        return {
            'status': 'insufficient_data',
            'method': FORECAST_METHOD,
            'forecast_date': None,
            'pace_per_day': None,
            'remaining': remaining,
            'points': len(days),
            'window_days': window_days,
            'reason': (
                f'мало данных для экстраполяции: принятий с датой '
                f'{len(days)} (нужно {MIN_FORECAST_POINTS}), наблюдаемое окно '
                f'{window_days} дн. (нужно {MIN_FORECAST_WINDOW_DAYS})'
            ),
        }

    pace = (len(days) - 1) / window_days
    days_needed = remaining / pace
    # Округление вверх с запасом на двоичную погрешность: 21.000000000000004
    # должно остаться 21 днём, иначе прогноз уезжает на день из-за float.
    whole_days = max(1, math.ceil(days_needed - 1e-9))
    return {
        'status': 'ok',
        'method': FORECAST_METHOD,
        'approximation': True,
        'forecast_date': days[-1] + timedelta(days=whole_days),
        'pace_per_day': round(pace, 4),
        'remaining': remaining,
        'points': len(days),
        'window_days': window_days,
        'reason': None,
        'note': (
            'при сохранении темпа: темп взят по наблюдаемому окну '
            f'({len(days)} приёмок за {window_days} дн.), время с последнего '
            'принятия в темп не входит'
        ),
    }


def _plan_deviation(waves, increments_by_wave, statuses, accepted_dates,
                    undated_by_wave) -> list:
    """Отклонение от плановой даты окончания цикла — по строке на цикл.

    Состояния строки: ``fact`` (цикл принят полностью, дата приёмки известна —
    отклонение фактическое), ``forecast`` (цикл не принят, отклонение от
    прогнозной даты — **приближение**), ``insufficient_data`` (данных на
    прогноз не хватает — цифры нет), ``no_increments`` (комплектов нет),
    ``no_plan`` (плановая дата не заполнена).
    """
    rows = []
    for wave in sorted(waves, key=lambda item: item.number):
        increment_ids = increments_by_wave.get(wave.pk, [])
        total = len(increment_ids)
        accepted = [
            pk for pk in increment_ids
            if statuses.get(pk) in _ACCEPTED_STATUSES
        ]
        dates = [
            accepted_dates[pk] for pk in accepted if pk in accepted_dates
        ]
        plan_date = wave.end_date
        row = {
            'wave_id': wave.pk,
            'wave_number': wave.number,
            'plan_date': plan_date,
            'accepted_count': len(accepted),
            'increments_count': total,
            'actual_date': None,
            'forecast_date': None,
            'deviation_days': None,
            'approximation': False,
            'state': 'no_increments',
            'reason': None,
        }
        if plan_date is None:
            row['state'] = 'no_plan'
            row['reason'] = 'плановая дата окончания цикла не заполнена'
            rows.append(row)
            continue
        if total == 0:
            rows.append(row)
            continue

        undated = undated_by_wave.get(wave.pk, 0)
        if len(accepted) == total:
            if undated:
                row['state'] = 'insufficient_data'
                row['reason'] = (
                    f'цикл принят, но у {undated} комплект(ов) нет записи '
                    'журнала с датой приёмки — фактическая дата неизвестна'
                )
            else:
                fact_date = max(dates)
                row['state'] = 'fact'
                row['actual_date'] = fact_date
                row['deviation_days'] = (fact_date - plan_date).days
            rows.append(row)
            continue

        result = forecast(dates, total - len(accepted), total)
        if result['status'] == 'ok':
            row['state'] = 'forecast'
            row['forecast_date'] = result['forecast_date']
            row['deviation_days'] = (result['forecast_date'] - plan_date).days
            row['approximation'] = True
            row['reason'] = result.get('note')
        else:
            row['state'] = 'insufficient_data'
            row['reason'] = result.get('reason')
        rows.append(row)
    return rows


def cycle_panel(project, wave_ids=None) -> dict:
    """Панель цикла: скорость (Ф2.1) плюс burn-up, отклонение и прогноз (Ф2.2).

    ``wave_ids`` — необязательное ограничение набором циклов, как у
    :func:`cycle_speed` (``None`` — весь проект; пустой список — «циклов нет»).
    Даты приёмки берутся из журнала; «сегодня» в расчёт не входит намеренно —
    иначе в ряд попадала бы точка, которой в данных нет.

    Строки отклонения строятся по **всем** циклам набора, включая циклы без
    комплектов: у такого цикла состояние ``no_increments`` — это факт («считать
    нечего»), и он должен быть виден, а не выпадать из панели молча.
    """
    from waves.domain.models import Increment, Wave

    status = cycle_speed(project, wave_ids=wave_ids)

    queryset = Increment.objects.filter(project=project)
    if wave_ids is not None:
        queryset = queryset.filter(wave_id__in=wave_ids)
    increments = list(queryset.only('pk', 'wave_id', 'status', 'number'))
    statuses = current_increment_statuses(increments)

    accepted_ids = [
        increment.pk for increment in increments
        if statuses.get(increment.pk) in _ACCEPTED_STATUSES
    ]
    accepted_dates = _first_acceptance_dates(accepted_ids)

    increments_by_wave = defaultdict(list)
    for increment in increments:
        increments_by_wave[increment.wave_id].append(increment.pk)

    undated_by_wave = Counter()
    for increment in increments:
        if (
            statuses.get(increment.pk) in _ACCEPTED_STATUSES
            and increment.pk not in accepted_dates
        ):
            undated_by_wave[increment.wave_id] += 1

    waves = Wave.objects.filter(project=project)
    if wave_ids is not None:
        waves = waves.filter(pk__in=wave_ids)

    all_accepted_dates = list(accepted_dates.values())
    total_forecast = forecast(
        all_accepted_dates,
        remaining=len(increments) - len(accepted_ids),
        total=len(increments),
    )

    # Плановый объём в чел-часах по разделам (ввод — руководитель раздела) и
    # отклонение факт↔план там, где оно сравнимо (раздел, проект). Источник —
    # один сервис, второй копии расчёта здесь нет.
    from storage.domain.services import plan_volume

    volume_report = plan_volume.plan_volume_report(project, wave_ids=wave_ids)
    rows = _with_plan_volume_rows(not_available_rows(), volume_report)

    return {
        'speed': status,
        'burn_up': burn_up(
            project, increments, statuses, accepted_dates=accepted_dates,
        ),
        'forecast': total_forecast,
        'plan_deviation': {
            'basis': PLAN_BASIS,
            'plan_label': 'плановая дата окончания цикла (Wave.end_date)',
            'cycles': _plan_deviation(
                waves, increments_by_wave, statuses, accepted_dates,
                undated_by_wave,
            ),
            # Отклонение по объёму: план вводится по разделу проекта, факт —
            # из оценок заданий; маркеры достоверности внутри (state/reason/
            # approximation), «нет плана» — не ноль.
            'volume': volume_report,
            'not_available': rows,
        },
        'not_available': rows,
    }


def _iso(value):
    return value.isoformat() if value is not None else None


def _series_payload(series):
    return [
        {'date': _iso(point['date']), 'accepted': point['accepted']}
        for point in series
    ]


def panel_payload(panel: dict) -> dict:
    """Представление панели для JSON: даты — строками ``YYYY-MM-DD``.

    Даты в JSON строками, а не объектами: иначе ``JsonResponse`` падает на
    сериализации, а клиент получает 500 вместо панели.
    """
    burn = panel['burn_up']
    deviation = panel['plan_deviation']
    data = panel['forecast']
    return {
        'burn_up': {
            'unit': burn['unit'],
            'basis': burn['basis'],
            'sections': [
                row | {
                    'series': _series_payload(row['series']),
                    'last_accepted_date': _iso(row['last_accepted_date']),
                }
                for row in burn['sections']
            ],
            'total': {
                **{
                    key: value
                    for key, value in burn['total'].items()
                    if key != 'series' and key != 'last_accepted_date'
                },
                'series': _series_payload(burn['total']['series']),
                'last_accepted_date': _iso(
                    burn['total']['last_accepted_date'],
                ),
            },
            'sections_sum_exceeds_total': burn['sections_sum_exceeds_total'],
        },
        'forecast': data | {'forecast_date': _iso(data['forecast_date'])},
        'plan_deviation': {
            'basis': deviation['basis'],
            'plan_label': deviation['plan_label'],
            'cycles': [
                row | {
                    'plan_date': _iso(row['plan_date']),
                    'actual_date': _iso(row['actual_date']),
                    'forecast_date': _iso(row['forecast_date']),
                }
                for row in deviation['cycles']
            ],
            'not_available': deviation['not_available'],
            # Отклонение по объёму (чел-часы): план вводят руководители
            # разделов, факт — оценки заданий. Все величины здесь уже строки и
            # ISO-даты, дополнительная сериализация не нужна.
            'volume': deviation['volume'],
        },
        'not_available': panel['not_available'],
    }


__all__ = [
    'FORECAST_METHOD',
    'MIN_FORECAST_POINTS',
    'MIN_FORECAST_WINDOW_DAYS',
    'NOT_AVAILABLE',
    'PLAN_BASIS',
    'burn_up',
    'cycle_panel',
    'forecast',
    'not_available_rows',
    'panel_payload',
]
