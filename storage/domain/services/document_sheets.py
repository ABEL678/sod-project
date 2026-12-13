"""Реестр листов документа и изменения листов по версиям — Ф2.1, R20.

Тонкий сервисный слой над :class:`storage.domain.sheet_models.DocumentSheet`
и :class:`~storage.domain.sheet_models.VersionSheetChange`. Здесь всё, что
касается смысла, а не только хранения:

- **номер листа** — целое в границах
  :data:`~storage.domain.sheet_models.SHEET_NUMBER_MIN` …
  :data:`~storage.domain.sheet_models.SHEET_NUMBER_MAX`, уникален в
  документе (``uniq_document_sheet_number``);
- **лист принадлежит документу** — изменение листа в версии допускается
  только для листа того же документа, иначе ошибка (защита от ссылки на
  чужой лист в форме 10);
- **один лист — одно значение в версии** (``uniq_version_sheet_change``):
  лист не может быть одновременно изменённым и заменённым;
- **свободный текст как источник** — :func:`import_affected_sheets`
  переносит прежний ``ChangeSetEntry.affected_sheets`` в сущность явным
  действием человека (никакой автоматики при загрузке версии: какие листы
  затронуты — решение выпускающего, пакет R20 не меняет
  ``upload_document()``);
- **формат номеров для печати** — :func:`format_sheet_numbers` сжимает
  подряд идущие номера в диапазон через короткое тире («3, 5–7»), как
  принято в графах ГОСТ.

Ошибки ввода — ``django.core.exceptions.ValidationError``: так же отвечают
РВИ и остальные доменные сервисы ``storage``; вьюхи уже умеют показывать
такое сообщение пользователю.
"""

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from storage.domain.models import Document, DocumentVersion
from storage.domain.sheet_models import (
    SHEET_NUMBER_MAX,
    SHEET_NUMBER_MIN,
    DocumentSheet,
    VersionSheetChange,
)

# Порядок графов формы 10 — единственный источник и для формы, и для тестов.
SHEET_KINDS = (
    VersionSheetChange.Kind.CHANGED,
    VersionSheetChange.Kind.REPLACED,
    VersionSheetChange.Kind.NEW,
    VersionSheetChange.Kind.ANNULLED,
)

# Подписи для ввода: поле формы называется так же, как ключ словаря.
SHEET_KIND_FIELDS = {
    VersionSheetChange.Kind.CHANGED: 'changed',
    VersionSheetChange.Kind.REPLACED: 'replaced',
    VersionSheetChange.Kind.NEW: 'new',
    VersionSheetChange.Kind.ANNULLED: 'annulled',
}

TITLE_MAX_LENGTH = 255

# Разделители свободного текста: запятая, точка с запятой, пробел, перенос.
_SHEET_TEXT_SEPARATORS = (',', ';', ' ', '\n', '\r', '\t')


def normalize_sheet_number(value) -> int:
    """Приводит номер листа к int или отказывает с понятным текстом."""
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValidationError(f'Номер листа должен быть целым числом: {value!r}')
    if not (SHEET_NUMBER_MIN <= number <= SHEET_NUMBER_MAX):
        raise ValidationError(
            'Номер листа вне допустимых границ: '
            f'{number} (допустимо {SHEET_NUMBER_MIN}…{SHEET_NUMBER_MAX})',
        )
    return number


def parse_sheet_numbers(text: str | None) -> list[int]:
    """Разбирает перечень номеров листов («3, 5–7», «листы 3, 7–9»).

    Понимает отдельные номера и диапазоны через дефис любого вида
    (``-``, ``–``, ``—``). Порядок нормализуется: числа по возрастанию, без
    повторов. Пустой текст — пустой список (это не ошибка: «листов нет»).
    """
    raw = (text or '').strip()
    if not raw:
        return []
    # Префикс «листы»/«лист» в свободном тексте — не номер.
    for prefix in ('листы', 'лист', 'Листы', 'Лист'):
        if raw.startswith(prefix):
            raw = raw[len(prefix):]
            break
    numbers: set[int] = set()
    for chunk in _split_sheet_text(raw):
        numbers.update(_expand_sheet_chunk(chunk))
    return sorted(numbers)


def _split_sheet_text(raw: str) -> list[str]:
    cleaned = raw.replace('–', '-').replace('—', '-')
    for separator in _SHEET_TEXT_SEPARATORS:
        cleaned = cleaned.replace(separator, ',')
    return [chunk.strip() for chunk in cleaned.split(',') if chunk.strip()]


def _expand_sheet_chunk(chunk: str) -> list[int]:
    if '-' in chunk:
        start_text, _, end_text = chunk.partition('-')
        start = normalize_sheet_number(start_text)
        end = normalize_sheet_number(end_text)
        if end < start:
            raise ValidationError(
                f'Диапазон листов задан наоборот: {chunk}',
            )
        return list(range(start, end + 1))
    return [normalize_sheet_number(chunk)]


def format_sheet_numbers(numbers) -> str:
    """Номера листов для печати: «1, 3, 5–9» (диапазон — от двух подряд).

    Пара подряд идущих листов печатается диапазоном «4–5»: так графа
    читается короче и не путается с перечислением несмежных номеров.
    """
    ordered = sorted({int(number) for number in numbers})
    if not ordered:
        return ''
    parts: list[str] = []
    run_start = ordered[0]
    run_end = ordered[0]
    for number in ordered[1:]:
        if number == run_end + 1:
            run_end = number
            continue
        parts.append(_sheet_run_label(run_start, run_end))
        run_start = run_end = number
    parts.append(_sheet_run_label(run_start, run_end))
    return ', '.join(parts)


def _sheet_run_label(start: int, end: int) -> str:
    if end > start:
        return f'{start}–{end}'
    return str(start)


def document_sheets(document: Document):
    """Реестр листов документа (упорядочен по номеру)."""
    return DocumentSheet.objects.filter(document=document).order_by('number')


def get_sheet_or_error(document: Document, sheet_id) -> DocumentSheet:
    """Лист документа или ``ValidationError`` (чужой лист — отказ)."""
    sheet = DocumentSheet.objects.filter(document=document, pk=sheet_id).first()
    if sheet is None:
        raise ValidationError('Лист не найден в реестре этого документа')
    return sheet


def duplicate_number_error(number: int) -> ValidationError:
    """Единый текст отказа на повтор номера листа в документе."""
    return ValidationError(f'Лист №{number} уже есть в реестре документа')


def create_sheet(
    document: Document,
    number,
    title: str = '',
) -> DocumentSheet:
    """Заводит лист в реестре документа. Повтор номера — отказ.

    Проверка ``exists()`` — для понятного сообщения, но она не защищает от
    гонки двух человек, вводящих один номер: ограничение
    ``uniq_document_sheet_number`` сработает уже на ``INSERT``. Такое
    ``IntegrityError`` переводится в тот же ``ValidationError``, иначе
    вьюха отдала бы 500 (аудит R20, M-5).
    """
    clean_number = normalize_sheet_number(number)
    clean_title = (title or '').strip()
    if len(clean_title) > TITLE_MAX_LENGTH:
        raise ValidationError(
            f'Наименование листа длиннее {TITLE_MAX_LENGTH} символов',
        )
    if DocumentSheet.objects.filter(
        document=document, number=clean_number,
    ).exists():
        raise duplicate_number_error(clean_number)
    try:
        with transaction.atomic():
            return DocumentSheet.objects.create(
                document=document,
                number=clean_number,
                title=clean_title,
            )
    except IntegrityError:
        raise duplicate_number_error(clean_number)


def update_sheet(sheet: DocumentSheet, number=None, title=None) -> DocumentSheet:
    """Правит номер/наименование листа (номер остаётся уникальным).

    Гонка одновременной правки двух листов на один номер ловится так же,
    как в :func:`create_sheet`: ``IntegrityError`` → ``ValidationError``.
    """
    new_number = sheet.number if number is None else normalize_sheet_number(number)
    new_title = sheet.title if title is None else (title or '').strip()
    if len(new_title) > TITLE_MAX_LENGTH:
        raise ValidationError(
            f'Наименование листа длиннее {TITLE_MAX_LENGTH} символов',
        )
    clash = (
        DocumentSheet.objects
        .filter(document_id=sheet.document_id, number=new_number)
        .exclude(pk=sheet.pk)
        .exists()
    )
    if clash:
        raise duplicate_number_error(new_number)
    sheet.number = new_number
    sheet.title = new_title
    try:
        with transaction.atomic():
            sheet.save(update_fields=['number', 'title', 'updated_at'])
    except IntegrityError:
        raise duplicate_number_error(new_number)
    return sheet


def delete_sheet(sheet: DocumentSheet) -> None:
    """Удаляет лист, только если он не участвует в изменениях версий."""
    if VersionSheetChange.objects.filter(sheet=sheet).exists():
        raise ValidationError(
            'Лист участвует в изменениях версий — удаление запрещено: '
            'он часть истории формы 10',
        )
    sheet.delete()


def version_sheet_numbers(version: DocumentVersion) -> dict[str, list[int]]:
    """Словарь «вид изменения → номера листов» для версии."""
    result = {field: [] for field in SHEET_KIND_FIELDS.values()}
    rows = (
        VersionSheetChange.objects
        .filter(version=version)
        .select_related('sheet')
        .order_by('sheet__number')
    )
    for row in rows:
        field = SHEET_KIND_FIELDS.get(row.kind)
        if field is not None:
            result[field].append(row.sheet.number)
    return result


def _write_total_snapshot(version: DocumentVersion) -> None:
    """Фиксирует «Всего листов в док.» на момент записи раскладки (M-4).

    Форма 10 — регистрационная таблица изменений: строка версии, подписанная
    в январе, не должна менять графу «Всего листов в док.» после того, как в
    реестр добавили листы в декабре. Снимок пишется здесь и только здесь —
    единственным писателем раскладки; читатель формы 10 берёт его, а не
    текущий состав реестра.
    """
    version.sheets_total_snapshot = DocumentSheet.objects.filter(
        document_id=version.document_id,
    ).count()
    version.save(update_fields=['sheets_total_snapshot'])


def set_version_sheet_changes(
    version: DocumentVersion,
    changed: str = '',
    replaced: str = '',
    new: str = '',
    annulled: str = '',
) -> dict[str, list[int]]:
    """Заменяет набор изменений листов версии (единственный писатель).

    Вход — номера листов текстом (как в форме): «3, 5–7». Листы должны уже
    быть в реестре документа версии — пакет R20 не угадывает состав
    документа; незаведённый номер отказывает с подсказкой. Один номер в двух
    графах — отказ. Запись атомарна: старая раскладка версии удаляется и
    создаётся новая.
    """
    if version is None:
        raise ValidationError('Версия не указана')
    raw = {
        VersionSheetChange.Kind.CHANGED: changed,
        VersionSheetChange.Kind.REPLACED: replaced,
        VersionSheetChange.Kind.NEW: new,
        VersionSheetChange.Kind.ANNULLED: annulled,
    }
    parsed = {
        kind: parse_sheet_numbers(text) for kind, text in raw.items()
    }
    seen: dict[int, str] = {}
    for kind, numbers in parsed.items():
        for number in numbers:
            if number in seen:
                raise ValidationError(
                    f'Лист №{number} указан дважды: '
                    f'{seen[number]} и {kind.label}',
                )
            seen[number] = str(kind.label)

    document = version.document
    registry = {
        sheet.number: sheet
        for sheet in DocumentSheet.objects.filter(
            document=document, number__in=sorted(seen),
        )
    }
    missing = sorted(set(seen) - set(registry))
    if missing:
        raise ValidationError(
            'Номеров нет в реестре листов документа: '
            f'{format_sheet_numbers(missing)}. Сначала заведите листы '
            'в реестре.',
        )

    with transaction.atomic():
        VersionSheetChange.objects.filter(version=version).delete()
        VersionSheetChange.objects.bulk_create([
            VersionSheetChange(
                version=version,
                sheet=registry[number],
                kind=kind,
            )
            for kind, numbers in parsed.items()
            for number in numbers
        ])
        _write_total_snapshot(version)
    return version_sheet_numbers(version)


def normalize_sheet_kind(kind) -> str:
    """Вид изменения листа или отказ с перечнем допустимых.

    «Затронутые листы» из журнала не говорят, что именно произошло с листом:
    изменён, заменён, новый или аннулирован. Вид выбирает человек, и сервис
    принимает только четыре значения формы 10 (аудит R20, M-3).
    """
    value = str(kind or '').strip() or VersionSheetChange.Kind.CHANGED
    if value not in SHEET_KINDS:
        raise ValidationError(
            'Неизвестный вид изменения листа: '
            f'{value!r} (допустимо: {", ".join(SHEET_KINDS)})',
        )
    return value


def import_affected_sheets(
    version: DocumentVersion,
    kind: str = VersionSheetChange.Kind.CHANGED,
) -> dict[str, list[int]]:
    """Переносит свободный текст ``affected_sheets`` версии в сущность.

    Источник — запись журнала ``ChangeSetEntry`` типа ``version_release``
    этой версии («листы 3, 7–9»). Номера, которых нет в реестре, при этом
    **заводятся** в реестре: выпускающий их назвал, значит листы в документе
    есть. Уже известная раскладка версии дополняется, а не затирается.
    Пустой текст — отказ с понятным сообщением (переносить нечего).

    **Вид изменения — не догадка сервиса.** Раньше перенос всегда писал
    «изменённые» и в форму 10 попадал факт, которого выпускающий не
    утверждал (аудит R20, M-3). Теперь вид передаёт человек (страница реестра
    листов: четыре кнопки), сервис принимает только четыре значения формы 10
    и отвергает остальное.
    """
    clean_kind = normalize_sheet_kind(kind)
    entry = (
        version.changeset_entries
        .filter(entry_type='version_release')
        .order_by('-pk')
        .first()
    )
    text = (entry.affected_sheets if entry else '') or ''
    numbers = parse_sheet_numbers(text)
    if not numbers:
        raise ValidationError(
            'В журнале версии нет затронутых листов — переносить нечего',
        )
    document = version.document
    existing = {
        sheet.number for sheet in DocumentSheet.objects.filter(
            document=document, number__in=numbers,
        )
    }
    with transaction.atomic():
        for number in numbers:
            if number not in existing:
                DocumentSheet.objects.create(document=document, number=number)
        sheets = {
            sheet.number: sheet
            for sheet in DocumentSheet.objects.filter(
                document=document, number__in=numbers,
            )
        }
        current = set(
            VersionSheetChange.objects
            .filter(version=version)
            .values_list('sheet__number', flat=True)
        )
        VersionSheetChange.objects.bulk_create([
            VersionSheetChange(
                version=version, sheet=sheets[number], kind=clean_kind,
            )
            for number in numbers
            if number not in current
        ])
        _write_total_snapshot(version)
    return version_sheet_numbers(version)


def total_sheets(document: Document) -> int:
    """«Всего листов в док.» — число листов реестра (0, если реестр пуст)."""
    return DocumentSheet.objects.filter(document=document).count()
