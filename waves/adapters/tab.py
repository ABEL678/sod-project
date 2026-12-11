"""Контекст вкладки проекта «Циклы» (тонкий адаптер домена).

Список, счётчики и права готовит домен (waves.domain.services), здесь —
только декор статус-чипов и сортировка по номеру цикла. Один
аннотированный запрос на список: N+1 по заданиям и создателю нет.

Пакет Ф0.2: на вкладке есть вход на страницу «Шаблоны контроля
готовности» (ГИП/админ) — без него страница шаблонов недостижима из
интерфейса («нет UI — нет фичи»).
"""

from waves.domain.dod import can_manage_dod_templates
from waves.domain.services import (
    WAVE_STATUS_BADGES,
    can_manage_cycles,
    list_project_waves,
)


def cycles_tab_context(user, project) -> dict:
    waves = list(list_project_waves(project))
    for wave in waves:
        wave.status_badge = WAVE_STATUS_BADGES.get(
            wave.status, 'text-bg-secondary',
        )
    return {
        'waves': waves,
        'waves_count': len(waves),
        'can_create_wave': can_manage_cycles(user, project),
        'can_manage_dod_templates': can_manage_dod_templates(user),
    }
