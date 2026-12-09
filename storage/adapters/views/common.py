"""Общие константы и хелперы представлений: колонки, фильтры, хлебные крошки, недавние документы.

Перенесено из storage/adapters/views.py (шаг ТД-2).
"""

from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from storage.domain.models import DesignTask, Document
from storage.domain.services import (
    DOCUMENT_VIEW_COLUMNS,
    get_accessible_documents,
    normalize_document_view_config,
)

from storage.domain.project_templates import ROOT_SUPERFOLDER_NAMES


RECENT_DOCUMENTS_SESSION_KEY = 'recent_documents'
RECENT_DOCUMENTS_TS_KEY = 'recent_documents_ts'
RECENT_DOCUMENTS_LIMIT = 10

DOCUMENT_VIEW_COLUMN_LABELS = {
    'code': 'Шифр',
    'section': 'Раздел',
    'folder': 'Папка',
    'name': 'Название',
    'doc_type': 'Тип',
    'zone': 'Состояние',
    'suitability': 'Статус документа',
    'internal_status': 'Внутренний статус',
    'issues': 'Замечания',
    'version': 'Версия',
    'date': 'Дата',
    'author': 'Автор',
}

DEFAULT_COLUMN_WIDTHS = {
    'selection': 36,
    'code': 120,
    'section': 100,
    'folder': 150,
    'name': 315,
    'doc_type': 100,
    'zone': 150,
    'suitability': 180,
    'internal_status': 170,
    'issues': 90,
    'version': 70,
    'date': 130,
    'author': 120,
}

DOCUMENT_TABLE_COLUMN_MAP = {
    'selection': 'selection',
    'code': 'code',
    'section': 'section',
    'folder': 'folder',
    'name': 'name',
    'doc_type': 'doc_type',
    'zone': 'zone',
    'suitability_code': 'suitability',
    'internal_status': 'internal_status',
    'issues': 'issues',
    'current_version': 'version',
    'updated_at': 'date',
    'created_by': 'author',
}

ALWAYS_VISIBLE_TABLE_COLUMNS = {
    'selection', 'actions', 'suitability_code', 'internal_status', 'issues',
}

# Иконки зон ISO 19650 для сегмент-контрола (синхронно с tables.py)
ZONE_WORKFLOW_ICONS = {
    'WIP': 'bi-pencil-square',
    'SHARED': 'bi-people',
    'PUBLISHED': 'bi-shield-check',
    'ARCHIVE': 'bi-lock',
}

FILTER_QUERY_KEYS = (
    'section', 'doc_type', 'status', 'suitability_code', 'internal_status',
    'code', 'name',
)

# Спринт 8: чипы активных фильтров — (param, подпись, choices для display).
FILTER_CHIP_FIELDS = (
    ('q', 'Поиск', None),
    ('section', 'Раздел', None),
    ('doc_type', 'Тип', Document.DOC_TYPE_CHOICES),
    ('status', 'Статус', Document.STATUS_CHOICES),
    # UI-аудит (треб. 1.4): подпись чипа как у колонки «Статус документа».
    ('suitability_code', 'Статус документа', Document.SUITABILITY_CHOICES),
    ('internal_status', 'Внутр. статус', Document.INTERNAL_STATUS_CHOICES),
    ('code', 'Шифр', None),
    ('name', 'Название', None),
)

DOCUMENT_SORT_COLUMN_MAP = {
    'code': 'code',
    'name': 'name',
    'date': 'updated_at',
    'version': 'current_version',
}

# Этап 3 (спека 4.1): Bootstrap-бейджи статусов задания во вкладке
# «Задания». Существующие классы bootstrap.min.css, без нового CSS.
TASK_STATUS_BADGES = {
    DesignTask.Status.DRAFT: 'text-bg-secondary',
    DesignTask.Status.ISSUED: 'text-bg-primary',
    DesignTask.Status.IN_PROGRESS: 'text-bg-info',
    DesignTask.Status.ON_HOLD: 'text-bg-warning',
    DesignTask.Status.COMPLETED: 'text-bg-success',
    DesignTask.Status.REVIEW: 'text-bg-light border',
    DesignTask.Status.ACCEPTED: 'text-bg-success',
    DesignTask.Status.RETURNED: 'text-bg-danger',
    DesignTask.Status.CANCELLED: 'text-bg-dark',
}

# M3 («Матрица заданий»): подписи и иконки статусов ячейки (план §4.3).
# Цвета — токены --s-* через класс task-matrix__cell--<status> (redesign.css).
MATRIX_CELL_STATUS_META = {
    'DONE': ('Готово', 'bi-check2-circle'),
    'OVERDUE': ('Просрочено', 'bi-exclamation-triangle'),
    'REWORK': ('Доработка', 'bi-arrow-counterclockwise'),
    'WAITING_INFO': ('Пауза', 'bi-pause-circle'),
    'REVIEW': ('На проверке', 'bi-eye'),
    'IN_PROGRESS': ('В работе', 'bi-arrow-repeat'),
    'NOT_STARTED': ('Не начато', 'bi-circle'),
}

# M3: «краткое правило» статуса — текст title/aria-label чипа легенды
# (план §4.4, дословно).
MATRIX_LEGEND_RULES = {
    'DONE': 'все задания пары закрыты',
    'OVERDUE': 'есть просрочка по сроку',
    'REWORK': 'есть возврат на доработку',
    'WAITING_INFO': 'есть пауза (жду ИД)',
    'REVIEW': 'есть задание на проверке',
    'IN_PROGRESS': 'есть задание в работе',
    'NOT_STARTED': 'задания не начаты',
}

HIGHLIGHT_ROW_SECONDS = 5


def _document_column_defs(config):
    visible = set(config['columns'])
    widths = config.get('widths') or {}
    return [
        {
            'key': key,
            'label': DOCUMENT_VIEW_COLUMN_LABELS[key],
            'visible': key in visible,
            'width': widths.get(key, DEFAULT_COLUMN_WIDTHS[key]),
        }
        for key in DOCUMENT_VIEW_COLUMNS
    ]


def _overlay_request_filters(request, base_config, folder=None):
    """Накладывает GET-параметры на сохранённый вид таблицы.

    GET-параметры ``section``, ``folder`` и фильтры в шапке таблицы
    применяются автоматически, без отдельной кнопки «Применить».
    """
    config = {
        'columns': base_config['columns'],
        'widths': base_config.get('widths', {}),
        'filters': dict(base_config['filters']),
        'sort': list(base_config['sort']),
    }
    requested = False

    for key in FILTER_QUERY_KEYS:
        if key not in request.GET:
            continue
        requested = True
        value = (request.GET.get(key) or '').strip()
        if value:
            config['filters'][key] = value
        else:
            config['filters'].pop(key, None)

    if 'sort' in request.GET:
        requested = True
        requested_sort = (request.GET.get('sort') or '').strip()
        if not requested_sort:
            config['sort'] = []
        elif requested_sort.lstrip('-') in DOCUMENT_SORT_COLUMN_MAP:
            config['sort'] = [requested_sort]

    if folder is not None:
        requested = True
        if folder.section_id:
            config['filters']['section'] = folder.section_id
        else:
            config['filters'].pop('section', None)

    if not requested:
        return base_config

    try:
        return normalize_document_view_config(config)
    except ValueError:
        # Некорректные GET-параметры не должны ронять страницу проекта.
        return base_config


def _folder_chain(folder):
    """Возвращает путь папки от корня до текущей."""
    chain = []
    current = folder
    seen = set()
    while current is not None and current.pk not in seen:
        chain.append(current)
        seen.add(current.pk)
        current = current.parent
    return list(reversed(chain))


def _folder_has_superfolder_ancestor(folder):
    """Папка находится внутри одной из 4 корневых суперпапок T68."""
    current = folder
    seen = set()
    while current is not None and current.pk not in seen:
        if (
            current.parent_id is None
            and current.section_id is None
            and current.name in ROOT_SUPERFOLDER_NAMES
        ):
            return True
        seen.add(current.pk)
        current = current.parent
    return False


def _project_breadcrumbs(project, section=None, folder=None):
    """Хлебные крошки страницы проекта: Проект > Раздел > Папка."""
    project_url = reverse('storage:project_detail', args=[project.pk])
    crumbs = [{
        'label': project.name,
        'url': project_url,
        'active': section is None and folder is None,
    }]

    if folder is not None:
        if folder.section_id and not _folder_has_superfolder_ancestor(folder):
            crumbs.append({
                'label': f'{folder.section.code} — {folder.section.name}',
                'url': f'{project_url}?section={folder.section_id}',
                'active': False,
            })
        chain = _folder_chain(folder)
        for index, node in enumerate(chain):
            crumbs.append({
                'label': node.name,
                'url': f'{project_url}?folder={node.pk}',
                'active': index == len(chain) - 1,
            })
    elif section is not None:
        crumbs.append({
            'label': f'{section.code} — {section.name}',
            'url': f'{project_url}?section={section.pk}',
            'active': True,
        })

    return crumbs


def _document_breadcrumbs(document):
    """Хлебные крошки документа: Проект > Раздел > Папка > Документ."""
    project_url = reverse('storage:project_detail', args=[document.project_id])
    crumbs = [{
        'label': document.project.name,
        'url': project_url,
        'active': False,
    }]
    section = document.section
    if not _folder_has_superfolder_ancestor(document.folder):
        crumbs.append({
            'label': f'{section.code} — {section.name}',
            'url': f'{project_url}?section={section.pk}',
            'active': False,
        })
    for node in _folder_chain(document.folder):
        crumbs.append({
            'label': node.name,
            'url': f'{project_url}?folder={node.pk}',
            'active': False,
        })
    crumbs.append({
        'label': document.code,
        'url': '',
        'active': True,
    })
    return crumbs


def _remember_document(request, document_id):
    """Сохраняет в сессии ID и время недавних документов.

    Спринт 3: рядом с основным списком (совместимый формат — только ID)
    хранится словарь времён открытия RECENT_DOCUMENTS_TS_KEY — чипы
    «Последних документов» показывают, когда документ открывали.
    """
    recent = [
        pk
        for pk in request.session.get(RECENT_DOCUMENTS_SESSION_KEY, [])
        if isinstance(pk, int) and pk != document_id
    ]
    kept = [document_id, *recent][:RECENT_DOCUMENTS_LIMIT]
    request.session[RECENT_DOCUMENTS_SESSION_KEY] = kept

    stamps = request.session.get(RECENT_DOCUMENTS_TS_KEY, {})
    if not isinstance(stamps, dict):
        stamps = {}
    # ключи приходят строками (сессия хранится в JSON) — нормализуем к int
    kept_set = set(kept)
    normalized = {}
    for key, ts in stamps.items():
        try:
            pk = int(key)
        except (TypeError, ValueError):
            continue
        if pk in kept_set:
            normalized[pk] = ts
    normalized[document_id] = timezone.now().isoformat()
    request.session[RECENT_DOCUMENTS_TS_KEY] = normalized


def _recent_documents(request, user, project):
    """Недавние документы, отфильтрованные по текущим правам.

    Спринт 3: возвращает список словарей
    ``{'doc': Document, 'opened_at': datetime | None}`` — шаблон рисует
    чипы с типом, версией и временем открытия. Для старых сессий без
    времён ``opened_at`` равен None (чип просто не показывает время).
    """
    ids = [
        pk
        for pk in request.session.get(RECENT_DOCUMENTS_SESSION_KEY, [])
        if isinstance(pk, int)
    ]
    if not ids:
        return []

    stamps = request.session.get(RECENT_DOCUMENTS_TS_KEY, {})
    if not isinstance(stamps, dict):
        stamps = {}

    documents = {
        document.pk: document
        for document in get_accessible_documents(user).filter(
            project=project,
            pk__in=ids,
        ).select_related(
            'section',
            'current_version',
            'current_version__uploaded_by',
        )
    }
    result = []
    for pk in ids:
        doc = documents.get(pk)
        if doc is None:
            continue
        opened_at = None
        # ключ в сессии — строка (JSON), в свежезаписанном dict — int
        raw = stamps.get(pk) or stamps.get(str(pk))
        if raw:
            opened_at = parse_datetime(str(raw))
        result.append({'doc': doc, 'opened_at': opened_at})
        if len(result) >= RECENT_DOCUMENTS_LIMIT:
            break
    return result
