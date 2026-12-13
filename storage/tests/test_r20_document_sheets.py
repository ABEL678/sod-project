"""Ф2.1 (R20): листы документа как сущность и форма 10 из сущности.

Проверяем три обязательных факта шага:

1. лист создаётся и правится в реестре документа (и реестр защищён от
   повторов номера, чужих листов и удаления листа из истории формы 10);
2. форма 10 заполняет графы листов **из сущности** — изменённые,
   заменённые, новые, аннулированные и «Всего листов в док.»;
3. отсутствие данных даёт объяснимое «нет данных» с оговоркой, а прочерк
   остаётся только там, где данные введены и листов этого вида нет.

Прогон (затронутые приложения, параллельно):

``python manage.py test waves external_api storage --parallel 4``
"""

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from storage.domain.models import (
    Company,
    Document,
    Section,
    UserProfile,
)
from storage.domain.services import (
    add_change_permission_document,
    approve_change_permission,
    create_change_permission_draft,
    create_project,
    get_document_change_registration_rows,
    upload_document,
)
from storage.domain.services.document_sheets import (
    create_sheet,
    delete_sheet,
    format_sheet_numbers,
    import_affected_sheets,
    parse_sheet_numbers,
    set_version_sheet_changes,
    total_sheets,
    update_sheet,
    version_sheet_numbers,
)
from storage.domain.sheet_models import (
    SHEET_NUMBER_MAX,
    DocumentSheet,
    VersionSheetChange,
)

User = get_user_model()

SHEET_DATA_MISSING = 'нет данных'
SHEET_NONE_MARK = '—'


class SheetTestBase(TestCase):
    """Проект, раздел, документ и пользователи приёмки."""

    def setUp(self):
        self.company = Company.objects.create(name='Листы-сущность')
        self.admin = self._user('sheets-admin', 'admin')
        self.gip = self._user('sheets-gip', 'gip')
        self.viewer = self._user('sheets-viewer', 'viewer')
        self.project = create_project(
            company=self.company,
            code='R20-SHEETS',
            name='Пилотный объект',
            gip=self.gip,
            created_by=self.admin,
            base_code='2345-12',
        )
        self.section = Section.objects.create(
            project=self.project,
            code='АР',
            name='Архитектурные решения',
            order=1,
        )

    def _user(self, username, role):
        user = User.objects.create_user(username=username, password='pass')
        UserProfile.objects.update_or_create(
            user=user,
            defaults={'role': role, 'company': self.company},
        )
        return user

    def _document(self, code='2345-12-АР', state=Document.STATE_SHARED):
        return Document.objects.create(
            project=self.project,
            section=self.section,
            code=code,
            name=f'Документ {code}',
            doc_type='drawing',
            state=state,
            created_by=self.admin,
        )

    def _seed_version(self, document):
        """Исходная версия без РВИ: РВИ расходуется со второй загрузки."""
        return upload_document(
            user=self.gip,
            project=self.project,
            section=self.section,
            code=document.code,
            name=document.name,
            doc_type='drawing',
            file=SimpleUploadedFile('v1.pdf', b'pdf-v1'),
            reason_type='initial',
        )

    def _approved_permission(self, document):
        permission = create_change_permission_draft(
            self.gip,
            self.project,
            content='Изменить документ',
            reason_code='4',
            note='Примечание',
        )
        add_change_permission_document(
            self.gip, permission, document, sheets='3',
        )
        approve_change_permission(self.gip, permission)
        permission.refresh_from_db()
        return permission

    def _version_by_permission(
        self,
        document,
        permission,
        filename='v2.pdf',
        affected_sheets='',
    ):
        if not document.versions.exists():
            self._seed_version(document)
        return upload_document(
            user=self.gip,
            project=self.project,
            section=self.section,
            code=document.code,
            name=document.name,
            doc_type='drawing',
            file=SimpleUploadedFile(filename, b'pdf-' + filename.encode()),
            reason_text='Изменение по РВИ',
            change_permission=permission,
            affected_sheets=affected_sheets,
        )


class SheetRegistryTests(SheetTestBase):
    """Лист создаётся и правится; реестр защищён от грязного ввода."""

    def test_sheet_is_created_and_updated(self):
        document = self._document()
        sheet = create_sheet(document, '3', 'План на отм. 0.000')

        self.assertEqual(sheet.number, 3)
        self.assertEqual(sheet.title, 'План на отм. 0.000')
        self.assertEqual(
            list(document.sheets.values_list('number', flat=True)), [3],
        )
        self.assertEqual(total_sheets(document), 1)

        update_sheet(sheet, number='4', title='Разрез 1-1')
        sheet.refresh_from_db()
        self.assertEqual(sheet.number, 4)
        self.assertEqual(sheet.title, 'Разрез 1-1')
        self.assertEqual(total_sheets(document), 1)

    def test_duplicate_number_is_refused(self):
        document = self._document()
        create_sheet(document, 1)
        with self.assertRaisesMessage(
            ValidationError, 'уже есть в реестре документа',
        ):
            create_sheet(document, 1)
        self.assertEqual(total_sheets(document), 1)

    def test_number_bounds_are_enforced(self):
        document = self._document()
        for bad in (0, -1, SHEET_NUMBER_MAX + 1, 'три'):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError):
                    create_sheet(document, bad)
        self.assertEqual(total_sheets(document), 0)

    def test_update_refuses_number_of_another_sheet(self):
        document = self._document()
        first = create_sheet(document, 1)
        create_sheet(document, 2)
        with self.assertRaisesMessage(
            ValidationError, 'уже есть в реестре документа',
        ):
            update_sheet(first, number=2)
        first.refresh_from_db()
        self.assertEqual(first.number, 1)

    def test_delete_refuses_sheet_used_by_version(self):
        document = self._document()
        sheet = create_sheet(document, 3)
        permission = self._approved_permission(document)
        version = self._version_by_permission(document, permission)
        set_version_sheet_changes(version, changed='3')

        with self.assertRaisesMessage(
            ValidationError, 'часть истории формы 10',
        ):
            delete_sheet(sheet)
        self.assertTrue(DocumentSheet.objects.filter(pk=sheet.pk).exists())

    def test_delete_removes_unused_sheet(self):
        document = self._document()
        sheet = create_sheet(document, 7)
        delete_sheet(sheet)
        self.assertFalse(DocumentSheet.objects.filter(pk=sheet.pk).exists())


class SheetNumberTextTests(TestCase):
    """Разбор и печать перечня номеров листов."""

    def test_parse_ranges_and_lists(self):
        cases = {
            '3, 5–7': [3, 5, 6, 7],
            'листы 3, 7–9': [3, 7, 8, 9],
            '1-3; 9': [1, 2, 3, 9],
            ' 4 , 2 ': [2, 4],
            '': [],
            None: [],
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_sheet_numbers(text), expected)

    def test_parse_refuses_bad_input(self):
        for bad in ('7–3', 'три', '3, x'):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError):
                    parse_sheet_numbers(bad)

    def test_format_compresses_runs(self):
        self.assertEqual(format_sheet_numbers([1, 2, 3, 5]), '1–3, 5')
        self.assertEqual(format_sheet_numbers([3, 4]), '3–4')
        self.assertEqual(format_sheet_numbers([9]), '9')
        self.assertEqual(format_sheet_numbers([]), '')


class VersionSheetChangesTests(SheetTestBase):
    """Раскладка изменений листов по версии."""

    def setUp(self):
        super().setUp()
        self.document = self._document()
        self.permission = self._approved_permission(self.document)
        self.version = self._version_by_permission(
            self.document, self.permission,
        )
        for number in range(1, 7):
            create_sheet(self.document, number)

    def test_set_and_read_back(self):
        result = set_version_sheet_changes(
            self.version, changed='3', replaced='4–5', new='6',
        )
        self.assertEqual(result['changed'], [3])
        self.assertEqual(result['replaced'], [4, 5])
        self.assertEqual(result['new'], [6])
        self.assertEqual(result['annulled'], [])
        self.assertEqual(
            VersionSheetChange.objects.filter(version=self.version).count(), 4,
        )
        self.assertEqual(
            version_sheet_numbers(self.version)['replaced'], [4, 5],
        )

    def test_unregistered_number_is_refused_with_hint(self):
        with self.assertRaisesMessage(
            ValidationError, 'нет в реестре листов документа',
        ):
            set_version_sheet_changes(self.version, changed='3, 42')
        self.assertEqual(
            VersionSheetChange.objects.filter(version=self.version).count(), 0,
        )

    def test_same_sheet_in_two_kinds_is_refused(self):
        with self.assertRaisesMessage(ValidationError, 'указан дважды'):
            set_version_sheet_changes(self.version, changed='3', new='3, 4')
        self.assertEqual(
            VersionSheetChange.objects.filter(version=self.version).count(), 0,
        )

    def test_setting_replaces_previous_layout(self):
        set_version_sheet_changes(self.version, changed='1, 2')
        set_version_sheet_changes(self.version, annulled='2')
        self.assertEqual(
            version_sheet_numbers(self.version)['changed'], [],
        )
        self.assertEqual(
            version_sheet_numbers(self.version)['annulled'], [2],
        )

    def test_import_from_affected_sheets_fills_registry(self):
        other_document = self._document('2345-12-КЖ')
        permission = self._approved_permission(other_document)
        version = self._version_by_permission(
            other_document,
            permission,
            filename='kj-v2.pdf',
            affected_sheets='листы 3, 7–9',
        )

        result = import_affected_sheets(version)

        self.assertEqual(result['changed'], [3, 7, 8, 9])
        self.assertEqual(
            list(
                other_document.sheets
                .order_by('number')
                .values_list('number', flat=True)
            ),
            [3, 7, 8, 9],
        )

    def test_import_without_journal_text_is_refused(self):
        with self.assertRaisesMessage(ValidationError, 'переносить нечего'):
            import_affected_sheets(self.version)


class Form10FromSheetEntityTests(SheetTestBase):
    """Форма 10: графы листов из сущности, а не прочерком по умолчанию."""

    def setUp(self):
        super().setUp()
        self.document = self._document()
        self.permission = self._approved_permission(self.document)
        self.version = self._version_by_permission(
            self.document, self.permission,
        )

    def test_rows_show_entity_numbers(self):
        for number in range(1, 7):
            create_sheet(self.document, number)
        set_version_sheet_changes(
            self.version, changed='3', replaced='4–5', new='6',
        )

        rows = get_document_change_registration_rows(self.document)

        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row['changed_sheets'], '3')
        self.assertEqual(row['replaced_sheets'], '4–5')
        self.assertEqual(row['new_sheets'], '6')
        # Данные введены, аннулированных листов нет — это факт, а не пробел.
        self.assertEqual(row['annulled_sheets'], SHEET_NONE_MARK)
        self.assertEqual(row['total_sheets'], '6')
        self.assertTrue(row['has_sheet_data'])

    def test_no_entity_data_gives_explicit_no_data(self):
        rows = get_document_change_registration_rows(self.document)

        self.assertEqual(len(rows), 1)
        row = rows[0]
        for field in (
            'changed_sheets', 'replaced_sheets', 'new_sheets',
            'annulled_sheets', 'total_sheets',
        ):
            with self.subTest(field=field):
                self.assertEqual(row[field], SHEET_DATA_MISSING)
        self.assertFalse(row['has_sheet_data'])

    def test_registry_without_layout_keeps_total_but_marks_gaps(self):
        for number in (1, 2, 3):
            create_sheet(self.document, number)

        row = get_document_change_registration_rows(self.document)[0]

        self.assertEqual(row['total_sheets'], '3')
        self.assertEqual(row['changed_sheets'], SHEET_DATA_MISSING)
        self.assertFalse(row['has_sheet_data'])

    def test_html_form_explains_missing_sheet_data(self):
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse(
                'storage:document_changes_table', args=[self.document.pk],
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, SHEET_DATA_MISSING)
        # Оговорка при показе (решение №5): прочерк/«нет данных» объяснён,
        # названо изменение и дана ссылка на реестр листов.
        self.assertContains(
            response, 'data-role="change-table-sheets-note"',
        )
        self.assertContains(response, 'Изменения №1:')
        self.assertContains(
            response,
            reverse('storage:document_sheets', args=[self.document.pk]),
        )

    def test_html_form_shows_entity_numbers_and_no_gap_note(self):
        for number in range(1, 7):
            create_sheet(self.document, number)
        set_version_sheet_changes(self.version, changed='3', replaced='4–5')
        self.client.force_login(self.gip)

        response = self.client.get(
            reverse(
                'storage:document_changes_table', args=[self.document.pk],
            )
        )

        self.assertContains(response, '4–5')
        self.assertContains(response, '<td>6</td>', html=False)
        self.assertNotContains(
            response, 'data-role="change-table-sheets-note"',
        )

    def test_pdf_export_still_renders_with_entity_data(self):
        for number in range(1, 4):
            create_sheet(self.document, number)
        set_version_sheet_changes(self.version, changed='2, 3')
        self.client.force_login(self.gip)

        response = self.client.get(
            reverse(
                'storage:document_changes_table_pdf',
                args=[self.document.pk],
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(
            b''.join(response.streaming_content).startswith(b'%PDF'),
        )


class SheetRegistryViewTests(SheetTestBase):
    """Страница реестра листов: права, добавление, правка, раскладка."""

    def setUp(self):
        super().setUp()
        self.document = self._document()
        self.permission = self._approved_permission(self.document)
        self.version = self._version_by_permission(
            self.document, self.permission,
        )
        self.url = reverse(
            'storage:document_sheets', args=[self.document.pk],
        )

    def test_page_lists_sheets_and_versions(self):
        create_sheet(self.document, 5, 'План')
        self.client.force_login(self.gip)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="sheet-registry"')
        self.assertContains(response, 'План')
        self.assertContains(response, 'data-role="version-sheets"')

    def test_add_sheet_via_post(self):
        self.client.force_login(self.gip)

        response = self.client.post(
            self.url, {'number': '2', 'title': 'Разрез 1-1'},
        )

        self.assertRedirects(response, self.url)
        sheet = self.document.sheets.get(number=2)
        self.assertEqual(sheet.title, 'Разрез 1-1')

    def test_duplicate_sheet_shows_error_message(self):
        create_sheet(self.document, 2)
        self.client.force_login(self.gip)

        response = self.client.post(
            self.url, {'number': '2'}, follow=True,
        )

        self.assertContains(response, 'уже есть в реестре документа')
        self.assertEqual(self.document.sheets.count(), 1)

    def test_update_and_delete_sheet_via_post(self):
        sheet = create_sheet(self.document, 2, 'Черновое имя')
        action_url = reverse(
            'storage:document_sheet_action',
            args=[self.document.pk, sheet.pk],
        )
        self.client.force_login(self.gip)

        self.client.post(action_url, {'action': 'update', 'number': '3'})
        sheet.refresh_from_db()
        self.assertEqual(sheet.number, 3)

        self.client.post(action_url, {'action': 'delete'})
        self.assertFalse(
            DocumentSheet.objects.filter(pk=sheet.pk).exists(),
        )

    def test_viewer_cannot_write(self):
        self.client.force_login(self.viewer)

        response = self.client.post(self.url, {'number': '2'})

        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.document.sheets.count(), 0)

    def test_set_version_layout_via_post(self):
        create_sheet(self.document, 3, '')
        create_sheet(self.document, 4, '')
        self.client.force_login(self.gip)

        response = self.client.post(
            reverse(
                'storage:document_version_sheets',
                args=[self.document.pk, self.version.pk],
            ),
            {'changed': '3', 'replaced': '4', 'new': '', 'annulled': ''},
        )

        self.assertRedirects(response, self.url)
        self.assertEqual(
            version_sheet_numbers(self.version)['replaced'], [4],
        )

    def test_layout_with_unknown_number_keeps_previous(self):
        create_sheet(self.document, 3, '')
        self.client.force_login(self.gip)
        url = reverse(
            'storage:document_version_sheets',
            args=[self.document.pk, self.version.pk],
        )

        response = self.client.post(
            url, {'changed': '9'}, follow=True,
        )

        self.assertContains(response, 'нет в реестре листов документа')
        self.assertEqual(
            VersionSheetChange.objects.filter(version=self.version).count(), 0,
        )

    def test_import_journal_sheets_via_post(self):
        other_document = self._document('2345-12-ОВ')
        permission = self._approved_permission(other_document)
        version = self._version_by_permission(
            other_document,
            permission,
            filename='ov-v2.pdf',
            affected_sheets='листы 2, 5',
        )
        self.client.force_login(self.gip)

        response = self.client.post(
            reverse(
                'storage:document_version_sheets',
                args=[other_document.pk, version.pk],
            ),
            {'action': 'import'},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            list(
                other_document.sheets
                .order_by('number')
                .values_list('number', flat=True)
            ),
            [2, 5],
        )
        self.assertEqual(
            version_sheet_numbers(version)['changed'], [2, 5],
        )
