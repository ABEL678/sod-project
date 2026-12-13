"""Обходы закрытия замечания, найденные аудитом 2026-12-15 (M-1…M-5).

Источник — ``docs/audit/2026-12-15-remarks-stay-with-document.md`` §3 и решение
владельца 22.12.2026: замечание закрывает человек, факт закрытия неизменяем и
переживает удаление пользователя.

Группы:

* ``IssueAdminGuardTests`` — M-1 (статус в админке только для чтения) и
  M-2 (удаление строк журнала из админки запрещено);
* ``IssueClosureLogQuerySetTests`` — M-3 (правка/удаление журнала отклоняются
  и на уровне ``QuerySet``);
* ``IssueDeletionKeepsTraceTests`` — M-4 (удаление замечания со следом
  закрытия запрещено; каскад при уничтожении замечания/документа целиком
  зафиксирован как осознанная граница);
* ``IssueClosureAuthorSnapshotTests`` — M-5 (снимок имени автора закрытия
  переживает удаление пользователя).
"""

import tempfile

from django.contrib import admin as django_admin
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase, override_settings

from issues.admin import IssueAdmin, IssueClosureLogAdmin
from issues.models import Issue, IssueClosureLog
from storage.domain.models import (
    Company,
    Project,
    ProjectMembership,
    Section,
    UserProfile,
)
from storage.domain.services import (
    create_issue,
    delete_issue,
    issue_lifecycle_state,
    update_issue_status,
    upload_document,
)

User = get_user_model()


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class IssueClosureHardeningBase(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания обходов')
        self.gip = User.objects.create_user('gip_hard', password='pass')
        UserProfile.objects.update_or_create(
            user=self.gip, defaults={'role': 'gip', 'company': self.company},
        )
        self.checker = User.objects.create_user('checker_hard', password='pass')
        UserProfile.objects.update_or_create(
            user=self.checker,
            defaults={'role': 'checker', 'company': self.company},
        )
        self.superuser = User.objects.create_superuser(
            'root_hard', 'root@example.com', 'pass',
        )
        self.project = Project.objects.create(
            company=self.company,
            code='P-HARD',
            name='Проект обходов',
            status='active',
            created_by=self.gip,
        )
        ProjectMembership.objects.update_or_create(
            project=self.project, user=self.gip,
            defaults={'role_in_project': 'gip'},
        )
        self.section = Section.objects.create(
            project=self.project, code='АР', name='АР', order=1,
        )
        version = upload_document(
            user=self.gip,
            project=self.project,
            section=self.section,
            code='АР-HARD-01',
            name='План',
            doc_type='drawing',
            file=SimpleUploadedFile(
                'hard.pdf', b'data', content_type='application/pdf',
            ),
            reason_text='Причина выпуска',
        )
        self.document = version.document

    def _issue(self, text='Замечание'):
        return create_issue(self.gip, self.document, text)

    def _closed_issue(self, text='Снятое замечание'):
        issue = self._issue(text)
        update_issue_status(self.checker, issue, 'CLOSED')
        issue.refresh_from_db()
        return issue

    def _request(self, user):
        request = RequestFactory().get('/admin/issues/')
        request.user = user
        return request


class IssueAdminGuardTests(IssueClosureHardeningBase):
    """M-1 и M-2: админка не меняет статус и не удаляет строки журнала."""

    def test_issue_status_is_readonly_in_admin(self):
        model_admin = IssueAdmin(Issue, django_admin.site)
        request = self._request(self.superuser)
        issue = self._issue()

        self.assertIn('status', model_admin.get_readonly_fields(request, issue))
        form_class = model_admin.get_form(request)
        self.assertNotIn('status', form_class.base_fields)

    def test_closure_log_admin_cannot_delete_rows(self):
        model_admin = IssueClosureLogAdmin(IssueClosureLog, django_admin.site)
        request = self._request(self.superuser)

        self.assertFalse(model_admin.has_delete_permission(request))
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_change_permission(request))
        self.assertNotIn('delete_selected', model_admin.get_actions(request))


class IssueClosureLogQuerySetTests(IssueClosureHardeningBase):
    """M-3: append-only держится и на наборе запросов, не только на экземпляре."""

    def setUp(self):
        super().setUp()
        self.issue = self._closed_issue()
        self.log = IssueClosureLog.objects.get(issue=self.issue)

    def test_queryset_update_is_rejected(self):
        with self.assertRaises(ValueError):
            IssueClosureLog.objects.filter(pk=self.log.pk).update(
                status='CANCELLED',
            )
        self.assertEqual(
            IssueClosureLog.objects.get(pk=self.log.pk).status, 'CLOSED',
        )

    def test_queryset_delete_is_rejected(self):
        with self.assertRaises(ValueError):
            IssueClosureLog.objects.filter(pk=self.log.pk).delete()
        self.assertTrue(IssueClosureLog.objects.filter(pk=self.log.pk).exists())

    def test_queryset_bulk_create_is_rejected(self):
        with self.assertRaises(ValueError):
            IssueClosureLog.objects.bulk_create([
                IssueClosureLog(
                    issue=self.issue,
                    status='CANCELLED',
                    previous_status='CLOSED',
                ),
            ])
        self.assertEqual(
            IssueClosureLog.objects.filter(issue=self.issue).count(), 1,
        )

    def test_queryset_bulk_update_is_rejected(self):
        self.log.previous_status = 'CANCELLED'
        with self.assertRaises(ValueError):
            IssueClosureLog.objects.bulk_update([self.log], ['previous_status'])
        self.assertEqual(
            IssueClosureLog.objects.get(pk=self.log.pk).previous_status, 'NEW',
        )


class IssueDeletionKeepsTraceTests(IssueClosureHardeningBase):
    """M-4: след закрытия не стирается удалением замечания человеком."""

    def test_delete_closed_issue_is_forbidden(self):
        issue = self._closed_issue()

        with self.assertRaises(PermissionDenied):
            delete_issue(self.gip, issue)

        self.assertTrue(Issue.objects.filter(pk=issue.pk).exists())
        self.assertTrue(
            IssueClosureLog.objects.filter(issue_id=issue.pk).exists(),
        )

    def test_issue_without_closure_trace_is_still_deletable(self):
        issue = self._issue('Без истории')

        delete_issue(self.gip, issue)

        self.assertFalse(Issue.objects.filter(pk=issue.pk).exists())

    def test_superuser_may_purge_closed_issue(self):
        issue = self._closed_issue()

        delete_issue(self.superuser, issue)

        self.assertFalse(Issue.objects.filter(pk=issue.pk).exists())

    def test_deleting_issue_queryset_still_cascades(self):
        """Осознанная граница: уничтожение замечания целиком уносит журнал.

        Следа без объекта не существует; человеческий путь удаления закрыт
        ``delete_issue`` выше, а массовая уборка (очистка корзины) идёт
        каскадом и не должна упираться в append-only.
        """
        issue = self._closed_issue()

        Issue.objects.filter(pk=issue.pk).delete()

        self.assertFalse(
            IssueClosureLog.objects.filter(issue_id=issue.pk).exists(),
        )


class IssueAdminDeleteForbiddenTests(IssueClosureHardeningBase):
    """§3.1 аудита 2026-12-15-hardening: из админки замечание не удаляется.

    ``delete_selected`` идёт через ``QuerySet.delete()``, минуя ``delete_issue()``
    (M-4) и ``IssueClosureLogQuerySet`` (M-3), и уносит журнал каскадом —
    это тот же акт «человек стирает след», который M-4 запрещает.
    """

    def test_admin_cannot_delete_issue(self):
        model_admin = IssueAdmin(Issue, django_admin.site)
        request = self._request(self.superuser)

        self.assertFalse(model_admin.has_delete_permission(request))
        self.assertFalse(model_admin.has_delete_permission(request, None))

    def test_delete_selected_action_is_absent(self):
        model_admin = IssueAdmin(Issue, django_admin.site)
        request = self._request(self.superuser)

        self.assertNotIn('delete_selected', model_admin.get_actions(request))

    def test_admin_delete_view_keeps_issue_and_trace(self):
        issue = self._closed_issue()
        self.client.force_login(self.superuser)

        response = self.client.post(
            f'/admin/issues/issue/{issue.pk}/delete/',
            {'post': 'yes'},
        )

        self.assertEqual(response.status_code, 403)
        self.assertTrue(Issue.objects.filter(pk=issue.pk).exists())
        self.assertTrue(
            IssueClosureLog.objects.filter(issue_id=issue.pk).exists(),
        )


class IssueClosureAuthorSnapshotTests(IssueClosureHardeningBase):
    """M-5: «кто снял» переживает удаление пользователя."""

    def test_snapshot_is_written_on_close(self):
        issue = self._closed_issue()

        log = IssueClosureLog.objects.get(issue=issue)

        self.assertEqual(log.closed_by_name, 'checker_hard')

    def test_label_survives_user_deletion(self):
        issue = self._closed_issue()

        User.objects.filter(pk=self.checker.pk).delete()

        log = IssueClosureLog.objects.get(issue=issue)
        self.assertIsNone(log.closed_by_id)
        self.assertEqual(log.closed_by_name, 'checker_hard')
        issue.refresh_from_db()
        self.assertIsNone(issue.closed_by_id)
        state = issue_lifecycle_state(issue)
        self.assertIn('checker_hard', state['closed_by_label'])
        self.assertIn('checker_hard', state['closure_label'])
