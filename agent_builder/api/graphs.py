"""Эндпоинты графов, версий, validate и импорта/экспорта (волна 6, шаг 6.1).

Тонкие вьюхи: разбор запроса (DRF-сериализаторы), права (``resolve_access``)
и вызов сервисов ``agent_builder.services.graphs``. Бизнес-логики нет.
"""

from __future__ import annotations

from rest_framework.response import Response

from agent_builder.models import AgentGraph
from agent_builder.services import graphs as graph_service

from .base import AgentBuilderAPIView, request_data, resolve_access, validated
from .serializers import (
    GraphCreateSerializer,
    ImportSerializer,
    ValidateSerializer,
    VersionSaveSerializer,
    graph_summary,
    version_detail,
    version_summary,
)

__all__ = [
    'GraphListView',
    'GraphDetailView',
    'GraphVersionListView',
    'GraphVersionDetailView',
    'GraphExportView',
    'GraphImportView',
    'ValidateView',
]


class GraphListView(AgentBuilderAPIView):
    """``GET /agent-builder/api/graphs/`` — список графов своей компании (чтение)."""

    def get(self, request):
        company, _role = resolve_access(request)
        rows = list(graph_service.list_graphs(company))
        return Response({
            'graphs': [graph_summary(row) for row in rows],
            'count': len(rows),
        })

    def post(self, request):
        """``POST /agent-builder/api/graphs/`` — создать граф с версией 1 (admin/gip)."""
        company, _role = resolve_access(request, write=True)
        data = validated(GraphCreateSerializer(data=request_data(request)))
        graph, version = graph_service.create_graph(
            company,
            name=data['name'],
            graph_json=data['graph'],
            description=data.get('description', ''),
            mode=data.get('mode') or AgentGraph.Mode.WORKFLOW,
            project=data.get('project'),
            user=request.user,
        )
        return Response({
            'graph': graph_summary(
                graph, current_version=version.version, versions_count=1,
            ),
            'version': version_summary(version),
        }, status=201)


class GraphDetailView(AgentBuilderAPIView):
    """``GET /agent-builder/api/graphs/<id>/`` — граф, текущая версия, список версий."""

    def get(self, request, graph_id):
        company, _role = resolve_access(request)
        graph = graph_service.get_graph(company, graph_id)
        versions = graph_service.graph_versions(company, graph_id)
        current = versions[0].version if versions else None
        return Response({
            'graph': graph_summary(
                graph, current_version=current, versions_count=len(versions),
            ),
            'current_version': current,
            'versions': [version_summary(row) for row in versions],
        })


class GraphVersionListView(AgentBuilderAPIView):
    """``GET/POST /agent-builder/api/graphs/<id>/versions/`` — список / новая версия."""

    def get(self, request, graph_id):
        company, _role = resolve_access(request)
        versions = graph_service.graph_versions(company, graph_id)
        return Response({
            'graph_id': graph_id,
            'versions': [version_summary(row) for row in versions],
            'count': len(versions),
        })

    def post(self, request, graph_id):
        company, _role = resolve_access(request, write=True)
        data = validated(VersionSaveSerializer(data=request_data(request)))
        graph, version = graph_service.save_version(
            company, graph_id, data['graph_json'], data['base_version'],
            user=request.user,
        )
        return Response({
            'graph': graph_summary(
                graph, current_version=version.version,
                versions_count=version.version,
            ),
            'version': version_summary(version),
        }, status=201)


class GraphVersionDetailView(AgentBuilderAPIView):
    """``GET /agent-builder/api/graphs/<id>/versions/<n>/`` — версия целиком."""

    def get(self, request, graph_id, version):
        company, _role = resolve_access(request)
        row = graph_service.get_version(company, graph_id, version)
        return Response({'version': version_detail(row)})


class GraphExportView(AgentBuilderAPIView):
    """``GET /agent-builder/api/graphs/<id>/export/?version=N`` — экспорт JSON."""

    def get(self, request, graph_id):
        company, _role = resolve_access(request)
        document = graph_service.export_graph(
            company, graph_id, request.query_params.get('version'),
        )
        return Response(document)


class GraphImportView(AgentBuilderAPIView):
    """``POST /agent-builder/api/import/`` — атомарный импорт JSON (admin/gip)."""

    def post(self, request):
        company, _role = resolve_access(request, write=True)
        data = validated(ImportSerializer(data=request_data(request)))
        graph, version, created = graph_service.import_graph(
            company,
            graph=data['graph'],
            target_graph_id=data.get('target_graph_id'),
            base_version=data.get('base_version'),
            project=data.get('project'),
            name=data.get('name') or None,
            user=request.user,
        )
        return Response({
            'graph': graph_summary(
                graph, current_version=version.version,
                versions_count=version.version if created else None,
            ),
            'version': version_detail(version),
            'created': created,
        }, status=201)


class ValidateView(AgentBuilderAPIView):
    """``POST /agent-builder/api/validate/`` — замечания ``validate_graph`` (чтение)."""

    def post(self, request):
        _company, _role = resolve_access(request)
        data = validated(ValidateSerializer(data=request_data(request)))
        return Response(graph_service.validate_document(data['graph_json']))
