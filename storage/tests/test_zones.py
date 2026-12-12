from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, TransactionTestCase

from storage.apps import _handle_post_migrate, _schema_ready
from storage.domain.models import (
    ChangeSetEntry,
    Company,
    Document,
    Folder,
    Project,
    Section,
    UserProfile,
    User,
)
from storage.domain.services import (
    add_change_permission_document,
    approve_change_permission,
    check_zone_permission,
    create_project,
    create_change_permission_draft,
    create_folder,
    create_section,
    move_document,
    transition_document_zone,
    upload_document,
    _effective_zone,
    _ensure_project_zones,
)
from issues.models import Issue
from issues.services import APPROVAL_BLOCKED_MESSAGE

User = get_user_model()


def _create_test_data():
    """Создаёт базовые объекты для тестов."""
    company = Company.objects.create(name='Test Corp')
    admin = User.objects.create_user(
        username='admin', password='pass123'
    )
    UserProfile.objects.update_or_create(user=admin, defaults={'role': 'admin', 'company': company})[0]
    
    gip = User.objects.create_user(username='gip', password='pass123')
    gip_profile = UserProfile.objects.update_or_create(user=gip, defaults={'role': 'gip', 'company': company})[0]
    
    developer = User.objects.create_user(username='eng', password='pass123')
    developer_profile = UserProfile.objects.update_or_create(user=developer, defaults={'role': 'developer', 'company': company})[0]
    
    viewer = User.objects.create_user(username='viewer', password='pass123')
    UserProfile.objects.update_or_create(user=viewer, defaults={'role': 'viewer', 'company': company})[0]
    
    # Используем create_project для авто-создания зон
    project = create_project(
        company=company,
        code='TEST-001',
        name='Test Project',
        customer_id=None,
        gip=gip,
        created_by=admin,
    )
    section = Section.objects.create(
        project=project, code='АР', name='Архитектурные решения', order=1
    )
    # Добавляем section в allowed_sections инженера
    developer_profile.allowed_sections.add(section)
    
    return {
        'company': company,
        'admin': admin,
        'gip': gip,
        'developer': developer,
        'viewer': viewer,
        'project': project,
        'section': section,
    }


class ZoneFolderCreationTest(TestCase):
    """Тесты создания зон при создании проекта."""

    def setUp(self):
        data = _create_test_data()
        self.admin = data['admin']
        self.project = data['project']

    def test_create_project_creates_zones(self):
        """При создании проекта автоматически создаются 4 зоны."""
        zones = Folder.objects.filter(
            project=self.project, zone__in=dict(Folder.ZONE_CHOICES)
        )
        self.assertEqual(zones.count(), 4)
        zone_codes = set(zones.values_list('zone', flat=True))
        self.assertEqual(zone_codes, {'WIP', 'SHARED', 'PUBLISHED', 'ARCHIVE'})

    def test_zone_names_and_order(self):
        """Зоны создаются с правильными именами и порядком."""
        wip = Folder.objects.get(project=self.project, zone='WIP')
        shared = Folder.objects.get(project=self.project, zone='SHARED')
        published = Folder.objects.get(project=self.project, zone='PUBLISHED')
        archive = Folder.objects.get(project=self.project, zone='ARCHIVE')

        self.assertEqual(wip.name, '01. В работе')
        self.assertEqual(wip.order, 1)
        self.assertEqual(shared.name, '02. На согласовании')
        self.assertEqual(shared.order, 2)
        self.assertEqual(published.name, '03. Опубликовано')
        self.assertEqual(published.order, 3)
        self.assertEqual(archive.name, '04. Архив')
        self.assertEqual(archive.order, 4)

    def test_zones_have_no_section(self):
        """Корневые зоны не привязаны к разделу."""
        zones = Folder.objects.filter(
            project=self.project, zone__in=dict(Folder.ZONE_CHOICES)
        )
        for zone in zones:
            self.assertIsNone(zone.section)
            self.assertIsNone(zone.parent)


class PlacementStageIndependenceTest(TestCase):
    """Размещение и этап жизненного цикла — независимые атрибуты."""

    def setUp(self):
        data = _create_test_data()
        self.admin = data['admin']
        self.project = data['project']
        self.section = data['section']

        # Получаем зоны
        self.wip_folder = Folder.objects.get(project=self.project, zone='WIP')
        self.shared_folder = Folder.objects.get(project=self.project, zone='SHARED')
        self.published_folder = Folder.objects.get(
            project=self.project, zone='PUBLISHED'
        )
        self.archive_folder = Folder.objects.get(project=self.project, zone='ARCHIVE')

    def _create_document(self, folder=None):
        from django.core.files.uploadedfile import SimpleUploadedFile

        file = SimpleUploadedFile(
            'test.pdf', b'%PDF-1.4 test content', content_type='application/pdf'
        )
        upload_document(
            user=self.admin,
            project=self.project,
            section=self.section,
            code='TEST-001',
            name='Test Document',
            doc_type='drawing',
            file=file,
            folder=folder,
            reason_text='Тестовая причина',
        )
        return Document.objects.get(
            project=self.project, section=self.section, code='TEST-001'
        )

    def _make_ready_to_share(self, doc):
        doc.state = Document.STATE_WIP_READY
        doc._from_service = True
        doc.save(update_fields=['state'])
        return doc

    def test_drag_into_stage_folder_does_not_change_stage(self):
        """DnD не меняет этап жизненного цикла — только размещение."""
        doc = self._create_document(self.wip_folder)
        self.assertEqual(doc.status, 'draft')

        for target in (
            self.shared_folder,
            self.published_folder,
            self.archive_folder,
        ):
            with self.assertRaises(PermissionDenied):
                move_document(self.admin, doc, target)

        doc.refresh_from_db()
        self.assertEqual(doc.folder, self.wip_folder)
        self.assertEqual(doc.status, 'draft')

    def test_workflow_to_shared_changes_stage(self):
        """Переход в SHARED выполняется workflow-действием."""
        doc = self._make_ready_to_share(
            self._create_document(self.wip_folder)
        )

        transition_document_zone(self.admin, doc, 'submit_review')
        doc.refresh_from_db()
        self.assertEqual(doc.status, 'in_review')
        # W7: рассмотрения не было (ни замечаний, ни записи журнала).
        self.assertEqual(doc.suitability_code, '')

    def test_workflow_to_published_changes_stage(self):
        """Переход в PUBLISHED выполняется workflow-действием."""
        doc = self._make_ready_to_share(
            self._create_document(self.wip_folder)
        )
        transition_document_zone(self.admin, doc, 'submit_review')
        transition_document_zone(self.admin, doc, 'publish')

        doc.refresh_from_db()
        self.assertEqual(doc.status, 'approved')
        self.assertEqual(doc.suitability_code, 'A')

    def test_workflow_to_archive_changes_stage(self):
        """Переход в ARCHIVE выполняется workflow-действием."""
        doc = self._make_ready_to_share(
            self._create_document(self.wip_folder)
        )
        transition_document_zone(self.admin, doc, 'submit_review')
        transition_document_zone(self.admin, doc, 'publish')
        transition_document_zone(self.admin, doc, 'archive')

        doc.refresh_from_db()
        self.assertEqual(doc.status, 'archived')
        self.assertEqual(doc.suitability_code, 'A')

    def test_return_from_shared_changes_status(self):
        """Возврат из SHARED в WIP выполняется workflow-действием."""
        doc = self._make_ready_to_share(
            self._create_document(self.wip_folder)
        )
        transition_document_zone(self.admin, doc, 'submit_review')
        doc.refresh_from_db()
        self.assertEqual(doc.status, 'in_review')

        transition_document_zone(self.admin, doc, 'return_wip')
        doc.refresh_from_db()
        self.assertEqual(doc.status, 'draft')
        # W7: рассмотрения не было — бейджа нет.
        self.assertEqual(doc.suitability_code, '')

    def test_move_without_folder_preserves_status(self):
        """Перемещение в None не меняет статус."""
        doc = self._create_document(self.wip_folder)
        original_status = doc.status
        move_document(self.admin, doc, None)
        doc.refresh_from_db()
        self.assertEqual(doc.status, original_status)


class UploadStageIndependenceTest(TestCase):
    """Повторная загрузка версии не меняет этап жизненного цикла.

    Решение владельца 27.11.2026 (вариант 1): этап меняется только через
    transition_document_zone(); загрузка новой версии — не исключение.
    """

    def setUp(self):
        data = _create_test_data()
        self.admin = data['admin']
        self.gip = data['gip']
        self.project = data['project']
        self.section = data['section']

        self.wip_folder = Folder.objects.get(project=self.project, zone='WIP')
        self.shared_folder = Folder.objects.get(project=self.project, zone='SHARED')
        self.published_folder = Folder.objects.get(
            project=self.project, zone='PUBLISHED'
        )
        self.archive_folder = Folder.objects.get(project=self.project, zone='ARCHIVE')

    def _make_file(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return SimpleUploadedFile(
            'test.pdf', b'%PDF-1.4 test content', content_type='application/pdf'
        )

    def _upload(self, folder=None, code='UPL-STAGE', change_permission=None):
        upload_document(
            user=self.admin,
            project=self.project,
            section=self.section,
            code=code,
            name='Документ этапа',
            doc_type='drawing',
            file=self._make_file(),
            folder=folder,
            reason_text='Тестовая причина',
            change_permission=change_permission,
        )
        return Document.objects.get(
            project=self.project, section=self.section, code=code
        )

    def _approved_permission(self, document):
        """Утверждённое РВИ с нерасходованным изменением для документа."""
        permission = create_change_permission_draft(
            self.gip, self.project, content='Изменение по W4-2',
        )
        add_change_permission_document(self.gip, permission, document)
        approve_change_permission(self.gip, permission)
        return permission

    def _make_ready(self, doc):
        doc.state = Document.STATE_WIP_READY
        doc._from_service = True
        doc.save(update_fields=['state'])
        return doc

    def test_reupload_into_foreign_stage_folder_keeps_stage(self):
        """Загрузка версии в системную папку другого этапа не меняет этап."""
        doc = self._upload(folder=self.wip_folder)
        self.assertEqual(doc.state, Document.STATE_WIP_DRAFT)

        self._upload(folder=self.shared_folder)

        doc.refresh_from_db()
        self.assertEqual(doc.state, Document.STATE_WIP_DRAFT)
        self.assertEqual(doc.status, 'draft')
        self.assertEqual(doc.versions.count(), 2)

    def test_reupload_on_shared_stage_keeps_stage(self):
        """Повторная загрузка документа на этапе SHARED этап не меняет."""
        doc = self._make_ready(self._upload(folder=self.wip_folder))
        transition_document_zone(self.admin, doc, 'submit_review')
        doc.refresh_from_db()
        self.assertEqual(doc.state, Document.STATE_SHARED)

        permission = self._approved_permission(doc)
        self._upload(folder=self.wip_folder, change_permission=permission)

        doc.refresh_from_db()
        self.assertEqual(doc.state, Document.STATE_SHARED)
        self.assertEqual(doc.status, 'in_review')

    def test_reupload_on_published_stage_keeps_stage(self):
        """Повторная загрузка документа на этапе PUBLISHED этап не меняет."""
        doc = self._make_ready(self._upload(folder=self.wip_folder))
        transition_document_zone(self.admin, doc, 'submit_review')
        transition_document_zone(self.admin, doc, 'publish')
        doc.refresh_from_db()
        self.assertEqual(doc.state, Document.STATE_APPROVED)

        permission = self._approved_permission(doc)
        self._upload(
            folder=self.published_folder, change_permission=permission,
        )

        doc.refresh_from_db()
        self.assertEqual(doc.state, Document.STATE_APPROVED)
        self.assertEqual(doc.status, 'approved')

    def test_reupload_on_archive_stage_is_forbidden_and_keeps_stage(self):
        """Загрузка версии в архив запрещена, этап ARCHIVE сохраняется."""
        doc = self._make_ready(self._upload(folder=self.wip_folder))
        transition_document_zone(self.admin, doc, 'submit_review')
        transition_document_zone(self.admin, doc, 'publish')
        transition_document_zone(self.admin, doc, 'archive')
        doc.refresh_from_db()
        self.assertEqual(doc.state, Document.STATE_ARCHIVED)

        with self.assertRaises(PermissionDenied):
            self._upload(folder=self.wip_folder)

        doc.refresh_from_db()
        self.assertEqual(doc.state, Document.STATE_ARCHIVED)
        self.assertEqual(doc.status, 'archived')

    def test_transition_after_reupload_still_changes_stage(self):
        """После повторной загрузки этап по-прежнему меняет только workflow."""
        doc = self._upload(folder=self.wip_folder)
        self._upload(folder=self.shared_folder)
        doc.refresh_from_db()
        self.assertEqual(doc.state, Document.STATE_WIP_DRAFT)

        self._make_ready(doc)
        transition_document_zone(self.admin, doc, 'submit_review')

        doc.refresh_from_db()
        self.assertEqual(doc.state, Document.STATE_SHARED)
        self.assertEqual(doc.status, 'in_review')


class ZonePermissionTest(TestCase):
    """Тесты прав доступа на основе зон."""

    def setUp(self):
        data = _create_test_data()
        self.admin = data['admin']
        self.gip = data['gip']
        self.developer = data['developer']
        self.viewer = data['viewer']
        self.project = data['project']
        self.section = data['section']

        self.wip_folder = Folder.objects.get(project=self.project, zone='WIP')
        self.shared_folder = Folder.objects.get(project=self.project, zone='SHARED')
        self.published_folder = Folder.objects.get(
            project=self.project, zone='PUBLISHED'
        )
        self.archive_folder = Folder.objects.get(project=self.project, zone='ARCHIVE')

    def test_wip_developer_can_write(self):
        """Разработчик может писать в WIP."""
        self.assertTrue(
            check_zone_permission(self.developer, self.wip_folder, self.section)
        )

    def test_wip_gip_can_write(self):
        """ГИП может писать в WIP."""
        self.assertTrue(check_zone_permission(self.gip, self.wip_folder, self.section))

    def test_wip_admin_can_write(self):
        """Админ может писать в WIP."""
        self.assertTrue(check_zone_permission(self.admin, self.wip_folder, self.section))

    def test_wip_viewer_cannot_write(self):
        """Наблюдатель не может писать в WIP."""
        self.assertFalse(
            check_zone_permission(self.viewer, self.wip_folder, self.section)
        )

    def test_shared_only_gip_can_write(self):
        """В SHARED может писать только ГИП проекта и админ."""
        self.assertTrue(
            check_zone_permission(self.gip, self.shared_folder, self.section)
        )
        self.assertTrue(
            check_zone_permission(self.admin, self.shared_folder, self.section)
        )
        self.assertFalse(
            check_zone_permission(self.developer, self.shared_folder, self.section)
        )
        self.assertFalse(
            check_zone_permission(self.viewer, self.shared_folder, self.section)
        )

    def test_published_only_admin_can_write(self):
        """В PUBLISHED может писать только админ."""
        self.assertTrue(
            check_zone_permission(self.admin, self.published_folder, self.section)
        )
        self.assertFalse(
            check_zone_permission(self.gip, self.published_folder, self.section)
        )
        self.assertFalse(
            check_zone_permission(self.developer, self.published_folder, self.section)
        )
        self.assertFalse(
            check_zone_permission(self.viewer, self.published_folder, self.section)
        )

    def test_archive_admin_can_write_non_admin_cannot(self):
        """В ARCHIVE может писать только админ (перемещать/загружать)."""
        self.assertTrue(
            check_zone_permission(self.admin, self.archive_folder, self.section)
        )
        self.assertFalse(
            check_zone_permission(self.gip, self.archive_folder, self.section)
        )
        self.assertFalse(
            check_zone_permission(self.developer, self.archive_folder, self.section)
        )
        self.assertFalse(
            check_zone_permission(self.viewer, self.archive_folder, self.section)
        )

    def test_none_folder_uses_standard_permissions(self):
        """При folder=None используются стандартные правила."""
        self.assertTrue(
            check_zone_permission(self.developer, None, self.section)
        )
        self.assertFalse(
            check_zone_permission(self.viewer, None, self.section)
        )


class ZoneUploadPermissionTest(TestCase):
    """Тесты загрузки документов с учётом зон."""

    def setUp(self):
        data = _create_test_data()
        self.admin = data['admin']
        self.gip = data['gip']
        self.developer = data['developer']
        self.project = data['project']
        self.section = data['section']

        self.wip_folder = Folder.objects.get(project=self.project, zone='WIP')
        self.shared_folder = Folder.objects.get(project=self.project, zone='SHARED')
        self.published_folder = Folder.objects.get(
            project=self.project, zone='PUBLISHED'
        )
        self.archive_folder = Folder.objects.get(project=self.project, zone='ARCHIVE')

    def _make_file(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return SimpleUploadedFile(
            'test.pdf', b'%PDF-1.4 test content', content_type='application/pdf'
        )

    def test_developer_cannot_upload_to_published(self):
        """Разработчик не может загружать в PUBLISHED."""
        with self.assertRaises(PermissionDenied):
            upload_document(
                user=self.developer,
                project=self.project,
                section=self.section,
                code='TEST-002',
                name='Test',
                doc_type='drawing',
                file=self._make_file(),
                folder=self.published_folder,
                reason_text='Тестовая причина',
            )

    def test_developer_cannot_upload_to_archive(self):
        """Разработчик не может загружать в ARCHIVE."""
        with self.assertRaises(PermissionDenied):
            upload_document(
                user=self.developer,
                project=self.project,
                section=self.section,
                code='TEST-003',
                name='Test',
                doc_type='drawing',
                file=self._make_file(),
                folder=self.archive_folder,
                reason_text='Тестовая причина',
            )

    def test_admin_can_upload_to_any_zone(self):
        """Админ может загружать в WIP, SHARED, PUBLISHED и ARCHIVE."""
        # Админ может загружать в WIP
        upload_document(
            user=self.admin,
            project=self.project,
            section=self.section,
            code='TEST-004',
            name='Admin Upload',
            doc_type='drawing',
            file=self._make_file(),
            folder=self.wip_folder,
            reason_text='Тестовая причина',
        )
        # Админ может загружать в SHARED
        shared_folder = Folder.objects.get(project=self.project, zone='SHARED')
        upload_document(
            user=self.admin,
            project=self.project,
            section=self.section,
            code='TEST-005',
            name='Admin Upload 2',
            doc_type='drawing',
            file=self._make_file(),
            folder=shared_folder,
            reason_text='Тестовая причина',
        )
        # Админ может загружать в PUBLISHED
        upload_document(
            user=self.admin,
            project=self.project,
            section=self.section,
            code='TEST-006',
            name='Admin Upload 3',
            doc_type='drawing',
            file=self._make_file(),
            folder=self.published_folder,
            reason_text='Тестовая причина',
        )
        # Админ может загружать в ARCHIVE
        upload_document(
            user=self.admin,
            project=self.project,
            section=self.section,
            code='TEST-007',
            name='Admin Upload 4',
            doc_type='drawing',
            file=self._make_file(),
            folder=self.archive_folder,
            reason_text='Тестовая причина',
        )


class EnsureProjectZonesTest(TestCase):
    """Тесты для _ensure_project_zones (старые проекты)."""

    def setUp(self):
        data = _create_test_data()
        self.admin = data['admin']
        self.project = data['project']
        self.section = data['section']

    def test_ensure_zones_creates_missing_zones(self):
        """_ensure_project_zones создаёт зоны для проекта без зон."""
        # Удаляем зоны
        Folder.objects.filter(project=self.project).delete()
        self.assertEqual(
            Folder.objects.filter(project=self.project).count(), 0
        )

        # Вызываем ensure
        result = _ensure_project_zones(self.project, self.admin)
        self.assertTrue(result)

        # Проверяем, что зоны созданы
        zones = Folder.objects.filter(
            project=self.project, zone__in=dict(Folder.ZONE_CHOICES)
        )
        self.assertEqual(zones.count(), 4)

    def test_ensure_zones_noop_when_zones_exist(self):
        """_ensure_project_zones не создаёт дубликаты."""
        zones_before = Folder.objects.filter(
            project=self.project, zone__in=dict(Folder.ZONE_CHOICES)
        ).count()

        result = _ensure_project_zones(self.project, self.admin)
        self.assertFalse(result)

        zones_after = Folder.objects.filter(
            project=self.project, zone__in=dict(Folder.ZONE_CHOICES)
        ).count()
        self.assertEqual(zones_before, zones_after)

    def test_ensure_zones_partial_zones(self):
        """Бэкфилл создаёт только отсутствующие зоны."""
        # Удаляем все зоны
        Folder.objects.filter(project=self.project).delete()
        # Создаём только WIP
        Folder.objects.create(
            project=self.project, section=None, parent=None,
            name='01. В работе', order=1, zone='WIP',
            created_by=self.admin,
        )
        # Бэкфилл
        result = _ensure_project_zones(self.project, self.admin)
        self.assertTrue(result)
        # Должны быть все 4
        zones = Folder.objects.filter(
            project=self.project, zone__in=dict(Folder.ZONE_CHOICES)
        )
        self.assertEqual(zones.count(), 4)

    def test_ensure_zones_project_with_regular_folder(self):
        """Проект с обычной папкой (без зон) → после бэкфилла появляются 4 зоны."""
        # Удаляем зоны
        Folder.objects.filter(project=self.project).delete()
        # Создаём обычную папку (без zone)
        Folder.objects.create(
            project=self.project, section=None, parent=None,
            name='Обычная папка', order=10, zone='WIP',
            created_by=self.admin,
        )
        # Бэкфилл должен создать все 4 канонические зоны
        result = _ensure_project_zones(self.project, self.admin)
        self.assertTrue(result)
        zones = Folder.objects.filter(
            project=self.project, zone__in=dict(Folder.ZONE_CHOICES),
            parent__isnull=True, section__isnull=True,
        )
        self.assertEqual(zones.count(), 4)


class MoveDocumentZoneCheckTest(TestCase):
    """B1: DnD не подменяет workflow-переход между этапами."""

    def setUp(self):
        data = _create_test_data()
        self.admin = data['admin']
        self.gip = data['gip']
        self.developer = data['developer']
        self.project = data['project']
        self.section = data['section']

        self.wip_folder = Folder.objects.get(project=self.project, zone='WIP')
        self.shared_folder = Folder.objects.get(project=self.project, zone='SHARED')
        self.published_folder = Folder.objects.get(
            project=self.project, zone='PUBLISHED'
        )
        self.archive_folder = Folder.objects.get(project=self.project, zone='ARCHIVE')
        self.regular_folder = create_folder(
            self.admin, self.project, 'Обычная папка', section=self.section,
        )

    def _create_document(self, folder=None, code='TEST-MOVE', state=None):
        from django.core.files.uploadedfile import SimpleUploadedFile

        file = SimpleUploadedFile(
            'test.pdf', b'%PDF-1.4 test content', content_type='application/pdf'
        )
        upload_document(
            user=self.admin,
            project=self.project,
            section=self.section,
            code=code,
            name='Test Document',
            doc_type='drawing',
            file=file,
            folder=folder,
            reason_text='Тестовая причина',
        )
        document = Document.objects.get(
            project=self.project, section=self.section, code=code
        )
        if state is not None:
            document.state = state
            document._from_service = True
            document.save(update_fields=['state'])
        return document

    def test_developer_cannot_move_to_archive(self):
        """Разработчик не может переместить документ в ARCHIVE."""
        doc = self._create_document(self.wip_folder)
        with self.assertRaises(PermissionDenied):
            move_document(self.developer, doc, self.archive_folder)

    def test_developer_cannot_move_to_published(self):
        """Разработчик не может переместить документ в PUBLISHED."""
        doc = self._create_document(self.wip_folder)
        with self.assertRaises(PermissionDenied):
            move_document(self.developer, doc, self.published_folder)

    def test_developer_cannot_move_to_shared(self):
        """Разработчик не может переместить документ в SHARED."""
        doc = self._create_document(self.wip_folder)
        with self.assertRaises(PermissionDenied):
            move_document(self.developer, doc, self.shared_folder)

    def test_developer_cannot_move_document_from_shared_stage(self):
        """Права перемещения считаются по текущему этапу: SHARED — не для разработчика."""
        doc = self._create_document(
            self.shared_folder,
            code='TEST-MOVE-SHARED',
            state=Document.STATE_SHARED,
        )
        with self.assertRaises(PermissionDenied):
            move_document(self.developer, doc, self.regular_folder)

        doc.refresh_from_db()
        self.assertEqual(doc.folder_id, self.shared_folder.pk)
        self.assertEqual(doc.state, Document.STATE_SHARED)

    def test_gip_cannot_move_document_from_published_stage(self):
        """Права перемещения считаются по текущему этапу: PUBLISHED — только админ."""
        doc = self._create_document(
            self.published_folder,
            code='TEST-MOVE-PUBLISHED',
            state=Document.STATE_APPROVED,
        )
        with self.assertRaises(PermissionDenied):
            move_document(self.gip, doc, self.regular_folder)

        doc.refresh_from_db()
        self.assertEqual(doc.folder_id, self.published_folder.pk)
        self.assertEqual(doc.state, Document.STATE_APPROVED)

    def test_gip_cannot_move_document_from_archive_stage(self):
        """Права перемещения считаются по текущему этапу: ARCHIVE — только админ."""
        doc = self._create_document(
            self.archive_folder,
            code='TEST-MOVE-ARCHIVE',
            state=Document.STATE_ARCHIVED,
        )
        with self.assertRaises(PermissionDenied):
            move_document(self.gip, doc, self.regular_folder)

        doc.refresh_from_db()
        self.assertEqual(doc.folder_id, self.archive_folder.pk)
        self.assertEqual(doc.state, Document.STATE_ARCHIVED)

    def test_admin_can_move_documents_from_any_stage(self):
        """Админ перемещает документ любого этапа в обычную папку; этап не меняется."""
        cases = (
            ('TEST-ADMIN-SHARED', self.shared_folder,
             Document.STATE_SHARED, 'in_review'),
            ('TEST-ADMIN-PUBLISHED', self.published_folder,
             Document.STATE_APPROVED, 'approved'),
            ('TEST-ADMIN-ARCHIVE', self.archive_folder,
             Document.STATE_ARCHIVED, 'archived'),
        )
        for code, folder, state, status in cases:
            with self.subTest(state=state):
                doc = self._create_document(folder, code=code, state=state)

                moved = move_document(self.admin, doc, self.regular_folder)

                self.assertEqual(moved.folder_id, self.regular_folder.pk)
                self.assertEqual(moved.state, state)
                self.assertEqual(moved.status, status)

    def test_archive_document_move_into_canonical_wip_folder_is_rejected(self):
        """Запрет в тесте даёт цель — каноническая папка WIP, а не этап архива.

        DnD в системную папку этапа запрещён всем: проверка канонической
        цели в ``move_document`` срабатывает до сохранения. Для ГИП и
        разработчика дополнительно действует запрет перемещения документа
        с этапа ARCHIVE; администратору запрещает только каноническая цель.
        """
        doc = self._create_document(
            self.archive_folder,
            code='TEST-MOVE-ARCHIVE-CANONICAL',
            state=Document.STATE_ARCHIVED,
        )
        # ГИП не может
        with self.assertRaises(PermissionDenied):
            move_document(self.gip, doc, self.wip_folder)
        # Разработчик не может
        with self.assertRaises(PermissionDenied):
            move_document(self.developer, doc, self.wip_folder)
        # Админ тоже не может: цель — системная папка этапа
        with self.assertRaises(PermissionDenied):
            move_document(self.admin, doc, self.wip_folder)


class UploadDocumentZoneCheckTest(TestCase):
    """B2: upload_document() проверяет зону текущей папки документа."""

    def setUp(self):
        data = _create_test_data()
        self.admin = data['admin']
        self.developer = data['developer']
        self.project = data['project']
        self.section = data['section']

        self.archive_folder = Folder.objects.get(project=self.project, zone='ARCHIVE')

    def _make_file(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return SimpleUploadedFile(
            'test.pdf', b'%PDF-1.4 test content', content_type='application/pdf'
        )

    def _create_document_in_archive(self):
        """Создаёт документ в ARCHIVE."""
        file = self._make_file()
        upload_document(
            user=self.admin,
            project=self.project,
            section=self.section,
            code='TEST-UPLOAD',
            name='Archive Doc',
            doc_type='drawing',
            file=file,
            folder=self.archive_folder,
            reason_text='Тестовая причина',
        )
        return Document.objects.get(
            project=self.project, section=self.section, code='TEST-UPLOAD'
        )

    def test_developer_cannot_upload_to_archive_document(self):
        """Разработчик не может загрузить версию в документ из ARCHIVE."""
        doc = self._create_document_in_archive()
        with self.assertRaises(PermissionDenied):
            upload_document(
                user=self.developer,
                project=self.project,
                section=self.section,
                code='TEST-UPLOAD',  # тот же code → обновит существующий
                name='Archive Doc',
                doc_type='drawing',
                file=self._make_file(),
                folder=None,  # folder=None, но документ уже в ARCHIVE
                reason_text='Тестовая причина',
            )


class MoveToRegularFolderStatusTest(TestCase):
    """B5: Перемещение в обычную папку не меняет этап жизненного цикла."""

    def setUp(self):
        data = _create_test_data()
        self.admin = data['admin']
        self.project = data['project']
        self.section = data['section']

        self.wip_folder = Folder.objects.get(project=self.project, zone='WIP')
        # Создаём обычную папку (не каноническую зону)
        self.regular_folder = Folder.objects.create(
            project=self.project,
            section=self.section,
            parent=None,
            name='Обычная папка',
            order=100,
            zone='WIP',
            created_by=self.admin,
        )

    def _create_document(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        file = SimpleUploadedFile(
            'test.pdf', b'%PDF-1.4 test content', content_type='application/pdf'
        )
        upload_document(
            user=self.admin,
            project=self.project,
            section=self.section,
            code='TEST-STATUS',
            name='Test Doc',
            doc_type='drawing',
            file=file,
            folder=self.wip_folder,
            reason_text='Тестовая причина',
        )
        return Document.objects.get(
            project=self.project, section=self.section, code='TEST-STATUS'
        )

    def test_move_to_regular_folder_preserves_status(self):
        """Перемещение в обычную папку не меняет статус."""
        doc = self._create_document()
        self.assertEqual(doc.status, 'draft')

        # Перемещаем в обычную папку
        move_document(self.admin, doc, self.regular_folder)
        doc.refresh_from_db()

        # Статус должен остаться draft (не изменился)
        self.assertEqual(doc.status, 'draft')

    def test_move_from_published_to_regular_folder_keeps_stage(self):
        """DnD из PUBLISHED в обычную папку меняет только размещение."""
        doc = self._create_document()
        published = Folder.objects.get(project=self.project, zone='PUBLISHED')
        doc.state = Document.STATE_APPROVED
        doc.folder = published
        doc._from_service = True
        doc.save(update_fields=['state', 'folder'])
        # W7: «рассматривался» — запись одобрения (Спека 3.2(а)).
        ChangeSetEntry.objects.create(
            version=doc.current_version,
            entry_type='approval',
            created_by=self.admin,
        )
        self.assertEqual(doc.status, 'approved')
        self.assertEqual(doc.suitability_code, 'A')

        move_document(self.admin, doc, self.regular_folder)
        doc.refresh_from_db()
        self.assertEqual(doc.status, 'approved')
        self.assertEqual(doc.suitability_code, 'A')
        self.assertEqual(doc.folder, self.regular_folder)
        self.assertEqual(doc.state, Document.STATE_APPROVED)


class ArchiveEscapePreventionTest(TestCase):
    """B2: Проверка что документ не может "убежать" из ARCHIVE."""

    def setUp(self):
        data = _create_test_data()
        self.admin = data['admin']
        self.developer = data['developer']
        self.project = data['project']
        self.section = data['section']

        self.archive_folder = Folder.objects.get(project=self.project, zone='ARCHIVE')
        self.wip_folder = Folder.objects.get(project=self.project, zone='WIP')

    def _make_file(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return SimpleUploadedFile(
            'test.pdf', b'%PDF-1.4 test content', content_type='application/pdf'
        )

    def _create_document_in_archive(self):
        """Создаёт документ в ARCHIVE явными workflow-действиями."""
        file = self._make_file()
        upload_document(
            user=self.admin,
            project=self.project,
            section=self.section,
            code='TEST-ESCAPE',
            name='Archive Doc',
            doc_type='drawing',
            file=file,
            folder=self.wip_folder,
            reason_text='Тестовая причина',
        )
        doc = Document.objects.get(
            project=self.project, section=self.section, code='TEST-ESCAPE'
        )
        doc.state = Document.STATE_WIP_READY
        doc._from_service = True
        doc.save(update_fields=['state'])
        transition_document_zone(self.admin, doc, 'submit_review')
        transition_document_zone(self.admin, doc, 'publish')
        transition_document_zone(self.admin, doc, 'archive')
        doc.refresh_from_db()
        return doc

    def test_developer_cannot_upload_to_archive_via_wip_folder(self):
        """Разработчик не может загрузить версию в документ из ARCHICE через folder=WIP.

        Документ уже в ARCHIVE, инженер пытается передать folder=WIP.
        upload_document должен проверить текущую зону документа и запретить.
        """
        doc = self._create_document_in_archive()
        self.assertEqual(doc.folder, self.archive_folder)
        self.assertEqual(doc.status, 'archived')

        # Разработчик пытается загрузить версию с folder=WIP
        with self.assertRaises(PermissionDenied):
            upload_document(
                user=self.developer,
                project=self.project,
                section=self.section,
                code='TEST-ESCAPE',  # тот же code → обновит существующий
                name='Archive Doc',
                doc_type='drawing',
                file=self._make_file(),
                folder=self.wip_folder,  # пытается «убежать» в WIP
                reason_text='Тестовая причина',
            )

        # Документ остался в архиве
        doc.refresh_from_db()
        self.assertEqual(doc.folder, self.archive_folder)
        self.assertEqual(doc.status, 'archived')

    def test_upload_to_archive_document_forbidden_for_admin(self):
        """Админ не может загрузить версию в документ из ARCHIVE."""
        doc = self._create_document_in_archive()
        self.assertEqual(doc.folder, self.archive_folder)

        for target in (None, self.wip_folder):
            with self.assertRaises(PermissionDenied):
                upload_document(
                    user=self.admin,
                    project=self.project,
                    section=self.section,
                    code='TEST-ESCAPE',
                    name='Archive Doc v2',
                    doc_type='drawing',
                    file=self._make_file(),
                    folder=target,
                    reason_text='Тестовая причина',
                )

        doc.refresh_from_db()
        self.assertEqual(doc.folder, self.archive_folder)
        self.assertEqual(doc.status, 'archived')


class FolderTreeTemplateTest(TestCase):
    """B6: Проверка что шаблон _folder_tree.html компилируется."""

    def setUp(self):
        data = _create_test_data()
        self.admin = data['admin']
        self.project = data['project']
        self.section = data['section']

    def _make_folder_context(self, zone_code, zone_name):
        """Создаёт Folder с атрибутами, нужными шаблону."""
        folder = Folder.objects.create(
            project=self.project,
            section=None,
            parent=None,
            name=zone_name,
            order=1,
            zone=zone_code,
            created_by=self.admin,
        )
        # Шаблон требует document_count и subtree_document_count
        folder.document_count = 0
        folder.subtree_document_count = 0
        folder.children_tree = []
        return folder

    def test_folder_tree_template_includes_all_zones(self):
        """Шаблон рендерится без TemplateSyntaxError для всех зон."""
        from django.template import Template, Context

        template_content = open(
            'storage/adapters/templates/storage/_folder_tree.html'
        ).read()
        template = Template(template_content)

        for zone_code, zone_name in Folder.ZONE_CHOICES:
            folder = self._make_folder_context(zone_code, zone_name)
            context = Context({
                'folder': folder,
                'project': self.project,
                'selected_folder': folder,
                'can_manage_structure': True,
                'selected_view': None,
            })
            result = template.render(context)
            self.assertIn(zone_name, result)
            self.assertIn(str(folder.pk), result)

    def test_folder_tree_template_wip_icon(self):
        """Для WIP-зоны рендерится иконка карандаша."""
        from django.template import Template, Context

        template_content = open(
            'storage/adapters/templates/storage/_folder_tree.html'
        ).read()
        template = Template(template_content)

        folder = self._make_folder_context('WIP', '01. В работе')
        context = Context({
            'folder': folder,
            'project': self.project,
            'selected_folder': folder,
            'can_manage_structure': True,
            'selected_view': None,
        })
        result = template.render(context)
        self.assertIn('bi-pencil-square', result)

    def test_folder_tree_template_archive_icon(self):
        """Для ARCHIVE-зоны рендерится иконка замка."""
        from django.template import Template, Context

        template_content = open(
            'storage/adapters/templates/storage/_folder_tree.html'
        ).read()
        template = Template(template_content)

        folder = self._make_folder_context('ARCHIVE', '04. Архив')
        context = Context({
            'folder': folder,
            'project': self.project,
            'selected_folder': folder,
            'can_manage_structure': True,
            'selected_view': None,
        })
        result = template.render(context)
        self.assertIn('bi-lock', result)
        self.assertNotIn('bi-pencil-square', result)

    def test_folder_tree_template_published_icon(self):
        """Для PUBLISHED-зоны рендерится иконка щита."""
        from django.template import Template, Context

        template_content = open(
            'storage/adapters/templates/storage/_folder_tree.html'
        ).read()
        template = Template(template_content)

        folder = self._make_folder_context('PUBLISHED', '03. Опубликовано')
        context = Context({
            'folder': folder,
            'project': self.project,
            'selected_folder': folder,
            'can_manage_structure': True,
            'selected_view': None,
        })
        result = template.render(context)
        self.assertIn('bi-shield-check', result)
        self.assertNotIn('bi-pencil-square', result)

    def test_folder_tree_template_shared_icon(self):
        """Для SHARED-зоны рендерится иконка людей."""
        from django.template import Template, Context

        template_content = open(
            'storage/adapters/templates/storage/_folder_tree.html'
        ).read()
        template = Template(template_content)

        folder = self._make_folder_context('SHARED', '02. На согласовании')
        context = Context({
            'folder': folder,
            'project': self.project,
            'selected_folder': folder,
            'can_manage_structure': True,
            'selected_view': None,
        })
        result = template.render(context)
        self.assertIn('bi-people', result)
        self.assertNotIn('bi-pencil-square', result)


class VirtualZoneTest(TestCase):
    """T66: виртуальные зоны для документов в типовых папках и без папки."""

    def setUp(self):
        data = _create_test_data()
        self.admin = data['admin']
        self.developer = data['developer']
        self.project = data['project']
        self.section = data['section']
        self.folder = create_folder(
            self.admin, self.project, 'Планы', section=self.section
        )

    def _make_file(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return SimpleUploadedFile(
            'test.pdf', b'%PDF-1.4 test content', content_type='application/pdf'
        )

    def _upload(self, user, code='VZ-001', folder=None):
        upload_document(
            user=user,
            project=self.project,
            section=self.section,
            code=code,
            name='Virtual zone document',
            doc_type='drawing',
            file=self._make_file(),
            folder=folder,
            reason_text='Тестовая причина',
        )
        return Document.objects.get(
            project=self.project, section=self.section, code=code
        )

    def test_transition_preserves_folder_and_uses_virtual_zone(self):
        document = self._upload(self.admin, 'VZ-TRANSITION', folder=self.folder)
        original_folder_id = document.folder_id
        document.state = Document.STATE_WIP_READY
        document.save(update_fields=['state'])

        transition_document_zone(self.admin, document, 'submit_review')
        document.refresh_from_db()

        self.assertEqual(document.folder_id, original_folder_id)
        self.assertEqual(document.status, 'in_review')
        # W7: ни замечаний, ни записи рассмотрения — код пуст.
        self.assertEqual(document.suitability_code, '')
        self.assertEqual(_effective_zone(document), 'SHARED')

    def test_submit_review_requires_ready_to_share(self):
        document = self._upload(self.admin, 'VZ-NOT-READY')
        with self.assertRaises(ValueError):
            transition_document_zone(self.admin, document, 'submit_review')

    def test_submit_review_blocked_by_open_issues(self):
        # SPEC 2.0 w0 п. 6: открытое неблокирующее замечание (итог B)
        # подачу не блокирует; блокирует только блокирующий флаг (C).
        allowed = self._upload(self.admin, 'VZ-NONBLOCKING-ISSUE')
        allowed.state = Document.STATE_WIP_READY
        allowed.save(update_fields=['state'])
        Issue.objects.create(
            document=allowed,
            author=self.admin,
            description='Открытое неблокирующее замечание',
            status='NEW',
            is_blocking=False,
        )
        transition_document_zone(self.admin, allowed, 'submit_review')
        allowed.refresh_from_db()
        self.assertEqual(allowed.status, 'in_review')

        document = self._upload(self.admin, 'VZ-OPEN-ISSUE')
        document.state = Document.STATE_WIP_READY
        document.save(update_fields=['state'])
        Issue.objects.create(
            document=document,
            author=self.admin,
            description='Открытое блокирующее замечание',
            status='NEW',
            is_blocking=True,
        )
        with self.assertRaisesMessage(ValueError, APPROVAL_BLOCKED_MESSAGE):
            transition_document_zone(self.admin, document, 'submit_review')

    def test_publish_and_return_wip_suitability(self):
        document = self._upload(self.admin, 'VZ-CODES')
        document.state = Document.STATE_WIP_READY
        document.save(update_fields=['state'])

        transition_document_zone(self.admin, document, 'submit_review')
        document.refresh_from_db()
        # W7: рассмотрения не было — код пуст.
        self.assertEqual(document.suitability_code, '')

        transition_document_zone(self.admin, document, 'return_wip')
        document.refresh_from_db()
        self.assertEqual(document.status, 'draft')
        self.assertEqual(document.suitability_code, '')
        self.assertEqual(document.internal_status, 'rework')

        published = self._upload(self.admin, 'VZ-PUBLISH')
        published.state = Document.STATE_WIP_READY
        published.save(update_fields=['state'])
        transition_document_zone(self.admin, published, 'submit_review')
        transition_document_zone(self.admin, published, 'publish')
        published.refresh_from_db()
        self.assertEqual(published.status, 'approved')
        self.assertEqual(published.suitability_code, 'A')

    def test_effective_zone_without_folder_uses_status(self):
        document = self._upload(self.admin, 'VZ-STATUS')
        self.assertIsNone(document.folder)

        expected = {
            Document.STATE_WIP_DRAFT: 'WIP',
            Document.STATE_SHARED: 'SHARED',
            Document.STATE_APPROVED: 'PUBLISHED',
            Document.STATE_ARCHIVED: 'ARCHIVE',
        }
        for state, zone in expected.items():
            document.state = state
            document._from_service = True
            document.save(update_fields=['state'])
            self.assertEqual(_effective_zone(document), zone)

    def test_developer_cannot_upload_to_folderless_published_document(self):
        document = self._upload(self.admin, 'VZ-PUBLISHED')
        document.state = Document.STATE_APPROVED
        document._from_service = True
        document.save(update_fields=['state'])

        with self.assertRaises(PermissionDenied):
            self._upload(self.developer, 'VZ-PUBLISHED')

    def test_folderless_archive_rejects_developer_and_admin(self):
        document = self._upload(self.admin, 'VZ-ARCHIVE')
        document.state = Document.STATE_ARCHIVED
        document._from_service = True
        document.save(update_fields=['state'])

        for user in (self.developer, self.admin):
            with self.assertRaises(PermissionDenied):
                self._upload(user, 'VZ-ARCHIVE')

    def test_developer_can_upload_to_folderless_wip_document(self):
        document = self._upload(self.admin, 'VZ-WIP')
        self.assertEqual(document.status, 'draft')

        self._upload(self.developer, 'VZ-WIP')
        document.refresh_from_db()
        self.assertGreater(document.versions.count(), 1)

class PostMigrateSchemaGuardTests(TestCase):
    """``post_migrate`` не пишет данные на схеме, не совпавшей с моделью.

    ``post_migrate`` вызывается после изменения схемы: понижение миграции,
    удаляющей колонку, роняло обработчик ``ProgrammingError``. Теперь он
    сначала сверяет таблицы и колонки через интроспекцию (MINOR-8 аудита С14).
    """

    def setUp(self):
        self.company = Company.objects.create(name='Зоны post_migrate')
        self.admin = User.objects.create_user('zone-guard', password='pass')
        UserProfile.objects.update_or_create(
            user=self.admin,
            defaults={'role': 'admin', 'company': self.company},
        )
        self.project = Project.objects.create(
            company=self.company,
            code='GUARD-1',
            name='Проект без зон',
            status='active',
            created_by=self.admin,
        )
        Folder.objects.filter(project=self.project).delete()
        self.sender = SimpleNamespace(name='storage')

    def _zone_count(self):
        return Folder.objects.filter(
            project=self.project,
            section__isnull=True,
            parent__isnull=True,
        ).count()

    def test_real_schema_is_ready(self):
        self.assertTrue(
            _schema_ready({
                Project._meta.db_table: {'id', 'created_by_id'},
                Folder._meta.db_table: {'id', 'zone'},
            })
        )

    def test_missing_column_is_not_ready(self):
        self.assertFalse(
            _schema_ready({
                Project._meta.db_table: {'id', 'object_type_source_gone'},
            })
        )

    def test_missing_table_is_not_ready(self):
        self.assertFalse(_schema_ready({'storage_table_gone': {'id'}}))

    def test_handler_writes_nothing_when_schema_differs(self):
        with patch('storage.apps._schema_ready', return_value=False):
            _handle_post_migrate(sender=self.sender)
        self.assertEqual(self._zone_count(), 0)

    def test_handler_creates_zones_on_matching_schema(self):
        _handle_post_migrate(sender=self.sender)
        self.assertEqual(self._zone_count(), len(Folder.ZONE_CHOICES))
