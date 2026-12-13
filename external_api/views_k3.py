"""Маршрут К3 «комплекты и покрытие» — ``GET /api/v1/projects/{code}/increments/``.

Вынесен из ``external_api.views`` правилом репозитория «файл ≤ 800 строк»:
``views.py`` уже у предела, а К3 — самостоятельный контракт со своим конвертом
(``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5, §4). Вьюха тонкая: читает этап,
проверяет обязательный параметр и отдаёт снимок доменного сервиса
(``waves.domain.k3_sets.build_increments_snapshot``) — бизнес-логики здесь нет.

Способ аутентификации, scope и изоляции — тот же, что у остальных pull-маршрутов
(:class:`external_api.views.ApiTaskListView`,
:class:`external_api.views_k4.ProjectSpeedView`): ``ApiTokenAuthentication`` +
``IsAuthenticated`` + ``HasScope``, компания берётся из токена, чужой проект
неотличим от несуществующего (``404``).
"""

from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from external_api.authentication import ApiTokenAuthentication
from external_api.exceptions import error_response
from external_api.models import ApiToken
from external_api.permissions import HasScope
from external_api.stage_param import (
    STAGE_EXTERNAL_ID_MAX_LENGTH,
    STAGE_EXTERNAL_ID_PARAM,
    read_stage_external_id,
    stage_or_404,
)
from external_api.views import _api_project
from waves.domain.increment_id_gaps import MISSING_EXTERNAL_ID_REASON
from waves.domain.k3_sets import (
    IncrementExternalIdMissing,
    build_increments_snapshot,
)

# §4: обязательный параметр этапа и предел его длины (§7.1, ≤100) живут в
# `external_api.stage_param` — одни для К3 и К4. Имена реэкспортируются, чтобы
# прежние импорты `from external_api.views_k3 import STAGE_EXTERNAL_ID_PARAM`
# не сломались и не завели вторую константу с тем же смыслом.
__all__ = [
    'STAGE_EXTERNAL_ID_MAX_LENGTH',
    'STAGE_EXTERNAL_ID_PARAM',
    'ProjectIncrementsView',
]


class ProjectIncrementsView(APIView):
    """GET /api/v1/projects/<code>/increments/ — К3, схема ``k3-sets-v1``.

    Ответы (§2.3, §4, §5.1):

    * ``400 validation_error`` — обязательный query-параметр
      ``release_stage_external_id`` не передан (пустой) или не проходит схему;
    * ``404 not_found`` — проекта нет либо он чужой компании токена; этапа с
      таким ``external_id`` в проекте нет (§5.1: «неизвестный этап в К3 →
      ``404``» — этап не «ещё не реализовано», его просто нет);
    * ``200`` — снимок; честно пустая выборка (у этапа пока нет комплектов) —
      это ``200`` с ``increments: []``, а не ``501`` (§2.3, правило различения);
    * ``409 state_conflict`` — в этапе есть комплект без ``external_id``, и
      честный снимок собрать нельзя (дополнение 2.6, `К3-6`, §2.3/§4):
      ``details.reason="increment_external_id_missing"``, ``details.count``,
      ``details.increments[]`` — перечень комплектов. Отдавать ``null`` в строке
      или молча выкидывать строку запрещено контрактом: первое приёмник
      отклоняет целиком, второе — ложь о покрытии.
    """

    authentication_classes = [ApiTokenAuthentication]
    permission_classes = [IsAuthenticated, HasScope]
    throttle_classes = [UserRateThrottle]
    # §2.1: ответ «что готово к этапу» уходит по К3 под `tasks:read`;
    # отдельного read-scope на этап не заводится.
    required_scope = ApiToken.Scope.TASKS_READ

    def get(self, request, code):
        project = _api_project(request, code)
        # Обязательный параметр и поиск этапа — общие с К4
        # (`external_api.stage_param`): одни пределы, один текст отказа, один
        # `404` (§4, §5.1). Второй копии этих правил нет.
        raw, error = read_stage_external_id(request)
        if error is not None:
            return error
        stage = stage_or_404(project, raw)
        try:
            snapshot = build_increments_snapshot(project, stage)
        except IncrementExternalIdMissing as exc:
            return error_response(
                'state_conflict',
                'снимок К3 не отдан: у {} комплектов этапа нет external_id '
                '(§4, К3-6) — перечень в details.increments; исправьте данные '
                'и повторите запрос'.format(len(exc.increments)),
                status=409,
                details={
                    'reason': MISSING_EXTERNAL_ID_REASON,
                    'count': len(exc.increments),
                    'increments': exc.increments,
                },
            )
        return Response(snapshot)
