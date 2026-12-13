"""Маршрут К5 «исходы предъявлений» — ``GET /api/v1/projects/{code}/presentations/``.

**Маршрут отдаёт частичный ``200``** по схеме ``k5-presentations-v1`` — с
ревизии 2.7 контракта (``docs/SPINE_CONTRACTS_K1_K5.md`` §4.2, §4.3, §4.4;
решение владельца «включить оба сразу»). Прежнее требование С10 («``501`` на
весь роут») для К5 снято: пакет Ф0.3 дал модели источника
(``PresentationRecord``/``PresentationOutcome``) и связь ``Issue.presentation``,
поэтому снимок наполняется фактом.

Ответы (§4, §4.3 п. 7, §5.1):

* ``400 validation_error`` — обязательный query-параметр
  ``release_stage_external_id`` не передан (пустой) или не проходит схему;
* ``404 not_found`` — проекта нет либо он чужой компании токена; этапа с таким
  ``external_id`` в проекте нет (§5.1);
* ``200`` — снимок; честно пустой этап (протоколов ещё нет) — ``200`` с
  ``presentations: []`` и нулевыми счётчиками (§4.5), а не ``501``;
* ``409 state_conflict`` — у комплекта строки нет ``external_id`` ни в реестре,
  ни в поле, а §4.2 объявляет это поле **непустым**: ``null`` приёмник
  отклоняет снимком целиком, молчаливое выбрасывание строки — ложь о покрытии.
  Ответ тот же по форме, что у К3 (дополнение 2.6, `К3-6`):
  ``details.reason="increment_external_id_missing"``, ``details.count``,
  ``details.increments[]``.

Вьюха тонкая: разбор параметра и поиск этапа — общий с К3/К4 модуль
``external_api.stage_param``; расчёт — доменный сервис
:func:`waves.domain.k5_presentations.build_presentations_snapshot`. Бизнес-
логики здесь нет, второй копии правил тоже.

Вынесено из ``external_api.views`` правилом репозитория «файл ≤ 800 строк» и
потому, что это отдельный контракт со своим конвертом (как ``views_k3`` и
``views_k4``).
"""

from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from external_api.authentication import ApiTokenAuthentication
from external_api.exceptions import error_response
from external_api.models import ApiToken
from external_api.permissions import HasScope
from external_api.stage_param import read_stage_external_id, stage_or_404
from external_api.views import _api_project
from waves.domain.increment_id_gaps import (
    MISSING_EXTERNAL_ID_REASON,
    IncrementExternalIdMissing,
)
from waves.domain.k5_presentations import build_presentations_snapshot


class ProjectPresentationsView(APIView):
    """GET /api/v1/projects/<code>/presentations/ — К5, схема ``k5-presentations-v1``.

    Порядок проверок — §4.3 п. 7: проект из токена (чужой → ``404``) →
    обязательный параметр (``400``) → этап проекта (``404``) → снимок (``200``).
    """

    authentication_classes = [ApiTokenAuthentication]
    permission_classes = [IsAuthenticated, HasScope]
    throttle_classes = [UserRateThrottle]
    # §2.1: исходы предъявлений читаются тем же read-scope, что и К3/К4.
    required_scope = ApiToken.Scope.TASKS_READ

    def get(self, request, code):
        project = _api_project(request, code)
        raw, error = read_stage_external_id(request)
        if error is not None:
            return error
        stage = stage_or_404(project, raw)
        try:
            snapshot = build_presentations_snapshot(project, stage)
        except IncrementExternalIdMissing as exc:
            return error_response(
                'state_conflict',
                'снимок К5 не отдан: у {} комплектов этапа нет external_id '
                '(§4.2, К3-6) — перечень в details.increments; исправьте '
                'данные и повторите запрос'.format(len(exc.increments)),
                status=409,
                details={
                    'reason': MISSING_EXTERNAL_ID_REASON,
                    'count': len(exc.increments),
                    'increments': exc.increments,
                },
            )
        return Response(snapshot)


__all__ = ['ProjectPresentationsView']
