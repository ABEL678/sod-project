"""Р20-v2: три режима реестра листов (решение владельца 16.12.2026).

Проверяем ровно то, что решил владелец:

1. документ «На согласовании» — реестр **общий на документ**;
2. документ **ранее утверждён** и в него вносятся изменения — реестр **свой
   у каждой такой версии**;
3. документ «В работе» — реестр **не ведётся**, формы 9 и 10 **не
   формируются** (показывается причина, а не пустой документ);
4. заполнение реестра при загрузке новой версии **обязательно** там, где
   реестр ведётся, и не требуется там, где не ведётся.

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
    copy_document_registry_to_version,
    create_sheet,
    document_sheets,
    import_affected_sheets,
    set_version_sheet_changes,
    total_sheets,
)
from storage.domain.services.sheet_registry_policy import (
    FORM_10_NOT_PRINTED_REASON,
    REGISTRY_DOCUMENT,
    REGISTRY_NONE,
    REGISTRY_VERSION,
    registry_mode,
)
from storage.domain.sheet_models import DocumentSheet

User = get_user_model()


class RegistryModeBase(TestCase):
    """Проект, раздел, пользователи; документы в трёх состояниях."""

    def setUp(self):
        self.company = Company.objects.create(name='Режимы реестра')
        self.admin = self._user('rv2-admin', 'admin')
        self.gip = self._user('rv2-gip', 'gip')
        self.project = create_project(
            company=self.company,
            code='R20-V2',
            name='Пилотный объект',
            gip=self.gip,
            created_by=self.admin,
            base_code='3456-78',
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
            user=user, defaults={'role': role, 'company': self.company},
        )
        return user

    def _document(self, code='3456-78-АР', state=Document.STATE_SHARED):
        return Document.objects.create(
            project=self.project,
            section=self.section,
            code=code,
            name=f'Документ {code}',
            doc_type='drawing',
            state=state,
            created_by=self.admin,
        )

    def _upload(self, document, filename='v1.pdf', *, reason_type='initial',
                reason_text='', change_permission=None, version_sheets='',
                require_sheet_registry=False):
        """Загрузка версии через единственного писателя — upload_document."""
        version = upload_document(
            user=self.gip,
            project=self.project,
            section=self.section,
            code=document.code,
            name=document.name,
            doc_type='drawing',
            file=SimpleUploadedFile(filename, b'pdf-' + filename.encode()),
            reason_type=reason_type,
            reason_text=reason_text,
            change_permission=change_permission,
            version_sheets=version_sheets,
            require_sheet_registry=require_sheet_registry,
            skip_zone_check=True,
            skip_section_write_check=True,
        )
        # Локальный объект документа обновляем: реестр версии берёт текущую
        # версию, а она появилась внутри транзакции upload_document.
        document.refresh_from_db()
        return version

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


class RegistryModeTests(RegistryModeBase):
    """Режим реестра определяется состоянием документа."""

    def test_three_modes(self):
        wip = self._document('3456-78-АР-1', state=Document.STATE_WIP_DRAFT)
        shared = self._document('3456-78-АР-2', state=Document.STATE_SHARED)
        approved = self._document(
            '3456-78-АР-3', state=Document.STATE_APPROVED,
        )
        self.assertEqual(registry_mode(wip), REGISTRY_NONE)
        self.assertEqual(registry_mode(shared), REGISTRY_DOCUMENT)
        self.assertEqual(registry_mode(approved), REGISTRY_VERSION)

    def test_wip_refuses_registry_with_reason(self):
        document = self._document(state=Document.STATE_WIP_DRAFT)
        with self.assertRaisesMessage(ValidationError, 'В работе'):
            create_sheet(document, 1)
        self.assertEqual(DocumentSheet.objects.filter(document=document).count(), 0)

    def test_wip_form10_not_printed_html_shows_reason(self):
        document = self._document(
            '3456-78-АР-10', state=Document.STATE_WIP_DRAFT,
        )
        self.admin.is_superuser = True
        self.admin.save(update_fields=['is_superuser'])
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse('storage:document_changes_table', args=[document.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, FORM_10_NOT_PRINTED_REASON)
        self.assertNotContains(response, 'data-role="change-table-row"')
        self.assertEqual(get_document_change_registration_rows(document), [])

    def test_wip_form10_pdf_is_explicit_refusal(self):
        document = self._document(
            '3456-78-АР-11', state=Document.STATE_WIP_DRAFT,
        )
        self.admin.is_superuser = True
        self.admin.save(update_fields=['is_superuser'])
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse('storage:document_changes_table_pdf', args=[document.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertGreater(len(b''.join(response.streaming_content)), 500)

    def test_shared_registry_is_common_for_document(self):
        document = self._document()
        self._upload(document)
        create_sheet(document, 1)
        permission = self._approved_permission(document)
        version = self._upload(
            document, 'v2.pdf',
            reason_type='other', reason_text='Изменение',
            change_permission=permission,
        )
        # Одна область: лист, заведённый после первой версии, виден форме 10
        # и второй версии — реестр общий на документ.
        self.assertEqual(total_sheets(document), 1)
        set_version_sheet_changes(version, changed='1')
        self.assertEqual(total_sheets(document), 1)
        self.assertEqual(
            list(document_sheets(document).values_list('number', flat=True)),
            [1],
        )
        self.assertFalse(
            DocumentSheet.objects.filter(version__isnull=False).exists(),
        )


class PerVersionRegistryTests(RegistryModeBase):
    """Ранее утверждённый документ: свой реестр у каждой версии-изменения."""

    def _approved_document(self, code='3456-78-АР-20'):
        """Утверждённый документ: состав листов из согласования + изменение."""
        document = self._document(code, state=Document.STATE_APPROVED)
        self._upload(document)
        # Состав листов, заведённый до утверждения (область документа):
        # строки без версии — история согласования, она не переписывается.
        for number in (1, 2):
            DocumentSheet.objects.create(document=document, number=number)
        permission = self._approved_permission(document)
        version = self._upload(
            document, 'v2.pdf',
            reason_type='other', reason_text='Изменение по РВИ',
            change_permission=permission,
        )
        return document, version

    def test_version_gets_own_registry(self):
        document, version = self._approved_document()
        create_sheet(document, 3, version=version)
        self.assertEqual(total_sheets(document), 2)
        self.assertEqual(total_sheets(document, version=version), 1)
        self.assertEqual(
            DocumentSheet.objects.filter(
                document=document, version=version, number=3,
            ).count(),
            1,
        )

    def test_version_layout_uses_own_registry(self):
        document, version = self._approved_document()
        create_sheet(document, 3, version=version)
        set_version_sheet_changes(version, changed='3')
        rows = get_document_change_registration_rows(document)
        self.assertEqual(rows[-1]['changed_sheets'], '3')
        # «Всего листов в док.» — состав реестра этой версии.
        self.assertEqual(rows[-1]['total_sheets'], '1')

    def test_layout_refuses_sheet_of_document_registry(self):
        document, version = self._approved_document()
        with self.assertRaisesMessage(ValidationError, 'нет в реестре'):
            set_version_sheet_changes(version, changed='1')

    def test_copy_document_registry_into_version(self):
        document, version = self._approved_document()
        added = copy_document_registry_to_version(version)
        self.assertEqual(added, 2)
        self.assertEqual(total_sheets(document, version=version), 2)
        # Идемпотентно: повтор ничего не добавляет.
        self.assertEqual(copy_document_registry_to_version(version), 0)

    def test_import_from_journal_fills_version_registry(self):
        document, version = self._approved_document()
        create_sheet(document, 3, version=version)
        # Перенос из журнала «затронутых листов» наполняет реестр версии.
        entry = version.changeset_entries.filter(
            entry_type='version_release',
        ).first()
        entry.affected_sheets = '5'
        entry.save(update_fields=['affected_sheets'])
        result = import_affected_sheets(version)
        self.assertEqual(result['changed'], [5])
        self.assertEqual(total_sheets(document, version=version), 2)


class UploadRegistryRequiredTests(RegistryModeBase):
    """Обязательность заполнения реестра при загрузке новой версии."""

    def test_second_version_of_shared_document_without_registry_is_refused(self):
        document = self._document('3456-78-АР-30')
        self._upload(document)
        permission = self._approved_permission(document)
        with self.assertRaisesMessage(ValidationError, 'реестр листов обязателен'):
            self._upload(
                document, 'v2.pdf',
                reason_type='other', reason_text='Изменение',
                change_permission=permission,
                require_sheet_registry=True,
            )
        self.assertEqual(document.versions.count(), 1)

    def test_filled_document_registry_satisfies_requirement(self):
        document = self._document('3456-78-АР-31')
        self._upload(document)
        create_sheet(document, 1)
        permission = self._approved_permission(document)
        version = self._upload(
            document, 'v2.pdf',
            reason_type='other', reason_text='Изменение',
            change_permission=permission, require_sheet_registry=True,
        )
        self.assertEqual(version.version_number, 2)

    def test_first_version_needs_no_registry(self):
        document = self._document('3456-78-АР-32')
        version = self._upload(
            document, 'v1.pdf', require_sheet_registry=True,
        )
        self.assertEqual(version.version_number, 1)

    def test_wip_second_version_needs_no_registry(self):
        document = self._document(
            '3456-78-АР-33', state=Document.STATE_WIP_DRAFT,
        )
        self._upload(document)
        version = self._upload(
            document, 'v2.pdf',
            reason_type='other', reason_text='Правка рабочей версии',
            require_sheet_registry=True,
        )
        self.assertEqual(version.version_number, 2)
        self.assertEqual(DocumentSheet.objects.filter(document=document).count(), 0)

    def test_approved_version_requires_own_sheet_list(self):
        document = self._document(
            '3456-78-АР-34', state=Document.STATE_APPROVED,
        )
        self._upload(document)
        create_sheet(document, 1)
        permission = self._approved_permission(document)
        with self.assertRaisesMessage(ValidationError, 'свой реестр'):
            self._upload(
                document, 'v2.pdf',
                reason_type='other', reason_text='Изменение по РВИ',
                change_permission=permission, require_sheet_registry=True,
            )
        self.assertEqual(document.versions.count(), 1)

    def test_upload_with_sheet_list_fills_version_registry(self):
        document = self._document(
            '3456-78-АР-35', state=Document.STATE_APPROVED,
        )
        self._upload(document)
        create_sheet(document, 1)
        permission = self._approved_permission(document)
        version = self._upload(
            document, 'v2.pdf',
            reason_type='other', reason_text='Изменение по РВИ',
            change_permission=permission, version_sheets='3, 5–6',
            require_sheet_registry=True,
        )
        self.assertEqual(
            list(
                document_sheets(document, version=version)
                .values_list('number', flat=True),
            ),
            [3, 5, 6],
        )
        # Вид изменения не догадывается: раскладка осталась пустой.
        self.assertEqual(
            version.sheet_changes.count(), 0,
        )
