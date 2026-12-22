# S-18a (волна 1): детерминированные парсеры DOCX/XLSX и отказ для сканов PDF — отчёт

- Ветка: `feat/mpi-wave1-parsers`, от `fix/mpi-wave0-sod` HEAD `0df2e56`.
- Коммит с кодом и тестами: `cdd08ee` (report — отдельным коммитом после него).
- Worktree: `C:\Users\abelo\Stream Harness\_mpi_worktrees\sod-w1-parsers`; другие worktree, `main` и исходный каталог не изменялись.
- Новые файлы: `ai_checks/document_parsers/__init__.py` (314), `_types.py` (175), `_pdf.py` (84), `_docx.py` (277), `_xlsx.py` (119), `ai_checks/tests/test_document_parsers.py` (523). Все файлы ≤800 строк. Пакет разбит на подмодули вместо одного файла >800 строк; публичный API реэкспортируется из `ai_checks/document_parsers/__init__.py`.
- Существующий код не менялся: `ai_checks/pdfium_tools.py`, `ai_checks/domain/services.py:extract_pages`, `requirements.txt`, модели/миграции, шаблоны — без правок. Новых зависимостей нет (использованы уже закреплённые в `requirements.txt`: `python-docx==1.2.0`, `openpyxl==3.1.5`, `pypdfium2==5.7.0`, `pypdf==6.6.0`; `reportlab==4.4.9` — только в тестовых фикстурах). LLM/RAG/OCR/миграции не подключены.

## Контракт парсера (для S-15 и других потребителей)

```python
from ai_checks.document_parsers import parse_document, require_text
result = parse_document(source, *, filename=None, mime_type=None) -> ExtractedDocument
```

- `source`: путь (`str`/`Path`), `bytes`/`bytearray`/`memoryview` или бинарный file-like.
- Формат определяется по содержимому: `%PDF-` в первых 1024 байтах → `pdf`; ZIP с `word/document.xml` → `docx`; ZIP с `xl/workbook.xml` → `xlsx`. Имя файла/MIME — подсказки: явное расхождение расширения (`pdf/docx/xlsx`) или известного MIME с содержимым → `FormatMismatchError`. Неизвестные расширение/MIME игнорируются.
- `ExtractedDocument` (frozen dataclass):
  - `format` — `'pdf' | 'docx' | 'xlsx'`;
  - `status` — `ParseStatus.OK` или `ParseStatus.INSUFFICIENT_DATA` (текста нет — это не исключение и не «успешный пустой» результат);
  - `reason_code` — `'no_text_layer'` (PDF без текстового слоя/скан), `'no_text'` (пустой DOCX/XLSX), `'no_pages'` (PDF из 0 страниц), иначе `None`;
  - `message` — человекочитаемое пояснение отказа/`None`;
  - `metadata` — `DocumentMetadata(format, filename, mime_type, size_bytes, sha256, page_count, sheet_count)`: `page_count` = число страниц PDF, `None` для DOCX/XLSX; `sheet_count` = число worksheet-листов XLSX, `None` для PDF/DOCX; `sha256` — от исходных байт;
  - `pages: tuple[DocumentPage(number, text, has_text, ocr_confidence=None), ...]` — PDF: все страницы по порядку (нумерация с 1), `has_text` по непустому после `.strip()` тексту; DOCX: только если в файле найдены маркеры разрывов страниц; XLSX: пусто;
  - `sections: tuple[DocumentSection(index, title, heading_level, page_from, page_to, blocks, text), ...]` — только DOCX: деление по заголовкам; `index` с 1; вводный блок до первого заголовка — секция с `title=None, heading_level=None`; `block = DocumentBlock(order, kind, text, style, heading_level, page, rows)`; `kind` — `'paragraph' | 'table'`; `order` с 0 по порядку документа (включая сегменты абзаца, разорванного разрывом страницы); `rows` таблицы — кортеж строк из кортежей текстов ячеек; `text` таблицы — строки через `\n`, ячейки через `\t`; `style` — имя стиля абзаца; `heading_level` 1..9; `page` — номер страницы по разрывам либо `None`; `page_from/page_to` — по первому/последнему блоку секции;
  - `sheets: tuple[DocumentSheet(index, name, state, rows, text), ...]` — только XLSX: листы в порядке книги (`index` с 1), `state` (`visible`/`hidden`/`veryHidden`), `rows: tuple[SheetRow(row, cells), ...]` — только непустые строки по возрастанию номера (номер строки = фактический номер в Excel, с 1), `cells: tuple[SheetCell(row, column, coordinate, value, value_type), ...]` — только непустые ячейки по возрастанию столбца (с 1), `coordinate` вида `B3`, `value` — строка, `value_type` — `string|number|boolean|date|datetime|time|duration|error`; `text` листа — `rows` через `\n`, ячейки строки через `\t`;
  - `has_text` — есть ли извлечённый непустой текст; `is_insufficient` — свойство; `full_text()` — весь текст в порядке следования;
  - `ocr_confidence` — всегда `None` (S-18a, OCR нет; у страниц также `None`).
- Отказ: `require_text(result)` возвращает результат при `status == OK` и `has_text`, иначе бросает `InsufficientTextError(reason_code)` (атрибут `reason_code`).
- Типизированные ошибки — подклассы `DocumentParseError`: `DocumentReadError` (нет файла/не бинарный поток), `DocumentTooLargeError`, `UnsupportedFormatError`, `FormatMismatchError`, `EmptyDocumentError` (0 байт), `CorruptDocumentError` (битый/неразбираемый файл), `EncryptedDocumentError` (PDF с паролем), `UnsafeDocumentError` (zip-bomb/опасные пути/шифрованные записи ZIP).

## Поддерживаемые форматы и ограничения

### PDF
- Текст извлекается постранично через существующие `pdfium_tools.open_pdf()` + `PdfPageView.get_text()` (тот же путь, что у `services.extract_pages`; сама `extract_pages` не изменена, её работа проверена тестом).
- PDF без текстового слоя (скан/только графика) → `status=INSUFFICIENT_DATA`, `reason_code='no_text_layer'`, `has_text=False`, страницы перечислены с пустым `text` и `has_text=False`. Смешанный PDF (часть страниц с текстом, часть без) → `OK`, у пустых страниц `has_text=False`. OCR не вызывается.
- Пустой файл (0 байт) → `EmptyDocumentError`; мусор/битая структура → `CorruptDocumentError`; PDF с паролем → `EncryptedDocumentError` (диагностика шифрования через `pypdf.PdfReader.is_encrypted` при отказе pdfium); PDF из 0 страниц → `INSUFFICIENT_DATA`, `reason_code='no_pages'`.
- Существующий ремонт xref/pypdf-fallback в `pdfium_tools.open_pdf` переиспользуется без изменений.

### DOCX
- Тело документа читается через `python-docx` в фактическом порядке элементов `w:p` / `w:tbl`; абзацы пустые/пробельные пропускаются, текст `.strip()`; пустые таблицы пропускаются.
- Заголовки: `Heading N` (по имени/`styleId` стиля), `w:outlineLvl` абзаца или стиля (0..8 → уровень 1..9; 9 = обычный текст). Пользовательские стили без `outlineLvl` и без имени `Heading N` заголовками не считаются → остаются в текущей секции.
- Абзац: собираются `w:t`, `w:tab`, `w:ptab`, `w:br` (не-page → `\n`), `w:cr`, `w:noBreakHyphen`, `w:softHyphen`; пропускаются `w:pPr`, `w:rPr`, `w:drawing`, `w:pict`, `w:object`, `w:txbxContent`, `w:instrText`, `w:delText`, `w:del`, `w:moveFrom` и ссылки на примечания. Текст гиперссылок и полей (`w:fldSimple`/кэш) включается; код полей — нет.
- Таблица: строки × ячейки в порядке `python-docx`; текст ячейки — непустые абзацы через `\n`, `.strip()`. Объединённые ячейки повторяются по grid-колонкам, как их отдаёт `python-docx`; вложенные таблицы не обходятся.
- Страницы для DOCX: только по маркерам разрывов — `w:br w:type="page"`, `w:pageBreakBefore`, `w:lastRenderedPageBreak`. Если маркеров нет — `pages=()`, у всех блоков `page=None`, `page_from/page_to=None` (страницы не выдумываются). Если маркеры есть — нумерация с 1, инкремент только если на текущей странице уже был текст (подряд идущие разрывы без текста между ними считаются одним; `pageBreakBefore` на первом абзаце не создаёт пустую страницу 1). Абзац, разорванный маркером, делится на сегменты-блоки с соответствующими страницами. `metadata.page_count` для DOCX всегда `None` (реальная вёрстка/число страниц из DOCX не вычисляется).
- Ограничения: колонтитулы, сноски/эндноски, надписи, текстовые поля, комментарии, оглавления-поля (кроме закэшированного видимого текста) не обходятся; `w:br type="column"` трактуется как перенос строки, не страница; `w:sectPr` (разрывы секций Word, в т.ч. `nextPage`) не считается разрывом страницы; макросы (`vbaProject.bin`) не читаются и не исполняются.
- Пустой DOCX (нет текста в абзацах/таблицах) → `status=INSUFFICIENT_DATA`, `reason_code='no_text'`.

### XLSX
- Чтение через `openpyxl.load_workbook(..., read_only=True, data_only=True, keep_links=False)`; перед обходом листа вызывается `reset_dimensions()`, чтобы читать поток целиком даже при устаревшем `dimension` в файле; `workbook.close()` в `finally`.
- Формулы не вычисляются: `data_only=True` отдаёт только закэшированное значение; без кэша ячейка пустая (в текст и `rows` не попадает, формула в текст не попадает). Внешние ссылки не поддерживаются/не обновляются (`keep_links=False`).
- Преобразование значений в строки: `bool` → `TRUE`/`FALSE` (`boolean`); `datetime`/`date`/`time` → ISO (`datetime`/`date`/`time`, openpyxl отдаёт даты как `datetime`); `timedelta` → `str` (`duration`); `int` → `str` (`number`); `float` — целые в пределах <1e16 → без `.0`, иначе `format(v, '.15g')` (`number`), `nan/inf` → `str`; `Decimal` → `str` (`number`); `str` → как есть; реальная ошибка ячейки (openpyxl `data_type == 'e'`) → `error`; строка, начинающаяся с `#`, но с типом `'s'`, остаётся `string`; пустая строка `''`/`None` → пропуск.
- Листы: только `workbook.worksheets` в порядке книги (диаграмм-листы `chartsheets` не представлены); скрытые листы включаются с фактическим `state`. `metadata.sheet_count` = число worksheet-листов. Лист без ячеек → `rows=()`, `text=''`. Если непустых ячеек нет во всей книге → `status=INSUFFICIENT_DATA`, `reason_code='no_text'`.
- Строки выдаются с фактическими номерами Excel (пустые строки пропускаются, но нумерация сохраняется); ячейки — с фактическими номерами столбцов (пустые пропускаются).

### OCR / уверенность
- S-18b не делался: OCR-движок и зависимости не добавлены, `ocr_confidence` везде `None`, «уверенность OCR» не выдумывается. Сканы PDF → `INSUFFICIENT_DATA('no_text_layer')`.

## Безопасность
- Только чтение; никаких записей на диск из документов, сетевых запросов, исполнения макросов/формул/внешних ссылок; LLM/RAG/БД не задействованы.
- Лимиты (константы модуля `_types.py`, читаются в `__init__.py` на каждом вызове): сырой файл ≤ 50 МиБ (`MAX_FILE_SIZE`); ZIP-записей ≤ 4096; суммарно распакованный размер ≤ 256 МиБ; одна запись ≤ 128 МиБ; для записей ≥ 1 МиБ — степень сжатия ≤ 200:1 (иначе `UnsafeDocumentError`, типичный zip-bomb); длина имени ≤ 512; имена с NUL, абсолютным путём, буквой диска или сегментом `..` (в т.ч. после замены `\` на `/`) → `UnsafeDocumentError`; шифрованные записи ZIP (`flag_bits & 1`) → `UnsafeDocumentError`. Всё в памяти через `io.BytesIO`, без распаковки на диск.
- Размеры/сжатие берутся из central directory; `zipfile` ограничивает чтение заявленным `file_size` и проверяет CRC. Проверка структуры ZIP (preflight) выполняется до передачи в `python-docx`/`openpyxl`; для PDF — до/во время pdfium-извлечения, после чего ошибки библиотек маппятся в типизированные исключения.
- Формат определяется по содержимому; при явном расхождении расширения/MIME с содержимым — `FormatMismatchError` (защита от подмены типа).
- Файлы с макросами (например .docm) не исполняют макросы: читается только `word/document.xml`; расширения `.doc/.xls` не поддерживаются (содержимое не PDF/DOCX/XLSX → `UnsupportedFormatError`/`CorruptDocumentError`).

## Тесты и результаты (выполнено фактически)

Окружение: `C:\Users\abelo\sod-project\.venv\Scripts\python.exe` (Python 3.14, Django 6.1.2, python-docx 1.2.0, openpyxl 3.1.5, pypdfium2 5.7.0, reportlab 4.4.9), `POSTGRES_DB=sod`, `POSTGRES_USER=sod`, `POSTGRES_HOST=127.0.0.1`, `POSTGRES_PORT=5433`; dev-база `sod` не изменялась, Django тестовый раннер создал/удалил тестовую БД `test_sod`; полный suite не запускался.

1. `python manage.py test ai_checks.tests.test_document_parsers --verbosity=1` → **Ran 28 tests, OK** (0.7 с).
2. `python manage.py test ai_checks.tests.test_document_parsers ai_checks.tests.test_pdfium_open ai_checks.tests.test_reports --parallel 4 --verbosity=1` → **Ran 47 tests, OK** (3.5 с); в `test_reports` ожидаемо логируется «Вызов LLM (gip_report) упал: нет сети» — тест проверяет обработку сбоя, итог OK.
3. `python manage.py check` → `System check identified no issues (0 silenced)`, exit 0.
4. `python manage.py makemigrations --check --dry-run` → `No changes detected`, exit 0 (миграций нет).
5. `git diff --check` → exit 0 (до коммита; после — рабочее дерево чистое).
6. Существующие тесты не ослаблялись и не изменялись.

Покрытие новых тестов (28):
- DOCX: секции/заголовки/абзацы/таблицы/порядок/`order`/`rows`; отсутствие разрывов → `page=None`, `pages=()`; явный `w:br type=page` → страницы 1/2 и `page_from/page_to`; `w:pageBreakBefore`; `w:lastRenderedPageBreak` с делением абзаца; пустой DOCX → `INSUFFICIENT_DATA('no_text')`; `require_text` → `InsufficientTextError`; метаданные (имя, MIME, размер, sha256).
- XLSX: несколько листов (включая пустой) в порядке книги; номера строк/столбцов, координаты `A1/B2/C3`, пропуск пустых; числа/даты/bool/error/строка с `#`; формула `=1+1` без кэша не исполняется и не попадает в текст; пустой XLSX → `INSUFFICIENT_DATA('no_text')`.
- PDF: 2 страницы с текстом постранично; смешанный PDF (текст + пустая страница) → `OK`, `has_text=False` у пустой; скан (только графика) → `INSUFFICIENT_DATA('no_text_layer')`, явный `require_text`-отказ; зашифрованный PDF (reportlab StandardEncryption) → `EncryptedDocumentError`; существующий `services.extract_pages` по-прежнему возвращает текст по страницам.
- Ошибки/входы: пустые bytes и пустой файл → `EmptyDocumentError`; отсутствующий путь → `DocumentReadError` с путём; текстовый поток → `DocumentReadError`; мусор с расширением .pdf → `CorruptDocumentError`; битый ZIP → `CorruptDocumentError`; неподдерживаемый формат/неизвестный ZIP → `UnsupportedFormatError`; несовпадение расширения/MIME → `FormatMismatchError`; MIME с параметром `; charset=...` принимается; file-like `BytesIO`; путь → имя файла в метаданных.
- Безопасность: лимит сырого файла (patch `MAX_FILE_SIZE`), лимит числа записей ZIP, лимит суммарного распаковывания, лимит размера записи (patch констант); реальный deflate-бомб-фикстур (2 МиБ нулей в `word/document.xml`) → `UnsafeDocumentError` по ratio; zip с `../evil.txt` и `/abs/evil.txt` → `UnsafeDocumentError`.

## Что не проверено / ограничения проверки

- Реальные «сложные» документы (Word-файлы с настоящими `lastRenderedPageBreak`, колонтитулами, сносками, надписями/текстовыми полями, вложенными таблицами, объединёнными ячейками, пользовательскими стилями заголовков, tracked changes; большие/многостраничные DOCX/XLSX; Excel-файлы с shared strings, rich text, сложными форматами дат, диаграмм-листами, ошибками/формулами с кэшем; реальные сканы/PDF с нетекстовым слоем) — не проверялись, фикстуры минимальные синтетические. Поведение на них не гарантируется сверх описанных правил.
- Реальная производительность/память на файлах у верхних границ лимитов не замерялась (замеры времени запрещены правилами проекта).
- Архив с поддельными размерами в central directory против zip-bomb не тестировался отдельно (полагаемся на ограничение `zipfile` по заявленному `file_size` и CRC).
- Шифрование PDF проверено только на reportlab StandardEncryption (RC4); другие схемы шифрования (AES и т.п.) не проверялись.
- Документы с макросами (.docm/.xlsm), диаграмм-листы XLSX, `.doc/.xls` (старые форматы), PDF из 0 страниц, CSV/ODT/RTF не проверялись; по коду они не поддерживаются/отклоняются, но тестами не покрыты все ветки.
- OCR (S-18b) и «уверенность OCR» не реализовывались и не проверялись — вне объёма S-18a.
- Параллельный прогон `--parallel 4` выполнялся только для объединённой команды из п.2; отдельный прогон новых тестов выполнялся без `--parallel`.
