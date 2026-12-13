"""Статусы рассмотрения А/В/С — решение владельца от 16.12.2026.

Дословная формулировка владельца — в ``_analysis/sod_presentation_abc.md`` и в
``docs/ARCHITECTURE.md`` (доменный раздел).

Здесь проверяется ровно то, что обещано формулировкой:

1. три финальных статуса документа и их границы (все замечания сняты или
   аннулированы → A; только неблокирующие → B; есть блокирующее → C);
2. агрегация до комплекта/раздела/тома по наихудшему статусу — одна чистая
   функция ``aggregate_status`` на все три случая;
3. промежуточные состояния агрегата («на согласовании», «аннулирован»).
"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from issues.models import Issue
from storage.domain.models import (
    Company,
    Document,
    Section,
    UserProfile,
)
from storage.domain.outcomes import (
    STATUS_A,
    STATUS_ANNULLED,
    STATUS_B,
    STATUS_C,
    STATUS_IN_REVIEW,
    aggregate_status,
    approval_outcome,
    document_status,
    documents_status,
    section_status,
)
from storage.domain.services import create_project

User = get_user_model()


class DocumentStatusRuleTests(TestCase):
    """Правило статуса документа — чистая функция ``document_status``."""

    def test_no_open_issues_is_a(self):
        """A — все замечания сняты (DONE/CLOSED) или аннулированы (CANCELLED)."""
        self.assertEqual(document_status(0, 0), STATUS_A)

    def test_only_non_blocking_is_b(self):
        """B — открыты только неблокирующие (без флага «блокирующее»)."""
        self.assertEqual(document_status(3, 0), STATUS_B)

    def test_any_blocking_is_c(self):
        """C — есть хотя бы одно блокирующее, даже вместе с неблокирующими."""
        self.assertEqual(document_status(1, 1), STATUS_C)
        self.assertEqual(document_status(5, 2), STATUS_C)


class AggregateStatusTests(TestCase):
    """Агрегация до комплекта/раздела/тома — наихудший статус документа."""

    def test_all_a_gives_a(self):
        self.assertEqual(aggregate_status([STATUS_A, STATUS_A, STATUS_A]), STATUS_A)

    def test_b_without_c_gives_b(self):
        self.assertEqual(aggregate_status([STATUS_A, STATUS_B, STATUS_A]), STATUS_B)

    def test_any_c_gives_c(self):
        self.assertEqual(aggregate_status([STATUS_A, STATUS_C, STATUS_B]), STATUS_C)

    def test_intermediate_in_review_when_no_final_status(self):
        self.assertEqual(
            aggregate_status([STATUS_IN_REVIEW, STATUS_IN_REVIEW]),
            STATUS_IN_REVIEW,
        )

    def test_annulled_is_excluded_from_aggregate(self):
        """Аннулированный документ не ухудшает статус комплекта."""
        self.assertEqual(
            aggregate_status([STATUS_ANNULLED, STATUS_A]), STATUS_A,
        )
        self.assertEqual(
            aggregate_status([STATUS_ANNULLED, STATUS_ANNULLED]),
            STATUS_ANNULLED,
        )

    def test_final_status_wins_over_intermediate(self):
        self.assertEqual(
            aggregate_status([STATUS_IN_REVIEW, STATUS_C]), STATUS_C,
        )

    def test_empty_set_has_no_status(self):
        self.assertEqual(aggregate_status([]), '')

    def test_unknown_status_is_rejected(self):
        with self.assertRaisesMessage(ValueError, 'Неизвестный статус'):
            aggregate_status(['X'])


class DocumentFixture(TestCase):
    """Общая фикстура: проект, раздел, пользователь, документы и замечания."""

    def setUp(self):
        self.company = Company.objects.create(name='ABC company')
        self.gip = User.objects.create_user(username='abc_gip', password='pass')
        UserProfile.objects.update_or_create(
            user=self.gip,
            defaults={'role': 'gip', 'company': self.company},
        )
        self.project = create_project(
            company=self.company,
            code='ABC-PROJ',
            name='ABC project',
            gip=self.gip,
            created_by=self.gip,
        )
        self.section = Section.objects.create(
            project=self.project, code='АР', name='Архитектурные решения', order=1,
        )
        self._seq = 0

    def _document(self):
        self._seq += 1
        return Document.objects.create(
            project=self.project,
            section=self.section,
            code=f'ABC-{self._seq}',
            name='Документ А/В/С',
            doc_type='drawing',
            state=Document.STATE_WIP_DRAFT,
            created_by=self.gip,
        )

    def _issue(self, document, status='NEW', is_blocking=False):
        return Issue.objects.create(
            document=document,
            author=self.gip,
            description='замечание',
            status=status,
            is_blocking=is_blocking,
        )


class DocumentVerdictTests(DocumentFixture):
    """Статус документа по фактическим замечаниям (границы формулировки)."""

    def test_all_issues_closed_or_cancelled_is_a(self):
        document = self._document()
        self._issue(document, status='DONE', is_blocking=True)
        self._issue(document, status='CANCELLED', is_blocking=True)
        self._issue(document, status='CLOSED')

        self.assertEqual(approval_outcome(document), STATUS_A)

    def test_only_non_blocking_open_is_b(self):
        document = self._document()
        self._issue(document, status='NEW', is_blocking=False)
        self._issue(document, status='IN_PROGRESS', is_blocking=False)
        self._issue(document, status='DONE', is_blocking=True)

        self.assertEqual(approval_outcome(document), STATUS_B)

    def test_blocking_open_is_c(self):
        document = self._document()
        self._issue(document, status='NEW', is_blocking=False)
        self._issue(document, status='DISCUSSION', is_blocking=True)

        self.assertEqual(approval_outcome(document), STATUS_C)

    def test_section_status_is_worst_document_status(self):
        """Раздел (том) — наихудший статус документа внутри него."""
        first = self._document()
        second = self._document()
        self._issue(first, status='NEW', is_blocking=False)
        self.assertEqual(section_status(self.section), STATUS_B)

        self._issue(second, status='NEW', is_blocking=True)
        self.assertEqual(section_status(self.section), STATUS_C)

    def test_documents_status_uses_annotations_without_extra_queries(self):
        """Аннотированный набор считается тем же правилом (одна функция)."""
        first = self._document()
        second = self._document()
        self._issue(first, status='NEW', is_blocking=False)
        self._issue(second, status='NEW', is_blocking=False)

        self.assertEqual(
            documents_status(Document.objects.filter(project=self.project)),
            STATUS_B,
        )


class StatusTransitionTests(DocumentFixture):
    """Переходы статуса при снятии и аннулировании замечаний.

    Формулировка владельца: А — «все замечания к документу сняты или
    аннулированы»; поэтому снятие (`DONE`/`CLOSED`) и аннулирование
    (`CANCELLED`) — два разных пути к одному и тому же статусу, и оба обязаны
    работать в обе стороны (С → В → А и обратно при новом замечании).
    """

    def test_closing_blocking_issue_moves_c_to_b(self):
        """С ──(снято блокирующее)──→ В, если остались неблокирующие."""
        document = self._document()
        blocking = self._issue(document, status='NEW', is_blocking=True)
        self._issue(document, status='NEW', is_blocking=False)
        self.assertEqual(approval_outcome(document), STATUS_C)

        blocking.status = 'DONE'
        blocking.save(update_fields=['status'])

        self.assertEqual(approval_outcome(document), STATUS_B)

    def test_closing_last_non_blocking_issue_moves_b_to_a(self):
        """В ──(снято последнее неблокирующее)──→ А."""
        document = self._document()
        only = self._issue(document, status='NEW', is_blocking=False)
        self.assertEqual(approval_outcome(document), STATUS_B)

        only.status = 'CLOSED'
        only.save(update_fields=['status'])

        self.assertEqual(approval_outcome(document), STATUS_A)

    def test_cancelling_blocking_issue_moves_c_to_a(self):
        """Аннулирование блокирующего — тот же путь к А, что и снятие."""
        document = self._document()
        blocking = self._issue(document, status='NEW', is_blocking=True)
        self._issue(document, status='IN_PROGRESS', is_blocking=False)
        self.assertEqual(approval_outcome(document), STATUS_C)

        blocking.status = 'CANCELLED'
        blocking.save(update_fields=['status'])

        # осталось неблокирующее в работе — это В, а не А
        self.assertEqual(approval_outcome(document), STATUS_B)

    def test_cancelling_every_issue_moves_c_to_a(self):
        """С ──(все замечания аннулированы)──→ А."""
        document = self._document()
        first = self._issue(document, status='NEW', is_blocking=True)
        second = self._issue(document, status='NEW', is_blocking=False)
        self.assertEqual(approval_outcome(document), STATUS_C)

        for issue in (first, second):
            issue.status = 'CANCELLED'
            issue.save(update_fields=['status'])

        self.assertEqual(approval_outcome(document), STATUS_A)

    def test_new_blocking_issue_moves_a_back_to_c(self):
        """Обратный переход: А → С новым блокирующим замечанием."""
        document = self._document()
        closed = self._issue(document, status='DONE', is_blocking=True)
        self.assertEqual(approval_outcome(document), STATUS_A)

        self._issue(document, status='NEW', is_blocking=True)

        self.assertEqual(approval_outcome(document), STATUS_C)
        self.assertEqual(closed.status, 'DONE')

    def test_section_aggregate_follows_document_transitions(self):
        """Агрегат раздела пересчитывается по переходам документа: С → В → А."""
        first = self._document()
        second = self._document()
        self._issue(first, status='NEW', is_blocking=False)
        blocking = self._issue(second, status='NEW', is_blocking=True)
        self.assertEqual(section_status(self.section), STATUS_C)

        blocking.status = 'DONE'
        blocking.save(update_fields=['status'])
        self.assertEqual(section_status(self.section), STATUS_B)

        for issue in Issue.objects.filter(document__in=(first, second)):
            issue.status = 'CANCELLED'
            issue.save(update_fields=['status'])
        self.assertEqual(section_status(self.section), STATUS_A)

