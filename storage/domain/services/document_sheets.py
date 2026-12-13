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
from storage.domain.services.sheet_registry_policy import (
    REGISTRY_NONE,
    REGISTRY_VERSION,
    REGISTRY_NOT_MAINTAINED_REASON,
    registry_mode,
    version_registry_applies,
)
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


def require_registry(document: Document) -> str:
    """Режим реестра либо отказ «реестр не ведётся» (Р20-v2).

    Для документа в статусе «В работе» реестр листов не заводится: это
    рабочие версии, формы 9 и 10 по ним не формируются. Отказ один и тот
    же на всех точках — человек читает одну причину в реестре и в печати.
    """
    mode = registry_mode(document)
    if mode == REGISTRY_NONE:
        raise ValidationError(REGISTRY_NOT_MAINTAINED_REASON)
    return mode


def registry_scope(document: Document, version: DocumentVersion | None = None):
    """Область реестра: ``None`` — общий реестр документа, версия — свой.

    В режиме «ранее утверждён» (``REGISTRY_VERSION``) свой реестр есть **только
    у версии-изменения** (``version_registry_applies``): требование владельца
    звучит как «свой у каждой версии …, **в который вносятся изменения**», а
    первая (утверждённая) версия изменением не является — её состав остаётся
    в общем реестре документа и читается как история согласования (аудит
    R20-v2, M-3). Версия берётся явно, а без неё — текущая версия документа
    (страница реестра всегда работает с конкретной версией).
    """
    if registry_mode(document) != REGISTRY_VERSION:
        return None
    target = version if version is not None else document.current_version
    if not version_registry_applies(target):
        return None
    return target


def _scope_queryset(document: Document, version: DocumentVersion | None = None):
    query = DocumentSheet.objects.filter(document=document)
    if version is None:
        return query.filter(version__isnull=True)
    return query.filter(version=version)


def document_sheets(document: Document, version: DocumentVersion | None = None):
    """Реестр документа (общий) или реестр версии — упорядочен по номеру."""
    return _scope_queryset(document, version).order_by('number')


def get_sheet_or_error(
    document: Document,
    sheet_id,
    version: DocumentVersion | None = None,
) -> DocumentSheet:
    """Лист реестра документа или ``ValidationError`` (чужой лист — отказ)."""
    sheet = _scope_queryset(document, version).filter(pk=sheet_id).first()
    if sheet is None:
        raise ValidationError('Лист не найден в реестре этого документа')
    return sheet


def duplicate_number_error(number: int) -> ValidationError:
    """Единый текст отказа на повтор номера листа в реестре."""
    return ValidationError(f'Лист №{number} уже есть в реестре документа')


def create_sheet(
    document: Document,
    number,
    title: str = '',
    version: DocumentVersion | None = None,
) -> DocumentSheet:
    """Заводит лист в реестре. Повтор номера в реестре — отказ.

    Область реестра — по режиму (``sheet_registry_policy``): общий реестр
    документа («На согласовании») либо реестр версии (ранее утверждённый
    документ с изменениями). Для «В работе» — отказ с причиной.

    Проверка ``exists()`` — для понятного сообщения, но она не защищает от
    гонки двух человек, вводящих один номер: частичное ограничение
    ``uniq_document_sheet_number``/``uniq_version_sheet_number`` сработает
    уже на ``INSERT``. Такое ``IntegrityError`` переводится в тот же
    ``ValidationError``, иначе вьюха отдала бы 500 (аудит R20, M-5).
    """
    require_registry(document)
    scope_version = registry_scope(document, version)
    if (
        registry_mode(document) == REGISTRY_VERSION
        and scope_version is None
        and document.current_version is None
    ):
        raise ValidationError(
            'У документа нет версии — реестр листов заводится для версии '
            'ранее утверждённого документа',
        )
    clean_number = normalize_sheet_number(number)
    clean_title = (title or '').strip()
    if len(clean_title) > TITLE_MAX_LENGTH:
        raise ValidationError(
            f'Наименование листа длиннее {TITLE_MAX_LENGTH} символов',
        )
    if _scope_queryset(document, scope_version).filter(
        number=clean_number,
    ).exists():
        raise duplicate_number_error(clean_number)
    try:
        with transaction.atomic():
            return DocumentSheet.objects.create(
                document=document,
                version=scope_version,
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
        .filter(
            document_id=sheet.document_id,
            version_id=sheet.version_id,
            number=new_number,
        )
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

    Считается листов той области, к которой относится версия (Р20-v2): для
    ранее утверждённого документа — реестр этой версии, для документа «На
    согласовании» — общий реестр документа.
    """
    version.sheets_total_snapshot = total_sheets(
        version.document, version=registry_scope(version.document, version),
    )
    version.save(update_fields=['sheets_total_snapshot'])


def _version_registry(document: Document, version: DocumentVersion):
    """Реестр, в котором раскладываются листы версии (область по режиму)."""
    return registry_scope(document, version)


def set_version_sheet_changes(
    version: DocumentVersion,
    changed: str = '',
    replaced: str = '',
    new: str = '',
    annulled: str = '',
) -> dict[str, list[int]]:
    """Заменяет набор изменений листов версии (единственный писатель).

    Вход — номера листов текстом (как в форме): «3, 5–7». Листы должны уже
    быть в реестре **той области, к которой относится версия** (Р20-v2):
    общий реестр документа («На согласовании») или реестр этой версии
    (ранее утверждённый документ). Незаведённый номер отказывает с
    подсказкой. Один номер в двух графах — отказ. Запись атомарна: старая
    раскладка версии удаляется и создаётся новая.
    """
    if version is None:
        raise ValidationError('Версия не указана')
    document = version.document
    require_registry(document)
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
        for sheet in _scope_queryset(
            document, _version_registry(document, version),
        ).filter(number__in=sorted(seen))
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
    чистое решение человека, реестр пополняется явно. Пустой текст — отказ с
    понятным сообщением (переносить нечего).

    **Вид изменения — не догадка сервиса.** Раньше перенос всегда писал
    «изменённые» и в форму 10 попадал факт, которого выпускающий не
    утверждал (аудит R20, M-3). Теперь вид передаёт человек (страница реестра
    листов: четыре кнопки), сервис принимает только четыре значения формы 10
    и отвергает остальное.

    Заводимые листы попадают в область версии (Р20-v2): в реестр этой
    версии для ранее утверждённого документа, иначе — в общий реестр.
    """
    require_registry(version.document)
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
    scope_version = _version_registry(document, version)
    existing = {
        sheet.number for sheet in _scope_queryset(
            document, scope_version,
        ).filter(number__in=numbers)
    }
    with transaction.atomic():
        for number in numbers:
            if number not in existing:
                DocumentSheet.objects.create(
                    document=document, version=scope_version, number=number,
                )
        sheets = {
            sheet.number: sheet
            for sheet in _scope_queryset(
                document, scope_version,
            ).filter(number__in=numbers)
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


def total_sheets(
    document: Document,
    version: DocumentVersion | None = None,
) -> int:
    """«Всего листов в док.» в области реестра (0, если реестр пуст).

    ``version=None`` — общий реестр документа; версия — реестр этой версии.
    """
    return _scope_queryset(document, version).count()


def copy_document_registry_to_version(version: DocumentVersion) -> int:
    """Копирует состав листов общего реестра в реестр версии (явное действие).

    Ранее утверждённый документ ведёт свой реестр у каждой версии-изменения.
    Заводить состав заново вручную не нужно: человек на странице реестра
    берёт состав из общего реестра документа, дальше правит его в области
    версии. Повторные номера пропускаются — действие идемпотентно.

    Возвращает число добавленных листов.
    """
    document = version.document
    require_registry(document)
    if registry_mode(document) != REGISTRY_VERSION:
        raise ValidationError(
            'Состав листов копируется в реестр версии только для ранее '
            'утверждённого документа: у документа «На согласовании» реестр '
            'общий.',
        )
    existing = set(
        _scope_queryset(document, version).values_list('number', flat=True),
    )
    source = [
        (sheet.number, sheet.title)
        for sheet in _scope_queryset(document, None).order_by('number')
    ]
    created = 0
    with transaction.atomic():
        for number, title in source:
            if number in existing:
                continue
            DocumentSheet.objects.create(
                document=document,
                version=version,
                number=number,
                title=title,
            )
            created += 1
    return created


def register_version_sheets(
    version: DocumentVersion,
    sheets_text: str = '',
) -> list[int]:
    """Заводит названные человеком листы новой версии в реестр (Р20-v2).

    Обязательность заполнения при загрузке версии: там, где реестр ведётся,
    выпускающий называет листы новой версии, и они попадают в реестр той
    области, к которой относится версия. Вид изменения листа здесь **не**
    пишется — это решение человека на странице реестра (аудит R20, M-3);
    сервис только заводит листы.
    """
    numbers = parse_sheet_numbers(sheets_text)
    if not numbers:
        return []
    document = version.document
    require_registry(document)
    scope_version = _version_registry(document, version)
    existing = set(
        _scope_queryset(document, scope_version).values_list(
            'number', flat=True,
        ),
    )
    with transaction.atomic():
        for number in numbers:
            if number not in existing:
                DocumentSheet.objects.create(
                    document=document,
                    version=scope_version,
                    number=number,
                )
    return numbers


def require_registry_filled_for_upload(
    document: Document,
    version_number: int,
    sheets_text: str = '',
) -> str:
    """Проверка обязательности реестра при загрузке версии (Р20-v2).

    Правило владельца: заполнять реестр при загрузке новой версии человек
    обязан — но **с учётом режима**:

    - «В работе» (:data:`REGISTRY_NONE`) — реестр не ведётся, версия
      загружается без него; отказа нет;
    - первая версия документа (``version_number == 1``) — реестра ещё нет
      и он не требуется: изменение вносится не в утверждённый документ;
    - «На согласовании» (:data:`REGISTRY_DOCUMENT`) — реестр общий на
      документ: если он уже заведён, от человека ничего не требуется; если
      пуст — версия без листов не принимается (иначе форма 10 останется
      без данных);
    - ранее утверждённый документ (:data:`REGISTRY_VERSION`) — у версии свой
      реестр: новая версия обязана прийти с составом листов.

    Возвращает текст листов (может быть пустым, когда реестр не требуется).
    Отказ — ``ValidationError`` с причиной, понятной человеку.
    """
    if registry_mode(document) == REGISTRY_NONE:
        return ''
    if version_number <= 1:
        return ''
    text = (sheets_text or '').strip()
    if text:
        return text
    if registry_mode(document) == REGISTRY_VERSION:
        raise ValidationError(
            'Документ ранее утверждён — у каждой версии-изменения свой '
            'реестр листов. Укажите листы, которые изменяет эта версия '
            '(например: 3, 5–7), иначе форма 10 останется без данных.',
        )
    if total_sheets(document) == 0:
        raise ValidationError(
            'Для документа «На согласовании» реестр листов обязателен: '
            'заведите листы документа или укажите их при загрузке версии — '
            'без реестра форма 10 не заполняется.',
        )
    return ''
