"""Возврат замечаний предъявления в состав работ следующего цикла (R8-часть 2).

Источник: ``docs/MASTER_SPEC_4.0.md`` §Ф2.1 — «R8-часть 2 — возврат замечаний
предъявления в состав работ следующего цикла (журнал возврата)»;
``docs/ТЗ_4.0.md`` R8 — «Модель Issue не меняется».

Группы:

* ``RemarkReturnServiceTests`` — основание возврата (``rejected`` /
  ``accepted_with_remarks``, ``accepted`` — отказ), отбор замечаний, права;
* ``RemarkReturnCycleTests`` — «следующий цикл»: предложение по номеру,
  явный выбор, отказы (тот же цикл, назад, чужой проект, цикла нет);
* ``RemarkReturnIdempotencyTests`` — повтор не дублирует, связь
  «протокол → замечание → следующий цикл» корректна;
* ``RemarkReturnAppendOnlyTests`` — обход записи: ``save()``, ``objects.create``,
  ``QuerySet.update/delete``, ``bulk_create`` и сырой SQL;
* ``RemarkReturnApiTests`` — JSON-API журнала и возврата;
* ``RemarkReturnViewTests`` — страница журнала и форма возврата.
"""

from datetime import date

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.urls import reverse

from issues.models import Issue

from storage.domain.models import ProjectMembership

from waves.domain import increments as increment_services
from waves.domain import presentations, presentation_returns
from waves.domain.models import Increment, Wave
from waves.domain.presentation_models import (
    RECORD_DELETE_SETTING,
    PresentationOutcome,
    PresentationRecord,
    service_write_permission,
)
from waves.domain.presentation_return_models import (
    RETURN_IMMUTABLE_ERROR,
    RETURN_WRITE_ERROR,
    PresentationRemarkReturn,
    RemarkReturnWriteError,
    write_remark_return,
)
from waves.domain.services import create_wave
from waves.tests.increment_base import TODAY, IncrementTestBase

SECOND_WAVE_START = date(2026, 12, 22)
SECOND_WAVE_END = date(2026, 12, 28)


class RemarkReturnTestBase(IncrementTestBase):
    """Окружение предъявления, протокол, замечания и следующий цикл."""

    def setUp(self):
        super().setUp()
        self.next_wave = create_wave(
            self.gip, self.project,
            'Отработать замечания предъявления', SECOND_WAVE_START,
            SECOND_WAVE_END,
        )

    # --- фикстуры ----------------------------------------------------

    def _prepare(self, outcome=PresentationOutcome.Outcome.REJECTED):
        """Готовый комплект → протокол → исход → два замечания протокола."""
        increment = self._increment(name='Комплект к предъявлению')
        self._close_required(increment)
        increment = Increment.objects.get(pk=increment.pk)
        increment_services.mark_ready(self.gip, increment)
        record = presentations.present_increments(
            self.gip, self.wave, [increment.pk], TODAY, 'ГИП Петров; заказчик',
        )
        if outcome is not None:
            increment.refresh_from_db()
            presentations.record_outcome(
                self.gip, record, increment, outcome, 'Замечания аттестации',
            )
        issues = [
            self._protocol_issue(record, 'Штамп не по ГОСТ', self.doc_ar),
            self._protocol_issue(record, 'Нет подписи ГИПа', self.doc_kr),
        ]
        return record, increment, issues

    def _protocol_issue(self, record, text, document):
        issue = Issue.objects.create(
            document=document, author=self.gip, description=text,
        )
        return presentations.assign_issue_to_presentation(
            self.gip, issue, record,
        )

    def _reply(
        self, record, target_wave=None, issue_ids=None, comment='',
        all_issues=False,
    ):
        return presentation_returns.return_remarks(
            self.gip, record, target_wave=target_wave, issue_ids=issue_ids,
            comment=comment, all_issues=all_issues,
        )


class RemarkReturnServiceTests(RemarkReturnTestBase):
    """Основание возврата и отбор замечаний (спека §2.2, ТЗ R8)."""

    def test_rejected_returns_all_protocol_issues(self):
        record, _, issues = self._prepare(
            PresentationOutcome.Outcome.REJECTED,
        )

        rows = self._reply(record, all_issues=True)

        self.assertEqual(len(rows), 2)
        self.assertEqual(
            {row.issue_id for row in rows}, {issue.pk for issue in issues},
        )
        for row in rows:
            self.assertEqual(
                row.basis, PresentationOutcome.Outcome.REJECTED,
            )
            self.assertEqual(row.record_id, record.pk)
            self.assertEqual(row.target_wave_id, self.next_wave.pk)
            self.assertEqual(row.returned_by_id, self.gip.pk)

    def test_accepted_with_remarks_returns(self):
        record, _, _ = self._prepare(
            PresentationOutcome.Outcome.ACCEPTED_WITH_REMARKS,
        )

        rows = self._reply(record, all_issues=True)

        self.assertEqual(len(rows), 2)
        self.assertEqual(
            rows[0].basis,
            PresentationOutcome.Outcome.ACCEPTED_WITH_REMARKS,
        )

    def test_accepted_gives_no_return(self):
        record, _, _ = self._prepare(PresentationOutcome.Outcome.ACCEPTED)

        with self.assertRaisesMessage(
            ValueError, presentation_returns.NO_GROUNDS_ERROR,
        ):
            self._reply(record, all_issues=True)
        self.assertFalse(PresentationRemarkReturn.objects.exists())

    def test_protocol_without_outcomes_gives_no_return(self):
        record, _, _ = self._prepare(outcome=None)

        with self.assertRaisesMessage(
            ValueError, presentation_returns.NO_GROUNDS_ERROR,
        ):
            self._reply(record, all_issues=True)

    def test_protocol_without_issues_gives_no_return(self):
        increment = self._increment(name='Без замечаний')
        self._close_required(increment)
        increment = Increment.objects.get(pk=increment.pk)
        increment_services.mark_ready(self.gip, increment)
        record = presentations.present_increments(
            self.gip, self.wave, [increment.pk], TODAY, 'Стороны',
        )
        increment.refresh_from_db()
        presentations.record_outcome(
            self.gip, record, increment, PresentationOutcome.Outcome.REJECTED,
        )

        with self.assertRaisesMessage(
            ValueError, presentation_returns.NO_ISSUES_ERROR,
        ):
            self._reply(record, all_issues=True)

    def test_mixed_protocol_basis_is_rejected(self):
        first = self._increment(name='Комплект А')
        second = self._increment(name='Комплект Б')
        for increment in (first, second):
            self._close_required(increment)

        reloaded = [
            Increment.objects.get(pk=increment.pk)
            for increment in (first, second)
        ]
        for increment in reloaded:
            increment_services.mark_ready(self.gip, increment)
        record = presentations.present_increments(
            self.gip, self.wave, [item.pk for item in reloaded], TODAY,
            'Стороны',
        )
        outcomes = dict(zip(
            [item.pk for item in reloaded],
            (
                PresentationOutcome.Outcome.ACCEPTED_WITH_REMARKS,
                PresentationOutcome.Outcome.REJECTED,
            ),
        ))
        presentations.apply_outcomes(
            self.gip, record,
            [{'increment_id': pk, 'outcome': value}
             for pk, value in outcomes.items()],
        )
        self._protocol_issue(record, 'Штамп не по ГОСТ', self.doc_ar)

        rows = self._reply(record, all_issues=True)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].basis, PresentationOutcome.Outcome.REJECTED)

    def test_no_selection_is_refused_by_writer(self):
        """Аудит I-1: отсутствие выбора — отказ, а не «все замечания»."""
        record, _, _ = self._prepare()

        with self.assertRaisesMessage(
            ValueError, presentation_returns.NO_SELECTION_ERROR,
        ):
            self._reply(record)
        self.assertFalse(PresentationRemarkReturn.objects.exists())

    def test_empty_selection_is_refused(self):
        """Пустой список — тот же отказ, что и отсутствие выбора."""
        record, _, _ = self._prepare()

        with self.assertRaisesMessage(
            ValueError, presentation_returns.NO_SELECTION_ERROR,
        ):
            self._reply(record, issue_ids=[])
        self.assertFalse(PresentationRemarkReturn.objects.exists())

    def test_all_issues_flag_returns_everything(self):
        """Массовый возврат — только осознанным флагом ``all_issues``."""
        record, _, issues = self._prepare()

        rows = self._reply(record, all_issues=True)

        self.assertEqual(
            {row.issue_id for row in rows}, {issue.pk for issue in issues},
        )

    def test_selected_issues_only(self):
        record, _, issues = self._prepare()

        rows = self._reply(record, issue_ids=[issues[1].pk])

        self.assertEqual([row.issue_id for row in rows], [issues[1].pk])

    def test_issue_of_another_protocol_is_refused(self):
        record, _, _ = self._prepare()
        other_issue = Issue.objects.create(
            document=self.doc_ar, author=self.gip, description='Чужое замечание',
        )

        with self.assertRaisesMessage(
            ValueError, presentation_returns.UNKNOWN_ISSUE_ERROR,
        ):
            self._reply(record, issue_ids=[other_issue.pk])

    def test_comment_is_saved_and_trimmed(self):
        record, _, _ = self._prepare()

        rows = self._reply(
            record, comment='  Вернуть в работу  ', all_issues=True,
        )

        self.assertEqual(rows[0].comment, 'Вернуть в работу')

    def test_long_comment_is_refused(self):
        record, _, _ = self._prepare()

        with self.assertRaises(ValueError):
            self._reply(record, comment='я' * 256, all_issues=True)

    def test_developer_has_no_right_to_return(self):
        record, _, _ = self._prepare()

        with self.assertRaises(PermissionDenied):
            presentation_returns.return_remarks(self.dev, record)
        self.assertFalse(PresentationRemarkReturn.objects.exists())

    def test_other_company_gip_has_no_right_to_return(self):
        record, _, _ = self._prepare()

        with self.assertRaises(PermissionDenied):
            presentation_returns.return_remarks(self.outsider, record)

    def test_admin_can_return(self):
        record, _, _ = self._prepare()

        rows = presentation_returns.return_remarks(self.admin, record, all_issues=True)

        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].returned_by_id, self.admin.pk)

    def test_issue_model_not_changed(self):
        """ТЗ R8: модель ``Issue`` не меняется — пометка только из журнала."""
        record, _, issues = self._prepare()
        self.assertFalse(
            hasattr(issues[0], 'presentation_return')
            or hasattr(issues[0], 'returned_to_wave')
        )

        self._reply(record, issue_ids=[issues[0].pk])

        self.assertEqual(
            presentation_returns.returned_issue_ids(record), {issues[0].pk},
        )


class RemarkReturnCycleTests(RemarkReturnTestBase):
    """«Следующий цикл»: единственный существующий порядок — номер цикла."""

    def test_next_cycle_is_minimal_greater_number(self):
        record, _, _ = self._prepare()

        self.assertEqual(
            presentation_returns.next_cycle(self.wave).pk, self.next_wave.pk,
        )

        rows = self._reply(record, all_issues=True)

        self.assertEqual(rows[0].target_wave_id, self.next_wave.pk)

    def test_next_cycle_is_none_for_last_wave(self):
        self.assertIsNone(presentation_returns.next_cycle(self.next_wave))

    def test_explicit_later_wave_is_accepted(self):
        third = create_wave(
            self.gip, self.project, 'Третий цикл', date(2026, 12, 29),
            date(2027, 1, 10),
        )
        record, _, _ = self._prepare()

        rows = self._reply(record, target_wave=third, all_issues=True)

        self.assertEqual({row.target_wave_id for row in rows}, {third.pk})

    def test_no_next_cycle_refused(self):
        """Последний цикл проекта: предложить нечего — отказ, не выдумка."""
        Wave.objects.filter(pk=self.wave.pk).update(number=99)
        self.wave.refresh_from_db()
        record, _, _ = self._prepare()

        with self.assertRaisesMessage(
            ValueError, presentation_returns.NO_NEXT_CYCLE_ERROR,
        ):
            self._reply(record, all_issues=True)

    def test_same_cycle_refused(self):
        record, _, _ = self._prepare()

        with self.assertRaisesMessage(
            ValueError, presentation_returns.SELF_CYCLE_ERROR,
        ):
            self._reply(record, target_wave=self.wave, all_issues=True)

    def test_backward_cycle_refused(self):
        """Возврат «назад» — не возврат в следующий цикл.

        Номер цикла выдаётся как ``max + 1``, поэтому цикл с меньшим номером
        воспроизводится переименованием: правило проверяется по номеру, а не
        по порядку создания.
        """
        record, _, _ = self._prepare()
        backward = create_wave(
            self.gip, self.project, 'Цикл с меньшим номером',
            date(2026, 12, 29), date(2027, 1, 10),
        )
        Wave.objects.filter(pk=self.wave.pk).update(number=50)

        with self.assertRaisesMessage(
            ValueError, presentation_returns.BACKWARD_CYCLE_ERROR,
        ):
            self._reply(record, target_wave=backward, all_issues=True)

    def test_closed_cycle_is_not_suggested(self):
        """Аудит I-2: закрытый цикл не предлагается."""
        Wave.objects.filter(pk=self.next_wave.pk).update(
            status=Wave.Status.CLOSED,
        )
        record, _, _ = self._prepare()

        self.assertIsNone(presentation_returns.next_cycle(self.wave))
        with self.assertRaisesMessage(
            ValueError, presentation_returns.NO_NEXT_CYCLE_ERROR,
        ):
            self._reply(record, all_issues=True)

    def test_closed_target_cycle_refused(self):
        """Аудит I-2: возврат в закрытый цикл не оформляется."""
        record, _, _ = self._prepare()
        Wave.objects.filter(pk=self.next_wave.pk).update(
            status=Wave.Status.CLOSED,
        )
        self.next_wave.refresh_from_db()

        with self.assertRaisesMessage(
            ValueError, presentation_returns.CLOSED_CYCLE_ERROR,
        ):
            self._reply(
                record, target_wave=self.next_wave, all_issues=True,
            )
        self.assertFalse(PresentationRemarkReturn.objects.exists())

    def test_open_cycle_after_closed_is_suggested(self):
        """Закрытый ближайший пропускается: предлагается следующий открытый."""
        third = create_wave(
            self.gip, self.project, 'Третий цикл', date(2026, 12, 29),
            date(2027, 1, 10),
        )
        Wave.objects.filter(pk=self.next_wave.pk).update(
            status=Wave.Status.CLOSED,
        )

        self.assertEqual(
            presentation_returns.next_cycle(self.wave).pk, third.pk,
        )

    def test_foreign_project_wave_refused(self):
        record, _, _ = self._prepare()
        other_project = type(self.project).objects.create(
            company=self.company, code='INC-2', name='Второй проект',
            status='active', created_by=self.gip,
        )
        ProjectMembership.objects.update_or_create(
            project=other_project, user=self.gip,
            defaults={'role_in_project': 'gip'},
        )
        foreign = create_wave(
            self.gip, other_project, 'Цикл другого проекта',
            SECOND_WAVE_START, SECOND_WAVE_END,
        )

        with self.assertRaisesMessage(
            ValueError, presentation_returns.FOREIGN_CYCLE_ERROR,
        ):
            self._reply(record, target_wave=foreign, all_issues=True)


class RemarkReturnIdempotencyTests(RemarkReturnTestBase):
    """Повтор не дублирует; связи «протокол → замечание → цикл» корректны."""

    def test_repeat_does_not_duplicate(self):
        record, _, issues = self._prepare()

        first = self._reply(record, all_issues=True)
        second = self._reply(record, all_issues=True)

        self.assertEqual(len(first), 2)
        self.assertEqual(len(second), 2)
        self.assertEqual(
            {row.pk for row in first}, {row.pk for row in second},
        )
        self.assertEqual(PresentationRemarkReturn.objects.count(), 2)

    def test_new_target_cycle_adds_new_rows(self):
        record, _, _ = self._prepare()
        third = create_wave(
            self.gip, self.project, 'Третий цикл', date(2026, 12, 29),
            date(2027, 1, 10),
        )

        self._reply(record, all_issues=True)
        self._reply(record, target_wave=third, all_issues=True)

        self.assertEqual(PresentationRemarkReturn.objects.count(), 4)

    def test_links_protocol_issue_next_cycle(self):
        record, increment, issues = self._prepare()

        rows = self._reply(record, all_issues=True)

        row = rows[0]
        self.assertEqual(row.record.pk, record.pk)
        self.assertEqual(row.record.wave_id, self.wave.pk)
        self.assertEqual(row.issue.presentation_id, record.pk)
        self.assertEqual(row.target_wave.pk, self.next_wave.pk)
        self.assertEqual(
            row.target_wave.number, self.wave.number + 1,
        )
        self.assertEqual(increment.presentation_record_id, record.pk)
        # Журнал читается по проекту и по протоколу одним и тем же набором.
        self.assertEqual(
            {item.pk for item in presentation_returns.remark_returns(
                self.project,
            )},
            {item.pk for item in presentation_returns.returns_for_record(
                record,
            )},
        )
        self.assertEqual(
            presentation_returns.return_basis(record),
            PresentationOutcome.Outcome.REJECTED,
        )


class RemarkReturnAppendOnlyTests(RemarkReturnTestBase):
    """Журнал append-only: обход записи закрыт на модели, QuerySet и в БД."""

    def setUp(self):
        super().setUp()
        self.record, _, self.issues = self._prepare()
        self.row = self._reply(self.record, all_issues=True)[0]

    def test_direct_save_is_refused(self):
        with self.assertRaisesMessage(
            RemarkReturnWriteError, RETURN_WRITE_ERROR,
        ):
            PresentationRemarkReturn(
                record=self.record,
                issue=self.issues[1],
                target_wave=self.next_wave,
                basis=PresentationOutcome.Outcome.REJECTED,
                returned_by=self.gip,
            ).save()

    def test_objects_create_is_refused(self):
        with self.assertRaisesMessage(
            RemarkReturnWriteError, RETURN_WRITE_ERROR,
        ):
            PresentationRemarkReturn.objects.create(
                record=self.record,
                issue=self.issues[1],
                target_wave=self.next_wave,
                basis=PresentationOutcome.Outcome.REJECTED,
                returned_by=self.gip,
            )

    def test_bulk_create_is_refused(self):
        with self.assertRaisesMessage(
            RemarkReturnWriteError, RETURN_WRITE_ERROR,
        ):
            PresentationRemarkReturn.objects.bulk_create([
                PresentationRemarkReturn(
                    record=self.record,
                    issue=self.issues[1],
                    target_wave=self.next_wave,
                    basis=PresentationOutcome.Outcome.REJECTED,
                    returned_by=self.gip,
                ),
            ])

    def test_queryset_update_is_refused(self):
        with self.assertRaisesMessage(
            RemarkReturnWriteError, RETURN_IMMUTABLE_ERROR,
        ):
            PresentationRemarkReturn.objects.filter(pk=self.row.pk).update(
                basis=PresentationOutcome.Outcome.ACCEPTED,
            )
        self.row.refresh_from_db()
        self.assertEqual(self.row.basis, PresentationOutcome.Outcome.REJECTED)

    def test_queryset_delete_is_refused(self):
        with self.assertRaisesMessage(
            RemarkReturnWriteError, RETURN_IMMUTABLE_ERROR,
        ):
            PresentationRemarkReturn.objects.all().delete()
        self.assertTrue(
            PresentationRemarkReturn.objects.filter(pk=self.row.pk).exists(),
        )

    def test_model_delete_is_refused(self):
        with self.assertRaisesMessage(
            RemarkReturnWriteError, RETURN_IMMUTABLE_ERROR,
        ):
            self.row.delete()

    def test_resave_existing_row_is_refused(self):
        self.row.comment = 'подмена'

        with self.assertRaisesMessage(
            RemarkReturnWriteError, RETURN_IMMUTABLE_ERROR,
        ):
            self.row.save(allow_service_write=True)

    def test_raw_insert_without_service_is_refused_by_database(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        'INSERT INTO waves_presentation_remark_return '
                        '(record_id, issue_id, target_wave_id, basis, comment, '
                        'returned_by_id, created_at) '
                        "VALUES (%s, %s, %s, 'rejected', '', %s, now())",
                        [
                            self.record.pk, self.issues[1].pk,
                            self.next_wave.pk, self.gip.pk,
                        ],
                    )
        self.assertEqual(PresentationRemarkReturn.objects.count(), 2)

    def test_raw_update_is_refused_by_database(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        'UPDATE waves_presentation_remark_return '
                        "SET comment = 'подмена' WHERE id = %s",
                        [self.row.pk],
                    )
        self.row.refresh_from_db()
        self.assertEqual(self.row.comment, '')

    def test_raw_delete_is_refused_by_database(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        'DELETE FROM waves_presentation_remark_return '
                        'WHERE id = %s',
                        [self.row.pk],
                    )
        self.assertTrue(
            PresentationRemarkReturn.objects.filter(pk=self.row.pk).exists(),
        )

    def test_protocol_delete_cascades_journal(self):
        """Каскад от протокола остаётся рабочим (демо-команда ``--reset``)."""
        record = PresentationRecord.objects.get(pk=self.record.pk)

        record.delete()

        self.assertFalse(PresentationRemarkReturn.objects.exists())

    def test_foreign_journal_row_survives_delete_permission(self):
        """Аудит I-3: разрешение на удаление не открывает чужие строки."""
        other_record, _, _ = self._prepare()
        other_row = self._reply(other_record, all_issues=True)[0]
        self.assertNotEqual(other_row.record_id, self.record.pk)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                with service_write_permission(RECORD_DELETE_SETTING):
                    PresentationRemarkReturn._base_manager.filter(
                        pk=other_row.pk,
                    ).delete()

        self.assertTrue(
            PresentationRemarkReturn.objects.filter(
                pk=other_row.pk,
            ).exists(),
        )

    def test_accepted_basis_is_refused_by_writer(self):
        """Аудит I-4: ``accepted`` отбивает сам писатель, не вызывающий."""
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            write_remark_return(
                self.record, self.issues[1], self.next_wave, 'accepted',
                self.gip,
            )
        self.assertEqual(PresentationRemarkReturn.objects.count(), 2)

    def test_basis_outside_outcome_set_is_refused(self):
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            write_remark_return(
                self.record, self.issues[1], self.next_wave, 'unknown',
                self.gip,
            )


class RemarkReturnApiTests(RemarkReturnTestBase):
    """JSON-API: журнал проекта и действие возврата."""

    def setUp(self):
        super().setUp()
        self.record, _, self.issues = self._prepare()

    def _api_url(self):
        return reverse('waves:remark_returns_api', args=[self.project.pk])

    def _return_url(self, record=None):
        return reverse(
            'waves:presentation_return',
            args=[self.project.pk, (record or self.record).pk],
        )

    def test_journal_api_lists_after_return(self):
        self.client.force_login(self.gip)
        empty = self.client.get(self._api_url()).json()
        self.assertEqual(empty['returns'], [])
        self.assertTrue(empty['can_manage'])
        self.assertEqual(empty['records'][0]['record_id'], self.record.pk)
        self.assertEqual(
            empty['records'][0]['suggested_target_wave_id'], self.next_wave.pk,
        )

        response = self.client.post(
            self._return_url(),
            data={'all_issues': True},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        payload = self.client.get(self._api_url()).json()
        self.assertEqual(len(payload['returns']), 2)
        row = payload['returns'][0]
        self.assertEqual(row['record_id'], self.record.pk)
        self.assertEqual(row['target_wave_number'], self.next_wave.number)
        self.assertEqual(row['basis'], PresentationOutcome.Outcome.REJECTED)
        returned_ids = {
            issue['id'] for issue in payload['records'][0]['issues']
            if issue['is_returned']
        }
        self.assertEqual(returned_ids, {issue.pk for issue in self.issues})

    def test_post_with_selected_issues_and_comment(self):
        self.client.force_login(self.gip)

        response = self.client.post(
            self._return_url(),
            data={
                'issue_ids': [self.issues[0].pk],
                'target_wave_id': self.next_wave.pk,
                'comment': 'В работу',
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()['returns']), 1)
        self.assertEqual(
            response.json()['returns'][0]['comment'], 'В работу',
        )

    def test_post_without_issue_selection_is_400(self):
        """Аудит I-1: POST без выбора замечаний — 400, а не возврат всех."""
        self.client.force_login(self.gip)

        response = self.client.post(
            self._return_url(), data={}, content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()['error'],
            presentation_returns.NO_SELECTION_ERROR,
        )
        self.assertFalse(PresentationRemarkReturn.objects.exists())

    def test_post_empty_issue_list_is_400(self):
        self.client.force_login(self.gip)

        response = self.client.post(
            self._return_url(), data={'issue_ids': []},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(PresentationRemarkReturn.objects.exists())

    def test_post_bad_all_issues_type_is_400(self):
        self.client.force_login(self.gip)

        response = self.client.post(
            self._return_url(), data={'all_issues': 'да'},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('all_issues', response.json()['error'])

    def test_post_bad_issue_ids_type_is_400(self):
        self.client.force_login(self.gip)

        response = self.client.post(
            self._return_url(), data={'issue_ids': 'нет'},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('issue_ids', response.json()['error'])

    def test_post_without_grounds_is_400(self):
        accepted_record, _, _ = self._prepare(
            PresentationOutcome.Outcome.ACCEPTED,
        )
        self.client.force_login(self.gip)

        response = self.client.post(
            self._return_url(accepted_record), data={'all_issues': True},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()['error'], presentation_returns.NO_GROUNDS_ERROR,
        )

    def test_post_without_rights_is_403(self):
        self.client.force_login(self.dev)

        response = self.client.post(
            self._return_url(), data={'all_issues': True},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(PresentationRemarkReturn.objects.exists())

    def test_post_invalid_json_is_400(self):
        self.client.force_login(self.gip)

        response = self.client.post(
            self._return_url(), data='{', content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)

    def test_anonymous_is_redirected(self):
        response = self.client.get(self._api_url())

        self.assertEqual(response.status_code, 302)


class RemarkReturnViewTests(RemarkReturnTestBase):
    """Страница журнала и форма возврата."""

    def setUp(self):
        super().setUp()
        self.record, _, self.issues = self._prepare()

    def _url(self):
        return reverse('waves:remark_returns', args=[self.project.pk])

    def test_page_shows_offer_and_empty_journal(self):
        self.client.force_login(self.gip)

        response = self.client.get(self._url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'К возврату')
        self.assertContains(response, f'Протокол №{self.record.number}')
        self.assertContains(response, 'Записей пока нет')

    def test_form_post_writes_journal(self):
        self.client.force_login(self.gip)

        response = self.client.post(
            self._url(),
            data={
                'record_id': self.record.pk,
                'issue_ids': [issue.pk for issue in self.issues],
                'target_wave_id': '',
                'comment': 'В следующий цикл',
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(PresentationRemarkReturn.objects.count(), 2)
        self.assertEqual(
            {row.target_wave_id for row in
             PresentationRemarkReturn.objects.all()},
            {self.next_wave.pk},
        )

    def test_form_post_without_rights_is_denied(self):
        self.client.force_login(self.dev)

        response = self.client.post(
            self._url(),
            data={'record_id': self.record.pk, 'issue_ids': [self.issues[0].pk]},
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(PresentationRemarkReturn.objects.exists())

    def test_form_post_without_selection_returns_error(self):
        """Аудит I-1: форма без единой галочки ничего не возвращает."""
        self.client.force_login(self.gip)

        response = self.client.post(
            self._url(), data={'record_id': self.record.pk}, follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(PresentationRemarkReturn.objects.exists())
        self.assertContains(response, 'Выберите хотя бы одно замечание')

    def test_page_does_not_offer_closed_cycle(self):
        """Аудит I-2: закрытый цикл не попадает в список целей и не предвыбран."""
        Wave.objects.filter(pk=self.next_wave.pk).update(
            status=Wave.Status.CLOSED,
        )
        self.client.force_login(self.gip)

        response = self.client.get(self._url())

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(
            response,
            f'Цикл №{self.next_wave.number} (Завершён)',
        )
        self.assertContains(response, 'следующего цикла нет')

    def test_wave_detail_links_to_journal(self):
        """Аудит I-5: у страницы журнала есть входная ссылка в UI."""
        self.client.force_login(self.gip)

        response = self.client.get(
            reverse('waves:wave_detail', args=[self.wave.pk]),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            reverse('waves:remark_returns', args=[self.project.pk]),
        )

    def test_page_marks_returned_issue(self):
        self._reply(self.record, issue_ids=[self.issues[0].pk])
        self.client.force_login(self.gip)

        response = self.client.get(self._url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'возвращено')
        self.assertContains(response, f'Протокол №{self.record.number}')
