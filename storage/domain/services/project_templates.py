"""Шаблоны структуры проекта и пресеты разделов.

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

import re
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.db import transaction
from storage.domain.models import (
    Company,
    Folder,
    Project,
    ProjectMembership,
    Section,
    User,
)
from storage.domain.project_templates import (
    PRESETS,
    PROJECT_TEMPLATES,
    canonical_mark,
    subsection_code,
)

from storage.domain.services.common import (
    _code_prefix,
    generate_gost_code,
    logger,
)
from storage.domain.services.access import can_create_project, can_edit_project
from storage.domain.services.folders import create_folder
from storage.domain.services.project_structure import (
    _create_ird_structure,
    _ensure_root_superfolders,
    _ensure_subsection_sections,
    _fill_missing_mark,
    _get_or_create_common_section,
    _populate_project_template,
    _restore_redeployed,
)
from storage.domain.services.projects import create_project, create_section
from storage.domain.services.section_selection import (
    ALL_SECTIONS,
    PRESET_SCOPES,
    ensure_scope_allowed,
    preset_stages,
    resolve_scope_selection,
    resolve_template_selection,
)
from storage.domain.stages import STAGE_PD, STAGE_RD, is_pd_branch, normalize_stage


@transaction.atomic
def create_project_from_template(
    company: Company,
    code: str,
    name: str,
    customer_id: int | None,
    gip: User | None,
    created_by: User | None,
    template_key: str | None = None,
    base_code: str = '',
    stage: str | None = None,
    object_type: str | None = None,
    deploy_scope: str = 'rd',
    section_codes=ALL_SECTIONS,
) -> Project:
    """Создаёт проект и, при необходимости, разделы/папки из шаблона.

    Если template_key пуст и object_type указан — разворачиваются пресеты
    PRESETS по deploy_scope: 'pd' — ПД-пресет, 'rd' — РД-пресет,
    'full' — оба (ПД в ПД-ветке, РД в РД-ветке). Стадию ПД-части задаёт
    стадия проекта (см. ``preset_stages``); без стадии её задаёт область:
    'pd' → ПД, иначе РД.
    Если object_type не указан — прежний путь только по template_key.

    ``deploy_scope`` проверяется доменом (``ensure_scope_allowed``): 'full'
    (ПД+РД) для проекта стадии ПП — ``ValueError``, потому что РД-части у
    ПП-проекта нет (§1.3). Проверка стоит до создания проекта.

    ``section_codes`` — коды разделов, отмеченные пользователем в форме
    создания (пустой набор и посторонний код — ``ValueError`` до создания
    проекта). По умолчанию — ``ALL_SECTIONS``: весь набор шаблона/пресета,
    как и раньше для вызовов без выбора (команды, API, тесты).
    """
    if deploy_scope not in PRESET_SCOPES:
        raise ValueError(f"Неизвестный deploy_scope: {deploy_scope!r}")
    actor = created_by or gip
    if actor is None:
        raise ValueError("Не указан создатель проекта")
    if not can_create_project(actor):
        raise PermissionDenied("Нет прав на создание проекта")

    # Стадия проекта: legacy-алиас `P` приводится к `PD` (§1.3, правило 4) —
    # в базу неканоническое значение не пишется (перечень проверяет
    # `create_project` через `stages.ensure_known_stage`). Без стадии её
    # задаёт область разворачивания: 'pd' → ПД, иначе РД.
    if stage is None:
        stage = STAGE_PD if deploy_scope == 'pd' else STAGE_RD
    else:
        stage = normalize_stage(stage)

    # Пара «область × стадия»: 'full' для ПП отвергается (решение владельца
    # по M4) — одной проверкой здесь и в `deploy_preset_to_project`.
    ensure_scope_allowed(deploy_scope, stage)

    template = PROJECT_TEMPLATES.get(template_key)
    # Выбор пользователя проверяем до создания проекта: посторонний код или
    # пустой набор — отказ, а не проект без разделов.
    if template is not None:
        selected = resolve_template_selection(section_codes, template)
    else:
        selected = resolve_scope_selection(
            section_codes,
            object_type,
            deploy_scope,
            stage,
        )
    selected_codes = ALL_SECTIONS if selected is None else selected

    project = create_project(
        company=company,
        code=code,
        name=name,
        customer_id=customer_id,
        gip=gip,
        created_by=created_by,
        base_code=base_code,
        stage=stage,
        object_type=object_type,
    )
    stored_template_key = template_key or ''
    if project.template_key != stored_template_key:
        project.template_key = stored_template_key
        project.save(update_fields=['template_key'])
    if gip is not None:
        ProjectMembership.objects.get_or_create(
            project=project,
            user=gip,
            defaults={'role_in_project': 'gip'},
        )
    if getattr(project, '_restored_from_trash', False):
        # Старый проект восстановлен вместе с существующей структурой;
        # повторно шаблон не разворачиваем, чтобы не создавать дубликаты.
        return project

    # Легаси-шаблон: сохраняем прежнюю структуру разделов/папок.
    if template_key == 'residential' and template is not None:
        section_items = [
            item for item in template.get('sections', [])
            if selected is None or item['code'] in selected
        ]
        sections = {}
        for index, section_data in enumerate(section_items, start=1):
            section = create_section(
                project,
                section_data['code'],
                section_data['name'],
                index,
                user=actor,
                force=True,
                # Разделы приходят из шаблона: происхождение — «из
                # предустановки» (§3.2, MINOR-1 аудита). Раньше значение
                # оставалось умолчанием `manual` — ложный факт.
                origin=Section.ORIGIN_PRESET,
            )
            sections[section.code] = section

        for folder_data in template.get('folders', []):
            section = sections.get(folder_data.get('section_code'))
            if section is None:
                continue
            create_folder(
                actor,
                project,
                folder_data['name'],
                section=section,
                code=folder_data.get('code', ''),
                force=True,
            )

        return project

    # Любой новый проект получает 4 корневые суперпапки.
    if template is None:
        if object_type:
            _populate_presets(project, actor, deploy_scope, selected_codes)
        else:
            _ensure_root_superfolders(project, actor)
        return project

    _populate_project_template(project, template, actor, selected_codes)
    return project


def _strip_sub_prefix(name: str) -> str:
    """«Подраздел 5.3. Система водоотведения» → «Система водоотведения»."""
    return re.sub(r'^Подраздел\s+\d+\.\d+\.\s*', '', (name or '').strip())


_RE_SECTION_PREFIX = re.compile(r'^Раздел\s+\d+\.\s*')


def pd_volume_name(k: int, section_name: str) -> str:
    """Имя ПД-тома: «Часть {K}. {имя раздела без префикса «Раздел N. »}».

    Единая формула для пресетного пути и подсказки в форме создания папки.
    """
    title = _RE_SECTION_PREFIX.sub('', (section_name or '').strip()).strip()
    return f'Часть {k}. {title}'


def _populate_presets(
    project: Project,
    actor: User,
    deploy_scope: str,
    selected_codes=ALL_SECTIONS,
    reactivate_section_pks: set[int] | None = None,
) -> None:
    """Разворачивает пресеты PRESETS[(stage, object_type)] по deploy_scope.

    ``selected_codes`` — разделы, отмеченные пользователем в форме создания:
    на каждой стадии создаются только те коды пресета, что входят в выбор
    (``ALL_SECTIONS`` — весь пресет). Для каждой стадии из области — свой
    пресет в своей корневой папке (ПД-пресет для ПП и ПД — у ПП это ПП-пресет
    из пяти кодов, у ПД — ПД-пресет; РД-пресет для РД; стадию ПД-части
    задаёт стадия проекта, см. ``preset_stages``). Разделы создаются
    только при отсутствии (get_or_create), переименования существующих
    разделов не выполняются. Пресет РД с кодом, уже созданным ПД/ПП-пресетом
    (например, ЭОМ), не дублирует раздел: коды уникальны в проекте.

    ``reactivate_section_pks`` — разделы, которые эта же операция заархивировала
    (сейчас таких путей нет: повторное развёртывание пресета архив не снимает,
    §3.5). Параметр оставлен, чтобы правило было единым с шаблонным путём.

    Подразделы раздела ``ИОС`` разворачиваются **строками раздела**
    (``Section`` с ``parent_code='ИОС'``, коды ``ИОС1…ИОС6``, полные
    наименования ПП № 87) и одновременно папками хранения — решение
    владельца 14.12.2026. Папки остаются прежними (``{base}-ИОС{N}`` и том
    ``{base}-ИОС{N}.K``); строка раздела нужна, чтобы снимок К0-a отдавал те
    же коды, что образец пресета К0-b (§3.2/§3.3).

    ``order`` строки — сплошной номер в плоском составе проекта: подразделы
    занимают позиции сразу за своим разделом (§3.3: ``ИОС`` = 5, подразделы
    = 6…11), поэтому нумерация следующих разделов продолжается за ними
    (MAJOR-1 аудита 16.12.2026).
    """
    selected = resolve_scope_selection(
        selected_codes,
        project.object_type,
        deploy_scope,
        project.stage,
    )
    superfolders = _ensure_root_superfolders(project, actor)
    _create_ird_structure(project, actor, superfolders)
    common = _get_or_create_common_section(project)

    # ``order`` — сплошной номер строки в плоском составе проекта, включая
    # строки подразделов (MAJOR-1 аудита 16.12.2026). Счётчик общий на весь
    # проект (а не на стадию): у области 'full' ПД- и РД-ветки не должны
    # начинать нумерацию заново. Правило одно с шаблонным путём
    # (``_ensure_project_sections``) и с образцом пресета К0-b (§3.3:
    # ``ИОС`` = 5, подразделы = 6…11) и с миграцией ``0060``.
    order_counter = 0

    for stage in preset_stages(deploy_scope, project.stage):
        preset = PRESETS[(stage, project.object_type)]
        if selected is not None:
            preset = tuple(item for item in preset if item['mark'] in selected)
        pd_branch = is_pd_branch(stage)
        root = superfolders['PD' if pd_branch else 'RD']
        sections: dict[str, Section] = {}
        for item in preset:
            mark = item['mark']
            order_counter += 1
            section_obj, created = Section.objects.get_or_create(
                project=project,
                code=mark,
                defaults={
                    'name': item['name'],
                    'order': order_counter,
                    'origin': Section.ORIGIN_PRESET,
                    'canonical_mark': canonical_mark(mark),
                },
            )
            if not created:
                _fill_missing_mark(section_obj)
                _restore_redeployed(section_obj, reactivate_section_pks)
            sections[mark] = section_obj
            # Подраздел — настоящая запись раздела проекта (решение владельца
            # 14.12.2026): строки ``ИОС1…ИОС6`` с ``parent_code='ИОС'``,
            # полными наименованиями ПП № 87 и происхождением «из
            # предустановки». Пресет К0-b отдаёт те же строки (общий источник
            # кода — ``subsection_code``), поэтому расхождения «в образце
            # подразделы, в проекте их нет» больше не существует. Папки
            # подразделов и томов ниже создаются как прежде — это структура
            # хранения, а не замена записи раздела.
            if pd_branch and item.get('subsections'):
                _ensure_subsection_sections(
                    project,
                    section_obj,
                    item['subsections'],
                    reactivate_section_pks,
                )
                order_counter += len(item['subsections'])
        # Заполняем full_code только у разделов без шифра: существующие не трогаем.
        for section in project.sections.filter(full_code=''):
            section.full_code = generate_gost_code(project.base_code, section.code)
            section.save(update_fields=['full_code'])
        prefix = _code_prefix(project)
        for item in preset:
            mark = item['mark']
            section_obj = sections.get(mark, common)
            if pd_branch and item.get('subsections'):
                # ИОС-ветка — копия из _create_pd_structure (сведение на волне 1).
                section_folder = _ensure_preset_folder(
                    actor,
                    project,
                    name=item['name'],
                    section=section_obj,
                    parent=root,
                )
                # Схема (решение владельца): подраздел 5.N → {base}-ИОС{N},
                # том → {base}-ИОС{N}.K. Схема ИОС1.{N} старого пути — дефект,
                # в пресетный путь не переносится.
                # Код подраздела берётся из ``subsection_code`` — того же
                # источника, что у снимка пресета К0-b: в пресете и в проекте
                # один и тот же ``ИОС{N}`` (дефект Д7 — расхождение «в пресете
                # ИОС одной строкой, в проекте подразделы»).
                # Подраздел без шифра (code=''); шифр несёт только том {base}-ИОС{N}.K.
                for subsection in item['subsections']:
                    sub_code = f'{prefix}{subsection_code(mark, subsection)}'
                    sub_folder = _ensure_preset_folder(
                        actor,
                        project,
                        name=subsection['name'],
                        section=section_obj,
                        parent=section_folder,
                    )
                    sub_name = _strip_sub_prefix(subsection['name'])
                    _ensure_preset_folder(
                        actor,
                        project,
                        name=f'Часть 1. {sub_name}',
                        section=section_obj,
                        parent=sub_folder,
                        code=f'{sub_code}.1',
                    )
                continue
            if pd_branch:
                # ПД-марка без подразделов: папка марки + том «Часть 1. {раздел}» (МИКРО-2, МИКРО-7).
                _deploy_mark_folder(
                    project,
                    actor,
                    parent=root,
                    section_obj=section_obj,
                    name=item['name'],
                    child_name=pd_volume_name(1, item['name']),
                    child_mark_code=f'{prefix}{mark}1',
                )
                continue
            # РД-марка: комплект {prefix}{mark}1; имя комплекта — «Комплект {код}» (МИКРО-5).
            _deploy_mark_folder(
                project,
                actor,
                parent=root,
                section_obj=section_obj,
                name=item['name'],
                child_name=f'Комплект {mark}1',
                child_mark_code=f'{prefix}{mark}1',
            )


def _ensure_preset_folder(
    actor: User,
    project: Project,
    *,
    name: str,
    section: Section | None,
    parent: Folder,
    code: str = '',
) -> Folder:
    """Возвращает живую папку с тем же именем или шифром под parent, иначе создаёт.

    Идемпотентность пресетного пути: повторный вызов не дублирует папку и не
    переименовывает существующую. Совпадение по шифру нужно, чтобы не упасть
    на уникальности кода, если том переименован вручную.
    """
    lookup = Q(name=name)
    if code:
        lookup |= Q(code=code)
    existing = (
        Folder.objects.filter(project=project, parent=parent, is_deleted=False)
        .filter(lookup)
        .order_by('pk')
        .first()
    )
    if existing is not None:
        return existing
    return create_folder(
        actor,
        project,
        name=name,
        section=section,
        parent=parent,
        code=code,
        force=True,
    )


def _deploy_mark_folder(
    project: Project,
    actor: User,
    parent: Folder,
    section_obj: Section,
    name: str,
    child_name: str,
    child_mark_code: str,
) -> Folder:
    """Идемпотентный аналог _create_mark_folder для пресетного пути."""
    mark_folder = _ensure_preset_folder(
        actor,
        project,
        name=name,
        section=section_obj,
        parent=parent,
    )
    _ensure_preset_folder(
        actor,
        project,
        name=child_name,
        section=section_obj,
        parent=mark_folder,
        code=child_mark_code,
    )
    return mark_folder


def deploy_preset_to_project(
    actor: User,
    project: Project,
    deploy_scope: str,
) -> list[dict]:
    """Разворачивает пресет (stage, object_type) в существующий проект.

    deploy_scope: 'pd' — только ПД-часть, 'rd' — только РД, 'full' — обе.
    ПД-часть берёт пресет стадии проекта: у проекта ПП разворачивается
    ПП-пресет (5 кодов) по той же ПД-ветке структуры. Пара «область × стадия»
    проверяется доменом (``ensure_scope_allowed``): 'full' для проекта стадии
    ПП — ``ValueError`` (РД-части у ПП-проекта нет, §1.3), отказ приходит до
    любых записей.
    Только создаёт недостающее: существующие разделы и папки не переименовываются
    и не дублируются, повторный вызов на том же проекте возвращает пустой список.
    Возвращает список созданных сущностей (для лога): dict с ключами
    type ('section' | 'folder'), id, code, name, full_code.
    """
    if deploy_scope not in PRESET_SCOPES:
        raise ValueError(f"Неизвестный deploy_scope: {deploy_scope!r}")
    if not can_edit_project(actor, project):
        raise PermissionDenied("Нет прав на изменение структуры проекта")
    if project.is_deleted:
        raise ValueError("Проект находится в корзине")
    if not project.object_type:
        raise ValueError("У проекта не указан тип объекта (object_type)")
    ensure_scope_allowed(deploy_scope, project.stage)
    for stage in preset_stages(deploy_scope, project.stage):
        if (stage, project.object_type) not in PRESETS:
            raise ValueError(
                f"Нет пресета для стадии {stage} и типа {project.object_type}"
            )

    with transaction.atomic():
        folder_ids_before = set(
            Folder.objects.filter(project=project).values_list('pk', flat=True)
        )
        section_ids_before = set(
            Section.objects.filter(project=project).values_list('pk', flat=True)
        )
        _populate_presets(project, actor, deploy_scope)

        created: list[dict] = []
        new_sections = Section.objects.filter(project=project).exclude(
            pk__in=section_ids_before,
        ).order_by('pk')
        for section in new_sections:
            created.append({
                'type': 'section',
                'id': section.pk,
                'code': section.code,
                'name': section.name,
                'full_code': section.full_code,
            })
        new_folders = Folder.objects.filter(project=project).exclude(
            pk__in=folder_ids_before,
        ).order_by('pk')
        for folder in new_folders:
            created.append({
                'type': 'folder',
                'id': folder.pk,
                'code': folder.code,
                'name': folder.name,
                'full_code': folder.full_code,
            })

    logger.info(
        "Preset deploy scope=%s project=%s created=%d",
        deploy_scope, project.pk, len(created),
    )
    return created
