"""Ф2.1 (R20): правки по вердикту аудита ``2026-12-15-r20-sheets.md``.

Каждый тест падает **без** своей правки — это условие приёмки вердикта:

- **B-1** (``sheet_models.py``, ``PROTECT`` → ``RESTRICT``): удаление
  документа с заполненной раскладкой листов проходит тремя путями —
  очистка корзины, удаление раздела (админка), удаление документа;
- **B-2 / M-1** (``rvi_print.py``): форма 10 в PDF печатает «нет данных»
  вместо безмолвного прочерка для документа без версий и печатает легенду
  двух знаков пустоты;
- **M-2** (``admin.py``): админки `DocumentSheet` / `VersionSheetChange`
  не дают удалять — даже суперпользователю;
- **M-3** (``import_affected_sheets``): вид изменения при переносе
  «затронутых листов» выбирает человек, а не сервис;
- **M-4** («Всего листов в док.»): перепечатка старой строки не меняет
  число после пополнения реестра — читается снимок момента версии;
- **M-5** (гонка дубля номера): ``IntegrityError`` переводится в
  ``ValidationError``, а не в 500.

Прогон (затронутые приложения, параллельно):

``python manage.py test waves external_api storage --parallel 4``
"""

from io import BytesIO
from unittest import mock

from django.contrib.admin.sites import site as admin_site
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import QuerySet
from django.db.models.deletion import RestrictedError
from django.test import RequestFactory
from django.urls import reverse
from pypdf import PdfReader

from storage.admin import DocumentSheetAdmin, VersionSheetChangeAdmin
from storage.domain.models import Document, Section
from storage.domain.services import get_document_change_registration_rows
from storage.domain.services.change_registration import (
    SHEET_DATA_MISSING,
    SHEET_NONE_MARK,
)
from storage.domain.services.document_sheets import (
    create_sheet,
    import_affected_sheets,
    set_version_sheet_changes,
    update_sheet,
)
from storage.domain.sheet_models import DocumentSheet, VersionSheetChange
from storage.tests.test_r20_document_sheets import SheetTestBase

User = get_user_model()


class LayoutFixtureMixin:
    """Документ с реестром листов и заполненной раскладкой версии."""

    def _document_with_layout(self, code='2345-12-АР'):
        document = self._document(code)
        permission = self._approved_permission(document)
        version = self._version_by_permission(document, permission)
        for number in (1, 2, 3):
            create_sheet(document, number)
        set_version_sheet_changes(version, changed='1', annulled='2')
        return document, version


class CascadeDeleteTests(LayoutFixtureMixin, SheetTestBase):
    """B-1: листы не блокируют удаление документа (PROTECT → RESTRICT)."""

    def test_empty_trash_purges_document_with_sheet_layout(self):
        from storage.adapters.local_storage import LocalFileStorage
        from storage.domain.services import empty_trash

        document, _version = self._document_with_layout()
        self.assertEqual(
            VersionSheetChange.objects.filter(
                version__document_id=document.pk,
            ).count(),
            2,
        )
        document.is_deleted = True
        document.save(update_fields=['is_deleted'])

        with self.captureOnCommitCallbacks(execute=True):
            result = empty_trash(self.admin, self.project, LocalFileStorage())

        self.assertEqual(result['documents'], 1)
        self.assertFalse(Document.objects.filter(pk=document.pk).exists())
        self.assertFalse(
            DocumentSheet.objects.filter(document_id=document.pk).exists(),
        )
        self.assertEqual(VersionSheetChange.objects.count(), 0)

    def test_section_delete_removes_documents_with_sheet_layout(self):
        document, _version = self._document_with_layout()
        section_pk = self.section.pk

        # Тот же путь, что у удаления раздела из админки: каскад от Section.
        self.section.delete()

        self.assertFalse(Section.objects.filter(pk=section_pk).exists())
        self.assertFalse(Document.objects.filter(pk=document.pk).exists())
        self.assertFalse(
            DocumentSheet.objects.filter(document_id=document.pk).exists(),
        )
        self.assertEqual(VersionSheetChange.objects.count(), 0)

    def test_document_delete_removes_sheet_layout(self):
        document, _version = self._document_with_layout()

        document.delete()

        self.assertFalse(Document.objects.filter(pk=document.pk).exists())
        self.assertFalse(
            DocumentSheet.objects.filter(document_id=document.pk).exists(),
        )
        self.assertEqual(VersionSheetChange.objects.count(), 0)

    def test_lone_sheet_delete_is_still_restricted(self):
        """Границу сохранили: лист из истории формы 10 в одиночку не удаляется."""
        document, _version = self._document_with_layout()
        sheet = document.sheets.get(number=1)

        with self.assertRaises(RestrictedError):
            sheet.delete()
        self.assertTrue(DocumentSheet.objects.filter(pk=sheet.pk).exists())


class ChangeTablePdfVerdictTests(SheetTestBase):
    """B-2 и M-1: PDF формы 10 без хардкода прочерка и с легендой."""

    @staticmethod
    def _normalized(text: str) -> str:
        return ' '.join((text or '').split())

    def _pdf_text(self, document) -> str:
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse(
                'storage:document_changes_table_pdf', args=[document.pk],
            )
        )
        self.assertEqual(response.status_code, 200)
        data = b''.join(response.streaming_content)
        reader = PdfReader(BytesIO(data))
        return self._normalized(
            ' '.join(page.extract_text() or '' for page in reader.pages),
        )

    def test_pdf_without_versions_prints_no_data_and_legend(self):
        """Документ без версий по РВИ: восемь клеток «нет данных», не прочерк."""
        document = self._document('2345-12-АР-01')
        text = self._pdf_text(document)

        self.assertGreaterEqual(text.count(SHEET_DATA_MISSING), 8)
        self.assertIn('Версий, выпущенных по разрешению на внесение', text)
        self.assertIn('сведения о листах не введены', text)
        self.assertIn('листов этого вида в изменении нет', text)

    def test_pdf_prints_legend_for_filled_form(self):
        """Данные введены, аннулированных листов нет — прочерк объяснён."""
        document = self._document('2345-12-АР-02')
        permission = self._approved_permission(document)
        version = self._version_by_permission(document, permission)
        for number in (1, 2, 3):
            create_sheet(document, number)
        set_version_sheet_changes(version, changed='2, 3')

        text = self._pdf_text(document)

        self.assertIn('2–3', text)
        self.assertIn('данные введены, листов этого вида в изменении нет', text)
        # Пустые клетки — прочерк, а «нет данных» встречается только в самой
        # легенде (одно вхождение), а не в графах.
        self.assertEqual(text.count(SHEET_DATA_MISSING), 1)

    def test_html_legend_is_always_printed(self):
        """M-1: экранная форма расшифровывает оба знака и без пробелов данных."""
        document = self._document('2345-12-АР-03')
        permission = self._approved_permission(document)
        version = self._version_by_permission(document, permission)
        for number in (1, 2, 3):
            create_sheet(document, number)
        set_version_sheet_changes(version, changed='2')
        self.client.force_login(self.gip)

        response = self.client.get(
            reverse('storage:document_changes_table', args=[document.pk]),
        )

        self.assertContains(
            response, 'data-role="change-table-sheets-legend"',
        )
        self.assertContains(response, 'данные введены')
        self.assertContains(
            response, 'листов этого вида в изменении нет',
        )
        # Оговорка о пробелах данных при этом не печатается — она про другое.
        self.assertNotContains(
            response, 'data-role="change-table-sheets-note"',
        )


class SheetAdminVerdictTests(LayoutFixtureMixin, SheetTestBase):
    """M-2: админка не даёт удалять листы и строки раскладки."""

    def test_admin_refuses_delete_even_for_superuser(self):
        superuser = User.objects.create_superuser(
            username='sheets-root', password='pass',
        )
        request = RequestFactory().get('/admin/')
        request.user = superuser
        for model, admin_class in (
            (DocumentSheet, DocumentSheetAdmin),
            (VersionSheetChange, VersionSheetChangeAdmin),
        ):
            with self.subTest(model=model.__name__):
                instance = admin_class(model, admin_site)
                self.assertFalse(instance.has_delete_permission(request))
                self.assertFalse(
                    instance.has_delete_permission(request, obj=None),
                )

    def test_admin_delete_view_is_forbidden(self):
        document, _version = self._document_with_layout()
        sheet = document.sheets.get(number=3)
        superuser = User.objects.create_superuser(
            username='sheets-root-2', password='pass',
        )
        self.client.force_login(superuser)

        response = self.client.post(
            reverse('admin:storage_documentsheet_delete', args=[sheet.pk]),
            {'post': 'yes'},
        )

        self.assertEqual(response.status_code, 403)
        self.assertTrue(DocumentSheet.objects.filter(pk=sheet.pk).exists())


class DuplicateRaceVerdictTests(SheetTestBase):
    """M-5: гонка дубля номера — внятный отказ, а не 500."""

    def _patch_exists(self):
        original = QuerySet.exists

        def fake_exists(self, *args, **kwargs):
            # Гонка: проверка «номера нет» проходит, а INSERT упирается в
            # ограничение uniq_document_sheet_number.
            if self.model is DocumentSheet:
                return False
            return original(self, *args, **kwargs)

        return mock.patch.object(QuerySet, 'exists', fake_exists)

    def test_create_race_gives_validation_error(self):
        document = self._document()
        create_sheet(document, 1)

        with self._patch_exists():
            with self.assertRaisesMessage(
                ValidationError, 'уже есть в реестре документа',
            ):
                create_sheet(document, 1)

        self.assertEqual(document.sheets.count(), 1)

    def test_update_race_gives_validation_error(self):
        document = self._document()
        first = create_sheet(document, 1)
        create_sheet(document, 2)

        with self._patch_exists():
            with self.assertRaisesMessage(
                ValidationError, 'уже есть в реестре документа',
            ):
                update_sheet(first, number=2)

        first.refresh_from_db()
        self.assertEqual(first.number, 1)


class ImportKindVerdictTests(SheetTestBase):
    """M-3: перенос «затронутых листов» пишет выбранный вид, а не «изменённые»."""

    def _version_with_journal_sheets(self, code='2345-12-ОВ'):
        document = self._document(code)
        permission = self._approved_permission(document)
        version = self._version_by_permission(
            document,
            permission,
            filename='verdict-v2.pdf',
            affected_sheets='листы 2, 5',
        )
        return document, version

    def test_import_records_chosen_kind(self):
        document, version = self._version_with_journal_sheets()

        result = import_affected_sheets(
            version, kind=VersionSheetChange.Kind.REPLACED,
        )

        self.assertEqual(result['replaced'], [2, 5])
        self.assertEqual(result['changed'], [])
        row = get_document_change_registration_rows(document)[0]
        self.assertEqual(row['replaced_sheets'], '2, 5')
        self.assertEqual(row['changed_sheets'], SHEET_NONE_MARK)

    def test_import_refuses_unknown_kind(self):
        _document, version = self._version_with_journal_sheets('2345-12-ОВ-2')

        with self.assertRaisesMessage(ValidationError, 'Неизвестный вид'):
            import_affected_sheets(version, kind='как-нибудь')

        self.assertEqual(
            VersionSheetChange.objects.filter(version=version).count(), 0,
        )

    def test_view_import_uses_selected_kind(self):
        document, version = self._version_with_journal_sheets('2345-12-ОВ-3')
        self.client.force_login(self.gip)

        self.client.post(
            reverse(
                'storage:document_version_sheets',
                args=[document.pk, version.pk],
            ),
            {'action': 'import', 'kind': VersionSheetChange.Kind.NEW},
        )

        self.assertEqual(
            get_document_change_registration_rows(document)[0]['new_sheets'],
            '2, 5',
        )


class TotalSheetsSnapshotVerdictTests(SheetTestBase):
    """M-4: «Всего листов в док.» — снимок момента версии, не текущий реестр."""

    def test_reprint_keeps_total_of_version_moment(self):
        document = self._document()
        permission = self._approved_permission(document)
        version = self._version_by_permission(document, permission)
        for number in (1, 2, 3):
            create_sheet(document, number)
        set_version_sheet_changes(version, changed='2')

        version.refresh_from_db()
        self.assertEqual(version.sheets_total_snapshot, 3)
        self.assertEqual(
            get_document_change_registration_rows(document)[0]['total_sheets'],
            '3',
        )

        # Реестр пополнили после выпуска версии: подписанная строка не меняется.
        create_sheet(document, 4)
        create_sheet(document, 5)

        self.assertEqual(document.sheets.count(), 5)
        self.assertEqual(
            get_document_change_registration_rows(document)[0]['total_sheets'],
            '3',
        )

    def test_version_without_layout_reads_current_registry(self):
        """У версии без раскладки снимка нет — читается текущий состав."""
        document = self._document('2345-12-АР-09')
        permission = self._approved_permission(document)
        self._version_by_permission(document, permission)
        for number in (1, 2):
            create_sheet(document, number)

        self.assertEqual(
            get_document_change_registration_rows(document)[0]['total_sheets'],
            '2',
        )
