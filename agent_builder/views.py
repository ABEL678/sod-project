"""Страницы конструктора ИИ-агентов (волна 7, шаги 7.1, 7.12).

Тонкая Django-вьюха страницы редактора графа. Права чтения — как у API
(``resolve_access``: роль своей компании из ``READ_ROLES``; компания — только
``request.user.userprofile.company``), чужой или несуществующий граф → 404,
аноним → редирект на вход (``@login_required``). Бизнес-логики нет: граф и
текущая версия читаются сервисами ``agent_builder.services.graphs``.

Волна 7, шаг 7.12: список запусков (``GET /agent-builder/runs/``, фильтры
``?status=`` и ``?graph=``, HTMX-фрагмент таблицы без перезагрузки и обычный
GET без JS) и детальная трасса запуска (``GET /agent-builder/runs/<id>/``:
сводка, события по seq, дерево спанов — только маскированные метаданные).
Данные готовит ``agent_builder.services.queries``; вьюха только раскладывает
их по шаблону. Неизвестный статус фильтра → пустой список с предупреждением
(без 500 и без утечки); чужой/несуществующий граф → 404; чужой/несуществующий
запуск → 404; без компании / роль без чтения → 403; аноним → редирект на вход.

Данные для React-острова передаются контрактом ``data-*`` контейнера
``#agent-builder-root`` и ``json_script`` канонического ``graph_json``
текущей версии (элемент ``#agent-builder-initial-graph``). Контракт описан в
``agent_builder/README.md`` (раздел «Страница редактора (волна 7, шаг 7.1)»
и ``frontend/agent-builder/src/island/config.ts``).
"""

from __future__ import annotations

import json

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET

from agent_builder.api.base import WRITE_ROLES, resolve_access
from agent_builder.api.errors import APIRequestError
from agent_builder.models import AgentRun
from agent_builder.services import graphs as graph_service
from agent_builder.services import get_run, list_runs, trace_payload
from agent_builder.services.position_skills import position_skills_overview
from agent_builder.services.errors import (
    GraphNotFoundError,
    RunNotFoundError,
)
from institute.domain import agent_skills as institute_matrix
from institute.domain.position_aliases import canonical_position_code

__all__ = ['editor_view', 'runs_index', 'runs_view', 'run_detail_view']


def _position_launch_url(position):
    """URL формы запуска агента должности или '' если должности нет в матрице.

    Граф должности (``AgentGraph.position``) запускается только с карточки
    должности: ``/institute/agents/<code>/run/``, где ``<code>`` — канонический
    slug матрицы v2. Kept-должности прода хранятся с прод-кодом (``АР-АРХ-01``),
    поэтому код приводится через слой алиасов ``canonical_position_code``.
    """
    if position is None:
        return ''
    canonical = canonical_position_code(position.code)
    if canonical not in institute_matrix.POSITION_BY_CODE:
        return ''
    return reverse('institute:agent_launch', args=[canonical])


def _access_or_403(request):
    """Компания и роль своей компании (как API); иначе 403."""
    try:
        return resolve_access(request)
    except APIRequestError as exc:
        raise PermissionDenied(exc.message) from exc


def _duration_ms(run, now):
    """Длительность запуска в мс: до finished_at, для активного — до now."""
    if run.started_at is None:
        return None
    end = run.finished_at or now
    return max(int((end - run.started_at).total_seconds() * 1000), 0)


def _span_rows(spans):
    """Плоский обход дерева спанов (DFS): ``depth``, ``indent_px``, ``meta_json``.

    Родитель вне выборки (или цикл) трактуется как корень — страница не падает.
    """
    ids = {span['id'] for span in spans}
    children = {}
    for span in spans:
        parent = span['parent_id']
        if parent not in ids or parent == span['id']:
            parent = None
        children.setdefault(parent, []).append(span)
    rows = []
    visited = set()

    def walk(parent, depth):
        for span in children.get(parent, []):
            if span['id'] in visited:
                continue
            visited.add(span['id'])
            meta = span.get('meta') or {}
            rows.append({
                'span': span,
                'depth': depth,
                'indent_px': min(depth, 12) * 20,
                'meta_json': (
                    json.dumps(meta, ensure_ascii=False, indent=2) if meta else ''
                ),
            })
            walk(span['id'], depth + 1)

    walk(None, 0)
    for span in spans:
        if span['id'] not in visited:
            visited.add(span['id'])
            meta = span.get('meta') or {}
            rows.append({
                'span': span,
                'depth': 0,
                'indent_px': 0,
                'meta_json': (
                    json.dumps(meta, ensure_ascii=False, indent=2) if meta else ''
                ),
            })
    return rows


@login_required
@require_GET
def editor_view(request, graph_id):
    """``GET /agent-builder/graphs/<graph_id>/edit/`` — страница редактора."""
    try:
        company, role = resolve_access(request)
    except APIRequestError as exc:
        raise PermissionDenied(exc.message) from exc

    try:
        graph = graph_service.get_graph(company, graph_id)
        versions = list(graph_service.graph_versions(company, graph_id))
    except GraphNotFoundError as exc:
        raise Http404('Граф не найден.') from exc

    current_version = versions[0].version if versions else None
    graph_json = {}
    if current_version is not None:
        version = graph_service.get_version(company, graph_id, current_version)
        graph_json = version.graph_json or {}

    position = graph.position
    context = {
        'graph': graph,
        'current_version': current_version,
        'graph_json': graph_json,
        'position': position,
        'position_launch_url': _position_launch_url(position),
        'position_skills': position_skills_overview(position),
        'active_tab': 'graphs',
        'can_write': role in WRITE_ROLES,
        'user_role': role,
        'api': {
            'graph': reverse('agent_builder:api-graph-detail', args=[graph.pk]),
            'versions': reverse('agent_builder:api-graph-versions', args=[graph.pk]),
            'validate': reverse('agent_builder:api-validate'),
            'export': reverse('agent_builder:api-graph-export', args=[graph.pk]),
            'import': reverse('agent_builder:api-import'),
            'runs': reverse('agent_builder:api-runs'),
        },
    }
    return render(request, 'agent_builder/editor.html', context)


@login_required
@require_GET
def runs_index(request):
    """``GET /agent-builder/`` — редирект на список графов конструктора."""
    return redirect('agent_builder:graphs')


@login_required
@require_GET
def runs_view(request):
    """``GET /agent-builder/runs/?status=&graph=`` — список запусков компании.

    HTMX-запрос (``HX-Request: true``) получает только фрагмент таблицы
    ``agent_builder/_runs_table.html``; обычный GET — полную страницу
    ``agent_builder/runs.html`` (работает без JS). Неизвестный ``status`` —
    пустой список с предупреждением (200); чужой/несуществующий/нечисловой
    ``graph`` — 404 без раскрытия названия чужого графа.
    """
    company, _role = _access_or_403(request)
    raw_status = (request.GET.get('status') or '').strip()
    raw_graph = (request.GET.get('graph') or '').strip()

    filter_error = ''
    status = None
    if raw_status:
        if raw_status in AgentRun.Status.values:
            status = raw_status
        else:
            filter_error = 'Неизвестный статус фильтра — запуски не показаны.'

    graph_id = None
    if raw_graph:
        try:
            graph = graph_service.get_graph(company, raw_graph)
        except GraphNotFoundError as exc:
            raise Http404('Граф не найден.') from exc
        graph_id = graph.pk

    now = timezone.now()
    runs = []
    if not filter_error:
        runs = list(list_runs(company, status=status, graph_id=graph_id))
    rows = []
    for run in runs:
        version = run.graph_version
        graph = version.graph if version is not None else None
        rows.append({
            'run': run,
            'graph': graph,
            'graph_edit_url': (
                reverse('agent_builder:editor', args=[graph.pk]) if graph else ''
            ),
            'trace_url': reverse('agent_builder:run-detail', args=[run.pk]),
            'duration_ms': _duration_ms(run, now),
        })

    context = {
        'rows': rows,
        'statuses': AgentRun.Status.choices,
        'selected_status': raw_status,
        'selected_graph': raw_graph,
        'graphs': list(graph_service.list_graphs(company)),
        'filter_error': filter_error,
        'active_tab': 'runs',
    }
    is_htmx = request.headers.get('HX-Request') == 'true'
    template = (
        'agent_builder/_runs_table.html' if is_htmx
        else 'agent_builder/runs.html'
    )
    return render(request, template, context)


@login_required
@require_GET
def run_detail_view(request, run_id):
    """``GET /agent-builder/runs/<id>/`` — детальная трасса запуска компании.

    Сводка/итог, ошибка, события по seq и дерево спанов. Метаданные спанов и
    payload событий маскированы сервисом ``trace_payload`` (повторное
    маскирование здесь не нужно); сырые вход/выход/чекпоинт не показываются.
    """
    company, _role = _access_or_403(request)
    try:
        run = get_run(company, run_id)
    except RunNotFoundError as exc:
        raise Http404('Запуск не найден.') from exc

    payload = trace_payload(run)
    version = run.graph_version
    graph = version.graph if version is not None else None
    event_rows = [
        {
            'event': event,
            'payload_json': (
                json.dumps(event.get('payload'), ensure_ascii=False, indent=2)
                if event.get('payload') else ''
            ),
        }
        for event in payload['events']
    ]
    context = {
        'run': run,
        'info': payload['run'],
        'summary': payload['summary'],
        'span_rows': _span_rows(payload['spans']),
        'event_rows': event_rows,
        'graph': graph,
        'position_launch_url': _position_launch_url(
            graph.position if graph is not None else None
        ),
        'active_tab': 'runs',
        'editor_url': (
            reverse('agent_builder:editor', args=[graph.pk]) if graph else ''
        ),
    }
    return render(request, 'agent_builder/run_detail.html', context)
