"""Статусы А/В/С предъявления — уровень комплекта, раздела и тома.

Решение владельца от 16.12.2026 (дословно — ``_analysis/sod_presentation_abc.md``
и ``docs/ARCHITECTURE.md``):

- три финальных статуса документа приводятся к А/В/С, при этом значения
  ``PresentationOutcome.Outcome`` в базе не переписываются (совместимость);
- комплект/раздел/том получают наихудший статус документа внутри себя;
- промежуточные состояния комплектов: «на согласовании» (``presented``) и
  «аннулирован» (``annulled``).
"""

from django.test import TestCase

from storage.domain.models import Document
from storage.domain.outcomes import (
    STATUS_A,
    STATUS_ANNULLED,
    STATUS_B,
    STATUS_C,
    STATUS_IN_REVIEW,
    aggregate_status,
)

from waves.domain import increments, presentations
from waves.domain.models import Increment
from waves.domain.presentation_models import PresentationOutcome
from waves.domain.presentation_statuses import (
    INCREMENT_STATUS_TO_ABC,
    OUTCOME_TO_STATUS,
    increment_status,
    increment_status_label,
    increments_status,
    outcome_status,
)
from waves.tests.increment_base import TODAY, IncrementTestBase


class OutcomeStatusTests(TestCase):
    """Исход предъявления → финальный статус А/В/С (три значения, без потерь)."""

    def test_contract_mapping_covers_exactly_three_outcomes(self):
        self.assertEqual(
            set(OUTCOME_TO_STATUS),
            {'accepted', 'accepted_with_remarks', 'rejected'},
        )
        self.assertEqual(set(OUTCOME_TO_STATUS.values()), {'A', 'B', 'C'})

    def test_accepted_is_a(self):
        self.assertEqual(
            outcome_status(PresentationOutcome.Outcome.ACCEPTED), STATUS_A,
        )

    def test_accepted_with_remarks_is_b(self):
        self.assertEqual(
            outcome_status(PresentationOutcome.Outcome.ACCEPTED_WITH_REMARKS),
            STATUS_B,
        )

    def test_rejected_is_c(self):
        self.assertEqual(
            outcome_status(PresentationOutcome.Outcome.REJECTED), STATUS_C,
        )

    def test_unknown_outcome_is_rejected(self):
        with self.assertRaisesMessage(ValueError, 'Неизвестный исход'):
            outcome_status('approved')


class IncrementStatusTests(IncrementTestBase):
    """Статус комплекта: финальные А/В/С и промежуточные состояния."""

    def _ready_increment(self, name='Комплект А/В/С', versions=None):
        increment = self._increment(name=name, versions=versions)
        self._close_required(increment)
        return increments.mark_ready(self.gip, increment)

    def test_draft_increment_has_no_status(self):
        draft = self._increment(name='Черновик')
        self.assertEqual(increment_status(draft), '')

    def test_presented_increment_is_in_review(self):
        """Промежуточное состояние «на согласовании» — существующий ``presented``."""
        increment = self._ready_increment()
        presentations.present_increments(
            self.gip, self.wave, [increment.pk], TODAY, 'Стороны',
        )
        increment.refresh_from_db()

        self.assertEqual(increment_status(increment), STATUS_IN_REVIEW)
        self.assertEqual(increment_status_label(increment), 'На согласовании')
        self.assertEqual(increment.status_abc, STATUS_IN_REVIEW)

    def test_annulled_increment_is_annulled(self):
        """Промежуточное состояние «аннулирован» — значение, а не вторая машина."""
        increment = self._ready_increment()
        increment.status = Increment.Status.ANNULLED
        increment.save(allow_status_change=True)
        increment.refresh_from_db()

        self.assertEqual(increment_status(increment), STATUS_ANNULLED)
        self.assertEqual(increment_status_label(increment), 'Аннулирован')

    def test_outcome_moves_increment_to_its_abc_status(self):
        first = self._ready_increment('Комплект 1')
        second = self._ready_increment('Комплект 2')
        third = self._ready_increment('Комплект 3')
        record = presentations.present_increments(
            self.gip, self.wave, [first.pk, second.pk, third.pk], TODAY, 'Стороны',
        )
        cases = (
            (first, PresentationOutcome.Outcome.ACCEPTED, STATUS_A),
            (second, PresentationOutcome.Outcome.ACCEPTED_WITH_REMARKS, STATUS_B),
            (third, PresentationOutcome.Outcome.REJECTED, STATUS_C),
        )
        for increment, outcome, expected in cases:
            increment.refresh_from_db()
            presentations.record_outcome(self.gip, record, increment, outcome)
            increment.refresh_from_db()
            self.assertEqual(increment_status(increment), expected)
            self.assertEqual(increment.status_abc, expected)


class StageAggregationTests(IncrementTestBase):
    """Раздел/том — наихудший статус комплекта (три случая агрегации)."""

    def test_all_a_gives_a(self):
        self.assertEqual(
            increments_status([
                self._increment_with(Increment.Status.ACCEPTED),
                self._increment_with(Increment.Status.ACCEPTED),
            ]),
            STATUS_A,
        )

    def test_b_without_c_gives_b(self):
        self.assertEqual(
            increments_status([
                self._increment_with(Increment.Status.ACCEPTED),
                self._increment_with(Increment.Status.ACCEPTED_WITH_REMARKS),
            ]),
            STATUS_B,
        )

    def test_any_c_gives_c(self):
        self.assertEqual(
            increments_status([
                self._increment_with(Increment.Status.ACCEPTED_WITH_REMARKS),
                self._increment_with(Increment.Status.REJECTED),
            ]),
            STATUS_C,
        )

    def test_annulled_increment_is_excluded(self):
        self.assertEqual(
            increments_status([
                self._increment_with(Increment.Status.ACCEPTED),
                self._increment_with(Increment.Status.ANNULLED),
            ]),
            STATUS_A,
        )

    def test_intermediate_in_review_when_no_final_status(self):
        self.assertEqual(
            increments_status([
                self._increment_with(Increment.Status.PRESENTED),
                self._increment_with(Increment.Status.PRESENTED),
            ]),
            STATUS_IN_REVIEW,
        )

    def test_increment_status_mapping_covers_every_status(self):
        self.assertEqual(
            set(INCREMENT_STATUS_TO_ABC), set(Increment.Status.values),
        )

    def test_aggregate_is_the_same_pure_function_for_every_level(self):
        """Правило одно: документ → комплект → раздел — та же функция."""
        self.assertEqual(
            aggregate_status([STATUS_A, STATUS_B]), STATUS_B,
        )

    def _increment_with(self, status):
        """Комплект с заданным статусом (состав не важен для агрегации)."""
        increment = self._increment(name=f'Комплект {status}')
        increment.status = status
        increment.save(allow_status_change=True)
        return increment


class DocumentStatusWiringTests(IncrementTestBase):
    """Статус документа внутри комплекта считается существующим правилом."""

    def test_document_status_comes_from_issues(self):
        from issues.models import Issue
        from storage.domain.outcomes import approval_outcome

        Issue.objects.create(
            document=self.doc_ar,
            author=self.gip,
            description='Блокирующее замечание',
            status='NEW',
            is_blocking=True,
        )
        self.assertEqual(approval_outcome(self.doc_ar), STATUS_C)
        self.assertEqual(self.doc_ar.state, Document.STATE_WIP_DRAFT)
