"""Замечание остаётся за документом до снятия/аннулирования человеком.

Источник: решение владельца 22.12.2026 (дословно): «Замечания сохраняются за
документом вплоть до их полного снятия/аннулирования человеком, в не
зависимости от того, в каком цикле находится документ.»

Группы:

* ``IssueClosureByHumanTests`` — закрыть замечание может только человек, с
  фиксацией кто/когда (``closed_at``/``closed_by`` + ``IssueClosureLog``);
* ``IssueClosureHistoryTests`` — история закрытия переживает повторное открытие
  и неизменяема;
* ``IssueStaysWithDocumentTests`` — карточка документа видит все замечания
  документа: по любой версии, открытые и закрытые, с подписью цикла.
"""

import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from issues.models import IssueClosureLog
from storage.domain.models import (
    Company,
    Project,
    ProjectMembership,
    Section,
    UserProfile,
)
from storage.domain.services import (
    create_issue,
    decorate_issue_lifecycle,
    document_remarks,
    issue_lifecycle_state,
    update_issue_status,
    upload_document,
)

User = get_user_model()


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class IssueLifecycleTestBase(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания замечаний')
        self.gip = User.objects.create_user('gip_life', password='pass')
        UserProfile.objects.update_or_create(
            user=self.gip, defaults={'role': 'gip', 'company': self.company},
        )
        self.checker = User.objects.create_user('checker_life', password='pass')
        UserProfile.objects.update_or_create(
            user=self.checker,
            defaults={'role': 'checker', 'company': self.company},
        )
        self.project = Project.objects.create(
            company=self.company,
            code='P-LIFE',
            name='Проект замечаний',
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
        self.version = self._upload(self.section, 'АР-LIFE-01', 'План')
        self.document = self.version.document

    def _upload(self, section, code, name):
        return upload_document(
            user=self.gip,
            project=self.project,
            section=section,
            code=code,
            name=name,
            doc_type='drawing',
            file=SimpleUploadedFile(
                f'{code}.pdf', b'data', content_type='application/pdf',
            ),
            reason_text='Причина выпуска',
        )

    def _issue(self, text='Замечание', **kwargs):
        return create_issue(self.gip, self.document, text, **kwargs)


class IssueClosureByHumanTests(IssueLifecycleTestBase):
    """Закрытие — только человеком и только явным переходом статуса."""

    def test_new_issue_has_no_closure_trace(self):
        issue = self._issue()

        self.assertEqual(issue.status, 'NEW')
        self.assertIsNone(issue.closed_at)
        self.assertIsNone(issue.closed_by)
        self.assertEqual(IssueClosureLog.objects.filter(issue=issue).count(), 0)
        self.assertTrue(issue_lifecycle_state(issue)['is_open'])

    def test_human_close_records_author_and_time(self):
        issue = self._issue()

        update_issue_status(self.checker, issue, 'CLOSED')

        issue.refresh_from_db()
        self.assertEqual(issue.status, 'CLOSED')
        self.assertIsNotNone(issue.closed_at)
        self.assertEqual(issue.closed_by, self.checker)
        log = IssueClosureLog.objects.get(issue=issue)
        self.assertEqual(log.status, 'CLOSED')
        self.assertEqual(log.previous_status, 'NEW')
        self.assertEqual(log.closed_by, self.checker)
        self.assertIsNotNone(log.closed_at)
        state = issue_lifecycle_state(issue)
        self.assertTrue(state['is_closed'])
        self.assertIn('checker_life', state['closure_label'])

    def test_human_cancellation_is_recorded(self):
        issue = self._issue()

        update_issue_status(self.gip, issue, 'CANCELLED')

        issue.refresh_from_db()
        self.assertEqual(issue.status, 'CANCELLED')
        log = IssueClosureLog.objects.get(issue=issue)
        self.assertEqual(log.status, 'CANCELLED')
        self.assertEqual(log.closed_by, self.gip)

    def test_done_does_not_close_issue(self):
        """«Выполнено» исполнителем — не снятие: замечание остаётся за документом."""
        issue = self._issue()

        update_issue_status(self.gip, issue, 'DONE')

        issue.refresh_from_db()
        self.assertEqual(issue.status, 'DONE')
        self.assertEqual(IssueClosureLog.objects.filter(issue=issue).count(), 0)
        state = issue_lifecycle_state(issue)
        self.assertTrue(state['is_open'])
        self.assertEqual(state['closure_label'], '')


class IssueClosureHistoryTests(IssueLifecycleTestBase):
    """История закрытия с автором сохраняется и не переписывается."""

    def test_history_survives_reopen(self):
        issue = self._issue()
        update_issue_status(self.checker, issue, 'CLOSED')

        issue.refresh_from_db()
        update_issue_status(self.gip, issue, 'IN_PROGRESS')

        issue.refresh_from_db()
        self.assertEqual(issue.status, 'IN_PROGRESS')
        # Текущие поля закрытия сняты (замечание снова открыто)...
        self.assertIsNone(issue.closed_at)
        self.assertIsNone(issue.closed_by)
        # ...но история того, кто и когда снял, осталась.
        log = IssueClosureLog.objects.get(issue=issue)
        self.assertEqual(log.closed_by, self.checker)
        self.assertEqual(log.status, 'CLOSED')

    def test_two_closures_are_two_history_rows(self):
        issue = self._issue()
        update_issue_status(self.checker, issue, 'REJECTED')
        update_issue_status(self.checker, issue, 'CLOSED')
        issue.refresh_from_db()
        update_issue_status(self.gip, issue, 'IN_PROGRESS')
        issue.refresh_from_db()
        update_issue_status(self.checker, issue, 'CANCELLED')

        rows = list(IssueClosureLog.objects.filter(issue=issue).order_by('pk'))
        self.assertEqual([row.status for row in rows], ['CLOSED', 'CANCELLED'])
        self.assertEqual({row.closed_by_id for row in rows}, {self.checker.pk})

    def test_log_rows_are_append_only(self):
        issue = self._issue()
        update_issue_status(self.checker, issue, 'CLOSED')
        log = IssueClosureLog.objects.get(issue=issue)

        log.status = 'CANCELLED'
        with self.assertRaises(ValueError):
            log.save()
        with self.assertRaises(ValueError):
            log.delete()

        self.assertEqual(IssueClosureLog.objects.get(issue=issue).status, 'CLOSED')


class IssueStaysWithDocumentTests(IssueLifecycleTestBase):
    """Карточка документа видит замечания документа независимо от версии/цикла."""

    def test_all_document_issues_are_listed(self):
        first = self._issue('Замечание по первой версии')
        second = self._issue('Замечание без версии')
        update_issue_status(self.checker, first, 'CLOSED')

        listed = decorate_issue_lifecycle(document_remarks(self.document))

        self.assertEqual({issue.pk for issue in listed}, {first.pk, second.pk})
        by_pk = {issue.pk: issue for issue in listed}
        self.assertTrue(by_pk[first.pk].is_closed_issue)
        self.assertFalse(by_pk[second.pk].is_closed_issue)
        for issue in listed:
            self.assertEqual(issue.cycle_label, 'Вне цикла')

    def test_issue_of_other_document_is_not_listed(self):
        other_section = Section.objects.create(
            project=self.project, code='КР', name='КР', order=2,
        )
        other_version = self._upload(other_section, 'КР-LIFE-01', 'Разрез')
        own = self._issue('Своё')
        foreign = create_issue(self.gip, other_version.document, 'Чужое')

        listed = {issue.pk for issue in document_remarks(self.document)}

        self.assertEqual(listed, {own.pk})
        self.assertNotIn(foreign.pk, listed)

    def test_card_marks_closed_issue_state(self):
        issue = self._issue('Снять после проверки')
        update_issue_status(self.checker, issue, 'CLOSED')

        decorated = decorate_issue_lifecycle(document_remarks(self.document))[0]

        self.assertTrue(decorated.is_closed_issue)
        self.assertIn('Снято', decorated.closure_label)
        self.assertIn('checker_life', decorated.closure_label)
