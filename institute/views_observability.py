"""Read-only панель наблюдаемости (S-44, FR-24): трассы, агрегаты, звенья.

Все страницы только читают БД и закрыты тем же гейтом, что и панель
находок: ``AI_CHECKS_ENABLED=False`` → 404 до аутентификации (``_gated``),
затем ``login_required``; доступ — S-19 (``institute.domain.access``:
Company + читаемость документов; чужая задача/прогон → 404, пользователь
без компании → 403). Никаких изменяющих запросов (только GET).
"""

from __future__ import annotations

from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.shortcuts import render
from django.views.decorators.http import require_GET

from institute.domain import access
from institute.domain.services.observability import (
    build_dashboard,
    build_run_trace,
    build_run_traces,
    clean_filters,
    filter_choices,
    filter_runs,
)
from institute.views import _gated

PAGE_SIZE = 20

_FILTER_KEYS = ('status', 'day', 'task', 'position', 'skill', 'provider', 'model')


def _page_query(filters: dict) -> str:
    return urlencode({key: filters[key] for key in _FILTER_KEYS if filters.get(key)})


def _choices_for(user) -> dict:
    return filter_choices(access.accessible_runs(user))


@_gated
@require_GET
def observability_dashboard(request):
    """Сводка наблюдаемости: стоимость/нагрузка по разрезам, звенья, бригады."""
    access.ensure_panel_access(request.user)
    context = build_dashboard(request.user, request.GET)
    context.update({
        'choices': _choices_for(request.user),
        'dashboard_url': True,
    })
    return render(request, 'institute/observability_dashboard.html', context)


@_gated
@require_GET
def observability_traces(request):
    """Трассы прогонов/шагов: фильтры + пагинация (только чтение)."""
    access.ensure_panel_access(request.user)
    filters = clean_filters(request.GET)
    runs = filter_runs(
        access.accessible_runs(request.user).select_related(
            'task', 'task__document', 'position', 'skill',
        ),
        filters,
    ).order_by('-created_at', '-pk')
    page_obj = Paginator(runs, PAGE_SIZE).get_page(request.GET.get('page'))
    traces = build_run_traces(page_obj.object_list, filters)
    context = {
        'page_obj': page_obj,
        'traces': traces,
        'total_count': page_obj.paginator.count,
        'filters': filters,
        'page_query': _page_query(filters),
        'choices': _choices_for(request.user),
        'filters_active': any(filters.get(key) for key in _FILTER_KEYS),
    }
    return render(request, 'institute/observability_traces.html', context)


@_gated
@require_GET
def observability_run_detail(request, pk: int):
    """Трасса одного прогона: шаги, стоимость, связанные LLMCallLog."""
    access.ensure_panel_access(request.user)
    run = access.get_visible_run(request.user, pk)
    trace = build_run_trace(run)
    return render(
        request, 'institute/observability_run_detail.html', {'trace': trace},
    )
