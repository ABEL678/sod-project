# Порты почтового контура. Стиль — по образцу storage/ports/file_storage.py:
# runtime_checkable Protocol, домен не знает конкретных адаптеров.
from mail.ports.mail_transport import MailTransport, RawAttachment, RawEmail

__all__ = ['MailTransport', 'RawEmail', 'RawAttachment']
