"""Р20-v2: правки по вердикту аудита (CHANGES REQUIRED, 2026-12-15).

Закрепляет закрытие находок отчёта
``docs/audit/2026-12-15-r20-sheets-v2.md``:

- **B-1** — загрузка версии ранее утверждённого документа через
  **интерфейс**: в модалке есть поле «Листы этой версии», app.js его
  отправляет, а AJAX-вьюха принимает загрузку с составом листов (без него —
  400 с причиной домена);
- **M-1** — миграция `0072` копирует реестр только там, где он ведётся
  (`approved`/`archived` + версия-изменение);
- **M-2** — миграция обратима: обратный ход вливает реестры версий в общий
  реестр до возврата безусловного ключа, данные не теряются;
- **M-3** — свой реестр только у версии, в которую вносятся изменения;
  история согласования (общий реестр) остаётся видимой и в форме 10;
- **M-4** — нормативные доки не описывают снятый гейт формы 9;
- **M-5** — «Всего листов» версии считается в правильной области;
- **M-6** — прямой POST правки/удаления строки не обходит режим реестра.

Прогон (затронутые приложения, параллельно):

``python manage.py test waves external_api storage --parallel 4``
"""

import importlib
from pathlib import Path

from django.apps import apps as django_apps
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.loader import get_template
from django.test import TestCase
from django.urls import reverse

from storage.domain.models import Document
from storage.domain.services import get_document_change_registration_rows
from storage.domain.services.document_sheets import (
    copy_document_registry_to_version,
    create_sheet,
    document_sheets,
    registry_scope,
    set_version_sheet_changes,
    total_sheets,
)
from storage.domain.services.sheet_registry_policy import (
    REGISTRY_VERSION,
    registry_mode,
    version_registry_applies,
)
from storage.domain.sheet_models import DocumentSheet, VersionSheetChange
from storage.tests.test_r20_sheets_v2 import RegistryModeBase

migration_0072 = importlib.import_module(
    'storage.migrations.0072_sheet_registry_modes',
)


class UploadModalInterfaceTests(TestCase):
    """B-1: интерфейс передачи состава листов существует и отправляется."""

    def test_upload_modal_has_version_sheets_field(self):
        html = get_template('storage/_upload_modal.html').render({
            'doc_type_choices': [],
            'version_reason_choices': [],
            'change_permission_choices': [],
            'reason_issues': [],
            'reason_tasks': [],
            'reason_rfis': [],
            'upload_target_name': 'Раздел АР',
        })
        self.assertIn('id="uploadModalVersionSheets"', html)
        self.assertIn('name="version_sheets"', html)

    def test_app_js_forwards_version_sheets(self):
        source = (
            Path(settings.BASE_DIR) / 'static' / 'js' / 'app.js'
        ).read_text(encoding='utf-8')
        self.assertIn(
            "formData.append('version_sheets', extra.version_sheets)", source,
        )
        self.assertIn(
            "document.getElementById('uploadModalVersionSheets')", source,
        )


class UploadAjaxVersionSheetsTests(RegistryModeBase):
    """B-1: полный человеческий путь загрузки версии — через AJAX-вьюху."""

    def _post(self, document, **extra):
        data = {
            'section_id': str(self.section.pk),
            'code': document.code,
            'name': document.name,
            'doc_type': 'drawing',
            'reason_type': 'other',
            'reason_text': 'Изменение по РВИ',
            'file': SimpleUploadedFile('v2.pdf', b'pdf-v2'),
        }
        data.update(extra)
        # Суперпользователь: проверка прав по этапу документа («Опубликовано»)
        # не относится к предмету теста — проверяется путь передачи реестра.
        self.admin.is_superuser = True
        self.admin.save(update_fields=['is_superuser'])
        self.client.force_login(self.admin)
        return self.client.post(
            reverse(
                'storage:document_upload_ajax', args=[self.project.pk],
            ),
            data,
        )

    def _approved_document(self, code='3456-78-АР-40'):
        document = self._document(code, state=Document.STATE_APPROVED)
        self._upload(document)
        create_sheet(document, 1)
        permission = self._approved_permission(document)
        return document, permission

    def test_upload_ajax_refuses_approved_version_without_sheet_list(self):
        document, permission = self._approved_document()
        response = self._post(
            document, change_permission_id=str(permission.pk),
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('реестр', response.json()['error'])
        self.assertEqual(document.versions.count(), 1)

    def test_upload_ajax_accepts_version_with_sheet_list(self):
        document, permission = self._approved_document('3456-78-АР-41')
        response = self._post(
            document,
            change_permission_id=str(permission.pk),
            version_sheets='3, 5–6',
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['status'], 'ok')
        document.refresh_from_db()
        version = document.current_version
        self.assertEqual(version.version_number, 2)
        self.assertEqual(
            list(
                document_sheets(document, version=version)
                .values_list('number', flat=True),
            ),
            [3, 5, 6],
        )


class RegistryScopeNarrowingTests(RegistryModeBase):
    """M-3: свой реестр — только у версии, в которую вносятся изменения."""

    def _approved_document(self, code='3456-78-АР-42'):
        document = self._document(code, state=Document.STATE_APPROVED)
        self._upload(document)
        for number in (1, 2):
            DocumentSheet.objects.create(document=document, number=number)
        permission = self._approved_permission(document)
        version = self._upload(
            document, 'v2.pdf',
            reason_type='other', reason_text='Изменение по РВИ',
            change_permission=permission,
        )
        return document, version

    def test_first_version_is_not_a_change(self):
        document, change_version = self._approved_document()
        baseline = document.versions.get(version_number=1)
        self.assertFalse(version_registry_applies(baseline))
        self.assertTrue(version_registry_applies(change_version))
        # Первая (утверждённая) версия живёт в общем реестре документа.
        self.assertIsNone(registry_scope(document, baseline))
        self.assertEqual(registry_scope(document, change_version), change_version)

    def test_page_keeps_document_registry_visible_for_baseline(self):
        document, _version = self._approved_document('3456-78-АР-43')
        baseline = document.versions.get(version_number=1)
        document.current_version = baseline
        document.save(update_fields=['current_version'])
        self.admin.is_superuser = True
        self.admin.save(update_fields=['is_superuser'])
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse('storage:document_sheets', args=[document.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['scope_version'], None)
        self.assertEqual(
            [sheet.number for sheet in response.context['sheets']], [1, 2],
        )

    def test_history_stays_visible_for_change_version(self):
        document, change_version = self._approved_document('3456-78-АР-44')
        self.admin.is_superuser = True
        self.admin.save(update_fields=['is_superuser'])
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse('storage:document_sheets', args=[document.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['scope_version'], change_version)
        # Реестр версии пуст, история согласования показана отдельным блоком.
        self.assertContains(response, 'data-role="sheet-registry-history"')
        self.assertContains(response, 'data-role="sheet-history-row"', count=2)


class VersionTotalScopeTests(RegistryModeBase):
    """M-5: «Всего листов» версии считается в правильной области."""

    def test_shared_version_total_uses_document_registry(self):
        document = self._document('3456-78-АР-45')
        self._upload(document)
        create_sheet(document, 1)
        create_sheet(document, 2)
        permission = self._approved_permission(document)
        self._upload(
            document, 'v2.pdf',
            reason_type='other', reason_text='Изменение по РВИ',
            change_permission=permission,
        )
        self.admin.is_superuser = True
        self.admin.save(update_fields=['is_superuser'])
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse('storage:document_sheets', args=[document.pk]),
        )
        item = response.context['versions'][0]
        self.assertFalse(item['has_own_registry'])
        self.assertEqual(item['registry_total'], 2)


class Form10HistoryTotalTests(RegistryModeBase):
    """M-3: «Всего листов» не «нет данных» там, где состав документа есть."""

    def test_total_falls_back_to_document_registry(self):
        document = self._document(
            '3456-78-АР-46', state=Document.STATE_APPROVED,
        )
        self._upload(document)
        for number in (1, 2, 3):
            DocumentSheet.objects.create(document=document, number=number)
        permission = self._approved_permission(document)
        self._upload(
            document, 'v2.pdf',
            reason_type='other', reason_text='Изменение по РВИ',
            change_permission=permission,
        )
        rows = get_document_change_registration_rows(document)
        self.assertEqual(rows[-1]['total_sheets'], '3')


class SheetActionScopeTests(RegistryModeBase):
    """M-6: прямой POST не правит строку там, где реестр не ведётся."""

    def _action_url(self, document, sheet):
        return reverse(
            'storage:document_sheet_action',
            args=[document.pk, sheet.pk],
        )

    def test_wip_document_sheet_cannot_be_edited_by_direct_post(self):
        document = self._document(
            '3456-78-АР-47', state=Document.STATE_WIP_DRAFT,
        )
        version = self._upload(document)
        # Строка существует (появилась до перехода в «В работе»).
        sheet = DocumentSheet.objects.create(
            document=document, version=version, number=7, title='Старый',
        )
        self.admin.is_superuser = True
        self.admin.save(update_fields=['is_superuser'])
        self.client.force_login(self.admin)
        response = self.client.post(
            self._action_url(document, sheet),
            {'action': 'update', 'number': '8'},
            follow=True,
        )
        self.assertContains(response, 'реестр листов не ведётся')
        sheet.refresh_from_db()
        self.assertEqual(sheet.number, 7)
        self.assertTrue(DocumentSheet.objects.filter(pk=sheet.pk).exists())

    def test_row_of_foreign_scope_is_not_edited(self):
        document = self._document('3456-78-АР-48')
        version = self._upload(document)
        create_sheet(document, 1)
        # Строка «области версии» у документа «На согласовании»: его реестр
        # общий, поэтому такая строка вне области — POST не должен её менять.
        sheet = DocumentSheet.objects.create(
            document=document, version=version, number=9, title='Чужая область',
        )
        self.admin.is_superuser = True
        self.admin.save(update_fields=['is_superuser'])
        self.client.force_login(self.admin)
        response = self.client.post(
            self._action_url(document, sheet),
            {'action': 'update', 'number': '10'},
            follow=True,
        )
        self.assertContains(response, 'другой области реестра')
        sheet.refresh_from_db()
        self.assertEqual(sheet.number, 9)


class MigrationVerdictTests(RegistryModeBase):
    """M-1 / M-2: миграция 0072 — по правилу владельца и обратима."""

    def _shared_with_changes(self, code='3456-78-АР-50'):
        document = self._document(code)
        self._upload(document)
        create_sheet(document, 1)
        permission = self._approved_permission(document)
        version = self._upload(
            document, 'v2.pdf',
            reason_type='other', reason_text='Изменение по РВИ',
            change_permission=permission,
        )
        set_version_sheet_changes(version, changed='1')
        return document, version

    def _approved_with_version_registry(self, code='3456-78-АР-51'):
        document = self._document(code, state=Document.STATE_APPROVED)
        self._upload(document)
        for number in (1, 2):
            DocumentSheet.objects.create(document=document, number=number)
        permission = self._approved_permission(document)
        version = self._upload(
            document, 'v2.pdf',
            reason_type='other', reason_text='Изменение по РВИ',
            change_permission=permission,
        )
        copy_document_registry_to_version(version)
        set_version_sheet_changes(version, changed='1')
        return document, version

    def test_forward_skips_documents_where_registry_is_shared(self):
        document, _version = self._shared_with_changes()
        migration_0072.forward_per_version_registries(django_apps, None)
        self.assertFalse(
            DocumentSheet.objects.filter(
                document=document, version__isnull=False,
            ).exists(),
        )

    def test_forward_then_backward_keeps_data(self):
        document, version = self._approved_with_version_registry()
        changes_before = VersionSheetChange.objects.filter(
            version=version,
        ).count()
        self.assertTrue(
            DocumentSheet.objects.filter(
                document=document, version=version,
            ).exists(),
        )
        migration_0072.forward_per_version_registries(django_apps, None)
        migration_0072.backward_document_registries(django_apps, None)

        # Реестры версий влились в общий реестр, данные не потеряны.
        self.assertFalse(
            DocumentSheet.objects.filter(
                document=document, version__isnull=False,
            ).exists(),
        )
        self.assertEqual(
            VersionSheetChange.objects.filter(version=version).count(),
            changes_before,
        )
        for change in VersionSheetChange.objects.filter(version=version):
            self.assertIsNone(change.sheet.version_id)
        # Предусловие возврата безусловного ключа (document, number): пар нет.
        pairs = list(
            DocumentSheet.objects.filter(document=document)
            .values_list('number', flat=True),
        )
        self.assertEqual(len(pairs), len(set(pairs)))

    def test_forward_is_idempotent_for_approved_document(self):
        document, version = self._approved_with_version_registry(
            '3456-78-АР-52',
        )
        migration_0072.forward_per_version_registries(django_apps, None)
        # Повторный проход не должен ломать частичный ключ версии.
        self.assertTrue(
            DocumentSheet.objects.filter(
                document=document, version=version,
            ).exists(),
        )
        self.assertEqual(
            registry_mode(document), REGISTRY_VERSION,
        )
        self.assertEqual(total_sheets(document), 2)


class DocsConsistencyTests(TestCase):
    """M-4: нормативные доки не описывают снятый гейт формы 9."""

    def _doc(self, name):
        path = Path(settings.BASE_DIR) / 'docs' / name
        return path.read_text(encoding='utf-8')

    def test_docs_have_no_removed_form9_gate(self):
        for name in ('ARCHITECTURE.md', 'MASTER_SPEC_4.0.md', 'PROGRESS.md'):
            text = self._doc(name)
            # Снятый гейт нельзя описывать как действующий.
            self.assertNotIn('form9_unavailable_reason', text, name)
        progress = self._doc('PROGRESS.md')
        # Журнал R20-v2 не заявляет тестов формы 9 и фиксирует снятие гейта.
        self.assertNotIn('в HTML и PDF, форма 9,', progress)
        self.assertIn('гейт формы 9 снят', progress)

    def test_architecture_states_form9_is_printed_as_before(self):
        text = self._doc('ARCHITECTURE.md')
        self.assertIn('форма 9 по РВИ печатается как прежде', text)
