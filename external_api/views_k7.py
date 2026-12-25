"""Внешний API К7 «Конструктор агентов» (волна 2.1B, задачи 2.1–2.6).

Маршруты ``/api/v1/agent-builder/*`` по ``docs/SPINE_CONTRACTS_K7_AGENT_BUILDER.md``:
чтение/запись графов и шаблонов, ``validate/``, ``runs/`` (идемпотентный
запуск с контекстом и проверкой проекта по реестру), наблюдение
(``runs/``, ``events/``, ``trace/``), ``cancel/`` и HITL ``resume/``.
Аутентификация — ``ApiToken`` (Bearer), компания — **только** из токена,
``company_id`` из тела/query игнорируется. Вьюхи тонкие: проверка схемы,
вызов сервисов ``agent_builder``, аудит внешнего действия (``k7_audit``).
"""

from __future__ import annotations

from django.db import transaction
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from agent_builder.domain.runtime import ACTIVE_STATUSES
from agent_builder.models import AgentGraphVersion, AgentRun
from agent_builder.services import (
    cancel_run,
    create_graph,
    get_graph,
    get_run,
    get_version,
    graph_versions,
    list_graphs,
    list_runs,
    read_events,
    resume_run,
    save_version,
    trace_payload,
    validate_document,
)
from agent_builder.services.errors import HumanTimeoutError, RunNotFoundError
from agent_builder.services.queries import DEFAULT_EVENT_LIMIT, MAX_EVENT_LIMIT
from external_api.authentication import ApiTokenAuthentication
from external_api.exceptions import error_response
from external_api.k7_audit import (
    AUDIT_GRAPH_CREATE,
    AUDIT_GRAPH_UPDATE,
    AUDIT_RUN_CANCEL,
    AUDIT_RUN_CREATE,
    AUDIT_RUN_RESUME,
    AUDIT_VALIDATE,
    record_external_audit,
)
from external_api.k7_context import (
    SOURCE_GIP,
    SOURCE_SOD,
    canonical_payload_hash,
    key_hash,
    parse_context,
    parse_initiator,
    resolve_project_by_external_id,
)
from external_api.k7_errors import (
    K7ValidationError,
    agent_builder_error_response,
    not_found,
    validation_error,
)
from external_api.k7_runs import (
    IdempotencyConflictError,
    create_run_idempotent,
    is_expired,
)
from external_api.k7_serializers import (
    graph_card,
    graph_detail,
    parse_graph_create,
    parse_resume,
    parse_run_create,
    parse_validate,
    parse_version_save,
    run_external,
    validate_result,
    z_times,
)
from external_api.k7_templates import builtin_templates
from external_api.models import ApiToken, AgentRunIdempotency
from external_api.permissions import HasScope
from external_api.views import IDEMPOTENCY_KEY_MAX_LENGTH

__all__ = [
    'K7GraphListView', 'K7GraphDetailView', 'K7TemplateListView',
    'K7ValidateView', 'K7RunListView', 'K7RunDetailView', 'K7RunEventsView',
    'K7RunTraceView', 'K7RunCancelView', 'K7RunResumeView',
]

SCHEMA_VERSION = 'agent-builder-v1'


class K7APIView(APIView):
    """База внешних вьюх К7: Bearer-токен, scope, единый конверт, ``schema_version``."""

    authentication_classes = [ApiTokenAuthentication]
    permission_classes = [IsAuthenticated, HasScope]
    throttle_classes = [UserRateThrottle]

    def initial(self, request, *args, **kwargs):
        """Scope по методу: ``scope_<method>`` переопределяет ``required_scope``."""
        scope = getattr(self, f'scope_{request.method.lower()}', None)
        if scope is not None:
            self.required_scope = scope
        super().initial(request, *args, **kwargs)

    def handle_exception(self, exc):
        if isinstance(exc, K7ValidationError):
            return validation_error(exc)
        if isinstance(exc, IdempotencyConflictError):
            return error_response(
                'idempotency_conflict', str(exc), status=409,
                details={'reason': 'idempotency_conflict'},
                errors={'non_field_errors': [str(exc)]},
            )
        mapped = agent_builder_error_response(exc)
        if mapped is not None:
            return mapped
        return super().handle_exception(exc)

    def ok(self, data=None, status=200):
        body = {'schema_version': SCHEMA_VERSION}
        if data:
            body.update(data)
        return Response(z_times(body), status=status)

    @staticmethod
    def company(request):
        return request.auth.company


def _query_int(request, name, *, default, minimum=None, maximum=None):
    raw = request.query_params.get(name)
    if raw is None or raw == '':
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise K7ValidationError(
            f'Параметр {name} должен быть целым числом.',
            reason='invalid_query', field=name,
            errors={name: ['Ожидается целое число.']},
        ) from None
    if minimum is not None and value < minimum:
        raise K7ValidationError(
            f'Параметр {name} должен быть не меньше {minimum}.',
            reason='invalid_query', field=name,
            errors={name: [f'Минимум {minimum}.']},
        )
    if maximum is not None and value > maximum:
        raise K7ValidationError(
            f'Параметр {name} должен быть не больше {maximum}.',
            reason='invalid_query', field=name,
            errors={name: [f'Максимум {maximum}.']},
        )
    return value


def _version_for_company(company, selector):
    """Версия графа компании по селектору ``graph_version`` | ``graph``+``version``."""
    queryset = AgentGraphVersion.objects.select_related('graph').filter(
        graph__company=company,
    )
    if 'graph_version' in selector:
        version = queryset.filter(pk=selector['graph_version']).first()
    else:
        version = queryset.filter(
            graph_id=selector['graph'], version=selector['version'],
        ).first()
    if version is None:
        raise RunNotFoundError(
            'Версия графа не найдена.', code='graph_version_not_found',
        )
    return version


class K7GraphListView(K7APIView):
    """``GET/POST /api/v1/agent-builder/graphs/`` — список / создание графа."""

    required_scope = ApiToken.Scope.AGENT_READ
    scope_post = ApiToken.Scope.AGENT_WRITE

    def get(self, request):
        rows = list(list_graphs(self.company(request)))
        return self.ok({'graphs': [z_times(graph_card(row)) for row in rows],
                        'count': len(rows)})

    def post(self, request):
        token = request.auth
        payload = parse_graph_create(request.data)
        with transaction.atomic():
            graph, version = create_graph(
                token.company, name=payload['name'], graph_json=payload['graph'],
                description=payload['description'], mode=payload['mode'],
                project=payload['project'], user=None,
            )
            record_external_audit(
                token=token, action=AUDIT_GRAPH_CREATE, object_type='graph',
                object_id=graph.pk, version=version.version,
            )
        return self.ok({
            'graph': graph_detail(graph, version), 'version': version.version,
        }, status=201)


class K7GraphDetailView(K7APIView):
    """``GET/PUT /api/v1/agent-builder/graphs/{id}/`` — граф с версией / новая версия."""

    required_scope = ApiToken.Scope.AGENT_READ
    scope_put = ApiToken.Scope.AGENT_WRITE

    def get(self, request, graph_id):
        company = self.company(request)
        graph = get_graph(company, graph_id)
        versions = graph_versions(company, graph.pk)
        if not versions:
            raise RunNotFoundError(
                'Версия графа не найдена.', code='graph_version_not_found',
            )
        raw_version = request.query_params.get('version')
        if raw_version in (None, ''):
            version = versions[0]
        else:
            try:
                number = int(raw_version)
            except (TypeError, ValueError):
                raise K7ValidationError(
                    'Параметр version должен быть целым числом.',
                    reason='invalid_query', field='version',
                    errors={'version': ['Ожидается целое число.']},
                ) from None
            version = get_version(company, graph.pk, number)
        return self.ok({'graph': graph_detail(
            graph, version, current_version=versions[0].version,
            versions_count=len(versions),
        )})

    def put(self, request, graph_id):
        token = request.auth
        payload = parse_version_save(request.data)
        with transaction.atomic():
            graph, version = save_version(
                token.company, graph_id, payload['graph_json'],
                payload['base_version'], user=None,
            )
            record_external_audit(
                token=token, action=AUDIT_GRAPH_UPDATE, object_type='graph',
                object_id=graph.pk, version=version.version,
            )
        return self.ok({
            'graph': graph_detail(graph, version), 'version': version.version,
        })


class K7TemplateListView(K7APIView):
    """``GET /api/v1/agent-builder/templates/`` — глобальные встроенные шаблоны."""

    required_scope = ApiToken.Scope.AGENT_READ

    def get(self, request):
        templates = builtin_templates()
        return self.ok({'templates': templates, 'count': len(templates)})


class K7ValidateView(K7APIView):
    """``POST /api/v1/agent-builder/validate/`` — валидация без сохранения."""

    required_scope = ApiToken.Scope.AGENT_WRITE

    def post(self, request):
        token = request.auth
        graph_json = parse_validate(request.data)
        result = validate_document(graph_json)
        record_external_audit(
            token=token, action=AUDIT_VALIDATE, object_type='graph', object_id=None,
        )
        return self.ok(validate_result(result))


class K7RunListView(K7APIView):
    """``GET/POST /api/v1/agent-builder/runs/`` — список запусков / идемпотентный запуск."""

    required_scope = ApiToken.Scope.AGENT_READ
    scope_post = ApiToken.Scope.AGENT_RUN

    def get(self, request):
        company = self.company(request)
        status = request.query_params.get('status') or None
        if status is not None and status not in AgentRun.Status.values:
            raise K7ValidationError(
                f'Неизвестный статус фильтра: {status!r}.',
                reason='invalid_query', field='status',
                errors={'status': ['Неизвестный статус.']},
            )
        graph_param = request.query_params.get('graph')
        graph_id = None
        if graph_param not in (None, ''):
            try:
                graph_id = int(graph_param)
            except (TypeError, ValueError):
                raise K7ValidationError(
                    'Параметр graph должен быть целым числом.',
                    reason='invalid_query', field='graph',
                    errors={'graph': ['Ожидается целое число.']},
                ) from None
            graph_id = get_graph(company, graph_id).pk
        rows = list(list_runs(company, status=status, graph_id=graph_id))
        return self.ok({'runs': [run_external(row) for row in rows],
                        'count': len(rows)})

    def post(self, request):
        token = request.auth
        company = token.company
        key = request.headers.get('Idempotency-Key', '')
        if not isinstance(key, str) or not key.strip():
            raise K7ValidationError(
                'Заголовок Idempotency-Key обязателен.',
                reason='idempotency_key_required', field='Idempotency-Key',
                errors={'Idempotency-Key': ['Обязательный заголовок.']},
            )
        if len(key) > IDEMPOTENCY_KEY_MAX_LENGTH:
            return error_response(
                'payload_rejected',
                f'Idempotency-Key: длина {len(key)} больше '
                f'{IDEMPOTENCY_KEY_MAX_LENGTH} (§2)',
                status=422,
            )
        selector, run_input, raw_context, canonical = parse_run_create(request.data)
        payload_hash = canonical_payload_hash(canonical)
        existing = (
            AgentRunIdempotency.objects.filter(company=company, call_key=key).first()
        )
        if existing is not None and is_expired(existing):
            existing = None
        if existing is not None:
            if existing.payload_hash != payload_hash:
                raise IdempotencyConflictError(
                    'Idempotency-Key уже использован с другим телом запроса.',
                )
            run = get_run(company, existing.run_id)
            return self.ok({'run': run_external(run)}, status=200)
        context = parse_context(raw_context)
        project = None
        if context['source'] == SOURCE_GIP:
            project = resolve_project_by_external_id(
                company, context['project_external_id'],
            )
            if project is None:
                return not_found('project_not_found', 'Проект не найден.')
        version = _version_for_company(company, selector)

        def _audit(run):
            record_external_audit(
                token=token, action=AUDIT_RUN_CREATE, object_type='run',
                object_id=run.pk, run=run, source=context['source'],
                actor_external_id=context.get('actor_external_id'),
                on_behalf_of=context.get('on_behalf_of'),
                extra={
                    'project_external_id': context.get('project_external_id'),
                    'idempotency_key_hash': key_hash(key),
                },
            )

        run, created = create_run_idempotent(
            company=company, call_key=key, payload_hash=payload_hash,
            version=version, input=run_input, context=context, project=project,
            token=token, on_created=_audit,
        )
        if created:
            run = get_run(company, run.pk)
        return self.ok({'run': run_external(run)}, status=201 if created else 200)


class K7RunDetailView(K7APIView):
    """``GET /api/v1/agent-builder/runs/{id}/`` — детали запуска своей компании."""

    required_scope = ApiToken.Scope.AGENT_READ

    def get(self, request, run_id):
        run = get_run(self.company(request), run_id)
        return self.ok({'run': run_external(run)})


class K7RunEventsView(K7APIView):
    """``GET /api/v1/agent-builder/runs/{id}/events/?after_seq=N&limit=K``."""

    required_scope = ApiToken.Scope.AGENT_READ

    def get(self, request, run_id):
        run = get_run(self.company(request), run_id)
        after_seq = _query_int(request, 'after_seq', default=0, minimum=0)
        limit = _query_int(
            request, 'limit', default=DEFAULT_EVENT_LIMIT, minimum=1,
            maximum=MAX_EVENT_LIMIT,
        )
        page = read_events(run, after_seq=after_seq, limit=limit)
        return self.ok({
            'run_id': run.pk,
            'status': run.status,
            'is_terminal': run.status not in ACTIVE_STATUSES,
            **page,
        })


class K7RunTraceView(K7APIView):
    """``GET /api/v1/agent-builder/runs/{id}/trace/`` — спаны/события/итог (маскировано)."""

    required_scope = ApiToken.Scope.AGENT_READ

    def get(self, request, run_id):
        run = get_run(self.company(request), run_id)
        return self.ok({'run_id': run.pk, **trace_payload(run)})


class K7RunCancelView(K7APIView):
    """``POST /api/v1/agent-builder/runs/{id}/cancel/`` — отмена активного запуска."""

    required_scope = ApiToken.Scope.AGENT_RUN

    def post(self, request, run_id):
        token = request.auth
        company = token.company
        initiator = parse_initiator(request.data if request.data is not None else {})
        run = get_run(company, run_id)
        actor_external_id = initiator['actor_external_id'] or run.actor_external_id
        on_behalf_of = initiator['on_behalf_of'] or run.on_behalf_of
        actor_name = on_behalf_of or actor_external_id or ''
        cancel_run(run.pk, actor=actor_name)
        record_external_audit(
            token=token, action=AUDIT_RUN_CANCEL, object_type='run',
            object_id=run.pk, run=run, source=run.source or SOURCE_SOD,
            actor_external_id=actor_external_id, on_behalf_of=on_behalf_of,
        )
        run = get_run(company, run.pk)
        return self.ok({'run': run_external(run)})


class K7RunResumeView(K7APIView):
    """``POST /api/v1/agent-builder/runs/{id}/resume/`` — HITL-решение approve/reject/edit."""

    required_scope = ApiToken.Scope.AGENT_RESUME

    def post(self, request, run_id):
        token = request.auth
        company = token.company
        payload = parse_resume(request.data)
        initiator = parse_initiator(request.data)
        run = get_run(company, run_id)
        actor_external_id = initiator['actor_external_id'] or run.actor_external_id
        on_behalf_of = initiator['on_behalf_of'] or run.on_behalf_of
        actor_name = on_behalf_of or actor_external_id or ''
        decision = {'decision': payload['decision']}
        if payload['has_data']:
            decision['data'] = payload['data']
        if payload['comment']:
            decision['comment'] = payload['comment']
        try:
            resume_run(run.pk, decision, actor=actor_name)
        except HumanTimeoutError:
            record_external_audit(
                token=token, action=AUDIT_RUN_RESUME, object_type='run',
                object_id=run.pk, run=run, source=run.source or SOURCE_SOD,
                actor_external_id=actor_external_id, on_behalf_of=on_behalf_of,
                decision=payload['decision'], extra={'outcome': 'human_timeout'},
            )
            raise
        record_external_audit(
            token=token, action=AUDIT_RUN_RESUME, object_type='run',
            object_id=run.pk, run=run, source=run.source or SOURCE_SOD,
            actor_external_id=actor_external_id, on_behalf_of=on_behalf_of,
            decision=payload['decision'],
        )
        run = get_run(company, run.pk)
        return self.ok({'run': run_external(run)})
