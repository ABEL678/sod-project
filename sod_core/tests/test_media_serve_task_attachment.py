"""R-1: вложения заданий через /media/ — граница компании как у HTML-карточки."""

import shutil
import tempfile

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings

from storage.domain.models import (
    Company,
    DesignTask,
    DesignTaskAttachment,
    Project,
    ProjectMembership,
    Section,
    UserProfile,
)


MEDIA_ROOT = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class TaskAttachmentMediaAccessTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        cls.company_a = Company.objects.create(name='company A')
        cls.company_b = Company.objects.create(name='company B')
        cls.author = User.objects.create_user(username='author', password='x')
        UserProfile.objects.update_or_create(
            user=cls.author,
            defaults={'company': cls.company_a, 'role': 'developer'},
        )

        cls.project_a = cls._project(cls.company_a, 'PRJ-A')
        cls.project_b = cls._project(cls.company_b, 'PRJ-B')
        cls.attachment_a = cls._attachment(cls.project_a, 'task-a.txt', b'file A')
        cls.attachment_b = cls._attachment(cls.project_b, 'task-b.txt', b'file B')

        cls.manager_a = cls._user('manager_a', cls.company_a, 'manager')
        cls.gip_a = cls._user('gip_a', cls.company_a, 'gip')
        cls.admin_a = cls._user('admin_a', cls.company_a, 'admin')
        cls.member_a = cls._user('member_a', cls.company_a, 'developer')
        ProjectMembership.objects.create(
            project=cls.project_a, user=cls.member_a,
            role_in_project='developer',
        )
        ProjectMembership.objects.create(
            project=cls.project_a, user=cls.gip_a, role_in_project='gip',
        )
        cls.developer_a = cls._user('developer_a', cls.company_a, 'developer')

    @staticmethod
    def _user(username, company, role):
        user = User.objects.create_user(username=username, password='x')
        UserProfile.objects.update_or_create(
            user=user, defaults={'company': company, 'role': role},
        )
        return user

    @staticmethod
    def _project(company, code):
        project = Project.objects.create(
            company=company, code=code, name=f'Проект {code}',
            status='active', created_by=User.objects.get(username='author'),
        )
        Section.objects.create(project=project, code='АР', name='АР', order=1)
        Section.objects.create(project=project, code='КР', name='КР', order=2)
        return project

    @staticmethod
    def _attachment(project, filename, content):
        sections = list(project.sections.order_by('order'))
        task = DesignTask.objects.create(
            project=project,
            source_section=sections[0],
            target_section=sections[1],
            author=User.objects.get(username='author'),
            title='Задание',
            description='Описание',
        )
        attachment = DesignTaskAttachment(
            task=task,
            file=filename,
            kind=DesignTaskAttachment.Kind.COMMENT,
            uploaded_by=task.author,
        )
        attachment.file.save(filename, ContentFile(content), save=True)
        return attachment

    def _get(self, attachment):
        return self.client.get('/media/' + attachment.file.name)

    def _body(self, response):
        # Не вызываем response.close(): его request_finished закрывает
        # соединение БД внутри TestCase, и следующий force_login падает.
        return b''.join(response.streaming_content)

    def test_foreign_company_staff_cannot_download(self):
        for role_user in (self.manager_a, self.gip_a, self.admin_a):
            self.client.force_login(role_user)
            response = self._get(self.attachment_b)
            self.assertEqual(response.status_code, 404, role_user.username)
            self.assertNotContains(response, 'file B', status_code=404)

    def test_same_company_authorized_users_download(self):
        for user in (self.member_a, self.gip_a, self.admin_a):
            self.client.force_login(user)
            response = self._get(self.attachment_a)
            self.assertEqual(response.status_code, 200, user.username)
            self.assertEqual(self._body(response), b'file A', user.username)

    def test_same_company_staff_outside_project_still_denied(self):
        self.client.force_login(self.developer_a)
        self.assertEqual(self._get(self.attachment_a).status_code, 404)

    def test_anonymous_redirected_to_login(self):
        response = self._get(self.attachment_b)
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)
