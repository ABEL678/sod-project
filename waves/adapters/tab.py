"""Контекст вкладки проекта «Циклы» (тонкий адаптер домена).

Список, счётчики и права готовит домен (waves.domain.services), здесь —
только декор статус-чипов и сортировка по номеру цикла. Один
аннотированный запрос на список: N+1 по заданиям и создателю нет.

Пакет Ф0.2: на вкладке есть вход на страницу «Шаблоны контроля
готовности» (ГИП/админ) — без него страница шаблонов недостижима из
интерфейса («нет UI — нет фичи»).

Ф2.1, шаг 2: на вкладке видна **скорость цикла** — нормо-часы оценок
принятых комплектов (К4, ``storage.domain.services.cycle_speed``) — и
расхождения оценок со снимком ГИП, ждущие решения человека. Числа
готовит домен, адаптер только раскладывает их по строкам циклов.

Ф2.2 (R5-часть 2): тот же приём — аналитическая панель цикла (burn-up по
разделам, отклонение от плана, прогноз даты приёмки) считается доменом
(``waves.domain.cycle_panel``) и попадает в контекст как есть. Адаптер не
считает ничего: шаблон только рисует числа и их маркеры достоверности.
Календарь событий цикла (R7) — отдельный следующий шаг, здесь его нет.
"""

from storage.domain.services import (
    cycle_speed,
    discrepancy_counts,
    discrepancy_counts_by_cycle,
)
from waves.domain.cycle_panel import cycle_panel
from waves.domain.dod import can_manage_dod_templates
from waves.domain.services import (
    WAVE_STATUS_BADGES,
    can_manage_cycles,
    list_project_waves,
)


def cycles_tab_context(user, project) -> dict:
    waves = list(list_project_waves(project))
    speed = cycle_speed(project)
    panel = cycle_panel(project)
    speed_by_wave = {row['wave_id']: row for row in speed['cycles']}
    discrepancy_rows = discrepancy_counts_by_cycle(project)
    deviation_by_wave = {
        row['wave_id']: row for row in panel['plan_deviation']['cycles']
    }
    for wave in waves:
        wave.status_badge = WAVE_STATUS_BADGES.get(
            wave.status, 'text-bg-secondary',
        )
        wave.speed = speed_by_wave.get(wave.pk)
        wave.plan_deviation = deviation_by_wave.get(wave.pk)
        wave.discrepancies_open = discrepancy_rows.get(
            wave.pk, {},
        ).get('open', 0)
    return {
        'waves': waves,
        'waves_count': len(waves),
        'can_create_wave': can_manage_cycles(user, project),
        'can_manage_dod_templates': can_manage_dod_templates(user),
        # Сводка скорости проекта: н/ч циклов с приёмкой (приближение — см.
        # cycle_speed), число принятых комплектов и производная «н/ч на
        # принятый цикл».
        'cycle_speed_summary': speed['summary'],
        # Ф2.2: burn-up по разделам, прогноз даты приёмки, отклонение от плана.
        'cycle_panel': panel,
        'estimate_discrepancies': discrepancy_counts(project),
    }
