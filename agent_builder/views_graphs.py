"""Страница «Графы агентов» конструктора ИИ-агентов (волна 7).

Тонкая Django-вьюха: список графов своей компании (``list_graphs``) и
создание графа (POST + CSRF) — пустой стартовый граф через ``create_graph``
или граф из встроенного шаблона через ``import_graph`` (тот же путь, что у
``POST /agent-builder/api/import/`` без ``target_graph_id``). Права — как у
API (``resolve_access``): читать могут роли ``READ_ROLES``; создавать —
только ``WRITE_ROLES`` (admin/gip); без компании/роль без чтения → 403;
аноним → редирект на вход. Бизнес-логики нет: всё в сервисах
``agent_builder.services.graphs`` и ``agent_builder.services.templates``.
"""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from agent_builder.api.base import WRITE_ROLES, resolve_access
from agent_builder.api.errors import APIRequestError
from agent_builder.services import graphs as graph_service
from agent_builder.services.errors import GraphServiceError
from agent_builder.services.templates import builtin_templates

__all__ = ['graphs_view']

#: Имя графа по умолчанию для «Создать граф».
DEFAULT_GRAPH_NAME = 'Новый агент'


def _access_or_403(request, *, write=False):
    """Компания и роль своей компании (как API); иначе 403."""
    try:
        return resolve_access(request, write=write)
    except APIRequestError as exc:
        raise PermissionDenied(exc.message) from exc


def blank_graph_document(name=DEFAULT_GRAPH_NAME):
    """Канонический стартовый граф: start → end (валиден, без предупреждений)."""
    return {
        'schema_version': 1,
        'id': None,
        'name': name,
        'mode': 'workflow',
        'nodes': [
            {
                'id': 'start_1', 'type': 'start', 'data': {},
                'position': {'x': 80, 'y': 160},
            },
            {
                'id': 'end_1', 'type': 'end', 'data': {},
                'position': {'x': 420, 'y': 160},
            },
        ],
        'edges': [
            {'id': 'edge_1', 'source': 'start_1', 'target': 'end_1'},
        ],
        'settings': {},
    }


def _create_from_post(request):
    """POST: создать пустой граф или граф из шаблона; успех → редактор."""
    company, _role = _access_or_403(request, write=True)
    action = (request.POST.get('action') or '').strip()
    try:
        if action == 'blank':
            graph, _version = graph_service.create_graph(
                company,
                name=DEFAULT_GRAPH_NAME,
                graph_json=blank_graph_document(),
                user=request.user,
            )
        elif action == 'template':
            template_id = (request.POST.get('template') or '').strip()
            template = next(
                (item for item in builtin_templates() if item['id'] == template_id),
                None,
            )
            if template is None:
                return HttpResponseBadRequest('Неизвестный шаблон.')
            graph, _version, _created = graph_service.import_graph(
                company, graph=template['graph_json'], user=request.user,
            )
            # Волна 4 (остаток волны 3): граф из шаблона institute:<code>
            # привязывается к должности, если привязка ещё не задана.
            position_code = (template.get('metadata') or {}).get('position_code')
            if position_code and graph.position_id is None:
                from institute.domain.models import Position

                position = Position.objects.filter(code=position_code).first()
                if position is not None:
                    graph.position = position
                    graph.save(update_fields=['position', 'updated_at'])
        else:
            return HttpResponseBadRequest('Неизвестное действие.')
    except GraphServiceError as exc:
        return HttpResponseBadRequest(str(exc.message))
    return redirect('agent_builder:editor', graph_id=graph.pk)


@login_required
@require_http_methods(['GET', 'POST'])
def graphs_view(request):
    """``GET/POST /agent-builder/graphs/`` — список графов и создание графа."""
    if request.method == 'POST':
        return _create_from_post(request)

    company, role = _access_or_403(request)
    graphs = list(graph_service.list_graphs(company))
    rows = [
        {
            'graph': graph,
            'edit_url': reverse('agent_builder:editor', args=[graph.pk]),
            'runs_url': reverse('agent_builder:runs') + f'?graph={graph.pk}',
        }
        for graph in graphs
    ]
    templates = builtin_templates()
    context = {
        'rows': rows,
        'templates': templates,
        'can_write': role in WRITE_ROLES,
        'user_role': role,
        'active_tab': 'graphs',
    }
    return render(request, 'agent_builder/graphs.html', context)
