"""Общее для К3/К4/К5: обязательный query-параметр этапа и поиск этапа.

§4 контракта (``docs/SPINE_CONTRACTS_K1_K5.md``): ``release_stage_external_id``
— **обязательный** query-параметр всех pull-контрактов этапа, и после П2 это
фильтр по **группировке циклов**, а не по проектной сущности (§5.3). §5.1:
неизвестный этап — ``404`` («этап — не „ещё не реализовано“, его просто нет»).

Вынесено из :mod:`external_api.views_k3` в отдельный модуль ровно тогда, когда
тот же фильтр понадобился К4: два контракта обязаны отвечать на один и тот же
вопрос одинаково (одни пределы, один текст отказа, один и тот же ``404``), а
вторая копия правил проверки разъехалась бы с первой молча. Само отнесение
циклов к этапу остаётся в домене — :func:`waves.domain.k3_sets.stage_wave_ids`;
здесь только чтение параметра и поиск записи этапа.
"""

from rest_framework.exceptions import NotFound

from external_api.exceptions import error_response
from storage.domain.spine_models import SpineReleaseStage

# §4: параметр обязателен. Предел длины — предел внешнего ID (§7.1, ≤100).
STAGE_EXTERNAL_ID_PARAM = 'release_stage_external_id'
STAGE_EXTERNAL_ID_MAX_LENGTH = 100


def read_stage_external_id(request):
    """Разбирает обязательный параметр: ``(значение, отказ)``.

    Пустое значение (в т.ч. из одних пробелов) и превышение предела длины —
    ``400 validation_error`` (§2.3: тело/запрос не проходит схему). Возврат
    парой, а не исключением: вьюха отвечает тем же конвертом ошибок, что и на
    остальные отказы, и не ловит исключения ради управления потоком.
    """
    raw = (request.query_params.get(STAGE_EXTERNAL_ID_PARAM) or '').strip()
    if not raw:
        return None, error_response(
            'validation_error',
            f'{STAGE_EXTERNAL_ID_PARAM}: обязательный query-параметр '
            'не передан (§4)',
            status=400,
        )
    if len(raw) > STAGE_EXTERNAL_ID_MAX_LENGTH:
        return None, error_response(
            'validation_error',
            f'{STAGE_EXTERNAL_ID_PARAM}: длина {len(raw)} больше '
            f'{STAGE_EXTERNAL_ID_MAX_LENGTH} (§7.1)',
            status=400,
        )
    return raw, None


def stage_or_404(project, external_id):
    """Запись этапа проекта по ``external_id`` или ``404`` (§5.1).

    Этап чужой компании неотличим от несуществующего: запись ищется по
    ``project``, а проект уже ограничен компанией токена.
    """
    stage = (
        SpineReleaseStage.objects
        .filter(project=project, external_id=external_id)
        .first()
    )
    if stage is None:
        raise NotFound(
            f'Этап выпуска {external_id!r} в проекте {project.code} не найден',
        )
    return stage


__all__ = [
    'STAGE_EXTERNAL_ID_MAX_LENGTH',
    'STAGE_EXTERNAL_ID_PARAM',
    'read_stage_external_id',
    'stage_or_404',
]
