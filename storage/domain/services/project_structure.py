"""Шаблонная структура проекта и системные папки этапов.

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from storage.domain.models import Document, Folder, Project, Section, User
from storage.domain.project_templates import (
    IRD_FOLDERS,
    PD_SECTIONS,
    PROJECT_TEMPLATES,
    RD_SECTIONS,
    ROOT_SUPERFOLDERS,
    ROOT_SUPERFOLDER_NAMES,
    canonical_mark,
    subsection_code,
)

from storage.domain.services.common import _code_prefix, generate_gost_code, logger
from storage.domain.services.access import can_edit_project
from storage.domain.services.folders import create_folder
from storage.domain.services.section_lifecycle import (
    SECTION_ARCHIVED,
    mark_section_active,
    remove_section,
)
from storage.domain.services.section_selection import (
    ALL_SECTIONS,
    resolve_template_selection,
)


def _ensure_root_superfolders(project: Project, actor: User) -> dict[str, Folder]:
    """Создаёт базовые корневые папки: ИРД, ПД, РД."""
    superfolders = {}
    for index, data in enumerate(ROOT_SUPERFOLDERS, start=1):
        folder, _ = Folder.objects.get_or_create(
            project=project,
            parent=None,
            section=None,
            name=data['name'],
            defaults={
                'code': data['code'],
                'full_code': generate_gost_code(
                    project.base_code,
                    data['code'],
                ),
                'order': index,
                'zone': 'WIP',
                'created_by': actor,
            },
        )
        superfolders[data['key']] = folder
    return superfolders


def _restore_redeployed(
    section: Section,
    reactivate_section_pks: set[int] | None,
) -> None:
    """Возвращает раздел в работу, только если его архивировала эта же операция.

    §3.5: архив — состояние факта, а не признак «раздел временно убран».
    Повторное развёртывание шаблона/пресета не вправе отменять решение
    человека: раздел, заархивированный вручную, остаётся в архиве. Исключение —
    ``reset_project_structure``: раздел, который архивируется и тут же
    разворачивается заново в рамках одной операции, возвращается в работу
    (набор pk передаётся вызывающим).
    """
    if reactivate_section_pks and section.pk in reactivate_section_pks:
        mark_section_active(section)


def _fill_missing_mark(section: Section) -> None:
    """Дозаполняет марку по справочнику, если поле пусто (§3.2).

    Страховка для строк, созданных до пакета С3 или вставленных мимо
    ``create_section``/``get_or_create``: марка — производная от кода, её
    отсутствие у кода из ``CANONICAL_MARKS`` — ложный факт, а не «честное
    отсутствие».
    """
    if section.canonical_mark:
        return
    mark = canonical_mark(section.code)
    if mark is None:
        return
    section.canonical_mark = mark
    section.save(update_fields=['canonical_mark', 'updated_at'])


def _ensure_subsection_sections(
    project: Project,
    parent_section: Section,
    subsections,
    reactivate_section_pks: set[int] | None = None,
) -> dict[str, Section]:
    """Создаёт строки ``Section`` подразделов раздела (идемпотентно).

    Решение владельца (14.12.2026): **подраздел — настоящая запись раздела
    проекта**, вложенная в раздел-владелец (``parent_code``), а не только
    папка хранения. До этой правки образец пресета К0-b отдавал строки
    ``ИОС1…ИОС6``, а в проекте их не было — приёмник по §3.4 считал коды
    архивными. Теперь и развёртывание пресета (``_populate_presets``), и
    шаблонный путь создают строки раздела, поэтому расхождение закрыто на
    обоих путях.

    Правила строки:

    * ``code`` — из ``subsection_code(parent_code, subsection)`` — того же
      единственного источника, что у снимков К0-b и у шифров папок
      (``{base}-ИОС{N}`` и том ``{base}-ИОС{N}.K``); точки в коде нет.
    * ``name`` — полное наименование по ПП № 87 из справочника подразделов
      (``PD_SECTIONS``, элемент ``ИОС``): «Подраздел 5.N. …». Сокращения вида
      «ИОС2 — водоснабжение» недопустимы (решение владельца).
    * ``order`` — **сплошной порядок в плоском составе проекта**: подраздел
      стоит сразу за своим разделом, то есть ``order`` родителя + номер
      подраздела (``ИОС`` = 5 → ``ИОС1`` = 6 … ``ИОС6`` = 11). Это то же
      правило, что у образца пресета К0-b (§3.3: у ПД и ПП подразделы — 6…11)
      и у миграции ``0060``: снимок К0-a сортируется по ``order``, поэтому
      подразделы читаются сразу за строкой раздела, а не перемежаются с
      чужими разделами (MAJOR-1 аудита 16.12.2026). Строки верхнего уровня,
      идущие после ``ИОС``, при развёртывании нумеруются с учётом шести строк
      подразделов — их ``order`` продолжается за 11.
    * ``state`` — как у раздела-владельца: подраздел не появляется активным
      под архивным ``ИОС`` (§3.5, MINOR-1 аудита 16.12.2026).
    * ``origin='preset'`` — подраздел приходит из предустановки (§3.2);
      ``canonical_mark`` — по ``canonical_mark(code)``, у подразделов ИОС
      марки ГОСТ нет (``None``). ``full_code`` дозаполняется общим правилом
      ``generate_gost_code`` (``{base}-ИОС{N}``) на шаге полных шифров.

    ``reactivate_section_pks`` — разделы, архивированные этой же операцией
    (``reset_project_structure``): только они возвращаются в работу, архив,
    поставленный человеком, развёртывание не снимает (§3.5).

    Возвращает ``{code: Section}``. Повторный вызов — no-op: папки и строки
    подразделов уже существуют, дубликатов не появляется.
    """
    rows: dict[str, Section] = {}
    parent_code = parent_section.code
    base_order = int(parent_section.order or 0)
    for position, subsection in enumerate(subsections, start=1):
        code = subsection_code(parent_code, subsection)
        section_obj, created = Section.objects.get_or_create(
            project=project,
            code=code,
            defaults={
                'name': subsection['name'],
                'order': base_order + position,
                'origin': Section.ORIGIN_PRESET,
                'canonical_mark': canonical_mark(code),
                'parent_code': parent_code,
                'state': parent_section.state,
            },
        )
        if not created:
            _fill_missing_mark(section_obj)
            # Строка подраздела, заведённая мимо развёртывания (руками или
            # миграцией), получает признак вложенности: подраздел без
            # ``parent_code`` — ложный факт «верхнего уровня». Решение человека
            # «раздел ИОС3 верхнего уровня» развёртывание переворачивает, поэтому
            # факт перевешивания не остаётся тихим (MINOR-2 аудита 16.12.2026).
            if not section_obj.parent_code:
                logger.warning(
                    "Раздел %s (проект %s) заведён верхним уровнем, но по "
                    "схеме подразделов относится к «%s»: parent_code "
                    "проставлен развёртыванием",
                    code,
                    project.code,
                    parent_code,
                )
                section_obj.parent_code = parent_code
                section_obj.save(update_fields=['parent_code', 'updated_at'])
            _restore_redeployed(section_obj, reactivate_section_pks)
        rows[code] = section_obj
    return rows


def _ensure_project_sections(
    project: Project,
    actor: User,
    template: dict,
    selected_codes=ALL_SECTIONS,
    reactivate_section_pks: set[int] | None = None,
) -> dict[str, Section]:
    """Создаёт разделы-марки для проекта по шаблону (идемпотентно).

    ``selected_codes`` — набор выбранных пользователем кодов раздела:
    создаются только они. ``ALL_SECTIONS`` (значение по умолчанию, явный
    маркер) и ``None`` означают «весь набор шаблона» — прежнее поведение
    команд и тестов, которые выбор не передают. Пустой выбор и коды вне
    набора шаблона — ``ValueError`` (см. ``section_selection``).

    ``reactivate_section_pks`` — разделы, архивированные этой же операцией
    (``reset_project_structure``): только они возвращаются в работу при
    повторном развёртывании, остальные архивные остаются архивными (§3.5).

    Возвращает словарь {mark_code: Section}. COMMON не создаётся.
    Повторный вызов — no-op (разделы уже существуют).

    ``order`` раздела — сплошной номер строки в плоском составе проекта:
    строки подразделов ``ИОС`` занимают позиции за своим разделом, поэтому
    нумерация продолжается за ними (MAJOR-1 аудита 16.12.2026). Правило одно
    для шаблонного и пресетного путей и совпадает с образцом пресета К0-b
    (§3.3: ``ИОС`` = 5, подразделы = 6…11).
    """
    wanted = resolve_template_selection(selected_codes, template)
    wanted_codes = None if wanted is None else set(wanted)
    result: dict[str, Section] = {}
    seen_codes: set[str] = set()
    # ``order`` — сплошной номер строки в плоском составе проекта, включая
    # строки подразделов (MAJOR-1 аудита 16.12.2026): подраздел занимает
    # позицию за своим разделом, поэтому счётчик прибавляется и на длину
    # списка подразделов. То же правило у пресетного пути и у миграции
    # ``0060``; иначе «порядок» в К0-a и К0-b расходится, а плоский снимок
    # перемежает подразделы с чужими разделами.
    order_counter = 0

    # Собираем марки из ПД (по номерам ПП №87)
    if template.get('pd'):
        for section_data in PD_SECTIONS:
            mark = section_data['mark']
            if mark in seen_codes:
                continue
            if wanted_codes is not None and mark not in wanted_codes:
                continue
            seen_codes.add(mark)
            order_counter += 1
            section_obj, created = Section.objects.get_or_create(
                project=project,
                code=mark,
                defaults={
                    'name': section_data['name'].replace('Раздел ', ''),
                    'order': order_counter,
                    'origin': Section.ORIGIN_PRESET,
                    'canonical_mark': canonical_mark(mark),
                },
            )
            if not created:
                _fill_missing_mark(section_obj)
                _restore_redeployed(section_obj, reactivate_section_pks)
            if created:
                result[mark] = section_obj
            # Подраздел — настоящая запись раздела проекта (решение владельца
            # 14.12.2026): строки ``ИОС1…ИОС6`` с ``parent_code='ИОС'``
            # создаются и на шаблонном пути. Без этого «пересоздать
            # структуру» (``reset_project_structure`` → шаблон FULL) снова
            # оставлял бы проект без подразделов, а К0-a — без тех строк,
            # которые отдаёт К0-b.
            if section_data.get('subsections'):
                _ensure_subsection_sections(
                    project,
                    section_obj,
                    section_data['subsections'],
                    reactivate_section_pks,
                )
                order_counter += len(section_data['subsections'])

    # Собираем марки из РД (по ГОСТ Р 21.101-2026)
    if template.get('rd'):
        for section_data in RD_SECTIONS:
            mark = section_data['mark']
            if mark in seen_codes:
                continue
            if wanted_codes is not None and mark not in wanted_codes:
                continue
            seen_codes.add(mark)
            order_counter += 1
            section_obj, created = Section.objects.get_or_create(
                project=project,
                code=mark,
                defaults={
                    'name': section_data['name'],
                    'order': order_counter,
                    'origin': Section.ORIGIN_PRESET,
                    'canonical_mark': canonical_mark(mark),
                },
            )
            if not created:
                _fill_missing_mark(section_obj)
                _restore_redeployed(section_obj, reactivate_section_pks)
            if created:
                result[mark] = section_obj

    # Обновляем full_code для всех разделов проекта
    for section in project.sections.all():
        section.full_code = generate_gost_code(project.base_code, section.code)
        section.save(update_fields=['full_code'])

    return result


def _get_or_create_common_section(project: Project) -> Section:
    """Единый скрытый раздел для документов ПД/РД/ИРД."""
    section, _ = Section.objects.get_or_create(
        project=project,
        code='COMMON',
        defaults={
            'name': 'Общие документы',
            'order': 0,
            # COMMON — служебный код вне справочника: марки нет (§3.2),
            # значение задаётся явно, а не остаётся «неинициализированным».
            'canonical_mark': canonical_mark('COMMON'),
        },
    )
    return section


def _create_ird_structure(
    project: Project,
    actor: User,
    superfolders: dict[str, Folder],
) -> None:
    """Создаёт группу изысканий и прочие исходные данные (идемпотентно).

    Каждая папка ищется по (project, parent, name) и создаётся только если
    отсутствует — повторный вызов (из шаблона и из пресета) не дублирует ИРД.
    """
    root = superfolders['IRD']
    common = _get_or_create_common_section(project)

    def _ensure(name: str, parent: Folder) -> Folder:
        existing = Folder.objects.filter(
            project=project, parent=parent, name=name, is_deleted=False,
        ).first()
        if existing is not None:
            return existing
        return create_folder(
            actor,
            project,
            name=name,
            section=common,
            parent=parent,
            code='',
            force=True,
        )

    for item in IRD_FOLDERS:
        group = _ensure(item['name'], root)
        for child in item.get('children', ()):
            _ensure(child['name'], group)


def _create_mark_folder(
    project: Project,
    actor: User,
    parent: Folder,
    section_obj: Section,
    name: str,
    child_name: str,
    child_mark_code: str,
) -> Folder:
    """Общая сборка марочной папки: папка марки + вложенная папка с шифром.

    Единая реализация для шаблонного и пресетного путей. Формула шифра
    вложенной папки — ``{prefix}{mark}1`` (передаётся готовым child_mark_code).
    """
    mark_folder = create_folder(
        actor,
        project,
        name=name,
        section=section_obj,
        parent=parent,
        code='',
        force=True,
    )
    create_folder(
        actor,
        project,
        name=child_name,
        section=section_obj,
        parent=mark_folder,
        code=child_mark_code,
        force=True,
    )
    return mark_folder


def _create_pd_structure(
    project: Project,
    actor: User,
    superfolders: dict[str, Folder],
    sections: dict[str, Section] | None = None,
    selected_marks: set[str] | None = None,
) -> None:
    """Создаёт разделы ПД и папки «Часть 1» по ПП №87.

    ``selected_marks`` — выбранные пользователем коды раздела: папки
    создаются только по ним (``None`` — весь набор, прежнее поведение).

    LEGACY: шаблонный путь. Не вызывать извне модуля — для существующих проектов
    использовать deploy_preset_to_project(). Внутренние вызовы путей создания
    проекта из шаблона и _populate_project_template сохранены без изменений.
    """
    root = superfolders['PD']
    prefix = _code_prefix(project)
    common = _get_or_create_common_section(project)
    sections = sections or {}

    for section_data in PD_SECTIONS:
        mark = section_data['mark']
        if selected_marks is not None and mark not in selected_marks:
            continue
        section_obj = sections.get(mark, common)
        section_folder = create_folder(
            actor,
            project,
            name=section_data['name'],
            section=section_obj,
            parent=root,
            code='',
            force=True,
        )

        subsections = section_data.get('subsections', ())
        if subsections:
            for subsection in subsections:
                sub_folder = create_folder(
                    actor,
                    project,
                    name=subsection['name'],
                    section=section_obj,
                    parent=section_folder,
                    code='',
                    force=True,
                )
                part_code = (
                    f'{prefix}ИОС1.'
                    f"{subsection['number'].split('.')[-1]}"
                )
                create_folder(
                    actor,
                    project,
                    name=subsection['part'],
                    section=section_obj,
                    parent=sub_folder,
                    code=part_code,
                    force=True,
                )
        else:
            part_code = f"{prefix}{mark}1"
            create_folder(
                actor,
                project,
                name=section_data['part'],
                section=section_obj,
                parent=section_folder,
                code=part_code,
                force=True,
            )


def _create_rd_structure(
    project: Project,
    actor: User,
    superfolders: dict[str, Folder],
    sections: dict[str, Section] | None = None,
    selected_marks: set[str] | None = None,
) -> None:
    """Создаёт марки РД и папки «Комплект 1» по ГОСТ Р 21.101-2026.

    ``selected_marks`` — выбранные пользователем коды раздела: папки
    создаются только по ним (``None`` — весь набор, прежнее поведение).

    LEGACY: шаблонный путь. Не вызывать извне модуля — для существующих проектов
    использовать deploy_preset_to_project(). Внутренние вызовы путей создания
    проекта из шаблона и _populate_project_template сохранены без изменений.
    """
    root = superfolders['RD']
    prefix = _code_prefix(project)
    common = _get_or_create_common_section(project)
    sections = sections or {}

    for section_data in RD_SECTIONS:
        mark = section_data['mark']
        if selected_marks is not None and mark not in selected_marks:
            continue
        section_obj = sections.get(mark, common)
        _create_mark_folder(
            project,
            actor,
            parent=root,
            section_obj=section_obj,
            name=section_data['name'],
            child_name=section_data['name'],
            child_mark_code=f'{prefix}{mark}1',
        )


def _populate_project_template(
    project: Project,
    template: dict,
    actor: User,
    selected_codes=ALL_SECTIONS,
    reactivate_section_pks: set[int] | None = None,
) -> None:
    """Создаёт только базовый верхний каркас выбранного шаблона.

    ``selected_codes`` — выбранные пользователем разделы: и разделы, и папки
    создаются только по ним (``ALL_SECTIONS`` — весь набор шаблона).

    ``reactivate_section_pks`` — pk разделов, которые эта операция только что
    заархивировала (см. ``_restore_redeployed``); по умолчанию архивные
    разделы не возвращаются в работу.
    """
    wanted = resolve_template_selection(selected_codes, template)
    selected_marks = None if wanted is None else set(wanted)
    superfolders = _ensure_root_superfolders(project, actor)
    _create_ird_structure(project, actor, superfolders)
    sections = _ensure_project_sections(
        project,
        actor,
        template,
        selected_codes,
        reactivate_section_pks,
    )
    if template.get('pd'):
        _create_pd_structure(project, actor, superfolders, sections, selected_marks)
    if template.get('rd'):
        _create_rd_structure(project, actor, superfolders, sections, selected_marks)


@transaction.atomic
def reset_project_structure(actor: User, project: Project) -> dict:
    """Удаляет папки проекта и заново разворачивает базовый шаблон."""
    if not can_edit_project(actor, project):
        raise PermissionDenied("Нет прав на пересоздание структуры проекта")
    if project.is_deleted:
        raise ValueError("Проект находится в корзине")

    if Document.objects.filter(project=project, is_deleted=False).exists():
        raise ValidationError(
            "Нельзя пересоздать структуру, пока в проекте есть загруженные "
            "документы. Удалите их сначала."
        )

    template_key = project.template_key or 'FULL'
    template = PROJECT_TEMPLATES.get(template_key)
    if template is None or template_key == 'residential':
        # Легаси-проекты без сохранённого ключа получают полный каркас.
        template_key = 'FULL'
        template = PROJECT_TEMPLATES['FULL']

    roots = Folder.objects.filter(
        project=project,
        parent=None,
        section=None,
    ).exclude(is_system_zone=True)
    removed_folders = roots.delete()[0]
    # Старые технические Section убираем по правилу §3.5: раздел с документами
    # (в том числе из корзины) или с назначениями уходит в архив, а не в
    # удаление — иначе CASCADE унёс бы историю документов, а PROTECT на
    # назначениях уронил бы пересоздание структуры.
    archived_pks: set[int] = set()
    removed_sections = 0
    for section in Section.objects.filter(project=project):
        if remove_section(section) == SECTION_ARCHIVED:
            archived_pks.add(section.pk)
        else:
            removed_sections += 1

    _ensure_project_zones(project, actor)
    before_folders = Folder.objects.filter(project=project).count()
    before_sections = Section.objects.filter(project=project).count()

    # Раздел, заархивированный этим же пересозданием, возвращается в работу
    # вместе с повторным развёртыванием (решение человека не отменяется —
    # архивными остаются только разделы вне шаблона, §3.5).
    _populate_project_template(
        project,
        template,
        actor,
        reactivate_section_pks=archived_pks,
    )
    if project.template_key != template_key:
        project.template_key = template_key
        project.save(update_fields=['template_key'])

    return {
        'removed_folders': removed_folders,
        'removed_sections': removed_sections,
        # Сколько разделов осталось в архиве после пересоздания: разделы,
        # вернувшиеся в работу повторным развёртыванием, сюда не входят
        # (MINOR-2 аудита: раньше число означало «заархивировано по ходу»,
        # а читалось как «архивных», и пара «1 архивирован / 0 архивных»
        # вводила в заблуждение).
        'archived_sections': Section.objects.filter(
            project=project,
            state=Section.STATE_ARCHIVED,
        ).count(),
        'created_folders': (
            Folder.objects.filter(project=project).count() - before_folders
        ),
        'created_sections': (
            Section.objects.filter(project=project).count() - before_sections
        ),
        'template_key': template_key,
    }


def _ensure_project_zones(project: Project, user: User | None = None) -> bool:
    """Создаёт зоны для проекта, если не все 4 канонические зоны существуют.

    Проверяет наличие всех 4 канонических зон (WIP, SHARED, PUBLISHED, ARCHIVE).
    Создаёт только отсутствующие. Идемпотентно — не создаёт дубликаты.

    Возвращает True, если зоны были созданы (проект был без зон).
    """
    existing_zones = set(
        Folder.objects.filter(
            project=project,
            zone__in=dict(Folder.ZONE_CHOICES),
            is_system_zone=True,
            code='',
            parent__isnull=True,
            section__isnull=True,
        ).values_list('zone', flat=True)
    )
    required_zones = {code for code, _ in Folder.ZONE_CHOICES}
    missing_zones = required_zones - existing_zones
    if not missing_zones:
        return False

    zone_name_map = {
        'WIP': '01. В работе',
        'SHARED': '02. На согласовании',
        'PUBLISHED': '03. Опубликовано',
        'ARCHIVE': '04. Архив',
    }
    zone_order_map = {
        'WIP': 1,
        'SHARED': 2,
        'PUBLISHED': 3,
        'ARCHIVE': 4,
    }
    actor = user or project.created_by
    for zone in missing_zones:
        # Переименованная зона до миграции: ищем корневую папку с тем же
        # zone, но не структурный корень ИРД/ПД/РД.
        existing = Folder.objects.filter(
            project=project,
            parent__isnull=True,
            section__isnull=True,
            zone=zone,
            is_deleted=False,
        ).exclude(name__in=ROOT_SUPERFOLDER_NAMES).first()
        if existing is not None:
            if not existing.is_system_zone:
                existing.is_system_zone = True
                existing.save(update_fields=['is_system_zone'])
            continue
        Folder.objects.create(
            project=project,
            section=None,
            parent=None,
            name=zone_name_map[zone],
            order=zone_order_map[zone],
            zone=zone,
            is_system_zone=True,
            created_by=actor,
        )
    return True
