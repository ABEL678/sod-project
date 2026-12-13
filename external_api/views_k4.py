"""Маршрут К4 «скорость и прогноз» — ``GET /api/v1/projects/{code}/speed/``.

**Маршрут отдаёт ``501 not_implemented``** (``docs/SPINE_CONTRACTS_K1_K5.md``
§2.3, С10 :798, §5.6 :656, критерий готовности :887) — как единственное
поведение, которое не ломает приёмник ГИП. Порядок проверок тот же, что у К5
(:class:`external_api.views.ProjectPresentationsView`): проект из токена
(чужой → ``404``), затем явный ``501``. Обязательный
``release_stage_external_id`` (:518) на заглушке не читается: §798 требует
явный ``501`` **на весь роут**, а не отказ «по параметру» — иначе приёмник
получал бы ``400``/``404`` там, где контракт обещает «ещё не реализовано».

**Почему ``200`` с частичным снимком здесь запрещён.** Приёмник ГИП уже
вызывает этот маршрут (``PULL_PATHS[K4]``, ``pull_k4``) и разбирает
``k4-speed-v1`` своим ``parse_k4``. Частичный конверт он примет как успех:
отсутствующее ``burnup``/``increments`` даст ``[]``, ``norm_hours_*`` —
``None``, вызов вернёт ``status=ok``, а блок ``not_implemented[]`` в
``gip-assistant/backend/src`` не читает ни одна строка — панель этапа молча
пустая. Это ровно то, от чего защищают :287 («иначе панель ГИПа молча пустая
и „не реализовано“ неотличимо от „всё хорошо“») и П3. Плюс одно имя схемы
``k4-speed-v1`` начинало бы означать два разных набора полей, что запрещено
правилом «ломать можно только через ``-v2``» (:530).

**Что осталось готовым, но не подключённым.** Расчёт человеко-часов,
счётчиков и признаков приближения — ``waves/domain/k4_speed.py``
(:func:`waves.domain.k4_speed.build_speed_snapshot`) и
:func:`storage.domain.services.cycle_speed.cycle_speed`. Он покрыт тестами
напрямую (``external_api/tests/test_k4_speed_api.py``, классы
``K4Snapshot*``) и включается в маршрут после ревизии контракта 2.7
(полевая схема К4 + правило перехода ``501`` ↔ частичный ``200``) и
синхронного шага приёмника (``parse_k4`` учится читать ``summary`` /
``cycles`` / ``not_implemented``). До этого поведение маршрута — ``501``.
"""

from rest_framework.permissions import IsAuthenticated
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from external_api.authentication import ApiTokenAuthentication
from external_api.exceptions import NotSupportedError
from external_api.models import ApiToken
from external_api.permissions import HasScope
from external_api.views import _api_project


class ProjectSpeedView(APIView):
    """GET /api/v1/projects/<code>/speed/ — К4: источника данных нет.

    П3 контракта и С10 (:798): явный ``501 not_implemented`` после проверки
    проекта (чужой → ``404``); пустой и частичный ``200`` запрещены. Снятие
    ``501`` — отдельный этап Э7 (:871) после ревизии 2.7 и шага приёмника.
    """

    authentication_classes = [ApiTokenAuthentication]
    permission_classes = [IsAuthenticated, HasScope]
    throttle_classes = [UserRateThrottle]
    # §2.1: скорость читается тем же read-scope, что и «что готово к этапу».
    required_scope = ApiToken.Scope.TASKS_READ

    def get(self, request, code):
        _api_project(request, code)
        raise NotSupportedError()


__all__ = ['ProjectSpeedView']
