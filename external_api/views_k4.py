"""Маршрут К4 «скорость и прогноз» — ``GET /api/v1/projects/{code}/speed/``.

**Маршрут отдаёт частичный ``200``** по схеме ``k4-speed-v1`` — с ревизии 2.7
контракта (``docs/SPINE_CONTRACTS_K1_K5.md`` §4.1, §4.3; решение владельца
«включить оба сразу»). Прежнее требование С10 («``501`` на весь роут») для К4
снято: источник существует частично (Ф2.1), и честный ответ — данные **плюс**
обязательный ``not_implemented[]`` под отсутствующие величины (burn-up,
прогноз, отклонение от плана, принятость по заданию — остаток Ф2.2).

Ответы (``§4``, §4.3 п. 7, §5.1):

* ``400 validation_error`` — обязательный query-параметр
  ``release_stage_external_id`` не передан (пустой) или не проходит схему;
* ``404 not_found`` — проекта нет либо он чужой компании токена; этапа с таким
  ``external_id`` в проекте нет (§5.1: «неизвестный этап — не „ещё не
  реализовано“, его просто нет»);
* ``200`` — снимок; честно пустой этап (у этапа ещё нет циклов) — это ``200``
  с ``cycles: []`` и нулевыми счётчиками, а не ``501`` и не пустой успех
  (§2.3, §4.5): ноль циклов у этапа — факт, и знаменатели рядом.

Вьюха тонкая: разбор параметра и поиск этапа — общий с К3 модуль
``external_api.stage_param`` (одни пределы, один текст отказа, один ``404``),
расчёт — доменный сервис :func:`waves.domain.k4_speed.build_speed_snapshot`.
Бизнес-логики здесь нет, второй копии правил тоже.
"""

from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from external_api.authentication import ApiTokenAuthentication
from external_api.models import ApiToken
from external_api.permissions import HasScope
from external_api.stage_param import read_stage_external_id, stage_or_404
from external_api.views import _api_project
from waves.domain.k4_speed import build_speed_snapshot


class ProjectSpeedView(APIView):
    """GET /api/v1/projects/<code>/speed/ — К4, схема ``k4-speed-v1``.

    Порядок проверок — §4.3 п. 7: проект из токена (чужой → ``404``) →
    обязательный параметр (``400``) → этап проекта (``404``) → снимок (``200``).
    """

    authentication_classes = [ApiTokenAuthentication]
    permission_classes = [IsAuthenticated, HasScope]
    throttle_classes = [UserRateThrottle]
    # §2.1: скорость читается тем же read-scope, что и «что готово к этапу».
    required_scope = ApiToken.Scope.TASKS_READ

    def get(self, request, code):
        project = _api_project(request, code)
        raw, error = read_stage_external_id(request)
        if error is not None:
            return error
        stage = stage_or_404(project, raw)
        return Response(build_speed_snapshot(project, stage))


__all__ = ['ProjectSpeedView']
