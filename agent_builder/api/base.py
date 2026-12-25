"""Базовые классы внутреннего API agent_builder (волна 6, шаги 6.1–6.2).

* ``@login_required`` на ``dispatch``: аноним → 302 на вход, данные не отдаются;
* ``SessionAuthentication`` + CSRF (DRF проверяет CSRF у небезопасных методов);
* права: компания — ТОЛЬКО ``request.user.userprofile.company`` (``company_id``
  из тела/query не читается вовсе); чтение — роли своей компании
  (``READ_ROLES``), запись графов/версий/импорта, создание/отмена/resume
  запусков — только ``admin`` и ``gip`` (``WRITE_ROLES``); ``contractor``,
  ``customer``, ``group_leader`` и прочие роли, а также пользователь без
  профиля или без компании (включая суперпользователя) → 403;
* бизнес-логики нет: только разбор входа, права и вызов сервисов.
"""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.utils.decorators import method_decorator
from rest_framework.authentication import SessionAuthentication
from rest_framework.parsers import JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from .errors import APIRequestError, agent_builder_api_exception_handler

__all__ = [
    'READ_ROLES',
    'WRITE_ROLES',
    'AgentBuilderAPIView',
    'resolve_access',
    'request_data',
    'validated',
    'serializer_issues',
]

#: Роли своей компании с правом чтения графов, запусков, событий и трасс.
READ_ROLES = frozenset({
    'admin', 'gip', 'developer', 'viewer', 'manager', 'normocontrol', 'checker',
})
#: Роли с правом записи графов/версий/импорта и запуска/отмены/resume.
WRITE_ROLES = frozenset({'admin', 'gip'})


@method_decorator(login_required, name='dispatch')
class AgentBuilderAPIView(APIView):
    """База эндпоинтов ``/agent-builder/api/``: сессия+CSRF, JSON, конверт ошибок."""

    authentication_classes = [SessionAuthentication]
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]
    throttle_classes = []

    def get_exception_handler(self):
        return agent_builder_api_exception_handler


def resolve_access(request, *, write=False):
    """Вернуть ``(company, role)`` из профиля пользователя или отказ 403.

    Единственный источник компании — ``request.user.userprofile.company``;
    параметры запроса (``company_id``/``company``) не рассматриваются.
    Суперпользователь исключения не имеет: без профиля/компании — отказ.
    """
    user = getattr(request, 'user', None)
    profile = getattr(user, 'userprofile', None)
    company = getattr(profile, 'company', None)
    role = str(getattr(profile, 'role', '') or '')
    if profile is None or company is None:
        raise APIRequestError(
            'Профиль пользователя с компанией не найден.',
            code='permission_denied', status=403,
        )
    if role not in READ_ROLES:
        raise APIRequestError(
            'Роль не имеет доступа к конструктору агентов.',
            code='permission_denied', status=403,
        )
    if write and role not in WRITE_ROLES:
        raise APIRequestError(
            'Недостаточно прав: требуется роль admin или gip.',
            code='permission_denied', status=403,
        )
    return company, role


def request_data(request):
    """Тело запроса как dict (иначе 400 ``invalid_request``)."""
    data = request.data
    if not isinstance(data, dict):
        raise APIRequestError(
            'Тело запроса должно быть JSON-объектом.', code='invalid_request',
            status=400,
        )
    return data


def serializer_issues(errors, prefix=''):
    """Ошибки сериализатора → список замечаний доменного формата."""
    issues = []
    if isinstance(errors, dict):
        for key, value in errors.items():
            if key == 'non_field_errors':
                path = prefix
            elif prefix:
                path = f'{prefix}.{key}'
            else:
                path = str(key)
            issues.extend(serializer_issues(value, path))
    elif isinstance(errors, (list, tuple)):
        for item in errors:
            if isinstance(item, (dict, list, tuple)):
                issues.extend(serializer_issues(item, prefix))
            else:
                issues.append({
                    'severity': 'error', 'code': 'invalid_field',
                    'message': str(item), 'node_id': None, 'path': prefix,
                })
    elif errors:
        issues.append({
            'severity': 'error', 'code': 'invalid_field',
            'message': str(errors), 'node_id': None, 'path': prefix,
        })
    return issues


def validated(serializer):
    """Провалидировать сериализатор; ошибки → 400 ``invalid_request`` с issues."""
    if not serializer.is_valid():
        raise APIRequestError(
            'Некорректные параметры запроса.', code='invalid_request', status=400,
            issues=serializer_issues(serializer.errors),
        )
    return serializer.validated_data
