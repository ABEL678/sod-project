"""Приём состава работ — К1 вниз контракта спайна (§1.1, §13).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.6: §1.1 (состав
работ и оценки нормо-часов — правда ГИП, ``BacklogItem``, приёмник СОД, ключ
обмена ``external_id`` ГИП, границы «по проекту»), §3.5 и §13 (строка «К1
вниз»: приём поэлементный, ``section_code`` валидируется по актуальному составу
К0-a, реестр заполняется; ошибка по коду — отклонение **одного** элемента, а не
``422`` на пакет), §7.1–7.3 (версия факта, реестр, повтор), §2.2/§2.3 (единый
конверт и коды), §9 (строка Э5 «К1 вниз»).

Вьюха вынесена отдельным модулем, а не добавлена в ``external_api/views.py``:
правило репозитория «файл ≤ 800 строк» (AGENTS.md), а ``views.py`` уже за этим
пределом. Деления логики здесь нет — это тот же слой API: маршрут только
вызывает доменный сервис и переводит доменные исключения в единый конверт
ошибок (§2.2). Вся бизнес-логика приёма — ``storage.domain.services.
spine_backlog`` (``apply_backlog``).
"""

from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from external_api.authentication import ApiTokenAuthentication
from external_api.exceptions import (
    error_response,
    flatten_serializer_errors,
)
from external_api.models import ApiToken
from external_api.permissions import HasScope
from external_api.serializers import BacklogSyncSerializer
from external_api.views import (
    _api_project,
    _has_error_code,
    _idempotency_key_error,
)
from storage.domain.services import (
    REASON_EMPTY_ITEMS,
    BacklogEmptyItems,
    BacklogRejected,
    apply_backlog,
)


def _backlog_schema_error(serializer):
    """``422`` на конверт, не прошедший схему К1 (§2.3, П3).

    Код только из перечня §2.3: ``payload_rejected``. ``details.reason``
    ставится лишь для пустого ``items`` (``empty_items``): это не ошибка формы,
    а запрещённый П3 «пустой успешный ответ», и ГИП показывает его человеку как
    «отправлять нечего», а не как испорченный конверт.
    """
    details = None
    if _has_error_code(serializer.errors, REASON_EMPTY_ITEMS):
        details = {'reason': REASON_EMPTY_ITEMS}
    return error_response(
        'payload_rejected',
        flatten_serializer_errors(serializer.errors),
        status=422,
        details=details,
        errors=serializer.errors,
    )


class ProjectBacklogSyncView(APIView):
    """POST /api/v1/projects/<code>/backlog/sync/ — К1 вниз: приём состава работ.

    Схема ``k1-backlog-v1``, scope ``backlog:sync`` (§2.1, В12). Состав работ и
    оценки нормо-часов — правда ГИП (§1.1), поэтому СОД его принимает и хранит,
    не переопределяя. Ответы:

    * ``404 not_found`` — чужой/несуществующий проект (изоляция по компании);
    * ``403 forbidden`` — у токена нет ``backlog:sync``;
    * ``422 payload_rejected`` — конверт не проходит схему (§2.3): чужая схема
      ``payload_version``, расхождение ``project_code`` с путём или пустой
      ``items`` (``details.reason="empty_items"``, П3);
    * ``200 {status:"ok"|"duplicate"|"partial", accepted, duplicates,
      rejected[], payload_version, details}`` — §13.

    Элемент состава — единица отклонения (§3.5): нет ``formulation``/
    ``external_id``, плохая оценка, приоритет вне 1–5, неизвестный
    ``section_code`` (``details.reason="unknown_section_code"``), конфликт версии
    или личности ``external_id`` в реестре (``idempotency_conflict`` /
    ``version_rollback`` / ``object_mismatch``) — элемент уходит в
    ``rejected[]``, остальные принимаются (``partial``). Архивный раздел — не
    отказ: ``200`` и ``details.warnings=["archived_section_code"]`` (§3.5).

    Бизнес-логика и запись — ``services.apply_backlog``; вьюха только вызывает
    сервис и переводит доменные исключения в единый конверт (§2.2).
    """

    authentication_classes = [ApiTokenAuthentication]
    permission_classes = [IsAuthenticated, HasScope]
    throttle_classes = [UserRateThrottle]
    required_scope = ApiToken.Scope.BACKLOG_SYNC

    def post(self, request, code):
        project = _api_project(request, code)
        serializer = BacklogSyncSerializer(
            data=request.data,
            context={'project_code': code},
        )
        if not serializer.is_valid():
            return _backlog_schema_error(serializer)

        # Заголовок проверяется до сервиса: конверт §2.2 не должен зависеть от
        # того, какой предел длины выберет реестр.
        key_error = _idempotency_key_error(request)
        if key_error is not None:
            return key_error

        data = dict(serializer.validated_data)
        data.pop('project_code', None)
        try:
            outcome = apply_backlog(
                project=project,
                payload_version=data['payload_version'],
                release_stage_external_id=data.get(
                    'release_stage_external_id', '',
                ),
                items=data['items'],
                # ``Idempotency-Key`` (§2, §7.3): отсутствие заголовка не
                # отвергается — хранится пустая строка.
                call_key=request.headers.get('Idempotency-Key', ''),
            )
        except BacklogEmptyItems as exc:
            return error_response(
                'payload_rejected',
                str(exc),
                status=422,
                details={'reason': REASON_EMPTY_ITEMS},
            )
        except BacklogRejected as exc:
            # Отказ конверта: ноль записи (сервис до записи не дошёл).
            return error_response('payload_rejected', str(exc), status=422)

        return Response(outcome.as_payload(), status=200)
