"""W7 (дефекты ручной приёмки, 01.12.2026): загрузка документа.

Регрессии задания 2 — причина версии «Исходная версия»: первая версия
нового документа оформляется без «Основания изменения», без текста
причины и без источника; для документа с версиями причина отклоняется.

Полные прогоны не запускаются — только целевые модули (--parallel 1).
"""

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from issues.models import Issue
from storage.domain.models import (
    Company,
    DocumentVersion,
    Section,
    UserProfile,
)
from storage.domain.services import (
    create_project,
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
