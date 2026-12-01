"""W7 (дефекты ручной приёмки, 01.12.2026): загрузка документа.

Регрессии двух заданий:

1. Причина версии «Исходная версия» (задание 2): первая версия нового
   документа оформляется без «Основания изменения», без текста причины
   и без источника; для документа с версиями причина отклоняется.
2. Правило РВИ по решению владельца (задание 3): РВИ не требуется ни для
   какой загрузки, пока документ не согласован; этап «В разработке» —
   никогда (статусы А/В — допуск к подаче, не основание изменения);
   исходная (первая) версия — всегда без РВИ, даже если карточка уже
   стоит в охвате РВИ.

Полные прогоны не запускаются — только целевые модули (--parallel 1).
"""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from issues.models import Issue
from storage.domain.models import (
    Company,
    Document,
    DocumentVersion,
    Section,
    UserProfile,
)
from storage.domain.outcomes import approval_outcome
from storage.domain.services import (
    add_change_permission_document,
    approve_change_permission,
    change_permission_required,
    create_change_permission_draft,
    create_project,
    transition_document_zone,
    upload_document,
)

User = get_user_model()


class UploadDefectTestBase(TestCase):
    """Фикстура: компания, ГИП, разработчик, проект, раздел."""

    def setUp(self):
        self.company = Company.objects.create(name='W7-загрузка')
        self.gip = User.objects.create_user('w7u-gip', password='pass')
        UserProfile.objects.update_or_create(
            user=self.gip, defaults={'role': 'gip', 'company': self.company},
        )
        self.developer = User.objects.create_user('w7u-dev', password='pass')
        UserProfile.objects.update_or_create(
            user=self.developer,
            defaults={'role': 'developer', 'company': self.company},
        )
        self.admin = User.objects.create_user('w7u-admin', password='pass')
        UserProfile.objects.update_or_create(
            user=self.admin, defaults={'role': 'admin', 'company': self.company},
        )
        self.project = create_project(
            company=self.company, code='W7U-01', name='Проект загрузки',
            customer_id=None, gip=self.gip, created_by=self.admin,
        )
        self.section = Section.objects.create(
            project=self.project, code='АР', name='АР', order=1,
        )
        UserProfile.objects.get(user=self.developer).allowed_sections.add(
            self.section,
        )

    def _file(self, name='doc.pdf'):
        return SimpleUploadedFile(name, b'%PDF-1.4 w7-upload')

    def _upload(self, code, user=None, **kwargs):
        kwargs.setdefault('reason_text', 'Тестовая причина')
        seq = kwargs.pop('seq', 'v')
        return upload_document(
            user=user or self.gip,
            project=self.project,
            section=self.section,
            code=code,
            name=f'Документ {code}',
            doc_type='drawing',
            file=self._file(f'{code}-{seq}.pdf'),
            **kwargs,
        )

    def _make_ready(self, document):
        document.state = Document.STATE_WIP_READY
        document._from_service = True
        document.save(update_fields=['state'])
        return document

    def _shared(self, code):
        """Документ с v1, поданный на согласование (этап SHARED, итог A)."""
        document = self._upload(code=code, seq='v1').document
        self._make_ready(document)
        transition_document_zone(self.admin, document, 'submit_review')
        document.refresh_from_db()
        return document

    def _approved_permission(self, document):
        permission = create_change_permission_draft(
            self.gip, self.project, content='Изменение по правилу W7',
        )
        add_change_permission_document(self.gip, permission, document)
        approve_change_permission(self.gip, permission)
        permission.refresh_from_db()
        return permission


class InitialVersionReasonTests(UploadDefectTestBase):
    """Задание 2: причина «Исходная версия» для первой версии."""

    def test_first_upload_with_initial_reason_needs_no_change_basis(self):
        """Сценарий владельца: первая загрузка нового документа с причиной
        «Исходная версия» проходит без «Основания изменения»."""
        version = self._upload(
            'W7U-INIT-1', seq='v1',
            reason_type='initial', reason_text='',
        )

        self.assertEqual(version.version_number, 1)
        self.assertEqual(version.reason_type, 'initial')
        self.assertIsNone(version.change_permission_id)
        self.assertIsNone(version.change_number)
        self.assertEqual(version.get_reason_type_display(), 'Исходная версия')

    def test_initial_reason_shows_in_upload_modal_choices(self):
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('storage:project_detail', args=[self.project.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Исходная версия')

    def test_initial_reason_rejected_when_document_has_versions(self):
        self._upload('W7U-INIT-2', seq='v1', reason_type='initial',
                     reason_text='')
        with self.assertRaises(ValueError) as ctx:
            self._upload('W7U-INIT-2', seq='v2', reason_type='initial',
                         reason_text='')
        self.assertIn('уже есть версии', str(ctx.exception))
        self.assertEqual(
            DocumentVersion.objects.filter(
                document__code='W7U-INIT-2',
            ).count(),
            1,
        )

    def test_initial_reason_does_not_accept_source(self):
        issue_doc = self._upload('W7U-INIT-3', seq='v1').document
        issue = Issue.objects.create(
            document=issue_doc, author=self.gip,
            description='Замечание', status='NEW',
        )
        with self.assertRaises(ValueError) as ctx:
            self._upload(
                'W7U-INIT-4', seq='v1',
                reason_type='initial', reason_object=issue,
            )
        self.assertIn('источник', str(ctx.exception))

    def test_other_reason_still_requires_text(self):
        with self.assertRaises(ValueError) as ctx:
            self._upload('W7U-INIT-5', seq='v1', reason_type='other',
                         reason_text='')
        self.assertIn('Другое', str(ctx.exception))

    def test_ajax_view_first_upload_with_initial_reason(self):
        """Через view загрузки: 200 и версия без РВИ."""
        self.client.force_login(self.developer)
        response = self.client.post(
            reverse('storage:document_upload_ajax', args=[self.project.pk]),
            {
                'section_id': self.section.pk,
                'file': self._file('initial.pdf'),
                'name': 'Первый лист',
                'code': 'W7U-INIT-6',
                'doc_type': 'drawing',
                'reason_type': 'initial',
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        version = DocumentVersion.objects.get(
            document__code='W7U-INIT-6',
        )
        self.assertEqual(version.reason_type, 'initial')
        self.assertIsNone(version.change_permission_id)

    def test_initial_reason_rejected_via_view_when_versions_exist(self):
        self.client.force_login(self.developer)
        first = {
            'section_id': self.section.pk,
            'name': 'Первый лист',
            'code': 'W7U-INIT-7',
            'doc_type': 'drawing',
            'reason_type': 'initial',
        }
        response = self.client.post(
            reverse('storage:document_upload_ajax', args=[self.project.pk]),
            {**first, 'file': self._file('a.pdf')},
        )
        self.assertEqual(response.status_code, 200, response.content)
        response = self.client.post(
            reverse('storage:document_upload_ajax', args=[self.project.pk]),
            {**first, 'file': self._file('b.pdf')},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn(
            'уже есть версии',
            response.json()['error'],
        )


class RviRuleTests(UploadDefectTestBase):
    """Задание 3: РВИ — только для согласованных документов (владелец, 01.12.2026).

    Правила: этап «В разработке» — РВИ не требуется никогда, включая
    документы со статусами (итогами) А/В — это допуск к подаче на
    согласование, а не основание изменения; согласованный документ на
    «На согласовании» и дальше — РВИ обязателен; исходная (первая)
    версия — всегда без РВИ.
    """

    def test_wip_with_outcome_B_does_not_require_rvi(self):
        document = self._upload('W7U-RVI-1', seq='v1').document
        Issue.objects.create(
            document=document, author=self.gip,
            description='Некритично', status='DISCUSSION',
            is_blocking=False,
        )
        document.refresh_from_db()
        self.assertEqual(approval_outcome(document), 'B')
        self.assertEqual(document.state, Document.STATE_WIP_DRAFT)
        self.assertFalse(change_permission_required(document))

        version = self._upload('W7U-RVI-1', seq='v2')

        self.assertEqual(version.version_number, 2)
        self.assertIsNone(version.change_permission_id)
        self.assertIsNone(version.change_number)

    def test_wip_with_outcome_A_does_not_require_rvi(self):
        document = self._upload('W7U-RVI-2', seq='v1').document
        self.assertEqual(approval_outcome(document), 'A')

        version = self._upload('W7U-RVI-2', seq='v2')

        self.assertEqual(version.version_number, 2)
        self.assertFalse(change_permission_required(document))

    def test_agreed_shared_document_requires_rvi_on_reupload(self):
        document = self._shared('W7U-RVI-3')
        self.assertEqual(document.state, Document.STATE_SHARED)
        self.assertEqual(approval_outcome(document), 'A')
        self.assertTrue(change_permission_required(document))

        with self.assertRaises(PermissionDenied) as ctx:
            self._upload('W7U-RVI-3', seq='v2')
        self.assertIn('РВИ', str(ctx.exception))

        permission = self._approved_permission(document)
        version = self._upload(
            'W7U-RVI-3', seq='v3', change_permission=permission,
        )
        self.assertEqual(version.version_number, 2)
        self.assertEqual(version.change_permission_id, permission.pk)
        self.assertEqual(version.change_number, 1)

    def test_initial_upload_needs_no_rvi_even_for_card_in_rvi_scope(self):
        """Регресс дефекта: карточка без единой версии в охвате РВИ —
        исходная загрузка проходит без основания (первая версия — не
        изменение)."""
        document = Document.objects.create(
            project=self.project, section=self.section, code='W7U-RVI-4',
            name='Карточка без версий', doc_type='drawing',
            state=Document.STATE_SHARED, created_by=self.gip,
        )
        document._from_service = True
        document.save()
        self.assertTrue(change_permission_required(document))

        version = self._upload(
            'W7U-RVI-4', seq='v1',
            reason_type='initial', reason_text='',
        )

        self.assertEqual(version.version_number, 1)
        self.assertIsNone(version.change_permission_id)
        self.assertIsNone(version.change_number)

    def test_second_version_after_initial_still_follows_scope(self):
        """Исключение только для первой версии: вторая загрузка в
        согласованную карточку — снова в охвате РВИ."""
        document = Document.objects.create(
            project=self.project, section=self.section, code='W7U-RVI-5',
            name='Карточка с одной версией', doc_type='drawing',
            state=Document.STATE_SHARED, created_by=self.gip,
        )
        document._from_service = True
        document.save()

        self._upload('W7U-RVI-5', seq='v1', reason_type='initial',
                     reason_text='')
        with self.assertRaises(PermissionDenied):
            self._upload('W7U-RVI-5', seq='v2', reason_type='other',
                         reason_text='Изменение согласованного')
