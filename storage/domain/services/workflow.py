"""Переходы этапов ISO 19650, FSM статусов и действия документа.

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from storage.domain.outcomes import OVERRIDE_JUSTIFICATION_REQUIRED
from storage.domain.models import (
    ChangePermission,
    ChangePermissionDocument,
    ChangeSetEntry,
    Document,
    Folder,
    Project,
    User,
)
from issues.models import Issue
from issues.services import (
    ACTIVE_ISSUE_STATUSES,
    APPROVAL_BLOCKED_MESSAGE,
    approval_outcome,
)

from storage.domain.services.common import (
    ZONE_STATUS_MAP,
    _effective_zone,
    _is_canonical_zone_folder,
    _suitability_for_zone,
)
from storage.domain.services.access import (
    _check_company_access,
    _ensure_project_access,
    _is_project_gip,
    _user_role,
    get_accessible_documents,
)
from storage.domain.services.permissions import check_write_permission
from storage.domain.services.document_move import _create_changeset_approval
from storage.domain.services.change_permission_rules import (
    _get_locked_change_permission_link,
)
from storage.domain.services.change_permissions import (
    get_unapplied_change_permission,
)


# ============================================================================
# Волна 3: workflow зон ISO 19650 — «Подать на согласование» / «Опубликовать»
# ============================================================================

# Контролируемые переходы между зонами. В отличие от свободного DnD
# (move_document), здесь матрица ролей соответствует потоку ISO 19650:
# разработчик подаёт, проверяющий возвращает, ГИП публикует и архивирует.
ZONE_WORKFLOW_ACTIONS = {
    'submit_review': {
        'label': 'Подать на согласование',
        'icon': 'bi-arrow-right-circle',
        'from': 'WIP',
        'to': 'SHARED',
        'roles': ('admin', 'gip', 'developer', 'contractor'),
    },
    'return_wip': {
        'label': 'Вернуть в работу',
        'icon': 'bi-arrow-return-left',
        'from': 'SHARED',
        'to': 'WIP',
        'roles': ('admin', 'gip', 'checker', 'normocontrol'),
    },
    'publish': {
        'label': 'Утвердить',
        'icon': 'bi-shield-check',
        'from': 'SHARED',
        'to': 'PUBLISHED',
        'roles': ('admin', 'gip'),
    },
    'archive': {
        'label': 'В архив',
        'icon': 'bi-lock',
        'from': 'PUBLISHED',
        'to': 'ARCHIVE',
        'roles': ('admin',),
    },
    # W4-2: вывод из архива — только ГИП (и админ) по утверждённому РВИ
    # с нерасходованным изменением. Размещение (пользовательская папка)
    # сохраняется; каноническая папка этапа ARCHIVE заменяется на WIP,
    # потому что этап хранится и в ней.
    'unarchive': {
        'label': 'Вывести из архива',
        'icon': 'bi-arrow-counterclockwise',
        'from': 'ARCHIVE',
        'to': 'WIP',
        'roles': ('admin', 'gip'),
    },
}

_ZONE_BY_STATUS = {status: zone for zone, status in ZONE_STATUS_MAP.items()}


# FSM статусов документа. Ключи — текущий/целевой Document.status.
STATUS_TRANSITIONS = {
    'draft': frozenset({'in_review', 'approved', 'archived'}),
    'in_review': frozenset({'draft', 'approved'}),
    'approved': frozenset({'archived', 'draft', 'in_review'}),
    'archived': frozenset({'draft', 'in_review', 'approved'}),
}

TRANSITION_ROLES = {
    ('draft', 'in_review'): frozenset({
        'admin', 'gip', 'developer', 'contractor',
    }),
    ('draft', 'approved'): frozenset({'admin'}),
    ('draft', 'archived'): frozenset({'admin'}),
    ('in_review', 'draft'): frozenset({'admin', 'gip'}),
    ('in_review', 'approved'): frozenset({'admin', 'gip'}),
    ('approved', 'archived'): frozenset({'admin'}),
    ('approved', 'draft'): frozenset({'admin'}),
    ('approved', 'in_review'): frozenset({'admin'}),
    ('archived', 'draft'): frozenset({'admin', 'gip'}),
    ('archived', 'in_review'): frozenset({'admin'}),
    ('archived', 'approved'): frozenset({'admin'}),
}

SUITABILITY_TRANSITIONS = {
    'A': frozenset({'A', 'B', 'C'}),
    'B': frozenset({'A', 'B', 'C'}),
    'C': frozenset({'A', 'B', 'C'}),
}

_STATUS_SUITABILITY = {}


def can_transition(
    document: Document,
    new_status: str,
    user: User,
    new_suitability: str | None = None,
) -> bool:
    """Проверяет допустимость перехода статуса/кода пригодности."""
    if user is None or not user.is_authenticated or document.is_deleted:
        return False
    if new_status not in dict(Document.STATUS_CHOICES):
        return False
    if (
        new_suitability is not None
        and new_suitability not in dict(Document.SUITABILITY_CHOICES)
    ):
        return False

    role = _user_role(user)
    is_admin = bool(
        user.is_superuser or role == 'admin'
    )
    if (
        is_admin
        and not user.is_superuser
        and not _check_company_access(user, document.project.company_id)
    ):
        return False

    target_suitability = (
        new_suitability
        if new_suitability is not None
        else _STATUS_SUITABILITY.get(new_status)
    )
    # T70 (SPEC 2.0 w0 п. 6): утверждение блокирует только итог C —
    # есть открытое замечание с блокирующим флагом. Открытые
    # неблокирующие замечания (итог B) переход не блокируют.
    # «И» (прилагаемый) — проверка пропускается (Спека 3.6).
    if getattr(document, 'is_attached', False):
        pass
    elif (
        new_status == 'approved'
        or (
            target_suitability in ('A', 'B', 'C')
            and new_status != 'archived'
        )
    ) and approval_outcome(document) == 'C':
        return False

    # WIP→SHARED: блокирует только итог C (Спека 3.6). В проекции
    # STATE_SHARED целевой suitability пуст, поэтому T70 выше для этой
    # пары не срабатывает — проверяем итог согласования явно.
    if (
        document.status == 'draft'
        and new_status == 'in_review'
        and not getattr(document, 'is_attached', False)
        and approval_outcome(document) == 'C'
    ):
        return False

    if new_status == document.status:
        if new_suitability is None or new_suitability == document.suitability_code:
            return True
        if is_admin:
            return True
        return new_suitability in SUITABILITY_TRANSITIONS.get(
            document.suitability_code, frozenset()
        )

    # Администратор/суперюзер может выходить из архива и выполнять
    # служебные переходы, но T70-проверка выше остаётся обязательной.
    if is_admin:
        return True

    if new_status not in STATUS_TRANSITIONS.get(document.status, frozenset()):
        return False
    allowed_roles = TRANSITION_ROLES.get(
        (document.status, new_status), frozenset()
    )
    if role not in allowed_roles:
        return False
    if role == 'gip':
        return _is_project_gip(user, document.project)
    if role in ('developer', 'contractor'):
        if document.created_by_id != user.pk:
            return False
        if not check_write_permission(user, document.section):
            return False

    if (
        new_suitability is not None
        and new_suitability != document.suitability_code
        and new_suitability not in SUITABILITY_TRANSITIONS.get(
            document.suitability_code, frozenset()
        )
    ):
        return False
    return True


def validate_transition(
    document: Document,
    new_status: str,
    user: User,
    new_suitability: str | None = None,
) -> None:
    """Выбрасывает ValidationError, если переход недопустим."""
    if new_status not in dict(Document.STATUS_CHOICES):
        raise ValidationError("Неизвестный статус документа")
    if (
        new_suitability is not None
        and new_suitability not in dict(Document.SUITABILITY_CHOICES)
    ):
        raise ValidationError("Неизвестный код пригодности документа")
    if can_transition(document, new_status, user, new_suitability):
        return

    if document.status == 'archived' and _user_role(user) != 'admin':
        raise ValidationError(
            "Нельзя выйти из архива без прав администратора"
        )
    if new_status == 'approved' and approval_outcome(document) == 'C':
        raise ValidationError(APPROVAL_BLOCKED_MESSAGE)
    current_label = dict(Document.STATUS_CHOICES).get(
        document.status, document.status
    )
    target_label = dict(Document.STATUS_CHOICES).get(new_status, new_status)
    raise ValidationError(
        f"Переход из «{current_label}» в «{target_label}» запрещён"
    )


def _apply_state(
    user: User,
    document: Document,
    new_state: str,
    folder: Folder | None = None,
) -> Document:
    """Единственная точка записи ``Document.state`` в сервисах.

    Проверяет переход FSM по признакам целевого состояния, затем
    сохраняет состояние (и папку, если передана) с пометкой сервиса.
    Прямые присваивания признаков вне этой функции не используются.
    При входе в approved/as_built ручной вердикт сначала фиксируется в
    записи одобрения, затем очищается (решение владельца 25.11.2026).
    """
    if new_state not in dict(Document.STATE_CHOICES):
        raise ValueError("Неизвестное состояние документа")
    status, suitability, _, _ = Document.STATE_PROJECTION[new_state]
    state_changed = new_state != document.state
    if state_changed:
        # Пустая пригодность в проекции — не смена кода, а его отсутствие
        # на этапе WIP/SHARED; иначе живой suitability_code ('B'/'C')
        # сравнивался бы с '' и блокировал внутренние переходы.
        validate_transition(document, status, user, suitability or None)
    update_fields = ['state', 'updated_at']
    document.state = new_state
    if folder is not None:
        document.folder = folder
        update_fields.append('folder')
    document._from_service = True
    document.save(update_fields=update_fields)
    # SPEC 2.0 w0 п. 7: фактический переход в approved — запись одобрения.
    # Решение владельца (25.11.2026): ручной вердикт действует до утверждения
    # (сопровождает документ через SHARED и попадает в запись одобрения) и
    # очищается при входе в approved/as_built. Порядок строгий: запись читает
    # вердикт ДО очистки. Очистка техническая — записи журнала не создаёт.
    if state_changed and new_state == Document.STATE_APPROVED:
        _create_changeset_approval(document, user)
    return document


def _workflow_role_allowed(user: User, document: Document, action_code: str) -> bool:
    """Матрица ролей для контролируемого перехода зон."""
    if user.is_superuser:
        return True
    profile = getattr(user, 'userprofile', None)
    if profile is None:
        return False
    if not _check_company_access(user, document.project.company_id):
        return False
    action = ZONE_WORKFLOW_ACTIONS.get(action_code)
    if action is None or profile.role not in action['roles']:
        return False
    if profile.role == 'gip':
        return _is_project_gip(user, document.project)
    if profile.role in ('developer', 'contractor'):
        # подать может только автор работы в своём разделе
        if action_code in ('submit_review',):
            if document.created_by_id != user.id:
                return False
        return check_write_permission(user, document.section)
    if profile.role in ('checker', 'normocontrol'):
        # проверяющий действует только в проектах, где состоит
        # с осмысленной ролью (Спринт 5: наблюдатель не считается).
        # W2-6: в реестре project.memberships загружен префетчем; проверка
        # по нему идёт без ORM-запроса. Раньше .filter().exists() обходил
        # префетч и давал запрос на каждую строку (M1).
        return any(
            membership.user_id == user.pk
            and membership.role_in_project != 'viewer'
            for membership in document.project.memberships.all()
        )
    return True


def _override_author_name(user: User | None) -> str:
    """Имя автора переопределения на момент записи (B-1, аудит 15.12.2026).

    Снимок хранится рядом с FK: пользователя можно удалить (FK — SET_NULL),
    но пометка в карточке обязана сохранить автора.
    """
    if user is None:
        return ''
    full_name = getattr(user, 'get_full_name', lambda: '')() or ''
    return (full_name or getattr(user, 'username', '') or '')[:255]


def apply_outcome_override(user: User, document: Document, justification: str) -> Document:
    """Переопределяет итог C на B (SPEC 2.0, волна 0, п. 6).

    Отдельный явный случай (решение владельца 21.12.2026): только ГИП
    проекта, только при итоге C, **только с непустым обоснованием** —
    пустое или пробельное обоснование отклоняется, а не игнорируется.
    Каждое переопределение — запись ChangeSetEntry('result_override')
    в журнал текущей версии документа (автор и время записи сохраняются),
    поэтому повторное переопределение прежнюю историю не теряет.
    """
    justification = (justification or '').strip()
    if not justification:
        raise ValueError(OVERRIDE_JUSTIFICATION_REQUIRED)
    if not _is_project_gip(user, document.project):
        raise PermissionDenied(
            "Переопределить итог согласования может только ГИП проекта"
        )
    if approval_outcome(document) != 'C':
        raise ValueError(
            "Переопределение доступно только при итоге C "
            "(есть блокирующие замечания)"
        )
    version = document.current_version
    if version is None:
        raise ValueError(
            "Нельзя переопределить итог: у документа нет текущей версии"
        )

    with transaction.atomic():
        document.outcome_override = True
        document.outcome_override_by = user
        document.outcome_override_by_name = _override_author_name(user)
        document.outcome_override_at = timezone.now()
        document.outcome_override_text = justification
        document.save(update_fields=[
            'outcome_override',
            'outcome_override_by',
            'outcome_override_by_name',
            'outcome_override_at',
            'outcome_override_text',
        ])
        ChangeSetEntry.objects.create(
            version=version,
            entry_type='result_override',
            text=justification,
            created_by=user,
        )
    return document


def _clear_outcome_override(document: Document) -> None:
    """Сбрасывает переопределение итога (новое блокирующее замечание)."""
    if not getattr(document, 'outcome_override', False):
        return
    document.outcome_override = False
    document.outcome_override_by = None
    document.outcome_override_by_name = ''
    document.outcome_override_at = None
    document.outcome_override_text = ''
    document.save(update_fields=[
        'outcome_override',
        'outcome_override_by',
        'outcome_override_by_name',
        'outcome_override_at',
        'outcome_override_text',
    ])


def _open_blocking_issues_count(document: Document) -> int:
    """Открытые блокирующие замечания; аннотация реестра — без запроса."""
    annotated = getattr(document, 'blocking_issues_count', None)
    if annotated is not None:
        return annotated
    return Issue.objects.filter(
        document=document,
        status__in=ACTIVE_ISSUE_STATUSES,
        is_blocking=True,
    ).count()


def sync_outcome_override(document: Document) -> None:
    """Актуализирует пометку переопределения (B-6, аудит 15.12.2026).

    Переопределение — «B вопреки блокирующим». Как только открытых
    блокирующих замечаний не осталось, пометка перестаёт описывать
    действительность, а флаг остаётся мёртвым грузом (и ожил бы сам при
    следующем блокирующем, поставленном в обход журнала). Поэтому флаг
    снимается в тот же момент, когда снято последнее блокирующее
    замечание; факт установки остаётся в журнале
    (`ChangeSetEntry('result_override')`).
    """
    if not getattr(document, 'outcome_override', False):
        return
    if _open_blocking_issues_count(document) > 0:
        return
    _clear_outcome_override(document)


def can_override_outcome(user: User, document: Document) -> bool:
    """Показывать ли ГИПу форму «B вопреки блокирующим»."""
    return (
        approval_outcome(document) == 'C'
        and _is_project_gip(user, document.project)
        and bool(approval_override_action(document))
    )


def approval_override_action(document: Document) -> str:
    """Действие, которое блокирует итог C и может быть переопределено."""
    zone = _effective_zone(document)
    if zone == 'WIP':
        if document.internal_status == 'internal_review':
            return 'approve_internal'
        if document.internal_status == 'ready_to_share':
            return 'submit_review'
    if zone == 'SHARED':
        return 'publish'
    return ''


def _open_issues_count(document: Document) -> int:
    """Открытые замечания: каноническое множество, как в аннотации."""
    annotated = getattr(document, 'open_issues_count', None)
    if annotated is not None:
        return annotated
    return Issue.objects.filter(
        document=document,
        status__in=ACTIVE_ISSUE_STATUSES,
    ).count()


INTERNAL_ACTION_SPECS = {
    'send_to_review': ('internal_review', ('draft', 'rework'), 'send'),
    'return_to_rework': ('rework', ('internal_review',), 'review'),
    'approve_internal': ('ready_to_share', ('internal_review',), 'review'),
}


def _internal_permissions(user: User, document: Document):
    profile = getattr(user, 'userprofile', None)
    is_admin = user.is_superuser or (
        profile is not None and profile.role == 'admin'
    )
    is_author = document.created_by_id == user.id
    is_gip = (
        profile is not None
        and profile.role == 'gip'
        and _is_project_gip(user, document.project)
    )
    return is_admin, is_author, is_gip


def update_internal_status(
    user: User,
    document: Document,
    action: str,
    override_justification: str | None = None,
) -> Document:
    """Выполняет внутреннее действие WIP-документа.

    Принимает только action-коды: send_to_review / return_to_rework /
    approve_internal / submit_review. Сырые значения internal_status
    не принимаются.
    """
    if document.is_deleted:
        raise ValueError("Документ находится в корзине")
    if _effective_zone(document) != 'WIP':
        raise ValueError("Внутренний статус доступен только на этапе «В работе»")

    action = (action or '').strip()
    if action == 'submit_review':
        return transition_document_zone(
            user, document, 'submit_review',
            override_justification=override_justification,
        )

    is_admin, is_author, is_gip = _internal_permissions(user, document)
    spec = INTERNAL_ACTION_SPECS.get(action)
    if spec is None:
        raise ValueError("Неизвестное действие внутреннего статуса")

    new_status, from_statuses, mode = spec
    if document.internal_status not in from_statuses:
        raise ValueError("Действие недоступно для текущего внутреннего статуса")
    if mode == 'send':
        if not (is_admin or is_author or is_gip):
            raise PermissionDenied("Нет прав на отправку на проверку")
    elif not (is_admin or is_gip):
        raise PermissionDenied("Нет прав на проверку документа")

    if new_status == 'ready_to_share' and override_justification is not None:
        apply_outcome_override(user, document, override_justification)
    if new_status == 'ready_to_share' and approval_outcome(document) == 'C':
        raise ValueError(APPROVAL_BLOCKED_MESSAGE)

    # Единый переход состояния (без прямой записи признаков): внутренний
    # статус работы — часть главного состояния.
    target_state = Document.state_from_projection(
        'draft', '', new_status,
    )
    _apply_state(user, document, target_state)
    return document


def document_internal_actions(user: User, document: Document) -> list[dict]:
    """Кнопки внутреннего workflow для WIP-документа."""
    if (
        user is None
        or not user.is_authenticated
        or document.is_deleted
        or _effective_zone(document) != 'WIP'
    ):
        return []
    is_admin, is_author, is_gip = _internal_permissions(user, document)
    actions = []
    if (
        document.internal_status in ('draft', 'rework')
        and (is_admin or is_author or is_gip)
    ):
        actions.append({
            'code': 'send_to_review',
            'label': 'Отправить на проверку',
            'icon': 'bi-send',
            'kind': 'internal',
        })
    if document.internal_status == 'internal_review' and (is_admin or is_gip):
        actions.append({
            'code': 'return_to_rework',
            'label': 'Вернуть на доработку',
            'icon': 'bi-arrow-counterclockwise',
            'kind': 'internal',
        })
        if approval_outcome(document) != 'C':
            actions.append({
                'code': 'approve_internal',
                'label': 'Согласовать',
                'icon': 'bi-check2',
                'kind': 'internal',
            })
    return actions


def document_actions(user: User, document: Document) -> list[dict]:
    """Все доступные действия: внутренние + зоны."""
    return (
        document_internal_actions(user, document)
        + document_workflow_actions(user, document)
    )


def document_workflow_actions(user: User, document: Document) -> list[dict]:
    """Доступные документу workflow-действия для отрисовки кнопок."""
    if user is None or not user.is_authenticated or document.is_deleted:
        return []
    current_zone = _effective_zone(document)
    actions = []
    for code, spec in ZONE_WORKFLOW_ACTIONS.items():
        if spec['from'] != current_zone:
            continue
        if code == 'submit_review' and (
            document.internal_status != 'ready_to_share'
            or approval_outcome(document) == 'C'
        ):
            continue
        if code in ('publish', 'approve') and approval_outcome(document) == 'C':
            continue
        if code == 'unarchive':
            # W4-2: действие показываем только при наличии утверждённого
            # РВИ с нерасходованным изменением; иначе оно гарантированно
            # завершится отказом.
            change_link = get_unapplied_change_permission(document)
            if change_link is None:
                continue
        target_status = ZONE_STATUS_MAP.get(spec['to'])
        target_suitability = _suitability_for_zone(document.folder)
        if target_suitability is None:
            from storage.domain.outcomes import suitability_code
            target_suitability = suitability_code(document)
        if not can_transition(
            document,
            target_status,
            user,
            target_suitability,
        ):
            continue
        if _workflow_role_allowed(user, document, code):
            action = {
                'code': code,
                'label': spec['label'],
                'icon': spec['icon'],
                'kind': 'zone',
            }
            if code == 'unarchive':
                action['change_permission_id'] = change_link.permission_id
            actions.append(action)
    return actions


def _get_or_create_zone_folder(project: Project, zone: str, user: User) -> Folder:
    """Каноническая папка-зона проекта; создаётся, если её снесли."""
    folder = Folder.objects.filter(
        project=project,
        zone=zone,
        parent=None,
        section=None,
        is_deleted=False,
    ).first()
    if folder is not None:
        return folder
    name = dict(Folder.ZONE_CHOICES)[zone]
    order = Folder.objects.filter(project=project).count() + 1
    return Folder.objects.create(
        project=project,
        name=name,
        zone=zone,
        parent=None,
        section=None,
        order=order,
        created_by=user,
    )


def transition_document_zone(
    user: User,
    document: Document,
    action_code: str,
    override_justification: str | None = None,
    change_permission: ChangePermission | int | None = None,
) -> Document:
    """Контролируемый переход документа между зонами ISO 19650.

    Проверяет матрицу ролей, переносит документ в каноническую папку
    целевой зоны, синхронизирует статус документа и рассылает
    уведомления участникам (issues.Notification).

    W4-2: действие ``unarchive`` (ARCHIVE → WIP) доступно ГИП/админу
    только по утверждённому РВИ с нерасходованным изменением. Изменение
    расходуется этим действием (``applied_action='unarchive'``); сама
    новая версия загружается отдельно и может переиспользовать ту же
    связь без повторного расхода. Размещение (пользовательская папка)
    сохраняется; каноническая папка этапа ARCHIVE заменяется на WIP,
    потому что этап хранится и в ней.
    """
    action = ZONE_WORKFLOW_ACTIONS.get(action_code)
    if action is None:
        raise ValueError("Неизвестное workflow-действие")
    if document.is_deleted:
        raise ValueError("Документ находится в корзине")
    if not _workflow_role_allowed(user, document, action_code):
        raise PermissionDenied(
            f"Нет прав на действие «{action['label']}»"
        )

    current_zone = _effective_zone(document)
    if current_zone != action['from']:
        raise ValueError(
            "Действие недоступно: документ находится на этапе «{}»".format(
                document.folder.get_zone_display()
                if (document.folder and _is_canonical_zone_folder(document.folder))
                else dict(Folder.ZONE_CHOICES).get(current_zone, current_zone)
            )
        )

    if action_code == 'submit_review' and document.internal_status != 'ready_to_share':
        raise ValueError(
            "Подать на согласование можно только после статуса "
            "«Готов к передаче»"
        )

    if override_justification is not None:
        if action_code not in ('submit_review', 'publish', 'approve'):
            raise ValueError(
                "Переопределение итога применимо только к переходу согласования"
            )
        apply_outcome_override(user, document, override_justification)

    target_status = ZONE_STATUS_MAP.get(action['to'])
    target_suitability = _suitability_for_zone(document.folder)
    if target_suitability is None:
        from storage.domain.outcomes import suitability_code
        target_suitability = suitability_code(document)

    # Итог C блокирует подачу на согласование; проверяем до общего
    # validate_transition, чтобы вернуть точное сообщение, а не общий
    # «переход запрещён».
    if action_code == 'submit_review' and approval_outcome(document) == 'C':
        raise ValueError(APPROVAL_BLOCKED_MESSAGE)

    validate_transition(
        document,
        target_status,
        user,
        target_suitability,
    )

    target_folder = document.folder
    if action_code == 'unarchive':
        # Размещение сохраняем: пользовательская папка остаётся. Но
        # каноническая папка этапа хранит зону, поэтому при выводе из
        # архива её нужно заменить на каноническую WIP.
        if target_folder is None or _is_canonical_zone_folder(target_folder):
            target_folder = _get_or_create_zone_folder(
                document.project, 'WIP', user
            )
    elif target_folder is None or _is_canonical_zone_folder(target_folder):
        target_folder = _get_or_create_zone_folder(
            document.project, action['to'], user
        )
    if action_code == 'return_wip':
        target_state = Document.STATE_WIP_REWORK
    else:
        # Состояние задаёт зона действия (action['to']), а не папка: папка
        # может остаться прежней (виртуальные зоны — без канонической папки).
        target_state = {
            'WIP': Document.STATE_WIP_DRAFT,
            'SHARED': Document.STATE_SHARED,
            'PUBLISHED': Document.STATE_APPROVED,
            'ARCHIVE': Document.STATE_ARCHIVED,
        }[action['to']]

    if action_code == 'unarchive':
        with transaction.atomic():
            locked_document = Document.objects.select_for_update().get(
                pk=document.pk,
            )
            link, consume = _get_locked_change_permission_link(
                locked_document, change_permission,
            )
            if not consume:
                raise PermissionDenied(
                    "Изменение по этому РВИ уже израсходовано"
                )
            link.applied_at = timezone.now()
            link.applied_action = (
                ChangePermissionDocument.APPLIED_BY_UNARCHIVE
            )
            link.save(update_fields=['applied_at', 'applied_action'])
            _apply_state(
                user, locked_document, target_state, folder=target_folder,
            )
        document = locked_document
    else:
        _apply_state(user, document, target_state, folder=target_folder)

    _notify_zone_transition(user, document, action_code)
    return document


def _notify_zone_transition(
    user: User,
    document: Document,
    action_code: str,
) -> None:
    """Уведомления о переходе зоны — точка интеграции с issues.notify."""
    try:
        from issues.notify import notify_document_workflow
    except Exception:  # pragma: no cover — уведомления не должны ронять workflow
        return
    notify_document_workflow(document, action_code, user)


def get_zone_counts(user: User, project: Project) -> dict:
    """Счётчики документов по зонам для сегмент-контрола."""
    _ensure_project_access(user, project)
    counts = {'WIP': 0, 'SHARED': 0, 'PUBLISHED': 0, 'ARCHIVE': 0}
    documents = (
        get_accessible_documents(user)
        .filter(project=project, is_deleted=False)
        .select_related('folder')
    )
    for document in documents:
        zone = _effective_zone(document)
        if zone in counts:
            counts[zone] += 1
    return {
        'total': sum(counts.values()),
        'WIP': counts['WIP'],
        'SHARED': counts['SHARED'],
        'PUBLISHED': counts['PUBLISHED'],
        'ARCHIVE': counts['ARCHIVE'],
    }
