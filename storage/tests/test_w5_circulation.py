"""W5-2 (пересмотренная постановка): выдача электронных копий архивных документов по РВИ.

Проверяются: создание записи журнала (поля сохраняются); несколько
одновременных выдач разрешены; выдача только при документе в Архиве и
утверждённом РВИ; выдаёт только Руководитель (ГИП/developer/viewer —
отказ); автозакрытие выдач при загрузке версии со статусом А в Архив;
insert-only записи (кроме returned_at); скачивание PDF 9/9а открыто всем
с доступом к проекту.
"""

import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, override_settings
from django.utils import timezone

from storage.domain.models import (
    ChangePermission,
    ChangePermissionDocument,
    ChangePermissionOriginal,
    Company,
    Document,
    Project,
    ProjectMembership,
    Section,
    UserProfile,
)
from storage.domain.services import (
    approve_change_permission,
    can_download_change_permission_original,
    can_issue_document_copy,
    create_change_permission_draft,
    create_project,
    get_accessible_documents,
    issue_document_copy,
    upload_document,
)

User = get_user_model()


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class DocumentCopyIssueTestBase(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_root = tempfile.mkdtemp()
        cls._override = override_settings(MEDIA_ROOT=cls._media_root)
        cls._override.enable()
        cls.addClassCleanup(cls._override.disable)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._media_root, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.company = Company.objects.create(name='Копии Организация')
        self.manager = User.objects.create_user(
            username='copy_manager', password='pass123',
        )
        UserProfile.objects.update_or_create(
            user=self.manager,
            defaults={'role': 'manager', 'company': self.company},
        )
        self.gip = User.objects.create_user(
            username='copy_gip', password='pass123',
        )
        UserProfile.objects.update_or_create(
            user=self.gip,
            defaults={'role': 'gip', 'company': self.company},
        )
        self.admin = User.objects.create_user(
            username='copy_admin', password='pass123',
        )
        UserProfile.objects.update_or_create(
            user=self.admin,
            defaults={'role': 'admin', 'company': self.company},
        )
        self.developer = User.objects.create_user(
            username='copy_dev', password='pass123',
        )
        UserProfile.objects.update_or_create(
            user=self.developer,
            defaults={'role': 'developer', 'company': self.company},
        )
        self.viewer = User.objects.create_user(
            username='copy_viewer', password='pass123',
        )
        UserProfile.objects.update_or_create(
            user=self.viewer,
            defaults={'role': 'viewer', 'company': self.company},
        )
        self.project = create_project(
            company=self.company,
            code='COPY-001',
            name='Объект копий',
            gip=self.gip,
            created_by=self.admin,
        )
        self.section = Section.objects.create(
            project=self.project,
            code='АР',
            name='Архитектурные решения',
            order=1,
        )
        # Получатель копии должен иметь доступ к проекту РВИ: разработчик и
        # наблюдатель — участники проекта (матрица доступа W4-2 без изменений;
        # наблюдателю РВИ по-прежнему не видно, поэтому получателем он не будет).
        ProjectMembership.objects.create(
            project=self.project,
            user=self.developer,
            role_in_project='developer',
        )
        ProjectMembership.objects.create(
            project=self.project,
            user=self.viewer,
            role_in_project='viewer',
        )
        self.document = Document.objects.create(
            project=self.project,
            section=self.section,
            code='COPY-DOC',
            name='Документ копии',
            doc_type='drawing',
            state=Document.STATE_ARCHIVED,
            created_by=self.manager,
        )
        self.permission = create_change_permission_draft(
            self.gip,
            self.project,
            content='Изменить планировку',
            reason_code='1',
            note='Примечание',
        )
        ChangePermissionDocument.objects.create(
            permission=self.permission,
            document=self.document,
            change_number=1,
            sheets='1',
        )
        self.approved = approve_change_permission(self.manager, self.permission)

    def _upload_archive_version(self, user, document, **kwargs):
        from django.core.files.uploadedfile import SimpleUploadedFile
        file = SimpleUploadedFile(
            'archive_return.pdf',
            b'%PDF-1.4 archive-return',
            content_type='application/pdf',
        )
        return upload_document(
            user=user,
            project=document.project,
            section=document.section,
            code=document.code,
            name=document.name,
            doc_type=document.doc_type,
            file=file,
            folder=document.folder,
            reason_type='other',
            reason_text='Возврат в Архив',
            **kwargs,
        )


class IssueDocumentCopyTests(DocumentCopyIssueTestBase):
    def test_issue_creates_journal_record_preserves_fields(self):
        issue = issue_document_copy(
            self.manager, self.approved, self.document, self.developer,
            basis='РВИ %s' % self.approved.code,
        )

        self.assertEqual(issue.change_permission_id, self.approved.pk)
        self.assertEqual(issue.document_id, self.document.pk)
        self.assertEqual(issue.issued_to_id, self.developer.pk)
        self.assertEqual(issue.issued_by_id, self.manager.pk)
        self.assertEqual(issue.basis, 'РВИ %s' % self.approved.code)
        self.assertIsNotNone(issue.issued_at)
        self.assertIsNone(issue.returned_at)

    def test_multiple_concurrent_issues_allowed(self):
        first = issue_document_copy(
            self.manager, self.approved, self.document, self.developer, basis='первая',
        )
        second = issue_document_copy(
            self.manager, self.approved, self.document, self.gip, basis='вторая',
        )

        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(
            self.document.copy_issues.filter(returned_at__isnull=True).count(),
            2,
        )

    def test_issue_requires_document_in_archive(self):
        # Обход FSM: прямая запись состояния (переход Архив→WIP недоступен без
        # прав администратора, тесту нужен документ вне Архива).
        Document.objects.filter(pk=self.document.pk).update(
            state=Document.STATE_WIP_DRAFT,
        )
        self.document.refresh_from_db()

        with self.assertRaises(ValidationError):
            issue_document_copy(
                self.manager, self.approved, self.document, self.developer, basis='x',
            )

    def test_issue_requires_approved_change_permission(self):
        draft = create_change_permission_draft(
            self.gip, self.project, content='Черновик', reason_code='1',
        )

        with self.assertRaises(ValidationError):
            issue_document_copy(
                self.manager, draft, self.document, self.developer, basis='x',
            )

    def test_issue_requires_document_in_permission(self):
        other_document = Document.objects.create(
            project=self.project,
            section=self.section,
            code='COPY-OTHER',
            name='Другой документ',
            doc_type='drawing',
            state=Document.STATE_ARCHIVED,
            created_by=self.manager,
        )

        with self.assertRaises(ValidationError):
            issue_document_copy(
                self.manager, self.approved, other_document, self.developer, basis='x',
            )

    def test_issue_requires_basis(self):
        with self.assertRaises(ValueError):
            issue_document_copy(
                self.manager, self.approved, self.document, self.developer, basis='',
            )

    def test_issue_to_self_is_allowed(self):
        issue = issue_document_copy(
            self.manager, self.approved, self.document, self.manager, basis='себе',
        )
        self.assertEqual(issue.issued_to_id, self.manager.pk)


class IssueDocumentCopyRightsTests(DocumentCopyIssueTestBase):
    def test_manager_can_issue(self):
        self.assertTrue(can_issue_document_copy(self.manager, self.approved))

    def test_gip_cannot_issue(self):
        self.assertFalse(can_issue_document_copy(self.gip, self.approved))

    def test_developer_cannot_issue(self):
        self.assertFalse(can_issue_document_copy(self.developer, self.approved))

    def test_viewer_cannot_issue(self):
        self.assertFalse(can_issue_document_copy(self.viewer, self.approved))

    def test_issue_by_gip_is_denied(self):
        with self.assertRaises(PermissionDenied):
            issue_document_copy(
                self.gip, self.approved, self.document, self.developer, basis='x',
            )

    def test_issue_by_developer_is_denied(self):
        with self.assertRaises(PermissionDenied):
            issue_document_copy(
                self.developer, self.approved, self.document, self.developer, basis='x',
            )

    def test_recipient_must_have_project_access(self):
        outsider = User.objects.create_user(
            username='copy_outsider', password='pass123',
        )
        UserProfile.objects.update_or_create(
            user=outsider,
            defaults={'role': 'developer', 'company': self.company},
        )

        with self.assertRaises(PermissionDenied):
            issue_document_copy(
                self.manager, self.approved, self.document, outsider, basis='x',
            )


class AutoCloseCopyIssuesTests(DocumentCopyIssueTestBase):
    def _seed_first_version(self):
        """W7 (решение владельца 01.12.2026): первая версия — не изменение,
        РВИ к ней не подаётся. Фикстура создавала архивную карточку без
        версий сразу; для сценария «возврат в Архив по РВИ» нужен реальный
        прототип: версия №1 (без РВИ), затем версия №2 по РВИ."""
        self._upload_archive_version(self.admin, self.document)

    def test_archive_return_closes_open_issues(self):
        issue_document_copy(
            self.manager, self.approved, self.document, self.developer, basis='первая',
        )
        issue_document_copy(
            self.manager, self.approved, self.document, self.gip, basis='вторая',
        )
        self._seed_first_version()

        version = self._upload_archive_version(
            self.admin, self.document, change_permission=self.approved,
        )

        self.document.refresh_from_db()
        open_issues = self.document.copy_issues.filter(returned_at__isnull=True)
        self.assertEqual(open_issues.count(), 0)
        self.assertEqual(
            self.document.copy_issues.filter(returned_at__isnull=False).count(),
            2,
        )

    def test_autoclose_does_not_touch_already_returned(self):
        issue = issue_document_copy(
            self.manager, self.approved, self.document, self.developer, basis='x',
        )
        from storage.domain.models import DocumentCopyIssue
        DocumentCopyIssue.objects.filter(pk=issue.pk).update(
            returned_at=timezone.now() - timezone.timedelta(days=1),
        )
        self._seed_first_version()

        self._upload_archive_version(
            self.admin, self.document, change_permission=self.approved,
        )

        issue.refresh_from_db()
        self.assertLess(issue.returned_at, timezone.now())


class CopyIssueInsertOnlyTests(DocumentCopyIssueTestBase):
    def test_issue_record_insert_only_except_returned_at(self):
        issue = issue_document_copy(
            self.manager, self.approved, self.document, self.developer, basis='x',
        )
        issue.basis = 'подменённое основание'
        with self.assertRaises(ValidationError):
            issue.save()

        with self.assertRaises(ValidationError):
            issue.delete()

    def test_returned_at_update_is_allowed(self):
        issue = issue_document_copy(
            self.manager, self.approved, self.document, self.developer, basis='x',
        )
        issue.returned_at = timezone.now()
        issue.save(update_fields=['returned_at'])
        issue.refresh_from_db()
        self.assertIsNotNone(issue.returned_at)


class OriginalDownloadAccessTests(DocumentCopyIssueTestBase):
    def test_download_pdf_open_to_project_access(self):
        # Подлинник формы 9/9а записан при утверждении РВИ (W4-2) и неизменяем.
        original = ChangePermissionOriginal.objects.get(
            permission=self.approved,
            record_type=ChangePermissionOriginal.TYPE_APPROVAL,
        )

        self.assertTrue(can_download_change_permission_original(self.manager, original))
        self.assertTrue(can_download_change_permission_original(self.gip, original))
        self.assertTrue(can_download_change_permission_original(self.developer, original))
        self.assertFalse(can_download_change_permission_original(self.viewer, original))
