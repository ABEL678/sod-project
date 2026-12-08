"""Константы и базовые утилиты документа, зоны и состояния.

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

import logging
from django.db.models import Q
from storage.domain.models import Document, Folder, Project


# Единый логгер пакета: имя прежнее, чтобы записи журнала не меняли
# источник после разбиения файла на модули (шаг ТД-1).
logger = logging.getLogger('storage.domain.services')


DOCUMENT_VIEW_COLUMNS = (
    'code', 'section', 'folder', 'name', 'doc_type', 'zone', 'suitability',
    'internal_status', 'issues', 'version', 'date', 'author',
)
# Колонка «Результат проверки» удалена вместе с полем review_result (Спека 2.3).
# Сохранённые виды с этим ключом продолжают открываться — ключ ведёт на
# живую колонку «Статус документа».
LEGACY_VIEW_COLUMN_ALIASES = {'review_result': 'suitability'}
DOCUMENT_VIEW_FILTERS = (
    'section', 'doc_type', 'status', 'suitability_code', 'internal_status',
    'code', 'name',
)
DOCUMENT_VIEW_SORT_FIELDS = ('code', 'name', 'date', 'version')
DOCUMENT_VIEW_MIN_WIDTH = 50
DOCUMENT_VIEW_MAX_WIDTH = 800

ZONE_STATUS_MAP = {
    'WIP': 'draft',
    'SHARED': 'in_review',
    'PUBLISHED': 'approved',
    'ARCHIVE': 'archived',
}

ZONE_STATUS_MAP = {
    'WIP': 'draft',
    'SHARED': 'in_review',
    'PUBLISHED': 'approved',
    'ARCHIVE': 'archived',
}

# Спека 3.4: живое вычисление suitability_code(document) заменило карту зон.
# Оставлено только ARCHIVE→'A' (потребители :3390–3395, :3490–3495 живы).
ZONE_SUITABILITY_MAP = {
    'ARCHIVE': 'A',
}

# Спринт 5: валидация загружаемых файлов — белый список расширений и лимит размера.
# Подобран для СЭД: чертежи/CAD, документы Office, изображения, архивы, письма.
ALLOWED_UPLOAD_EXTENSIONS = frozenset({
    'pdf', 'dwg', 'dxf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx',
    'png', 'jpg', 'jpeg', 'tif', 'tiff', 'zip', 'rar', '7z',
    'rvt', 'rfa', 'ifc', 'nwd', 'nwc', 'txt', 'csv', 'msg', 'eml',
})
MAX_UPLOAD_SIZE = 100 * 1024 * 1024  # 100 МБ — согласовано с nginx client_max_body_size


def _suitability_for_zone(folder: Folder | None) -> str | None:
    if not _is_canonical_zone_folder(folder):
        return None
    return ZONE_SUITABILITY_MAP.get(folder.zone)


def _states_matching(
    status: str | None = None,
    suitability: str | None = None,
    internal_status: str | None = None,
) -> list[str]:
    """Состояния, у которых совпадают заданные прежние признаки."""
    result = []
    for state, (st, suit, internal, _zone) in Document.STATE_PROJECTION.items():
        if status is not None and st != status:
            continue
        if suitability is not None and suit != suitability:
            continue
        if internal_status is not None and (
            state.startswith('wip_') and internal != internal_status
        ):
            continue
        if internal_status is not None and not state.startswith('wip_'):
            continue
        result.append(state)
    return result


def _initial_state_for_folder(folder: Folder | None) -> str:
    """Состояние нового документа по зоне его папки (канонической)."""
    zone = folder.zone if folder is not None else 'WIP'
    return {
        'WIP': Document.STATE_WIP_DRAFT,
        'SHARED': Document.STATE_SHARED,
        'PUBLISHED': Document.STATE_APPROVED,
        'ARCHIVE': Document.STATE_ARCHIVED,
    }.get(zone, Document.STATE_WIP_DRAFT)


def _is_canonical_zone_folder(folder: Folder | None) -> bool:
    """Проверяет, является ли папка системной папкой зоны проекта."""
    if folder is None:
        return False
    return bool(
        folder.is_system_zone
        and folder.parent_id is None
        and folder.section_id is None
        and folder.zone in dict(Folder.ZONE_CHOICES)
    )


def _document_row(document: Document) -> dict:
    """Единый формат строки документа для ведомости и видов таблицы."""
    version = document.current_version
    author = ''
    if version is not None:
        author = version.uploaded_by.get_full_name() or version.uploaded_by.username

    zone_code = ''
    zone_name = ''
    if document.folder:
        zone_code = document.folder.zone
        zone_name = document.folder.get_zone_display()

    return {
        'id': document.pk,
        'code': document.code,
        'name': document.name,
        'doc_type': document.get_doc_type_display(),
        'doc_type_code': document.doc_type,
        'status': document.get_status_display(),
        'status_code': document.status,
        'zone_code': zone_code,
        'zone_name': zone_name,
        'version': version.version_number if version else '-',
        'version_id': document.current_version_id,
        'date': version.uploaded_at if version else '',
        'author': author,
        'section_id': document.section_id,
    }


def _code_prefix(project: Project) -> str:
    base_code = (project.base_code or '').strip()
    return f'{base_code}-' if base_code else ''


def generate_gost_code(
    base_code: str,
    section_code: str,
    *folder_codes: str | None,
) -> str:
    """Собирает ГОСТ-шифр из непустых частей через дефис.

    Папки передаются в порядке вложенности: ``parent_code, child_code``.
    """
    parts = [
        (value or '').strip()
        for value in (base_code, section_code, *folder_codes)
        if (value or '').strip()
    ]
    return '-'.join(parts)


def ru_plural(number, one: str, few: str, many: str) -> str:
    """Русская плюрализация с исключением 11–14 (1 замечание, 2 замечания,
    5 замечаний). Django-фильтр pluralize трёх форм не поддерживает
    (возвращает '' при двух запятых в аргументе)."""
    number = abs(int(number)) % 100
    if 11 <= number <= 14:
        return many
    last = number % 10
    if last == 1:
        return one
    if 2 <= last <= 4:
        return few
    return many


def _effective_zone(document: Document) -> str:
    """Зона документа: каноническая папка зоны, иначе зона его состояния."""
    folder = document.folder
    if folder is not None and _is_canonical_zone_folder(folder):
        return folder.zone
    return document.zone


def _zone_filter_q(zone: str) -> Q:
    """Условие фильтра по виртуальной зоне (системные зоны + статус)."""
    canonical = Folder.objects.filter(
        parent__isnull=True,
        section__isnull=True,
        is_system_zone=True,
    )
    zone_states = [
        state for state, proj in Document.STATE_PROJECTION.items()
        if proj[3] == zone
    ]
    return (
        Q(folder_id__in=canonical.filter(zone=zone).values('pk'))
        | (
            Q(state__in=zone_states)
            & (
                Q(folder__isnull=True)
                | ~Q(folder_id__in=canonical.values('pk'))
            )
        )
    )
