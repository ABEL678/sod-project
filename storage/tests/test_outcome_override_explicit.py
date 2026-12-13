"""Переопределение итога — отдельный явный случай (решение владельца 21.12.2026).

Дословно: «переопределение оставить, но считать его отдельным явным случаем
с обязательным обоснованием и пометкой в карточке».

Проверяется: без обоснования переопределения нет (сервис, API, форма,
инвариант БД); с обоснованием — применяется и видно в карточке и реестре;
новое блокирующее замечание сбрасывает переопределение; повторное
переопределение не теряет прежнюю историю.
"""

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse

from issues.models import Issue
from issues.services import (
    APPROVAL_BLOCKED_MESSAGE,
    approval_outcome,
    set_issue_blocking,
)
from storage.domain.models import (
    ChangeSetEntry,
    Company,
    Document,
    Folder,
    ProjectMembership,
    Section,
    UserProfile,
)
from storage.domain.outcomes import (
    OVERRIDE_JUSTIFICATION_REQUIRED,
    outcome_override_info,
)
from storage.domain.services import (
    apply_outcome_override,
    create_issue,
    create_project,
    transition_document_zone,
    update_internal_status,
    update_issue_status,
    upload_document,
)

User = get_user_model()


@override_settings(AI_CHECKS_ENABLED=False)
class OutcomeOverrideExplicitTests(TestCase):
    """Обязательное обоснование и пометка переопределения итога."""

    def setUp(self):
        self.company = Company.objects.create(name='Компания переопределения')
        self.admin = User.objects.create_user('ovr-admin', password='pass')
        UserProfile.objects.update_or_create(
            user=self.admin,
            defaults={'role': 'admin', 'company': self.company},
        )
        self.gip = User.objects.create_user(
            'ovr-gip', password='pass',
            first_name='Иван', last_name='ГИПов',
        )
        UserProfile.objects.update_or_create(
            user=self.gip,
            defaults={'role': 'gip', 'company': self.company},
        )
        self.author = User.objects.create_user('ovr-author', password='pass')
        self.author_profile = UserProfile.objects.update_or_create(
            user=self.author,
            defaults={'role': 'developer', 'company': self.company},
        )[0]

        self.project = create_project(
            company=self.company,
            code='OVR-01',
            name='Проект переопределения',
            customer_id=None,
            gip=self.gip,
            created_by=self.admin,
        )
        self.section = Section.objects.create(
            project=self.project,
            code='АР',
            name='Архитектурные решения',
            order=1,
        )
        self.author_profile.allowed_sections.add(self.section)
        ProjectMembership.objects.create(
            project=self.project,
            user=self.author,
            role_in_project='developer',
        )

    # --- вспомогательное ------------------------------------------------

    def _ready_document(self, code='АР-ОВР'):
        document = upload_document(
            user=self.gip,
            project=self.project,
            section=self.section,
            code=code,
            name='План',
            doc_type='drawing',
            file=SimpleUploadedFile(f'{code}.pdf', b'%PDF-1.4 test'),
            reason_text='Новая редакция',
        ).document
        update_internal_status(self.gip, document, 'send_to_review')
        update_internal_status(self.gip, document, 'approve_internal')
        document.refresh_from_db()
        return document

    def _blocking_issue(self, document, description='Блокирующее замечание'):
        return create_issue(
            user=self.gip,
            document=document,
            description=description,
            is_blocking=True,
        )

    def _override_entries(self, document):
        return ChangeSetEntry.objects.filter(
            version__document=document,
            entry_type='result_override',
        ).order_by('created_at', 'pk')

    # --- 1. без обоснования переопределения нет -------------------------

    def test_service_refuses_override_without_justification(self):
        document = self._ready_document()
        self._blocking_issue(document)
        for empty in ('', '   ', '\t\n  '):
            with self.assertRaisesMessage(
                ValueError, 'Обоснование переопределения обязательно',
            ):
                apply_outcome_override(self.gip, document, empty)
        document.refresh_from_db()
        self.assertFalse(document.outcome_override)
        self.assertEqual(approval_outcome(document), 'C')
        self.assertEqual(self._override_entries(document).count(), 0)

    def test_api_refuses_override_without_justification(self):
        document = self._ready_document()
        self._blocking_issue(document)
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('storage:document_workflow', args=[document.pk]),
            {'action': 'submit_review', 'override_justification': '   '},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['error'], OVERRIDE_JUSTIFICATION_REQUIRED)
        document.refresh_from_db()
        self.assertFalse(document.outcome_override)

    def test_api_without_justification_field_does_not_override(self):
        """Поле не передано вовсе — переопределение не применяется молча."""
        document = self._ready_document()
        self._blocking_issue(document)
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('storage:document_workflow', args=[document.pk]),
            {'action': 'submit_review'},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['error'], APPROVAL_BLOCKED_MESSAGE)
        document.refresh_from_db()
        self.assertFalse(document.outcome_override)

    def test_model_invariant_blocks_override_state_without_reason(self):
        document = self._ready_document()
        self._blocking_issue(document)
        document.outcome_override = True
        document.outcome_override_by = self.gip
        document.outcome_override_at = None
        document.outcome_override_text = ''
        with self.assertRaises(ValidationError):
            document.clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            document.save(update_fields=[
                'outcome_override',
                'outcome_override_by',
                'outcome_override_at',
                'outcome_override_text',
            ])

    def test_form_declares_justification_as_required(self):
        document = self._ready_document()
        self._blocking_issue(document)
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('storage:document_detail', args=[document.pk]),
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('data-outcome-override-form', content)
        self.assertIn('data-override-justification', content)
        self.assertIn('data-justification-required=', content)
        self.assertIn('required', content)

    # --- 2. с обоснованием: применяется и видно в карточке и реестре ----

    def test_override_with_justification_applies_and_is_visible(self):
        document = self._ready_document()
        self._blocking_issue(document)
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('storage:document_workflow', args=[document.pk]),
            {
                'action': 'submit_review',
                'override_justification': 'Согласовано ГИПом: блокирующее '
                                          'снято устно, выпуск по графику',
            },
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['status'], 'ok')
        self.assertEqual(payload['outcome_override']['from_status'], 'C')
        self.assertEqual(payload['outcome_override']['to_status'], 'B')
        document.refresh_from_db()
        self.assertTrue(document.outcome_override)
        self.assertEqual(document.outcome_override_by, self.gip)
        self.assertIsNotNone(document.outcome_override_at)
        self.assertEqual(approval_outcome(document), 'B')

        card = self.client.get(
            reverse('storage:document_detail', args=[document.pk]),
        ).content.decode()
        self.assertIn('data-role="outcome-override-banner"', card)
        self.assertIn('Итог переопределён ГИПом: C → B', card)
        self.assertIn('Иван ГИПов', card)
        self.assertIn('снято устно, выпуск по графику', card)

        registry = self.client.get(
            reverse('storage:project_detail', args=[self.project.pk]),
        ).content.decode()
        self.assertIn('data-role="outcome-override-mark"', registry)
        self.assertIn('снято устно, выпуск по графику', registry)

    def test_override_info_helper_fields(self):
        document = self._ready_document()
        self._blocking_issue(document)
        self.assertIsNone(outcome_override_info(document))
        apply_outcome_override(self.gip, document, 'Причина C → B')
        document.refresh_from_db()
        info = outcome_override_info(document)
        self.assertEqual(info['from_status'], 'C')
        self.assertEqual(info['to_status'], 'B')
        self.assertEqual(info['by_label'], 'Иван ГИПов')
        self.assertEqual(info['justification'], 'Причина C → B')
        self.assertIsNotNone(info['at'])

    # --- 3. история и сброс --------------------------------------------

    def test_new_blocking_issue_resets_override_mark(self):
        document = self._ready_document()
        self._blocking_issue(document)
        apply_outcome_override(self.gip, document, 'Первичное переопределение')
        document.refresh_from_db()
        self.assertTrue(document.outcome_override)
        self.assertIsNotNone(outcome_override_info(document))

        self._blocking_issue(document, 'Новое блокирующее замечание')
        document.refresh_from_db()
        self.assertFalse(document.outcome_override)
        self.assertEqual(document.outcome_override_text, '')
        self.assertIsNone(document.outcome_override_by)
        self.assertIsNone(document.outcome_override_at)
        self.assertIsNone(outcome_override_info(document))
        self.assertEqual(approval_outcome(document), 'C')

    def test_repeated_override_keeps_history(self):
        document = self._ready_document()
        self._blocking_issue(document)
        apply_outcome_override(self.gip, document, 'Первое обоснование')
        self._blocking_issue(document, 'Блокирующее после переопределения')
        document.refresh_from_db()
        apply_outcome_override(self.gip, document, 'Второе обоснование')

        entries = list(self._override_entries(document))
        self.assertEqual(len(entries), 2)
        self.assertEqual(
            [entry.text for entry in entries],
            ['Первое обоснование', 'Второе обоснование'],
        )
        self.assertTrue(all(entry.created_by == self.gip for entry in entries))
        document.refresh_from_db()
        self.assertEqual(document.outcome_override_text, 'Второе обоснование')

    def test_history_entries_carry_author_and_time(self):
        """История — в существующем журнале версии: автор и время у записи."""
        document = self._ready_document()
        self._blocking_issue(document)
        apply_outcome_override(self.gip, document, 'Причина')
        entry = self._override_entries(document).first()
        self.assertEqual(entry.entry_type, 'result_override')
        self.assertEqual(entry.text, 'Причина')
        self.assertEqual(entry.created_by, self.gip)
        self.assertIsNotNone(entry.created_at)

    # --- 4. правки по вердикту аудита (B-1, B-2, B-4, B-6) ---------------

    def test_author_snapshot_survives_user_deletion(self):
        """B-1: удаление ГИПа не ломается, автор пометки не теряется.

        Без правки FK ``SET_NULL`` обнулял автора, а ``CheckConstraint``
        требовал его — ``DELETE`` пользователя падал с ``IntegrityError``.
        """
        second_gip = User.objects.create_user(
            'ovr-gip-2', password='pass',
            first_name='Пётр', last_name='Уволенный',
        )
        UserProfile.objects.update_or_create(
            user=second_gip,
            defaults={'role': 'gip', 'company': self.company},
        )
        # Отдельный проект: в основном действующий ГИП — self.gip, а по
        # инварианту `uniq_active_gip_per_project` он там один.
        project = create_project(
            company=self.company,
            code='OVR-02',
            name='Проект с уволенным ГИПом',
            customer_id=None,
            gip=second_gip,
            created_by=self.admin,
        )
        section = Section.objects.create(
            project=project,
            code='АР',
            name='Архитектурные решения',
            order=1,
        )
        document = upload_document(
            user=self.admin,
            project=project,
            section=section,
            code='АР-ОВР-B1',
            name='План',
            doc_type='drawing',
            file=SimpleUploadedFile('АР-ОВР-B1.pdf', b'%PDF-1.4 test'),
            reason_text='Новая редакция',
        ).document
        update_internal_status(self.admin, document, 'send_to_review')
        update_internal_status(self.admin, document, 'approve_internal')
        document.refresh_from_db()
        create_issue(
            user=self.admin,
            document=document,
            description='Блокирующее замечание',
            is_blocking=True,
        )
        # Переопределяет второй ГИП; сам он не создатель документа и не
        # автор замечания, поэтому его удаление ничем, кроме SET_NULL-
        # ссылок, не блокируется.
        apply_outcome_override(second_gip, document, 'Причина удаления автора')
        document.refresh_from_db()
        self.assertEqual(document.outcome_override_by_name, 'Пётр Уволенный')

        second_gip.delete()

        document.refresh_from_db()
        self.assertIsNone(document.outcome_override_by_id)
        self.assertTrue(document.outcome_override)
        info = outcome_override_info(document)
        self.assertIsNotNone(info)
        self.assertEqual(info['by_label'], 'Пётр Уволенный')
        self.assertTrue(info['by_retained'])

        self.client.force_login(self.admin)
        card = self.client.get(
            reverse('storage:document_detail', args=[document.pk]),
        ).content.decode()
        self.assertIn('data-role="outcome-override-banner"', card)
        self.assertIn('Пётр Уволенный', card)

    def test_clean_requires_author_and_time(self):
        """B-2: админка/формы дают валидационную ошибку, а не 500 из БД."""
        document = self._ready_document()
        self._blocking_issue(document)
        document.outcome_override = True
        document.outcome_override_text = 'Причина есть'
        document.outcome_override_by = None
        document.outcome_override_at = None
        with self.assertRaises(ValidationError) as ctx:
            document.clean()
        self.assertEqual(
            set(ctx.exception.message_dict),
            {'outcome_override_by', 'outcome_override_at'},
        )

    def test_internal_action_without_override_is_not_rejected(self):
        """B-4: проверка обоснования — только там, где есть переопределение."""
        document = upload_document(
            user=self.gip,
            project=self.project,
            section=self.section,
            code='АР-ОВР-B4',
            name='План',
            doc_type='drawing',
            file=SimpleUploadedFile('АР-ОВР-B4.pdf', b'%PDF-1.4 test'),
            reason_text='Новая редакция',
        ).document
        update_internal_status(self.gip, document, 'send_to_review')
        document.refresh_from_db()
        self.assertEqual(document.internal_status, 'internal_review')
        self.client.force_login(self.gip)
        url = reverse('storage:document_internal_status_update', args=[document.pk])

        # return_to_rework итог не переопределяет: пустое поле не отказ.
        response = self.client.post(
            url,
            {'action': 'return_to_rework', 'override_justification': '   '},
        )
        self.assertEqual(response.status_code, 200)
        document.refresh_from_db()
        self.assertEqual(document.internal_status, 'rework')

        # approve_internal ведёт к ready_to_share — там обоснование обязательно.
        update_internal_status(self.gip, document, 'send_to_review')
        response = self.client.post(
            url,
            {'action': 'approve_internal', 'override_justification': '  '},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()['error'], OVERRIDE_JUSTIFICATION_REQUIRED,
        )

    def test_mark_stops_claiming_override_after_last_blocking_closed(self):
        """B-6: пометка не «застывает» после снятия блокирующих замечаний.

        Без правки флаг оставался включённым, и карточка продолжала
        утверждать «Итог переопределён ГИПом: C → B» при итоге A.
        """
        document = self._ready_document()
        issue = self._blocking_issue(document)
        apply_outcome_override(self.gip, document, 'Причина до снятия')
        document.refresh_from_db()
        self.assertIsNotNone(outcome_override_info(document))

        update_issue_status(self.gip, issue, 'CLOSED')

        document.refresh_from_db()
        self.assertEqual(approval_outcome(document), 'A')
        self.assertFalse(document.outcome_override)
        self.assertIsNone(outcome_override_info(document))
        self.client.force_login(self.admin)
        card = self.client.get(
            reverse('storage:document_detail', args=[document.pk]),
        ).content.decode()
        self.assertNotIn('data-role="outcome-override-banner"', card)
        self.assertNotIn('data-role="outcome-override-chip"', card)
        # Факт установки остался в журнале — история не потеряна.
        self.assertEqual(self._override_entries(document).count(), 1)

    def test_unblocking_flag_clears_override_that_lost_its_basis(self):
        """B-6: снятие блокирующего флага у замечания тоже актуализирует пометку."""
        document = self._ready_document()
        issue = self._blocking_issue(document)
        apply_outcome_override(self.gip, document, 'Причина флага')
        document.refresh_from_db()
        self.assertIsNotNone(outcome_override_info(document))

        set_issue_blocking(self.gip, issue, False, 'Замечание не блокирует выпуск')

        document.refresh_from_db()
        self.assertFalse(document.outcome_override)
        self.assertIsNone(outcome_override_info(document))


@override_settings(AI_CHECKS_ENABLED=False)
class OutcomeOverrideDoesNotChangeRuleTests(TestCase):
    """Правило A/B/C и агрегация не меняются (приняты владельцем)."""

    def test_rule_unchanged_without_override(self):
        from storage.domain.outcomes import (
            aggregate_status,
            document_status,
        )

        self.assertEqual(document_status(0, 0), 'A')
        self.assertEqual(document_status(1, 0), 'B')
        self.assertEqual(document_status(1, 1), 'C')
        self.assertEqual(aggregate_status(['A', 'B']), 'B')
        self.assertEqual(aggregate_status(['B', 'C']), 'C')
        self.assertEqual(aggregate_status([]), '')

