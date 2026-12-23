"""S-17/S-19: журнал человеческих решений (append-only) и RBAC/Company.

Проверяется:
- решение человека — новая строка журнала на каждое действие (история видна),
  не меняет Finding/Issue/Document и не создаёт IssueClosureLog;
- «Принято» не означает «исправлено»/«закрыто»: Issue.status остаётся прежним;
- append-only защищён моделью, QuerySet-ом и БД-констрейнтами;
- права: предикаты ядра, Company-изоляция, чужие ID → 404/403, observer —
  только чтение, роль-матрица совпадает с матрицей замечаний ядра.
"""

from __future__ import annotations

from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.http import Http404

from institute.domain import access
from institute.domain.decision_models import (
    FindingDecision,
    FindingHumanDecision,
)
from institute.domain.models import Finding
from institute.domain.services import (
    get_finding_decisions,
    record_finding_decision,
    save_finding,
)
from institute.tests import builders, ui_fixtures
from institute.tests.ui_fixtures import InstituteDataTestCase
from issues.models import Issue, IssueClosureLog
from storage.domain.models import Document, UserProfile
from storage.domain.services import allowed_issue_statuses


class FindingDecisionJournalTests(InstituteDataTestCase):
    def test_accept_records_journal_and_does_not_touch_issue_or_document(self):
        checker = self.user('checker')
        finding_before = Finding.objects.values().get(pk=self.finding.pk)
        issue_before = Issue.objects.values().get(pk=self.issue.pk)
        document_before = Document.objects.values().get(pk=self.document.pk)

        row = record_finding_decision(
            user=checker, finding=self.finding,
            decision=FindingDecision.ACCEPTED, comment='Цитата подтверждена',
        )

        self.assertEqual(row.decision, 'accepted')
        self.assertEqual(row.comment, 'Цитата подтверждена')
        self.assertEqual(row.finding_id, self.finding.pk)
        self.assertEqual(row.author_id, checker.pk)
        self.assertEqual(row.author_name, checker.username)
        self.assertEqual(row.author_role, 'checker')
        self.assertIsNotNone(row.decided_at)

        self.assertEqual(Finding.objects.values().get(pk=self.finding.pk), finding_before)
        self.assertEqual(Issue.objects.values().get(pk=self.issue.pk), issue_before)
        self.assertEqual(Document.objects.values().get(pk=self.document.pk), document_before)
        self.assertEqual(Issue.objects.get(pk=self.issue.pk).status, 'NEW')
        self.assertIsNone(Issue.objects.get(pk=self.issue.pk).closed_at)
        self.assertFalse(IssueClosureLog.objects.exists())

    def test_repeat_decision_appends_new_row_and_keeps_history(self):
        checker = self.user('checker')
        first = record_finding_decision(
            user=checker, finding=self.finding,
            decision=FindingDecision.ACCEPTED, comment='первое решение',
        )
        second = record_finding_decision(
            user=checker, finding=self.finding,
            decision=FindingDecision.NEEDS_REWORK, comment='вернуть на доработку',
        )
        rows = list(get_finding_decisions(self.finding))
        self.assertEqual([row.pk for row in rows], [second.pk, first.pk])
        self.assertEqual(rows[0].decision, 'needs_rework')
        self.assertEqual(rows[1].decision, 'accepted')
        self.assertEqual(rows[1].comment, 'первое решение')
        self.assertEqual(FindingHumanDecision.objects.filter(finding=self.finding).count(), 2)

    def test_rejected_and_rework_require_comment(self):
        checker = self.user('checker')
        for decision in (FindingDecision.REJECTED, FindingDecision.NEEDS_REWORK):
            for comment in ('', '   '):
                with self.subTest(decision=decision, comment=comment):
                    with self.assertRaises(ValidationError) as ctx:
                        record_finding_decision(
                            user=checker, finding=self.finding,
                            decision=decision, comment=comment,
                        )
                    self.assertIn('comment', ctx.exception.message_dict)
        self.assertFalse(FindingHumanDecision.objects.exists())

    def test_invalid_decision_and_comment_length_are_rejected(self):
        checker = self.user('checker')
        for bad in ('', 'approved', 'done', 'CONFIRMED', 'closed'):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError) as ctx:
                    record_finding_decision(
                        user=checker, finding=self.finding, decision=bad,
                    )
                self.assertIn('decision', ctx.exception.message_dict)
        with self.assertRaises(ValidationError) as ctx:
            record_finding_decision(
                user=checker, finding=self.finding,
                decision=FindingDecision.ACCEPTED, comment='x' * 4001,
            )
        self.assertIn('comment', ctx.exception.message_dict)
        self.assertFalse(FindingHumanDecision.objects.exists())

    def test_accepted_without_comment_is_allowed_and_whitespace_trimmed(self):
        checker = self.user('checker')
        row = record_finding_decision(
            user=checker, finding=self.finding,
            decision=FindingDecision.ACCEPTED, comment='   ',
        )
        self.assertEqual(row.comment, '')
        row2 = record_finding_decision(
            user=checker, finding=self.finding,
            decision=FindingDecision.REJECTED, comment='  не подтверждено  ',
        )
        self.assertEqual(row2.comment, 'не подтверждено')

    def test_append_only_model_and_queryset(self):
        checker = self.user('checker')
        row = record_finding_decision(
            user=checker, finding=self.finding,
            decision=FindingDecision.ACCEPTED, comment='ok',
        )
        before = FindingHumanDecision.objects.values().get(pk=row.pk)

        row.decision = 'rejected'
        with self.assertRaises(ValueError):
            row.save()
        with self.assertRaises(ValueError):
            row.delete()
        with self.assertRaises(ValueError):
            FindingHumanDecision.objects.filter(pk=row.pk).update(decision='rejected')
        with self.assertRaises(ValueError):
            FindingHumanDecision.objects.filter(pk=row.pk).delete()
        with self.assertRaises(ValueError):
            FindingHumanDecision.objects.bulk_create([
                FindingHumanDecision(finding=self.finding, decision='accepted'),
            ])
        with self.assertRaises(ValueError):
            FindingHumanDecision.objects.bulk_update([row], ['decision'])
        self.assertEqual(FindingHumanDecision.objects.values().get(pk=row.pk), before)

    def test_db_constraints_and_protected_finding(self):
        checker = self.user('checker')
        # БД-констрейнты в обход модели (save_base) — недопустимое решение и
        # отклонение без комментария.
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                FindingHumanDecision(
                    finding=self.finding, decision='approved',
                    comment='x', author=checker,
                ).save_base(force_insert=True)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                FindingHumanDecision(
                    finding=self.finding, decision='rejected',
                    comment='', author=checker,
                ).save_base(force_insert=True)
        self.assertFalse(FindingHumanDecision.objects.exists())

        record_finding_decision(
            user=checker, finding=self.finding,
            decision=FindingDecision.ACCEPTED, comment='ok',
        )
        with self.assertRaises(ProtectedError):
            self.finding.delete()
        with self.assertRaises(ProtectedError):
            self.task.delete()
        self.assertEqual(FindingHumanDecision.objects.count(), 1)

    def test_author_snapshot_survives_user_deletion(self):
        checker = self.user('checker', name='s17-deletable-checker')
        row = record_finding_decision(
            user=checker, finding=self.finding,
            decision=FindingDecision.ACCEPTED, comment='ok',
        )
        author_name = row.author_name
        checker.delete()
        row.refresh_from_db()
        self.assertIsNone(row.author_id)
        self.assertEqual(row.author_name, author_name)
        self.assertEqual(row.author_role, 'checker')

    def test_viewer_and_foreign_company_cannot_record(self):
        viewer = self.user('viewer')
        with self.assertRaises(PermissionDenied):
            record_finding_decision(
                user=viewer, finding=self.finding,
                decision=FindingDecision.ACCEPTED, comment='x',
            )
        stranger = ui_fixtures.make_user(
            's17-stranger-admin', self.foreign_company(), 'admin',
        )
        with self.assertRaises(PermissionDenied):
            record_finding_decision(
                user=stranger, finding=self.finding,
                decision=FindingDecision.ACCEPTED, comment='x',
            )
        self.assertFalse(FindingHumanDecision.objects.exists())


class FindingAccessPredicateTests(InstituteDataTestCase):
    def test_role_matrix_for_finding_with_issue_equals_issue_matrix(self):
        membership = {'developer': 'developer', 'gip': 'gip'}
        decided = set()
        for role, _label in UserProfile.ROLE_CHOICES:
            user = self.user(role, membership=membership.get(role))
            expected = bool(allowed_issue_statuses(user, self.issue))
            with self.subTest(role=role):
                self.assertEqual(
                    access.can_decide_finding(user, self.finding), expected,
                )
            if expected:
                decided.add(role)
        # Круг ролей решения по находке совпадает с матрицей замечаний ядра.
        self.assertEqual(decided, set(access.FINDING_DECISION_ROLES))
        self.assertNotIn('viewer', decided)
        self.assertNotIn('contractor', decided)
        self.assertNotIn('manager', decided)
        self.assertNotIn('group_leader', decided)

    def test_role_matrix_for_finding_without_issue(self):
        task = ui_fixtures.make_raw_task(
            self.document, self.version,
            position=self.position, skill=self.skill,
        )
        finding = save_finding(task=task, draft=builders.make_draft())
        self.assertIsNone(finding.issue_id)
        membership = {'developer': 'developer', 'gip': 'gip'}
        for role, _label in UserProfile.ROLE_CHOICES:
            user = self.user(role, membership=membership.get(role))
            with self.subTest(role=role):
                self.assertEqual(
                    access.can_decide_finding(user, finding),
                    role in access.FINDING_DECISION_ROLES,
                )

    def test_observer_is_read_only(self):
        viewer = self.user('viewer')
        self.assertTrue(access.can_view_panel(viewer))
        self.assertTrue(
            access.accessible_review_tasks(viewer).filter(pk=self.task.pk).exists(),
        )
        self.assertTrue(
            access.accessible_findings(viewer).filter(pk=self.finding.pk).exists(),
        )
        self.assertFalse(access.can_decide_finding(viewer, self.finding))
        with self.assertRaises(PermissionDenied):
            access.ensure_decide_finding(viewer, self.finding)

    def test_foreign_company_sees_nothing_and_gets_404(self):
        stranger = ui_fixtures.make_user(
            's17-foreign-admin', self.foreign_company(), 'admin',
        )
        self.assertTrue(access.can_view_panel(stranger))
        self.assertFalse(access.accessible_review_tasks(stranger).exists())
        self.assertFalse(access.accessible_findings(stranger).exists())
        with self.assertRaises(Http404):
            access.get_visible_task(stranger, self.task.pk)
        with self.assertRaises(Http404):
            access.get_visible_finding(stranger, self.finding.pk)
        self.assertFalse(access.can_decide_finding(stranger, self.finding))

    def test_no_profile_or_no_company_cannot_view_panel(self):
        self.assertFalse(access.can_view_panel(AnonymousUser()))
        no_profile = ui_fixtures.make_user('s17-no-profile', None, None)
        self.assertFalse(access.can_view_panel(no_profile))
        with self.assertRaises(PermissionDenied):
            access.ensure_panel_access(no_profile)
        no_company = ui_fixtures.make_user('s17-no-company', None, 'checker')
        self.assertFalse(access.can_view_panel(no_company))
        self.assertFalse(access.accessible_review_tasks(no_company).exists())
        self.assertFalse(access.accessible_findings(no_company).exists())
        superuser = ui_fixtures.make_superuser('s17-superuser-panel')
        self.assertTrue(access.can_view_panel(superuser))

    def test_developer_requires_project_membership(self):
        developer = self.user('developer')
        self.assertFalse(
            access.accessible_review_tasks(developer).filter(pk=self.task.pk).exists(),
        )
        self.assertFalse(
            access.accessible_findings(developer).filter(pk=self.finding.pk).exists(),
        )
        with self.assertRaises(Http404):
            access.get_visible_task(developer, self.task.pk)
        with self.assertRaises(Http404):
            access.get_visible_finding(developer, self.finding.pk)

        ui_fixtures.add_member(self.project, developer, 'developer')
        self.assertTrue(
            access.accessible_review_tasks(developer).filter(pk=self.task.pk).exists(),
        )
        self.assertTrue(
            access.accessible_findings(developer).filter(pk=self.finding.pk).exists(),
        )
        self.assertTrue(access.can_decide_finding(developer, self.finding))

    def test_gip_only_own_project(self):
        gip = self.user('gip', membership='gip')
        self.assertTrue(access.can_decide_finding(gip, self.finding))
        self.assertTrue(
            access.accessible_review_tasks(gip).filter(pk=self.task.pk).exists(),
        )

    def test_contractor_reads_only_allowed_sections_and_cannot_decide(self):
        contractor = self.user('contractor')
        self.assertFalse(access.accessible_review_tasks(contractor).exists())
        self.assertFalse(access.accessible_findings(contractor).exists())
        self.assertFalse(access.can_decide_finding(contractor, self.finding))

        contractor.userprofile.allowed_sections.add(self.section)
        self.assertTrue(
            access.accessible_review_tasks(contractor).filter(pk=self.task.pk).exists(),
        )
        self.assertTrue(
            access.accessible_findings(contractor).filter(pk=self.finding.pk).exists(),
        )
        self.assertFalse(access.can_decide_finding(contractor, self.finding))

    def test_closed_issue_blocks_developer_but_not_admin(self):
        developer = self.user('developer', membership='developer')
        admin = self.user('admin')
        self.assertTrue(access.can_decide_finding(developer, self.finding))
        Issue.objects.filter(pk=self.issue.pk).update(status='CLOSED')
        self.issue.refresh_from_db()
        self.assertFalse(access.can_decide_finding(developer, self.finding))
        self.assertTrue(access.can_decide_finding(admin, self.finding))

    def test_superuser_sees_all_and_decides(self):
        superuser = ui_fixtures.make_superuser('s17-superuser-access')
        self.assertTrue(
            access.accessible_review_tasks(superuser).filter(pk=self.task.pk).exists(),
        )
        self.assertTrue(
            access.accessible_findings(superuser).filter(pk=self.finding.pk).exists(),
        )
        self.assertTrue(access.can_decide_finding(superuser, self.finding))

    def test_manage_and_run_predicates(self):
        admin = self.user('admin')
        gip = self.user('gip')
        viewer = self.user('viewer')
        checker = self.user('checker')
        developer = self.user('developer', membership='developer')
        contractor = self.user('contractor')
        superuser = ui_fixtures.make_superuser('s17-superuser-manage')

        for user in (admin, gip, superuser):
            self.assertTrue(access.can_manage_review_tasks(user))
        for user in (viewer, checker, developer, contractor):
            self.assertFalse(access.can_manage_review_tasks(user))

        self.assertTrue(access.can_run_review_task(checker, self.task))
        self.assertTrue(access.can_run_review_task(developer, self.task))
        self.assertTrue(access.can_run_review_task(admin))
        self.assertTrue(access.can_run_review_task(superuser))
        self.assertFalse(access.can_run_review_task(viewer, self.task))
        self.assertFalse(access.can_run_review_task(contractor, self.task))
        self.assertFalse(access.can_run_review_task(AnonymousUser()))
