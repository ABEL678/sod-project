"""Строки таблицы регистрации изменений (форма 10, приложение М).

Вынесено из ``storage/domain/services/change_permissions.py`` (пакет РВИ
остался в пределах правила «файл ≤ 800 строк»). Публичный API пакета —
``storage.domain.services``: ``get_document_change_registration_rows``
реэкспортируется из ``change_permissions``.
"""

from storage.domain.models import Document
from storage.domain.services.document_sheets import (
    SHEET_KINDS,
    format_sheet_numbers,
    total_sheets,
)
from storage.domain.services.sheet_registry_policy import (
    FORM_10_NOT_PRINTED_REASON,
    REGISTRY_VERSION,
    registry_is_maintained,
    registry_mode,
)
from storage.domain.sheet_models import VersionSheetChange

# Знаки пустоты в графах листов формы 10 (см. функцию ниже).
SHEET_DATA_MISSING = 'нет данных'
SHEET_NONE_MARK = '—'


def change_table_unavailable_reason(document: Document) -> str:
    """Причина, по которой форма 10 не формируется (или пустая строка).

    Решение владельца от 16.12.2026: для этапа «В работе» реестр листов не
    ведётся и форма 10 не печатается — вместо пустого документа читателю
    показывается причина.
    """
    if registry_is_maintained(document):
        return ''
    return FORM_10_NOT_PRINTED_REASON


def get_document_change_registration_rows(document: Document) -> list[dict]:
    """Строки таблицы регистрации изменений (форма 10, приложение М).

    Одна строка — версия, выпущенная по РВИ (``change_permission``
    заполнен). Графы листов берутся из **сущности листа** (Ф2.1, R20):
    изменённые/заменённые/новые/аннулированные — из
    ``VersionSheetChange`` (номера сжимаются в диапазоны), «Всего листов в
    док.» — из реестра ``DocumentSheet``.

    Два разных знака пустоты, чтобы прочерк не был безмолвным:

    - **«нет данных»** (``SHEET_DATA_MISSING``) — данные в сущность не
      введены: у версии нет ни одной записи изменения листа, либо пуст
      реестр листов документа. Графы заполняются на странице «Листы
      документа»; форма 10 объясняет это оговоркой;
    - **прочерк** (``SHEET_NONE_MARK``) — данные введены, но листов этого
      вида в изменении нет: это факт, а не отсутствие сведений.

    «Всего листов в док.» берётся из **снимка на момент записи раскладки**
    версии (``DocumentVersion.sheets_total_snapshot``, аудит R20 M-4), а не
    из текущего реестра: форма 10 — регистрационная таблица изменений, и
    перепечатка подписанной строки не должна менять её числа после того, как
    в реестр документа добавили листы. У версии без снимка (раскладка не
    заводилась) читается текущий состав реестра в **области этой версии**
    (Р20-v2): для ранее утверждённого документа — реестр версии, для
    документа «На согласовании» — общий реестр документа.

    Для документа в статусе «В работе» строк нет по правилу: форма 10 не
    формируется (``change_table_unavailable_reason``).
    """
    if not registry_is_maintained(document):
        return []
    versions = (
        document.versions
        .filter(
            change_permission__isnull=False,
            change_number__isnull=False,
        )
        .select_related('change_permission')
        .prefetch_related('sheet_changes__sheet')
        .order_by('change_number', 'version_number', 'pk')
    )
    rows = []
    for version in versions:
        by_kind = {kind: [] for kind in SHEET_KINDS}
        for change in version.sheet_changes.all():
            by_kind.setdefault(change.kind, []).append(change.sheet.number)
        has_sheet_data = any(by_kind.values())
        total = version.sheets_total_snapshot
        if total is None:
            scope = (
                version
                if registry_mode(document) == REGISTRY_VERSION
                else None
            )
            total = total_sheets(document, version=scope)
            if not total and scope is not None:
                # Реестр версии ещё пуст, а состав листов документа есть —
                # это история согласования. Показать её число честнее, чем
                # «нет данных»: иначе после утверждения документа графа
                # «Всего листов в док.» теряла бы сведения (аудит R20-v2,
                # M-3). Снимок (``sheets_total_snapshot``) по-прежнему
                # приоритетнее — правило «подписанная строка не меняется».
                total = total_sheets(document)
        total_label = str(total) if total else SHEET_DATA_MISSING

        def _cell(kind, _by_kind=by_kind, _has=has_sheet_data):
            if not _has:
                return SHEET_DATA_MISSING
            numbers = _by_kind.get(kind) or []
            if not numbers:
                return SHEET_NONE_MARK
            return format_sheet_numbers(numbers)

        rows.append({
            'change_number': version.change_number,
            'permission_code': (
                version.change_permission.code
                if version.change_permission_id
                else '—'
            ) or '—',
            'date': version.uploaded_at,
            'changed_sheets': _cell(VersionSheetChange.Kind.CHANGED),
            'replaced_sheets': _cell(VersionSheetChange.Kind.REPLACED),
            'new_sheets': _cell(VersionSheetChange.Kind.NEW),
            'annulled_sheets': _cell(VersionSheetChange.Kind.ANNULLED),
            'total_sheets': total_label,
            # Для оговорки на странице: строка без данных сущности листа.
            'has_sheet_data': has_sheet_data,
        })
    return rows
