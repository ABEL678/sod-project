"""Статусы А/В/С предъявления: документ → комплект → раздел/том.

Решение владельца от 16.12.2026 (формулировка зафиксирована дословно в
``_analysis/sod_presentation_abc.md`` и в ``docs/ARCHITECTURE.md``):

    «статусы присваивают отдельным документам по результату их рассмотрения.
    А — согласовано без замечаний (все замечания к документу сняты или
    аннулированы); В — согласовано с замечаниями (речь о неблокирующих
    замечаниях, которые не отмечены флагом "блокирующее"); С — не
    согласовано/на доработку (имеются блокирующие замечания). Комплекты или
    разделы/тома получают статус по признаку наличия наихудшего статуса
    документа в этом комплекте/томе (если есть хотя бы один С — значит весь
    комплект С; если есть хотя бы один В, но нет С — весь комплект В; если
    все А — то А). Промежуточные состояния комплектов/томов: на согласовании,
    аннулирован. Для отдельных листов есть свои промежуточные статусы, но они
    уже реализованы в коде.»

Что уже было в коде и переиспользуется (вторых значений не заводим):

- статус документа A/B/C — ``storage.domain.outcomes.document_status``
  (открытые/блокирующие замечания), он же вердикт карточки документа;
- промежуточные статусы листов — ``storage.domain.services.
  sheet_registry_policy`` и статусы ``Document.state``;
- исход протокола предъявления по комплекту —
  ``PresentationOutcome.Outcome`` (``accepted`` / ``accepted_with_remarks`` /
  ``rejected``); сохранённые значения **не переписываются**: это ровно те же
  три финальных исхода, приведённые к A/B/C отображением ниже (совместимость
  с данными, записанными до решения владельца);
- агрегация по наихудшему статусу — ``storage.domain.outcomes.
  aggregate_status`` (одна чистая функция на все уровни).
"""

from storage.domain.outcomes import (
    STATUS_A,
    STATUS_ANNULLED,
    STATUS_B,
    STATUS_C,
    STATUS_IN_REVIEW,
    aggregate_status,
    status_label,
)
from waves.domain.models import Increment
from waves.domain.presentation_models import PresentationOutcome

__all__ = [
    'INCREMENT_STATUS_TO_ABC',
    'OUTCOME_TO_STATUS',
    'increment_status',
    'increment_status_label',
    'increments_status',
    'outcome_status',
    'status_label',
]

#: Исход протокола (как он лежит в БД) → финальный статус А/В/С.
#: ``accepted`` — согласовано без замечаний, ``accepted_with_remarks`` —
#: согласовано с (неблокирующими) замечаниями, ``rejected`` — не согласовано.
OUTCOME_TO_STATUS = {
    PresentationOutcome.Outcome.ACCEPTED: STATUS_A,
    PresentationOutcome.Outcome.ACCEPTED_WITH_REMARKS: STATUS_B,
    PresentationOutcome.Outcome.REJECTED: STATUS_C,
}

#: Статус комплекта (``Increment.status``) → статус А/В/С. Финальные
#: значения читаются по тому же отображению, что и исход; промежуточные
#: переиспользуют существующую статусную машину комплекта.
INCREMENT_STATUS_TO_ABC = {
    Increment.Status.DRAFT: '',
    Increment.Status.READY: '',
    Increment.Status.PRESENTED: STATUS_IN_REVIEW,
    Increment.Status.ACCEPTED: STATUS_A,
    Increment.Status.ACCEPTED_WITH_REMARKS: STATUS_B,
    Increment.Status.REJECTED: STATUS_C,
    Increment.Status.ANNULLED: STATUS_ANNULLED,
}


def outcome_status(outcome: str) -> str:
    """Финальный статус А/В/С по исходу предъявления."""
    try:
        return OUTCOME_TO_STATUS[outcome]
    except KeyError:
        raise ValueError(f'Неизвестный исход предъявления: {outcome}') from None


def increment_status(increment: Increment) -> str:
    """Статус комплекта в терминах А/В/С ('' — статуса ещё нет).

    Комплект получает статус по наихудшему статусу документа в нём, а
    записанный исход протокола — тот же агрегат, поэтому оба источника
    читаются одним словарём ``INCREMENT_STATUS_TO_ABC``.
    """
    return INCREMENT_STATUS_TO_ABC.get(increment.status, '')


def increment_status_label(increment: Increment) -> str:
    """Подпись статуса комплекта для UI."""
    return status_label(increment_status(increment))


def increments_status(increments) -> str:
    """Статус раздела/тома — наихудший статус комплектов в нём.

    Правило то же, что для комплекта: есть хотя бы один C → C; иначе есть B →
    B; иначе все A → A. Аннулированные комплекты в агрегат не входят.
    """
    return aggregate_status(increment_status(item) for item in increments)
