"""Ре-экспорт доменных моделей почтового контура (паттерн storage и
ai_checks): Django обнаруживает модели через models.py приложения,
бизнес-домен живёт в mail/domain/models.py."""

from mail.domain.models import (
    EmailAccount,
    EmailAttachment,
    EmailDocumentLink,
    EmailNumberRegistry,
    EmailTaskLink,
    IncomingEmail,
    Mailbox,
    MailTask,
    OutgoingEmail,
)

__all__ = [
    'EmailAccount',
    'IncomingEmail',
    'EmailAttachment',
    'OutgoingEmail',
    'EmailTaskLink',
    'EmailDocumentLink',
    'EmailNumberRegistry',
    'Mailbox',
    'MailTask',
]
