"""Сборка комплекта и переход «Готов» (спека 4.0, §2.2 п. 4 и п. 6).

Покрывает: сборку комплекта из версий (ссылки, не копии), снимок гейта
(шаблон + пункт «Готовность раздела» на раздел состава), нумерацию,
права сборки и запрет прямого статуса, add_item/remove_item только в
«Черновике» и пересборку пунктов готовности, гейт «Готов» (отказ при
незакрытых обязательных пунктах), негативы ролей (заказчик не видит
комплекты), удаление черновика и счётчики без N+1, инварианты
``PROTECT`` (версия документа в составе и цикл с комплектом не
удаляются — с внятным отказом вместо 500).

Матрица прав закрытия пунктов по виду и «Замечания комплекта» —
``test_increment_gate_rights``.
"""

from datetime import date

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError

from storage.domain.models import (
    Document,
    DocumentVersion,
    Project,
    ProjectMembership,
    Section,
)

from waves.domain import dod, increments
from waves.domain.models import (
    DoDKind,
    Increment,
    IncrementItem,
    IncrementStatusLog,
    Wave,
)
from waves.domain.services import create_wave, move_cycle_to_review, start_cycle
from waves.tests.increment_base import TODAY, IncrementTestBase


class IncrementCreationTests(IncrementTestBase):
    """Сборка комплекта: состав-ссылки, снимок гейта, нумерация, права."""

    def test_composition_items_reference_versions(self):
        increment = self._increment()

        items = list(increments.increment_items(increment))
        self.assertEqual(len(items), 2)
        self.assertEqual(
            {item.document_version_id for item in items},
            {self.version_ar.pk, self.version_kr.pk},
        )
        stored = IncrementItem.objects.get(
            increment=increment, document_version=self.version_ar,
        )
        # Ссылка, а не копия: файл и номер версии — те же, что у документа.
        self.assertEqual(
            stored.document_version.file.name, self.version_ar.file.name,
        )
        self.assertEqual(
            stored.document_version.version_number,
            self.version_ar.version_number,
        )

    def test_gate_snapshot_from_template_and_sections(self):
        increment = self._increment()

        items = list(increments.increment_dod_items(increment))
        self.assertEqual(len(items), 8)
        self.assertEqual(
            [item.label for item in items[:6]],
            ['Нормоконтроль', 'Внутренняя проверка', 'Комплектность',
             'Подпись ГИПа', 'XML-проверка', 'Особый пункт'],
        )
        self.assertEqual(
            [item.kind for item in items[:6]],
            [DoDKind.NORMOCONTROL, DoDKind.INTERNAL_CHECK,
             DoDKind.COMPLETENESS, DoDKind.GIP_SIGN, DoDKind.XML_CHECK,
             DoDKind.CUSTOM],
        )
        self.assertFalse(items[4].is_required)
        readiness = items[6:]
        self.assertEqual(
            [item.section_id for item in readiness],
            [self.section_ar.pk, self.section_kr.pk],
        )
        self.assertEqual(
            [item.label for item in readiness],
            ['Готовность раздела АР', 'Готовность раздела КР'],
        )
        self.assertTrue(all(item.is_required for item in readiness))
        self.assertEqual(increments.increment_progress(increment), (0, 8))

    def test_snapshot_is_frozen_against_template_edit(self):
        increment = self._increment()
        dod.update_dod_template(
            self.gip,
            self.template,
            items=[{'label': 'Другая проверка', 'kind': DoDKind.CUSTOM}],
        )
        labels = [
            item.label for item in increments.increment_dod_items(increment)
        ]
        self.assertIn('Нормоконтроль', labels)
        self.assertNotIn('Другая проверка', labels)

    def test_numbering_is_max_plus_one(self):
        """Номер — ``max + 1``; удалённый черновик номер не освобождает.

        Освобождение (``max + 1`` по оставшимся строкам) отменено пакетом
        К3-6: ``external_id`` комплекта — производная номера (§1.2 контракта
        спайна, ``inc:{project_code}:{number}``), а присвоенный идентификатор
        «неизменяем и не переиспользуется» (§1.2), и реестр отвергает
        перевешивание строки на другой объект (§7.2). Поэтому номер удалённого
        комплекта остаётся занятым — см. ``_allocate_increment_number``.
        """
        first = self._increment('Комплект 1')
        second = self._increment('Комплект 2')
        self.assertEqual((first.number, second.number), (1, 2))

        increments.delete_draft_increment(self.gip, second)
        third = self._increment('Комплект 3')
        self.assertEqual(third.number, 3)
        self.assertNotEqual(third.external_id, second.external_id)

    def test_name_required(self):
        with self.assertRaisesMessage(
            ValueError, 'Название комплекта обязательно',
        ):
            increments.create_increment(
                self.gip, self.project, self.wave, '   ',
                [self.version_ar.pk],
            )

    def test_version_from_other_project_rejected(self):
        other_project = Project.objects.create(
            company=self.company,
            code='INC-2',
            name='Другой проект',
            status='active',
            created_by=self.gip,
        )
        other_section = Section.objects.create(
            project=other_project, code='АР', name='АР другого проекта', order=1,
        )
        other_doc = Document.objects.create(
            project=other_project, section=other_section, code='X-1',
            name='Чужой документ', doc_type='drawing', status='draft',
            created_by=self.gip,
        )
        other_version = DocumentVersion.objects.create(
            document=other_doc, version_number=1,
            file='documents/other.pdf', file_size=10, uploaded_by=self.gip,
            reason_text='Чужая версия',
        )
        with self.assertRaisesMessage(
            ValueError, 'Версии документов должны принадлежать проекту комплекта',
        ):
            increments.create_increment(
                self.gip, self.project, self.wave, 'Комплект',
                [other_version.pk],
            )

    def test_empty_composition_rejected(self):
        with self.assertRaisesMessage(
            ValueError, 'Добавьте в комплект хотя бы одну версию документа',
        ):
            increments.create_increment(
                self.gip, self.project, self.wave, 'Комплект', [],
            )

    def test_foreign_wave_rejected(self):
        other_project = Project.objects.create(
            company=self.company,
            code='INC-3',
            name='Третий проект',
            status='active',
            created_by=self.gip,
        )
        ProjectMembership.objects.update_or_create(
            project=other_project, user=self.gip,
            defaults={'role_in_project': 'gip'},
        )
        other_wave = create_wave(
            self.gip, other_project, 'Цель другого проекта',
            TODAY, date(2026, 12, 21),
        )
        with self.assertRaisesMessage(
            ValueError, 'Цикл должен принадлежать проекту комплекта',
        ):
            increments.create_increment(
                self.gip, self.project, other_wave, 'Комплект',
                [self.version_ar.pk],
            )
        with self.assertRaisesMessage(ValueError, 'Укажите цикл комплекта'):
            increments.create_increment(
                self.gip, self.project, None, 'Комплект',
                [self.version_ar.pk],
            )

    def test_wave_must_accept_increments(self):
        start_cycle(self.gip, self.wave)
        increment = self._increment()
        self.assertEqual(increment.wave_id, self.wave.pk)

        move_cycle_to_review(self.gip, self.wave)
        with self.assertRaisesMessage(
            ValueError, 'Собрать комплект можно только в цикле в статусе',
        ):
            increments.create_increment(
                self.gip, self.project, self.wave, 'Второй комплект',
                [self.version_ar.pk],
            )

    def test_active_template_required(self):
        dod.deactivate_dod_template(self.gip, self.template)
        for template in dod.list_dod_templates(self.company):
            if template.is_active:
                # Системный резерв (company IS NULL) гасит только superuser.
                dod.deactivate_dod_template(self.admin, template)
        self.assertIsNone(dod.get_active_template(self.company))
        with self.assertRaisesMessage(
            ValueError, 'Активный шаблон контроля готовности не задан',
        ):
            self._increment()
        self.assertEqual(Increment.objects.count(), 0)

    def test_only_gip_or_admin_creates(self):
        for user in (self.dev, self.customer, self.checker, self.leader_ar,
                     self.viewer):
            with self.subTest(user=user.username):
                with self.assertRaises(PermissionDenied):
                    self._increment(user=user)
        with self.assertRaises(PermissionDenied):
            self._increment(user=self.outsider)
        self.assertEqual(Increment.objects.count(), 0)

    def test_customer_cannot_view_increments(self):
        self._increment()
        self.assertTrue(
            increments.can_view_increments(self.gip, self.project),
        )
        self.assertFalse(
            increments.can_view_increments(self.customer, self.project),
        )
        self.assertFalse(
            increments.can_view_increments(self.outsider, self.project),
        )


class IncrementCompositionTests(IncrementTestBase):
    """Правка состава: только «Черновик», пересборка готовности разделов."""

    def test_new_document_version_does_not_change_composition(self):
        increment = self._increment()
        before = sorted(
            increments.increment_items(increment).values_list(
                'document_version_id', flat=True,
            )
        )
        before_dod = list(
            increments.increment_dod_items(increment).values_list(
                'pk', flat=True,
            )
        )

        self._version(self.doc_ar, 3)

        after = sorted(
            increments.increment_items(increment).values_list(
                'document_version_id', flat=True,
            )
        )
        self.assertEqual(before, after)
        self.assertEqual(
            before_dod,
            list(
                increments.increment_dod_items(increment).values_list(
                    'pk', flat=True,
                )
            ),
        )

    def test_add_item_adds_readiness_point(self):
        increment = self._increment(versions=[self.version_ar])
        self.assertEqual(
            [item.label for item in increments.increment_dod_items(increment)
             if item.kind == DoDKind.SECTION_READINESS],
            ['Готовность раздела АР'],
        )
        increments.add_item(
            self.gip, increment, self.version_kr, 'КР сдаём позже',
        )
        readiness = increments.increment_dod_items(increment).filter(
            kind=DoDKind.SECTION_READINESS,
        )
        self.assertEqual(
            sorted(item.section_id for item in readiness),
            sorted([self.section_ar.pk, self.section_kr.pk]),
        )
        item = increments.increment_items(increment).get(
            document_version=self.version_kr,
        )
        self.assertEqual(item.comment, 'КР сдаём позже')

    def test_add_item_duplicate_rejected(self):
        increment = self._increment(versions=[self.version_ar])
        with self.assertRaisesMessage(ValueError, 'Эта версия уже входит'):
            increments.add_item(self.gip, increment, self.version_ar)

    def test_remove_item_rebuilds_readiness_points(self):
        increment = self._increment()
        self.assertEqual(
            increments.increment_dod_items(increment).filter(
                kind=DoDKind.SECTION_READINESS,
            ).count(),
            2,
        )
        increments.remove_item(self.gip, increment, self.version_kr)
        readiness = increments.increment_dod_items(increment).filter(
            kind=DoDKind.SECTION_READINESS,
        )
        self.assertEqual(
            [item.section_id for item in readiness], [self.section_ar.pk],
        )
        with self.assertRaisesMessage(ValueError, 'Эта версия не входит'):
            increments.remove_item(self.gip, increment, self.version_kr)

    def test_composition_edits_only_in_draft(self):
        increment = self._increment()
        self._close_required(increment)
        increments.mark_ready(self.gip, increment)

        with self.assertRaisesMessage(
            ValueError, 'Изменять состав можно только',
        ):
            increments.add_item(self.gip, increment, self.version_ar2)
        with self.assertRaisesMessage(
            ValueError, 'Изменять состав можно только',
        ):
            increments.remove_item(self.gip, increment, self.version_ar)

    def test_composition_edits_require_manage_rights(self):
        increment = self._increment(versions=[self.version_ar])
        for user in (self.dev, self.customer, self.leader_ar, self.checker):
            with self.subTest(user=user.username):
                with self.assertRaises(PermissionDenied):
                    increments.add_item(user, increment, self.version_kr)
                with self.assertRaises(PermissionDenied):
                    increments.remove_item(user, increment, self.version_ar)
        self.assertEqual(increment.items.count(), 1)


class IncrementReadyTests(IncrementTestBase):
    """Переход «Готов»: гейт, журнал, права, запрет обхода."""

    def test_ready_blocked_by_open_required_items(self):
        increment = self._increment()
        with self.assertRaisesMessage(
            ValueError, 'Контроль готовности не закрыт: 7 пунктов',
        ):
            increments.mark_ready(self.gip, increment)
        increment.refresh_from_db()
        self.assertEqual(increment.status, Increment.Status.DRAFT)
        self.assertFalse(
            IncrementStatusLog.objects.filter(increment=increment).exists(),
        )

    def test_ready_counts_one_open_item(self):
        increment = self._increment()
        self._close_required(increment)
        open_item = self._item(increment, DoDKind.NORMOCONTROL)
        increments.set_dod_item(self.normocontrol, open_item)  # снять пункт
        with self.assertRaisesMessage(
            ValueError, 'Контроль готовности не закрыт: 1 пункт',
        ):
            increments.mark_ready(self.gip, increment)

    def test_ready_ignores_optional_items(self):
        increment = self._increment()
        self._close_required(increment)
        optional = self._item(increment, DoDKind.XML_CHECK)
        self.assertFalse(optional.is_done)

        increments.mark_ready(self.gip, increment)
        increment.refresh_from_db()
        self.assertEqual(increment.status, Increment.Status.READY)
        log = IncrementStatusLog.objects.get(increment=increment)
        self.assertEqual(
            (log.old_status, log.new_status, log.changed_by_id),
            ('draft', 'ready', self.gip.pk),
        )

    def test_ready_requires_composition(self):
        increment = self._increment(versions=[self.version_ar])
        increments.remove_item(self.gip, increment, self.version_ar)
        with self.assertRaisesMessage(
            ValueError, 'В комплекте нет ни одной версии документа',
        ):
            increments.mark_ready(self.gip, increment)

    def test_ready_twice_rejected(self):
        increment = self._increment()
        self._close_required(increment)
        increments.mark_ready(self.gip, increment)
        with self.assertRaisesMessage(
            ValueError, 'В статус «Готов» переводится только комплект',
        ):
            increments.mark_ready(self.gip, increment)

    def test_ready_permissions(self):
        increment = self._increment()
        self._close_required(increment)
        for user in (self.dev, self.checker, self.normocontrol, self.customer,
                     self.leader_ar):
            with self.subTest(user=user.username):
                with self.assertRaises(PermissionDenied):
                    increments.mark_ready(user, increment)
        increment.refresh_from_db()
        self.assertEqual(increment.status, Increment.Status.DRAFT)

    def test_status_bypass_blocked_by_model(self):
        increment = self._increment()
        increment.status = Increment.Status.READY
        with self.assertRaisesMessage(
            ValidationError, 'Статус комплекта меняется только сервисами',
        ):
            increment.save(update_fields=['status'])
        increment.refresh_from_db()
        self.assertEqual(increment.status, Increment.Status.DRAFT)

    def test_delete_only_draft(self):
        increment = self._increment()
        with self.assertRaises(PermissionDenied):
            increments.delete_draft_increment(self.leader_ar, increment)

        increments.delete_draft_increment(self.gip, increment)
        self.assertEqual(Increment.objects.count(), 0)

        ready = self._increment('Готовый комплект')
        self._close_required(ready)
        increments.mark_ready(self.gip, ready)
        with self.assertRaisesMessage(
            ValueError, 'Удалить можно только комплект в статусе «Черновик»',
        ):
            increments.delete_draft_increment(self.gip, ready)


class IncrementCountersTests(IncrementTestBase):
    """Счётчики списка комплектов — без N+1 (аудит-страж)."""

    def test_list_wave_increments_single_query(self):
        self._increment('Комплект 1')
        self._increment('Комплект 2')
        for increment in increments.list_wave_increments(self.wave):
            self._close_required(increment)
        first = Increment.objects.get(project=self.project, number=1)
        increments.mark_ready(self.gip, first)

        with self.assertNumQueries(1):
            rows = [
                (row.number, row.items_count, row.dod_done, row.dod_total)
                for row in increments.list_wave_increments(self.wave)
            ]
        self.assertEqual(rows[0], (1, 2, 7, 8))
        self.assertEqual(rows[1], (2, 2, 7, 8))

    def test_progress_counts_required(self):
        increment = self._increment()
        self.assertEqual(increments.increment_progress(increment), (0, 8))
        self.assertEqual(
            increments.open_required_dod_items(increment).count(), 7,
        )
        self.assertEqual(increment.dod_items.count(), 8)


class IncrementUniqueConstraintTests(IncrementTestBase):
    """Уникальность номера комплекта внутри проекта — на уровне БД."""

    def test_duplicate_number_rejected_by_db(self):
        increment = self._increment('Комплект 1')
        duplicate = Increment(
            project=self.project,
            wave=self.wave,
            number=increment.number,
            name='Дубль',
            created_by=self.gip,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                duplicate.save()


class IncrementProtectInvariantTests(IncrementTestBase):
    """Инварианты ``PROTECT`` вокруг комплекта (спека §2.2 п. 3).

    Два «жёстких» FK пакета: ``IncrementItem.document_version`` и
    ``Increment.wave``. Раньше они держались только декларацией модели:
    снятие цикла с комплектом давало необработанный ``ProtectedError``
    (500 на штатном сценарии Ф0.1/Ф0.2).
    """

    def test_version_in_composition_cannot_be_deleted(self):
        invoice_version = self.version_ar
        self._increment(versions=[invoice_version])
        with self.assertRaises(ProtectedError):
            with transaction.atomic():
                invoice_version.delete()
        self.assertTrue(
            DocumentVersion.objects.filter(pk=invoice_version.pk).exists(),
        )

    def test_cycle_with_increment_is_not_removed_into_planning(self):
        from waves.domain.services import remove_planned_cycle

        increment = self._increment()
        with self.assertRaisesMessage(
            ValueError, 'в нём есть предъявляемые комплекты',
        ):
            remove_planned_cycle(self.gip, self.wave)
        # Отказ ничего не удалил: и цикл, и комплект на месте.
        self.assertTrue(Wave.objects.filter(pk=self.wave.pk).exists())
        self.assertTrue(Increment.objects.filter(pk=increment.pk).exists())

    def test_empty_cycle_is_removed_into_planning(self):
        from waves.domain.services import remove_planned_cycle

        data = remove_planned_cycle(self.gip, self.wave)
        self.assertEqual(data['detached_tasks'], 0)
        self.assertFalse(Wave.objects.filter(pk=self.wave.pk).exists())
