"""Разбор файла письма ``.eml`` — только stdlib (P-6a).

Границы этапа: ручной завоз письма файлом, без IMAP-поллера. Парсер
живёт в домене и не зависит от Django-вьюх; наружу отдаёт
``ParsedEmail`` — простой снимок того, что нужно реестру.

Правила:

- тело: ``text/plain`` собирается из всех plain-частей; ``text/html``
  упрощённо приводится к тексту (теги снимаются, блочные — в переводы
  строк) только если plain-части нет — иначе html сохраняется в
  ``body_html`` как есть;
- заголовки декодируются из RFC 2047 (``=UTF-8?B?...?=``);
- ``Message-ID`` — из заголовка; если его нет, генерируется стабильный
  суррогат ``<generated-<sha256>@sod.local>``: дедуп по Message-ID
  работает и для таких писем, повторный завоз того же файла не создаёт
  дубль;
- битый/нечитаемый файл — ``EmlParseError`` (подкласс ``ValueError``) с
  человекочитаемым текстом: вьюха показывает сообщение, 500 не
  возникает.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from email import policy
from email.header import decode_header
from email.parser import BytesParser
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
from html.parser import HTMLParser

from django.utils import timezone

# Максимальная длина Message-ID в модели IncomingEmail.message_id.
MESSAGE_ID_MAX_LENGTH = 255


class EmlParseError(ValueError):
    """Файл не является разбираемым письмом ``.eml``."""


@dataclass(frozen=True)
class ParsedEmail:
    """Результат разбора ``.eml`` — то, что нужно реестру писем."""

    message_id: str
    subject: str
    sender_name: str
    sender_email: str
    to_addresses: tuple[str, ...]
    cc_addresses: tuple[str, ...]
    received_at: datetime
    body_text: str
    body_html: str
    raw_bytes: bytes


class _HtmlToText(HTMLParser):
    """Упрощённое приведение HTML к тексту (без внешних зависимостей)."""

    _BLOCK_TAGS = frozenset({
        'address', 'article', 'blockquote', 'br', 'dd', 'div', 'dl', 'dt',
        'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr', 'li', 'ol', 'p', 'pre',
        'section', 'table', 'td', 'th', 'tr', 'ul',
    })
    _SKIP_TAGS = frozenset({'script', 'style'})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._chunks: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP_TAGS:
            self._skip_depth += 1
        elif tag in self._BLOCK_TAGS:
            self._chunks.append('\n')

    def handle_endtag(self, tag):
        if tag in self._SKIP_TAGS:
            self._skip_depth = max(self._skip_depth - 1, 0)
        elif tag in self._BLOCK_TAGS:
            self._chunks.append('\n')

    def handle_data(self, data):
        if not self._skip_depth:
            self._chunks.append(data)

    def text(self) -> str:
        return ''.join(self._chunks)


def html_to_text(html: str) -> str:
    """HTML → плоский текст: теги сняты, пустые строки убраны."""
    if not html:
        return ''
    parser = _HtmlToText()
    try:
        parser.feed(html)
        parser.close()
        raw = parser.text()
    except Exception:  # noqa: BLE001 — битая разметка: грубое снятие тегов
        raw = re.sub(r'<[^>]+>', ' ', html)
    raw = raw.replace('\xa0', ' ')
    lines = [
        re.sub(r'[ \t]+', ' ', line).strip()
        for line in raw.splitlines()
    ]
    return '\n'.join(line for line in lines if line).strip()


def _decode_header(value) -> str:
    """Декодирование MIME-заголовка (RFC 2047) с устойчивым фолбэком."""
    if not value:
        return ''
    text = str(value)
    try:
        chunks = decode_header(text)
    except Exception:  # noqa: BLE001 — «сырой» заголовок лучше, чем падение
        return text.strip()
    decoded: list[str] = []
    for chunk, charset in chunks:
        if isinstance(chunk, bytes):
            try:
                decoded.append(chunk.decode(charset or 'utf-8', errors='replace'))
            except LookupError:
                decoded.append(chunk.decode('utf-8', errors='replace'))
        else:
            decoded.append(chunk)
    return ''.join(decoded).strip()


def _part_text(part) -> str:
    """Текст части письма с устойчивым декодированием кодировки."""
    payload = None
    try:
        payload = part.get_payload(decode=True)
    except Exception:  # noqa: BLE001 — битая кодировка части
        payload = None
    if payload is None:
        value = part.get_payload()
        return value if isinstance(value, str) else ''
    charset = part.get_content_charset() or 'utf-8'
    try:
        return payload.decode(charset, errors='replace')
    except LookupError:
        return payload.decode('utf-8', errors='replace')


def _addresses(message, header: str) -> tuple[str, ...]:
    """Адреса из заголовка (To/Cc) — без имён, в нижнем регистре."""
    values = message.get_all(header, [])
    if not values:
        return ()
    result: list[str] = []
    for _name, address in getaddresses([str(value) for value in values]):
        address = (address or '').strip().lower()
        if address and '@' in address and address not in result:
            result.append(address)
    return tuple(result)


def _received_at(message) -> datetime:
    """Дата письма из заголовка Date; без/битая — время приёма (now)."""
    raw = message.get('Date')
    if raw:
        try:
            parsed = parsedate_to_datetime(str(raw))
        except (TypeError, ValueError, IndexError):
            parsed = None
        if parsed is not None:
            if timezone.is_naive(parsed):
                try:
                    parsed = timezone.make_aware(
                        parsed, timezone.get_current_timezone(),
                    )
                except (ValueError, OverflowError):
                    parsed = None
            if parsed is not None:
                return parsed
    return timezone.now()


def parse_eml(data: bytes) -> ParsedEmail:
    """Разбирает байты ``.eml``; битый файл — ``EmlParseError``.

    «Похожесть на письмо» проверяется по наличию хотя бы одного
    стандартного заголовка (From/To/Cc/Subject/Date/Message-ID): файл
    произвольного формата (PDF, картинка, мусор) отвергается понятной
    ошибкой, а не превращается в письмо из случайных байтов.
    """
    if not data or not bytes(data).strip():
        raise EmlParseError(
            'Файл пуст. Ожидается письмо в формате .eml (RFC 822).',
        )
    raw_bytes = bytes(data)
    try:
        message = BytesParser(policy=policy.default).parsebytes(raw_bytes)
    except Exception:  # noqa: BLE001 — наружу только понятный текст
        raise EmlParseError(
            'Не удалось разобрать файл как письмо .eml. '
            'Проверьте, что это исходное сообщение электронной почты.',
        ) from None

    known_headers = ('From', 'To', 'Cc', 'Subject', 'Date', 'Message-ID')
    if not any(message.get(header) for header in known_headers):
        raise EmlParseError(
            'Файл не похож на письмо .eml: нет ни одного стандартного '
            'заголовка (From/To/Subject/Date/Message-ID).',
        )

    plain_parts: list[str] = []
    html_parts: list[str] = []
    for part in message.walk():
        if part.is_multipart():
            continue
        if (part.get_content_disposition() or '') == 'attachment':
            continue
        content_type = part.get_content_type()
        if content_type == 'text/plain':
            plain_parts.append(_part_text(part))
        elif content_type == 'text/html':
            html_parts.append(_part_text(part))

    body_text = '\n'.join(part for part in plain_parts if part).strip()
    body_html = '\n'.join(part for part in html_parts if part).strip()
    if not body_text and body_html:
        body_text = html_to_text(body_html)

    message_id = _decode_header(message.get('Message-ID')).strip()
    if not message_id:
        digest = hashlib.sha256(raw_bytes).hexdigest()[:32]
        message_id = f'<generated-{digest}@sod.local>'
    message_id = message_id[:MESSAGE_ID_MAX_LENGTH]

    sender_name, sender_email = parseaddr(
        _decode_header(message.get('From')),
    )

    return ParsedEmail(
        message_id=message_id,
        subject=_decode_header(message.get('Subject'))[:500],
        sender_name=(sender_name or '').strip()[:255],
        sender_email=(sender_email or '').strip().lower()[:254],
        to_addresses=_addresses(message, 'To'),
        cc_addresses=_addresses(message, 'Cc'),
        received_at=_received_at(message),
        body_text=body_text,
        body_html=body_html,
        raw_bytes=raw_bytes,
    )
