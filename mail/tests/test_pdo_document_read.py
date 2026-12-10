"""Чтение карточек документов оператором почты (бывшая часть В / В6).

Роль ``pdo`` с узким правилом «читает только документы, созданные из
писем ЕГО компании» удалена 10.12.2026: оператор почты — это ГИП,
руководитель или администратор, и они читают документы компании по
общей матрице прав ядра. Поэтому здесь проверяется, что:

- оператор почты открывает карточку документа, созданного из письма;
- чтение оператора не зависит от наличия связи с письмом (узкого
  предиката В6 больше нет), но идёт по матрице ядра: руководитель видит
  документы компании, разработчик — только при членстве в проекте;
- документ чужой компании по-прежнему недоступен;
- редактирование оператору-руководителю не выдаётся;
- реестр документов и предикат чтения согласованы.

Имя файла историческое (тесты P-3, решение В6).
"""

from django.core.files.base import ContentFile
from django.urls import reverse

from mail.domain.services import (
    create_incoming_email,
    register_email_document,
)
from mail.tests.base import MailTestBase
from storage.domain.models import ProjectMembership, Section
from storage.domain.services import (
    check_read_permission,
    check_write_permission,
    get_readable_documents,
    upload_document,
)


class MailOperatorDocumentReadTests(MailTestBase):
    """Предикат чтения, карточка документа и согласованность реестра."""

    def setUp(self):
        super().setUp()
        self.email, _ = self._create_email('mid-operator-doc@example.ru')
        self.document, _ = register_email_document(
            self.mail_operator, self.email.pk, section_id=self.section.pk,
            name='Пакет из письма',
        )

    def test_predicate_allows_operator_for_email_document(self):
        self.assertTrue(check_read_permission(self.mail_operator, self.document))

    def test_operator_opens_document_card(self):
        self.client.force_login(self.mail_operator)
        response = self.client.get(
            reverse('storage:document_detail', args=[self.document.pk]),
        )
        self.assertEqual(response.status_code, 200)

    def test_operator_cannot_edit_section(self):
        self.assertFalse(check_write_permission(self.mail_operator, self.section))

    def test_document_without_email_link_read_by_core_matrix(self):
        """Узкого предиката В6 (только письма своей компании) больше нет.

        Документ вне почтового контура читается по общей матрице ядра
        (``storage/domain/services/permissions.py:159``): оператор почты
        (руководитель) видит документы компании, разработчик — только в
        проектах, где он участник с ролью gip/developer. Поэтому тест
        различает, кто документ видит и кто нет, а не повторяет «руководитель
        видит документы своей компании».
        """
        version = upload_document(
            user=self.admin_user,
            project=self.project,
            section=self.section,
            code='NO-MAIL',
            name='Документ вне почтового контура',
            file=ContentFile(b'%PDF-1.4 no-mail', name='no-mail.pdf'),
            reason_text='Тест: документ вне почтового контура',
        )
        unlinked = version.document
        card_url = reverse('storage:document_detail', args=[unlinked.pk])
        # Оператор почты (руководитель) — читает по матрице ядра.
        self.assertTrue(check_read_permission(self.mail_operator, unlinked))
        self.assertIn(
            unlinked.pk,
            set(get_readable_documents(self.mail_operator)
                .values_list('pk', flat=True)),
        )
        self.client.force_login(self.mail_operator)
        self.assertEqual(self.client.get(card_url).status_code, 200)
        # Разработчик вне проекта — документ не видит (ни предикат, ни карточка).
        self.assertFalse(check_read_permission(self.developer, unlinked))
        self.assertNotIn(
            unlinked.pk,
            set(get_readable_documents(self.developer)
                .values_list('pk', flat=True)),
        )
        self.client.force_login(self.developer)
        self.assertIn(
            self.client.get(card_url).status_code, (403, 404),
        )
        # Разработчик — участник проекта: право появляется (членство).
        ProjectMembership.objects.create(
            project=self.project, user=self.developer,
            role_in_project='developer',
        )
        self.assertTrue(check_read_permission(self.developer, unlinked))
        self.assertIn(
            unlinked.pk,
            set(get_readable_documents(self.developer)
                .values_list('pk', flat=True)),
        )

    def test_other_company_document_denied(self):
        other_section = Section.objects.create(
            project=self.other_project, code='АР-B', name='АР B', order=1,
        )
        other_email, _ = create_incoming_email(
            self.other_account,
            self._raw('mid-operator-doc-b@example.ru'),
        )
        other_document, _ = register_email_document(
            self.other_gip, other_email.pk, section_id=other_section.pk,
        )
        self.assertFalse(
            check_read_permission(self.mail_operator, other_document),
        )
        self.client.force_login(self.mail_operator)
        response = self.client.get(
            reverse('storage:document_detail', args=[other_document.pk]),
        )
        # Чужой документ не виден вовсе (существующая логика: 404).
        self.assertIn(response.status_code, (403, 404))

    def test_registry_listing_contains_own_email_document(self):
        ids = set(
            get_readable_documents(self.mail_operator).values_list('pk', flat=True),
        )
        self.assertIn(self.document.pk, ids)
