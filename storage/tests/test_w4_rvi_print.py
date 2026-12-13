"""SPEC 2.0, волна 4, шаг 3 (W4-3): печать 9/9а, форма 10, аннулирование.

Проверяем формат обозначения «N-YY», контракт печатной формы (дословные
наименования граф, сокращение базовой части), матрицу прав аннулирования,
историю статусов и таблицу регистрации изменений. Локальные прогоны не
запускаются — проверка в CI.

Решение владельца 16.12.2026: документы (формы 9 и 10) не выпускаются для
изменений версий «В разработке». Печатные проверки контракта строятся на
ранее утверждённом документе (``_changing_document``), а блокировка и её
причина проверяются в ``DevelopmentStatePrintBlockTests`` — HTML и PDF,
для рабочего состояния и для смешанного комплекта.
"""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from storage.domain.models import (
    ChangePermission,
    ChangePermissionDocument,
    ChangePermissionOriginal,
    Company,
    Document,
    Section,
    UserProfile,
)
from storage.adapters.rvi_print import (
    build_change_permission_pages,
    first_sheet_label,
)
from storage.domain.services import (
    FORM_9_NOT_PRINTED_REASON,
    abbreviate_document_codes,
    add_change_permission_document,
    annul_change_permission,
    approve_change_permission,
    can_annul_change_permission,
    change_permission_print_blocked_reason,
    create_change_permission_draft,
    create_project,
    get_change_permission_print_rows,
    get_document_change_registration_rows,
    get_unapplied_change_permission,
    update_change_permission_draft,
    upload_document,
)

User = get_user_model()


class RviPrintTestBase(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='РВИ-печать')
        self.admin = self._user('print-admin', 'admin')
        self.gip = self._user('print-gip', 'gip')
        self.manager = self._user('print-manager', 'manager')
        self.outsider = self._user('print-outsider', 'developer')
        self.viewer = self._user('print-viewer', 'viewer')
        self.project = create_project(
            company=self.company,
            code='RVI-PRINT',
            name='Объект строительства',
            gip=self.gip,
            created_by=self.admin,
            base_code='2345-12',
        )
        self.section = Section.objects.create(
            project=self.project,
            code='АР',
            name='Архитектурные решения',
            order=1,
        )

    def _user(self, username, role):
        user = User.objects.create_user(username=username, password='pass')
        UserProfile.objects.update_or_create(
            user=user,
            defaults={'role': role, 'company': self.company},
        )
        return user

    def _document(self, code, state=Document.STATE_WIP_DRAFT):
        return Document.objects.create(
            project=self.project,
            section=self.section,
            code=code,
            name=f'Документ {code}',
            doc_type='drawing',
            state=state,
            created_by=self.admin,
        )

    def _changing_document(self, code):
        """Документ, в который вносится изменение: ранее утверждён.

        Решение владельца 16.12.2026: для версий «В разработке» («В работе»)
        формы 9 и 10 не выпускаются, поэтому печатные проверки контракта
        строятся на утверждённом документе — именно для него РВИ и
        выпускается.
        """
        return self._document(code, Document.STATE_APPROVED)

    def _draft(self, document, content='Изменить документ', sheets=''):
        permission = create_change_permission_draft(
            self.gip,
            self.project,
            content=content,
            reason_code='4',
            note='Примечание',
        )
        add_change_permission_document(
            self.gip, permission, document, sheets=sheets,
        )
        return permission

    def _approved(self, document, approver=None, sheets=''):
        permission = self._draft(document, sheets=sheets)
        approve_change_permission(approver or self.gip, permission)
        permission.refresh_from_db()
        return permission


class RviCodeFormatTests(RviPrintTestBase):
    def test_code_is_sequence_with_two_digit_year(self):
        permission = self._approved(self._document('2345-12-АР'))

        suffix = timezone.localdate().year % 100
        self.assertEqual(permission.code, f'1-{suffix:02d}')
        self.assertRegex(permission.code, r'^\d+-\d{2}$')

    def test_journal_keeps_sequence_after_annulment(self):
        first = self._approved(self._document('2345-12-АР'))
        annul_change_permission(self.manager, first)

        second = self._approved(self._document('2345-12-КЖ'))
        suffix = timezone.localdate().year % 100
        self.assertEqual(first.code, f'1-{suffix:02d}')
        self.assertEqual(second.code, f'2-{suffix:02d}')


class RviPrintContractTests(RviPrintTestBase):
    def test_abbreviation_of_base_part_for_second_document(self):
        self.assertEqual(
            abbreviate_document_codes(
                ['2345-12-АР', '2345-12-КЖ', '2345-12-ОВ'],
                base_code='2345-12',
            ),
            '2345-12-АР; КЖ; ОВ',
        )
        self.assertEqual(
            abbreviate_document_codes(['АР-01', 'АР-02']),
            'АР-01; 02',
        )

    def test_print_form_contains_verbatim_graph_names(self):
        first = self._changing_document('2345-12-АР')
        second = self._changing_document('2345-12-КЖ')
        permission = create_change_permission_draft(
            self.gip, self.project, content='Изменить планировку',
        )
        add_change_permission_document(
            self.gip, permission, first, sheets='3, 7–9',
        )
        add_change_permission_document(
            self.gip, permission, second, sheets='Все',
        )
        approve_change_permission(self.gip, permission)
        permission.refresh_from_db()

        self.client.force_login(self.gip)
        response = self.client.get(
            reverse(
                'storage:change_permission_print', args=[permission.pk],
            )
        )
        self.assertEqual(response.status_code, 200)
        for label in (
            'Разрешение',
            'Обозначение',
            'Наименование объекта строительства',
            'Изм.',
            'Лист',
            'Содержание изменения',
            'Код',
            'Примечание',
            'Изм. внес',
            'Листов',
            'Составил',
            'ГИП',
            'Утв.',
            'Форма 9',
        ):
            with self.subTest(label=label):
                self.assertContains(response, label)

        self.assertContains(response, '2345-12-АР; КЖ')
        self.assertContains(response, '<u>2345-12-АР</u>')
        self.assertContains(response, '<u>2345-12-КЖ</u>')
        self.assertContains(response, '3, 7–9')
        self.assertContains(response, 'Все')

    def test_print_data_repeats_content_for_each_document(self):
        first = self._document('2345-12-АР')
        second = self._document('2345-12-КЖ')
        permission = self._draft(first)
        add_change_permission_document(self.gip, permission, second)

        data = get_change_permission_print_rows(permission)

        self.assertEqual(len(data['rows']), 2)
        self.assertEqual(
            [row['document_code'] for row in data['rows']],
            ['2345-12-АР', '2345-12-КЖ'],
        )
        self.assertTrue(
            all(row['content'] == permission.content for row in data['rows'])
        )
        self.assertEqual(data['designations'], '2345-12-АР; КЖ')

    def test_print_pdf_export_returns_pdf(self):
        permission = self._approved(self._changing_document('2345-12-АР'))
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse(
                'storage:change_permission_print_pdf', args=[permission.pk],
            )
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(
            b''.join(response.streaming_content).startswith(b'%PDF'),
        )

    def test_print_pdf_contains_form3(self):
        """Первый лист PDF содержит основную надпись по форме 3."""
        import io

        from pypdf import PdfReader

        permission = self._approved(self._changing_document('2345-12-АР'))
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse(
                'storage:change_permission_print_pdf', args=[permission.pk],
            )
        )
        data = b''.join(response.streaming_content)
        text = PdfReader(io.BytesIO(data)).pages[0].extract_text()
        for label in ('Обозначение', 'Наименование', 'Организация', 'Дата'):
            with self.subTest(label=label):
                self.assertIn(label, text)


class RviAnnulmentTests(RviPrintTestBase):
    def test_draft_author_gip_can_annul(self):
        permission = self._draft(self._document('2345-12-АР'))

        annul_change_permission(self.gip, permission, comment='Ошибка')

        permission.refresh_from_db()
        self.assertEqual(permission.status, ChangePermission.STATUS_ANNULLED)
        self.assertIsNone(permission.code)
        self.assertTrue(
            permission.status_logs.filter(
                new_status=ChangePermission.STATUS_ANNULLED,
                changed_by=self.gip,
            ).exists()
        )

    def test_manager_can_annul_draft(self):
        permission = self._draft(self._document('2345-12-АР'))

        self.assertTrue(can_annul_change_permission(self.manager, permission))
        annul_change_permission(self.manager, permission)

        permission.refresh_from_db()
        self.assertEqual(permission.status, ChangePermission.STATUS_ANNULLED)

    def test_outsider_cannot_annul_draft(self):
        permission = self._draft(self._document('2345-12-АР'))

        self.assertFalse(
            can_annul_change_permission(self.outsider, permission)
        )
        with self.assertRaises(PermissionDenied):
            annul_change_permission(self.outsider, permission)

        permission.refresh_from_db()
        self.assertEqual(permission.status, ChangePermission.STATUS_DRAFT)

    def test_approved_without_archive_can_be_annulled_by_gip(self):
        permission = self._approved(
            self._document('2345-12-АР', Document.STATE_SHARED),
        )

        self.assertTrue(can_annul_change_permission(self.gip, permission))
        annul_change_permission(self.gip, permission)

        permission.refresh_from_db()
        self.assertEqual(permission.status, ChangePermission.STATUS_ANNULLED)
        self.assertIsNotNone(permission.code)

    def test_approved_with_archive_requires_manager(self):
        permission = self._approved(
            self._document('2345-12-АР', Document.STATE_ARCHIVED),
            approver=self.manager,
        )

        self.assertFalse(can_annul_change_permission(self.gip, permission))
        with self.assertRaises(PermissionDenied):
            annul_change_permission(self.gip, permission)
        self.assertTrue(can_annul_change_permission(self.manager, permission))
        annul_change_permission(self.manager, permission)

        permission.refresh_from_db()
        self.assertEqual(permission.status, ChangePermission.STATUS_ANNULLED)

    def test_annulled_is_view_only_and_not_returned_as_unapplied(self):
        document = self._document('2345-12-АР', Document.STATE_SHARED)
        permission = self._approved(document)
        annul_change_permission(self.manager, permission)
        permission.refresh_from_db()

        self.assertIsNone(get_unapplied_change_permission(document))
        self.assertFalse(can_annul_change_permission(self.manager, permission))
        with self.assertRaises(ValidationError):
            update_change_permission_draft(
                self.gip, permission, content='Подмена',
            )

    def test_annul_endpoint_posts_with_confirmation(self):
        permission = self._draft(self._document('2345-12-АР'))
        self.client.force_login(self.gip)

        response = self.client.post(
            reverse(
                'storage:change_permission_annul', args=[permission.pk],
            ),
            {'comment': 'Аннулировать по ошибке'},
        )

        self.assertEqual(response.status_code, 302)
        permission.refresh_from_db()
        self.assertEqual(permission.status, ChangePermission.STATUS_ANNULLED)
        self.assertTrue(
            permission.status_logs.filter(
                comment='Аннулировать по ошибке',
            ).exists()
        )

    def test_annul_button_not_shown_after_annulment(self):
        permission = self._draft(self._document('2345-12-АР'))
        annul_change_permission(self.gip, permission)
        self.client.force_login(self.gip)

        response = self.client.get(
            reverse(
                'storage:change_permission_detail', args=[permission.pk],
            )
        )

        self.assertNotContains(response, 'data-role="rvi-annul"')
        self.assertContains(response, 'data-role="rvi-annulled-note"')
        self.assertNotContains(response, 'data-role="rvi-edit"')


class DocumentChangeTableTests(RviPrintTestBase):
    def _seed_version(self, document):
        """Исходная версия без РВИ (W7, решение владельца 01.12.2026).

        Первая версия не является изменением, поэтому расходование
        изменения начинается со второй загрузки: фикстуре нужна хотя бы
        одна версия до подачи утверждённого РВИ.
        """
        return upload_document(
            user=self.gip,
            project=self.project,
            section=self.section,
            code=document.code,
            name=document.name,
            doc_type='drawing',
            file=SimpleUploadedFile('v1.pdf', b'pdf-v1'),
            reason_type='initial',
        )

    def test_version_consumption_marks_applied_action(self):
        document = self._document('2345-12-АР', Document.STATE_SHARED)
        self._seed_version(document)
        permission = self._approved(document)

        version = upload_document(
            user=self.gip,
            project=self.project,
            section=self.section,
            code=document.code,
            name=document.name,
            doc_type='drawing',
            file=SimpleUploadedFile('v2.pdf', b'pdf-v2'),
            reason_text='Изменение по РВИ',
            change_permission=permission,
        )

        link = ChangePermissionDocument.objects.get(
            permission=permission, document=document,
        )
        self.assertEqual(version.change_number, 1)
        self.assertEqual(link.applied_action, 'version')
        self.assertEqual(link.get_applied_action_display(), 'Загрузка версии')
        self.assertIsNotNone(link.applied_at)

    def test_form_10_row_per_version_released_by_rvi(self):
        document = self._document('2345-12-АР', Document.STATE_SHARED)
        self._seed_version(document)
        first_permission = self._approved(document, sheets='3')
        upload_document(
            user=self.gip,
            project=self.project,
            section=self.section,
            code=document.code,
            name=document.name,
            doc_type='drawing',
            file=SimpleUploadedFile('v2.pdf', b'pdf-v2'),
            reason_text='Изменение по РВИ',
            change_permission=first_permission,
        )
        second_permission = self._approved(document, sheets='4')
        upload_document(
            user=self.gip,
            project=self.project,
            section=self.section,
            code=document.code,
            name=document.name,
            doc_type='drawing',
            file=SimpleUploadedFile('v3.pdf', b'pdf-v3'),
            reason_text='Второе изменение по РВИ',
            change_permission=second_permission,
        )

        rows = get_document_change_registration_rows(document)
        self.assertEqual(len(rows), 2)
        self.assertEqual(
            [row['change_number'] for row in rows],
            [1, 2],
        )
        self.assertEqual(
            [row['permission_code'] for row in rows],
            [first_permission.code, second_permission.code],
        )

        self.client.force_login(self.gip)
        response = self.client.get(
            reverse(
                'storage:document_changes_table', args=[document.pk],
            )
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Таблица регистрации изменений')
        for label in (
            'Изм.',
            'Номер док.',
            'Дата',
            'Листы изменённые',
            'Листы заменённые',
            'Листы новые',
            'Листы аннулированные',
            'Всего листов в док.',
        ):
            with self.subTest(label=label):
                self.assertContains(response, label)
        self.assertContains(response, first_permission.code)
        self.assertContains(response, second_permission.code)

    def test_form_10_pdf_export_returns_pdf(self):
        document = self._document('2345-12-АР', Document.STATE_SHARED)
        self._approved(document)
        self.client.force_login(self.gip)

        response = self.client.get(
            reverse(
                'storage:document_changes_table_pdf', args=[document.pk],
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(
            b''.join(response.streaming_content).startswith(b'%PDF'),
        )


class RviSheetNumberTests(RviPrintTestBase):
    """Графа 17 «Лист» (ГОСТ Р 21.101-2026, прил. К).

    Одностраничное РВИ — «1»; первый лист многостраничного — прочерк;
    последующие листы — фактический номер (2, 3, …).
    """

    def test_first_sheet_label_rule(self):
        self.assertEqual(first_sheet_label(1), '1')
        self.assertEqual(first_sheet_label(2), '—')
        self.assertEqual(first_sheet_label(5), '—')

    def test_single_page_first_sheet_shows_one(self):
        permission = self._approved(self._changing_document('2345-12-SHEET'))

        self.client.force_login(self.gip)
        response = self.client.get(
            reverse(
                'storage:change_permission_print', args=[permission.pk],
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['pages']), 1)
        self.assertEqual(response.context['first_sheet_label'], '1')
        self.assertContains(
            response, '<td data-role="rvi-first-sheet">1</td>',
        )

    def _multi_page_permission(self):
        long_content = '\n'.join(['X' * 80 for _ in range(15)])
        permission = create_change_permission_draft(
            self.gip,
            self.project,
            content=long_content,
            reason_code='4',
        )
        for index in range(3):
            document = self._changing_document(f'2345-12-PAGE-{index}')
            add_change_permission_document(
                self.gip, permission, document,
            )
        approve_change_permission(self.gip, permission)
        permission.refresh_from_db()
        return permission

    def test_multipage_first_sheet_shows_dash_and_later_pages_numbered(self):
        permission = self._multi_page_permission()

        self.client.force_login(self.gip)
        response = self.client.get(
            reverse(
                'storage:change_permission_print', args=[permission.pk],
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertGreaterEqual(len(response.context['pages']), 2)
        self.assertEqual(response.context['first_sheet_label'], '—')
        self.assertContains(
            response, '<td data-role="rvi-first-sheet">—</td>',
        )
        self.assertContains(
            response, 'data-role="rvi-sheet-number">2</td>',
        )


class DevelopmentStatePrintBlockTests(RviPrintTestBase):
    """Решение владельца 16.12.2026: формы 9 и 10 не выпускаются для «В разработке».

    Дословно: «документы (формы 9 и 10) не выпускаются для изменений версий
    "В разработке"». Прежнее поведение — форма 9 печаталась по самому РВИ
    (коммит ``dc43e5a``, отказ был снят как ломавший контракт формы 9/9а) —
    отменено требованием владельца: тесты переписаны под новое правило, а не
    заглушены. Каждая печатная точка проверяется в двух направлениях:

    * «В разработке» (``wip_*``) — документ **не** печатается, вместо бланка
      лист с явной причиной (HTML и PDF), ни строк РВИ, ни граф ГОСТ;
    * «Согласование» / «Утверждён» / «Архив» — печатается как раньше.

    Область правила — только формы 9/10; статусы А/В/С и агрегация по
    комплектам в этом шаге не затрагиваются.
    """

    WIP_STATES = (
        Document.STATE_WIP_DRAFT,
        Document.STATE_WIP_INTERNAL_REVIEW,
        Document.STATE_WIP_REWORK,
        Document.STATE_WIP_READY,
    )

    # --- Форма 9/9а: не печатается для «В разработке» --------------------

    def test_form9_html_not_printed_for_development_document(self):
        permission = self._approved(self._document('2345-12-АР'))

        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('storage:change_permission_print', args=[permission.pk])
        )

        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        # Вместо бланка — лист с причиной; страниц формы 9/9а нет.
        self.assertEqual(response.context['pages'], [])
        self.assertIn('Форма 9 (приложение К) не формируется', content)
        self.assertIn('«В разработке»', content)
        self.assertNotIn('data-form="9а"', content)
        # Ни строки РВИ, ни графы формы: пустого бланка человек не получает.
        self.assertNotIn('<u>2345-12-АР</u>', content)
        self.assertNotIn('Содержание изменения', content)

    def test_form9_pdf_not_printed_for_development_document(self):
        import io

        from pypdf import PdfReader

        permission = self._approved(self._document('2345-12-АР'))
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse(
                'storage:change_permission_print_pdf', args=[permission.pk],
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        text = PdfReader(
            io.BytesIO(b''.join(response.streaming_content)),
        ).pages[0].extract_text()
        self.assertIn('не формируется', text)
        self.assertIn('В разработке', text)
        # Основной надписи формы 3 и таблицы формы 9 нет.
        self.assertNotIn('Содержание изменения', text)
        self.assertNotIn('Обозначение', text)

    def test_form9_blocked_for_every_development_state(self):
        """Блокируются все четыре состояния «В работе», а не только черновик."""
        for state in self.WIP_STATES:
            with self.subTest(state=state):
                permission = self._approved(self._document(f'2345-12-{state}'))
                self.client.force_login(self.gip)
                response = self.client.get(
                    reverse(
                        'storage:change_permission_print', args=[permission.pk],
                    )
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context['pages'], [])
                self.assertTrue(response.context['not_available_reason'])

    def test_form9_blocked_when_any_document_of_rvi_is_development(self):
        """Смешанный комплект: одна рабочая версия — отказ на всё РВИ.

        Форма 9 — единый лист на всё РВИ (форма 9а — продолжение), поэтому
        строка по рабочей версии попала бы в бланк, для которого разрешение
        на изменение не выпускается.
        """
        approved_document = self._changing_document('2345-12-АР')
        development_document = self._document('2345-12-КЖ')
        permission = self._draft(approved_document)
        add_change_permission_document(
            self.gip, permission, development_document,
        )
        approve_change_permission(self.gip, permission)
        permission.refresh_from_db()

        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('storage:change_permission_print', args=[permission.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['pages'], [])
        self.assertIn(
            'Форма 9 (приложение К) не формируется',
            response.content.decode(),
        )

    def test_form9_pdf_blocked_for_mixed_rvi(self):
        from pypdf import PdfReader
        import io

        permission = self._draft(self._changing_document('2345-12-АР'))
        add_change_permission_document(
            self.gip, permission, self._document('2345-12-КЖ'),
        )
        approve_change_permission(self.gip, permission)
        permission.refresh_from_db()

        self.client.force_login(self.gip)
        response = self.client.get(
            reverse(
                'storage:change_permission_print_pdf', args=[permission.pk],
            )
        )

        text = PdfReader(
            io.BytesIO(b''.join(response.streaming_content)),
        ).pages[0].extract_text()
        self.assertIn('не формируется', text)

    # --- Форма 9/9а: остальные состояния печатаются как раньше -----------

    def test_form9_printed_for_shared_document(self):
        permission = self._approved(
            self._document('2345-12-АР', Document.STATE_SHARED),
        )

        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('storage:change_permission_print', args=[permission.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertGreaterEqual(len(response.context['pages']), 1)
        self.assertEqual(response.context['not_available_reason'], '')
        self.assertContains(response, 'Форма 9')
        self.assertNotContains(response, 'не формируется')

    def test_form9_printed_for_approved_document(self):
        permission = self._approved(self._changing_document('2345-12-АР'))

        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('storage:change_permission_print', args=[permission.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertGreaterEqual(len(response.context['pages']), 1)
        self.assertNotContains(response, 'не формируется')
        self.assertContains(response, 'data-role="rvi-print-page"')

    def test_form9_printed_for_archived_document(self):
        permission = self._approved(
            self._document('2345-12-АР', Document.STATE_ARCHIVED),
            approver=self.manager,
        )

        self.client.force_login(self.manager)
        response = self.client.get(
            reverse('storage:change_permission_print', args=[permission.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertGreaterEqual(len(response.context['pages']), 1)
        self.assertNotContains(response, 'не формируется')

    def test_form9_pdf_printed_for_shared_document(self):
        from pypdf import PdfReader
        import io

        permission = self._approved(
            self._document('2345-12-АР', Document.STATE_SHARED),
        )

        self.client.force_login(self.gip)
        response = self.client.get(
            reverse(
                'storage:change_permission_print_pdf', args=[permission.pk],
            )
        )

        text = PdfReader(
            io.BytesIO(b''.join(response.streaming_content)),
        ).pages[0].extract_text()
        self.assertIn('Обозначение', text)
        self.assertNotIn('не формируется', text)

    def test_blocked_reason_helper_is_empty_for_printable_states(self):
        approved_permission = self._approved(
            self._changing_document('2345-12-АР'),
        )
        shared_permission = self._approved(
            self._document('2345-12-КЖ', Document.STATE_SHARED),
        )

        self.assertEqual(
            change_permission_print_blocked_reason(approved_permission), '',
        )
        self.assertEqual(
            change_permission_print_blocked_reason(shared_permission), '',
        )
        self.assertEqual(change_permission_print_blocked_reason(None), '')

    # --- Форма 10 (приложение М): не печатается для «В разработке» -------

    def test_form10_html_not_printed_for_development_document(self):
        document = self._document('2345-12-АР')
        self._approved(document)

        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('storage:document_changes_table', args=[document.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['rows'], [])
        self.assertIn('В работе', response.context['not_available_reason'])
        self.assertContains(response, 'не формируется')

    def test_form10_pdf_not_printed_for_development_document(self):
        import io

        from pypdf import PdfReader

        document = self._document('2345-12-АР')
        self._approved(document)

        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('storage:document_changes_table_pdf', args=[document.pk])
        )

        self.assertEqual(response.status_code, 200)
        text = PdfReader(
            io.BytesIO(b''.join(response.streaming_content)),
        ).pages[0].extract_text()
        self.assertIn('не формируется', text)
        self.assertIn('В работе', text)

    def test_form10_printed_for_shared_document(self):
        document = self._document('2345-12-АР', Document.STATE_SHARED)
        self._approved(document)

        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('storage:document_changes_table', args=[document.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['not_available_reason'], '')
        self.assertContains(response, 'Таблица регистрации изменений')

    def test_form10_printed_for_approved_document(self):
        document = self._changing_document('2345-12-АР')
        self._approved(document)

        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('storage:document_changes_table', args=[document.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['not_available_reason'], '')
        self.assertContains(response, 'Таблица регистрации изменений')

    def test_form10_pdf_printed_for_shared_document(self):
        import io

        from pypdf import PdfReader

        document = self._document('2345-12-АР', Document.STATE_SHARED)
        self._approved(document)

        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('storage:document_changes_table_pdf', args=[document.pk])
        )

        text = PdfReader(
            io.BytesIO(b''.join(response.streaming_content)),
        ).pages[0].extract_text()
        self.assertNotIn('не формируется', text)
        self.assertIn('Изм.', text)
    def test_form10_printed_for_archived_document(self):
        document = self._document('2345-12-АР', Document.STATE_ARCHIVED)
        self._approved(document, approver=self.manager)

        self.client.force_login(self.manager)
        response = self.client.get(
            reverse('storage:document_changes_table', args=[document.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['not_available_reason'], '')
        self.assertContains(response, 'Таблица регистрации изменений')

    # --- Правки по вердикту аудита 2026-12-15 (B-1…B-4) -------------------

    def _original_pdf_text(self, permission, record_type):
        """Текст первой страницы подлинника РВИ из архива организации."""
        import io

        from pypdf import PdfReader

        original = ChangePermissionOriginal.objects.get(
            permission=permission, record_type=record_type,
        )
        return PdfReader(
            io.BytesIO(original.file.read()),
        ).pages[0].extract_text()

    def test_archived_approval_original_is_not_form9_for_development(self):
        """B-1: архивный подлинник под тем же гейтом, что интерактивная печать.

        До правки в архив уходил бланк формы 9 по рабочей версии — ровно тот
        документ, который по решению владельца не выпускается.
        """
        permission = self._approved(self._document('2345-12-АР'))

        text = self._original_pdf_text(
            permission, ChangePermissionOriginal.TYPE_APPROVAL,
        )
        self.assertIn('не формируется', text)
        self.assertIn('В разработке', text)
        self.assertNotIn('Обозначение', text)

    def test_archived_annulment_original_is_not_form9_for_development(self):
        """B-1: путь аннулирования РВИ — тоже выпуск формы, тоже гейт."""
        permission = self._approved(self._document('2345-12-АР'))
        annul_change_permission(self.manager, permission)

        text = self._original_pdf_text(
            permission, ChangePermissionOriginal.TYPE_ANNULMENT,
        )
        self.assertIn('не формируется', text)
        self.assertNotIn('Обозначение', text)

    def test_archived_original_keeps_form9_for_approved_document(self):
        """Положительный контроль: гейт не ломает архивный подлинник нормы."""
        permission = self._approved(self._changing_document('2345-12-АР'))

        text = self._original_pdf_text(
            permission, ChangePermissionOriginal.TYPE_APPROVAL,
        )
        self.assertIn('Обозначение', text)
        self.assertNotIn('не формируется', text)

    def test_blocked_sheet_markup_is_not_form9(self):
        """B-4: лист-отказ не помечен как лист формы 9."""
        permission = self._approved(self._document('2345-12-АР'))

        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('storage:change_permission_print', args=[permission.pk])
        )

        content = response.content.decode()
        self.assertIn('data-form="none"', content)
        self.assertNotIn('data-form="9"', content)

    def test_reason_text_claims_only_what_system_does(self):
        """B-3: причина не утверждает, что разрешение не выпускается."""
        self.assertIn('не формируется', FORM_9_NOT_PRINTED_REASON)
        self.assertIn('рабочие версии', FORM_9_NOT_PRINTED_REASON)
        self.assertNotIn('не выпускается', FORM_9_NOT_PRINTED_REASON)

    def test_mixed_package_behaviour_is_decided_not_open(self):
        """B-2: докстринг правила не выдаёт решённое за открытый вопрос."""
        doc = change_permission_print_blocked_reason.__doc__ or ''
        self.assertNotIn('вынесен владельцу', doc)
        self.assertIn('блокируется всё РВИ', doc)

