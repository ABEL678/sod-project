"""Диспетчер экспорта ведомости сверки (S-34, FR-15): DOCX/XLSX/PDF."""

from __future__ import annotations

import re
from dataclasses import dataclass

from django.utils import timezone

from .common import REPORT_CONTENT_TYPES, REPORT_FORMATS
from .export_docx import report_docx
from .export_pdf import report_pdf
from .export_xlsx import report_xlsx

_EXPORTERS = {
    'docx': report_docx,
    'xlsx': report_xlsx,
    'pdf': report_pdf,
}
_SAFE_FILENAME_RE = re.compile(r'[^A-Za-z0-9_.-]')
_ALLOWED_SCOPE = ('task', 'document', 'project')


class ReportFormatError(ValueError):
    """Неизвестный формат экспорта ведомости."""


@dataclass(frozen=True)
class ReportExport:
    """Готовый файл ведомости: содержимое, Content-Type, безопасное имя."""

    content: bytes
    content_type: str
    filename: str
    format: str


def safe_report_filename(report, fmt: str) -> str:
    """Безопасное ASCII-имя файла: только [A-Za-z0-9_.-], без путей и кавычек."""
    if fmt not in REPORT_FORMATS:
        raise ReportFormatError(f'Неизвестный формат экспорта: {fmt!r}.')
    generated = report.generated_at
    if timezone.is_aware(generated):
        generated = timezone.localtime(generated)
    scope = report.scope if report.scope in _ALLOWED_SCOPE else 'report'
    stamp = generated.strftime('%Y%m%d_%H%M')
    raw = f'review_report_{scope}_{int(report.scope_id)}_{stamp}.{fmt}'
    return _SAFE_FILENAME_RE.sub('_', raw)


def export_report(report, format: str) -> ReportExport:  # noqa: A002
    """Экспортировать ведомость в DOCX/XLSX/PDF; вернуть байты и метаданные.

    Исключение ``ReportFormatError`` — формат не из ``docx/xlsx/pdf``.
    """
    fmt = (format or '').strip().lower()
    if fmt not in REPORT_FORMATS:
        raise ReportFormatError(f'Неизвестный формат экспорта: {format!r}.')
    content = _EXPORTERS[fmt](report)
    return ReportExport(
        content=content,
        content_type=REPORT_CONTENT_TYPES[fmt],
        filename=safe_report_filename(report, fmt),
        format=fmt,
    )
