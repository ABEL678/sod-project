"""Сериализаторы входа и представление выхода API agent_builder (волна 6).

Вход — DRF ``Serializer`` (валидация типов/полей до вызова сервиса; ошибки →
400 ``invalid_request`` с ``issues``). Выход — функции-сборщики dict
(``graph_summary``, ``version_summary``, ``version_detail``, ``run_summary``):
единый JSON-контракт для списков/деталей. Секреты в ``input``/``output``
запуска маскируются на чтении (``mask_secrets``).
"""

from __future__ import annotations

from rest_framework import serializers

from agent_builder.domain.masking import mask_secrets
from agent_builder.models import AgentGraph

__all__ = [
    'GraphCreateSerializer',
    'VersionSaveSerializer',
    'ImportSerializer',
    'ValidateSerializer',
    'RunCreateSerializer',
    'ResumeSerializer',
    'graph_summary',
    'version_summary',
    'version_detail',
    'run_summary',
]

META_TEXT_LIMIT = 1000


class GraphCreateSerializer(serializers.Serializer):
    """Создание графа: имя, описание/режим/проект и документ графа (версия 1)."""

    name = serializers.CharField(max_length=255)
    description = serializers.CharField(required=False, allow_blank=True, default='')
    mode = serializers.ChoiceField(
        choices=AgentGraph.Mode.choices, required=False,
        default=AgentGraph.Mode.WORKFLOW,
    )
    project = serializers.IntegerField(required=False, allow_null=True, default=None)
    graph = serializers.JSONField()


class VersionSaveSerializer(serializers.Serializer):
    """Сохранение новой версии: документ графа + ожидаемая текущая версия."""

    graph_json = serializers.JSONField()
    base_version = serializers.IntegerField(min_value=0)


class ImportSerializer(serializers.Serializer):
    """Импорт JSON: документ графа, опционально целевой граф и base_version."""

    graph = serializers.JSONField()
    target_graph_id = serializers.IntegerField(
        required=False, allow_null=True, default=None,
    )
    base_version = serializers.IntegerField(
        required=False, allow_null=True, default=None, min_value=0,
    )
    project = serializers.IntegerField(required=False, allow_null=True, default=None)
    name = serializers.CharField(
        required=False, allow_blank=True, max_length=255, default='',
    )


class ValidateSerializer(serializers.Serializer):
    """Валидация документа графа без сохранения."""

    graph_json = serializers.JSONField()


class RunCreateSerializer(serializers.Serializer):
    """Создание запуска: ``graph_version`` или пара ``graph`` + ``version``,
    ``input`` и необязательный контекст ``context`` (К7, волна 2.1A)."""

    graph_version = serializers.IntegerField(required=False)
    graph = serializers.IntegerField(required=False)
    version = serializers.IntegerField(required=False)
    input = serializers.JSONField(required=False, default=dict)
    context = serializers.JSONField(required=False)


class ResumeSerializer(serializers.Serializer):
    """Решение HITL: ``approve``/``reject``/``edit`` (+ ``data``/``comment``)."""

    decision = serializers.ChoiceField(choices=['approve', 'reject', 'edit'])
    data = serializers.JSONField(required=False)
    comment = serializers.CharField(required=False, allow_blank=True)


def _iso(value):
    return value.isoformat() if value is not None else None


def _username(user):
    return user.username if user is not None else None


def graph_summary(graph, *, current_version=None, versions_count=None):
    """Краткое представление графа (список/детали)."""
    if current_version is None:
        current_version = getattr(graph, 'current_version', None)
    if versions_count is None:
        versions_count = getattr(graph, 'versions_count', None)
    created_by = graph.created_by if graph.created_by_id else None
    return {
        'id': graph.pk,
        'name': graph.name,
        'description': graph.description,
        'mode': graph.mode,
        'project': graph.project_id,
        'created_by': _username(created_by),
        'created_at': _iso(graph.created_at),
        'updated_at': _iso(graph.updated_at),
        'current_version': current_version,
        'versions_count': versions_count,
    }


def version_summary(version):
    """Краткое представление версии (список версий, детали графа)."""
    created_by = version.created_by if version.created_by_id else None
    return {
        'version': version.version,
        'created_at': _iso(version.created_at),
        'created_by': _username(created_by),
    }


def version_detail(version):
    """Версия целиком: номер/автор/время + канонический ``graph_json``."""
    data = version_summary(version)
    data['graph_id'] = version.graph_id
    data['graph_json'] = version.graph_json or {}
    return data


def run_summary(run):
    """Краткое представление запуска (список/детали/команды)."""
    version = run.graph_version if run.graph_version_id else None
    created_by = run.created_by if run.created_by_id else None
    return {
        'id': run.pk,
        'status': run.status,
        'graph_id': version.graph_id if version is not None else None,
        'graph_version': version.version if version is not None else None,
        'project': run.project_id,
        'input': mask_secrets(run.input or {}, max_length=META_TEXT_LIMIT),
        'output': mask_secrets(run.output or {}, max_length=META_TEXT_LIMIT),
        'error_code': run.error_code,
        'error_message': run.error_message,
        'tokens_in': run.tokens_in,
        'tokens_out': run.tokens_out,
        'cost_estimate': (
            float(run.cost_estimate) if run.cost_estimate is not None else None
        ),
        'trace_purged_at': _iso(run.trace_purged_at),
        'cancel_requested': run.cancel_requested,
        'created_by': _username(created_by),
        'created_at': _iso(run.created_at),
        'started_at': _iso(run.started_at),
        'finished_at': _iso(run.finished_at),
    }
