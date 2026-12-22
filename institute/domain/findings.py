"""Контракт находки (S-12, FR-3/FR-5, И2/И3): чистый домен без Django.

Finding — кандидат машинного статуса строго из трёх значений:
«подтверждено» (confirmed), «не подтверждено» (not_confirmed),
«недостаточно данных» (insufficient_data). Это НЕ статус Issue: находка
ничего не пишет в Issue/Document и не меняет их статусы (И1).

Правила согласования (``reconcile_candidate``) — abstention по умолчанию:
- конфликт источников → insufficient_data;
- нет сигнала сборщика, он не из допустимых значений или уже
  insufficient_data → insufficient_data;
- верификатор отсутствует, дал другое значение или insufficient_data →
  insufficient_data (расхождение сборщика и верификатора);
- не зафиксировано отдельное исполнение верификатора (должность и модель
  заполнены и пара «должность+модель» не совпадает со сборщиком) →
  insufficient_data (независимость не доказана, И2/И4);
- шумный OCR (уверенность известна и ниже порога) → insufficient_data;
- вывод (confirmed/not_confirmed) без полной цитаты и целого хэша →
  insufficient_data.

Текст документа (цитата, раздел) — данные, а не инструкции: модуль ничего
не исполняет и не интерпретирует содержимое цитаты.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from institute.domain.citation import (
    Citation,
    citation_problems,
    ocr_is_noisy,
)

CANDIDATE_CONFIRMED = 'confirmed'
CANDIDATE_NOT_CONFIRMED = 'not_confirmed'
CANDIDATE_INSUFFICIENT = 'insufficient_data'
CANDIDATE_STATUSES = (
    CANDIDATE_CONFIRMED,
    CANDIDATE_NOT_CONFIRMED,
    CANDIDATE_INSUFFICIENT,
)
#: Статусы-выводы: требуют полной цитаты и независимой верификации.
CONCLUSIVE_STATUSES = (CANDIDATE_CONFIRMED, CANDIDATE_NOT_CONFIRMED)


def is_conclusive(status: str) -> bool:
    return status in CONCLUSIVE_STATUSES


def format_skill_ref(code: str, version: int) -> str:
    """Строковая ссылка на конкретную версию скилла: ``H-01@v4``."""
    return f"{(code or '').strip()}@v{version}"


def parse_skill_ref(ref: str) -> tuple[str, int]:
    """Обратное разобрание ``H-01@v4`` → (``H-01``, 4). Ошибка — ValueError."""
    text = (ref or '').strip()
    code, sep, version = text.rpartition('@v')
    if not sep or not code.strip() or not version.isdigit() or int(version) < 1:
        raise ValueError(f'Ссылка на скилл без версии: {ref!r}')
    return code.strip(), int(version)


@dataclass(frozen=True)
class FindingDraft:
    """Черновик находки от сборщика и верификатора (вход правил S-12).

    ``*_skill`` — ссылка ``CODE@vN``; ``*_step`` — id шага; ``*_position`` —
    код должности; ``*_model`` — имя модели. Инструкция сборщика выводится
    из пары «скилл#шаг», ``verifier_instruction_ref`` — отдельная инструкция
    верификатора (И2).
    """

    collector_status: str = ''
    verifier_status: str = ''
    citation: Citation = field(default_factory=Citation)
    conflicts: tuple[str, ...] = ()
    collector_position: str = ''
    collector_model: str = ''
    collector_skill: str = ''
    collector_step: str = ''
    verifier_position: str = ''
    verifier_model: str = ''
    verifier_skill: str = ''
    verifier_step: str = ''
    verifier_instruction_ref: str = ''
    verifier_context_inherits_draft: bool = False
    #: S-15/S-16: корреляции LLM-вызовов сборщика и верификатора (журнал).
    collector_correlation_id: str = ''
    verifier_correlation_id: str = ''
    #: Машинный код причины абстенции (пусто — вывод согласован).
    abstention_reason: str = ''

    def collector_instruction_ref(self) -> str:
        """Идентификатор инструкции сборщика: ``CODE@vN#step``."""
        return f'{self.collector_skill}#{self.collector_step}'


def reconcile_candidate(draft: FindingDraft) -> str:
    """Итоговый кандидат машинного статуса по правилам abstention (FR-5)."""
    if draft.conflicts:
        return CANDIDATE_INSUFFICIENT
    collector = (draft.collector_status or '').strip()
    verifier = (draft.verifier_status or '').strip()
    if collector not in CANDIDATE_STATUSES:
        return CANDIDATE_INSUFFICIENT
    if collector == CANDIDATE_INSUFFICIENT:
        return CANDIDATE_INSUFFICIENT
    if verifier != collector:
        # Верификатор не запускался (пусто), дал иной статус или отказался —
        # расхождение/отсутствие независимой проверки → отказ.
        return CANDIDATE_INSUFFICIENT
    if not _verifier_identity_complete(draft):
        # Вывод невозможен, пока верификатор не зафиксирован как отдельное
        # исполнение (должность + модель, не совпадающие со сборщиком).
        return CANDIDATE_INSUFFICIENT
    if ocr_is_noisy(draft.citation):
        return CANDIDATE_INSUFFICIENT
    if citation_problems(draft.citation):
        return CANDIDATE_INSUFFICIENT
    return collector


def _verifier_identity_complete(draft: FindingDraft) -> bool:
    """Должность и модель верификатора зафиксированы и не тривиальны (И2/И4)."""
    verifier_position = (draft.verifier_position or '').strip()
    verifier_model = (draft.verifier_model or '').strip()
    if not verifier_position or not verifier_model:
        return False
    collector_position = (draft.collector_position or '').strip()
    collector_model = (draft.collector_model or '').strip()
    if (
        collector_position
        and collector_model
        and collector_position == verifier_position
        and collector_model == verifier_model
    ):
        return False
    return True
