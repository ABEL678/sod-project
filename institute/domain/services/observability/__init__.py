"""Наблюдаемость и экономика института (S-44, FR-24): публичный API.

Трассы:
- ``attribute_calls(task_ids)`` → ``Attribution``: вызовы ``LLMCallLog``
  привязаны к задачам/прогонам, каждый вызов — ровно один раз;
- ``summarize_logs(logs)`` / ``combine(...)`` → ``CostSummary`` (known и
  unknown раздельно, unknown не ноль);
- ``build_run_traces(runs)`` / ``build_run_trace(run)`` → ``RunTrace`` со
  шагами ``StepTrace`` и сводом стоимости;
- ``filter_runs(qs, filters)`` / ``filter_logs(logs, filters)`` /
  ``filter_choices(qs)`` — фильтры трасс;
- ``run_breakdown(qs, attribution)`` / ``call_breakdown(logs)`` /
  ``run_groups(...)`` / ``call_groups(...)`` / ``overview(...)`` — агрегаты
  по задаче/дню/должности/скиллу/провайдеру/модели;
- ``build_panels(user)`` — панели звеньев и бригад (S-36) с нагрузкой,
  стоимостью и участниками;
- ``build_dashboard(user, filters)`` — контекст страницы наблюдаемости.

Модуль только читает БД (никаких save/update/create/delete).
"""

from .common import (
    COST_STATUS_LABELS,
    RUN_STATUS_LABELS,
    STEP_STATUS_LABELS,
    TASK_STATUS_LABELS,
    format_usd,
    humanize_error,
    stop_reason_label,
)
from .costs import (
    EMPTY_SUMMARY,
    Attribution,
    CostSummary,
    attribute_calls,
    combine,
    restrict_attribution,
    summarize_logs,
    task_cost_map,
)
from .dashboard import accessible_task_ids, build_dashboard
from .panels import (
    BrigadeMemberRow,
    BrigadePanel,
    LinkPanel,
    assign_tasks_to_links,
    build_panels,
)
from .traces import (
    CallGroupRow,
    RunGroupRow,
    RunTrace,
    StepTrace,
    build_run_trace,
    build_run_traces,
    call_breakdown,
    call_groups,
    clean_filters,
    day_bounds,
    filter_choices,
    filter_logs,
    filter_runs,
    overview,
    parse_day,
    run_breakdown,
    run_groups,
)

__all__ = [
    'Attribution',
    'BrigadeMemberRow',
    'BrigadePanel',
    'COST_STATUS_LABELS',
    'CallGroupRow',
    'CostSummary',
    'EMPTY_SUMMARY',
    'LinkPanel',
    'RUN_STATUS_LABELS',
    'RunGroupRow',
    'RunTrace',
    'STEP_STATUS_LABELS',
    'StepTrace',
    'TASK_STATUS_LABELS',
    'accessible_task_ids',
    'assign_tasks_to_links',
    'attribute_calls',
    'build_dashboard',
    'build_panels',
    'build_run_trace',
    'build_run_traces',
    'call_breakdown',
    'call_groups',
    'clean_filters',
    'combine',
    'day_bounds',
    'filter_choices',
    'filter_logs',
    'filter_runs',
    'format_usd',
    'humanize_error',
    'overview',
    'parse_day',
    'run_breakdown',
    'run_groups',
    'restrict_attribution',
    'stop_reason_label',
    'summarize_logs',
    'task_cost_map',
]
