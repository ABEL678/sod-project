"""Проекты, разделы и заказчики.

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from storage.domain.models import (
    Company,
    Customer,
    Document,
    Folder,
    Project,
    ProjectMembership,
    Section,
    User,
)

from storage.domain.services.common import (
    _is_canonical_zone_folder,
    generate_gost_code,
    logger,
)
from storage.domain.services.access import (
    _check_company_access,
    _ensure_content_manager,
    _validate_gip_role,
    can_archive_project,
    can_create_project,
    can_delete_project,
    can_edit_project,
    can_restore_project,
)
from storage.domain.services.folders import _folder_full_code
from storage.domain.services.project_structure import _ensure_project_zones
from storage.domain.project_templates import canonical_mark
from storage.domain.stages import ensure_known_stage


def resolve_customer_name(company: Company, name: str | None) -> Customer | None:
    """Маршрутизация внешнего API: имя заказчика -> карточка компании.

    Используется только входом API (строка не хранится в проекте). Карточка
    создаётся при первом упоминании; пустое имя -> None.
    """
    name = (name or '').strip()
    if not name:
        return None
    customer, _ = Customer.objects.get_or_create(company=company, name=name)
    return customer


def create_customer(user: User, company: Company, name: str) -> Customer:
    """Создаёт карточку организации-заказчика. Точный дубль имени в компании — отказ."""
    if not _check_company_access(user, company.pk):
        raise PermissionDenied("Нет прав на создание заказчика в этой компании")
    name = (name or '').strip()
    if not name:
        raise ValueError("Наименование организации обязательно")
    if Customer.objects.filter(company=company, name=name).exists():
        raise ValueError("Организация с таким наименованием уже есть")
    return Customer.objects.create(company=company, name=name)


def list_customers(company: Company):
    """Карточки организаций-заказчиков компании."""
    return Customer.objects.filter(company=company).order_by('name')


def _customer_in_company(company: Company, customer_id: int | None) -> Customer | None:
    """Карточка заказчика по id; она обязана принадлежать компании проекта."""
    if customer_id in (None, ''):
        return None
    customer = Customer.objects.filter(pk=customer_id, company=company).first()
    if customer is None:
        raise ValueError("Заказчик не найден в компании проекта")
    return customer


def create_project(
    company: Company,
    code: str,
    name: str,
    customer_id: int | None = None,
    gip: User | None = None,
    created_by: User | None = None,
    base_code: str = '',
    stage: str | None = None,
    object_type: str | None = None,
) -> Project:
    """Создает проект в указанной компании.

    Создатель по умолчанию — ГИП. Создатель и ГИП должны принадлежать компании,
    если они не superuser.

    Стадия проходит :func:`storage.domain.stages.ensure_known_stage`: legacy
    ``P`` нормализуется до ``PD``, неизвестное значение (``EP``/``ЭП``/``p``…)
    отвергается ``ValueError`` **до** записи в базу — и при создании, и в
    ветке восстановления из корзины.

    ``object_type`` в ветке восстановления — ручная правка значения в СОД: если
    значение меняется, признак «задано ГИП» снимается (``object_type_source``
    становится ``sod``), иначе возвращённый из корзины проект остался бы с
    ложным источником (§3.1/§3.7 контракта спайна).
    """
    actor = created_by or gip
    if actor is None:
        raise ValueError("Не указан создатель проекта")
    if not can_create_project(actor):
        raise PermissionDenied("Нет прав на создание проекта")

    _validate_gip_role(gip)

    code = (code or '').strip()
    name = (name or '').strip()
    if not code or not name:
        raise ValueError("Шифр и название проекта обязательны")

    # Стадия: сначала нормализация (legacy `P` → `PD`), затем проверка перечня
    # (§1.3). Валидация стоит до любых записей, поэтому отказ не оставляет
    # после себя ни проекта, ни восстановленной карточки.
    stage = ensure_known_stage(stage) or None

    if not _check_company_access(actor, company.pk):
        raise PermissionDenied("Нет прав на создание проекта в этой компании")
    if gip is not None and not _check_company_access(gip, company.pk):
        raise PermissionDenied("ГИП должен принадлежать компании проекта")

    existing = Project.objects.filter(code=code).first()
    restored = False
    if existing is not None:
        if not existing.is_deleted:
            raise ValueError("Проект с таким шифром уже существует")
        if existing.company_id != company.pk:
            raise ValueError(
                "Проект с таким шифром находится в корзине другой компании"
            )
        # Мягко удалённый проект восстанавливаем и перезаписываем карточку.
        project = existing
        old_base_code = project.base_code
        project.company = company
        project.base_code = (base_code or '').strip()
        project.name = name
        project.customer_org = _customer_in_company(company, customer_id)
        project.created_by = actor
        project.status = 'active'
        project.is_deleted = False
        project.deleted_at = None
        if stage:
            project.stage = stage
        update_fields = [
            'company',
            'base_code',
            'name',
            'customer_org',
            'created_by',
            'status',
            'is_deleted',
            'deleted_at',
            'stage',
            'object_type',
        ]
        if object_type and object_type != project.object_type:
            # Смена значения при восстановлении — ручная правка в СОД, а не
            # задание ГИП: пометка «задано ГИП» снимается вместе со значением
            # (§3.7), иначе удалённый проект с ``source="gip"`` возвращался бы
            # к жизни с ложным источником и снимок К0-a врал бы о том, кто
            # задал тип объекта.
            project.object_type = object_type
            project.object_type_source = Project.OBJECT_TYPE_SOURCE_SOD
            update_fields.append('object_type_source')
        project.save(update_fields=update_fields)
        # Состав команды: старый ГИП снимается, новый (если задан) назначается.
        project.memberships.filter(role_in_project='gip').update(
            role_in_project='developer'
        )
        if gip is not None:
            ProjectMembership.objects.update_or_create(
                project=project,
                user=gip,
                defaults={'role_in_project': 'gip'},
            )
        if old_base_code != project.base_code:
            _refresh_project_full_codes(project, old_base_code)
        restored = True
    else:
        project = Project.objects.create(
            company=company,
            code=code,
            base_code=(base_code or '').strip(),
            name=name,
            customer_org=_customer_in_company(company, customer_id),
            status='active',
            created_by=actor,
            stage=stage,
            object_type=object_type or None,
        )
        if gip is not None:
            ProjectMembership.objects.create(
                project=project,
                user=gip,
                role_in_project='gip',
            )

    _ensure_project_zones(project, actor)
    project._restored_from_trash = restored
    return project


_UNSET = object()


def _refresh_project_full_codes(
    project: Project,
    old_base_code: str | None = None,
) -> None:
    """Пересчитывает ГОСТ-шифры разделов и папок после смены base_code."""
    for section in project.sections.all():
        section.full_code = generate_gost_code(project.base_code, section.code)
        section.save(update_fields=['full_code'])

    def refresh(folder: Folder) -> None:
        old_code = (folder.code or '').strip()
        if old_base_code and old_code.startswith(f'{old_base_code}-'):
            # Абсолютный пользовательский шифр: меняем только префикс базы.
            folder.code = f'{project.base_code}{old_code[len(old_base_code):]}'
            folder.full_code = folder.code
            folder.save(update_fields=['code', 'full_code'])
        else:
            folder.full_code = _folder_full_code(
                project,
                folder.section,
                folder.parent,
                folder.code,
            )
            folder.save(update_fields=['full_code'])
        for child in Folder.objects.filter(parent=folder, is_deleted=False):
            refresh(child)

    for root in Folder.objects.filter(
        project=project,
        parent__isnull=True,
        is_deleted=False,
    ):
        if _is_canonical_zone_folder(root):
            continue
        refresh(root)


def update_project(
    user: User,
    project: Project,
    *,
    code: str | None = None,
    name: str | None = None,
    customer_id: int | None | object = _UNSET,
    base_code: str | None = None,
    status: str | None = None,
    stage: str | None | object = _UNSET,
    gip: User | None | object = _UNSET,
    object_type: str | None | object = _UNSET,
) -> Project:
    """Обновляет карточку проекта с проверкой прав.

    customer_id: id карточки заказчика; None — снять заказчика; _UNSET — не менять.

    Стадия проходит ту же пару «нормализация → проверка перечня», что и при
    создании (:func:`storage.domain.stages.ensure_known_stage`): legacy ``P``
    сохраняется как ``PD``, ``EP``/``ЭП``/``p``/``XX`` — ``ValueError`` с
    фактическим значением. Смена стадии у развёрнутого проекта разрешена и
    состав разделов не пересобирает (см. ``docs/ARCHITECTURE.md``).

    ``object_type`` — правка типа объекта человеком в СОД (§3.1/§3.7 контракта
    спайна): значение проверяется по ``Project.OBJECT_TYPE_CHOICES``, а при
    изменении **снимается признак «задано ГИП»** — ``object_type_source``
    возвращается к ``sod`` (нет значения — ``None``). Так значение, пришедшее
    разовым заданием ГИП, после ручной правки живёт как обычное. Пересохранение
    того же значения (форма отправила то же) пометку не снимает: правкой это не
    является.
    """
    if not can_edit_project(user, project):
        raise PermissionDenied("Нет прав на редактирование проекта")

    update_fields = []

    if code is not None:
        code = code.strip()
        if not code:
            raise ValueError("Шифр проекта обязателен")
        if Project.objects.filter(code=code).exclude(pk=project.pk).exists():
            raise ValueError("Проект с таким шифром уже существует")
        project.code = code
        update_fields.append('code')

    if name is not None:
        name = name.strip()
        if not name:
            raise ValueError("Название проекта обязательно")
        project.name = name
        update_fields.append('name')

    if customer_id is not _UNSET:
        project.customer_org = _customer_in_company(project.company, customer_id)
        update_fields.append('customer_org')

    base_changed = False
    if base_code is not None:
        base_code = base_code.strip()
        if base_code != project.base_code:
            project.base_code = base_code
            update_fields.append('base_code')
            base_changed = True

    if status is not None and status != project.status:
        if not can_archive_project(user, project):
            raise PermissionDenied("Менять статус проекта может только администратор")
        if status not in dict(Project.STATUS_CHOICES):
            raise ValueError("Неверный статус проекта")
        project.status = status
        update_fields.append('status')

    if stage is not _UNSET:
        stage = ensure_known_stage(stage) or None
        if stage != project.stage:
            project.stage = stage
            update_fields.append('stage')

    if object_type is not _UNSET:
        object_type = (object_type or '').strip() or None
        if object_type is not None and object_type not in dict(
            Project.OBJECT_TYPE_CHOICES,
        ):
            raise ValueError(f"Неизвестный тип объекта: {object_type!r}")
        if object_type != project.object_type:
            project.object_type = object_type
            update_fields.append('object_type')
            # Ручная правка значения в СОД снимает пометку «задано ГИП»
            # (§3.7: «после ручной правки значения в СОД признак снимается»).
            project.object_type_source = (
                Project.OBJECT_TYPE_SOURCE_SOD if object_type else None
            )
            update_fields.append('object_type_source')

    if gip is not _UNSET:
        current = project.gip
        gip_changed = (gip.pk if gip is not None else None) != (
            current.pk if current is not None else None
        )
        if gip is not None and gip_changed:
            if not _check_company_access(gip, project.company_id):
                raise PermissionDenied("ГИП должен принадлежать компании проекта")
            _validate_gip_role(gip)
        if gip_changed:
            # Явная замена ГИП: в одной транзакции прежний понижается, новый назначается.
            # Инвариант «у проекта один ГИП» сохраняется; протокол — в логе.
            with transaction.atomic():
                previous = list(
                    project.memberships.filter(role_in_project='gip').select_related('user')
                )
                project.memberships.filter(role_in_project='gip').update(
                    role_in_project='developer'
                )
                if gip is not None:
                    ProjectMembership.objects.update_or_create(
                        project=project,
                        user=gip,
                        defaults={'role_in_project': 'gip'},
                    )
            logger.info(
                "Смена ГИП проекта %s: %s -> %s, кто=%s",
                project.code,
                ', '.join(m.user.username for m in previous) or '—',
                gip.username if gip is not None else '—',
                user.username,
            )

    if update_fields:
        project.save(update_fields=update_fields)
    if base_changed:
        _refresh_project_full_codes(project)
    return project


def archive_project(user: User, project: Project) -> Project:
    """Переводит проект в архив."""
    if not can_archive_project(user, project):
        raise PermissionDenied("Нет прав на архивирование проекта")
    if project.status != 'archived':
        project.status = 'archived'
        project.save(update_fields=['status'])
    return project


@transaction.atomic
def delete_project(user: User, project: Project) -> Project:
    """Мягко удаляет проект и его активное содержимое."""
    if not can_delete_project(user, project):
        raise PermissionDenied("Нет прав на удаление проекта")
    now = timezone.now()
    project.is_deleted = True
    project.deleted_at = now
    project.status = 'archived'
    project.save(update_fields=['is_deleted', 'deleted_at', 'status'])

    Folder.objects.filter(
        project=project,
        is_deleted=False,
    ).update(
        is_deleted=True,
        deleted_at=now,
        deleted_with_project=True,
    )
    Document.objects.filter(
        project=project,
        is_deleted=False,
    ).update(
        is_deleted=True,
        deleted_at=now,
        deleted_with_project=True,
    )
    return project


@transaction.atomic
def restore_project(user: User, project: Project) -> Project:
    """Восстанавливает проект и его содержимое, удалённое вместе с ним."""
    if not can_restore_project(user, project):
        raise PermissionDenied("Нет прав на восстановление проекта")
    if not project.is_deleted:
        raise ValueError("Проект не находится в корзине")

    project.is_deleted = False
    project.deleted_at = None
    project.status = 'active'
    project.save(update_fields=['is_deleted', 'deleted_at', 'status'])

    Folder.objects.filter(
        project=project,
        is_deleted=True,
        deleted_with_project=True,
    ).update(
        is_deleted=False,
        deleted_at=None,
        deleted_with_project=False,
    )
    Document.objects.filter(
        project=project,
        is_deleted=True,
        deleted_with_project=True,
    ).update(
        is_deleted=False,
        deleted_at=None,
        deleted_with_project=False,
    )
    return project


def create_section(
    project: Project,
    code: str,
    name: str,
    order: int,
    user: User | None = None,
    full_code: str = '',
    force: bool = False,
    origin: str = Section.ORIGIN_MANUAL,
) -> Section:
    """Создаёт раздел проекта.

    ``origin`` — происхождение раздела для снимка К0-a (§3.2): раздел,
    заведённый человеком в СОД, помечается ``manual``; развёртывание шаблона
    и пресета передаёт ``preset``. Значение проверяется по ``ORIGIN_CHOICES``:
    признак «заведён заданием ГИП» (``assigned``) ставится только маршрутом
    задания (§3.7, пакет С14), а не созданием раздела.
    """
    if user is not None and not force:
        _ensure_content_manager(user, project)
    code = (code or '').strip()
    name = (name or '').strip()
    if not code or not name:
        raise ValueError("Код и название раздела обязательны")
    if origin not in dict(Section.ORIGIN_CHOICES):
        raise ValueError(f"Неизвестное происхождение раздела: {origin!r}")
    if origin == Section.ORIGIN_ASSIGNED:
        raise ValueError(
            "Происхождение «assigned» ставится только заданием ГИП (§3.7)"
        )
    if Section.objects.filter(project=project, code=code).exists():
        raise ValueError("Раздел с таким кодом уже существует")
    section_full_code = (full_code or '').strip() or generate_gost_code(
        project.base_code,
        code,
    )
    return Section.objects.create(
        project=project,
        code=code,
        full_code=section_full_code,
        name=name,
        order=int(order or 0),
        origin=origin,
        # Марка — факт строки (§3.2): вычисляется тем же справочником
        # (``project_templates.canonical_mark``), что отдаёт К0-b. Без этого
        # поле оставалось ``null`` у всех разделов, созданных после 0058.
        canonical_mark=canonical_mark(code),
    )
