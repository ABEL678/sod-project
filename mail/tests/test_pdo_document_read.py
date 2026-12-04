"""Часть В (решение В6 / Р7): право pdo на чтение карточек документов.

pdo читает документы, созданные из писем ЕГО компании (связь
EmailDocumentLink → IncomingEmail → account.company). Остальные правила
чтения не меняются; редактирование pdo по-прежнему запрещено.
"""

from django.core.files.base import ContentFile
from django.urls import reverse

from mail.domain.services import (
    create_incoming_email,
    register_email_document,
)
from mail.tests.base import MailTestBase
from storage.domain.models import Section
from storage.domain.services import (
    check_read_permission,
    check_write_permission,
    get_readable_documents,
    upload_document,
)


class PdoDocumentReadTests(MailTestBase):
    """Предикат чтения, карточка документа и согласованность реестра."""

    def setUp(self):
        super().setUp()
        self.email, _ = self._create_email('mid-pdo-doc@example.ru')
        self.document, _ = register_email_document(
            self.pdo, self.email.pk, section_id=self.section.pk,
            name='Пакет из письма',
        )

    def test_predicate_allows_pdo_for_own_email_document(self):
        self.assertTrue(check_read_permission(self.pdo, self.document))

    def test_pdo_opens_document_card(self):
        self.client.force_login(self.pdo)
        response = self.client.get(
            reverse('storage:document_detail', args=[self.document.pk]),
        )
        self.assertEqual(response.status_code, 200)

    def test_pdo_still_cannot_edit(self):
        self.assertFalse(check_write_permission(self.pdo, self.section))

    def test_document_without_email_link_denied(self):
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
        self.assertFalse(check_read_permission(self.pdo, unlinked))
        self.client.force_login(self.pdo)
        response = self.client.get(
            reverse('storage:document_detail', args=[unlinked.pk]),
        )
        self.assertEqual(response.status_code, 403)
        self.assertNotIn(
            unlinked.pk,
            set(get_readable_documents(self.pdo).values_list('pk', flat=True)),
        )

    def test_other_company_document_denied(self):
        other_section = Section.objects.create(
            project=self.other_project, code='АР-B', name='АР B', order=1,
        )
        other_email, _ = create_incoming_email(
            self.other_account,
            self._raw('mid-pdo-doc-b@example.ru'),
        )
        other_document, _ = register_email_document(
            self.other_gip, other_email.pk, section_id=other_section.pk,
        )
        self.assertFalse(check_read_permission(self.pdo, other_document))
        self.client.force_login(self.pdo)
        response = self.client.get(
            reverse('storage:document_detail', args=[other_document.pk]),
        )
        # Чужой документ не виден вовсе (существующая логика: 404).
        self.assertIn(response.status_code, (403, 404))

    def test_registry_listing_contains_own_email_document(self):
        ids = set(get_readable_documents(self.pdo).values_list('pk', flat=True))
        self.assertIn(self.document.pk, ids)
