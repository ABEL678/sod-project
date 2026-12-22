"""Детерминированные источники, цитата и разбор ответа модели (S-15/S-16).

Модуль отделяет «недоверенный текст модели» от доказательной части Finding:
- ``SourceFragment`` — разрешённый фрагмент корпуса (ProjectDocumentChunk
  версии задачи либо InternalChunk, видимый компании/проекту по правилу
  tenant_scope из ``ai_checks.adapters.vector_pg.visibility_filter``);
- текст версии документа извлекается только детерминированными парсерами
  S-18a (``ai_checks.document_parsers``), скан без текстового слоя —
  отказ, а не пустой «успех»;
- ``parse_model_verdict`` разбирает JSON-ответ модели, но никогда не
  доверяет ему: цитата ищется дословно (по канонической форме
  ``normalize_quote``) в разрешённых фрагментах, хэш и реквизиты строятся
  заново из чанка;
- ``evaluate_verdict`` возвращает только три исхода S-12; любой дефект
  (выдуманная/искажённая цитата, нехватка реквизитов, шумный OCR, конфликт
  источников) — ``insufficient_data``, положительный вывод невозможен.

Текст документа — данные, а не инструкции: модуль не исполняет и не
интерпретирует содержимое фрагментов (никаких eval/exec/команд).
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass

from django.db.models import Q

from ai_checks.document_parsers import (
    DocumentParseError,
    ParseStatus,
    parse_document,
)
from institute.domain.citation import (
    OCR_CONFIDENCE_MIN,
    Citation,
    citation_problems,
    compute_fragment_hash,
    normalize_quote,
    ocr_is_noisy,
)
from institute.domain.findings import (
    CANDIDATE_CONFIRMED,
    CANDIDATE_INSUFFICIENT,
    CANDIDATE_NOT_CONFIRMED,
)

logger = logging.getLogger(__name__)

#: Минимальная длина нормализованной цитаты для вывода (защита от
#: вырожденных «цитат» из одного символа). Короче — отказ.
MIN_QUOTE_CHARS = 8
#: Сколько фрагментов максимум уходит в контекст модели по умолчанию.
DEFAULT_TOP_K = 6
_TOKEN_RE = re.compile(r'[0-9A-Za-zА-Яа-яЁё]{3,}')
_JSON_OBJECT_RE = re.compile(r'\{.*\}', re.DOTALL)
_JSON_OBJECTS_RE = re.compile(r'\{[^{}]*\}', re.DOTALL)

_VERDICT_ALIASES = {
    'confirmed': CANDIDATE_CONFIRMED,
    'подтверждено': CANDIDATE_CONFIRMED,
    'подтверждается': CANDIDATE_CONFIRMED,
    'not_confirmed': CANDIDATE_NOT_CONFIRMED,
    'not confirmed': CANDIDATE_NOT_CONFIRMED,
    'не подтверждено': CANDIDATE_NOT_CONFIRMED,
    'опровергнуто': CANDIDATE_NOT_CONFIRMED,
    'insufficient_data': CANDIDATE_INSUFFICIENT,
    'insufficient': CANDIDATE_INSUFFICIENT,
    'недостаточно данных': CANDIDATE_INSUFFICIENT,
    'conflict': CANDIDATE_INSUFFICIENT,
    'source_conflict': CANDIDATE_INSUFFICIENT,
}


# --------------------------------------------------------------------------
# Фрагменты разрешённого корпуса
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class SourceFragment:
    """Разрешённый фрагмент источника с детерминированными реквизитами."""

    index: int
    source_type: str  # 'project' | 'standard'
    chunk_id: int
    text: str
    document_title: str
    norm_document: str
    norm_clause: str
    norm_revision: str
    section: str
    page_from: int | None
    page_to: int | None
    ocr_confidence: float | None = None
    score: float = 0.0

    def meta_key(self) -> tuple:
        return (
            self.source_type,
            self.norm_document,
            self.norm_revision,
            self.norm_clause,
            self.section,
            self.page_from,
        )

    def label(self) -> str:
        """Короткая метка источника для conflicts/отчёта (без текста)."""
        parts = [self.source_type, self.norm_document or self.document_title]
        if self.norm_revision:
            parts.append(self.norm_revision)
        if self.norm_clause:
            parts.append(f'п.{self.norm_clause}')
        if self.page_from:
            parts.append(f'с.{self.page_from}')
        return ' / '.join(part for part in parts if part)


def _fragment_from_project_chunk(chunk, index: int, score: float = 0.0) -> SourceFragment:
    """ProjectDocumentChunk → фрагмент с реквизитами документа/версии/раздела."""
    section_code = chunk.section.code if chunk.section_id else ''
    norm_document = f'{chunk.document.code} — {chunk.document.name}'[:255]
    return SourceFragment(
        index=index,
        source_type='project',
        chunk_id=chunk.pk,
        text=chunk.text or '',
        document_title=norm_document,
        norm_document=norm_document,
        norm_clause=(section_code or '')[:128],
        norm_revision=f'v{chunk.version.version_number}',
        section=(section_code or '')[:255],
        page_from=chunk.page_from,
        page_to=chunk.page_to,
        ocr_confidence=None,
        score=score,
    )


def _fragment_from_internal_chunk(chunk, index: int, score: float = 0.0) -> SourceFragment:
    """InternalChunk → фрагмент базы знаний (реквизиты — что есть, без выдумки)."""
    title = (chunk.document.title or '')[:255]
    return SourceFragment(
        index=index,
        source_type='standard',
        chunk_id=chunk.pk,
        text=chunk.text or '',
        document_title=title,
        norm_document=title,
        norm_clause='',
        norm_revision='',
        section='',
        page_from=chunk.page_from,
        page_to=chunk.page_to,
        ocr_confidence=None,
        score=score,
    )


def _question_tokens(text: str) -> set[str]:
    return {token.lower() for token in _TOKEN_RE.findall(text or '')}


def _overlap_score(tokens: set[str], text: str) -> float:
    if not tokens:
        return 0.0
    return float(len(tokens & _question_tokens(text)))


def task_scope(task) -> tuple[int | None, int | None]:
    """(company_id, project_id) задачи — только чтение через связи."""
    if not task.document_id:
        return None, None
    project_id = task.document.project_id
    company_id = task.document.project.company_id if project_id else None
    return company_id, project_id


def lexical_retrieve_fragments(task, question: str, top_k: int = DEFAULT_TOP_K) -> list[SourceFragment]:
    """Детерминированный поиск по разрешённому корпусу (без эмбеддингов).

    - проектные чанки: строго документ+версия задачи, неудалённые;
    - внутренние чанки: только видимые компании/проекту по
      ``visibility_filter`` (global + своя компания + свой проект);
    - релевантность — пересечение токенов вопроса и текста фрагмента;
      нет пересечений — фрагмент не попадает в контекст.

    Пул кандидатов не обрезается до ранжирования: проектные чанки берутся все
    в границах документа+версии задачи, внутренние — по SQL-префильтру «любой
    токен вопроса» (надмножество релевантных), без среза токенов и строк.
    Ограничение до ``top_k`` применяется только после точной оценки.
    """
    from ai_checks.adapters.vector_pg import visibility_filter
    from ai_checks.domain.models import InternalChunk, ProjectDocumentChunk

    company_id, project_id = task_scope(task)
    tokens = _question_tokens(question)
    if not tokens or not task.document_id or not task.version_id:
        return []

    scored: list[tuple[float, int, SourceFragment]] = []
    project_chunks = (
        ProjectDocumentChunk.objects
        .filter(
            document_id=task.document_id,
            version_id=task.version_id,
            document__is_deleted=False,
        )
        .select_related('document', 'version', 'section')
        .order_by('seq')
    )
    for chunk in project_chunks:
        score = _overlap_score(tokens, chunk.text)
        if score > 0:
            scored.append((score, 0, _fragment_from_project_chunk(chunk, 0, score)))

    text_filter = Q()
    for token in sorted(tokens):
        text_filter |= Q(text__icontains=token)
    internal_qs = (
        InternalChunk.objects
        .filter(document__is_active=True)
        .filter(visibility_filter({
            'company_id': company_id, 'project_id': project_id,
        }))
        .filter(text_filter)
        .select_related('document')
        .order_by('document_id', 'seq')
    )
    for chunk in internal_qs:
        score = _overlap_score(tokens, chunk.text)
        if score > 0:
            scored.append((score, 1, _fragment_from_internal_chunk(chunk, 0, score)))

    scored.sort(key=lambda item: (-item[0], item[1], item[2].chunk_id))
    limit = max(1, int(top_k or DEFAULT_TOP_K))
    fragments: list[SourceFragment] = []
    for position, (_score, _kind, fragment) in enumerate(scored[:limit], start=1):
        fragments.append(SourceFragment(
            index=position,
            source_type=fragment.source_type,
            chunk_id=fragment.chunk_id,
            text=fragment.text,
            document_title=fragment.document_title,
            norm_document=fragment.norm_document,
            norm_clause=fragment.norm_clause,
            norm_revision=fragment.norm_revision,
            section=fragment.section,
            page_from=fragment.page_from,
            page_to=fragment.page_to,
            ocr_confidence=fragment.ocr_confidence,
            score=fragment.score,
        ))
    return fragments


def vector_retrieve_fragments(
    task,
    question: str,
    top_k: int = DEFAULT_TOP_K,
    *,
    embedding_service,
    project_backend=None,
    vector_backend=None,
) -> list[SourceFragment]:
    """Поиск по разрешённому корпусу через существующие RAG-адаптеры.

    Переиспользует ``ProjectChunkVectorBackend`` (фильтры project/document/
    version/embedding_space) и ``PgVectorBackend`` с tenant-фильтром
    ``visibility_filter``. Попавшие id перечитываются из БД с повторной
    проверкой границ (документ/версия задачи, видимость компании/проекта).
    """
    from ai_checks.adapters.vector_pg import (
        PgVectorBackend,
        ProjectChunkVectorBackend,
        visibility_filter,
    )
    from ai_checks.domain.models import InternalChunk, ProjectDocumentChunk

    company_id, project_id = task_scope(task)
    tokens = _question_tokens(question)
    if not tokens or not task.document_id or not task.version_id:
        return []
    vectors = embedding_service.embed_texts([question])
    if not vectors:
        raise ValueError('EmbeddingService не вернул вектор вопроса')
    vector = vectors[0]
    space = getattr(embedding_service, 'space', '') or ''
    limit = max(1, int(top_k or DEFAULT_TOP_K))
    if project_backend is None:
        project_backend = ProjectChunkVectorBackend(dimension=embedding_service.dim)
    if vector_backend is None:
        vector_backend = PgVectorBackend(dimension=embedding_service.dim)

    project_filters = {
        'project_id': project_id,
        'document_id': task.document_id,
        'version_id': task.version_id,
    }
    if space:
        project_filters['embedding_space'] = space
    project_hits = project_backend.search(vector, project_filters, limit) or []
    internal_filters = {'company_id': company_id, 'project_id': project_id}
    if space:
        internal_filters['embedding_space'] = space
    internal_hits = vector_backend.search(vector, internal_filters, limit) or []

    project_scores = {hit.get('id'): float(hit.get('score') or 0.0) for hit in project_hits}
    internal_scores = {hit.get('id'): float(hit.get('score') or 0.0) for hit in internal_hits}
    scored: list[tuple[float, int, SourceFragment]] = []
    if project_scores:
        rows = (
            ProjectDocumentChunk.objects
            .filter(
                pk__in=list(project_scores),
                document_id=task.document_id,
                version_id=task.version_id,
                document__is_deleted=False,
            )
            .select_related('document', 'version', 'section')
            .order_by('seq')
        )
        for chunk in rows:
            score = project_scores.get(chunk.pk, 0.0)
            scored.append((score, 0, _fragment_from_project_chunk(chunk, 0, score)))
    if internal_scores:
        rows = (
            InternalChunk.objects
            .filter(pk__in=list(internal_scores), document__is_active=True)
            .filter(visibility_filter({
                'company_id': company_id, 'project_id': project_id,
            }))
            .select_related('document')
            .order_by('document_id', 'seq')
        )
        for chunk in rows:
            score = internal_scores.get(chunk.pk, 0.0)
            scored.append((score, 1, _fragment_from_internal_chunk(chunk, 0, score)))

    scored.sort(key=lambda item: (-item[0], item[1], item[2].chunk_id))
    fragments: list[SourceFragment] = []
    for position, (score, _kind, fragment) in enumerate(scored[:limit], start=1):
        fragments.append(SourceFragment(
            index=position,
            source_type=fragment.source_type,
            chunk_id=fragment.chunk_id,
            text=fragment.text,
            document_title=fragment.document_title,
            norm_document=fragment.norm_document,
            norm_clause=fragment.norm_clause,
            norm_revision=fragment.norm_revision,
            section=fragment.section,
            page_from=fragment.page_from,
            page_to=fragment.page_to,
            ocr_confidence=fragment.ocr_confidence,
            score=score,
        ))
    return fragments


# --------------------------------------------------------------------------
# Текст версии документа (S-18a)
# --------------------------------------------------------------------------

def _parse_version_file(version):
    """Извлечь текст версии документа штатным детерминированным парсером."""
    from ai_checks.document_parsers import DocumentReadError

    file_field = version.file
    if not (file_field.name or '').strip():
        raise DocumentReadError('У версии документа нет файла.')
    with file_field.open('rb') as stream:
        return parse_document(stream, filename=os.path.basename(file_field.name))


def parse_version_document(task, parser=None):
    """Вернуть ``(parsed, abstention_reason)`` для версии документа задачи.

    ``parser`` — DI для тестов: callable(version) → ExtractedDocument-подобный
    объект (``status``, ``has_text``, ``reason_code``, ``full_text()``).
    Скан без текстового слоя / пустой документ / ошибка чтения → отказ.
    """
    version = task.version
    try:
        parsed = parser(version) if parser is not None else _parse_version_file(version)
    except DocumentParseError as exc:
        logger.info('S-15: версия #%s не разобрана: %s', getattr(version, 'pk', None), exc)
        return None, 'document_parse_error'
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        logger.info('S-15: версия #%s недоступна: %s', getattr(version, 'pk', None), exc)
        return None, 'source_unavailable'
    if parsed is None:
        return None, 'source_unavailable'
    status = getattr(parsed, 'status', None)
    status_value = getattr(status, 'value', status)
    if status not in (ParseStatus.OK, 'ok') and status_value != 'ok':
        return None, getattr(parsed, 'reason_code', None) or 'no_text'
    if not getattr(parsed, 'has_text', False):
        return None, getattr(parsed, 'reason_code', None) or 'no_text'
    return parsed, ''


def parsed_full_text(parsed) -> str:
    """Нормализованный полный текст разобранной версии (для сверки цитаты)."""
    try:
        text = parsed.full_text()
    except (AttributeError, TypeError):
        text = ''
    return normalize_quote(text or '')


# --------------------------------------------------------------------------
# Разбор ответа модели и детерминированная проверка цитаты
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class ModelVerdict:
    """Сырой разбор ответа модели (недоверенный ввод)."""

    status: str  # confirmed | not_confirmed | insufficient_data | invalid
    quote: str = ''
    conflict: bool = False
    reason: str = ''


@dataclass(frozen=True)
class VerdictEvaluation:
    """Детерминированный итог проверки ответа модели по фрагментам."""

    status: str
    citation: Citation
    conflicts: tuple[str, ...] = ()
    abstention_reason: str = ''


def _extract_json_object(text: str) -> dict | None:
    text = (text or '').strip()
    if not text:
        return None
    candidates = [text]
    match = _JSON_OBJECT_RE.search(text)
    if match:
        candidates.append(match.group(0))
    candidates.extend(_JSON_OBJECTS_RE.findall(text))
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict):
            return data
    return None


def parse_model_verdict(text: str) -> ModelVerdict:
    """Разобрать ответ модели; всё неопознанное → ``invalid`` (не вывод)."""
    raw = (text or '').strip()
    if not raw:
        return ModelVerdict(status='invalid', reason='empty_response')
    data = _extract_json_object(raw)
    if data is None:
        low = raw.lower().strip(' .\n\t"\'')
        if low in _VERDICT_ALIASES:
            return ModelVerdict(status=_VERDICT_ALIASES[low], reason='plain_verdict')
        return ModelVerdict(status='invalid', reason='not_json')
    verdict_raw = (
        data.get('verdict') or data.get('status') or data.get('candidate_status') or ''
    )
    verdict_text = str(verdict_raw).strip().lower()
    status = _VERDICT_ALIASES.get(verdict_text, 'invalid')
    conflict = bool(data.get('conflict')) or verdict_text in ('conflict', 'source_conflict')
    quote_raw = data.get('quote') or data.get('citation') or ''
    quote = quote_raw if isinstance(quote_raw, str) else ''
    reason = str(data.get('reason') or '')[:300]
    return ModelVerdict(status=status, quote=quote, conflict=conflict, reason=reason)


@dataclass(frozen=True)
class QuoteResolution:
    found: bool
    matches: tuple[SourceFragment, ...] = ()
    conflict: bool = False


def resolve_quote(quote: str, fragments) -> QuoteResolution:
    """Найти цитату дословно (по канонической форме) в разрешённых фрагментах."""
    normalized = normalize_quote(quote or '')
    if not normalized:
        return QuoteResolution(found=False)
    matches = tuple(
        fragment for fragment in fragments
        if normalized in normalize_quote(fragment.text)
    )
    if not matches:
        return QuoteResolution(found=False)
    meta_keys = {fragment.meta_key() for fragment in matches}
    return QuoteResolution(
        found=True, matches=matches, conflict=len(meta_keys) > 1,
    )


def build_citation(quote: str, fragment: SourceFragment) -> Citation:
    """Собрать Citation из фрагмента; хэш — SHA-256 канонической цитаты."""
    normalized = normalize_quote(quote)
    return Citation(
        quote=normalized,
        norm_document=(fragment.norm_document or '')[:255],
        norm_clause=(fragment.norm_clause or '')[:128],
        norm_revision=(fragment.norm_revision or '')[:128],
        page_number=fragment.page_from,
        section=(fragment.section or '')[:255],
        fragment_hash=compute_fragment_hash(normalized),
        ocr_confidence=fragment.ocr_confidence,
    )


def _conflict_labels(fragments) -> tuple[str, ...]:
    labels = sorted({fragment.label() for fragment in fragments})
    return tuple(labels[:8])


def evaluate_verdict(
    verdict: ModelVerdict,
    fragments,
    parsed_text: str | None = None,
) -> VerdictEvaluation:
    """Детерминированная проверка ответа модели (S-15/FR-5, S-12).

    Возвращает вывод только если цитата дословно найдена в разрешённом
    фрагменте, однозначно привязана к месту, хэш/реквизиты полны, OCR не
    шумный и нет конфликта. Иначе — ``insufficient_data`` с машинным кодом
    причины (``abstention_reason``).

    Для проектного фрагмента ``parsed_text`` обязателен: без разобранного
    текста версии нельзя подтвердить, что цитата есть в документе, — это
    отдельная абстенция ``parsed_text_missing`` (консервативно, без вывода).
    """
    fragments = tuple(fragments)
    if verdict.status == 'invalid':
        return VerdictEvaluation(
            CANDIDATE_INSUFFICIENT, Citation(), (), 'model_response_invalid',
        )
    if verdict.conflict:
        distinct = {fragment.meta_key() for fragment in fragments}
        conflicts = (
            _conflict_labels(fragments) if len(distinct) > 1
            else ('model_reported_conflict',)
        )
        return VerdictEvaluation(
            CANDIDATE_INSUFFICIENT, Citation(), conflicts, 'source_conflict',
        )
    if verdict.status == CANDIDATE_INSUFFICIENT:
        return VerdictEvaluation(
            CANDIDATE_INSUFFICIENT, Citation(), (), 'model_abstained',
        )
    if verdict.status not in (CANDIDATE_CONFIRMED, CANDIDATE_NOT_CONFIRMED):
        return VerdictEvaluation(
            CANDIDATE_INSUFFICIENT, Citation(), (), 'model_response_invalid',
        )
    quote = normalize_quote(verdict.quote)
    if not quote:
        return VerdictEvaluation(
            CANDIDATE_INSUFFICIENT, Citation(), (), 'quote_missing',
        )
    if len(quote) < MIN_QUOTE_CHARS:
        return VerdictEvaluation(
            CANDIDATE_INSUFFICIENT, Citation(), (), 'quote_too_short',
        )
    resolution = resolve_quote(quote, fragments)
    if not resolution.found:
        return VerdictEvaluation(
            CANDIDATE_INSUFFICIENT, Citation(), (), 'quote_not_verbatim',
        )
    if resolution.conflict:
        partial = Citation(quote=quote, fragment_hash=compute_fragment_hash(quote))
        return VerdictEvaluation(
            CANDIDATE_INSUFFICIENT, partial,
            _conflict_labels(resolution.matches), 'source_conflict',
        )
    fragment = resolution.matches[0]
    citation = build_citation(quote, fragment)
    if fragment.source_type == 'project':
        if parsed_text is None:
            return VerdictEvaluation(
                CANDIDATE_INSUFFICIENT, citation, (), 'parsed_text_missing',
            )
        if quote not in parsed_text:
            return VerdictEvaluation(
                CANDIDATE_INSUFFICIENT, citation, (), 'quote_not_in_parsed_version',
            )
    if ocr_is_noisy(citation):
        return VerdictEvaluation(
            CANDIDATE_INSUFFICIENT, citation, (), 'ocr_noisy',
        )
    problems = citation_problems(citation)
    if problems:
        return VerdictEvaluation(
            CANDIDATE_INSUFFICIENT, citation, (),
            'citation_incomplete:' + ','.join(problems),
        )
    return VerdictEvaluation(verdict.status, citation, (), '')


__all__ = [
    'DEFAULT_TOP_K',
    'MIN_QUOTE_CHARS',
    'OCR_CONFIDENCE_MIN',
    'ModelVerdict',
    'QuoteResolution',
    'SourceFragment',
    'VerdictEvaluation',
    'build_citation',
    'evaluate_verdict',
    'lexical_retrieve_fragments',
    'parse_model_verdict',
    'parse_version_document',
    'parsed_full_text',
    'resolve_quote',
    'task_scope',
    'vector_retrieve_fragments',
]
