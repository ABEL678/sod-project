"""XLSX: листы/строки/ячейки в детерминированном порядке; формулы не исполняются."""

from __future__ import annotations

import datetime as _dt
import io
import math
from dataclasses import replace
from decimal import Decimal

from ._types import (
    REASON_NO_TEXT,
    CorruptDocumentError,
    DocumentMetadata,
    DocumentSheet,
    ExtractedDocument,
    ParseStatus,
    SheetCell,
    SheetRow,
)


def _format_xlsx_value(value, data_type: str | None = None) -> tuple[str, str] | None:
    """(текст, тип) значения ячейки; None — пустая ячейка.

    Формулы сюда не попадают: книга открывается с data_only=True, берётся
    только закэшированное значение; без кэша значение None -> ячейка пустая.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return ('TRUE' if value else 'FALSE', 'boolean')
    if isinstance(value, _dt.datetime):
        return (value.isoformat(), 'datetime')
    if isinstance(value, _dt.date):
        return (value.isoformat(), 'date')
    if isinstance(value, _dt.time):
        return (value.isoformat(), 'time')
    if isinstance(value, _dt.timedelta):
        return (str(value), 'duration')
    if isinstance(value, int):
        return (str(value), 'number')
    if isinstance(value, (float, Decimal)):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return (str(value), 'number')
        if isinstance(value, float) and value.is_integer() and abs(value) < 1e16:
            return (str(int(value)), 'number')
        if isinstance(value, float):
            # repr даёт кратчайшую запись с round-trip точностью double —
            # без потери значащих цифр исходного числа из книги.
            return (repr(value), 'number')
        return (str(value), 'number')
    if isinstance(value, str):
        if value == '':
            return None
        return (value, 'error' if data_type == 'e' else 'string')
    return (str(value), 'string')


def parse_xlsx(data: bytes, metadata: DocumentMetadata) -> ExtractedDocument:
    try:
        from openpyxl import load_workbook
        from openpyxl.utils import get_column_letter
        workbook = load_workbook(
            io.BytesIO(data), read_only=True, data_only=True, keep_links=False,
        )
    except Exception as exc:  # noqa: BLE001 — библиотека -> typed ошибка
        raise CorruptDocumentError(f'Не удалось разобрать XLSX: {exc}') from exc

    sheets: list[DocumentSheet] = []
    try:
        for index, worksheet in enumerate(workbook.worksheets, start=1):
            # В read-only режиме размер листа берётся из файла; сброс заставляет
            # читать поток целиком, даже если dimension в файле устарел.
            reset_dimensions = getattr(worksheet, 'reset_dimensions', None)
            if callable(reset_dimensions):
                reset_dimensions()
            rows: list[SheetRow] = []
            for row_number, row in enumerate(
                worksheet.iter_rows(values_only=False), start=1,
            ):
                cells: list[SheetCell] = []
                for column, cell in enumerate(row, start=1):
                    formatted = _format_xlsx_value(
                        cell.value, getattr(cell, 'data_type', None),
                    )
                    if formatted is None:
                        continue
                    text, value_type = formatted
                    cells.append(SheetCell(
                        row=row_number, column=column,
                        coordinate=f'{get_column_letter(column)}{row_number}',
                        value=text, value_type=value_type,
                    ))
                if cells:
                    rows.append(SheetRow(row=row_number, cells=tuple(cells)))
            sheets.append(DocumentSheet(
                index=index,
                name=worksheet.title,
                state=getattr(worksheet, 'sheet_state', 'visible') or 'visible',
                rows=tuple(rows),
                text='\n'.join(row.text for row in rows),
            ))
    except Exception as exc:  # noqa: BLE001
        raise CorruptDocumentError(f'Не удалось прочитать листы XLSX: {exc}') from exc
    finally:
        workbook.close()

    metadata = replace(metadata, sheet_count=len(sheets))
    has_text = any(sheet.rows for sheet in sheets)
    if not has_text:
        return ExtractedDocument(
            format='xlsx', status=ParseStatus.INSUFFICIENT_DATA,
            reason_code=REASON_NO_TEXT,
            message='XLSX не содержит непустых ячеек на листах',
            metadata=metadata, sheets=tuple(sheets), has_text=False,
        )
    return ExtractedDocument(
        format='xlsx', status=ParseStatus.OK, reason_code=None, message=None,
        metadata=metadata, sheets=tuple(sheets), has_text=True,
    )
