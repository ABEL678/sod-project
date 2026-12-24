"""Сборка данных панели наблюдаемости (S-44, FR-24).

Единая точка для вьюхи: агрегаты прогонов и вызовов по измерениям, сводные
карточки и панели звеньев/бригад — из одних и тех же источников
(``SkillRun``/``SkillRunStep``/``LLMCallLog``/``ReviewTask``/``Link``/
``Brigade``), без ручного пересчёта и без записи в БД.
"""

from __future__ import annotations

from institute.domain import access
from institute.domain.coordinator_models import SkillRun

from .costs import attribute_calls, restrict_attribution
from .panels import build_panels
from .traces import (
    call_breakdown,
    clean_filters,
    filter_logs,
    filter_runs,
    overview,
    run_breakdown,
)

#: Фильтры, сужающие набор прогонов (а с ним — и вызовов в разрезе прогонов).
RUN_ONLY_FILTERS = ('status', 'task', 'position', 'skill')


def accessible_task_ids(user) -> list:
    return list(
        access.accessible_review_tasks(user).order_by().values_list('pk', flat=True)
    )


def build_dashboard(user, raw_filters: dict | None = None) -> dict:
    """Контекст панели: сводка, разрезы, звенья и бригады."""
    filters = clean_filters(raw_filters)
    task_ids = accessible_task_ids(user)
    attribution = attribute_calls(task_ids)
    runs_qs = SkillRun.objects.filter(task_id__in=task_ids)
    filtered_runs = filter_runs(runs_qs, filters)

    run_only_active = any(filters.get(name) for name in RUN_ONLY_FILTERS)
    if run_only_active:
        filtered_run_ids = list(filtered_runs.values_list('pk', flat=True))
        scoped_logs = []
        for run_id in filtered_run_ids:
            scoped_logs.extend(attribution.run_logs(run_id))
    else:
        scoped_logs = list(attribution.all_logs())
    logs = filter_logs(scoped_logs, filters)
    # Единый отфильтрованный источник вызовов для ВСЕХ разрезов страницы:
    # прогоны/задачи, карточки overview, звенья и бригады считают стоимость,
    # токены и латентность по тем же LLMCallLog, что и call_breakdown.
    scoped_attribution = restrict_attribution(attribution, logs)

    run_rows = run_breakdown(filtered_runs, scoped_attribution)
    call_rows = call_breakdown(logs)
    cards = overview(filtered_runs, scoped_attribution, logs)
    panels = build_panels(user, attribution=scoped_attribution)

    return {
        'filters': filters,
        'run_breakdown': run_rows,
        'call_breakdown': call_rows,
        'overview': cards,
        'panels': panels,
        'filters_active': any(
            filters.get(name)
            for name in ('status', 'day', 'task', 'position', 'skill', 'provider', 'model')
        ),
    }
