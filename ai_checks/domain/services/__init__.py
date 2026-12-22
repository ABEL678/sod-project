"""Публичный API доменных сервисов ИИ-контура (S-21).

Пакет выделен из монолитного ``ai_checks/domain/services.py``; все прежние
имена по-прежнему импортируются из ``ai_checks.domain.services``.
"""

from ._bbox import bbox_ratios_for_rotation, crop_finding_image
from ._common import logger
from ._documents import (
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    KB_CODE_PREFIX,
    TextChunk,
    extract_pages,
    split_into_chunks,
)
from ._export_docx import gip_report_docx
from ._export_fonts import _register_cyrillic_font
from ._export_pdf import gip_report_pdf, rag_report_pdf
from ._indexing import (
    index_document,
    index_project_document,
    reindex_document,
    reindex_project,
)
from ._knowledge import (
    KNOWLEDGE_DOC_TYPES,
    index_internal_document,
    knowledge_documents,
    remove_knowledge_document,
    upload_knowledge_document,
)
from ._rag import rag_answer
from ._rag_facts import (
    RAG_MATRIX_TASK_LINE_LIMIT,
    _matrix_task_lines_text,
)
from ._rag_sections import (
    RAG_NO_INFO_ANSWER,
    RAG_PROMPT_VERSION,
    RAG_REPORT_SECTIONS,
    _RAG_SECTION_HEADER_MAP,
    parse_rag_sections,
)
from ._reports import (
    GIP_REPORT_PROMPT_VERSION,
    ISSUE_GROUP_LABELS,
    ISSUE_GROUP_ORDER,
    ISSUE_STATUS_GROUPS,
    ISSUE_STATUS_LABELS,
    LLM_ERROR_SUMMARY,
    GipReportResult,
    _gip_report_context,
    _issue_group,
    _report_conclusions,
    _report_document_breakdown,
    _report_issues,
    _report_period,
    _report_rows,
    _report_title,
    _user_label,
    generate_gip_report,
)

__all__ = [
    'CHUNK_OVERLAP',
    'CHUNK_SIZE',
    'GIP_REPORT_PROMPT_VERSION',
    'GipReportResult',
    'ISSUE_GROUP_LABELS',
    'ISSUE_GROUP_ORDER',
    'ISSUE_STATUS_GROUPS',
    'ISSUE_STATUS_LABELS',
    'KB_CODE_PREFIX',
    'KNOWLEDGE_DOC_TYPES',
    'LLM_ERROR_SUMMARY',
    'RAG_MATRIX_TASK_LINE_LIMIT',
    'RAG_NO_INFO_ANSWER',
    'RAG_PROMPT_VERSION',
    'RAG_REPORT_SECTIONS',
    'TextChunk',
    'bbox_ratios_for_rotation',
    'crop_finding_image',
    'extract_pages',
    'generate_gip_report',
    'gip_report_docx',
    'gip_report_pdf',
    'index_document',
    'index_internal_document',
    'index_project_document',
    'knowledge_documents',
    'logger',
    'parse_rag_sections',
    'rag_answer',
    'rag_report_pdf',
    'reindex_document',
    'reindex_project',
    'remove_knowledge_document',
    'split_into_chunks',
    'upload_knowledge_document',
]
