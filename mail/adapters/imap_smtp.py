"""ImapSmtpAdapter — боевой транспорт почты К10 (Спека P2, MASTER_SPEC_3_0.md).

Сбор (IMAP): imaplib + TLS (IMAP4_SSL; порт по умолчанию 993). Продолжение
с последнего UID — watermark ``EmailAccount.last_uid``; поиск
``UID last+1:*`` (квирк RFC 3501: ответ может содержать и сам last —
фильтруется). Смена UIDVALIDITY — полная сверка с нуля: дубли отсекаются
уникальностью (email_account, message_id) в реестре (критерий P2:
«остановка сети между циклами не ломает очередь; продолжение с последнего
UID»). Лимит цикла — 100 писем (Спека P2): остаток добирается следующим
циклом по watermark, без потерь.

Отправка (SMTP): smtplib + TLS. Порт 465 — SMTP_SSL; 587 и прочие —
SMTP + STARTTLS (тестовый ящик владельца: smtp.timeweb.ru:587, решение
владельца от 02.12.2026). Отката на открытый SMTP нет: STARTTLS обязателен
для любого порта, кроме 465; ошибка STARTTLS = отказ отправки. Пустой/
некорректный адрес отсекается до SMTP.

Правило 7 Спеки: соединения создаются через фабрики ``imap_factory`` /
``smtp_factory`` (по умолчанию — imaplib/smtplib), тесты подставляют
подделки; MIME-разбор и логика тестируются на реальных RFC822-байтах.

Fail-closed: секрет ящика расшифровывается ``mail.domain.crypto``; без
ключа MAIL_SECRET_KEY соединение не открывается (MailSecretKeyError —
выше уровня адаптера, в сервисах). Секрет не попадает в исключения
и логи.
"""

from __future__ import annotations

import email as email_module
import imaplib
import logging
import smtplib
from email.header import decode_header
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from typing import Callable

from mail.domain.crypto import MailSecretKeyError, decrypt_secret
from mail.ports.mail_transport import MailConnectionError, RawAttachment, RawEmail

logger = logging.getLogger(__name__)

# Лимиты цикла (Спека P2): 100 писем за цикл; вложение — 25 МБ
# (сверх — заглушка с путём к исходному письму, письмо не теряется).
FETCH_CYCLE_LIMIT = 100
ATTACHMENT_SIZE_LIMIT = 25 * 1024 * 1024

# Аудит 2026-12-20 (M-4): пределы заголовков — max_length моделей
# (IncomingEmail/EmailAttachment). Раньше разбор не обрезал Message-ID,
# тему и имя вложения: письмо с заголовком длиннее предела роняло
# create_incoming_email (DataError), watermark замирал и ящик останавливался
# навсегда на одном «отравленном» письме.
MESSAGE_ID_MAX_LENGTH = 255
SUBJECT_MAX_LENGTH = 500
SENDER_NAME_MAX_LENGTH = 255
SENDER_EMAIL_MAX_LENGTH = 254
ATTACHMENT_NAME_MAX_LENGTH = 500


def _default_imap_factory(host: str, port: int):
    """IMAP4_SSL + TLS, таймаут 60 с (порт по умолчанию 993)."""
    return imaplib.IMAP4_SSL(host, int(port) if port else 993, timeout=60)


def _default_smtp_factory(host: str, port: int):
    """SMTP с TLS: 465 — SMTP_SSL; прочие порты — SMTP (STARTTLS дальше)."""
    port = int(port) if port else 587
    if port == 465:
        return smtplib.SMTP_SSL(host, port, timeout=60)
    return smtplib.SMTP(host, port, timeout=60)


def _decode_rfc2047(value) -> str:
    """RFC 2047 (=?koi8-r?B?…?=) и обычные заголовки → текст."""
    if value is None:
        return ''
    raw = str(value)
    try:
        decoded = ''
        for part, charset in decode_header(raw):
            if isinstance(part, bytes):
                decoded += part.decode(charset or 'utf-8', errors='replace')
            else:
                decoded += part
        return decoded
    except Exception:  # noqa: BLE001 — битый заголовок не должен ронять сбор
        return raw


def _part_text(part) -> str:
    """Текст листовой MIME-части с фолбэком кодировки (M-4).

    ``part.get_content_charset()`` возвращает то, что заявил отправитель:
    неизвестная кодировка («unknown-8bit», экзотика) роняла ``str.decode``
    с ``LookupError`` вне ``MailConnectionError`` — сбор ящика падал на
    каждом тике. Фолбэк — utf-8 с ``errors='replace'``, как в
    ``mail.domain.eml`` (P-7а).
    """
    payload = part.get_payload(decode=True)
    if payload is None:
        return ''
    charset = part.get_content_charset() or 'utf-8'
    try:
        return payload.decode(charset, errors='replace')
    except (LookupError, UnicodeError):
        return payload.decode('utf-8', errors='replace')


def _parse_message(raw_bytes: bytes) -> RawEmail:
    """RFC822-байты → RawEmail (тема, отправитель, тело, вложения).

    Вложение — любой листовой part с именем файла (walk не спускается
    внутрь multipart-контейнеров как «вложений», поэтому inline-часть
    считается один раз — чек-лист P-2 §3.1). Первые text/plain и
    text/html без имени файла становятся телом письма.
    """
    message = email_module.message_from_bytes(raw_bytes)
    subject = _decode_rfc2047(message.get('Subject'))[:SUBJECT_MAX_LENGTH]
    from_name, from_email = parseaddr(_decode_rfc2047(message.get('From')))
    from_name = from_name[:SENDER_NAME_MAX_LENGTH]
    from_email = from_email[:SENDER_EMAIL_MAX_LENGTH]
    date_value = message.get('Date')
    received_at = _parse_date(date_value)
    body_text = ''
    body_html = ''
    attachments: list[RawAttachment] = []
    for part in message.walk():
        if part.get_content_maintype() == 'multipart':
            continue  # контейнер, не лист
        filename = _decode_rfc2047(part.get_filename())[:ATTACHMENT_NAME_MAX_LENGTH]
        content_type = part.get_content_type()
        if filename:
            payload = part.get_payload(decode=True) or b''
            attachments.append(RawAttachment(
                filename=filename,
                content=payload,
                content_type=content_type,
            ))
            continue
        if content_type == 'text/plain' and not body_text:
            # Нормализация: конечный «\n», который MIME-упаковка добавляет
            # к текстовой части, в тело письма не включается.
            body_text = _part_text(part).rstrip('\r\n')
        elif content_type == 'text/html' and not body_html:
            body_html = _part_text(part).rstrip('\r\n')
    message_id = str(message.get('Message-ID') or '').strip()
    return RawEmail(
        message_id=message_id[:MESSAGE_ID_MAX_LENGTH] or '<no-id@unknown>',
        received_at=received_at,
        subject=subject,
        sender_name=from_name,
        sender_email=from_email,
        body_text=body_text,
        body_html=body_html,
        raw_bytes=raw_bytes,
        attachments=attachments,
    )


def _parse_date(value) -> 'object':
    """Date-заголовок → aware datetime; без заголовка/битый — сейчас."""
    from datetime import datetime as dt
    from email.utils import parsedate_to_datetime
    from django.utils import timezone

    if value:
        try:
            parsed = parsedate_to_datetime(str(value))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed
        except (TypeError, ValueError):
            pass
    return timezone.now()


class ImapSmtpAdapter:
    """Боевой транспорт: сбор по UID-водяному знаку, отправка через SMTP/TLS.

    Состояние последнего цикла адаптер отдаёт атрибутами
    ``last_seen_uid`` / ``last_uidvalidity`` (сервис сохраняет их в
    watermark ящика; сигнатура порта ``fetch_new/send`` не меняется).
    """

    def __init__(
        self,
        imap_factory: Callable[[str, int], object] | None = None,
        smtp_factory: Callable[[str, int], object] | None = None,
    ):
        self._imap_factory = imap_factory or _default_imap_factory
        self._smtp_factory = smtp_factory or _default_smtp_factory
        self.last_seen_uid = ''
        self.last_uidvalidity = ''

    # ── Сбор (IMAP) ────────────────────────────────────────────────────────

    def fetch_new(self, account) -> list[RawEmail]:
        """Собирает новые письма ящика (не более 100 за цикл).

        Без ключа MAIL_SECRET_KEY соединение не открывается —
        MailSecretKeyError поднимается до входа в сеть (fail-closed).
        Сетевые/аутентификационные сбои — MailConnectionError без
        секрета в сообщении.
        """
        secret = decrypt_secret(getattr(account, 'secret', '') or '')
        raws: list[RawEmail] = []
        max_uid = 0
        uidvalidity = ''
        folders = list(getattr(account, 'folder_filters', None) or []) or ['INBOX']
        connection = None
        try:
            connection = self._imap_factory(account.host, account.port)
            self._imap_login(connection, account)
            for folder in folders:
                if len(raws) >= FETCH_CYCLE_LIMIT:
                    break
                folder_uidvalidity, folder_last_uid, folder_raws = self._fetch_folder(
                    connection, account, folder,
                )
                uidvalidity = folder_uidvalidity or uidvalidity
                max_uid = max(max_uid, folder_last_uid)
                raws.extend(folder_raws)
        except MailSecretKeyError:
            raise
        except (imaplib.IMAP4.error, imaplib.IMAP4_SSL.error, OSError) as error:
            raise MailConnectionError(
                f'IMAP {account.host}:{account.port}: {type(error).__name__}: {error}',
            ) from error
        finally:
            if connection is not None:
                try:
                    connection.logout()
                except Exception:  # noqa: BLE001 — закрытие не должно маскировать ошибку
                    pass
        # P-2-fix: после смены UIDVALIDITY и пустой первой выдачи отдаём
        # явный '0', а не '' — иначе сервис сохранит новый uidvalidity,
        # но оставит старый last_uid, и письма с UID ниже старого
        # watermark больше не соберутся (пустая строка — единственный
        # признак «адаптер watermark не сообщил»).
        self.last_seen_uid = str(max_uid)
        self.last_uidvalidity = uidvalidity
        if len(raws) >= FETCH_CYCLE_LIMIT:
            logger.info(
                'IMAP %s: достигнут лимит цикла %d писем, остаток доберётся следующим циклом',
                account.host, FETCH_CYCLE_LIMIT,
            )
        return raws[:FETCH_CYCLE_LIMIT]

    def _imap_login(self, connection, account) -> None:
        """Логин IMAP; ошибка аутентификации — MailConnectionError без секрета."""
        secret = decrypt_secret(getattr(account, 'secret', '') or '')
        try:
            status, _ = connection.login(account.login, secret)
        except (imaplib.IMAP4.error, OSError) as error:
            raise MailConnectionError(
                f'IMAP-аутентификация {account.login}@{account.host} не пройдена: '
                f'{type(error).__name__}',
            ) from error
        if status != 'OK':
            raise MailConnectionError(
                f'IMAP-аутентификация {account.login}@{account.host}: статус {status}',
            )

    def _fetch_folder(self, connection, account, folder: str):
        """Один IMAP-папка: UIDVALIDITY, поиск новых UID, FETCH RFC822.

        Возвращает (uidvalidity, last_uid_папки, список RawEmail).
        Смена UIDVALIDITY — полная сверка (поиск с UID 1), дубли
        отсекает уникальность (account, message_id).
        """
        status, _ = connection.select(folder)
        if status != 'OK':
            raise MailConnectionError(f'IMAP: папка {folder} не открылась')
        _, uidvalidity_data = connection.response('UIDVALIDITY')
        uidvalidity = ''
        for item in (uidvalidity_data or []):
            if item:
                uidvalidity = item.decode('ascii', errors='replace') if isinstance(item, bytes) else str(item)
                break
        stored_uid = getattr(account, 'last_uid', '') or ''
        stored_uidvalidity = getattr(account, 'uidvalidity', '') or ''
        # Смена UIDVALIDITY → водяной знак сбрасывается (полная сверка).
        if uidvalidity and stored_uidvalidity and uidvalidity != stored_uidvalidity:
            logger.warning(
                'IMAP %s/%s: UIDVALIDITY изменился (%s → %s) — полная сверка; '
                'дубли отсекаются уникальностью message_id',
                account.host, folder, stored_uidvalidity, uidvalidity,
            )
            stored_uid = ''
        floor = int(stored_uid) if stored_uid.isdigit() else 0
        status, search_data = connection.uid('SEARCH', None, f'UID {floor + 1}:*')
        if status != 'OK':
            raise MailConnectionError(f'IMAP: поиск в папке {folder} не выполнен')
        uids: list[int] = []
        for token in ((search_data or [''])[0] or b'').split():
            # Аудит 2026-12-20 (M-4): мусорный токен в ответе SEARCH не
            # роняет цикл (ValueError до этого вылетал наружу и замирал
            # watermark) — токен пропускается, как у поллера Mailbox
            # (_parse_search_uids).
            if not token.isdigit():
                continue
            uid = int(token)
            # Квирк RFC 3501: «UID n:*» может вернуть и сам n — фильтруем.
            if uid > floor:
                uids.append(uid)
        uids = sorted(uids)[:FETCH_CYCLE_LIMIT]
        raws: list[RawEmail] = []
        for uid in uids:
            status, fetch_data = connection.uid('FETCH', str(uid), '(RFC822)')
            if status != 'OK' or not fetch_data or not isinstance(fetch_data[0], tuple):
                raise MailConnectionError(f'IMAP: письмо UID {uid} не получено')
            raw_bytes = fetch_data[0][1] or b''
            raw = _parse_message(raw_bytes)
            raw.uid = str(uid)
            raws.append(raw)
        last_uid = str(uids[-1]) if uids else stored_uid
        return uidvalidity, int(last_uid) if str(last_uid).isdigit() else 0, raws

    # ── Отправка (SMTP) ────────────────────────────────────────────────────

    def send(self, msg) -> bool:
        """Отправка исходящего письма через SMTP с TLS (465 SSL / 587 STARTTLS).

        Ошибка соединения/аутентификации/STARTTLS → False + ERROR в лог
        (без секрета; чек-лист P-2 §3.3: статус failed, повтор разрешён).
        Ключ MAIL_SECRET_KEY отсутствует → False (fail-closed), не KeyError.
        """
        addresses = self._resolve_addresses(msg)
        if not addresses:
            logger.error('SMTP-отправка %s: нет корректных адресатов — отсечено до SMTP', msg.pk)
            return False
        account = self._resolve_smtp_account(msg)
        if account is None:
            logger.error(
                'SMTP-отправка %s: в компании нет активного ящика с SMTP-реквизитами '
                '(заполните smtp_host/smtp_port у ящика)',
                msg.pk,
            )
            return False
        smtp_host = account.smtp_host
        smtp_port = int(account.smtp_port or 587)
        message = self._build_message(msg, account)
        connection = None
        try:
            secret = decrypt_secret(getattr(account, 'secret', '') or '')
            connection = self._smtp_factory(smtp_host, smtp_port)
            if smtp_port != 465:
                # STARTTLS обязателен: отката на открытый SMTP нет.
                code, _ = connection.ehlo()
                if code != 250:
                    raise smtplib.SMTPException(f'EHLO не выполнен (код {code})')
                code, _ = connection.starttls()
                if code != 220:
                    raise smtplib.SMTPException(f'STARTTLS отклонён (код {code})')
                connection.ehlo()
            connection.login(account.login, secret)
            connection.send_message(message)
            logger.info('SMTP-отправка %s: принято транспортом (%s:%s)', msg.pk, smtp_host, smtp_port)
            return True
        except MailSecretKeyError as error:
            logger.error('SMTP-отправка %s: %s', msg.pk, error)
            return False
        except (smtplib.SMTPException, OSError) as error:
            # Класс и краткое сообщение; секрет и пароль не логируются.
            logger.error(
                'SMTP-отправка %s (%s:%s): %s: %s',
                msg.pk, smtp_host, smtp_port,
                type(error).__name__, error,
            )
            return False
        finally:
            if connection is not None:
                try:
                    connection.quit()
                except Exception:  # noqa: BLE001
                    pass

    @staticmethod
    def _resolve_addresses(msg) -> list[str]:
        """To/Cc с отсечением пустых и некорректных адресов до SMTP."""
        recipients: list[str] = []
        for field_name in ('to_addresses', 'cc_addresses'):
            for address in (getattr(msg, field_name, None) or []):
                _, parsed = parseaddr(str(address))
                if '@' not in parsed:
                    continue
                recipients.append(parsed)
        return list(dict.fromkeys(recipients))

    @staticmethod
    def _resolve_smtp_account(msg):
        """Активный ящик компании с SMTP-реквизитами (первый по pk).

        OutgoingEmail не хранит ссылку на ящик (Спека P1): SMTP-реквизиты
        берутся из первого активного EmailAccount компании отправителя,
        у которого заполнен ``smtp_host`` (SMTP-сервер может отличаться
        от IMAP — смоук-тест P-2: imap.timeweb.ru:993 /
        smtp.timeweb.ru:587). Логин/секрет — те же, что у ящика.
        """
        from mail.domain.models import EmailAccount

        company = getattr(msg, 'company', None)
        if company is None:
            return None
        return (
            EmailAccount.objects
            .filter(company=company, active=True)
            .exclude(smtp_host='')
            .order_by('pk')
            .first()
        )

    @staticmethod
    def _build_message(msg, account) -> EmailMessage:
        """Конверт EmailMessage: UTF-8 тема/тело, From — ящик компании."""
        message = EmailMessage()
        message['From'] = formataddr(('', account.login))
        message['To'] = ', '.join(msg.to_addresses or [])
        if msg.cc_addresses:
            message['Cc'] = ', '.join(msg.cc_addresses)
        message['Subject'] = msg.subject or '(без темы)'
        message.set_content(msg.body_text or '')
        return message
