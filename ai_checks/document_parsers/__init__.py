"""Детерминированные парсеры документов (S-18a; FR-14, FR-5).

Назначение и контракт для будущего сборщика S-15
================================================
Модуль только читает файл и возвращает текст с привязкой к месту. Он не
вызывает LLM/RAG, не ходит в сеть, не пишет в БД и не исполняет формулы,
макросы, внешние ссылки. OCR не выполняется (это S-18b): поле
``ocr_confidence`` всегда ``None``, выдуманных уровней уверенности нет.

Точка входа — ``parse_document(source, *, filename=None, mime_type=None)``:

* ``source`` — путь (``str``/``Path``), ``bytes``/``bytearray``/``memoryview``
  или бинарный file-like объект;
* формат определяется по содержимому (сигнатура PDF / состав ZIP), имя файла
  и MIME — подсказки: при явном расхождении с содержимым выбрасывается
  ``FormatMismatchError``.

Результат — ``ExtractedDocument`` (frozen dataclass):

* ``format`` — ``'pdf'`` | ``'docx'`` | ``'xlsx'``;
* ``status`` — ``ParseStatus.OK`` либо ``ParseStatus.INSUFFICIENT_DATA``
  (текста нет: скан/PDF без текстового слоя, пустой DOCX/XLSX);
* ``reason_code`` — ``'no_text_layer'`` (PDF без текста), ``'no_text'``
  (DOCX/XLSX без текста), ``'no_pages'`` (PDF из 0 страниц); иначе ``None``;
* ``metadata`` — ``DocumentMetadata``: формат, имя файла, MIME, размер,
  sha256, число страниц PDF / листов XLSX (для DOCX ``page_count=None``);
* ``pages`` — ``DocumentPage(number, text, has_text, ocr_confidence=None)``:
  для PDF — все страницы по порядку (нумерация с 1); для DOCX — только если
  в файле есть явные/сохранённые Word разрывы страниц; для XLSX — пусто;
* ``sections`` — ``DocumentSection``: только DOCX, деление по заголовкам
  (``Heading N`` / ``outlineLvl``); ``blocks`` — абзацы и таблицы в порядке
  документа, ``order`` с 0, ``rows`` таблицы — кортеж строк из кортежей
  текстов ячеек, ``text`` таблицы — строки через ``'\\n'``, ячейки через
  ``'\\t'``; ``page`` блока — номер страницы по разрывам либо ``None``
  («нет данных»); ``page_from``/``page_to`` секции — по её блокам;
* ``sheets`` — ``DocumentSheet``: только XLSX, листы в порядке книги;
  ``rows`` — только непустые строки в порядке возрастания номера, ячейки —
  непустые, в порядке возрастания столбца, номера строк/столбцов с 1,
  ``coordinate`` — вида ``'B3'``, ``value`` — строка, ``value_type`` —
  ``'string'|'number'|'boolean'|'date'|'datetime'|'time'|'duration'|'error'``;
  формулы не вычисляются: берётся закэшированное значение (data_only), без
  кэша ячейка считается пустой;
* ``ocr_confidence`` — всегда ``None`` (S-18a).

Ошибки (все — подклассы ``DocumentParseError``): ``DocumentReadError``,
``DocumentTooLargeError``, ``UnsupportedFormatError``, ``FormatMismatchError``,
``EmptyDocumentError``, ``CorruptDocumentError``, ``EncryptedDocumentError``,
``UnsafeDocumentError``. Отказ по отсутствию текста — не исключение, а
``status=INSUFFICIENT_DATA``; ``require_text(result)`` превращает его в
``InsufficientTextError`` для вызывающих, которым нужен только успешный текст.

Ограничения: DOCX — только тело документа; блоковые обёртки ``w:sdt``
(content control/оглавление Word, через ``w:sdtContent``), ``w:customXml`` и
``w:smartTag`` разворачиваются рекурсивно (порядок абзацев/таблиц сохраняется,
включая содержимое ячеек); колонтитулы, сноски, надписи, вложенные таблицы не
обходятся. Нумерация страниц только по маркерам разрывов
(``w:br type=page``, ``w:pageBreakBefore``, ``w:lastRenderedPageBreak``); без
разрывов ``pages=()``, ``page=None``; ``reason_code='no_pages'`` — только для
PDF из 0 страниц, для DOCX без текста — ``'no_text'``. XLSX — только
worksheet-листы (диаграммы не представлены), без вычисления формул. Сканы и
изображения без текстового слоя не распознаются — явный ``INSUFFICIENT_DATA``.
Зашифрованный OOXML (OLE/CFB-контейнер ``EncryptedPackage``) даёт
``EncryptedDocumentError``, а не ``CorruptDocumentError``.

Безопасность памяти: ZIP-контейнер проверяется до и во время чтения
(потоковое контрольное чтение записей чанками, фактические размеры), лимиты
— число записей, размер одной записи 64 МиБ, суммарный распакованный размер
128 МиБ, коэффициент сжатия ≤200:1 для записей ≥1 МиБ; файлы не
разворачиваются в память целиком.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import zipfile
from pathlib import Path

from ._docx import parse_docx as _parse_docx
from ._pdf import parse_pdf as _parse_pdf
from ._types import (
    EXTENSION_FORMATS as _EXTENSION_FORMATS,
    FORMAT_MIMES as _FORMAT_MIMES,
    MAX_FILE_SIZE,
    MAX_ZIP_COMPRESSION_RATIO,
    MAX_ZIP_ENTRIES,
    MAX_ZIP_ENTRY_SIZE,
    MAX_ZIP_NAME_LENGTH,
    MAX_ZIP_UNCOMPRESSED_SIZE,
    MIME_FORMATS as _MIME_FORMATS,
    REASON_NO_PAGES,
    REASON_NO_TEXT,
    REASON_NO_TEXT_LAYER,
    ZIP_RATIO_MIN_SIZE,
    CorruptDocumentError,
    DocumentBlock,
    DocumentMetadata,
    DocumentPage,
    DocumentParseError,
    DocumentReadError,
    DocumentSection,
    DocumentSheet,
    DocumentTooLargeError,
    EmptyDocumentError,
    EncryptedDocumentError,
    ExtractedDocument,
    FormatMismatchError,
    InsufficientTextError,
    ParseStatus,
    SheetCell,
    SheetRow,
    UnsafeDocumentError,
    UnsupportedFormatError,
)
from ._xlsx import parse_xlsx as _parse_xlsx

_OLE_SIGNATURE = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'
_OOXML_SUFFIXES = frozenset({'.docx', '.xlsx'})
_ZIP_READ_CHUNK = 64 * 1024

__all__ = [
    'MAX_FILE_SIZE',
    'MAX_ZIP_ENTRIES',
    'MAX_ZIP_UNCOMPRESSED_SIZE',
    'MAX_ZIP_ENTRY_SIZE',
    'MAX_ZIP_COMPRESSION_RATIO',
    'ZIP_RATIO_MIN_SIZE',
    'ParseStatus',
    'REASON_NO_TEXT_LAYER',
    'REASON_NO_TEXT',
    'REASON_NO_PAGES',
    'DocumentParseError',
    'DocumentReadError',
    'DocumentTooLargeError',
    'UnsupportedFormatError',
    'FormatMismatchError',
    'EmptyDocumentError',
    'CorruptDocumentError',
    'EncryptedDocumentError',
    'UnsafeDocumentError',
    'InsufficientTextError',
    'DocumentMetadata',
    'DocumentBlock',
    'DocumentSection',
    'DocumentPage',
    'SheetCell',
    'SheetRow',
    'DocumentSheet',
    'ExtractedDocument',
    'parse_document',
    'require_text',
]


def _read_source(source) -> tuple[bytes, str | None]:
    if isinstance(source, (str, os.PathLike)):
        path = Path(source)
        try:
            size = path.stat().st_size
        except OSError as exc:
            raise DocumentReadError(f'Не удалось прочитать файл {path}: {exc}') from exc
        if size > MAX_FILE_SIZE:
            raise DocumentTooLargeError(
                f'Файл больше допустимого размера {MAX_FILE_SIZE} байт: {size}',
            )
        try:
            return path.read_bytes(), path.name
        except OSError as exc:
            raise DocumentReadError(f'Не удалось прочитать файл {path}: {exc}') from exc
    if isinstance(source, (bytes, bytearray, memoryview)):
        return bytes(source), None
    read = getattr(source, 'read', None)
    if callable(read):
        data = read(MAX_FILE_SIZE + 1)
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise DocumentReadError(
                'Источник открыт в текстовом режиме — нужен бинарный поток',
            )
        return bytes(data), None
    raise DocumentReadError(
        f'Неподдерживаемый тип источника: {type(source).__name__}',
    )


def _detect_format(data: bytes, filename: str | None) -> str:
    if b'%PDF-' in data[:1024]:  # PDF допускает мусор/пробелы до заголовка
        return 'pdf'
    if data.startswith(_OLE_SIGNATURE):
        suffix = Path(filename).suffix.lower() if filename else ''
        if suffix in _OOXML_SUFFIXES:
            raise EncryptedDocumentError(
                'Документ защищён паролем (зашифрованный OOXML-контейнер '
                'EncryptedPackage) — чтение без пароля невозможно',
            )
    if data.startswith(b'PK\x03\x04') or data.startswith(b'PK\x05\x06'):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                infos = archive.infolist()
                if len(infos) > MAX_ZIP_ENTRIES:
                    raise DocumentTooLargeError(
                        f'ZIP-контейнер содержит {len(infos)} записей '
                        f'(лимит {MAX_ZIP_ENTRIES})',
                    )
                names = {info.filename for info in infos}
        except zipfile.BadZipFile as exc:
            raise CorruptDocumentError(f'Повреждённый ZIP-контейнер: {exc}') from exc
        if 'word/document.xml' in names:
            return 'docx'
        if 'xl/workbook.xml' in names:
            return 'xlsx'
        raise UnsupportedFormatError(
            'ZIP-контейнер не является DOCX или XLSX',
        )
    suffix = Path(filename).suffix.lower() if filename else ''
    if suffix in _EXTENSION_FORMATS:
        raise CorruptDocumentError(
            f'Содержимое файла не является документом {suffix}: сигнатура не найдена',
        )
    raise UnsupportedFormatError(
        f'Формат не поддерживается{(" (" + suffix + ")") if suffix else ""}; '
        'поддерживаются PDF с текстовым слоем, DOCX, XLSX',
    )


def _validate_hints(format: str, filename: str | None, mime_type: str | None) -> None:
    if filename:
        suffix = Path(filename).suffix.lower()
        expected = _EXTENSION_FORMATS.get(suffix)
        if expected is not None and expected != format:
            raise FormatMismatchError(
                f'Расширение {suffix} не соответствует содержимому ({format})',
            )
    if mime_type:
        normalized = mime_type.split(';', 1)[0].strip().lower()
        expected = _MIME_FORMATS.get(normalized)
        if expected is not None and expected != format:
            raise FormatMismatchError(
                f'MIME {normalized!r} не соответствует содержимому ({format})',
            )


def _preflight_zip(data: bytes, *, required_part: str) -> None:
    """Проверки OPC-контейнера до передачи в python-docx/openpyxl.

    Сначала проверяются заявленные в заголовках размеры (быстрый отказ), затем
    каждая запись читается потоково чанками и учитываются фактические байты:
    заголовок ZIP не является единственным источником доверия.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise DocumentTooLargeError(
                    f'ZIP-контейнер содержит {len(infos)} записей '
                    f'(лимит {MAX_ZIP_ENTRIES})',
                )
            total = 0
            names: set[str] = set()
            for info in infos:
                name = info.filename
                names.add(name)
                if not _safe_zip_name(name):
                    raise UnsafeDocumentError(
                        f'Небезопасное имя записи ZIP-контейнера: {name!r}',
                    )
                if info.flag_bits & 0x1:
                    raise UnsafeDocumentError(
                        'Зашифрованные записи ZIP-контейнера не поддерживаются',
                    )
                if info.file_size > MAX_ZIP_ENTRY_SIZE:
                    raise DocumentTooLargeError(
                        f'Запись {name!r} больше лимита {MAX_ZIP_ENTRY_SIZE} байт',
                    )
                total += info.file_size
                if total > MAX_ZIP_UNCOMPRESSED_SIZE:
                    raise DocumentTooLargeError(
                        'Суммарный распакованный размер ZIP-контейнера больше '
                        f'лимита {MAX_ZIP_UNCOMPRESSED_SIZE} байт',
                    )
                if info.file_size >= ZIP_RATIO_MIN_SIZE:
                    ratio = info.file_size / max(info.compress_size, 1)
                    if ratio > MAX_ZIP_COMPRESSION_RATIO:
                        raise UnsafeDocumentError(
                            f'Подозрительное сжатие записи {name!r}: '
                            f'{ratio:.0f}:1 (лимит {MAX_ZIP_COMPRESSION_RATIO}:1)',
                        )
            if required_part not in names:
                raise CorruptDocumentError(
                    f'В ZIP-контейнере отсутствует обязательная часть {required_part}',
                )
            total_actual = 0
            for info in infos:
                if info.is_dir():
                    continue
                actual = 0
                try:
                    with archive.open(info) as entry:
                        while True:
                            chunk = entry.read(_ZIP_READ_CHUNK)
                            if not chunk:
                                break
                            actual += len(chunk)
                            total_actual += len(chunk)
                            if actual > MAX_ZIP_ENTRY_SIZE:
                                raise DocumentTooLargeError(
                                    f'Запись {info.filename!r} больше лимита '
                                    f'{MAX_ZIP_ENTRY_SIZE} байт',
                                )
                            if total_actual > MAX_ZIP_UNCOMPRESSED_SIZE:
                                raise DocumentTooLargeError(
                                    'Суммарный распакованный размер ZIP-контейнера '
                                    f'больше лимита {MAX_ZIP_UNCOMPRESSED_SIZE} байт',
                                )
                            if (
                                actual >= ZIP_RATIO_MIN_SIZE
                                and actual / max(info.compress_size, 1)
                                > MAX_ZIP_COMPRESSION_RATIO
                            ):
                                raise UnsafeDocumentError(
                                    f'Подозрительное сжатие записи {info.filename!r}: '
                                    f'{actual / max(info.compress_size, 1):.0f}:1 '
                                    f'(лимит {MAX_ZIP_COMPRESSION_RATIO}:1)',
                                )
                except DocumentParseError:
                    raise
                except Exception as exc:  # noqa: BLE001 — библиотека -> typed ошибка
                    raise CorruptDocumentError(
                        f'Повреждённая запись {info.filename!r}: {exc}',
                    ) from exc
    except zipfile.BadZipFile as exc:
        raise CorruptDocumentError(f'Повреждённый ZIP-контейнер: {exc}') from exc


def _safe_zip_name(name: str) -> bool:
    if not name or len(name) > MAX_ZIP_NAME_LENGTH or '\x00' in name:
        return False
    normalized = name.replace('\\', '/')
    if normalized.startswith('/') or re.match(r'^[A-Za-z]:', normalized):
        return False
    return '..' not in normalized.split('/')


def parse_document(
    source, *, filename: str | None = None,
    mime_type: str | None = None,
) -> ExtractedDocument:
    """Детерминированно извлекает текст из PDF/DOCX/XLSX (см. докстринг модуля).

    Никогда не возвращает «успешный пустой» результат: документ без текста
    даёт ``status=INSUFFICIENT_DATA`` с ``reason_code``; битый/неподходящий
    файл — исключение ``DocumentParseError``. OCR не выполняется.
    """
    data, source_name = _read_source(source)
    if len(data) == 0:
        raise EmptyDocumentError('Пустой файл: 0 байт')
    if len(data) > MAX_FILE_SIZE:
        raise DocumentTooLargeError(
            f'Файл больше допустимого размера {MAX_FILE_SIZE} байт: {len(data)}',
        )
    resolved_name = filename if filename is not None else source_name
    format = _detect_format(data, resolved_name)
    _validate_hints(format, resolved_name, mime_type)
    metadata = DocumentMetadata(
        format=format,
        filename=resolved_name,
        mime_type=_FORMAT_MIMES[format],
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        page_count=None,
        sheet_count=None,
    )
    if format == 'pdf':
        return _parse_pdf(data, metadata)
    if format == 'docx':
        _preflight_zip(data, required_part='word/document.xml')
        return _parse_docx(data, metadata)
    _preflight_zip(data, required_part='xl/workbook.xml')
    return _parse_xlsx(data, metadata)


def require_text(result: ExtractedDocument) -> ExtractedDocument:
    """Возвращает результат, если текст есть; иначе ``InsufficientTextError``."""
    if result.status is not ParseStatus.OK or not result.has_text:
        raise InsufficientTextError(result.reason_code, result.message)
    return result
