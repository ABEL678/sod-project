"""S-18a: детерминированные парсеры DOCX/XLSX и отказ для сканов PDF."""

from __future__ import annotations

import hashlib
import io
import tempfile
import zipfile
from datetime import date
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from ai_checks import document_parsers as parsers
from ai_checks.document_parsers import (
    CorruptDocumentError,
    DocumentReadError,
    DocumentTooLargeError,
    EmptyDocumentError,
    EncryptedDocumentError,
    FormatMismatchError,
    InsufficientTextError,
    ParseStatus,
    UnsafeDocumentError,
    UnsupportedFormatError,
    parse_document,
    require_text,
)
from ai_checks.tests.pdfgen import make_pdf_bytes, make_pdf_pages

MIME_DOCX = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
MIME_XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def _make_docx(*, with_page_break: bool = False) -> bytes:
    from docx import Document
    from docx.enum.text import WD_BREAK

    document = Document()
    document.add_heading('Раздел 1', level=1)
    document.add_paragraph('Первый абзац')
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = 'A1'
    table.cell(0, 1).text = 'B1'
    table.cell(1, 0).text = 'A2'
    table.cell(1, 1).text = 'B2'
    document.add_paragraph('После таблицы')
    document.add_heading('Раздел 2', level=2)
    document.add_paragraph('Второй абзац')
    if with_page_break:
        break_paragraph = document.add_paragraph()
        break_paragraph.add_run().add_break(WD_BREAK.PAGE)
        document.add_paragraph('Третий абзац')
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _make_empty_docx() -> bytes:
    from docx import Document

    buffer = io.BytesIO()
    Document().save(buffer)
    return buffer.getvalue()


def _make_xlsx() -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    first = workbook.active
    first.title = 'Первый'
    first['A1'] = 'Наименование'
    first['B1'] = 'Кол-во'
    first['A2'] = 'Шов'
    first['B2'] = 2
    first['A3'] = 'Арматура'
    first['B3'] = 2.5
    first['C3'] = date(2026, 1, 15)
    second = workbook.create_sheet('Второй')
    second['B2'] = '=1+1'  # формула без кэша: не вычисляется и не попадает в текст
    second['C3'] = 'Текст'
    second['D3'] = True
    second['E4'] = '#DIV/0!'
    second['E4'].data_type = 'e'
    second['F4'] = '#1 обычная строка'
    workbook.create_sheet('Пустой')
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _make_empty_xlsx() -> bytes:
    from openpyxl import Workbook

    buffer = io.BytesIO()
    Workbook().save(buffer)
    return buffer.getvalue()


def _rebuild_zip_with_extra(data: bytes, extra_name: str, extra: bytes) -> bytes:
    source = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            target.writestr(info.filename, source.read(info.filename))
        target.writestr(extra_name, extra)
    return out.getvalue()


class DocxParserTests(SimpleTestCase):
    def test_sections_blocks_tables_order_and_metadata(self):
        data = _make_docx()
        result = parse_document(data, filename='sample.docx')
        self.assertEqual(result.format, 'docx')
        self.assertEqual(result.status, ParseStatus.OK)
        self.assertTrue(result.has_text)
        self.assertIsNone(result.ocr_confidence)
        self.assertIsNone(result.reason_code)
        self.assertEqual(result.metadata.filename, 'sample.docx')
        self.assertEqual(result.metadata.mime_type, MIME_DOCX)
        self.assertEqual(result.metadata.size_bytes, len(data))
        self.assertEqual(
            result.metadata.sha256, hashlib.sha256(data).hexdigest(),
        )
        self.assertIsNone(result.metadata.page_count)
        self.assertEqual(result.sheets, ())

        self.assertEqual(len(result.sections), 2)
        first, second = result.sections
        self.assertEqual((first.index, first.title, first.heading_level),
                         (1, 'Раздел 1', 1))
        self.assertEqual(
            [b.kind for b in first.blocks],
            ['paragraph', 'paragraph', 'table', 'paragraph'],
        )
        self.assertEqual(
            [b.text for b in first.blocks],
            ['Раздел 1', 'Первый абзац', 'A1\tB1\nA2\tB2', 'После таблицы'],
        )
        self.assertEqual([b.order for b in first.blocks], [0, 1, 2, 3])
        self.assertEqual(first.blocks[0].style, 'Heading 1')
        self.assertEqual(first.blocks[0].heading_level, 1)
        self.assertIsNone(first.blocks[1].heading_level)
        table_block = first.blocks[2]
        self.assertEqual(table_block.rows, (('A1', 'B1'), ('A2', 'B2')))
        self.assertIsNone(table_block.heading_level)
        # без разрывов страниц страницы не выдумываются
        self.assertEqual(result.pages, ())
        self.assertTrue(all(b.page is None for b in first.blocks))
        self.assertIsNone(first.page_from)
        self.assertIsNone(first.page_to)
        self.assertEqual(
            first.text, 'Раздел 1\nПервый абзац\nA1\tB1\nA2\tB2\nПосле таблицы',
        )

        self.assertEqual((second.index, second.title, second.heading_level),
                         (2, 'Раздел 2', 2))
        self.assertEqual([b.kind for b in second.blocks],
                         ['paragraph', 'paragraph'])
        self.assertEqual([b.text for b in second.blocks],
                         ['Раздел 2', 'Второй абзац'])
        self.assertEqual([b.order for b in second.blocks], [4, 5])
        self.assertEqual(second.blocks[0].style, 'Heading 2')
        self.assertEqual(
            result.full_text(),
            '\n'.join([first.text, second.text]),
        )

    def test_explicit_page_break_assigns_pages(self):
        data = _make_docx(with_page_break=True)
        result = parse_document(data, filename='pages.docx')
        self.assertEqual(result.status, ParseStatus.OK)
        self.assertEqual(len(result.pages), 2)
        page1, page2 = result.pages
        self.assertEqual((page1.number, page2.number), (1, 2))
        self.assertTrue(page1.has_text)
        self.assertTrue(page2.has_text)
        self.assertIsNone(page1.ocr_confidence)
        self.assertIsNone(page2.ocr_confidence)
        self.assertIn('Первый абзац', page1.text)
        self.assertIn('A1\tB1', page1.text)
        self.assertIn('Второй абзац', page1.text)
        self.assertNotIn('Третий абзац', page1.text)
        self.assertEqual(page2.text, 'Третий абзац')
        self.assertIsNone(result.metadata.page_count)

        second = result.sections[1]
        self.assertEqual(second.title, 'Раздел 2')
        pages = {b.text: b.page for b in second.blocks}
        self.assertEqual(pages['Раздел 2'], 1)
        self.assertEqual(pages['Второй абзац'], 1)
        self.assertEqual(pages['Третий абзац'], 2)
        self.assertEqual((second.page_from, second.page_to), (1, 2))
        self.assertEqual((result.sections[0].page_from,
                          result.sections[0].page_to), (1, 1))

    def test_page_break_before_assigns_next_page(self):
        from docx import Document

        document = Document()
        document.add_paragraph('Первая')
        second = document.add_paragraph('Вторая')
        second.paragraph_format.page_break_before = True
        buffer = io.BytesIO()
        document.save(buffer)
        result = parse_document(buffer.getvalue(), filename='before.docx')
        self.assertEqual(result.status, ParseStatus.OK)
        blocks = result.sections[0].blocks
        self.assertEqual([(b.text, b.page) for b in blocks],
                         [('Первая', 1), ('Вторая', 2)])
        self.assertEqual([p.number for p in result.pages], [1, 2])
        self.assertEqual([p.text for p in result.pages], ['Первая', 'Вторая'])

    def test_last_rendered_page_break_marker_splits_paragraph(self):
        from docx import Document
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls

        document = Document()
        paragraph = document.add_paragraph()
        paragraph.add_run('Часть первая')
        marker = paragraph.add_run()
        marker._r.append(parse_xml(f'<w:lastRenderedPageBreak {nsdecls("w")}/>'))
        paragraph.add_run('Часть вторая')
        buffer = io.BytesIO()
        document.save(buffer)
        result = parse_document(buffer.getvalue(), filename='rendered.docx')
        blocks = result.sections[0].blocks
        self.assertEqual([(b.text, b.page) for b in blocks],
                         [('Часть первая', 1), ('Часть вторая', 2)])
        self.assertEqual([p.text for p in result.pages],
                         ['Часть первая', 'Часть вторая'])

    def test_empty_docx_is_insufficient_not_success(self):
        result = parse_document(_make_empty_docx(), filename='empty.docx')
        self.assertEqual(result.status, ParseStatus.INSUFFICIENT_DATA)
        self.assertEqual(result.reason_code, 'no_text')
        self.assertFalse(result.has_text)
        self.assertEqual(result.sections, ())
        self.assertIsNone(result.ocr_confidence)
        with self.assertRaises(InsufficientTextError) as ctx:
            require_text(result)
        self.assertEqual(ctx.exception.reason_code, 'no_text')


class XlsxParserTests(SimpleTestCase):
    def test_sheets_rows_cells_order_and_types(self):
        data = _make_xlsx()
        result = parse_document(data, filename='sample.xlsx')
        self.assertEqual(result.format, 'xlsx')
        self.assertEqual(result.status, ParseStatus.OK)
        self.assertTrue(result.has_text)
        self.assertIsNone(result.ocr_confidence)
        self.assertIsNone(result.metadata.page_count)
        self.assertEqual(result.metadata.sheet_count, 3)
        self.assertEqual(result.metadata.mime_type, MIME_XLSX)
        self.assertEqual(result.metadata.filename, 'sample.xlsx')
        self.assertEqual(result.pages, ())
        self.assertEqual(result.sections, ())

        self.assertEqual([s.name for s in result.sheets],
                         ['Первый', 'Второй', 'Пустой'])
        self.assertEqual([s.index for s in result.sheets], [1, 2, 3])
        self.assertTrue(all(s.state == 'visible' for s in result.sheets))

        first = result.sheets[0]
        self.assertEqual([r.row for r in first.rows], [1, 2, 3])
        self.assertEqual([c.coordinate for c in first.rows[0].cells],
                         ['A1', 'B1'])
        self.assertEqual([c.value for c in first.rows[0].cells],
                         ['Наименование', 'Кол-во'])
        self.assertEqual([c.value_type for c in first.rows[0].cells],
                         ['string', 'string'])
        self.assertEqual(first.rows[1].cells[0].coordinate, 'A2')
        self.assertEqual(first.rows[1].cells[1].coordinate, 'B2')
        self.assertEqual(first.rows[1].cells[1].value, '2')
        self.assertEqual(first.rows[1].cells[1].value_type, 'number')
        third_row = first.rows[2]
        self.assertEqual([c.coordinate for c in third_row.cells],
                         ['A3', 'B3', 'C3'])
        self.assertEqual([c.value for c in third_row.cells],
                         ['Арматура', '2.5', '2026-01-15T00:00:00'])
        self.assertEqual([c.value_type for c in third_row.cells],
                         ['string', 'number', 'datetime'])
        self.assertEqual([c.row for c in third_row.cells], [3, 3, 3])
        self.assertEqual([c.column for c in third_row.cells], [1, 2, 3])
        self.assertEqual(
            first.text,
            'Наименование\tКол-во\nШов\t2\n'
            'Арматура\t2.5\t2026-01-15T00:00:00',
        )

        # формула =1+1 без кэша не исполняется и не превращается в текст
        second = result.sheets[1]
        self.assertEqual([r.row for r in second.rows], [3, 4])
        self.assertEqual([c.coordinate for c in second.rows[0].cells],
                         ['C3', 'D3'])
        self.assertEqual([c.value for c in second.rows[0].cells],
                         ['Текст', 'TRUE'])
        self.assertEqual([c.value_type for c in second.rows[0].cells],
                         ['string', 'boolean'])
        self.assertEqual([c.coordinate for c in second.rows[1].cells],
                         ['E4', 'F4'])
        self.assertEqual([c.value for c in second.rows[1].cells],
                         ['#DIV/0!', '#1 обычная строка'])
        self.assertEqual([c.value_type for c in second.rows[1].cells],
                         ['error', 'string'])
        self.assertEqual(second.text, 'Текст\tTRUE\n#DIV/0!\t#1 обычная строка')

        self.assertEqual(result.sheets[2].rows, ())
        self.assertEqual(result.sheets[2].text, '')
        self.assertEqual(result.full_text(),
                         '\n'.join([first.text, second.text]))

    def test_empty_xlsx_is_insufficient_not_success(self):
        result = parse_document(_make_empty_xlsx(), filename='empty.xlsx')
        self.assertEqual(result.status, ParseStatus.INSUFFICIENT_DATA)
        self.assertEqual(result.reason_code, 'no_text')
        self.assertFalse(result.has_text)
        self.assertEqual(result.metadata.sheet_count, 1)
        with self.assertRaises(InsufficientTextError):
            require_text(result)


class PdfParserTests(SimpleTestCase):
    def test_text_pdf_pages(self):
        data = make_pdf_pages(page_items=[
            {'texts': [('Первая страница', 12, (50, 60))]},
            {'texts': [('Вторая страница', 12, (50, 60))]},
        ])
        result = parse_document(data, filename='text.pdf')
        self.assertEqual(result.format, 'pdf')
        self.assertEqual(result.status, ParseStatus.OK)
        self.assertTrue(result.has_text)
        self.assertEqual(result.metadata.page_count, 2)
        self.assertEqual(result.metadata.mime_type, 'application/pdf')
        self.assertEqual(result.sections, ())
        self.assertEqual(result.sheets, ())
        self.assertEqual([p.number for p in result.pages], [1, 2])
        self.assertIn('Первая страница', result.pages[0].text)
        self.assertNotIn('Вторая страница', result.pages[0].text)
        self.assertIn('Вторая страница', result.pages[1].text)
        self.assertTrue(all(p.has_text for p in result.pages))
        self.assertTrue(all(p.ocr_confidence is None for p in result.pages))
        self.assertIsNone(result.ocr_confidence)
        self.assertEqual(require_text(result), result)

    def test_mixed_pdf_keeps_empty_page_flag(self):
        data = make_pdf_pages(page_items=[
            {'texts': [('Текст', 12, (50, 60))]},
            {'rects': [(10, 10, 100, 100)]},
        ])
        result = parse_document(data)
        self.assertEqual(result.status, ParseStatus.OK)
        self.assertEqual(len(result.pages), 2)
        self.assertTrue(result.pages[0].has_text)
        self.assertFalse(result.pages[1].has_text)
        self.assertIsNone(result.pages[1].ocr_confidence)
        self.assertIsNone(result.metadata.filename)

    def test_scan_pdf_without_text_layer_is_refusal(self):
        data = make_pdf_bytes(rects=[(10, 10, 100, 100)])
        result = parse_document(data, filename='scan.pdf')
        self.assertEqual(result.status, ParseStatus.INSUFFICIENT_DATA)
        self.assertTrue(result.is_insufficient)
        self.assertEqual(result.reason_code, 'no_text_layer')
        self.assertFalse(result.has_text)
        self.assertEqual(len(result.pages), 1)
        self.assertFalse(result.pages[0].has_text)
        self.assertEqual(result.pages[0].text.strip(), '')
        self.assertIsNone(result.ocr_confidence)
        self.assertEqual(result.metadata.page_count, 1)
        self.assertEqual(result.full_text(), '')
        with self.assertRaises(InsufficientTextError) as ctx:
            require_text(result)
        self.assertEqual(ctx.exception.reason_code, 'no_text_layer')

    def test_encrypted_pdf_is_explicit_error(self):
        from reportlab.lib import pdfencrypt
        from reportlab.pdfgen import canvas as rl_canvas

        buffer = io.BytesIO()
        encrypt = pdfencrypt.StandardEncryption('secret', canPrint=1)
        canvas = rl_canvas.Canvas(buffer, encrypt=encrypt)
        canvas.drawString(50, 700, 'secret text')
        canvas.save()
        with self.assertRaises(EncryptedDocumentError) as ctx:
            parse_document(buffer.getvalue(), filename='locked.pdf')
        self.assertIn('парол', str(ctx.exception))

    def test_existing_extract_pages_still_works(self):
        from ai_checks.domain.services import extract_pages

        data = make_pdf_pages(page_items=[
            {'texts': [('Старый путь', 12, (50, 60))]},
        ])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'legacy.pdf'
            path.write_bytes(data)
            pages = extract_pages(str(path))
        self.assertEqual(len(pages), 1)
        self.assertIn('Старый путь', pages[0])

    def test_extract_pages_from_xlsx(self):
        """XLSX (например, ВОР): текст из листов через document_parsers."""
        from ai_checks.domain.services import extract_pages

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'ВОР-ВК.xlsx'
            path.write_bytes(_make_xlsx())
            pages = extract_pages(str(path))
        self.assertGreaterEqual(len(pages), 1)
        joined = '\n'.join(pages)
        self.assertIn('Наименование', joined)
        self.assertIn('Шов', joined)

    def test_extract_pages_from_docx(self):
        """DOCX: текст параграфов через document_parsers."""
        from ai_checks.domain.services import extract_pages

        data = _make_docx()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'std.docx'
            path.write_bytes(data)
            pages = extract_pages(str(path))
        self.assertEqual(len(pages), 1)
        self.assertIn('Первый абзац', pages[0])


class ParserErrorTests(SimpleTestCase):
    def test_empty_bytes_and_empty_file(self):
        with self.assertRaises(EmptyDocumentError) as ctx:
            parse_document(b'', filename='empty.pdf')
        self.assertIn('0 байт', str(ctx.exception))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'zero.xlsx'
            path.write_bytes(b'')
            with self.assertRaises(EmptyDocumentError):
                parse_document(path)

    def test_missing_path_is_typed_error(self):
        missing = str(Path(tempfile.gettempdir()) / 'no-such-dir-xyz' / 'a.pdf')
        with self.assertRaises(DocumentReadError) as ctx:
            parse_document(missing)
        self.assertIn('a.pdf', str(ctx.exception))

    def test_text_mode_stream_is_rejected(self):
        with self.assertRaises(DocumentReadError):
            parse_document(io.StringIO('not binary'))

    def test_garbage_with_supported_extension_is_corrupt(self):
        with self.assertRaises(CorruptDocumentError) as ctx:
            parse_document(b'this is not a pdf at all', filename='broken.pdf')
        self.assertIn('.pdf', str(ctx.exception))

    def test_truncated_zip_is_corrupt(self):
        with self.assertRaises(CorruptDocumentError):
            parse_document(b'PK\x03\x04' + b'junk' * 20, filename='broken.docx')

    def test_unsupported_format(self):
        with self.assertRaises(UnsupportedFormatError):
            parse_document(b'plain text', filename='notes.txt')
        with self.assertRaises(CorruptDocumentError):
            parse_document(b'PK\x03\x04junk')
        with self.assertRaises(UnsupportedFormatError):
            parse_document(b'plain text')

    def test_zip_without_known_parts_is_unsupported(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr('hello.txt', 'hello')
        with self.assertRaises(UnsupportedFormatError):
            parse_document(buffer.getvalue(), filename='archive.zip')

    def test_extension_and_mime_mismatch(self):
        docx_bytes = _make_docx()
        with self.assertRaises(FormatMismatchError):
            parse_document(docx_bytes, filename='wrong.pdf')
        with self.assertRaises(FormatMismatchError):
            parse_document(docx_bytes, filename='ok.docx', mime_type=MIME_XLSX)
        with self.assertRaises(FormatMismatchError):
            parse_document(
                make_pdf_bytes(texts=[('x', 10, (20, 40))]),
                filename='ok.pdf', mime_type=MIME_DOCX,
            )
        # совпадающие подсказки (с параметром charset у MIME) допустимы
        result = parse_document(
            docx_bytes, filename='ok.docx',
            mime_type=MIME_DOCX + '; charset=binary',
        )
        self.assertEqual(result.format, 'docx')

    def test_file_like_binary_stream(self):
        data = _make_docx()
        result = parse_document(io.BytesIO(data), filename='stream.docx')
        self.assertEqual(result.format, 'docx')
        self.assertEqual(result.metadata.size_bytes, len(data))

    def test_path_source_uses_file_name(self):
        data = _make_xlsx()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'book.xlsx'
            path.write_bytes(data)
            result = parse_document(path)
        self.assertEqual(result.metadata.filename, 'book.xlsx')
        self.assertEqual(result.sheets[0].name, 'Первый')


class ParserSecurityTests(SimpleTestCase):
    def test_raw_file_size_limit(self):
        data = _make_docx()
        with mock.patch.object(parsers, 'MAX_FILE_SIZE', 100):
            with self.assertRaises(DocumentTooLargeError):
                parse_document(data, filename='a.docx')

    def test_zip_entries_limit(self):
        with mock.patch.object(parsers, 'MAX_ZIP_ENTRIES', 1):
            with self.assertRaises(DocumentTooLargeError):
                parse_document(_make_docx(), filename='a.docx')

    def test_zip_uncompressed_total_limit(self):
        with mock.patch.object(parsers, 'MAX_ZIP_UNCOMPRESSED_SIZE', 10):
            with self.assertRaises(DocumentTooLargeError):
                parse_document(_make_docx(), filename='a.docx')

    def test_zip_entry_size_limit(self):
        with mock.patch.object(parsers, 'MAX_ZIP_ENTRY_SIZE', 10):
            with self.assertRaises(DocumentTooLargeError):
                parse_document(_make_docx(), filename='a.docx')

    def test_zip_high_compression_ratio_rejected(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('[Content_Types].xml', '<Types/>')
            archive.writestr('word/document.xml', b'0' * (2 * 1024 * 1024))
        with self.assertRaises(UnsafeDocumentError) as ctx:
            parse_document(buffer.getvalue(), filename='bomb.docx')
        self.assertIn('сжатие', str(ctx.exception))

    def test_zip_path_traversal_rejected(self):
        data = _rebuild_zip_with_extra(_make_docx(), '../evil.txt', b'evil')
        with self.assertRaises(UnsafeDocumentError):
            parse_document(data, filename='evil.docx')
        data = _rebuild_zip_with_extra(_make_docx(), '/abs/evil.txt', b'evil')
        with self.assertRaises(UnsafeDocumentError):
            parse_document(data, filename='evil.docx')


# Регрессии по ревью (w:sdt, лимиты ZIP, точность XLSX, шифрование) —
# импортируются, чтобы запуск ai_checks.tests.test_document_parsers покрывал их.
from ai_checks.tests.test_document_parsers_hardening import (  # noqa: E402,F401
    DocxWrapperTests,
    EncryptedOoxmlTests,
    PdfNoPagesTests,
    XlsxPrecisionAndCacheTests,
    ZipLimitTests,
)
