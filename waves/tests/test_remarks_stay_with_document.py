"""Замечание остаётся за документом при смене цикла, возврате и переприёме.

Источник: решение владельца 22.12.2026 (дословно): «Замечания сохраняются за
документом вплоть до их полного снятия/аннулирования человеком, в не
зависимости от того, в каком цикле находится документ.»

Группы:

* ``RemarkStaysWithDocumentTests`` — возврат в следующий цикл, смена цикла
  (документ предъявлен в следующем цикле), переприём: статус замечания не
  меняется, записей о закрытии не появляется;
* ``RemarkClosedOnlyByHumanTests`` — закрытое человеком замечание возврат в
  следующий цикл не переоткрывает и не «перезакрывает».
"""

from issues.models import IssueClosureLog
from storage.domain.services import (
    decorate_issue_lifecycle,
    document_remarks,
    update_issue_status,
)

from waves.domain import increments
from waves.domain import presentations
from waves.domain.models import Increment
from waves.domain.presentation_models import PresentationOutcome
from waves.tests.increment_base import TODAY
from waves.tests.test_presentation_remark_return import RemarkReturnTestBase


class RemarkStaysWithDocumentTests(RemarkReturnTestBase):
    """Цикл меняется — принадлежность документу и статус замечания остаются."""

    def _assert_untouched(self, issues, status='NEW'):
        for issue in issues:
            issue.refresh_from_db()
            self.assertEqual(issue.status, status)
            self.assertIsNone(issue.closed_at)
            self.assertIsNone(issue.closed_by)
            self.assertFalse(
                IssueClosureLog.objects.filter(issue=issue).exists(),
            )

    def test_return_to_next_cycle_keeps_issue_open(self):
        record, _, issues = self._prepare()

        rows = self._reply(record, all_issues=True)

        self.assertEqual(len(rows), 2)
        self._assert_untouched(issues)
        # Замечание по-прежнему принадлежит документу, а не целевому циклу.
        for issue in issues:
            self.assertIsNotNone(issue.document_id)

    def test_document_in_next_cycle_keeps_old_remarks(self):
        """Документ предъявлен в следующем цикле — замечания первого цикла живы."""
        record, _, issues = self._prepare()
        first_cycle = self.wave.number

        second = increments.create_increment(
            self.gip, self.project, self.next_wave,
            'Комплект цикла 2', [self.version_ar.pk],
        )
        self._close_required(second)
        second = Increment.objects.get(pk=second.pk)
        increments.mark_ready(self.gip, second)
        second_record = presentations.present_increments(
            self.gip, self.next_wave, [second.pk], TODAY, 'ГИП Петров',
        )

        self.assertNotEqual(second_record.wave_id, record.wave_id)
        self._assert_untouched(issues)
        listed = {
            issue.pk: issue
            for issue in document_remarks(self.doc_ar)
        }
        own = [issue for issue in issues if issue.document_id == self.doc_ar.pk]
        self.assertTrue(own)
        for issue in own:
            self.assertIn(issue.pk, listed)
            self.assertEqual(
                listed[issue.pk].presentation.wave.number, first_cycle,
            )

    def test_acceptance_of_next_cycle_does_not_close_old_remarks(self):
        """Переприём (принятие протокола следующего цикла) замечания не закрывает."""
        record, _, issues = self._prepare()
        second = increments.create_increment(
            self.gip, self.project, self.next_wave,
            'Комплект цикла 2', [self.version_ar.pk],
        )
        self._close_required(second)
        second = Increment.objects.get(pk=second.pk)
        increments.mark_ready(self.gip, second)
        second_record = presentations.present_increments(
            self.gip, self.next_wave, [second.pk], TODAY, 'ГИП Петров',
        )
        second.refresh_from_db()

        presentations.record_outcome(
            self.gip, second_record, second,
            PresentationOutcome.Outcome.ACCEPTED, 'Принято без замечаний',
        )

        self._assert_untouched(issues)

    def test_reassign_to_another_cycle_changes_cycle_not_status(self):
        record, _, issues = self._prepare()
        second = increments.create_increment(
            self.gip, self.project, self.next_wave,
            'Комплект цикла 2', [self.version_ar.pk],
        )
        self._close_required(second)
        second = Increment.objects.get(pk=second.pk)
        increments.mark_ready(self.gip, second)
        second_record = presentations.present_increments(
            self.gip, self.next_wave, [second.pk], TODAY, 'ГИП Петров',
        )

        moved = presentations.assign_issue_to_presentation(
            self.gip, issues[0], second_record,
        )

        moved.refresh_from_db()
        self.assertEqual(moved.presentation_id, second_record.pk)
        self._assert_untouched([issues[0]])
        listed = {
            issue.pk: issue
            for issue in decorate_issue_lifecycle(document_remarks(self.doc_ar))
        }
        self.assertEqual(
            listed[issues[0].pk].cycle_label,
            f'Цикл {second_record.wave.number}',
        )
        self.assertFalse(listed[issues[0].pk].is_closed_issue)


class RemarkClosedOnlyByHumanTests(RemarkReturnTestBase):
    """Снятие/аннулирование — только человек; возврат их не переписывает."""

    def test_closed_issue_survives_return(self):
        record, _, issues = self._prepare()
        closed = issues[0]
        update_issue_status(self.checker, closed, 'CLOSED')

        self._reply(record, all_issues=True)

        closed.refresh_from_db()
        self.assertEqual(closed.status, 'CLOSED')
        self.assertEqual(closed.closed_by, self.checker)
        self.assertIsNotNone(closed.closed_at)
        self.assertEqual(
            IssueClosureLog.objects.filter(issue=closed).count(), 1,
        )

    def test_annulled_issue_survives_cycle_change(self):
        record, _, issues = self._prepare()
        annulled = issues[1]
        update_issue_status(self.customer, annulled, 'CANCELLED')
        second = increments.create_increment(
            self.gip, self.project, self.next_wave,
            'Комплект цикла 2', [self.version_ar.pk],
        )
        self._close_required(second)
        second = Increment.objects.get(pk=second.pk)
        increments.mark_ready(self.gip, second)
        presentations.present_increments(
            self.gip, self.next_wave, [second.pk], TODAY, 'ГИП Петров',
        )

        annulled.refresh_from_db()
        self.assertEqual(annulled.status, 'CANCELLED')
        self.assertEqual(annulled.closed_by, self.customer)
        self.assertEqual(
            IssueClosureLog.objects.get(issue=annulled).status, 'CANCELLED',
        )
