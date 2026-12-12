"""Папки: дерево, шифры, создание, перемещение, удаление.

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

from collections import defaultdict
from django.db.models import Count, Max, Q
from storage.domain.models import Document, Folder, Project, Section, User
from storage.domain.project_templates import ROOT_SUPERFOLDER_NAMES

from storage.domain.services.common import (
    _is_canonical_zone_folder,
    generate_gost_code,
)
from storage.domain.services.access import (
    _ensure_content_manager,
    _ensure_project_access,
    get_accessible_sections,
)


def _folder_code_chain(folder: Folder | None) -> list[str]:
    """Коды папки и всех её родителей в порядке от корня к потомку."""
    codes = []
    current = folder
    while current is not None:
        code = (current.code or '').strip()
        if code:
            codes.append(code)
        current = current.parent
    codes.reverse()
    return codes


def _folder_full_code(
    project: Project,
    section: Section | None,
    parent: Folder | None,
    code: str,
) -> str:
    """Полный ГОСТ-шифр папки.

    Для корневой папки раздела: ``base_code-section.code-code``.
    Для подпапки: ``parent.full_code-code``.
    """
    code = (code or '').strip()
    if (
        code
        and project.base_code
        and code.startswith(f'{project.base_code}-')
    ):
        # Пользователь ввёл полный шифр (например, 20138-ПЗ1) — сохраняем его.
        return code
    if parent is not None and parent.full_code:
        return f'{parent.full_code}-{code}' if code else parent.full_code
    # Fallback для старых папок без full_code: собираем цепочку кодов.
    codes = _folder_code_chain(parent)
    if code:
        codes.append(code)
    return generate_gost_code(
        project.base_code,
        section.code if section is not None else '',
        *codes,
    )


def _folder_subtree_ids(folder: Folder) -> set[int]:
    ids = {folder.pk}
    frontier = [folder.pk]
    while frontier:
        children = list(
            Folder.objects.filter(parent_id__in=frontier).values_list('pk', flat=True)
        )
        frontier = [pk for pk in children if pk not in ids]
        ids.update(frontier)
    return ids


def _folder_code_exists(
    project: Project,
    section: Section | None,
    code: str,
    parent: Folder | None = None,
    exclude: Folder | None = None,
) -> bool:
    if not code:
        return False
    qs = Folder.objects.filter(
        project=project,
        section=section,
        parent=parent,
        code=code,
        is_deleted=False,
    )
    if exclude is not None:
        qs = qs.exclude(pk=exclude.pk)
    return qs.exists()


def get_folder_mark_id(folder: Folder | None) -> str | None:
    """Стабильный идентификатор марки/раздела папки.

    Для старой структуры марка определяется по Section (АР, КР и т.п.).
    Для новой структуры все папки сидят в COMMON, поэтому марка — это
    верхнеуровневая папка внутри суперпапки ПД/РД/ИРД.
    """
    if folder is None:
        return None

    section = folder.section
    if section is not None and section.code != 'COMMON':
        return f'section:{section.code or section.pk}'

    current = folder
    while current is not None:
        parent = current.parent
        if (
            parent is not None
            and parent.parent_id is None
            and parent.name in ROOT_SUPERFOLDER_NAMES
        ):
            return f'folder:{current.pk}'
        current = parent
    return None


def _is_absolute_folder_code(project: Project, code: str) -> bool:
    base_code = (project.base_code or '').strip()
    code = (code or '').strip()
    return bool(base_code and code.startswith(f'{base_code}-'))


def _next_folder_code(
    project: Project,
    section: Section | None,
    parent: Folder | None = None,
) -> str:
    codes = set(
        Folder.objects.filter(
            project=project,
            section=section,
            parent=parent,
            code__gt='',
            is_deleted=False,
        ).values_list('code', flat=True)
    )
    index = 1
    while str(index).zfill(2) in codes:
        index += 1
    return str(index).zfill(2)


def create_folder(
    user: User,
    project: Project,
    name: str,
    section: Section | None = None,
    parent: Folder | None = None,
    code: str = '',
    full_code: str = '',
    force: bool = False,
) -> Folder:
    """Создаёт папку проекта или вложенную папку."""
    if not force:
        _ensure_content_manager(user, project)
    name = (name or '').strip()
    if not name:
        raise ValueError("Название папки обязательно")

    if section is not None and section.project_id != project.pk:
        raise ValueError("Раздел относится к другому проекту")

    if parent is not None:
        if parent.project_id != project.pk:
            raise ValueError("Родительская папка относится к другому проекту")
        if parent.is_deleted:
            raise ValueError("Нельзя создать папку внутри удалённой папки")
        if _is_canonical_zone_folder(parent) or parent.zone != 'WIP':
            raise ValueError(
                "Нельзя создавать папки внутри системной папки этапа — "
                "используйте разделы проекта"
            )
        if parent.section_id is not None:
            if section is not None and section.pk != parent.section_id:
                raise ValueError("Раздел папки не совпадает с разделом родителя")
            section = parent.section

    max_order = Folder.objects.filter(project=project, parent=parent).aggregate(
        Max('order')
    )['order__max']
    folder_zone = 'WIP'
    if parent is not None:
        folder_zone = parent.zone or 'WIP'
    code = (code or '').strip()
    absolute_code = _is_absolute_folder_code(project, code)
    if not code:
        # Автонумерация — только для корневых папок раздела/проекта.
        # Подпапка без кода сохраняется без номера; её шифр = шифр родителя.
        if parent is None:
            code = _next_folder_code(project, section, parent)
    elif _folder_code_exists(project, section, code, parent=parent):
        raise ValueError('Папка с таким кодом уже существует в этой папке')
    folder_full_code = (full_code or '').strip() or (
        code if absolute_code else _folder_full_code(
            project,
            section,
            parent,
            code,
        )
    )
    return Folder.objects.create(
        project=project,
        section=section,
        parent=parent,
        name=name,
        code=code,
        full_code=folder_full_code,
        order=(max_order or 0) + 1,
        zone=folder_zone,
        created_by=user,
    )


def rename_folder(
    user: User,
    folder: Folder,
    name: str,
    code: str | None = None,
) -> Folder:
    """Переименовывает папку и, при необходимости, меняет ГОСТ-код."""
    _ensure_content_manager(user, folder.project)
    name = (name or '').strip()
    if not name:
        raise ValueError("Название папки обязательно")
    update_fields = ['name']
    folder.name = name
    if code is not None:
        code = (code or '').strip()
        if not code and folder.parent is None:
            raise ValueError('Код папки обязателен')
        if code and _folder_code_exists(
            folder.project,
            folder.section,
            code,
            parent=folder.parent,
            exclude=folder,
        ):
            raise ValueError('Папка с таким кодом уже существует в этой папке')
        folder.code = code
        update_fields.append('code')
    folder.save(update_fields=update_fields)
    if code is not None:
        # Меняется собственный шифр и шифры всех вложенных папок.
        _refresh_folder_subtree(folder, folder.section)
    return folder


def rename_section(
    user: User,
    section: Section,
    name: str,
    code: str | None = None,
) -> Section:
    """Переименовывает раздел и пересчитывает шифры его папок.

    Правка значения раздела человеком в СОД **снимает пометку «задано ГИП»**
    (§3.2/§3.7 контракта спайна): у раздела, заведённого заданием
    (``origin="assigned"``), происхождение становится ``manual``, а пара
    ``assigned_by_label`` / ``assigned_at`` очищается. Дальше значение живёт
    как обычное правое СОД, и снимок К0-a перестаёт показывать признак задания.

    Пометка снимается **только при реальном изменении** значимых полей
    (``name``/``code``). Форма переименования отправляет их всегда, поэтому
    безусловное снятие стирало бы признак задания при «открыть раздел и
    нажать Сохранить», а это не правка (то же правило, что в
    ``update_project``).
    """
    _ensure_content_manager(user, section.project)
    name = (name or '').strip()
    if not name:
        raise ValueError("Название раздела обязательно")
    # Сравнение — со значением **до** присваивания: иначе «изменилось» было бы
    # тождественно «вызвали».
    changed = name != (section.name or '')
    section.name = name
    update_fields = ['name']
    if code is not None:
        code = (code or '').strip()
        if not code:
            raise ValueError("Код раздела обязателен")
        changed = changed or code != (section.code or '')
        section.code = code
        section.full_code = generate_gost_code(section.project.base_code, code)
        update_fields.extend(['code', 'full_code'])
    if changed and section.origin == Section.ORIGIN_ASSIGNED:
        section.origin = Section.ORIGIN_MANUAL
        section.assigned_by_label = None
        section.assigned_at = None
        update_fields.extend(['origin', 'assigned_by_label', 'assigned_at'])
    section.save(update_fields=update_fields)
    for folder in Folder.objects.filter(
        section=section, parent__isnull=True, is_deleted=False
    ):
        _refresh_folder_subtree(folder, section)
    return section


def get_folder_tree(user: User, project: Project) -> list[Folder]:
    """Возвращает корневые папки проекта с вложенными children_tree."""
    _ensure_project_access(user, project)
    accessible_sections = get_accessible_sections(user, project)
    folders = list(
        Folder.objects.filter(
            project=project,
            is_deleted=False,
        )
        .filter(Q(section__in=accessible_sections) | Q(section__isnull=True))
        # Спринт 8: шаблон дерева обращается к folder.parent — без
        # select_related это запрос на каждый узел.
        .select_related(
            'section',
            'parent',
            'parent__parent',
            'parent__parent__parent',
        )
        .annotate(
            document_count=Count(
                'documents',
                filter=Q(documents__is_deleted=False),
                distinct=True,
            )
        )
        .order_by('order', 'name')
    )
    by_parent = defaultdict(list)
    for folder in folders:
        folder.children_tree = []
        by_parent[folder.parent_id].append(folder)
    for folder in folders:
        folder.children_tree = by_parent[folder.pk]

    def _fill_subtree_counts(node: Folder) -> int:
        total = node.document_count
        for child in node.children_tree:
            total += _fill_subtree_counts(child)
        node.subtree_document_count = total
        return total

    for folder in by_parent[None]:
        _fill_subtree_counts(folder)

    return by_parent[None]


def get_flat_folders(user: User, project: Project):
    """Плоский список активных папок для выбора при перемещении."""
    _ensure_project_access(user, project)
    accessible_sections = get_accessible_sections(user, project)
    return (
        Folder.objects.filter(
            project=project,
            is_deleted=False,
        )
        .filter(Q(section__in=accessible_sections) | Q(section__isnull=True))
        .select_related('section')
        .order_by('section__order', 'order', 'name')
    )


def _refresh_folder_subtree(folder: Folder, section: Section | None) -> None:
    folder.section = section
    folder.full_code = _folder_full_code(
        folder.project,
        section,
        folder.parent,
        folder.code,
    )
    folder.save(update_fields=['section', 'full_code'])
    for child in Folder.objects.filter(parent=folder, is_deleted=False):
        _refresh_folder_subtree(child, section)


def move_folder(
    user: User,
    folder: Folder,
    parent: Folder | None = None,
    section: Section | None = None,
    to_project_root: bool = False,
    allow_section_change: bool = False,
) -> Folder:
    """Перемещает папку в другую папку, раздел или в корень проекта."""
    _ensure_content_manager(user, folder.project)
    if folder.is_deleted:
        raise ValueError("Нельзя перемещать папку из корзины")

    if parent is not None:
        if parent.project_id != folder.project_id:
            raise ValueError("Папка относится к другому проекту")
        if parent.is_deleted:
            raise ValueError("Нельзя переместить папку в удалённую папку")
        if parent.pk == folder.pk:
            raise ValueError("Нельзя переместить папку в саму себя")
        if parent.pk in _folder_subtree_ids(folder):
            raise ValueError("Нельзя переместить папку в собственный потомок")
        if _is_canonical_zone_folder(parent) or parent.zone != 'WIP':
            raise ValueError(
                "Нельзя перемещать папки внутрь системной папки этапа"
            )
        new_section = parent.section
    elif section is not None:
        if section.project_id != folder.project_id:
            raise ValueError("Раздел относится к другому проекту")
        new_section = section
    elif to_project_root:
        new_section = None
    else:
        new_section = folder.section

    # Обычный DnD папок не должен менять раздел/марку: иначе папка
    # с документами может уехать в чужую марку.
    section_changed = (
        (new_section.pk if new_section is not None else None)
        != folder.section_id
    )
    if parent is not None:
        target_mark_id = get_folder_mark_id(parent)
    elif section is not None and section.code != 'COMMON':
        target_mark_id = f'section:{section.code or section.pk}'
    else:
        target_mark_id = None
    current_mark_id = get_folder_mark_id(folder)
    mark_changed = bool(
        current_mark_id
        and target_mark_id
        and current_mark_id != target_mark_id
    )
    if (section_changed or mark_changed) and not allow_section_change:
        raise ValueError(
            'Для смены марки используйте кнопку "Сменить раздел"'
        )

    subtree_ids = _folder_subtree_ids(folder)
    subtree_documents = Document.objects.filter(
        folder_id__in=subtree_ids,
        is_deleted=False,
    )
    if section_changed and new_section is None and subtree_documents.exists():
        raise ValueError(
            "Нельзя переместить папку с документами в корень без раздела"
        )

    if _folder_code_exists(
        folder.project,
        new_section,
        folder.code,
        parent=parent,
        exclude=folder,
    ):
        raise ValueError('Папка с таким кодом уже существует в этой папке')

    folder.parent = parent
    folder.save(update_fields=['parent'])
    _refresh_folder_subtree(folder, new_section)
    if section_changed and new_section is not None:
        subtree_documents.update(section=new_section)
    return folder


def reorder_folders(user: User, project: Project, folder_ids: list[int]) -> int:
    """Сохраняет порядок папок (порядок id в списке)."""
    _ensure_content_manager(user, project)
    valid_ids = []
    for raw in folder_ids:
        try:
            valid_ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    existing = set(
        Folder.objects.filter(
            project=project,
            pk__in=valid_ids,
            is_deleted=False,
        ).values_list('pk', flat=True)
    )
    updated = 0
    for index, folder_id in enumerate(valid_ids):
        if folder_id not in existing:
            continue
        Folder.objects.filter(pk=folder_id).update(order=index)
        updated += 1
    return updated
