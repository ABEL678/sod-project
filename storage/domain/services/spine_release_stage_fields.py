"""Проверки полей этапа выпуска по §5.2 — нижний слой приёма К2.

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5, §5.2: таблица
реквизитов этапа и четыре признака элемента ``milestones[]``. Модуль вынесен
правилом репозитория «файл ≤ 800 строк» (AGENTS.md 1.4): одни и те же строковые
проверки нужны и приёму этапа (``spine_release_stages``), и приёму вех
(``spine_release_stage_milestones``), а импорт между этими модулями дал бы цикл
— поэтому проверки живут на нижнем уровне, а тематические модули их берут
отсюда.

Ничего, кроме проверок **формы**, здесь нет: ни БД, ни записи, ни кодов ответа.
Отказ всегда :class:`ReleaseStageRejected` (``422 payload_rejected``, §2.3):
различение кодов — дело ``spine_stage_scope`` (``empty_section_scope``) и
``spine_release_stages`` (``unknown_stage``).
"""

from storage.domain.services.spine_stage_scope import ReleaseStageRejected

# Границы полей §5.2 дословно.
EXTERNAL_ID_MAX_LENGTH = 100
NAME_MAX_LENGTH = 255
CREATED_BY_LABEL_MAX_LENGTH = 255
MILESTONE_EXTERNAL_ID_MAX_LENGTH = 100
MILESTONE_FORMULATION_MAX_LENGTH = 500
MILESTONE_TYPE_MAX_LENGTH = 40


def _text(name, value, limit, *, allow_blank=False):
    """Непустая строка в пределах поля §5.2; ``None`` трактуется как пусто."""
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise ReleaseStageRejected(f'{name}: ожидалась строка')
    value = value.strip()
    if not value:
        if allow_blank:
            return ''
        raise ReleaseStageRejected(f'{name}: пустое значение')
    if len(value) > limit:
        raise ReleaseStageRejected(
            f'{name}: длина {len(value)} больше {limit} (§5.2)'
        )
    return value


__all__ = [
    'CREATED_BY_LABEL_MAX_LENGTH',
    'EXTERNAL_ID_MAX_LENGTH',
    'MILESTONE_EXTERNAL_ID_MAX_LENGTH',
    'MILESTONE_FORMULATION_MAX_LENGTH',
    'MILESTONE_TYPE_MAX_LENGTH',
    'NAME_MAX_LENGTH',
    '_text',
]
