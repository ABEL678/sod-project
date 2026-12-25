"""Страницы конструктора ИИ-агентов (волна 7, шаг 7.1).

Тонкая Django-вьюха страницы редактора графа. Права чтения — как у API
(``resolve_access``: роль своей компании из ``READ_ROLES``; компания — только
``request.user.userprofile.company``), чужой или несуществующий граф → 404,
аноним → редирект на вход (``@login_required``). Бизнес-логики нет: граф и
текущая версия читаются сервисами ``agent_builder.services.graphs``.

Данные для React-острова передаются контрактом ``data-*`` контейнера
``#agent-builder-root`` и ``json_script`` канонического ``graph_json``
текущей версии (элемент ``#agent-builder-initial-graph``). Контракт описан в
``agent_builder/README.md`` (раздел «Страница редактора (волна 7, шаг 7.1)»
и ``frontend/agent-builder/src/island/config.ts``).
"""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET

from agent_builder.api.base import WRITE_ROLES, resolve_access
from agent_builder.api.errors import APIRequestError
from agent_builder.services import graphs as graph_service
from agent_builder.services.errors import GraphNotFoundError

__all__ = ['editor_view']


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

    context = {
        'graph': graph,
        'current_version': current_version,
        'graph_json': graph_json,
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
