"""S-34: экспорт ведомости сверки DOCX/XLSX/PDF и маршрут скачивания.

Форматы проверяются реальным разбором: python-docx, openpyxl, PDF —
сигнатура/страницы/текст через pdfium (``ai_checks.pdfium_tools``). Во всех
трёх форматах проверяются кириллица, заголовки четырёх частей и ключевые
поля; безопасное имя файла и Content-Disposition; отсутствие сырого
LLM-текста/секретов. Маршрут: S-20-гейт флага, S-19-доступ (аноним →
логин, без компании → 403, чужая компания → 404), GET-only, 404 для
неизвестного формата/ID; кнопки в панели S-17.
"""

from __future__ import annotations

import io
import re

from django.test import override_settings
from django.urls import reverse
from docx import Document as DocxDocument
from openpyxl import load_workbook

from ai_checks import pdfium_tools
from institute.domain.coordinator_models import SkillRun, SkillRunStep
from institute.domain.models import ReviewTask
from institute.domain.services.report import (
    NO_TASKS,
    REPORT_CONTENT_TYPES,
    RESULTS_EMPTY,
    RUNS_EMPTY,
    STEPS_EMPTY,
    UNCHECKED_EMPTY,
    build_review_report,
    export_report,
)
from institute.domain.services.report.common import SOURCE_LABELS
from institute.tests import builders, ui_fixtures
from institute.tests.report_fixtures import (
    RUN_CORRELATION,
    RUN_MODEL,
    RUN_PROVIDER,
    ReportDataTestCase,
)

SAFE_NAME_RE = re.compile(r'^[A-Za-z0-9_.-]+$')
PDF_TEXT_MIN_PAGES = 3
PART_HEADINGS = (
    '1. Исходные данные',
    '2. Применённый инструмент',
    '3. Результат',
    '4. Список непроверенного',
)
KEY_TOKENS = (
    'Ведомость сверки',
    'Тестовый проект (фикстура)',
    'W1-DOC-',
    'Тестовое замечание (фикстура).',
    'TEST-POS-01',
    'TEST-SKILL-01 v1',
    RUN_MODEL,
    RUN_PROVIDER,
    RUN_CORRELATION,
    builders.QUOTE,
    builders.NORM_DOCUMENT,
    'Принято',
    'Согласен с находкой.',
    'Иван Проверяющий',
    '0.97',
    'Непроверенных позиций нет.',
)


def docx_full_text(content: bytes) -> str:
    document = DocxDocument(io.BytesIO(content))
    paragraphs = '\n'.join(p.text for p in document.paragraphs)
    tables = '\n'.join(
        cell.text
        for table in document.tables
        for row in table.rows for cell in row.cells
    )
    footer = '\n'.join(
        p.text for section in document.sections
        for p in section.footer.paragraphs
    )
    return '\n'.join((paragraphs, tables, footer))


def xlsx_full_text(content: bytes) -> tuple[str, object]:
    workbook = load_workbook(io.BytesIO(content))
    chunks = []
    for name in workbook.sheetnames:
        for row in workbook[name].iter_rows():
            for cell in row:
                if cell.value is not None:
                    chunks.append(str(cell.value))
    return '\n'.join(chunks), workbook


def pdf_full_text(content: bytes) -> tuple[str, list, int]:
    pages = []
    with pdfium_tools.open_pdf(io.BytesIO(content)) as pdf:
        page_count = len(pdf)
        for index in range(page_count):
            view = pdfium_tools.PdfPageView(pdf, index)
            try:
                pages.append(view.get_text())
            finally:
                view.close()
    return '\n'.join(pages), pages, page_count


@override_settings(AI_CHECKS_ENABLED=True)
class ReportExportFormatTests(ReportDataTestCase):
    def setUp(self):
        self.checker = self.user('checker', name='report-export-checker')
        self.checker.first_name = 'Иван'
        self.checker.last_name = 'Проверяющий'
        self.checker.save(update_fields=['first_name', 'last_name'])

    def _report(self):
        self.close_task()
        self.make_run()
        self.decide(self.checker, 'accepted', 'Согласен с находкой.')
        return build_review_report(self.task.pk, self.checker)

    def test_docx_opens_with_python_docx_four_parts_cyrillic_and_layout(self):
        report = self._report()
        exported = export_report(report, 'docx')
        self.assertEqual(exported.format, 'docx')
        self.assertEqual(
            exported.content_type,
            'application/vnd.openxmlformats-officedocument'
            '.wordprocessingml.document',
        )
        self.assertEqual(exported.content_type, REPORT_CONTENT_TYPES['docx'])
        self.assertTrue(exported.content.startswith(b'PK'))
        self.assertRegex(
            exported.filename,
            r'^review_report_task_\d+_\d{8}_\d{4}\.docx$',
        )

        document = DocxDocument(io.BytesIO(exported.content))
        paragraphs = '\n'.join(p.text for p in document.paragraphs)
        full = docx_full_text(exported.content)
        for heading in ('Ведомость сверки',) + PART_HEADINGS:
            self.assertIn(heading, paragraphs, heading)
        for token in KEY_TOKENS:
            self.assertIn(token, full, token)
        self.assertIn('попыток: 1 из 3', full)
        self.assertIn('Политика абстенции', full)
        self.assertIn('Согласен с находкой.', full)
        self.assertIn('форма 1.0', full)
        # Разрывы страниц (перед частями 3 и 4) и поле нумерации страниц.
        self.assertGreaterEqual(document.element.xml.count('w:type="page"'), 2)
        footer_xml = document.sections[0].footer.paragraphs[0]._p.xml
        self.assertIn('PAGE', footer_xml)
        self.assertIn('NUMPAGES', footer_xml)
        self.assertEqual(
            document.core_properties.title,
            f'Ведомость сверки — {report.scope_title}',
        )
        self.assertEqual(document.core_properties.author, report.generated_by)

    def test_xlsx_opens_with_openpyxl_sheets_columns_cyrillic(self):
        report = self._report()
        exported = export_report(report, 'xlsx')
        self.assertEqual(exported.format, 'xlsx')
        self.assertEqual(
            exported.content_type,
            'application/vnd.openxmlformats-officedocument'
            '.spreadsheetml.sheet',
        )
        self.assertTrue(exported.content.startswith(b'PK'))
        self.assertRegex(
            exported.filename,
            r'^review_report_task_\d+_\d{8}_\d{4}\.xlsx$',
        )

        text, workbook = xlsx_full_text(exported.content)
        self.assertEqual(workbook.sheetnames, [
            'Сводка', '1. Исходные данные', '2. Инструмент', 'Шаги скилла',
            'Шаги прогонов', '3. Результат', '4. Непроверенное',
        ])
        for token in KEY_TOKENS:
            self.assertIn(token, text, token)
        for token in (
            'Должность', 'Скилл (версия)', 'Модель (факт)', 'Провайдер (факт)',
            'Корреляция', 'Политика абстенции', 'Политика лимитов',
        ):
            self.assertIn(token, text, token)

        source_ws = workbook['1. Исходные данные']
        self.assertEqual(
            [cell.value for cell in source_ws[1]],
            [label for _key, label in SOURCE_LABELS],
        )
        self.assertEqual(source_ws.max_row, 2)
        tool_ws = workbook['2. Инструмент']
        self.assertEqual(tool_ws.max_row, 2)
        skill_steps_ws = workbook['Шаги скилла']
        self.assertEqual(skill_steps_ws.max_row, 3)  # шапка + 2 шага
        run_steps_ws = workbook['Шаги прогонов']
        self.assertEqual(run_steps_ws.max_row, 3)  # шапка + 2 шага прогона

        result_ws = workbook['3. Результат']
        headers = [cell.value for cell in result_ws[1]]
        for column in (
            'Машинный статус', 'Цитата', 'Документ НТД', 'Пункт НТД',
            'Редакция НТД', 'Место', 'SHA-256 фрагмента', 'Уверенность OCR',
            'Решение человека (последнее)', 'Комментарий', 'Автор решения',
            'Время решения', 'История решений',
        ):
            self.assertIn(column, headers, column)
        values = [cell.value for cell in result_ws[2]]
        self.assertIn('Подтверждено', values)
        self.assertIn(builders.QUOTE, values)
        self.assertIn('Принято', values)
        self.assertEqual(result_ws.max_row, 2)

        unchecked_ws = workbook['4. Непроверенное']
        self.assertEqual(
            [cell.value for cell in unchecked_ws[1]],
            ['Задача', 'Тип', 'Объект', 'Причина', 'Недостающие поля'],
        )
        self.assertEqual(unchecked_ws['A2'].value, 'Непроверенных позиций нет.')

    def test_pdf_signature_pages_and_cyrillic_text_extraction(self):
        report = self._report()
        exported = export_report(report, 'pdf')
        self.assertEqual(exported.format, 'pdf')
        self.assertEqual(exported.content_type, 'application/pdf')
        self.assertTrue(exported.content.startswith(b'%PDF'))
        self.assertGreater(len(exported.content), 1000)
        self.assertRegex(
            exported.filename,
            r'^review_report_task_\d+_\d{8}_\d{4}\.pdf$',
        )

        text, pages, page_count = pdf_full_text(exported.content)
        self.assertGreaterEqual(page_count, PDF_TEXT_MIN_PAGES)
        for heading in PART_HEADINGS:
            self.assertIn(heading, text, heading)
        for token in KEY_TOKENS:
            self.assertIn(token, text, token)
        self.assertIn('Стр. 1', pages[0])
        self.assertIn('Политика абстенции', text)
        self.assertIn('История решений', text)
        self.assertIn('Готово', text)

    def test_secrets_and_raw_llm_text_absent_in_all_formats(self):
        secrets = (
            'RAW-LLM-OUTPUT-SECRET-1a2b3c',
            'SECRET-RUN-TEXT-4d5e6f',
            'SECRET-STEP-TEXT-7g8h9i',
        )
        self.close_task()
        run = self.make_run()
        ReviewTask.objects.filter(pk=self.task.pk).update(last_error=secrets[0])
        SkillRun.objects.filter(pk=run.pk).update(last_error=secrets[1])
        SkillRunStep.objects.filter(run=run).update(error=secrets[2])
        report = build_review_report(self.task.pk, self.checker)

        docx_text = docx_full_text(export_report(report, 'docx').content)
        xlsx_text, _workbook = xlsx_full_text(
            export_report(report, 'xlsx').content,
        )
        pdf_text, _pages, _count = pdf_full_text(
            export_report(report, 'pdf').content,
        )
        for secret in secrets:
            self.assertNotIn(secret, docx_text, secret)
            self.assertNotIn(secret, xlsx_text, secret)
            self.assertNotIn(secret, pdf_text, secret)

    def test_xlsx_formula_like_text_stays_string(self):
        self._report()
        record = self.decide(self.checker, 'accepted', '=SUM(1,2)')
        self.assertTrue(record.pk)
        report = build_review_report(self.task.pk, self.checker)
        content = export_report(report, 'xlsx').content
        workbook = load_workbook(io.BytesIO(content))
        formula_cells = []
        for name in workbook.sheetnames:
            for row in workbook[name].iter_rows():
                for cell in row:
                    if isinstance(cell.value, str) and cell.value.startswith('='):
                        formula_cells.append((name, cell.coordinate, cell.data_type))
        self.assertTrue(formula_cells)
        for _name, _coord, data_type in formula_cells:
            self.assertEqual(data_type, 's')
        text, _workbook = xlsx_full_text(content)
        self.assertIn('=SUM(1,2)', text)

    def test_export_unknown_format_raises(self):
        report = build_review_report(self.task.pk, self.checker)
        with self.assertRaises(ValueError):
            export_report(report, 'html')

    def test_multiple_tasks_document_scope_exports_all_rows(self):
        self.close_task()
        self.decide(self.checker, 'accepted', 'Согласен с находкой.')
        issue2 = self.issue.__class__.objects.create(
            document=self.document, version=self.version, author=self.author,
            description='Второе замечание для ведомости по документу.',
        )
        task2 = ui_fixtures.make_raw_task(
            self.document, self.version, position=self.position,
            skill=self.skill, issue=issue2, status='done',
        )
        report = build_review_report(
            user=self.checker, scope='document', document_id=self.document.pk,
        )
        self.assertEqual(report.summary['tasks'], 2)
        exported = export_report(report, 'xlsx')
        text, workbook = xlsx_full_text(exported.content)
        self.assertIn(f'№{task2.pk}', text)
        self.assertEqual(workbook['1. Исходные данные'].max_row, 3)
        # Вторая задача завершена без находок → есть в списке непроверенного.
        unchecked = workbook['4. Непроверенное']
        self.assertEqual(unchecked.max_row, 2)
        self.assertIn('Находка отсутствует', text)

    def test_empty_report_exports_explicit_empty_states(self):
        self.close_task()
        doc2, _ver2 = ui_fixtures.make_other_document(
            self.project, self.section, self.author, code='zz-doc-empty-export',
        )
        report = build_review_report(
            user=self.checker, scope='document', document_id=doc2.pk,
        )
        self.assertEqual(report.tasks, ())
        docx_text = docx_full_text(export_report(report, 'docx').content)
        xlsx_text, workbook = xlsx_full_text(
            export_report(report, 'xlsx').content,
        )
        pdf_text, _pages, _count = pdf_full_text(
            export_report(report, 'pdf').content,
        )
        for text in (docx_text, pdf_text):
            self.assertIn(NO_TASKS, text)
            self.assertIn(RESULTS_EMPTY, text)
            self.assertIn(UNCHECKED_EMPTY, text)
        for token in (NO_TASKS, RESULTS_EMPTY, UNCHECKED_EMPTY, STEPS_EMPTY, RUNS_EMPTY):
            self.assertIn(token, xlsx_text, token)
        self.assertEqual(workbook['1. Исходные данные'].max_row, 2)
        self.assertEqual(workbook['3. Результат'].max_row, 2)
        self.assertEqual(workbook['4. Непроверенное'].max_row, 2)

    def test_unchecked_reasons_and_missing_fields_exported(self):
        from institute.domain.services import save_finding

        insufficient = save_finding(
            task=self.task,
            draft=builders.make_draft(
                collector_status='insufficient_data',
                verifier_status='insufficient_data',
                citation=builders.make_citation(
                    quote='', norm_document='', norm_clause='', norm_revision='',
                    page_number=None, section='', fragment_hash='',
                    ocr_confidence=None,
                ),
                abstention_reason='source_conflict',
            ),
        )
        self.assertTrue(insufficient.pk)
        self.close_task()
        report = build_review_report(self.task.pk, self.checker)
        self.assertEqual(
            [item.kind for item in report.all_unchecked], ['insufficient_data'],
        )
        docx_text = docx_full_text(export_report(report, 'docx').content)
        xlsx_text, workbook = xlsx_full_text(
            export_report(report, 'xlsx').content,
        )
        pdf_text, _pages, _count = pdf_full_text(
            export_report(report, 'pdf').content,
        )
        for text in (docx_text, xlsx_text, pdf_text):
            self.assertIn('Недостаточно данных', text)
            self.assertIn('source_conflict', text)
            self.assertIn('цитата', text)
            self.assertIn('документ НТД', text)
            self.assertNotIn(UNCHECKED_EMPTY, text)
        unchecked_ws = workbook['4. Непроверенное']
        self.assertEqual(unchecked_ws.max_row, 2)
        row = [cell.value for cell in unchecked_ws[2]]
        self.assertIn('Недостаточно данных', row)
        self.assertIn(f'Находка #{insufficient.pk}', row)


@override_settings(AI_CHECKS_ENABLED=True)
class ReportRouteTests(ReportDataTestCase):
    def setUp(self):
        self.checker = self.user('checker', name='report-route-checker')

    def _task_url(self, fmt, pk=None):
        return reverse(
            'institute:review_report', args=[pk or self.task.pk, fmt],
        )

    def _all_urls(self):
        urls = []
        for fmt in ('docx', 'xlsx', 'pdf'):
            urls.append(self._task_url(fmt))
            urls.append(reverse(
                'institute:document_report', args=[self.document.pk, fmt],
            ))
            urls.append(reverse(
                'institute:project_report', args=[self.project.pk, fmt],
            ))
        return urls

    def test_review_detail_has_docx_xlsx_pdf_buttons(self):
        self.client.force_login(self.checker)
        response = self.client.get(
            reverse('institute:review_detail', args=[self.task.pk]),
        )
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        for fmt in ('docx', 'xlsx', 'pdf'):
            url = self._task_url(fmt)
            self.assertIn(f'href="{url}"', body, fmt)
        self.assertIn('Ведомость DOCX', body)
        self.assertIn('XLSX', body)
        self.assertIn('PDF', body)

    def test_review_list_shows_document_and_project_report_links(self):
        self.client.force_login(self.checker)
        list_url = reverse('institute:review_list')
        plain = self.client.get(list_url)
        self.assertEqual(plain.status_code, 200)
        self.assertNotIn('report-downloads', plain.content.decode())

        filtered = self.client.get(
            list_url,
            {'project': self.project.pk, 'document': self.document.pk},
        )
        self.assertEqual(filtered.status_code, 200)
        body = filtered.content.decode()
        self.assertIn('report-downloads', body)
        self.assertIn(
            reverse('institute:document_report', args=[self.document.pk, 'docx']),
            body,
        )
        self.assertIn(
            reverse('institute:project_report', args=[self.project.pk, 'pdf']),
            body,
        )
        self.assertIn('Ведомость сверки по документу', body)

    def test_download_routes_return_files_with_safe_headers(self):
        self.close_task()
        self.make_run()
        self.client.force_login(self.checker)
        signatures = {'docx': b'PK', 'xlsx': b'PK', 'pdf': b'%PDF'}
        for fmt in ('docx', 'xlsx', 'pdf'):
            with self.subTest(scope='task', fmt=fmt):
                response = self.client.get(self._task_url(fmt))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    response['Content-Type'], REPORT_CONTENT_TYPES[fmt],
                )
                self.assertTrue(response.content.startswith(signatures[fmt]))
                disposition = response['Content-Disposition']
                self.assertTrue(
                    disposition.startswith('attachment; filename="'),
                )
                name = disposition.rsplit('"', 2)[1]
                self.assertTrue(SAFE_NAME_RE.match(name), name)
                self.assertTrue(name.startswith('review_report_task_'))
                self.assertTrue(name.endswith('.' + fmt))
                self.assertNotIn('/', disposition)
                self.assertNotIn('..', disposition)
                self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
            with self.subTest(scope='document', fmt=fmt):
                response = self.client.get(reverse(
                    'institute:document_report',
                    args=[self.document.pk, fmt],
                ))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    response['Content-Type'], REPORT_CONTENT_TYPES[fmt],
                )
                name = response['Content-Disposition'].rsplit('"', 2)[1]
                self.assertTrue(name.startswith('review_report_document_'))
                self.assertTrue(SAFE_NAME_RE.match(name), name)
            with self.subTest(scope='project', fmt=fmt):
                response = self.client.get(reverse(
                    'institute:project_report',
                    args=[self.project.pk, fmt],
                ))
                self.assertEqual(response.status_code, 200)
                name = response['Content-Disposition'].rsplit('"', 2)[1]
                self.assertTrue(name.startswith('review_report_project_'))
                self.assertTrue(SAFE_NAME_RE.match(name), name)

        # Содержимое маршрута — тот же ведомость, что у сервиса (DOCX разбираем).
        body = self.client.get(self._task_url('docx')).content
        document = DocxDocument(io.BytesIO(body))
        paragraphs = '\n'.join(p.text for p in document.paragraphs)
        self.assertIn('Ведомость сверки', paragraphs)
        self.assertIn('4. Список непроверенного', paragraphs)

    def test_get_only_post_returns_405(self):
        self.client.force_login(self.checker)
        for url in self._all_urls():
            response = self.client.post(url)
            self.assertEqual(response.status_code, 405, url)

    def test_anonymous_redirected_to_login(self):
        for url in self._all_urls():
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302, url)
            self.assertIn('/login/', response['Location'])

    def test_user_without_company_gets_403(self):
        nobody = ui_fixtures.make_user(
            'report-route-no-company', None, 'checker',
        )
        self.client.force_login(nobody)
        for url in self._all_urls():
            self.assertEqual(self.client.get(url).status_code, 403, url)

    def test_foreign_company_gets_404_without_leak(self):
        foreign = self.user('checker', name='report-route-foreign',
                            company=self.foreign_company())
        self.client.force_login(foreign)
        for fmt in ('docx', 'xlsx', 'pdf'):
            for url in (
                self._task_url(fmt),
                reverse('institute:document_report',
                        args=[self.document.pk, fmt]),
                reverse('institute:project_report',
                        args=[self.project.pk, fmt]),
            ):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 404, url)
                body = response.content.decode('utf-8', errors='replace')
                self.assertNotIn(self.document.code, body)
                self.assertNotIn(self.project.name, body)

    def test_unknown_id_and_unsupported_format_give_404(self):
        self.client.force_login(self.checker)
        self.assertEqual(
            self.client.get(self._task_url('docx', pk=999999)).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse(
                'institute:document_report', args=[999999, 'pdf'],
            )).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse(
                'institute:project_report', args=[999999, 'xlsx'],
            )).status_code,
            404,
        )
        for fmt in ('txt', 'html', 'exe'):
            self.assertEqual(
                self.client.get(self._task_url(fmt)).status_code, 404, fmt,
            )


@override_settings(AI_CHECKS_ENABLED=False)
class ReportFlagOffTests(ReportDataTestCase):
    def test_all_report_routes_return_404_when_flag_off(self):
        urls = []
        for fmt in ('docx', 'xlsx', 'pdf'):
            urls.append(reverse(
                'institute:review_report', args=[self.task.pk, fmt],
            ))
            urls.append(reverse(
                'institute:document_report', args=[self.document.pk, fmt],
            ))
            urls.append(reverse(
                'institute:project_report', args=[self.project.pk, fmt],
            ))
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 404, url)
        checker = self.user('checker')
        self.client.force_login(checker)
        for url in urls:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 404, url)
            self.assertNotIn(
                'attachment', response.get('Content-Disposition', ''),
            )
            self.assertNotIn(self.document.code.encode(), response.content)
