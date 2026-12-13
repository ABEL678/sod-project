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
from storage.domain.sheet_models import VersionSheetChange

# Знаки пустоты в графах листов формы 10 (см. функцию ниже).
SHEET_DATA_MISSING = 'нет данных'
SHEET_NONE_MARK = '—'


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
    заводилась) читается текущий состав реестра — иначе самая первая строка
    показывала бы «нет данных» при заполненном реестре.
    """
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
    registry_total = total_sheets(document)
    rows = []
    for version in versions:
        by_kind = {kind: [] for kind in SHEET_KINDS}
        for change in version.sheet_changes.all():
            by_kind.setdefault(change.kind, []).append(change.sheet.number)
        has_sheet_data = any(by_kind.values())
        total = version.sheets_total_snapshot
        if total is None:
            total = registry_total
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
