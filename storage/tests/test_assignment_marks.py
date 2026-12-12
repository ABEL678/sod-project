"""Пометка «задано ГИП» и её снятие ручной правкой (§3.1/§3.2/§3.7).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5, §3.7: признак
проставляется всегда, когда значение пришло заданием, виден в К0-a
(``object_type_source="gip"`` у проекта, ``origin="assigned"`` +
``assigned_by_label``/``assigned_at`` у раздела), а **после ручной правки
значения в СОД снимается** — дальше значение живёт как обычное право СОД.

Проверяются оба пути снятия признака:

* тип объекта — ``update_project(object_type=...)`` (карточка проекта);
* раздел — ``rename_section(...)`` (правка раздела человеком).

Плюс «обратная» половина правила: пересохранение того же значения пометку не
снимает, иначе любое сохранение карточки стирало бы признак задания.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from storage.domain.models import Company, Project, Section, UserProfile
from storage.domain.services import rename_section, update_project

User = get_user_model()


class AssignmentMarkTestBase(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Метки ГИП")
        self.admin = User.objects.create_user("marks-admin", password="pass")
        UserProfile.objects.update_or_create(
            user=self.admin,
            defaults={"role": "admin", "company": self.company},
        )
        self.project = Project.objects.create(
            company=self.company,
            code="MARKS-1",
            name="Проект меток",
            status="active",
            stage=Project.STAGE_PD,
            object_type="public",
            object_type_source=Project.OBJECT_TYPE_SOURCE_GIP,
            created_by=self.admin,
        )


class ObjectTypeSourceTests(AssignmentMarkTestBase):
    """Признак типа объекта: ``gip`` снимается правкой человека."""

    def test_manual_edit_clears_gip_mark(self):
        update_project(
            self.admin,
            self.project,
            object_type="industrial",
        )

        self.project.refresh_from_db()
        self.assertEqual(self.project.object_type, "industrial")
        self.assertEqual(
            self.project.object_type_source,
            Project.OBJECT_TYPE_SOURCE_SOD,
        )

    def test_resaving_same_value_keeps_mark(self):
        """Форма отправила то же значение — это не правка, пометка остаётся."""
        update_project(
            self.admin,
            self.project,
            object_type="public",
        )

        self.project.refresh_from_db()
        self.assertEqual(
            self.project.object_type_source,
            Project.OBJECT_TYPE_SOURCE_GIP,
        )

    def test_clearing_value_clears_mark(self):
        update_project(self.admin, self.project, object_type=None)

        self.project.refresh_from_db()
        self.assertIsNone(self.project.object_type)
        self.assertIsNone(self.project.object_type_source)

    def test_unknown_object_type_rejected_without_write(self):
        with self.assertRaises(ValueError):
            update_project(self.admin, self.project, object_type="school")

        self.project.refresh_from_db()
        self.assertEqual(self.project.object_type, "public")
        self.assertEqual(
            self.project.object_type_source,
            Project.OBJECT_TYPE_SOURCE_GIP,
        )

    def test_missing_parameter_leaves_field_untouched(self):
        """Вызов без ``object_type`` (старые формы) значение не трогает."""
        update_project(self.admin, self.project, name="Новое имя")

        self.project.refresh_from_db()
        self.assertEqual(self.project.object_type, "public")
        self.assertEqual(
            self.project.object_type_source,
            Project.OBJECT_TYPE_SOURCE_GIP,
        )


class SectionOriginTests(AssignmentMarkTestBase):
    """Признак раздела: ``assigned`` снимается правкой человека."""

    def _assigned_section(self):
        return Section.objects.create(
            project=self.project,
            code="ТР",
            name="Требования к эксплуатации",
            order=1,
            origin=Section.ORIGIN_ASSIGNED,
            assigned_by_label="Иванов Иван (ГИП)",
            assigned_at="2026-12-12T09:30:00Z",
        )

    def test_manual_rename_clears_assigned_mark(self):
        section = self._assigned_section()

        rename_section(self.admin, section, "Требования к эксплуатации (уточнено)")

        section.refresh_from_db()
        self.assertEqual(section.origin, Section.ORIGIN_MANUAL)
        self.assertIsNone(section.assigned_by_label)
        self.assertIsNone(section.assigned_at)
        self.assertEqual(
            section.name,
            "Требования к эксплуатации (уточнено)",
        )

    def test_resaving_same_name_keeps_assigned_mark(self):
        """Форма всегда шлёт ``name``/``code``: сохранение без правки — не правка."""
        section = self._assigned_section()

        rename_section(
            self.admin,
            section,
            "Требования к эксплуатации",
            code="ТР",
        )

        section.refresh_from_db()
        self.assertEqual(section.origin, Section.ORIGIN_ASSIGNED)
        self.assertEqual(section.assigned_by_label, "Иванов Иван (ГИП)")
        self.assertIsNotNone(section.assigned_at)

    def test_code_change_clears_mark_and_snapshot_shows_manual(self):
        """Правка кода — тоже изменение значения; К0-a видит ``origin="manual"``."""
        from storage.domain.services import build_sections_snapshot

        section = self._assigned_section()

        rename_section(
            self.admin,
            section,
            "Требования к эксплуатации",
            code="ТР2",
        )

        section.refresh_from_db()
        self.assertEqual(section.code, "ТР2")
        self.assertEqual(section.origin, Section.ORIGIN_MANUAL)
        self.assertIsNone(section.assigned_by_label)
        self.assertIsNone(section.assigned_at)

        row = next(
            item
            for item in build_sections_snapshot(self.project)["sections"]
            if item["code"] == "ТР2"
        )
        self.assertEqual(row["origin"], "manual")
        self.assertIsNone(row["assigned_by_label"])
        self.assertIsNone(row["assigned_at"])

    def test_manual_rename_keeps_preset_origin(self):
        section = Section.objects.create(
            project=self.project,
            code="АР",
            name="Архитектурные решения",
            order=2,
            origin=Section.ORIGIN_PRESET,
        )

        rename_section(self.admin, section, "АР (уточнено)")

        section.refresh_from_db()
        self.assertEqual(section.origin, Section.ORIGIN_PRESET)


class RestoreFromTrashSourceTests(AssignmentMarkTestBase):
    """Восстановление из корзины — ручная правка, а не задание ГИП (§3.7).

    Ветка восстановления в :func:`storage.domain.services.create_project`
    перезаписывает карточку проекта. Если тип объекта при этом меняется,
    значение задал человек, и признак «задано ГИП» обязан сняться — иначе
    снимок К0-a отдавал бы ``object_type_source="gip"`` для чужого значения.
    """

    def _restore(self, object_type):
        from storage.domain.services import create_project, delete_project

        delete_project(self.admin, self.project)
        restored = create_project(
            self.company,
            code="MARKS-1",
            name="Проект меток",
            created_by=self.admin,
            gip=self.admin,
            stage=Project.STAGE_PD,
            object_type=object_type,
        )
        restored.refresh_from_db()
        return restored

    def test_restore_with_other_object_type_clears_gip_mark(self):
        from storage.domain.services import build_sections_snapshot

        restored = self._restore("industrial")

        self.assertEqual(restored.pk, self.project.pk)
        self.assertEqual(restored.object_type, "industrial")
        self.assertEqual(
            restored.object_type_source,
            Project.OBJECT_TYPE_SOURCE_SOD,
        )
        self.assertEqual(
            build_sections_snapshot(restored)["object_type_source"],
            "sod",
        )

    def test_restore_without_value_changes_keeps_mark(self):
        """Значение не менялось — это не правка, признак задания остаётся."""
        restored = self._restore("public")

        self.assertEqual(restored.object_type, "public")
        self.assertEqual(
            restored.object_type_source,
            Project.OBJECT_TYPE_SOURCE_GIP,
        )


class SnapshotSourceTests(AssignmentMarkTestBase):
    """Снимок К0-a читает новые значения из модели без правок снимка."""

    def test_snapshot_reports_source_and_cleared_mark(self):
        from storage.domain.services import build_sections_snapshot

        snapshot = build_sections_snapshot(self.project)
        self.assertEqual(snapshot["object_type_source"], "gip")

        Section.objects.create(
            project=self.project,
            code="ТР",
            name="Требования",
            order=1,
            origin=Section.ORIGIN_ASSIGNED,
            assigned_by_label="Иванов Иван (ГИП)",
            assigned_at="2026-12-12T09:30:00Z",
        )
        row = next(
            item
            for item in build_sections_snapshot(self.project)["sections"]
            if item["code"] == "ТР"
        )
        self.assertEqual(row["origin"], "assigned")
        self.assertEqual(row["assigned_by_label"], "Иванов Иван (ГИП)")
        self.assertRegex(row["assigned_at"], r"Z$")

        update_project(self.admin, self.project, object_type=None)
        self.project.refresh_from_db()
        snapshot = build_sections_snapshot(self.project)
        self.assertIsNone(snapshot["object_type"])
        self.assertIsNone(snapshot["object_type_source"])

    def test_project_without_value_has_no_source(self):
        from storage.domain.services import build_sections_snapshot

        self.project.object_type = None
        self.project.object_type_source = None
        self.project.save(update_fields=["object_type", "object_type_source"])

        snapshot = build_sections_snapshot(self.project)
        self.assertIsNone(snapshot["object_type_source"])
        self.assertIsNone(snapshot["preset_key"])
