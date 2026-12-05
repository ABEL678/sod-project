# Адаптеры почтового контура: транспорт (NullTransport, P-2 — ImapSmtp),
# лок (RedisFetchLock, LocalFetchLock), вьюхи, маршруты, фильтры реестра.

from __future__ import annotations


def default_transport():
    """Боевой транспорт по умолчанию (P-2, Спека P2): ImapSmtpAdapter.

    Домен вызывает фабрику как fallback ``transport=None`` (аналогично
    прецеденту NullTransport в P-1); тесты подставляют тестовый адаптер
    явно (правило 7 Спеки). Импорт внутри функции — чтобы импорт пакета
    mail.adapters не тянул smtplib/imaplib в команды, где они не нужны.
    """
    from mail.adapters.imap_smtp import ImapSmtpAdapter

    return ImapSmtpAdapter()


def default_fetch_lock(account):
    """Боевой лок цикла сбора (P-2): RedisFetchLock (redis-py, TTL =
    poll_interval × 2). Тестовый адаптер — LocalFetchLock (правило 7).
    """
    from mail.adapters.redis_lock import RedisFetchLock

    return RedisFetchLock(account.pk, account.poll_interval)


def default_mailbox_transport():
    """Боевой IMAP-транспорт рабочих ящиков (P-7б): MailboxImapAdapter.

    Домен вызывает фабрику как fallback ``transport=None``; тесты
    подставляют подделку явно (правило 7 Спеки).
    """
    from mail.adapters.imap_mailbox import MailboxImapAdapter

    return MailboxImapAdapter()


def default_mailbox_lock(mailbox):
    """Боевой лок цикла поллера Mailbox (P-7б): Redis, ключ mail:poll:<id>."""
    from mail.adapters.mailbox_lock import RedisMailboxLock

    return RedisMailboxLock(mailbox.pk, mailbox.poll_interval)
