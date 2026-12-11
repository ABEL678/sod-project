"""Контроль готовности: матрица прав по виду пункта (спека 4.0, §2.2 п. 4).

Покрывает: закрытие пунктов гейта по виду (normocontrol / internal_check
/ gip_sign / section_readiness / completeness / xml_check / custom),
негативы по чужим разделам и ролям, заморозку гейта после «Готов»,
«Замечания комплекта» = открытые замечания документов состава (R8-1,
модель ``Issue`` не меняется) и модельные ограничения снимка.
"""

from django.db import IntegrityError, transaction

from issues.models import Issue

from storage.domain.models import Document

from waves.domain import increments
from waves.domain.models import DoDItem, DoDKind
from waves.tests.increment_base import IncrementTestBase


class DoDRightsMatrixTests(IncrementTestBase):
    """Матрица закрытия пунктов гейта: вид пункта × роль."""

    def setUp(self):
        super().setUp()
        self.increment = self._increment()

    def _assert_closed_by(self, kind, actor, section=None):
        item = self._item(self.increment, kind, section)
        increments.set_dod_item(actor, item)
        item.refresh_from_db()
        self.assertTrue(item.is_done)
        self.assertEqual(item.done_by_id, actor.pk)
        self.assertIsNotNone(item.done_at)

    def _assert_denied(self, kind, actor, section=None):
        item = self._item(self.increment, kind, section)
        with self.assertRaisesMessage(
            ValueError, 'Пункт закрывается ролью:',
        ):
            increments.set_dod_item(actor, item)
        item.refresh_from_db()
        self.assertFalse(item.is_done)

    def test_normocontrol_point(self):
        # Отказы проверяются на открытом пункте, разрешение — после.
        for actor in (self.checker, self.gip, self.dev, self.customer):
            self._assert_denied(DoDKind.NORMOCONTROL, actor)
        self._assert_closed_by(DoDKind.NORMOCONTROL, self.normocontrol)
        item = self._item(self.increment, DoDKind.NORMOCONTROL)
        increments.set_dod_item(self.normocontrol, item)  # снятие
        item.refresh_from_db()
        self.assertFalse(item.is_done)
        self.assertIsNone(item.done_by_id)
        self.assertIsNone(item.done_at)

    def test_internal_check_point(self):
        for actor in (self.normocontrol, self.dev, self.customer):
            self._assert_denied(DoDKind.INTERNAL_CHECK, actor)
        self._assert_closed_by(DoDKind.INTERNAL_CHECK, self.checker)

    def test_gip_sign_point(self):
        # Подпись ГИПа — его личная подпись: админ и нормоконтроль не заменяют.
        for actor in (self.admin, self.normocontrol, self.checker, self.dev):
            self._assert_denied(DoDKind.GIP_SIGN, actor)
        self._assert_closed_by(DoDKind.GIP_SIGN, self.gip)

    def test_section_readiness_point(self):
        # Чужой раздел недоступен руководителю группы другого раздела.
        self._assert_denied(
            DoDKind.SECTION_READINESS, self.leader_kr, self.section_ar,
        )
        self._assert_denied(
            DoDKind.SECTION_READINESS, self.dev, self.section_ar,
        )
        self._assert_closed_by(
            DoDKind.SECTION_READINESS, self.leader_ar, self.section_ar,
        )
        self._assert_closed_by(
            DoDKind.SECTION_READINESS, self.leader_kr, self.section_kr,
        )

    def test_section_readiness_point_by_gip_and_admin(self):
        self._assert_closed_by(DoDKind.GIP_SIGN, self.gip)
        self._assert_closed_by(
            DoDKind.SECTION_READINESS, self.gip, self.section_ar,
        )
        self._assert_closed_by(
            DoDKind.SECTION_READINESS, self.admin, self.section_kr,
        )

    def test_shared_points(self):
        for kind in (DoDKind.COMPLETENESS, DoDKind.XML_CHECK, DoDKind.CUSTOM):
            item = self._item(self.increment, kind)
            self.assertIsNotNone(item, kind)
            self.assertTrue(
                increments.can_close_dod_item(self.checker, item), kind,
            )
            self.assertTrue(
                increments.can_close_dod_item(self.normocontrol, item), kind,
            )
            self.assertTrue(
                increments.can_close_dod_item(self.gip, item), kind,
            )
            self.assertTrue(
                increments.can_close_dod_item(self.admin, item), kind,
            )
            self.assertFalse(
                increments.can_close_dod_item(self.dev, item), kind,
            )
            self.assertFalse(
                increments.can_close_dod_item(self.customer, item), kind,
            )
            self.assertFalse(
                increments.can_close_dod_item(self.outsider, item), kind,
            )

    def test_comment_is_stored(self):
        item = self._item(self.increment, DoDKind.NORMOCONTROL)
        increments.set_dod_item(self.normocontrol, item, 'Проверено по ГОСТ')
        item.refresh_from_db()
        self.assertEqual(item.comment, 'Проверено по ГОСТ')

    def test_gate_frozen_after_ready(self):
        self._close_required(self.increment)
        increments.mark_ready(self.gip, self.increment)
        optional = self._item(self.increment, DoDKind.XML_CHECK)
        with self.assertRaisesMessage(
            ValueError, 'Пункты контроля готовности меняются только',
        ):
            increments.set_dod_item(self.checker, optional)


class IncrementIssuesTests(IncrementTestBase):
    """Замечания комплекта = открытые замечания документов состава (R8-1)."""

    def setUp(self):
        super().setUp()
        self.increment = self._increment()
        self.other_doc = Document.objects.create(
            project=self.project,
            section=self.section_kr,
            code='КР-99',
            name='Документ вне состава',
            doc_type='drawing',
            status='draft',
            created_by=self.gip,
        )

    def _issue(self, document, status):
        return Issue.objects.create(
            document=document,
            version=document.versions.first(),
            author=self.dev,
            description=f'Замечание {status}',
            status=status,
        )

    def test_only_open_issues_of_composition_documents(self):
        new_issue = self._issue(self.doc_ar, 'NEW')
        discussion = self._issue(self.doc_kr, 'DISCUSSION')
        self._issue(self.doc_kr, 'CLOSED')
        self._issue(self.doc_kr, 'CANCELLED')
        self._issue(self.other_doc, 'NEW')

        issues = list(increments.increment_issues(self.increment))
        self.assertEqual(
            sorted(issue.pk for issue in issues),
            sorted([new_issue.pk, discussion.pk]),
        )

    def test_issues_are_read_only_view(self):
        issue = self._issue(self.doc_ar, 'NEW')
        before = Issue.objects.get(pk=issue.pk).updated_at
        list(increments.increment_issues(self.increment))
        self.assertEqual(Issue.objects.get(pk=issue.pk).updated_at, before)
        self.assertEqual(Issue.objects.get(pk=issue.pk).status, 'NEW')

    def test_no_open_issues_returns_empty(self):
        self.assertFalse(increments.increment_issues(self.increment).exists())


class DoDItemSnapshotModelTests(IncrementTestBase):
    """Снимок гейта: порядок, уникальность и раздел пункта готовности."""

    def test_unique_label_and_order_inside_increment(self):
        increment = self._increment()
        existing = increment.dod_items.first()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                DoDItem.objects.create(
                    increment=increment,
                    label=existing.label,
                    kind=DoDKind.CUSTOM,
                    order=existing.order,
                )

    def test_section_assignment_required_for_readiness(self):
        increment = self._increment()
        readiness = self._item(increment, DoDKind.SECTION_READINESS)
        self.assertIsNotNone(readiness.section_id)
        self.assertIn(
            readiness.section_id,
            self._leader_section_ids(self.leader_ar),
        )
