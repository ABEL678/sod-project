"""MailboxImapAdapter — IMAP-поллер рабочих ящиков сотрудников (P-7б).

Сбор: ``imaplib`` + TLS. Режим подключения — поле ``Mailbox.encryption``:
``ssl`` (IMAP4_SSL, порт по умолчанию 993) или ``starttls`` (IMAP4 +
STARTTLS). Незашифрованного режима нет — fail-closed, как у SMTP P-2.

Продолжение с последнего UID — watermark ``Mailbox.last_seen_uid``;
поиск ``UID last+1:*`` (квирк RFC 3501: ответ может содержать и сам
last — фильтруется). Смена UIDVALIDITY — полная сверка с нуля; если
первая выдача после смены пустая, адаптер явно отдаёт
``last_seen_uid='0'`` (P-7б-fix №1: сервис обязан сохранить сброс, иначе
новые письма с UID ниже старого watermark не собрались бы). Дубли
отсекает уникальный индекс (company, message_id) WHERE mailbox IS NOT
NULL (P-7а-fix). Лимит цикла — 100 писем (как у сборщика P-2), остаток
добирается следующим циклом. P-2-fix (N1): цикл дополнительно ограничен
бюджетом времени ``MAILBOX_CYCLE_TIME_BUDGET`` — при его исчерпании
выборка останавливается, watermark остаётся по последнему выбранному
письму (без потерь). P-2-fix (BODY.PEEK): тело забирается
``BODY.PEEK[]`` — флаг ``\\Seen`` в ящике сотрудника не ставится.

Разбор письма здесь НЕ выполняется: адаптер отдаёт сырые RFC822-байты,
домен разбирает их ``mail.domain.eml.parse_eml`` (требование P-7б —
переиспользовать существующий парсер, не дублировать MIME-логику).

Секрет расшифровывается ``mail.domain.crypto``; без ключа
MAIL_SECRET_KEY соединение не открывается (MailSecretKeyError —
fail-closed). Секрет не попадает в исключения и логи; тела писем и
вложения не логируются.

Тесты подставляют фабрику соединения ``imap_factory(mailbox)``
(правило 7 Спеки).
"""

from __future__ import annotations

import imaplib
import logging
import time
from typing import Callable

from django.conf import settings

from mail.domain.crypto import MailSecretKeyError, decrypt_secret
from mail.ports.mail_transport import MailConnectionError
from mail.ports.mailbox_mail import MailboxMessage

logger = logging.getLogger(__name__)

# Лимит писем за цикл — как у сборщика P-2 (осознанно одинаковый:
# остаток добирается следующим циклом по watermark, без потерь).
MAILBOX_FETCH_CYCLE_LIMIT = 100


def _imap_timeout() -> int:
    """Таймаут сети (с), настройка MAIL_IMAP_TIMEOUT (по умолчанию 60)."""
    try:
        return max(int(getattr(settings, 'MAIL_IMAP_TIMEOUT', 60) or 60), 1)
    except (TypeError, ValueError):
        return 60


def _cycle_budget() -> float:
    """Бюджет времени цикла поллера (с), MAILBOX_CYCLE_TIME_BUDGET.

    P-2-fix (N1): цикл останавливает выборку новых писем по достижении
    бюджета, остаток добирается следующим циклом (watermark — по
    последнему выбранному письму, без потерь). Это ограничивает
    worst-case цикла и позволяет держать TTL лока выше него
    (mail/adapters/mailbox_lock.py::mailbox_lock_ttl). Минимум 30 с —
    защита от нулевого/отрицательного значения.
    """
    try:
        return max(
            float(getattr(settings, 'MAILBOX_CYCLE_TIME_BUDGET', 240) or 240),
            30.0,
        )
    except (TypeError, ValueError):
        return 240.0


def _default_imap_factory(mailbox):
    """Соединение по режиму ящика: IMAP4_SSL либо IMAP4 + STARTTLS."""
    host = mailbox.host
    port = int(mailbox.port or 993)
    timeout = _imap_timeout()
    if getattr(mailbox, 'encryption', 'ssl') == 'starttls':
        connection = imaplib.IMAP4(host, port, timeout=timeout)
        try:
            connection.starttls()
        except Exception:
            # Незашифрованное соединение не используется: закрываем и
            # поднимаем ошибку выше (fail-closed).
            try:
                connection.logout()
            except Exception:  # noqa: BLE001
                pass
            raise
        return connection
    return imaplib.IMAP4_SSL(host, port, timeout=timeout)


class MailboxImapAdapter:
    """IMAP-поллер рабочего ящика: UID-водяной знак и проверка логина."""

    def __init__(self, imap_factory: Callable[[object], object] | None = None):
        self._imap_factory = imap_factory or _default_imap_factory
        self.last_seen_uid = ''
        self.last_uidvalidity = ''

    # ── Сбор ───────────────────────────────────────────────────────────────

    def fetch_new(self, mailbox) -> list[MailboxMessage]:
        """Забирает новые письма ящика (не более 100 за цикл).

        Без ключа MAIL_SECRET_KEY соединение не открывается —
        MailSecretKeyError поднимается до входа в сеть (fail-closed).
        Сетевые/аутентификационные сбои — MailConnectionError без
        секрета в сообщении.
        """
        secret = decrypt_secret(getattr(mailbox, 'secret', '') or '')
        stored_uid = int(getattr(mailbox, 'last_seen_uid', 0) or 0)
        stored_uidvalidity = getattr(mailbox, 'uidvalidity', '') or ''
        deadline = time.monotonic() + _cycle_budget()
        connection = None
        messages: list[MailboxMessage] = []
        max_uid = stored_uid
        uidvalidity = stored_uidvalidity
        try:
            connection = self._imap_factory(mailbox)
            self._login(connection, mailbox, secret)
            status, _ = connection.select('INBOX')
            if status != 'OK':
                raise MailConnectionError('IMAP: папка INBOX не открылась')
            uidvalidity = self._uidvalidity(connection) or stored_uidvalidity
            if (
                uidvalidity
                and stored_uidvalidity
                and uidvalidity != stored_uidvalidity
            ):
                # Смена UIDVALIDITY → позиция сбрасывается (полная сверка);
                # дубли отсекает индекс (company, message_id) по ящику.
                logger.warning(
                    'IMAP %s: UIDVALIDITY изменился (%s → %s) — полная '
                    'сверка ящика %s',
                    mailbox.host, stored_uidvalidity, uidvalidity, mailbox.pk,
                )
                stored_uid = 0
            max_uid = stored_uid
            uids = self._search_uids(connection, stored_uid)
            for uid in uids[:MAILBOX_FETCH_CYCLE_LIMIT]:
                if time.monotonic() >= deadline:
                    # P-2-fix (N1): цикл ограничен бюджетом времени —
                    # остаток писем доберётся следующим циклом; watermark
                    # остаётся по последнему выбранному письму (без потерь).
                    logger.info(
                        'IMAP %s: бюджет времени цикла %.0f с исчерпан, '
                        'остаток доберётся следующим циклом (ящик %s)',
                        mailbox.host, _cycle_budget(), mailbox.pk,
                    )
                    break
                messages.append(MailboxMessage(
                    uid=uid,
                    raw_bytes=self._fetch_raw(connection, uid),
                ))
                max_uid = max(max_uid, uid)
        except MailSecretKeyError:
            raise
        except MailConnectionError:
            raise
        except (imaplib.IMAP4.error, imaplib.IMAP4_SSL.error, OSError) as error:
            raise MailConnectionError(
                f'IMAP {mailbox.host}:{mailbox.port}: '
                f'{type(error).__name__}',
            ) from error
        finally:
            if connection is not None:
                try:
                    connection.logout()
                except Exception:  # noqa: BLE001 — закрытие не маскирует ошибку
                    pass
        self.last_seen_uid = str(max_uid)
        self.last_uidvalidity = uidvalidity
        if len(messages) >= MAILBOX_FETCH_CYCLE_LIMIT:
            logger.info(
                'IMAP %s: достигнут лимит цикла %d писем, остаток доберётся '
                'следующим циклом',
                mailbox.host, MAILBOX_FETCH_CYCLE_LIMIT,
            )
        return messages

    # ── Проверка подключения ──────────────────────────────────────────────

    def check_connection(self, mailbox) -> bool:
        """Синхронная проверка IMAP-логина без сбора писем.

        True — логин принят; сбой — MailConnectionError (без секрета).
        Без ключа MAIL_SECRET_KEY — MailSecretKeyError (fail-closed).
        """
        secret = decrypt_secret(getattr(mailbox, 'secret', '') or '')
        connection = None
        try:
            connection = self._imap_factory(mailbox)
            self._login(connection, mailbox, secret)
            return True
        except MailSecretKeyError:
            raise
        except MailConnectionError:
            raise
        except (imaplib.IMAP4.error, imaplib.IMAP4_SSL.error, OSError) as error:
            raise MailConnectionError(
                f'IMAP {mailbox.host}:{mailbox.port}: '
                f'{type(error).__name__}',
            ) from error
        finally:
            if connection is not None:
                try:
                    connection.logout()
                except Exception:  # noqa: BLE001
                    pass

    # ── Внутреннее ─────────────────────────────────────────────────────────

    def _login(self, connection, mailbox, secret: str) -> None:
        """Логин IMAP; ошибка аутентификации — MailConnectionError без секрета."""
        try:
            status, _ = connection.login(mailbox.login, secret)
        except (imaplib.IMAP4.error, OSError) as error:
            raise MailConnectionError(
                f'IMAP-аутентификация {mailbox.login}@{mailbox.host} '
                f'не пройдена: {type(error).__name__}',
            ) from error
        if status != 'OK':
            raise MailConnectionError(
                f'IMAP-аутентификация {mailbox.login}@{mailbox.host}: '
                f'статус {status}',
            )

    @staticmethod
    def _uidvalidity(connection) -> str:
        """UIDVALIDITY выбранной папки ('' — сервер не отдал)."""
        try:
            _, data = connection.response('UIDVALIDITY')
        except (imaplib.IMAP4.error, AttributeError):
            return ''
        for item in (data or []):
            if item:
                if isinstance(item, bytes):
                    return item.decode('ascii', errors='replace')
                return str(item)
        return ''

    @staticmethod
    def _search_uids(connection, floor: int) -> list[int]:
        """UID новых писем: «UID floor+1:*» с фильтром квирка RFC 3501."""
        status, search_data = connection.uid(
            'SEARCH', None, f'UID {floor + 1}:*',
        )
        if status != 'OK':
            raise MailConnectionError('IMAP: поиск новых писем не выполнен')
        uids: list[int] = []
        raw_tokens = ((search_data or [''])[0] or b'').split()
        for token in raw_tokens:
            try:
                uid = int(token)
            except (TypeError, ValueError):
                continue
            # «UID n:*» может вернуть и сам n — фильтруем (RFC 3501).
            if uid > floor:
                uids.append(uid)
        return sorted(uids)

    @staticmethod
    def _fetch_raw(connection, uid: int) -> bytes:
        """RFC822-байты письма по UID; ошибка — MailConnectionError.

        P-2-fix: ``BODY.PEEK[]`` вместо ``RFC822`` — письма в ящиках
        сотрудников не помечаются прочитанными (флаг ``\\Seen`` не
        ставится); содержимое при этом идентично ``RFC822``.
        """
        status, fetch_data = connection.uid(
            'FETCH', str(uid), '(BODY.PEEK[])',
        )
        if status != 'OK' or not fetch_data or not isinstance(fetch_data[0], tuple):
            raise MailConnectionError(f'IMAP: письмо UID {uid} не получено')
        return fetch_data[0][1] or b''
