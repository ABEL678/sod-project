"""Маршрут К4 «скорость и прогноз» — ``GET /api/v1/projects/{code}/speed/``.

Вынесен из ``external_api.views`` по образцу К3
(:mod:`external_api.views_k3`) и по правилу репозитория «файл ≤ 800 строк»:
``views.py`` уже у предела, а К4 — самостоятельный контракт со своим конвертом
(``docs/SPINE_CONTRACTS_K1_K5.md`` §4, схема ``k4-speed-v1``). Вьюха тонкая:
читает этап, проверяет обязательный параметр и отдаёт снимок доменного
сервиса (:func:`waves.domain.k4_speed.build_speed_snapshot`) — бизнес-логики
здесь нет.

Способ аутентификации, scope и изоляции — тот же, что у К3:
``ApiTokenAuthentication`` + ``IsAuthenticated`` + ``HasScope``, компания
берётся из токена, чужой проект неотличим от несуществующего (``404``).
Обязательный query-параметр и поиск этапа — общие с К3
(:mod:`external_api.stage_param`), а не вторая их копия.

**Почему больше не ``501``.** §2.3 определяет ``501 not_implemented`` как
«контракт объявлен, **источника данных в СОД нет**». После Ф2.1 шаг 2 источник
есть (оценки в нормо-часах + статусы комплектов), поэтому ``501`` стал бы
ложным утверждением. Полного предмета К4 (burn-up, прогноз, отклонение от
плана) по-прежнему нет — это Ф2.2, и ``200`` с выдуманными полями запрещён так
же, как пустой ``200``. Ответ — ``200`` с реальными данными этапа и
обязательным блоком ``not_implemented[]``: «объявлено, но не отдаётся» видно
машине и человеку и не выглядит фактом.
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

    Ответы (§2.3, §4, §5.1):

    * ``400 validation_error`` — обязательный query-параметр
      ``release_stage_external_id`` не передан (пустой) или не проходит схему;
    * ``404 not_found`` — проекта нет либо он чужой компании токена; этапа с
      таким ``external_id`` в проекте нет (§5.1: «неизвестный этап → ``404``»
      — этап не «ещё не реализовано», его просто нет);
    * ``200`` — снимок этапа: человеко-часы, счётчики циклов/комплектов/
      заданий, признак приближения и блок ``not_implemented[]``. Честно пустой
      этап (циклов нет) — ``200`` с ``cycles: []`` и нулевыми счётчиками: это
      факт, а не отсутствие контракта (§2.3, правило различения).

    ``501`` этим маршрутом больше не отдаётся: источника данных в СОД больше
    нет оснований считать отсутствующим, а остаток предмета К4 назван полем
    ``not_implemented[]``.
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
