"""Доступ, компании и участники проектов (предикаты прав).

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

from django.core.exceptions import PermissionDenied
from django.db import transaction
from storage.domain.models import (
    Company,
    DesignTask,
    Document,
    Project,
    ProjectMembership,
    Section,
    User,
    UserProfile,
)


def get_user_company(user: User) -> Company | None:
    """Возвращает компанию пользователя из профиля."""
    profile = getattr(user, 'userprofile', None)
    return profile.company if profile is not None else None


def get_my_company(user: User) -> Company | None:
    """Компания текущего пользователя для UI (хедер, Панель управления).

    Алиас get_user_company: пользователь может быть без профиля или без
    компании — вернётся None, UI покажет блок «Моя компания».
    """
    return get_user_company(user)


def attach_user_to_company(
    user: User,
    company: Company,
    role: str = 'admin',
    actor: User | None = None,
) -> UserProfile:
    """Создаёт/обновляет UserProfile и привязывает пользователя к компании.

    Права (actor): только superuser или администратор ЭТОЙ компании.
    По умолчанию actor = user — самопривязка в Панели управления.
    Роль должна быть из UserProfile.ROLE_CHOICES.
    """
    if company is None:
        raise ValueError('Компания не указана')
    if role not in dict(UserProfile.ROLE_CHOICES):
        raise ValueError('Неизвестная роль пользователя')

    actor = actor if actor is not None else user
    _clear_profile_cache(actor)
    actor_profile = getattr(actor, 'userprofile', None)
    allowed = actor.is_superuser or (
        actor_profile is not None
        and actor_profile.role == 'admin'
        and actor_profile.company_id == company.pk
    )
    if not allowed:
        raise PermissionDenied(
            'Привязывать к компании может только администратор компании '
            'или superuser'
        )

    with transaction.atomic():
        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.company = company
        profile.role = role
        profile.save()
    _clear_profile_cache(user)
    return profile


def _clear_profile_cache(user: User) -> None:
    """Сбрасывает кэш обратной связи user.userprofile.

    Любой запрос ``UserProfile.objects.filter(user=...)`` через механизм
    known_related_objects кэширует профиль на инстансе пользователя.
    После update_or_create/save кэш устаревает, и проверки ролей
    (_is_company_admin, get_user_company, can_transition) начинают видеть
    прежние значения роли/компании — например, обновлённый в Панели
    управления админ ещё воспринимался как viewer до конца запроса.

    Вместе с профилем сбрасываются производные кэши доступа на инстансе
    пользователя: компания (_sod_company_cache), проверенные проекты
    (_sod_project_access_cache) и набор разрешённых разделов
    (_sod_allowed_sections_cache). Все они живут не дольше запроса, но при
    смене компании/роли в пределах одного запроса обязаны быть свежими.
    """
    cache = getattr(getattr(user, '_state', None), 'fields_cache', None)
    if cache is not None:
        cache.pop('userprofile', None)
    for attribute in (
        '_sod_company_cache',
        '_sod_project_access_cache',
        '_sod_allowed_sections_cache',
    ):
        if hasattr(user, attribute):
            delattr(user, attribute)


def _allowed_section_ids(user: User, profile) -> frozenset[int]:
    """Набор ID разделов из ``allowed_sections`` на время запроса.

    Developer/contractor проверяются по членству в наборе на каждое
    перемещение и каждую строку реестра; повторные ``.all()`` возвращают
    тот же набор, поэтому он вычисляется один раз на инстансе
    пользователя. Кэш сбрасывается в ``_clear_profile_cache`` при смене
    роли/компании, поэтому устаревший набор не переиспользуется.
    """
    cached = getattr(user, '_sod_allowed_sections_cache', None)
    if cached is None or cached[0] != profile.pk:
        cached = (
            profile.pk,
            frozenset(
                profile.allowed_sections.values_list('pk', flat=True)
            ),
        )
        user._sod_allowed_sections_cache = cached
    return cached[1]


def _check_company_access(user: User, company_id: int) -> bool:
    """Проверяет, что пользователь принадлежит компании (superuser — вне ограничений)."""
    if user.is_superuser:
        return True
    # Спринт 8: кэш на время жизни инстанса пользователя (один запрос).
    # Без него каждая строка реестра × каждое действие дёргало БД
    # (get_user_company = 2 запроса) — на 25 строках ~140 запросов.
    if not hasattr(user, '_sod_company_cache'):
        user._sod_company_cache = get_user_company(user)
    company = user._sod_company_cache
    return company is not None and company.pk == company_id


def get_accessible_projects(user: User):
    """Проекты компании пользователя (superuser видит всё, кроме удалённых)."""
    queryset = Project.objects.filter(is_deleted=False)
    if user.is_superuser:
        return queryset
    company = get_user_company(user)
    if company is None:
        return queryset.none()
    return queryset.filter(company=company)


def get_deleted_projects(user: User):
    """Проекты компании в корзине (только для просмотра/восстановления)."""
    queryset = Project.objects.filter(is_deleted=True)
    if user.is_superuser:
        return queryset
    company = get_user_company(user)
    if company is None:
        return queryset.none()
    return queryset.filter(company=company)


def get_accessible_documents(user: User):
    """Документы, доступные пользователю с учётом компании и роли.

    Contractor видит только разделы из allowed_sections. Остальные роли
    ограничены компанией; superuser видит всё.
    """
    queryset = Document.objects.filter(is_deleted=False)
    if user.is_superuser:
        return queryset
    company = get_user_company(user)
    if company is None:
        return queryset.none()
    queryset = queryset.filter(project__company=company)

    profile = getattr(user, 'userprofile', None)
    if profile is not None and profile.role == 'contractor':
        queryset = queryset.filter(section__in=profile.allowed_sections.all())

    return queryset


def get_accessible_sections(user: User, project: Project):
    """Разделы проекта, доступные пользователю с учётом компании и роли."""
    queryset = Section.objects.filter(
        project=project,
        project__in=get_accessible_projects(user),
    )

    if not user.is_superuser:
        profile = getattr(user, 'userprofile', None)
        if profile is not None and profile.role == 'contractor':
            queryset = queryset.filter(pk__in=profile.allowed_sections.values('pk'))

    return queryset.order_by('order', 'code')


def get_selectable_sections(user: User, project: Project):
    """Разделы проекта, которые можно выбрать для **нового** факта (§3.5).

    Архивный раздел — факт, а не рабочий раздел: по §3.5 «факты на архивный
    код остаются валидными» (его документы, задания и строка в снимке К0-a с
    ``state="archived"`` никуда не деваются), но новый документ или новое
    задание в него не заводятся — иначе архив снова ведёт себя как активный
    раздел и «ожидание vs факт» расходится с решением человека.

    Поэтому чтение идёт через ``get_accessible_sections`` (архивные видны
    везде, где они объясняют историю), а выбор для записи — через эту
    функцию. Список прав и изоляция по компании общие с чтением.
    """
    return get_accessible_sections(user, project).filter(
        state=Section.STATE_ACTIVE,
    )


def _ensure_project_access(user: User, project: Project) -> None:
    """Проверяет доступ к проекту без повторных EXISTS в одном запросе.

    Реестр вызывает сервисы дерева, документов и зон по отдельности;
    каждый сервис исторически проверял доступ самостоятельно — на одну
    страницу уходило до восьми одинаковых ``SELECT 1 FROM project``.
    Результат кэшируется на инстансе пользователя (как уже сделанный
    кэш компании в ``_check_company_access``). Ключ включает компанию:
    при смене компании в том же запросе ``_clear_profile_cache``
    сбрасывает кэш, поэтому устаревшее разрешение не переиспользуется.
    """
    if user.is_superuser:
        company_key = None
    else:
        profile = getattr(user, 'userprofile', None)
        company_key = profile.company_id if profile is not None else None
    key = (project.pk, company_key)
    cache = getattr(user, '_sod_project_access_cache', None)
    if cache is None:
        cache = {}
        user._sod_project_access_cache = cache
    if key not in cache:
        cache[key] = get_accessible_projects(user).filter(
            pk=project.pk,
        ).exists()
    if not cache[key]:
        raise PermissionDenied("Нет доступа к проекту")


def can_manage_project_participants(user: User, project: Project) -> bool:
    """Может ли пользователь просматривать и менять участников проекта."""
    if user.is_superuser:
        return True

    profile = getattr(user, 'userprofile', None)
    if profile is None or not _check_company_access(user, project.company_id):
        return False

    # Contractor — только чтение, даже если он ошибочно назначен ГИПом.
    if profile.role == 'contractor':
        return False

    if profile.role == 'admin':
        return True

    return _is_project_gip(user, project)


def list_project_participants(actor: User, project: Project):
    """Участники проекта для карточки. Доступно только ГИПу или админу."""
    if not can_manage_project_participants(actor, project):
        raise PermissionDenied("Нет прав на просмотр участников проекта")

    return project.memberships.select_related('user').order_by(
        'role_in_project',
        'user__username',
    )


def get_project_membership(actor: User, project: Project, membership_id):
    """Участник проекта по идентификатору с проверкой прав."""
    if not can_manage_project_participants(actor, project):
        raise PermissionDenied("Нет прав на изменение участников проекта")

    try:
        return project.memberships.select_related('user').get(pk=membership_id)
    except (ProjectMembership.DoesNotExist, TypeError, ValueError):
        return None


def _validate_gip_role(user: User | None) -> None:
    """ГИПом проекта может быть только ГИП, админ или superuser."""
    if user is None or user.is_superuser:
        return
    profile = getattr(user, 'userprofile', None)
    if profile is None or profile.role not in ('gip', 'admin'):
        raise ValueError("Назначаемый ГИП должен иметь роль ГИП или администратора")


def can_create_project(user: User) -> bool:
    """Может ли пользователь создавать проекты через интерфейс."""
    if user.is_superuser:
        return True
    profile = getattr(user, 'userprofile', None)
    return profile is not None and profile.role in ('admin', 'gip')


def can_edit_project(user: User, project: Project) -> bool:
    """Редактирование: суперюзер, админ компании или ГИП своего проекта."""
    return can_manage_project_participants(user, project)


def can_archive_project(user: User, project: Project) -> bool:
    """Архивирование: только суперюзер или админ компании."""
    if user.is_superuser:
        return True
    profile = getattr(user, 'userprofile', None)
    return (
        profile is not None
        and profile.role == 'admin'
        and _check_company_access(user, project.company_id)
    )


def can_delete_project(user: User, project: Project) -> bool:
    """Мягкое удаление: только суперюзер или админ компании."""
    return can_archive_project(user, project)


def can_restore_project(user: User, project: Project) -> bool:
    """Восстановление: только суперюзер или админ компании."""
    return can_archive_project(user, project)


def _ensure_content_manager(user: User, project: Project) -> None:
    _ensure_project_access(user, project)
    if not can_manage_project_participants(user, project):
        raise PermissionDenied("Нет прав на управление структурой проекта")


def _user_role(user: User) -> str | None:
    profile = getattr(user, 'userprofile', None) if user is not None else None
    return profile.role if profile is not None else None


def _is_company_admin(actor: User) -> bool:
    if actor.is_superuser:
        return True
    # Сброс кэша user.userprofile: к этому моменту роль актёра могла быть
    # изменена (update_or_create в Панели управления кэширует старый профиль).
    _clear_profile_cache(actor)
    profile = getattr(actor, 'userprofile', None)
    return profile is not None and profile.role == 'admin'


def _is_project_gip(user: User, project: Project) -> bool:
    """ГИП именно этого проекта: членство в составе с ролью gip.

    UserProfile.role == 'gip' сам по себе права на чужой проект не даёт —
    в отличие от роли 'admin', которая глобальна.
    """
    if user.is_superuser:
        return True
    # all() при prefetch_related('memberships') читает кэш без запроса.
    return any(m.user_id == user.pk and m.role_in_project == 'gip'
               for m in project.memberships.all())


def _project_gip_user_id(project: Project) -> int | None:
    """user_id действующего ГИП проекта из состава (кэш prefetch, без запроса)."""
    gips = [m for m in project.memberships.all() if m.role_in_project == 'gip']
    if not gips:
        return None
    return max(gips, key=lambda m: m.pk).user_id


def _project_gip_user(project: Project) -> User | None:
    """Действующий ГИП проекта из состава (для уведомлений и маршрутизации)."""
    return project.gip


def _is_project_admin(user: User, project: Project) -> bool:
    """Админ: superuser или глобальная роль admin в UserProfile."""
    if user.is_superuser:
        return True
    profile = getattr(user, 'userprofile', None)
    return profile is not None and profile.role == 'admin'


def _is_gip_or_admin(user: User, project: Project) -> bool:
    return _is_project_gip(user, project) or _is_project_admin(user, project)


def _is_task_participant(user: User, task: DesignTask) -> bool:
    """Участник задания: автор, исполнитель, ГИП проекта или админ."""
    if task.author_id == user.pk or task.assignee_id == user.pk:
        return True
    return _is_gip_or_admin(user, task.project)


def _is_project_participant(user: User | None, project: Project) -> bool:
    """Может ли пользователь получить уведомление по проекту (Этап 5).

    Граница доступа в СОД — компания (см. get_accessible_projects):
    участником проекта для уведомлений считается пользователь компании
    проекта, ГИП проекта или superuser. Пользователь другой компании или
    без профиля уведомлений не получает — уведомления не утекают за
    пределы проекта.
    """
    if user is None:
        return False
    if user.is_superuser or _is_project_gip(user, project):
        return True
    profile = getattr(user, 'userprofile', None)
    return profile is not None and profile.company_id == project.company_id


# =====================================================================
# Этап РВИ — разрешения на внесение изменений (SPEC 2.0, волна 4).
# Бизнес-логика РВИ живёт только здесь. Черновик редактирует ГИП;
# утверждает Руководитель организации либо ГИП, если ни один документ
# РВИ не находится в архиве. Нумерацию выдаёт реестр организации.
# =====================================================================


def _is_organization_manager(user: User | None, organization: Company) -> bool:
    """Руководитель организации: системная роль manager в этой компании."""
    if user is None or not user.is_authenticated:
        return False
    profile = getattr(user, 'userprofile', None)
    return bool(
        profile is not None
        and profile.role == 'manager'
        and profile.company_id == organization.pk
    )
