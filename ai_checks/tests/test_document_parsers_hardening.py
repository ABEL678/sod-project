"""S-18a: регрессии по ревью — обёртки DOCX, лимиты ZIP, точность XLSX, шифрование."""

from __future__ import annotations

import io
import zipfile
from unittest import mock

from django.test import SimpleTestCase

from ai_checks import document_parsers as parsers
from ai_checks.document_parsers import (
    CorruptDocumentError,
    DocumentMetadata,
    DocumentTooLargeError,
    EncryptedDocumentError,
    InsufficientTextError,
    ParseStatus,
    UnsafeDocumentError,
    parse_document,
    require_text,
)

_W_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _append_body_xml(document, xml: str) -> None:
    from docx.oxml import parse_xml
    from docx.oxml.ns import qn

    body = document.element.body
    element = parse_xml(xml)
    sect_pr = body.find(qn('w:sectPr'))
    if sect_pr is not None:
        sect_pr.addprevious(element)
    else:
        body.append(element)


def _w_p(text: str) -> str:
    return f'<w:p><w:r><w:t>{text}</w:t></w:r></w:p>'


def _w_tbl(text: str) -> str:
    return (
        '<w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="2000"/></w:tblGrid>'
        '<w:tr><w:tc><w:tcPr/>'
        f'<w:p><w:r><w:t>{text}</w:t></w:r></w:p>'
        '</w:tc></w:tr></w:tbl>'
    )


def _w_sdt(content: str) -> str:
    return (
        f'<w:sdt {_W_NS}><w:sdtPr/><w:sdtContent>{content}'
        '</w:sdtContent></w:sdt>'
    )


def _save_docx(document) -> bytes:
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _make_simple_docx() -> bytes:
    from docx import Document

    document = Document()
    document.add_paragraph('Простой абзац')
    return _save_docx(document)


def _replace_zip_part(data: bytes, part_name: str, content: bytes) -> bytes:
    source = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            target.writestr(
                info.filename,
                content if info.filename == part_name else source.read(info.filename),
            )
    return out.getvalue()


def _shrinking_zipfile_class():
    """Обёртка ZipFile, занижающая file_size в заголовках до 0 (для теста actual read)."""
    real_zip_file = zipfile.ZipFile

    class _Info:
        def __init__(self, info):
            self.filename = info.filename
            self.file_size = 0
            self.compress_size = info.compress_size
            self.flag_bits = info.flag_bits

        def is_dir(self):
            return self.filename.endswith('/')

    class _ZipFile:
        def __init__(self, *args, **kwargs):
            self._archive = real_zip_file(*args, **kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self._archive.close()
            return False

        def infolist(self):
            return [_Info(info) for info in self._archive.infolist()]

        def open(self, info, *args, **kwargs):
            real_info = next(
                item for item in self._archive.infolist()
                if item.filename == info.filename
            )
            return self._archive.open(real_info, *args, **kwargs)

    return _ZipFile


class DocxWrapperTests(SimpleTestCase):
    def _blocks(self, data: bytes):
        result = parse_document(data, filename='wrapped.docx')
        self.assertEqual(result.status, ParseStatus.OK)
        self.assertEqual(len(result.sections), 1)
        return result, result.sections[0].blocks

    def test_sdt_with_paragraph_and_table_keeps_order(self):
        from docx import Document

        document = Document()
        document.add_paragraph('Before')
        _append_body_xml(
            document,
            _w_sdt(_w_p('InsideControl') + _w_tbl('CellInControl')),
        )
        document.add_paragraph('After')
        result, blocks = self._blocks(_save_docx(document))
        self.assertEqual(
            [(b.kind, b.text) for b in blocks],
            [
                ('paragraph', 'Before'),
                ('paragraph', 'InsideControl'),
                ('table', 'CellInControl'),
                ('paragraph', 'After'),
            ],
        )
        self.assertEqual(blocks[2].rows, (('CellInControl',),))
        self.assertEqual([b.order for b in blocks], [0, 1, 2, 3])
        self.assertEqual(
            result.full_text(),
            'Before\nInsideControl\nCellInControl\nAfter',
        )

    def test_nested_sdt_keeps_order_and_inner_table(self):
        from docx import Document

        document = Document()
        document.add_paragraph('Before')
        _append_body_xml(
            document,
            _w_sdt(
                _w_p('Outer')
                + _w_sdt(_w_p('Inner') + _w_tbl('DeepCell'))
                + _w_p('Tail')
            ),
        )
        document.add_paragraph('After')
        _, blocks = self._blocks(_save_docx(document))
        self.assertEqual(
            [(b.kind, b.text) for b in blocks],
            [
                ('paragraph', 'Before'),
                ('paragraph', 'Outer'),
                ('paragraph', 'Inner'),
                ('table', 'DeepCell'),
                ('paragraph', 'Tail'),
                ('paragraph', 'After'),
            ],
        )

    def test_sdt_wrapping_table_only(self):
        from docx import Document

        document = Document()
        document.add_paragraph('Before')
        _append_body_xml(document, _w_sdt(_w_tbl('OnlyCell')))
        document.add_paragraph('After')
        _, blocks = self._blocks(_save_docx(document))
        self.assertEqual(
            [(b.kind, b.text) for b in blocks],
            [
                ('paragraph', 'Before'),
                ('table', 'OnlyCell'),
                ('paragraph', 'After'),
            ],
        )
        self.assertEqual(blocks[1].rows, (('OnlyCell',),))

    def test_smart_tag_and_custom_xml_wrappers(self):
        from docx import Document

        document = Document()
        document.add_paragraph('Start')
        _append_body_xml(
            document,
            f'<w:smartTag {_W_NS}>{_w_p("SmartText")}</w:smartTag>',
        )
        _append_body_xml(
            document,
            f'<w:customXml {_W_NS}>'
            f'{_w_p("CustomText")}{_w_tbl("CustomCell")}'
            f'</w:customXml>',
        )
        document.add_paragraph('End')
        _, blocks = self._blocks(_save_docx(document))
        self.assertEqual(
            [(b.kind, b.text) for b in blocks],
            [
                ('paragraph', 'Start'),
                ('paragraph', 'SmartText'),
                ('paragraph', 'CustomText'),
                ('table', 'CustomCell'),
                ('paragraph', 'End'),
            ],
        )

    def test_empty_sdt_is_skipped(self):
        from docx import Document

        document = Document()
        document.add_paragraph('Before')
        _append_body_xml(
            document,
            f'<w:sdt {_W_NS}><w:sdtPr/><w:sdtContent/></w:sdt>',
        )
        _append_body_xml(document, f'<w:sdt {_W_NS}><w:sdtPr/></w:sdt>')
        document.add_paragraph('After')
        _, blocks = self._blocks(_save_docx(document))
        self.assertEqual(
            [(b.kind, b.text) for b in blocks],
            [('paragraph', 'Before'), ('paragraph', 'After')],
        )

    def test_sdt_inside_table_cell(self):
        from docx import Document

        document = Document()
        document.add_paragraph('Before')
        table = (
            f'<w:tbl {_W_NS}>'
            '<w:tblPr/><w:tblGrid><w:gridCol w:w="2000"/></w:tblGrid>'
            '<w:tr><w:tc><w:tcPr/>'
            f'{_w_sdt(_w_p("CellViaSdt"))}'
            '</w:tc></w:tr></w:tbl>'
        )
        _append_body_xml(document, table)
        _, blocks = self._blocks(_save_docx(document))
        self.assertEqual(blocks[1].kind, 'table')
        self.assertEqual(blocks[1].rows, (('CellViaSdt',),))

    def test_docx_without_page_breaks_contract(self):
        result = parse_document(_make_simple_docx(), filename='nobreaks.docx')
        self.assertEqual(result.status, ParseStatus.OK)
        self.assertIsNone(result.reason_code)
        self.assertEqual(result.pages, ())
        self.assertIsNone(result.metadata.page_count)
        blocks = result.sections[0].blocks
        self.assertTrue(all(block.page is None for block in blocks))
        self.assertEqual(
            (result.sections[0].page_from, result.sections[0].page_to),
            (None, None),
        )
        self.assertEqual(require_text(result), result)


class PdfNoPagesTests(SimpleTestCase):
    def test_zero_page_pdf_reports_no_pages(self):
        from ai_checks.document_parsers import _pdf

        class _EmptyPdf:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def __len__(self):
                return 0

        metadata = DocumentMetadata(
            format='pdf', filename='zero.pdf', mime_type='application/pdf',
            size_bytes=1, sha256='0' * 64, page_count=None, sheet_count=None,
        )
        with mock.patch.object(
            _pdf.pdfium_tools, 'open_pdf', return_value=_EmptyPdf(),
        ):
            result = _pdf.parse_pdf(b'%PDF-', metadata)
        self.assertEqual(result.status, ParseStatus.INSUFFICIENT_DATA)
        self.assertEqual(result.reason_code, 'no_pages')
        self.assertEqual(result.pages, ())
        self.assertEqual(result.metadata.page_count, 0)
        self.assertFalse(result.has_text)
        with self.assertRaises(InsufficientTextError) as ctx:
            require_text(result)
        self.assertEqual(ctx.exception.reason_code, 'no_pages')


class XlsxPrecisionAndCacheTests(SimpleTestCase):
    def _sheet_xml(self, rows_xml: str) -> bytes:
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/'
            'spreadsheetml/2006/main"><sheetData>'
            f'{rows_xml}</sheetData></worksheet>'
        ).encode('utf-8')

    def _workbook_with_sheet_xml(self, rows_xml: str) -> bytes:
        from openpyxl import Workbook

        workbook = Workbook()
        workbook.active['A1'] = 'placeholder'
        buffer = io.BytesIO()
        workbook.save(buffer)
        return _replace_zip_part(
            buffer.getvalue(),
            'xl/worksheets/sheet1.xml',
            self._sheet_xml(rows_xml),
        )

    def test_numbers_round_trip_without_precision_loss(self):
        data = self._workbook_with_sheet_xml(
            '<row r="1">'
            '<c r="A1"><v>0.12345678901234567</v></c>'
            '<c r="B1"><v>1234567890.1234567</v></c>'
            '<c r="C1"><v>9007199254740993</v></c>'
            '</row>'
            '<row r="2">'
            '<c r="A2"><v>123456789012345678901234567890</v></c>'
            '</row>',
        )
        result = parse_document(data, filename='precision.xlsx')
        cells = [cell for row in result.sheets[0].rows for cell in row.cells]
        self.assertEqual(
            [c.value for c in cells],
            [
                '0.12345678901234566',
                '1234567890.1234567',
                '9007199254740993',
                '123456789012345678901234567890',
            ],
        )
        self.assertEqual([c.value_type for c in cells], ['number'] * 4)
        # format(value, '.15g') терял бы значащие цифры
        self.assertNotEqual(
            cells[0].value, format(0.12345678901234567, '.15g'),
        )
        self.assertNotEqual(
            cells[1].value, format(1234567890.1234567, '.15g'),
        )

    def test_formula_cache_used_not_executed_and_inline_str(self):
        data = self._workbook_with_sheet_xml(
            '<row r="1">'
            '<c r="A1"><f>1+1</f><v>999</v></c>'
            '<c r="B1"><f>17*23</f><v>391</v></c>'
            '<c r="C1" t="inlineStr"><is><t>InlineText</t></is></c>'
            '</row>',
        )
        result = parse_document(data, filename='cache.xlsx')
        self.assertEqual(result.status, ParseStatus.OK)
        cells = [cell for row in result.sheets[0].rows for cell in row.cells]
        self.assertEqual(
            [(c.coordinate, c.value, c.value_type) for c in cells],
            [
                ('A1', '999', 'number'),
                ('B1', '391', 'number'),
                ('C1', 'InlineText', 'string'),
            ],
        )
        self.assertNotIn('1+1', result.full_text())
        self.assertNotIn('17*23', result.full_text())
        # значение взято из кэша, а не вычислено формулой (1+1 != 999)
        self.assertNotEqual(cells[0].value, '2')


class EncryptedOoxmlTests(SimpleTestCase):
    def test_encrypted_ooxml_ole_signature_is_encrypted_error(self):
        payload = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + b'\x00' * 512
        for filename in ('locked.docx', 'locked.xlsx'):
            with self.assertRaises(EncryptedDocumentError) as ctx:
                parse_document(payload, filename=filename)
            self.assertIn('парол', str(ctx.exception))
        with self.assertRaises(CorruptDocumentError):
            parse_document(payload, filename='locked.pdf')


class ZipLimitTests(SimpleTestCase):
    def test_entry_count_rejected_without_namelist(self):
        data = _make_simple_docx()
        with mock.patch.object(
            zipfile.ZipFile,
            'namelist',
            side_effect=AssertionError('namelist не должен вызываться'),
        ):
            with mock.patch.object(parsers, 'MAX_ZIP_ENTRIES', 1):
                with self.assertRaises(DocumentTooLargeError):
                    parse_document(data, filename='a.docx')

    def test_actual_read_total_limit_when_headers_understate(self):
        data = _make_simple_docx()
        lying = _shrinking_zipfile_class()
        with mock.patch.object(parsers.zipfile, 'ZipFile', lying):
            with mock.patch.object(
                parsers, 'MAX_ZIP_UNCOMPRESSED_SIZE', 10,
            ):
                with self.assertRaises(DocumentTooLargeError):
                    parse_document(data, filename='liar.docx')

    def test_actual_read_ratio_when_headers_understate(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('[Content_Types].xml', '<Types/>')
            archive.writestr('word/document.xml', b'0' * (2 * 1024 * 1024))
        lying = _shrinking_zipfile_class()
        with mock.patch.object(parsers.zipfile, 'ZipFile', lying):
            with self.assertRaises(UnsafeDocumentError) as ctx:
                parse_document(buffer.getvalue(), filename='bomb.docx')
        self.assertIn('сжатие', str(ctx.exception))
