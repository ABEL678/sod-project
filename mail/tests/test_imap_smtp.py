"""P-2: ImapSmtpAdapter — MIME-разбор, IMAP-цикл с watermark,
SMTP/TLS (587 STARTTLS и 465 SSL), fail-closed и отсечение адресов.

Правило 7 Спеки: соединения — через фабрики, тесты подставляют
подделки (FakeImap/FakeSmtp); MIME-разбор — на реальных RFC822-байтах.
"""

from datetime import date
from email.message import EmailMessage
from email.utils import formataddr
from unittest import mock

import imaplib
import smtplib

from django.test import override_settings

from mail.adapters.imap_smtp import ImapSmtpAdapter, _parse_message
from mail.ports.mail_transport import MailConnectionError, MailTransport
from mail.domain.services import (
    create_outgoing_email,
    fetch_mail_account,
    send_outgoing_email,
)

from mail.tests.base import MailTestBase


def build_rfc822(
    subject='Тема письма',
    body='Текст письма',
    html=None,
    attachments=(),
    message_id='<mid-1@example.ru>',
    from_name='Иван Заказчиков',
    from_addr='zakaz@example.ru',
) -> bytes:
    """Собирает RFC822-байты: русская тема (RFC 2047 автоматически),
    text/plain (+ text/html альтернатива), вложения (опционально inline-CID)."""
    message = EmailMessage()
    message['From'] = formataddr((from_name, from_addr))
    message['To'] = 'inbox@stream-cad.ru'
    message['Subject'] = subject
    message['Message-ID'] = message_id
    message.set_content(body)
    if html:
        message.add_alternative(html, subtype='html')
    for item in attachments:
        if item.get('cid'):
            message.add_attachment(
                item['content'], maintype=item['maintype'], subtype=item['subtype'],
                filename=item['filename'], cid=item['cid'],
            )
        else:
            message.add_attachment(
                item['content'], maintype=item['maintype'], subtype=item['subtype'],
                filename=item['filename'],
            )
    return message.as_bytes()


class FakeImap:
    """Подделка imaplib-соединения: папки → {uid: bytes}.

    ``dates`` — необязательная карта uid → datetime/date внутренней даты
    письма (P-7в-fix: IMAP SEARCH SINCE). Если карта не задана, SINCE
    считает все письма подходящими (старые тесты P-2/P-7б).
    """

    def __init__(self, store=None, uidvalidity='42', fail_login=False,
                 dates=None):
        self.store = store or {'INBOX': {}}
        self.uidvalidity = uidvalidity
        self.fail_login = fail_login
        self.dates = dict(dates or {})
        self.selected = None
        self.searches: list[str] = []
        self.logout_called = False
        # P-2-fix: серверная модель флага \Seen — RFC822 ставит его,
        # BODY.PEEK[] — нет (тест «письма не помечаются прочитанными»).
        self.seen: set[int] = set()
        self.fetch_specs: list[str] = []

    def login(self, login_name, secret):
        if self.fail_login:
            raise imaplib.IMAP4.error('LOGIN failed (credentials rejected)')
        return ('OK', [b'Logged in'])

    def select(self, folder):
        self.selected = folder
        return ('OK', [b'0'])

    def response(self, name):
        if name == 'UIDVALIDITY':
            return ('UIDVALIDITY', [self.uidvalidity.encode('ascii')])
        return (None, [None])

    def uid(self, command, *args):
        if command == 'SEARCH':
            criterion = args[1]
            # P-7в-fix: первый сбор — «SINCE dd-Mon-yyyy», обычный —
            # «UID n:*» (квирк RFC 3501: при пустом ответе — наибольший UID).
            if criterion.upper().startswith('SINCE '):
                # Формат dd-Mon-yyyy; месяц разбираем вручную, чтобы
                # тест не зависел от локали (strptime('%b') локален).
                day, month_name, year = criterion.split(None, 1)[1].split('-')
                months = {
                    name: index
                    for index, name in enumerate(
                        ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
                         'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'),
                        start=1,
                    )
                }
                since = date(
                    int(year), months[month_name], int(day),
                )
                uids = sorted(
                    uid for uid in self.store[self.selected]
                    if uid not in self.dates
                    or self.dates[uid].date() >= since
                )
            else:
                tokens = criterion.split()
                floor_plus = int(tokens[1].rstrip(':*'))
                uids = sorted(self.store[self.selected])
                uids = [uid for uid in uids if uid >= floor_plus] or (
                    [uids[-1]] if uids else []
                )
            self.searches.append(criterion)
            return ('OK', [' '.join(str(u) for u in uids).encode('ascii')])
        if command == 'FETCH':
            uid = int(args[0])
            spec = args[1] if len(args) > 1 else ''
            raw = self.store[self.selected][uid]
            self.fetch_specs.append(spec)
            if 'PEEK' not in str(spec).upper():
                # RFC822 (и BODY[]) помечают письмо прочитанным; BODY.PEEK[] — нет.
                self.seen.add(uid)
            item = 'BODY[]' if 'PEEK' in str(spec).upper() else 'RFC822'
            header = f'{uid} ({item} {{{len(raw)}}}'.encode('ascii')
            return ('OK', [(header, raw), b')'])
        raise AssertionError(f'неподдерживаемая команда {command}')

    def logout(self):
        self.logout_called = True
        return ('BYE', [b''])


class FakeSmtp:
    """Подделка smtplib-соединения (SSL/STARTTLS по решению адаптера)."""

    def __init__(self, fail_login=False):
        self.fail_login = fail_login
        self.ehlo_called = False
        self.starttls_called = False
        self.logged_in = False
        self.sent: list[EmailMessage] = []
        self.quit_called = False

    def ehlo(self):
        self.ehlo_called = True
        return (250, b'OK')

    def starttls(self):
        self.starttls_called = True
        return (220, b'Ready to start TLS')

    def login(self, login_name, secret):
        if self.fail_login:
            raise smtplib.SMTPAuthenticationError(535, b'Authentication failed')
        self.logged_in = True
        return (235, b'Accepted')

    def send_message(self, message):
        self.sent.append(message)
        return {}

    def quit(self):
        self.quit_called = True
        return (221, b'Bye')


class ParseMessageTests(MailTestBase):
    """MIME-разбор RFC822 → RawEmail (без сети)."""

    def test_russian_subject_and_addresses_decoded(self):
        raw = _parse_message(build_rfc822(
            subject='Запрос ГПЗУ по объекту',
            message_id='<mid-rus@example.ru>',
        ))
        self.assertEqual(raw.subject, 'Запрос ГПЗУ по объекту')
        self.assertEqual(raw.sender_email, 'zakaz@example.ru')
        self.assertEqual(raw.sender_name, 'Иван Заказчиков')
        self.assertEqual(raw.message_id, '<mid-rus@example.ru>')
        self.assertEqual(raw.body_text, 'Текст письма')

    def test_text_and_html_alternatives(self):
        raw = _parse_message(build_rfc822(html='<p>HTML-версия</p>'))
        self.assertEqual(raw.body_text, 'Текст письма')
        self.assertEqual(raw.body_html, '<p>HTML-версия</p>')

    def test_attachments_extracted_with_content(self):
        raw = _parse_message(build_rfc822(attachments=[
            {'filename': 'gpzu_scan.pdf', 'content': b'%PDF-1.4 scan', 'maintype': 'application', 'subtype': 'pdf'},
            {'filename': 'табличка.xlsx', 'content': b'XLSX-bytes', 'maintype': 'application', 'subtype': 'octet-stream'},
        ]))
        self.assertEqual([a.filename for a in raw.attachments], ['gpzu_scan.pdf', 'табличка.xlsx'])
        self.assertEqual(raw.attachments[0].content, b'%PDF-1.4 scan')
        self.assertEqual(raw.attachments[0].content_type, 'application/pdf')

    def test_inline_image_not_doubled(self):
        """Inline-картинка (CID) — одно вложение + HTML-тело (чек-лист §3.1)."""
        raw = _parse_message(build_rfc822(
            html='<p>Схема: <img src="cid:scheme@example"></p>',
            attachments=[{
                'filename': 'scheme.png', 'content': b'PNG-bytes',
                'maintype': 'image', 'subtype': 'png', 'cid': 'scheme@example',
            }],
        ))
        self.assertEqual(len(raw.attachments), 1)
        self.assertEqual(raw.attachments[0].filename, 'scheme.png')
        self.assertTrue(raw.body_html)

    def test_broken_message_id_falls_back(self):
        message = EmailMessage()
        message.set_content('x')
        message['Subject'] = 'без ID'
        raw = _parse_message(message.as_bytes())
        self.assertTrue(raw.message_id)  # не пусто — сбор не падает


class ImapFetchTests(MailTestBase):
    """IMAP-цикл: watermark, лимит цикла, UIDVALIDITY, ошибки."""

    def _adapter(self, imap_fake, smtp_fake=None):
        return ImapSmtpAdapter(
            imap_factory=lambda host, port: imap_fake,
            smtp_factory=lambda host, port: smtp_fake or FakeSmtp(),
        )

    def test_continues_from_last_uid(self):
        """Продолжение с последнего UID (критерий P2) без дублей."""
        store = {
            'INBOX': {
                uid: build_rfc822(
                    subject=f'Письмо {uid}', message_id=f'<mid-{uid}@example.ru>',
                )
                for uid in range(1, 9)
            },
        }
        self.account.last_uid = '5'
        self.account.uidvalidity = '42'
        self.account.save()
        imap_fake = FakeImap(store)
        adapter = self._adapter(imap_fake)
        raws = adapter.fetch_new(self.account)
        self.assertEqual([int(raw.uid) for raw in raws], [6, 7, 8])
        self.assertEqual(adapter.last_seen_uid, '8')
        # Поиск шёл от watermark 5+1.
        self.assertEqual(imap_fake.searches, ['UID 6:*'])

    def test_cycle_limit_100_and_catch_up(self):
        """150 писем: первый цикл — 100, второй — 50, потерь нет."""
        store = {
            'INBOX': {
                uid: build_rfc822(
                    subject=f'Письмо {uid}', message_id=f'<mid-{uid}@example.ru>',
                )
                for uid in range(1, 151)
            },
        }
        adapter = self._adapter(FakeImap(store))
        first = adapter.fetch_new(self.account)
        self.assertEqual(len(first), 100)
        self.assertEqual(adapter.last_seen_uid, '100')
        # Watermark сохраняется сервисом — имитируем второй цикл.
        self.account.last_uid = adapter.last_seen_uid
        self.account.save()
        second = adapter.fetch_new(self.account)
        self.assertEqual(len(second), 50)
        all_ids = [raw.message_id for raw in first + second]
        self.assertEqual(len(set(all_ids)), 150)

    def test_uidvalidity_change_forces_full_resync(self):
        """Смена UIDVALIDITY — полная сверка; дублей нет на уровне сервиса."""
        store = {
            'INBOX': {
                uid: build_rfc822(message_id=f'<mid-{uid}@example.ru>')
                for uid in (5, 6, 7)
            },
        }
        self.account.last_uid = '5'
        self.account.uidvalidity = '42'
        self.account.save()
        imap_fake = FakeImap(store, uidvalidity='43')  # ящик пересоздан
        adapter = self._adapter(imap_fake)
        raws = adapter.fetch_new(self.account)
        # После сброса watermark — legacy-сверка «UID 1:*».
        # P-2 остаётся на legacy-семантике по решению владельца (А1);
        # контракт SINCE — только для поллера P-7в (docs/PROGRESS.md,
        # запись «решение владельца А1: P-2 остаётся на legacy-семантике»).
        self.assertEqual(imap_fake.searches[0], 'UID 1:*')
        self.assertEqual([int(raw.uid) for raw in raws], [5, 6, 7])
        self.assertEqual(adapter.last_uidvalidity, '43')

    def test_empty_after_uidvalidity_change_resets_watermark(self):
        """P-2-fix: пустая выдача после смены UIDVALIDITY даёт last_uid='0'.

        Интеграция «адаптер → сервис → БД»: ящик с watermark 500 и
        UIDVALIDITY 42, сервер отдаёт UIDVALIDITY=99 и пустой INBOX —
        в БД должно остаться 99/0; следующий цикл собирает UID 1 (< 500).
        """
        fake = FakeImap(store={'INBOX': {}}, uidvalidity='99')
        self.account.last_uid = '500'
        self.account.uidvalidity = '42'
        self.account.save(update_fields=['last_uid', 'uidvalidity'])
        adapter = self._adapter(fake)

        report = fetch_mail_account(self.account.pk, transport=adapter)
        self.assertFalse(report['failed'])
        self.account.refresh_from_db()
        self.assertEqual(self.account.uidvalidity, '99')
        self.assertEqual(self.account.last_uid, '0')
        self.assertEqual(adapter.last_seen_uid, '0')

        # В пересозданном ящике появилось письмо с UID 1 (< старого 500).
        fake.store['INBOX'][1] = build_rfc822(
            subject='После смены UIDVALIDITY',
            message_id='<p2-after-reset@example.ru>',
        )
        report = fetch_mail_account(self.account.pk, transport=adapter)
        self.assertEqual(report['created'], 1)
        self.account.refresh_from_db()
        self.assertEqual(self.account.last_uid, '1')
        # Пустой watermark → legacy-поиск «UID 1:*» (водяной знак сброшен в '0').
        # P-2 остаётся на legacy-семантике по решению владельца (А1);
        # контракт SINCE — только для поллера P-7в (docs/PROGRESS.md,
        # запись «решение владельца А1: P-2 остаётся на legacy-семантике»).
        self.assertEqual(fake.searches[-1], 'UID 1:*')

    def test_p2_adapter_uses_rfc822_and_marks_seen(self):
        """F-6/P-2-fix-2: legacy P-2 остаётся на RFC822 и ставит \\Seen.

        Осознанное различие с Mailbox-поллером (там BODY.PEEK[]): тест
        фиксирует контракт, чтобы правка PEEK не «утекла» в P-2.
        """
        raw = build_rfc822(
            subject='P-2 RFC822', message_id='<p2-rfc822@example.ru>',
        )
        fake = FakeImap(store={'INBOX': {5: raw}}, uidvalidity='42')
        adapter = self._adapter(fake)

        raws = adapter.fetch_new(self.account)
        self.assertEqual([raw.uid for raw in raws], ['5'])
        self.assertEqual(fake.fetch_specs, ['(RFC822)'])
        # RFC822 ставит \Seen (PEEK — нет; см. test_p7b_adapter).
        self.assertEqual(fake.seen, {5})

    def test_folder_filters_respected(self):
        store = {
            'INBOX': {1: build_rfc822(message_id='<mid-inbox@example.ru>')},
            'Заказчики': {1: build_rfc822(message_id='<mid-ord@example.ru>')},
        }
        self.account.folder_filters = ['Заказчики']
        self.account.save()
        adapter = self._adapter(FakeImap(store))
        raws = adapter.fetch_new(self.account)
        self.assertEqual([raw.message_id for raw in raws], ['<mid-ord@example.ru>'])

    def test_login_failure_is_safe_error(self):
        adapter = self._adapter(FakeImap(fail_login=True))
        with self.assertRaises(MailConnectionError) as ctx:
            adapter.fetch_new(self.account)
        message = str(ctx.exception)
        self.assertIn('IMAP-аутентификация', message)
        # Секрет (и даже его шифротокен) в сообщении отсутствуют.
        self.assertNotIn('s3cret', message)
        self.assertNotIn('gAAAAA', message)

    def test_missing_key_fails_closed_before_connect(self):
        """Без ключа MAIL_SECRET_KEY соединение не открывается."""
        factory = mock.Mock()
        adapter = ImapSmtpAdapter(imap_factory=factory)
        with override_settings(MAIL_SECRET_KEY=''):
            with self.assertRaises(Exception) as ctx:
                adapter.fetch_new(self.account)
        self.assertIn('MAIL_SECRET_KEY', str(ctx.exception))
        factory.assert_not_called()

    def test_adapter_satisfies_port_protocol(self):
        # Приёмка D4: проверка против порта, а не object.
        self.assertIsInstance(ImapSmtpAdapter(), MailTransport)


class SmtpSendTests(MailTestBase):
    """SMTP-отправка: 587 STARTTLS, 465 SSL, ошибки, отсечение адресов."""

    def _outgoing(self, to=('zakaz@example.ru',)):
        return create_outgoing_email(
            self.gip, 'Re: запрос ГПЗУ',
            to_addresses=list(to),
            cc_addresses=['copy@example.ru'],
            body_text='Направляем ответ по запросу…',
        )

    def _send(self, smtp_fake, msg, account=None):
        adapter = ImapSmtpAdapter(
            imap_factory=lambda host, port: FakeImap(),
            smtp_factory=lambda host, port: smtp_fake,
        )
        return adapter.send(msg)

    def test_send_587_requires_starttls(self):
        """Порт 587: STARTTLS обязателен, отката на открытый SMTP нет."""
        smtp_fake = FakeSmtp()
        msg = self._outgoing()
        self.assertTrue(self._send(smtp_fake, msg))
        self.assertTrue(smtp_fake.ehlo_called)
        self.assertTrue(smtp_fake.starttls_called)
        self.assertTrue(smtp_fake.logged_in)
        self.assertEqual(len(smtp_fake.sent), 1)
        self.assertTrue(smtp_fake.quit_called)
        # Конверт: тема/получатели/тело сохранены, From — ящик компании.
        sent = smtp_fake.sent[0]
        self.assertIn('Re: запрос ГПЗУ', str(sent['Subject']))
        self.assertIn('zakaz@example.ru', str(sent['To']))
        self.assertIn('copy@example.ru', str(sent['Cc']))
        self.assertEqual(sent['From'], self.account.login)

    def test_send_465_uses_smtp_ssl_without_starttls(self):
        smtp_fake = FakeSmtp()
        msg = self._outgoing()
        self.account.smtp_port = 465
        self.account.save()
        self.assertTrue(self._send(smtp_fake, msg))
        self.assertFalse(smtp_fake.starttls_called)
        self.assertTrue(smtp_fake.logged_in)

    def test_send_without_smtp_host_is_refused(self):
        """Ящик без SMTP-реквизитов — только сбор; отправка отказом."""
        smtp_fake = FakeSmtp()
        msg = self._outgoing()
        self.account.smtp_host = ''
        self.account.save()
        with self.assertLogs('mail.adapters.imap_smtp', level='ERROR') as logs:
            self.assertFalse(self._send(smtp_fake, msg))
        self.assertIn('smtp_host', '\n'.join(logs.output))
        self.assertEqual(smtp_fake.sent, [])

    def test_invalid_address_cut_before_smtp(self):
        """Пустой/некорректный адрес отсекается до SMTP (чек-лист §3.3).
        Сервис валидирует адреса при создании, поэтому некорректный
        адрес подставляется в готовый черновик (защита адаптера)."""
        smtp_fake = FakeSmtp()
        msg = create_outgoing_email(
            self.gip, 'Тема', to_addresses=['zakaz@example.ru'],
        )
        msg.to_addresses = ['not-an-address']
        self.assertFalse(self._send(smtp_fake, msg))
        self.assertFalse(smtp_fake.logged_in)
        self.assertEqual(smtp_fake.sent, [])

    def test_auth_failure_returns_false_and_hides_secret(self):
        smtp_fake = FakeSmtp(fail_login=True)
        msg = self._outgoing()
        with self.assertLogs('mail.adapters.imap_smtp', level='ERROR') as logs:
            self.assertFalse(self._send(smtp_fake, msg))
        joined = '\n'.join(logs.output)
        self.assertNotIn('s3cret', joined)
        self.assertNotIn('gAAAAA', joined)
        self.assertFalse(smtp_fake.logged_in)

    def test_missing_key_returns_false(self):
        """Fail-closed: без ключа отправка не выполняется (False, не KeyError)."""
        smtp_fake = FakeSmtp()
        msg = self._outgoing()
        with override_settings(MAIL_SECRET_KEY=''):
            self.assertFalse(self._send(smtp_fake, msg))
        smtp_fake.ehlo_called = False
        self.assertEqual(smtp_fake.sent, [])

    def test_send_outgoing_email_defaults_to_real_adapter(self):
        """send_outgoing_email без транспорта берёт боевой адаптер (P-2):
        ошибка аутентификации SMTP → статус failed, номер не израсходован.
        Сетевая фабрика подменена подделкой (правило 7) — тест офлайн."""
        msg = self._outgoing()
        with mock.patch(
            'mail.adapters.imap_smtp._default_smtp_factory',
            return_value=FakeSmtp(fail_login=True),
        ):
            sent = send_outgoing_email(self.gip, msg.pk)  # transport=None
        self.assertEqual(sent.status, 'failed')
        self.assertEqual(sent.registered_no, '')
