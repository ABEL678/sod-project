from datetime import datetime, time

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.http import HttpResponseBadRequest, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.views import View
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from external_api.authentication import ApiTokenAuthentication
from external_api.exceptions import (
    NotSupportedError,
    SnapshotLimitExceeded,
    error_response,
    flatten_serializer_errors as _flatten_serializer_errors,
)
from external_api.models import ApiToken
from external_api.permissions import HasScope
from external_api.serializers import (
    ApiRfiReadSerializer,
    ApiTaskReadSerializer,
    AssignmentSyncSerializer,
    IssuePendingSerializer,
    IssueSyncSerializer,
    ProjectCreateSerializer,
    SpecificationSerializer,
    VorItemSerializer,
)
from storage.domain.models import Company, DesignTask, Project, RfiTask
from storage.domain.services import (
    REASON_REQUIRED,
    VALUE_ALREADY_SET,
    AssignmentReasonRequired,
    AssignmentRejected,
    AssignmentValueAlreadySet,
    ExternalIdConflict,
    ExternalIdRegistryError,
    PresetNotFound,
    SectionSnapshotOverflow,
    apply_assignment,
    build_preset_snapshot,
    build_sections_snapshot,
    create_api_token,
    create_project_from_template,
    create_vor_items,
    get_pending_issues,
    get_project_specifications,
    get_user_company,
    list_api_tokens,
    list_rfis,
    list_tasks,
    revoke_api_token,
    resolve_customer_name,
    rfi_summary_for_gip,
    sync_issues,
    task_summary_for_gip,
)


class ProjectCreateView(APIView):
    """POST /api/v1/projects/ — создание проекта внешней системой."""

    authentication_classes = [ApiTokenAuthentication]
    permission_classes = [IsAuthenticated, HasScope]
    throttle_classes = [UserRateThrottle]
    required_scope = ApiToken.Scope.PROJECTS_CREATE

    def post(self, request):
        serializer = ProjectCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        token = request.auth

        try:
            customer = resolve_customer_name(token.company, data.get("customer", ""))
            project = create_project_from_template(
                company=token.company,
                code=data["code"],
                name=data["name"],
                customer_id=customer.pk if customer else None,
                gip=request.user,
                created_by=request.user,
                template_key=data.get("template_key", "FULL"),
                base_code=data.get("base_code", ""),
            )
        except DjangoValidationError as exc:
            errors = (
                exc.message_dict
                if getattr(exc, "error_dict", None)
                else {"non_field_errors": exc.messages}
            )
            return error_response(
                "validation_error",
                _validation_message(exc),
                errors=errors,
            )
        except ValueError as exc:
            return error_response("validation_error", str(exc))
        except PermissionDenied as exc:
            return error_response(
                "forbidden",
                str(exc),
                status=403,
            )

        return Response(
            {
                "id": project.id,
                "code": project.code,
                "name": project.name,
                "customer_org": (
                    {"id": project.customer_org.pk, "name": project.customer_org.name}
                    if project.customer_org_id
                    else None
                ),
            },
            status=201,
        )


def _validation_message(exc):
    """Человеческий текст доменной ValidationError для конверта ошибок."""
    return "; ".join(str(message) for message in exc.messages) or "Ошибка валидации"


def _has_error_code(errors, code):
    """Есть ли среди ошибок сериализатора ошибка с конкретным DRF-кодом.

    Нужно, чтобы отличить «нет обоснования» (``422`` с
    ``details.reason="reason_required"``, §3.7 шаг 1) от прочей несхожести
    тела: код ставит сериализатор, текст — домен.
    """
    items = errors.values() if isinstance(errors, dict) else [errors]
    for value in items:
        messages = value if isinstance(value, (list, tuple)) else [value]
        for message in messages:
            if getattr(message, 'code', '') == code:
                return True
    return False


def _assignment_schema_error(serializer):
    """``422`` на тело, не прошедшее схему задания (§3.7 шаг 1, §2.3).

    Код только из перечня §2.3: ``payload_rejected``. Отдельный
    ``details.reason="reason_required"`` ставится лишь тогда, когда причина
    отказа — отсутствие обоснования: это различие зафиксировано §3.7, и ГИП
    показывает его человеку как «задание без обоснования», а не как ошибку
    формы.
    """
    details = None
    if _has_error_code(serializer.errors, REASON_REQUIRED):
        details = {'reason': REASON_REQUIRED}
    return error_response(
        'payload_rejected',
        _flatten_serializer_errors(serializer.errors),
        status=422,
        details=details,
        errors=serializer.errors,
    )


# ``Idempotency-Key`` — §2: «≤100, = call_key». Значение приходит из заголовка
# и целиком контролируется клиентом, поэтому предел проверяется на входе
# маршрута (``422`` в конверте §2.2), а не отдаётся реестру: реестр хранит
# ключ до 120 символов и отвергает более длинный ``ExternalIdFactInvalid``,
# которого нет в цепочке ``except`` вьюхи, — это давало ``500`` по вине
# входных данных (MAJOR-3 аудита С14).
IDEMPOTENCY_KEY_MAX_LENGTH = 100


def _idempotency_key_error(request):
    """``422 payload_rejected`` на ``Idempotency-Key`` длиннее предела §2."""
    key = request.headers.get('Idempotency-Key', '')
    if len(key) <= IDEMPOTENCY_KEY_MAX_LENGTH:
        return None
    return error_response(
        'payload_rejected',
        f'Idempotency-Key: длина {len(key)} больше '
        f'{IDEMPOTENCY_KEY_MAX_LENGTH} (§2)',
        status=422,
    )


def _api_project(request, code):
    project = Project.objects.filter(
        code=code,
        company=request.auth.company,
        is_deleted=False,
    ).first()
    if project is None:
        raise NotFound("Проект не найден")
    return project


class SpecificationListView(APIView):
    """GET /api/v1/projects/<code>/specifications/."""

    authentication_classes = [ApiTokenAuthentication]
    permission_classes = [IsAuthenticated, HasScope]
    throttle_classes = [UserRateThrottle]
    required_scope = ApiToken.Scope.PROJECTS_READ

    def get(self, request, code):
        project = _api_project(request, code)
        items = get_project_specifications(project)
        return Response(SpecificationSerializer(items, many=True).data)


class VorCreateView(APIView):
    """POST /api/v1/projects/<code>/vor/."""

    authentication_classes = [ApiTokenAuthentication]
    permission_classes = [IsAuthenticated, HasScope]
    throttle_classes = [UserRateThrottle]
    required_scope = ApiToken.Scope.PROJECTS_CREATE

    def post(self, request, code):
        project = _api_project(request, code)
        serializer = VorItemSerializer(data=request.data, many=True)
        serializer.is_valid(raise_exception=True)
        try:
            items = create_vor_items(
                request.user,
                project,
                serializer.validated_data,
            )
        except DjangoValidationError as exc:
            errors = (
                exc.message_dict
                if getattr(exc, "error_dict", None)
                else {"non_field_errors": exc.messages}
            )
            return error_response(
                "validation_error",
                _validation_message(exc),
                errors=errors,
            )
        except IntegrityError:
            return error_response(
                "validation_error",
                "Такая строка ВОР уже существует",
            )
        except PermissionDenied as exc:
            return error_response(
                "forbidden",
                str(exc),
                status=403,
            )

        return Response(
            {
                "created": len(items),
                "items": VorItemSerializer(items, many=True).data,
            },
            status=201,
        )


class IssueSyncView(APIView):
    """POST /api/v1/projects/<code>/issues/sync/."""

    authentication_classes = [ApiTokenAuthentication]
    permission_classes = [IsAuthenticated, HasScope]
    throttle_classes = [UserRateThrottle]
    required_scope = ApiToken.Scope.ISSUES_SYNC

    def post(self, request, code):
        project = _api_project(request, code)
        serializer = IssueSyncSerializer(data=request.data, many=True)
        serializer.is_valid(raise_exception=True)

        try:
            issues = sync_issues(
                request.user,
                project,
                serializer.validated_data,
            )
        except DjangoValidationError as exc:
            errors = (
                exc.message_dict
                if getattr(exc, "error_dict", None)
                else {"non_field_errors": exc.messages}
            )
            return error_response(
                "validation_error",
                _validation_message(exc),
                errors=errors,
            )
        except ValueError as exc:
            return error_response("validation_error", str(exc))
        except PermissionDenied as exc:
            return error_response(
                "forbidden",
                str(exc),
                status=403,
            )

        return Response(
            {
                "synced": len(issues),
                "issues": IssuePendingSerializer(issues, many=True).data,
            },
            status=200,
        )


class IssuePendingView(APIView):
    """GET /api/v1/projects/<code>/issues/pending/."""

    authentication_classes = [ApiTokenAuthentication]
    permission_classes = [IsAuthenticated, HasScope]
    throttle_classes = [UserRateThrottle]
    required_scope = ApiToken.Scope.ISSUES_READ

    def get(self, request, code):
        project = _api_project(request, code)
        return Response(
            IssuePendingSerializer(
                get_pending_issues(project),
                many=True,
            ).data
        )


class ApiTokenAdminMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Доступ к управлению токенами — только admin компании / superuser."""

    raise_exception = True

    def test_func(self):
        user = self.request.user
        if user.is_superuser:
            return True
        profile = getattr(user, "userprofile", None)
        return profile is not None and profile.role == "admin"

    def resolve_company(self):
        """Возвращает (company, companies) с учётом выбора суперюзера."""
        user = self.request.user
        if not user.is_superuser:
            return get_user_company(user), None

        companies = Company.objects.order_by("name")
        raw_company = (
            self.request.GET.get("company")
            or self.request.POST.get("company")
            or ""
        ).strip()
        company = None
        if raw_company:
            try:
                company = companies.filter(pk=int(raw_company)).first()
            except (TypeError, ValueError):
                company = None
        if company is None:
            company = get_user_company(user) or companies.first()
        return company, companies


def _add_no_store_headers(response):
    response["Cache-Control"] = (
        "no-store, no-cache, must-revalidate, private"
    )
    response["Pragma"] = "no-cache"
    response["Expires"] = "0"
    return response


def _tokens_page_response(
    request,
    company,
    companies,
    created_token=None,
):
    tokens = list_api_tokens(request.user, company)
    scope_labels = dict(ApiToken.Scope.choices)
    now = timezone.now()
    for token in tokens:
        token.scope_labels = [
            scope_labels.get(scope, scope) for scope in (token.scopes or [])
        ]
        token.is_expired = bool(
            token.expires_at and token.expires_at < now
        )

    response = render(
        request,
        "external_api/api_tokens.html",
        {
            "company": company,
            "companies": companies,
            "selected_company_id": company.pk,
            "tokens": tokens,
            "scope_choices": ApiToken.Scope.choices,
            "created_token": created_token,
        },
    )
    if created_token:
        _add_no_store_headers(response)
    return response


class ApiTokenListView(ApiTokenAdminMixin, View):
    """Страница управления API-токенами компании."""

    def get(self, request):
        company, companies = self.resolve_company()
        if company is None:
            return HttpResponseBadRequest("Не указана компания")

        # Убираем возможный legacy-ключ с сырым токеном из старых сессий.
        request.session.pop("api_token_raw_once", None)
        cache_key = request.session.pop(
            "api_token_raw_cache_key", None
        )
        created_token = None
        if cache_key:
            try:
                created_token = cache.get(cache_key)
                cache.delete(cache_key)
            except Exception:
                created_token = None

        return _tokens_page_response(
            request,
            company,
            companies,
            created_token=created_token,
        )


class ApiTokenCreateView(ApiTokenAdminMixin, View):
    """Создаёт токен и показывает raw-значение один раз."""

    def post(self, request):
        company, _companies = self.resolve_company()
        if company is None:
            return HttpResponseBadRequest("Не указана компания")

        try:
            expires_at = _parse_expires_at(request.POST.get("expires_at"))
            token, raw_token = create_api_token(
                request.user,
                company,
                request.POST.get("name", ""),
                request.POST.getlist("scopes"),
                expires_at=expires_at,
            )
        except DjangoValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
            return redirect(_tokens_url(request.user, company))
        except PermissionDenied:
            return HttpResponseForbidden("Нет доступа к API-токенам")

        created_token = {
            "name": token.name,
            "token": raw_token,
        }
        cache_key = f"api_token_raw_{request.user.id}_{token.id}"
        cache_ok = False
        try:
            cache.set(cache_key, created_token, timeout=60)
            cache_ok = cache.get(cache_key) == created_token
        except Exception:
            cache_ok = False

        if not cache_ok:
            # Кэш недоступен — отдаём токен сразу, без редиректа.
            return _tokens_page_response(
                request,
                company,
                _companies,
                created_token=created_token,
            )

        request.session["api_token_raw_cache_key"] = cache_key
        messages.success(request, "Токен создан. Скопируйте его сейчас.")
        return redirect(_tokens_url(request.user, company))


class ApiTokenRevokeView(ApiTokenAdminMixin, View):
    """Отзывает API-токен компании."""

    def post(self, request, token_id):
        token = get_object_or_404(ApiToken, pk=token_id)
        try:
            revoke_api_token(request.user, token)
        except DjangoValidationError:
            return HttpResponseBadRequest("Неверный токен")
        except PermissionDenied:
            return HttpResponseForbidden("Нет доступа к API-токенам")

        messages.success(request, f"Токен «{token.name}» отозван.")
        return redirect(_tokens_url(request.user, token.company))


def _parse_expires_at(raw_value):
    raw_value = (raw_value or "").strip()
    if not raw_value:
        return None

    value = parse_datetime(raw_value)
    if value is None:
        date_value = parse_date(raw_value)
        if date_value is None:
            raise DjangoValidationError(
                {"expires_at": "Неверная дата окончания действия"}
            )
        value = datetime.combine(date_value, time.min)

    if timezone.is_naive(value):
        value = timezone.make_aware(value)
    return value


def _tokens_url(user, company):
    url = reverse("external_api:api_token_list")
    if user.is_superuser:
        return f"{url}?company={company.pk}"
    return url


_NOT_TERMINAL_TASK_STATUSES = frozenset({
    DesignTask.Status.DRAFT,
    DesignTask.Status.ISSUED,
    DesignTask.Status.IN_PROGRESS,
    DesignTask.Status.ON_HOLD,
    DesignTask.Status.COMPLETED,
    DesignTask.Status.REVIEW,
    DesignTask.Status.RETURNED,
})


class ApiTaskListView(APIView):
    """GET /api/v1/projects/<code>/tasks/ — полный список заданий."""

    authentication_classes = [ApiTokenAuthentication]
    permission_classes = [IsAuthenticated, HasScope]
    throttle_classes = [UserRateThrottle]
    required_scope = ApiToken.Scope.TASKS_READ

    def get(self, request, code):
        project = _api_project(request, code)
        tasks = list_tasks(project, request.user, 'all')
        today = timezone.localdate()
        by_status = {}
        for t in tasks:
            by_status[t.status] = by_status.get(t.status, 0) + 1
        summary = task_summary_for_gip(project)
        return Response({
            'project': {'code': project.code, 'name': project.name},
            'generated_at': timezone.now().isoformat(),
            'count': len(tasks),
            'summary': {
                'total': summary['total'],
                'overdue': summary['overdue'],
                'on_hold': summary['on_hold'],
                'awaiting_review': summary['awaiting_review'],
                'by_status': by_status,
            },
            'tasks': ApiTaskReadSerializer(tasks, many=True).data,
        })


class ApiRfiListView(APIView):
    """GET /api/v1/projects/<code>/rfis/ — список RFI."""

    authentication_classes = [ApiTokenAuthentication]
    permission_classes = [IsAuthenticated, HasScope]
    throttle_classes = [UserRateThrottle]
    required_scope = ApiToken.Scope.TASKS_READ

    def get(self, request, code):
        project = _api_project(request, code)
        raw_status = request.GET.get('status', '')
        status_filter = (
            [s.strip() for s in raw_status.split(',') if s.strip()]
            if raw_status else None
        )
        attention_only = request.GET.get('attention') == '1'

        rfis = list_rfis(project, request.user, status_filter)
        if attention_only:
            rfis = rfis.filter(status__in=('sent', 'escalated'))
        rfis = list(rfis)

        summary = rfi_summary_for_gip(project)
        return Response({
            'project': {'code': project.code, 'name': project.name},
            'generated_at': timezone.now().isoformat(),
            'count': len(rfis),
            'summary': summary,
            'rfis': ApiRfiReadSerializer(rfis, many=True).data,
        })


class ProjectSectionsView(APIView):
    """GET /api/v1/projects/<code>/sections/ — К0-a, состав разделов проекта.

    Схема ``k0-sections-v1`` (docs/SPINE_CONTRACTS_K1_K5.md §3.1–3.2).
    Выдача полная, без пагинации: один снимок = один словарь разделов.
    """

    authentication_classes = [ApiTokenAuthentication]
    permission_classes = [IsAuthenticated, HasScope]
    throttle_classes = [UserRateThrottle]
    required_scope = ApiToken.Scope.PROJECTS_READ

    def get(self, request, code):
        project = _api_project(request, code)
        try:
            snapshot = build_sections_snapshot(project)
        except SectionSnapshotOverflow:
            raise SnapshotLimitExceeded()
        return Response(snapshot)


class SectionPresetView(APIView):
    """GET /api/v1/section-presets/<stage>/<object_type>/ — К0-b, пресет-образец.

    Схема ``k0-preset-v1`` (§3.3). Пресет адресуется парой, а не стадией:
    состав зависит от типа объекта.
    """

    authentication_classes = [ApiTokenAuthentication]
    permission_classes = [IsAuthenticated, HasScope]
    throttle_classes = [UserRateThrottle]
    required_scope = ApiToken.Scope.PROJECTS_READ

    def get(self, request, stage, object_type):
        try:
            snapshot = build_preset_snapshot(stage, object_type)
        except PresetNotFound:
            raise NotFound(
                "Пресет для такой пары «стадия + тип объекта» не задан",
            )
        return Response(snapshot)


class ProjectAssignmentSyncView(APIView):
    """POST /api/v1/projects/<code>/assignments/sync/ — задание сверху (§3.7).

    Схема ``k6-assignment-v1``, scope ``project:assign``. Задание — единственный
    вход, в котором ГИП меняет правду СОД, поэтому ответы у него свои (§2.3):
    ``404`` — чужой/несуществующий проект (изоляция по компании токена),
    ``422`` ``payload_rejected`` — тело не проходит схему, ``422`` с
    ``details.reason="reason_required"`` — нет обоснования, ``422`` — заголовок
    ``Idempotency-Key`` длиннее 100 символов (§2), ``409``
    ``state_conflict`` с ``details.reason="value_already_set"`` — в СОД уже
    задано другое значение, ``409`` ``idempotency_conflict`` — тот же
    ``external_id`` с другим фактом, ``200 {status:"duplicate"}`` — повтор без
    записи. **Ноль записи на любом отказе.**

    Бизнес-логика и запись — ``services.apply_assignment``; вьюха только
    вызывает сервис и переводит доменные исключения в единый конверт (§2.2).
    """

    authentication_classes = [ApiTokenAuthentication]
    permission_classes = [IsAuthenticated, HasScope]
    throttle_classes = [UserRateThrottle]
    required_scope = ApiToken.Scope.PROJECT_ASSIGN

    def post(self, request, code):
        project = _api_project(request, code)
        serializer = AssignmentSyncSerializer(
            data=request.data,
            context={'project_code': code},
        )
        if not serializer.is_valid():
            return _assignment_schema_error(serializer)

        # Заголовок проверяется до сервиса: конверт §2.2 не должен зависеть от
        # того, какой предел длины выберет реестр (MAJOR-3).
        key_error = _idempotency_key_error(request)
        if key_error is not None:
            return key_error

        data = serializer.validated_data
        try:
            outcome = apply_assignment(
                project=project,
                external_id=data['external_id'],
                kind=data['kind'],
                value=data['value'],
                name=data.get('name', ''),
                reason=data.get('reason', ''),
                initiator_label=data['initiator_label'],
                assigned_at=data['assigned_at'],
                payload_version=data['payload_version'],
                # ``Idempotency-Key`` (§2, §7.3): отсутствие заголовка не
                # отвергается (совместимость 4A–4D) — хранится пустая строка.
                call_key=request.headers.get('Idempotency-Key', ''),
            )
        except AssignmentReasonRequired as exc:
            return error_response(
                'payload_rejected',
                str(exc),
                status=422,
                details={'reason': REASON_REQUIRED},
            )
        except AssignmentRejected as exc:
            return error_response('payload_rejected', str(exc), status=422)
        except AssignmentValueAlreadySet as exc:
            return error_response(
                'state_conflict',
                str(exc),
                status=409,
                details={
                    'reason': VALUE_ALREADY_SET,
                    'kind': data['kind'],
                    'requested_value': data['value'],
                    'current_value': exc.current_value,
                },
            )
        except ExternalIdConflict as exc:
            return error_response(
                'idempotency_conflict',
                str(exc),
                status=409,
                details={'external_id': data['external_id']},
            )
        except ExternalIdRegistryError as exc:
            # ``ExternalIdFactInvalid`` / ``ExternalIdObjectMismatch`` /
            # ``ExternalIdVersionRollback`` текущим порядком шагов
            # недостижимы: соответствие ``external_id`` → объект проверяется
            # чтением реестра до регистрации. Но конверт §2.3 не должен
            # зависеть от порядка шагов сервиса — иначе любая будущая правка
            # превращает отказ в ``500`` (MINOR-5 аудита С14).
            return error_response('payload_rejected', str(exc), status=422)

        return Response(
            {
                'status': outcome.status,
                'accepted': outcome.accepted,
                'applied_value': outcome.applied_value,
                'payload_version': outcome.payload_version,
            },
            status=200,
        )


class ProjectPresentationsView(APIView):
    """GET /api/v1/projects/<code>/presentations/ — К5: источника данных нет.

    П3 контракта (§2.3, С10 :798): ``501`` ``not_implemented`` до Ф0.3; пустой
    ``200`` запрещён. Действующие лица и предмет К5 — §1.1: источник истины
    «исходы предъявлений, презентации, замечания» — модели ``PresentationRecord``
    и ``Issue``.

    **Почему ``501`` держится (разведка 27.12.2026, ветка ``feat/k5-presentations``
    от ``main`` ``0c352cb``).** Ни один из двух объявленных источников снимка не
    пригоден, и это проверено, а не предположено:

    * ``PresentationRecord`` (и ``PresentationOutcome``) в СОД **не существует** —
      ни модели, ни таблицы; по плану они в пакете Ф0.3 (``MASTER_SPEC_4.0.md``
      §7), веха Ф3.3 — 20.05–02.06.2027. Блок «Протоколы» карточки цикла —
      заглушка (``waves/adapters/views.py``);
    * ``Issue`` привязано к ``Document``/``DocumentVersion`` и не имеет ни FK,
      ни M2M на ``Wave``/``Increment``/``SpineReleaseStage``: «замечания
      предъявления» к этапу не относятся, а выводить их из состава документов
      комплекта — догадка, а не факт;
    * статусы ``Increment.Status.PRESENTED``/``ACCEPTED``/… заведены перечнем,
      но писателя у них нет (сервисы ``ready → presented`` и исходов — Ф0.3), а
      прямая смена статуса запрещена ``Increment.save()``;
    * на dev-базе ``sod`` (27.12.2026): 2 комплекта (``draft``, ``ready``),
      1 запись журнала статусов (``→ ready``), 6 замечаний вне привязки к
      этапу — фактов предъявлений нет ни одного.

    Отсюда §2.3: «источника нет» — это ``501``, а не ``200`` с пустым
    ``presentations`` (второй приёмник прочитал бы как «предъявлений не было»).
    Порядок проверок тот же, что у К4 (:class:`external_api.views_k4.ProjectSpeedView`):
    проект из токена (чужой → ``404``), затем явный ``501``; обязательный
    ``release_stage_external_id`` (:518) на заглушке не читается — §798 требует
    ``501`` на **весь** роут, иначе приёмник получал бы ``400``/``404`` там, где
    контракт обещает «ещё не реализовано». Сторож блокеров и контрактные тесты —
    ``external_api/tests/test_k5_presentations_blocked.py``; открытые вопросы к
    ревизии 2.7 — записка ``_analysis/sod_k5_presentations.md``.
    """

    authentication_classes = [ApiTokenAuthentication]
    permission_classes = [IsAuthenticated, HasScope]
    throttle_classes = [UserRateThrottle]
    required_scope = ApiToken.Scope.TASKS_READ

    def get(self, request, code):
        _api_project(request, code)
        raise NotSupportedError()

