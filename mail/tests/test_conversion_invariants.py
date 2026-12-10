"""Инварианты конвертации P-3: исходные файлы письма не изменяются.

Зарегистрированный документ создаётся из вложений через ``upload_document``
(единственная точка создания версий ядра). Конвертация читает файлы письма,
но не перемещает и не перезаписывает их: байты, SHA-256, имена и число
вложений письма до и после регистрации идентичны.
"""

from __future__ import annotations

import hashlib

from mail.domain.models import IncomingEmail
from mail.domain.services import register_email_document
from mail.ports.mail_transport import RawAttachment
from mail.tests.base import MailTestBase
from storage.domain.models import Document


class RegisterDocumentPreservesEmailFilesTests(MailTestBase):
    """«Зарегистрировать документ» не трогает файлы исходного письма."""

    def setUp(self):
        super().setUp()
        self.email, _ = self._create_email(
            'mid-reg-doc-bytes@example.ru',
            attachments=[
                RawAttachment('запрос.pdf', b'%PDF-1.4 original-request'),
                RawAttachment('приложение.pdf', b'%PDF-1.4 original-appendix'),
            ],
        )

    @staticmethod
    def _file_bytes(attachment) -> bytes:
        """Байты файла вложения из хранилища (без учёта позиции FieldFile)."""
        with attachment.file.storage.open(attachment.file.name, 'rb') as handle:
            return handle.read()

    def _fingerprint(self):
        """(pk, имя, размер, sha256, путь в хранилище, байты) по вложениям."""
        return [
            (
                attachment.pk,
                attachment.filename,
                attachment.size,
                attachment.sha256,
                attachment.file.name,
                self._file_bytes(attachment),
            )
            for attachment in self.email.attachments.order_by('pk')
        ]

    def test_register_document_keeps_email_attachments_byte_identical(self):
        before = self._fingerprint()
        original_pks = [row[0] for row in before]

        document, email = register_email_document(
            self.mail_operator, self.email.pk, section_id=self.section.pk,
            name='Входящий пакет от заказчика',
        )

        # Путь конвертации реально выполнен: один документ, две версии,
        # связь письмо ↔ документ и статус registered.
        self.assertIsInstance(document, Document)
        self.assertEqual(document.versions.count(), 2)
        self.assertTrue(
            email.document_links.filter(document=document).exists(),
        )
        email.refresh_from_db()
        self.assertEqual(email.status, IncomingEmail.Status.REGISTERED)

        after = self._fingerprint()
        self.assertEqual(before, after)
        # Явно: те же строки вложений, файлы не пересозданы и не переименованы.
        self.assertEqual([row[0] for row in after], original_pks)
        for _, _, size, sha256, _, content in after:
            self.assertEqual(len(content), size)
            self.assertEqual(hashlib.sha256(content).hexdigest(), sha256)

        # Версии документа содержат копии тех же байтов — регистрация не
        # «съедает» и не подменяет исходные файлы письма.
        version_bytes = {
            version.file.read()
            for version in document.versions.order_by('pk')
        }
        self.assertEqual(
            version_bytes,
            {row[5] for row in before},
        )
