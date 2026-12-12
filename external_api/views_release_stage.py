"""Приём этапа выпуска — К2 контракта спайна (пакет С4, §5).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5: §5.1–5.5 (кто
создаёт этап, схема, шаги приёма, жизненный цикл, ответ на повтор), §5.2.1
(валидация ``section_scope``, С12), §2.2/§2.3 (единый конверт и коды), §7.1–7.3
(версия факта, реестр, поведение при повторе), §9 строки С4/С12.

Вьюха вынесена отдельным модулем, а не добавлена в ``external_api/views.py``:
правило репозитория «файл ≤ 800 строк» (AGENTS.md), а ``views.py`` уже за этим
пределом. Деления логики здесь нет — это тот же слой API: маршрут только
вызывает доменный сервис и переводит доменные исключения в единый конверт
ошибок (§2.2). Вся бизнес-логика приёма — ``storage.domain.services.
spine_release_stages``, валидация области (С12) — ``spine_stage_scope``.
"""

from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from external_api.authentication import ApiTokenAuthentication
from external_api.exceptions import (
    error_payload,
    error_response,
    flatten_serializer_errors,
)
from external_api.models import ApiToken
from external_api.permissions import HasScope
from external_api.serializers import ReleaseStageSyncSerializer
from external_api.views import (
    _api_project,
    _has_error_code,
    _idempotency_key_error,
)
from storage.domain.services import (
    REASON_EMPTY_SECTION_SCOPE,
    REASON_UNKNOWN_STAGE,
    ExternalIdConflict,
    ExternalIdObjectMismatch,
    ExternalIdRegistryError,
    ExternalIdVersionRollback,
    ReleaseStageEmptyScope,
    ReleaseStageRejected,
    ReleaseStageUnknownSections,
    ReleaseStageUnknownStage,
    apply_release_stage,
)


def _release_stage_schema_error(serializer):
    """``422`` на тело, не прошедшее схему этапа (§5.2 шаг 1, §2.3).

    Код только из перечня §2.3: ``payload_rejected``. ``details.reason``
    ставится лишь для двух случаев, различение которых зафиксировано
    контрактом и которые ГИП показывает человеку по-разному: стадия вне
    ``PP``/``PD``/``RD`` (``unknown_stage``, §1.3, в т.ч. ``EP``) и пустая
    область (``empty_section_scope``, §5.2.1). Всё остальное — ошибка формы.
    """
    details = None
    for code in (REASON_UNKNOWN_STAGE, REASON_EMPTY_SECTION_SCOPE):
        if _has_error_code(serializer.errors, code):
            details = {'reason': code}
            break
    return error_response(
        'payload_rejected',
        flatten_serializer_errors(serializer.errors),
        status=422,
        details=details,
        errors=serializer.errors,
    )


class ProjectReleaseStageSyncView(APIView):
    """POST /api/v1/projects/<code>/release-stage/sync/ — К2: приём этапа (§5).

    Схема ``k2-stage-v1``, scope ``release-stage:sync``. Этап выпуска — не
    проектная сущность, а управленческое решение ГИП (§5): СОД его принимает,
    хранит тонкой записью (идентификатор + снимок реквизитов) и регистрирует
    версию факта в реестре ``external_id``. Ответы — по §5.2.1, §5.3 и §7.3:

    * ``404 not_found`` — чужой/несуществующий проект (изоляция по компании);
    * ``403 forbidden`` — у токена нет ``release-stage:sync``;
    * ``422 payload_rejected`` — тело не проходит схему §5.2; отдельные
      ``details.reason``: ``unknown_stage`` (стадия вне ``PP``/``PD``/``RD``,
      в т.ч. ``EP``, §1.3) и ``empty_section_scope`` (§5.2.1);
    * ``409 state_conflict`` с ``details.unknown_section_codes`` — кода нет в
      актуальном составе К0-a; список **полный**, и ответ несёт ``accepted=0``
      (§5.2.1);
    * ``409 idempotency_conflict`` — та же версия факта с другим хешем;
      ``422 version_rollback`` — версия старее активной (§7.3);
    * ``200 {status:"ok"|"duplicate"|"partial", accepted, duplicates,
      rejected[], payload_version}`` — §5.3 шаг 6.

    Архивный раздел в области — **не** отказ: ``200`` и
    ``details.warnings=["archived_section_in_scope"]`` (§5.2.1). Второе
    замечание приёма — ``release_stage_frame_missing``: этап без плановых дат
    циклы не относит, но об этом сообщается (В1 пакета С5). **Ноль записи
    на любом отказе**; ``partial`` — единственный неполный успех и только по
    отклонённым вехам (§5.3).

    Бизнес-логика и запись — ``services.apply_release_stage``; вьюха только
    вызывает сервис и переводит доменные исключения в единый конверт (§2.2).
    Шаг 5 §5.3 (группировка циклов) выполняется внутри приёма —
    ``waves.domain.release_stage_grouping.group_waves``.
    """

    authentication_classes = [ApiTokenAuthentication]
    permission_classes = [IsAuthenticated, HasScope]
    throttle_classes = [UserRateThrottle]
    required_scope = ApiToken.Scope.RELEASE_STAGE_SYNC

    def post(self, request, code):
        project = _api_project(request, code)
        serializer = ReleaseStageSyncSerializer(
            data=request.data,
            context={'project_code': code},
        )
        if not serializer.is_valid():
            return _release_stage_schema_error(serializer)

        # Заголовок проверяется до сервиса: конверт §2.2 не должен зависеть от
        # того, какой предел длины выберет реестр (§2, MAJOR-3 аудита С14).
        key_error = _idempotency_key_error(request)
        if key_error is not None:
            return key_error

        data = dict(serializer.validated_data)
        external_id = data.pop('external_id')
        data.pop('project_code', None)
        try:
            outcome = apply_release_stage(
                project=project,
                attributes={'external_id': external_id, **data},
                # ``Idempotency-Key`` (§2, §7.3): отсутствие заголовка не
                # отвергается (совместимость 4A–4D) — хранится пустая строка.
                call_key=request.headers.get('Idempotency-Key', ''),
            )
        except ReleaseStageUnknownSections as exc:
            body = error_payload(
                'state_conflict',
                str(exc),
                details={'unknown_section_codes': exc.unknown_codes},
            )
            # §5.2.1: ответ с ошибкой отдаёт ``accepted=0`` — приём не начат.
            body['accepted'] = 0
            return Response(body, status=409)
        except ReleaseStageEmptyScope as exc:
            return error_response(
                'payload_rejected',
                str(exc),
                status=422,
                details={'reason': REASON_EMPTY_SECTION_SCOPE},
            )
        except ReleaseStageUnknownStage as exc:
            return error_response(
                'payload_rejected',
                str(exc),
                status=422,
                details={'reason': REASON_UNKNOWN_STAGE},
            )
        except ReleaseStageRejected as exc:
            return error_response('payload_rejected', str(exc), status=422)
        except ExternalIdConflict as exc:
            return error_response(
                'idempotency_conflict',
                str(exc),
                status=409,
                details={'external_id': external_id},
            )
        except ExternalIdVersionRollback as exc:
            return error_response('version_rollback', str(exc), status=422)
        except ExternalIdObjectMismatch as exc:
            # ``external_id`` уже связан с другой записью этапа: перевешивание
            # личности запрещено (§7.1). Отдельного кода §2.3 под этот случай
            # нет, а ``500`` по вине данных недопустим — отдаём ``409``
            # семейства конфликтов с явным ``details.reason``.
            body = error_payload(
                'state_conflict',
                str(exc),
                details={'reason': 'external_id_object_mismatch'},
            )
            body['accepted'] = 0
            return Response(body, status=409)
        except ExternalIdRegistryError as exc:
            # ``ExternalIdFactInvalid`` текущим порядком шагов недостижим
            # (реквизиты проверены доменом до записи), но конверт §2.3 не
            # должен зависеть от порядка шагов сервиса — иначе любая будущая
            # правка превращает отказ в ``500`` (MINOR-5 аудита С14).
            return error_response('payload_rejected', str(exc), status=422)

        return Response(
            {
                'status': outcome.status,
                'accepted': outcome.accepted,
                'duplicates': outcome.duplicates,
                'rejected': outcome.rejected,
                'payload_version': outcome.payload_version,
                # Замечания и эхо применённой области — диагностика приёма:
                # §5.2.1 требует ``details.warnings[]``, а нормализованная
                # область нужна ГИПу, чтобы видеть, что СОД **применила**
                # (дедупликация и сортировка кодов).
                'details': {
                    'warnings': outcome.warnings,
                    'archived_section_codes': outcome.archived_section_codes,
                    'section_scope': outcome.section_scope,
                },
            },
            status=200,
        )
