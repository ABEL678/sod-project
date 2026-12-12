"""С3 контракта спайна: модель ``Section`` и «архив вместо удаления».

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5, §3.2 (строка
раздела), §3.5 (удаление раздела), §9 строка С3. Проверяются:

1. миграция ``0058``: обратимость, backfill на фактических шаблонах кодов
   (подраздел — ``<код родителя><цифры>``, том ``ИОС1.1`` подразделом не
   считается), марка по справочнику ``CANONICAL_MARKS``;
2. служба архивации: удаление раздела с документами и назначениями не
   уничтожает факты, а переводит раздел в ``state='archived'``; пустой
   раздел по-прежнему удаляется физически;
3. ``reset_project_structure`` уважает то же правило;
4. снимок К0-a читает состояние и происхождение из модели (см. также
   ``external_api/tests/test_k0_sections_api.py``).
"""

from importlib import import_module

from django.apps import apps as global_apps
from django.contrib.auth import get_user_model
from django.db import migrations
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from storage.domain.models import (
    Company,
    Document,
    Project,
    Section,
    SectionAssignment,
    UserProfile,
)
from storage.domain.project_templates import CANONICAL_MARKS
from storage.domain.services import (
    archive_section,
    build_sections_snapshot,
    create_section,
    delete_section,
    reset_project_structure,
    restore_section,
)
from storage.domain.services.project_templates import create_project_from_template
from storage.domain.services.section_lifecycle import (
    SECTION_ARCHIVED,
    SECTION_REMOVED,
    remove_section,
)

User = get_user_model()

MIGRATION_PATH = 'storage.migrations.0058_section_state_origin_parent_mark'


def _migration():
    return import_module(MIGRATION_PATH)


def _run_backfill():
    migration = _migration()
    migration.backfill_sections(global_apps, None)


def _run_reverse():
    migration = _migration()
    migration.restore_sections(global_apps, None)


class SectionLifecycleTestCase(TestCase):
    """Общая обвязка: компания, админ компании, проект."""

    def setUp(self):
        self.company = Company.objects.create(name='Компания С3')
        self.admin = User.objects.create_user('s3-admin', password='pass')
        UserProfile.objects.update_or_create(
            user=self.admin,
            defaults={'role': 'admin', 'company': self.company},
        )
        self.outsider = User.objects.create_user('s3-outsider', password='pass')
        UserProfile.objects.update_or_create(
            user=self.outsider,
            defaults={'role': 'manager', 'company': self.company},
        )
        self.project = Project.objects.create(
            company=self.company,
            code='S3-01',
            name='Проект С3',
            status='active',
            stage=Project.STAGE_RD,
            object_type='residential',
            base_code='1111-11',
            created_by=self.admin,
        )

    def _section(self, code, **extra):
        return Section.objects.create(
            project=self.project,
            code=code,
            name=f'Раздел {code}',
            order=extra.pop('order', 1),
            **extra,
        )

    def _document(self, section, *, is_deleted=False, code='D-1'):
        return Document.objects.create(
            project=self.project,
            section=section,
            code=code,
            name='Документ',
            doc_type='other',
            state=Document.STATE_WIP_DRAFT,
            created_by=self.admin,
            is_deleted=is_deleted,
        )


class MigrationBackfillTests(SectionLifecycleTestCase):
    """Backfill миграции ``0058`` и её обратимость."""

    def test_migration_has_reversible_runpython(self):
        migration = _migration().Migration
        runners = [
            operation for operation in migration.operations
            if isinstance(operation, migrations.RunPython)
        ]
        self.assertEqual(len(runners), 1, 'ожидается один data-шаг backfill')
        self.assertIsNotNone(
            runners[0].reverse_code,
            'обратный код обязателен: миграция должна откатываться',
        )

    def test_migration_is_the_leaf_of_storage(self):
        migration = _migration().Migration
        self.assertEqual(migration.dependencies, [('storage', '0057_rename_project_stage_p_to_pd')])

    def test_frozen_marks_match_current_reference(self):
        """Замороженный перечень марок в миграции не разошёлся со справочником."""
        migration = _migration()
        self.assertEqual(
            set(migration.FROZEN_CANONICAL_MARKS),
            {item['mark'] for item in CANONICAL_MARKS},
        )

    def test_backfill_sets_state_and_origin(self):
        self._section('АР', state=Section.STATE_ARCHIVED, origin=Section.ORIGIN_MANUAL)

        _run_backfill()

        section = self.project.sections.get(code='АР')
        self.assertEqual(section.state, Section.STATE_ACTIVE)
        self.assertEqual(section.origin, Section.ORIGIN_PRESET)

    def test_backfill_fills_canonical_mark_from_reference(self):
        self._section('АР')
        self._section('ПЗ')  # код ПП № 87 — марки ГОСТ у него нет

        _run_backfill()

        self.assertEqual(self.project.sections.get(code='АР').canonical_mark, 'АР')
        self.assertIsNone(self.project.sections.get(code='ПЗ').canonical_mark)

    def test_backfill_links_subsection_to_parent_in_same_project(self):
        """Подраздел ``ИОС3`` связан с разделом ``ИОС`` того же проекта."""
        self._section('ИОС', order=1)
        self._section('ИОС3', order=2)

        _run_backfill()

        self.assertEqual(self.project.sections.get(code='ИОС3').parent_code, 'ИОС')
        self.assertIsNone(self.project.sections.get(code='ИОС').parent_code)

    def test_backfill_does_not_cross_project_boundary(self):
        """Родитель в чужом проекте не связывает строку: привязка только внутри проекта."""
        other = Project.objects.create(
            company=self.company,
            code='S3-02',
            name='Другой проект',
            status='active',
            stage=Project.STAGE_RD,
            object_type='residential',
            created_by=self.admin,
        )
        Section.objects.create(
            project=other, code='ИОС', name='Раздел ИОС', order=1,
        )
        self._section('ИОС3', order=1)

        _run_backfill()

        self.assertIsNone(
            self.project.sections.get(code='ИОС3').parent_code,
            'родитель есть только в другом проекте — связи быть не должно',
        )

    def test_backfill_ignores_volume_code_with_dot(self):
        """``ИОС1.1`` — шифр тома, а не подраздел: связь с ``ИОС1`` не ставится."""
        self._section('ИОС', order=1)
        self._section('ИОС1', order=2)
        self._section('ИОС1.1', order=3)

        _run_backfill()

        self.assertEqual(self.project.sections.get(code='ИОС1').parent_code, 'ИОС')
        self.assertIsNone(self.project.sections.get(code='ИОС1.1').parent_code)

    def test_backfill_prefers_longest_parent(self):
        """При двух кандидатах берётся самый длинный код родителя."""
        self._section('ИОС', order=1)
        self._section('ИОС1', order=2)
        self._section('ИОС12', order=3)
        self._section('ИОС123', order=4)

        _run_backfill()

        self.assertEqual(self.project.sections.get(code='ИОС123').parent_code, 'ИОС12')

    def test_reverse_clears_backfilled_fields(self):
        self._section('ИОС', order=1)
        self._section('ИОС3', order=2)
        _run_backfill()
        self.assertEqual(self.project.sections.get(code='ИОС3').parent_code, 'ИОС')

        _run_reverse()

        section = self.project.sections.get(code='ИОС3')
        self.assertIsNone(section.parent_code)
        self.assertIsNone(section.canonical_mark)
        self.assertIsNone(section.assigned_by_label)
        self.assertIsNone(section.assigned_at)
        self.assertEqual(section.state, Section.STATE_ACTIVE)
        self.assertEqual(section.origin, Section.ORIGIN_PRESET)


class SectionArchiveTests(SectionLifecycleTestCase):
    """Служба «архивировать вместо удалить» (§3.5)."""

    def test_archive_keeps_row_and_reports_state(self):
        section = self._section('АР')

        result = archive_section(self.admin, section)

        self.assertEqual(result.pk, section.pk)
        section.refresh_from_db()
        self.assertEqual(section.state, Section.STATE_ARCHIVED)
        snapshot = build_sections_snapshot(self.project)
        rows = {row['code']: row for row in snapshot['sections']}
        self.assertEqual(rows['АР']['state'], 'archived')

    def test_archive_is_idempotent(self):
        section = self._section('АР')
        archive_section(self.admin, section)
        moment = Section.objects.get(pk=section.pk).updated_at

        archive_section(self.admin, section)

        self.assertEqual(Section.objects.get(pk=section.pk).updated_at, moment)

    def test_archive_requires_content_manager(self):
        section = self._section('АР')

        from django.core.exceptions import PermissionDenied

        with self.assertRaises(PermissionDenied):
            archive_section(self.outsider, section)
        section.refresh_from_db()
        self.assertEqual(section.state, Section.STATE_ACTIVE)

    def test_restore_returns_section_to_work(self):
        section = self._section('АР', state=Section.STATE_ARCHIVED)

        restore_section(self.admin, section)

        section.refresh_from_db()
        self.assertEqual(section.state, Section.STATE_ACTIVE)

    def test_delete_with_document_archives_instead_of_deleting(self):
        """Раздел с документом не удаляется физически: раздел → архив, документ цел."""
        section = self._section('АР')
        document = self._document(section)

        outcome = delete_section(self.admin, section)

        self.assertEqual(outcome, SECTION_ARCHIVED)
        section.refresh_from_db()
        self.assertEqual(section.state, Section.STATE_ARCHIVED)
        self.assertTrue(Document.objects.filter(pk=document.pk).exists())

    def test_delete_with_document_from_trash_archives_too(self):
        """Документ из корзины — тоже факт: CASCADE унёс бы историю."""
        section = self._section('АР')
        self._document(section, is_deleted=True)

        self.assertEqual(delete_section(self.admin, section), SECTION_ARCHIVED)
        self.assertTrue(
            Document.objects.filter(section=section, is_deleted=True).exists()
        )

    def test_delete_with_assignment_archives_instead_of_deleting(self):
        """Назначение держится PROTECT: удаление переводится в архив."""
        section = self._section('АР')
        SectionAssignment.objects.create(
            project=self.project,
            section=section,
            user=self.admin,
            created_by=self.admin,
        )

        self.assertEqual(delete_section(self.admin, section), SECTION_ARCHIVED)
        self.assertTrue(SectionAssignment.objects.filter(section=section).exists())

    def test_delete_empty_section_is_physical(self):
        """Пустой раздел удаляется физически — законное удаление не ломаем."""
        section = self._section('АР')
        pk = section.pk

        self.assertEqual(delete_section(self.admin, section), SECTION_REMOVED)
        self.assertFalse(Section.objects.filter(pk=pk).exists())

    def test_delete_requires_content_manager(self):
        from django.core.exceptions import PermissionDenied

        section = self._section('АР')

        with self.assertRaises(PermissionDenied):
            delete_section(self.outsider, section)
        self.assertTrue(Section.objects.filter(pk=section.pk).exists())


class SectionOriginTests(SectionLifecycleTestCase):
    """Происхождение раздела: ручное создание и развёртывание пресета/шаблона."""

    def test_manual_creation_sets_manual_origin(self):
        section = create_section(
            project=self.project,
            code='РУЧНОЙ',
            name='Ручной раздел',
            order=1,
            user=self.admin,
        )

        self.assertEqual(section.origin, Section.ORIGIN_MANUAL)

    def test_assigned_origin_is_rejected_on_creation(self):
        with self.assertRaises(ValueError):
            create_section(
                project=self.project,
                code='ЗАДАНО',
                name='Раздел задания',
                order=1,
                user=self.admin,
                origin=Section.ORIGIN_ASSIGNED,
            )

    def test_template_deployment_sets_preset_origin(self):
        project = create_project_from_template(
            company=self.company,
            code='S3-TPL',
            name='Шаблонный проект',
            customer_id=None,
            gip=None,
            created_by=self.admin,
            template_key='FULL',
            base_code='2222-22',
        )

        origins = set(
            project.sections.values_list('origin', flat=True)
        )
        self.assertEqual(origins, {Section.ORIGIN_PRESET})


class ResetStructureArchiveTests(SectionLifecycleTestCase):
    """``reset_project_structure``: удаление раздела идёт по §3.5."""

    def test_reset_archives_occupied_section_and_keeps_document(self):
        project = create_project_from_template(
            company=self.company,
            code='S3-RESET',
            name='Проект сброса',
            customer_id=None,
            gip=None,
            created_by=self.admin,
            template_key='FULL',
            base_code='3333-33',
        )
        # Код вне шаблона FULL: после сброса раздел не будет развёрнут заново,
        # значит архивное состояние останется видимым (и документ — целым).
        legacy = Section.objects.create(
            project=project,
            code='ЛЕГАСИ',
            name='Устаревший раздел',
            order=99,
        )
        document = Document.objects.create(
            project=project,
            section=legacy,
            code='LEG-1',
            name='Документ устаревшего раздела',
            doc_type='other',
            state=Document.STATE_WIP_DRAFT,
            created_by=self.admin,
            is_deleted=True,
        )

        stats = reset_project_structure(self.admin, project)

        legacy.refresh_from_db()
        self.assertEqual(legacy.state, Section.STATE_ARCHIVED)
        self.assertGreaterEqual(stats['archived_sections'], 1)
        self.assertTrue(Document.objects.filter(pk=document.pk).exists())

    def test_reset_deletes_empty_legacy_sections(self):
        project = create_project_from_template(
            company=self.company,
            code='S3-RESET-2',
            name='Проект сброса 2',
            customer_id=None,
            gip=None,
            created_by=self.admin,
            template_key='FULL',
            base_code='4444-44',
        )
        Section.objects.create(
            project=project, code='ЛЕГАСИ', name='Пустой легаси', order=99,
        )

        reset_project_structure(self.admin, project)

        self.assertFalse(
            Section.objects.filter(project=project, code='ЛЕГАСИ').exists()
        )

    def test_reset_reactivates_redeployed_sections(self):
        """Раздел, попавший в архив, при повторном развёртывании снова в работе.

        Занимаемый раздел (документ в корзине) уходит в архив, но его код есть
        в шаблоне — значит повторное развёртывание возвращает раздел в работу,
        а документ остаётся привязанным к нему же.
        """
        project = create_project_from_template(
            company=self.company,
            code='S3-RESET-3',
            name='Проект сброса 3',
            customer_id=None,
            gip=None,
            created_by=self.admin,
            template_key='FULL',
            base_code='5555-55',
        )
        section = project.sections.get(code='АР')
        document = Document.objects.create(
            project=project,
            section=section,
            code='AR-OLD',
            name='Документ прежнего состава',
            doc_type='other',
            state=Document.STATE_WIP_DRAFT,
            created_by=self.admin,
            is_deleted=True,
        )

        stats = reset_project_structure(self.admin, project)

        section.refresh_from_db()
        self.assertEqual(stats['archived_sections'], 1)
        self.assertEqual(section.state, Section.STATE_ACTIVE)
        document.refresh_from_db()
        self.assertEqual(document.section_id, section.pk)
        self.assertEqual(
            project.sections.filter(state=Section.STATE_ARCHIVED).count(), 0,
            'развёрнутые заново разделы должны быть активными',
        )


class SectionAdminDeleteTests(SectionLifecycleTestCase):
    """Удаление раздела из админки идёт по правилу §3.5."""

    def setUp(self):
        super().setUp()
        self.root = User.objects.create_superuser('s3-root', password='pass')
        self.client.force_login(self.root)

    def _delete_url(self, section):
        return reverse('admin:storage_section_delete', args=[section.pk])

    def test_admin_delete_archives_occupied_section(self):
        section = self._section('АР')
        document = self._document(section)

        response = self.client.post(self._delete_url(section), {'post': 'yes'})

        self.assertEqual(response.status_code, 302)
        section.refresh_from_db()
        self.assertEqual(section.state, Section.STATE_ARCHIVED)
        self.assertTrue(Document.objects.filter(pk=document.pk).exists())

    def test_admin_delete_removes_empty_section(self):
        section = self._section('АР')
        pk = section.pk

        response = self.client.post(self._delete_url(section), {'post': 'yes'})

        self.assertEqual(response.status_code, 302)
        self.assertFalse(Section.objects.filter(pk=pk).exists())

    def test_admin_archive_action_marks_sections(self):
        first = self._section('АР')
        second = self._section('КР')

        response = self.client.post(
            reverse('admin:storage_section_changelist'),
            {
                'action': 'archive_sections',
                '_selected_action': [str(first.pk), str(second.pk)],
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            Section.objects.filter(
                pk__in=[first.pk, second.pk],
                state=Section.STATE_ARCHIVED,
            ).count(),
            2,
        )


class RemoveSectionUnitTests(SectionLifecycleTestCase):
    """``remove_section`` — правило §3.5 без проверки прав."""

    def test_remove_returns_removed_for_empty_section(self):
        section = self._section('КР')

        self.assertEqual(remove_section(section), SECTION_REMOVED)

    def test_remove_returns_archived_for_occupied_section(self):
        section = self._section('КР')
        self._document(section)

        self.assertEqual(remove_section(section), SECTION_ARCHIVED)
        self.assertTrue(Section.objects.filter(pk=section.pk).exists())

    def test_archived_section_timestamp_is_updated(self):
        section = self._section('КР')
        before = section.updated_at

        archive_section(self.admin, section)

        after = Section.objects.get(pk=section.pk).updated_at
        self.assertGreaterEqual(after, before)
        self.assertLessEqual(after, timezone.now())
