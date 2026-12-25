"""Эндпоинты запусков, событий и трассы (волна 6, шаги 6.3–6.4).

Тонкие вьюхи: права (``resolve_access``), разбор входа, вызов сервисов
(``create_run``/``cancel_run``/``resume_run``) и чтение (``services.queries``).
Ни LLM, ни инструменты, ни ``execute_run`` синхронно не вызываются: постановка
Celery-задачи — только внутри ``create_run``/``resume_run`` через
``transaction.on_commit``.
"""

from __future__ import annotations

from rest_framework.response import Response

from agent_builder.domain.runtime import ACTIVE_STATUSES
from agent_builder.models import AgentGraphVersion, AgentRun
from agent_builder.services import (
    cancel_run,
    create_run,
    get_graph,
    get_run,
    list_runs,
    read_events,
    resume_run,
    trace_payload,
)
from agent_builder.services.errors import RunNotFoundError
from agent_builder.services.queries import DEFAULT_EVENT_LIMIT, MAX_EVENT_LIMIT

from .base import AgentBuilderAPIView, request_data, resolve_access, validated
from .errors import APIRequestError
from .serializers import ResumeSerializer, RunCreateSerializer, run_summary

__all__ = [
    'RunListView',
    'RunDetailView',
    'RunCancelView',
    'RunResumeView',
    'RunEventsView',
    'RunTraceView',
]


def _issue(field, message):
    return [{
        'severity': 'error', 'code': 'invalid_field', 'message': message,
        'node_id': None, 'path': field,
    }]


def _query_int(request, name, *, default, minimum=None, maximum=None):
    """Целочисленный query-параметр с проверкой границ (иначе 400 с issues)."""
    raw = request.query_params.get(name)
    if raw is None or raw == '':
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise APIRequestError(
            f'Параметр {name} должен быть целым числом.',
            code='invalid_request', status=400, issues=_issue(name, 'Ожидается целое число.'),
        ) from None
    if minimum is not None and value < minimum:
        raise APIRequestError(
            f'Параметр {name} должен быть не меньше {minimum}.',
            code='invalid_request', status=400,
            issues=_issue(name, f'Минимум {minimum}.'),
        )
    if maximum is not None and value > maximum:
        raise APIRequestError(
            f'Параметр {name} должен быть не больше {maximum}.',
            code='invalid_request', status=400,
            issues=_issue(name, f'Максимум {maximum}.'),
        )
    return value


def _version_for_company(company, data):
    """Версия графа своей компании по ``graph_version`` или ``graph``+``version``.

    Чужая/несуществующая версия → 404 ``graph_version_not_found`` (без раскрытия).
    """
    version_id = data.get('graph_version')
    if version_id is not None:
        version = (
            AgentGraphVersion.objects.select_related('graph')
            .filter(pk=version_id, graph__company=company).first()
        )
    else:
        graph_id = data.get('graph')
        number = data.get('version')
        version = None
        if graph_id is not None and number is not None:
            version = (
                AgentGraphVersion.objects.select_related('graph')
                .filter(
                    graph_id=graph_id, graph__company=company, version=number,
                ).first()
            )
        else:
            raise APIRequestError(
                'Укажите graph_version или пару graph+version.',
                code='invalid_request', status=400,
                issues=_issue('graph_version', 'Обязательно graph_version или graph+version.'),
            )
    if version is None:
        raise RunNotFoundError(
            'Версия графа не найдена.', code='graph_version_not_found',
        )
    return version


class RunListView(AgentBuilderAPIView):
    """``GET/POST /agent-builder/api/runs/`` — список с фильтрами / создание запуска."""

    def get(self, request):
        company, _role = resolve_access(request)
        status = request.query_params.get('status') or None
        if status is not None and status not in AgentRun.Status.values:
            raise APIRequestError(
                f'Неизвестный статус фильтра: {status!r}.',
                code='invalid_filter', status=400,
                issues=_issue('status', 'Неизвестный статус.'),
            )
        graph_param = request.query_params.get('graph')
        graph_id = None
        if graph_param not in (None, ''):
            try:
                graph_id = int(graph_param)
            except (TypeError, ValueError):
                raise APIRequestError(
                    'Параметр graph должен быть целым числом.',
                    code='invalid_filter', status=400,
                    issues=_issue('graph', 'Ожидается целое число.'),
                ) from None
            graph_id = get_graph(company, graph_id).pk
        rows = list(list_runs(company, status=status, graph_id=graph_id))
        return Response({
            'runs': [run_summary(row) for row in rows],
            'count': len(rows),
        })

    def post(self, request):
        company, _role = resolve_access(request, write=True)
        data = validated(RunCreateSerializer(data=request_data(request)))
        run_input = data.get('input', {})
        if not isinstance(run_input, dict):
            raise APIRequestError(
                'input должен быть JSON-объектом.', code='invalid_request',
                status=400,
                issues=_issue('input', 'Ожидается JSON-объект.'),
            )
        version = _version_for_company(company, data)
        context = data.get('context')
        if 'context' in data and not isinstance(context, dict):
            raise APIRequestError(
                'context должен быть JSON-объектом.', code='invalid_request',
                status=400,
                issues=_issue('context', 'Ожидается JSON-объект.'),
            )
        run = create_run(
            version, input=run_input, user=request.user, company=company,
            context=context,
        )
        return Response({'run': run_summary(run)}, status=201)


class RunDetailView(AgentBuilderAPIView):
    """``GET /agent-builder/api/runs/<id>/`` — детали запуска своей компании."""

    def get(self, request, run_id):
        company, _role = resolve_access(request)
        run = get_run(company, run_id)
        return Response({'run': run_summary(run)})


class RunCancelView(AgentBuilderAPIView):
    """``POST /agent-builder/api/runs/<id>/cancel/`` — отмена активного запуска."""

    def post(self, request, run_id):
        company, _role = resolve_access(request, write=True)
        run = get_run(company, run_id)
        cancel_run(run.pk, actor=request.user)
        run = get_run(company, run.pk)
        return Response({'run': run_summary(run)})


class RunResumeView(AgentBuilderAPIView):
    """``POST /agent-builder/api/runs/<id>/resume/`` — решение HITL (approve/reject/edit)."""

    def post(self, request, run_id):
        company, _role = resolve_access(request, write=True)
        run = get_run(company, run_id)
        data = validated(ResumeSerializer(data=request_data(request)))
        decision = {'decision': data['decision']}
        if 'data' in data:
            decision['data'] = data['data']
        if 'comment' in data:
            decision['comment'] = data['comment']
        resume_run(run.pk, decision, actor=request.user)
        run = get_run(company, run.pk)
        return Response({'run': run_summary(run)})


class RunEventsView(AgentBuilderAPIView):
    """``GET /agent-builder/api/runs/<id>/events/?after_seq=N&limit=K`` — курсор событий."""

    def get(self, request, run_id):
        company, _role = resolve_access(request)
        run = get_run(company, run_id)
        after_seq = _query_int(request, 'after_seq', default=0, minimum=0)
        limit = _query_int(
            request, 'limit', default=DEFAULT_EVENT_LIMIT, minimum=1,
            maximum=MAX_EVENT_LIMIT,
        )
        page = read_events(run, after_seq=after_seq, limit=limit)
        return Response({
            'run_id': run.pk,
            'status': run.status,
            'is_terminal': run.status not in ACTIVE_STATUSES,
            **page,
        })


class RunTraceView(AgentBuilderAPIView):
    """``GET /agent-builder/api/runs/<id>/trace/`` — спаны, события и итог (маскировано)."""

    def get(self, request, run_id):
        company, _role = resolve_access(request)
        run = get_run(company, run_id)
        return Response(trace_payload(run))
