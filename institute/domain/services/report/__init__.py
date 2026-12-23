"""Ведомость сверки (S-34, FR-15): сборка из четырёх частей + экспорт.

Публичный API:
- ``build_review_report(review_task_id, user, scope, *, document_id, project_id)``
  — собрать ``ReviewReport`` по задаче/документу/проекту (доступ S-19);
- ``export_report(report, format)`` — DOCX/XLSX/PDF → байты, Content-Type,
  безопасное имя файла (``ReportExport``);
- константы пустых состояний и формата (``*_EMPTY``, ``REPORT_FORMATS``).
"""

from .builder import (
    ReviewReport,
    TaskSection,
    UncheckedItem,
    build_review_report,
)
from .common import (
    DECISIONS_EMPTY,
    NO_ISSUE,
    NO_TASKS,
    REPORT_CONTENT_TYPES,
    REPORT_FORM_VERSION,
    REPORT_FORMATS,
    REPORT_TITLE,
    RESULTS_EMPTY,
    RUNS_EMPTY,
    STEPS_EMPTY,
    UNCHECKED_EMPTY,
)
from .exporter import (
    ReportExport,
    ReportFormatError,
    export_report,
    safe_report_filename,
)

__all__ = [
    'DECISIONS_EMPTY',
    'NO_ISSUE',
    'NO_TASKS',
    'REPORT_CONTENT_TYPES',
    'REPORT_FORMATS',
    'REPORT_FORM_VERSION',
    'REPORT_TITLE',
    'RESULTS_EMPTY',
    'RUNS_EMPTY',
    'ReportExport',
    'ReportFormatError',
    'ReviewReport',
    'STEPS_EMPTY',
    'TaskSection',
    'UNCHECKED_EMPTY',
    'UncheckedItem',
    'build_review_report',
    'export_report',
    'safe_report_filename',
]
