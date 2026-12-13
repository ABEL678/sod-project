"""Фильтр «по циклам» в списке заданий (Ф2.1, R4).

Фильтр один для интерфейса (вкладка «Задания» проекта) и для JSON-API:
разбор значения из запроса, отбор списка заданий и отбор оценок живут здесь,
вьюхи и шаблоны ничего не решают сами.

Ключ значения:

* отсутствует или пусто — все циклы;
* ``none`` — задания без цикла (``DesignTask.wave IS NULL``);
* число — идентификатор цикла (``waves.Wave``) в рамках проекта.

Мусор в параметре (не число, отрицательное, чужой проект) не роняет страницу:
фильтр мягко откатывается к «все циклы» — так же, как существующие фильтры
вкладки заданий (см. ``?status``/``?priority`` в ``project_context``).
"""

CYCLE_FILTER_UNASSIGNED = 'none'


def parse_cycle_filter(raw) -> int | str | None:
    """Разобрать значение фильтра: ``None`` | ``'none'`` | ``int``."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    if text == CYCLE_FILTER_UNASSIGNED:
        return CYCLE_FILTER_UNASSIGNED
    if not text.isdigit():
        return None
    value = int(text)
    if value <= 0:
        return None
    return value


def cycle_filter_value(cycle) -> str:
    """Обратное представление для ссылок и формы: ``''`` | ``'none'`` | число."""
    if cycle is None:
        return ''
    if cycle == CYCLE_FILTER_UNASSIGNED:
        return CYCLE_FILTER_UNASSIGNED
    return str(cycle)


def filter_tasks_by_cycle(tasks, cycle) -> list:
    """Отобрать задания по циклу (список объектов ``DesignTask``)."""
    rows = list(tasks)
    if cycle is None:
        return rows
    if cycle == CYCLE_FILTER_UNASSIGNED:
        return [task for task in rows if task.wave_id is None]
    return [task for task in rows if task.wave_id == cycle]


def filter_queryset_by_cycle(queryset, cycle):
    """Отобрать задания по циклу на уровне запроса (``DesignTask``)."""
    if cycle is None:
        return queryset
    if cycle == CYCLE_FILTER_UNASSIGNED:
        return queryset.filter(wave__isnull=True)
    return queryset.filter(wave_id=cycle)


def filter_estimates_by_cycle(queryset, cycle):
    """Отобрать оценки по циклу задания (``TaskEstimate``)."""
    if cycle is None:
        return queryset
    if cycle == CYCLE_FILTER_UNASSIGNED:
        return queryset.filter(task__wave__isnull=True)
    return queryset.filter(task__wave_id=cycle)


def cycle_choices(project) -> list:
    """Варианты списка фильтра: все циклы проекта + «без цикла».

    Отдельным пунктом — «Без цикла»: задания до привязки к циклу существуют
    (``DesignTask.wave`` nullable) и должны быть видны, а не исчезать из
    отфильтрованного списка.
    """
    from waves.domain.services import list_project_waves

    choices = []
    for wave in list_project_waves(project):
        label = f'Цикл {wave.number}'
        if wave.goal:
            label = f'{label}: {wave.goal}'
        choices.append({
            'value': str(wave.pk),
            'label': label,
            'number': wave.number,
            'status': wave.status,
        })
    choices.append({
        'value': CYCLE_FILTER_UNASSIGNED,
        'label': 'Без цикла',
        'number': None,
        'status': None,
    })
    return choices


def cycle_filter_label(cycle, choices=None) -> str:
    """Подпись выбранного фильтра для интерфейса и JSON-ответа."""
    if cycle is None:
        return 'Все циклы'
    for choice in choices or []:
        if choice['value'] == cycle_filter_value(cycle):
            return choice['label']
    return 'Все циклы'
