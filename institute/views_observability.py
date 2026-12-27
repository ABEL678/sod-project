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
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import reverse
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
from institute.domain.services import skill_coverage
from institute.domain.services.observability import position_runs as position_runs_service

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


def _attestation_links(request) -> dict:
    """Ссылки на нативный интерфейс выдачи/аттестации — только администратору.

    Право то же, что у ссылок в карточке должности: staff + право управления
    аттестацией (``access.can_manage_skill_registry``); Django-админка для
    выдачи/аттестации навыков больше не используется.
    """
    user = request.user
    if not access.can_manage_skill_registry(user):
        return {'can_manage': False, 'manage_urls': {}}
    return {
        'can_manage': True,
        'manage_urls': {
            'grants': reverse('institute:skill_grant_list'),
            'skills': reverse('institute:skill_list'),
        },
    }


@_gated
@require_GET
def skill_coverage_panel(request):
    """``GET /institute/observability/skill-coverage/`` — покрытие навыков (4.3)."""
    access.ensure_panel_access(request.user)
    data = skill_coverage.build_coverage(request.GET)
    context = {**data, **_attestation_links(request), 'coverage_url': True}
    return render(request, 'institute/skill_coverage.html', context)


@_gated
@require_GET
def position_runs_panel(request):
    """``GET /institute/observability/position-runs/`` — запуски должностей (4.4)."""
    access.ensure_panel_access(request.user)
    accessible = access.accessible_agent_runs(request.user)
    data = position_runs_service.build_position_runs_page(accessible, request.GET)
    filters = data['filters']
    qs = position_runs_service.filter_position_runs(accessible, filters).select_related(
        'graph_version__graph__position', 'project',
    ).order_by('-created_at', '-pk')
    page_obj = Paginator(qs, PAGE_SIZE).get_page(request.GET.get('page'))
    rows = position_runs_service.position_run_rows(
        page_obj.object_list, data['context_cache'],
    )
    query = urlencode({
        key: value for key, value in request.GET.items()
        if key in ('position', 'status', 'date_from', 'date_to', 'period')
        and value
    })
    context = {
        **data,
        'rows': rows,
        'page_obj': page_obj,
        'total_count': page_obj.paginator.count,
        'page_query': query,
        'position_runs_url': True,
    }
    return render(request, 'institute/position_runs.html', context)


@_gated
@require_GET
def position_run_detail(request, pk: int):
    """``GET /institute/observability/position-runs/<pk>/`` — трасса запуска."""
    access.ensure_panel_access(request.user)
    run = access.get_visible_agent_run(request.user, pk)
    detail = position_runs_service.build_position_run_detail(run)
    return render(
        request, 'institute/position_run_detail.html',
        {
            'detail': detail, 'run': detail['run'], 'trace': detail,
            'context': detail['context'],
        },
    )


@_gated
@require_GET
def position_runs_export(request):
    """``GET /institute/observability/position-runs/export.csv`` — CSV-выгрузка."""
    access.ensure_panel_access(request.user)
    csv_text = position_runs_service.export_position_runs_csv(
        access.accessible_agent_runs(request.user), request.GET,
    )
    response = HttpResponse(csv_text, content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="position-runs.csv"'
    return response
