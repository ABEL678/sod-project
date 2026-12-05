"""MailboxImapAdapter — IMAP-поллер рабочих ящиков сотрудников (P-7б).

Сбор: ``imaplib`` + TLS. Режим подключения — поле ``Mailbox.encryption``:
``ssl`` (IMAP4_SSL, порт по умолчанию 993) или ``starttls`` (IMAP4 +
STARTTLS). Незашифрованного режима нет — fail-closed, как у SMTP P-2.

Продолжение с последнего UID — watermark ``Mailbox.last_seen_uid``;
поиск ``UID last+1:*`` (квирк RFC 3501: ответ может содержать и сам
last — фильтруется). P-7в-fix: при ПУСТОМ watermark (первый сбор или
сброс UIDVALIDITY) полного перебора ящика нет — выполняется
``UID SEARCH SINCE <порог>``, где порог — дата подключения ящика
(``created_at``) или «сегодня минус N дней» при заданном
``MAIL_FIRST_POLL_DAYS``. Собирается только папка INBOX: «All mail»/
«Все письма» и Junk/Spam не выбираются. Смена UIDVALIDITY — сверка с
нуля (в пределах SINCE-порога); если первая выдача пустая, адаптер
явно отдаёт ``last_seen_uid='0'`` (P-7б-fix №1: сервис обязан сохранить
сброс, иначе новые письма с UID ниже старого watermark не собрались
бы). Дубли отсекает уникальный индекс (company, message_id) WHERE
mailbox IS NOT NULL (P-7а-fix). Лимит цикла — 100 писем (как у сборщика
P-2), остаток добирается следующим циклом. P-2-fix (N1): цикл
дополнительно ограничен бюджетом времени ``MAILBOX_CYCLE_TIME_BUDGET`` —
при его исчерпании выборка останавливается, watermark остаётся по
последнему выбранному письму (без потерь). P-2-fix (BODY.PEEK): тело
забирается ``BODY.PEEK[]`` — флаг ``\\Seen`` в ящике сотрудника не
ставится.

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
from datetime import date, timedelta
from typing import Callable

from django.conf import settings
from django.utils import timezone

from mail.adapters.imap_limits import cycle_budget, imap_timeout
from mail.domain.crypto import MailSecretKeyError, decrypt_secret
from mail.ports.mail_transport import MailConnectionError
from mail.ports.mailbox_mail import MailboxMessage

logger = logging.getLogger(__name__)

# Лимит писем за цикл — как у сборщика P-2 (осознанно одинаковый:
# остаток добирается следующим циклом по watermark, без потерь).
MAILBOX_FETCH_CYCLE_LIMIT = 100

# P-7в-fix №2: собираем ТОЛЬКО INBOX. «All mail»/«Все письма» и
# Junk/Spam не выбираются ни при каком режиме: рабочая переписка
# сотрудника — входящие, а спам-папка сервера не является реестром.
# INBOX — системное имя IMAP (регистронезависимое), локализация не нужна.
MAILBOX_FOLDER = 'INBOX'

# Английские сокращения месяцев для IMAP SEARCH SINCE: strftime('%b')
# зависит от локали, а протокол требует фиксированные трёхбуквенные
# имена (RFC 3501, date-time).
_IMAP_MONTHS = (
    'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
)


def _imap_search_date(value: date) -> str:
    """Дата для IMAP SEARCH SINCE: ``06-Dec-2026`` (без локали)."""
    return f'{value.day:02d}-{_IMAP_MONTHS[value.month - 1]}-{value.year:04d}'


def mailbox_first_poll_since(mailbox) -> date:
    """Порог первого сбора «без старины» (P-7в-fix №1).

    По умолчанию — дата подключения ящика (``Mailbox.created_at``,
    локальная зона проекта). Если в окружении задан
    ``MAIL_FIRST_POLL_DAYS`` > 0 — «сегодня минус N дней» (перекрывает
    дату подключения, нужно для стенда/повторного подключения).

    Порог применяется только при пустом watermark (первый цикл или
    сброс UIDVALIDITY): адаптер делает ``UID SEARCH SINCE <порог>``,
    а не полный перебор ящика.
    """
    try:
        days = int(getattr(settings, 'MAIL_FIRST_POLL_DAYS', 0) or 0)
    except (TypeError, ValueError):
        days = 0
    today = timezone.localdate()
    if days > 0:
        return today - timedelta(days=days)
    created_at = getattr(mailbox, 'created_at', None)
    if created_at is None:
        return today
    try:
        return timezone.localtime(created_at).date()
    except (AttributeError, ValueError, OverflowError):
        return created_at.date()



def _default_imap_factory(mailbox):
    """Соединение по режиму ящика: IMAP4_SSL либо IMAP4 + STARTTLS."""
    host = mailbox.host
    port = int(mailbox.port or 993)
    timeout = imap_timeout()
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
        deadline = time.monotonic() + cycle_budget()
        connection = None
        messages: list[MailboxMessage] = []
        max_uid = stored_uid
        uidvalidity = stored_uidvalidity
        try:
            connection = self._imap_factory(mailbox)
            self._login(connection, mailbox, secret)
            # P-7в-fix №2: только INBOX. «All mail»/«Все письма»,
            # Junk/Spam и прочие папки не выбираются.
            status, _ = connection.select(MAILBOX_FOLDER)
            if status != 'OK':
                raise MailConnectionError(
                    f'IMAP: папка {MAILBOX_FOLDER} не открылась',
                )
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
            if stored_uid > 0:
                # Обычный цикл: продолжение по UID-watermark.
                uids = self._search_uids(connection, stored_uid)
            else:
                # P-7в-fix №1: пустой watermark — первый сбор (или сброс
                # UIDVALIDITY). Вместо полного перебора ящика — SEARCH
                # SINCE <порог>: дата подключения ящика или
                # MAIL_FIRST_POLL_DAYS («сегодня минус N дней»).
                since = mailbox_first_poll_since(mailbox)
                logger.info(
                    'IMAP %s: первый сбор без старины, SEARCH SINCE %s '
                    '(ящик %s)',
                    mailbox.host, _imap_search_date(since), mailbox.pk,
                )
                uids = self._search_uids_since(connection, since)
            for uid in uids[:MAILBOX_FETCH_CYCLE_LIMIT]:
                if time.monotonic() >= deadline:
                    # P-2-fix (N1): цикл ограничен бюджетом времени —
                    # остаток писем доберётся следующим циклом; watermark
                    # остаётся по последнему выбранному письму (без потерь).
                    logger.info(
                        'IMAP %s: бюджет времени цикла %.0f с исчерпан, '
                        'остаток доберётся следующим циклом (ящик %s)',
                        mailbox.host, cycle_budget(), mailbox.pk,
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
    def _parse_search_uids(search_data) -> list[int]:
        """UID из ответа IMAP SEARCH (нечисловые токены пропускаются)."""
        uids: list[int] = []
        raw_tokens = ((search_data or [''])[0] or b'').split()
        for token in raw_tokens:
            try:
                uids.append(int(token))
            except (TypeError, ValueError):
                continue
        return sorted(uids)

    @classmethod
    def _search_uids(cls, connection, floor: int) -> list[int]:
        """UID новых писем: «UID floor+1:*» с фильтром квирка RFC 3501."""
        status, search_data = connection.uid(
            'SEARCH', None, f'UID {floor + 1}:*',
        )
        if status != 'OK':
            raise MailConnectionError('IMAP: поиск новых писем не выполнен')
        # «UID n:*» может вернуть и сам n — фильтруем (RFC 3501).
        return [
            uid for uid in cls._parse_search_uids(search_data)
            if uid > floor
        ]

    @classmethod
    def _search_uids_since(cls, connection, since: date) -> list[int]:
        """UID писем не старше порога: ``UID SEARCH SINCE dd-Mon-yyyy``.

        P-7в-fix №1: при пустом watermark вместо полного перебора ящика
        (``UID 1:*``) запрашиваем только письма, полученные сервером не
        раньше порога. IMAP SEARCH SINCE сравнивает внутреннюю дату
        письма (INTERNALDATE), а не заголовок Date.
        """
        criterion = f'SINCE {_imap_search_date(since)}'
        status, search_data = connection.uid('SEARCH', None, criterion)
        if status != 'OK':
            raise MailConnectionError(
                f'IMAP: поиск писем с {_imap_search_date(since)} не выполнен',
            )
        return cls._parse_search_uids(search_data)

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
