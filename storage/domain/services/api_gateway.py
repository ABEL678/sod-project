"""API-шлюз: токены, ВОР и синхронизация замечаний.

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

from decimal import Decimal, InvalidOperation
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from storage.domain.models import (
    Company,
    Document,
    Project,
    Specification,
    User,
    VorItem,
)
from issues.models import Issue
from issues.services import ACTIVE_ISSUE_STATUSES

from storage.domain.services.access import (
    _check_company_access,
    _is_project_gip,
    _user_role,
)
from storage.domain.services.issues import (
    EXTERNAL_CLOSE_FORBIDDEN_REASON,
    EXTERNAL_REOPEN_FORBIDDEN_REASON,
    check_issue_permission,
    create_issue,
    external_channel_status_rejection,
    external_channel_terminal_rejection,
    update_issue_status,
)


def _check_api_token_admin(user: User, company: Company | None) -> None:
    """Проверяет право управлять API-токенами компании."""
    if user is None or not user.is_authenticated:
        raise PermissionDenied("Нет доступа к API-токенам")
    if company is None:
        raise PermissionDenied("Компания не указана")
    if user.is_superuser:
        return
    profile = getattr(user, "userprofile", None)
    if (
        profile is None
        or profile.role != "admin"
        or profile.company_id != company.pk
    ):
        raise PermissionDenied("Нет доступа к API-токенам")


def create_api_token(
    user: User,
    company: Company,
    name: str,
    scopes: list[str],
    expires_at=None,
):
    """Создаёт API-токен. Возвращает (ApiToken, raw_token).

    raw_token показывается пользователю ОДИН РАЗ, в БД хранится только хэш.
    Доступ: admin компании / superuser. scopes — валидные значения ApiToken.Scope.
    """
    import hashlib
    import secrets

    from external_api.models import ApiToken

    _check_api_token_admin(user, company)

    name = (name or "").strip()
    if not name:
        raise ValidationError({"name": "Название токена обязательно"})
    if len(name) > 100:
        raise ValidationError(
            {"name": "Название токена не может быть длиннее 100 символов"}
        )

    if isinstance(scopes, str):
        scopes = [scopes]
    normalized_scopes = []
    for scope in scopes or []:
        scope = (scope or "").strip()
        if scope and scope not in normalized_scopes:
            normalized_scopes.append(scope)
    if not normalized_scopes:
        raise ValidationError({"scopes": "Выберите хотя бы один scope"})
    invalid = [
        scope
        for scope in normalized_scopes
        if scope not in ApiToken.Scope.values
    ]
    if invalid:
        raise ValidationError({"scopes": "Неверные scopes"})

    if expires_at is not None:
        if timezone.is_naive(expires_at):
            expires_at = timezone.make_aware(expires_at)
        if expires_at <= timezone.now():
            raise ValidationError(
                {"expires_at": "Срок действия должен быть в будущем"}
            )

    raw_token = secrets.token_urlsafe(48)
    token = ApiToken.objects.create(
        company=company,
        name=name,
        token_prefix=raw_token[:8],
        token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
        scopes=normalized_scopes,
        expires_at=expires_at,
        created_by=user,
    )
    return token, raw_token


def revoke_api_token(user: User, token) -> None:
    """Отзывает токен (is_active=False). Доступ: admin компании / superuser."""
    from external_api.models import ApiToken

    if not isinstance(token, ApiToken):
        raise ValidationError({"token": "Неверный токен"})
    _check_api_token_admin(user, token.company)
    if token.is_active:
        token.is_active = False
        token.save(update_fields=["is_active"])


def list_api_tokens(user: User, company: Company):
    """Список токенов компании. Доступ: admin / superuser."""
    from external_api.models import ApiToken

    _check_api_token_admin(user, company)
    return (
        ApiToken.objects.filter(company=company)
        .select_related("created_by")
        .order_by("-created_at")
    )

def get_project_specifications(project: Project):
    """Спецификации проекта."""
    return Specification.objects.filter(project=project).order_by(
        "section_code", "code"
    )


def create_vor_items(user: User, project: Project, items: list[dict]) -> list[VorItem]:
    """Создаёт строки ВОР с проверкой прав и валидацией входных данных."""
    if user is None or not getattr(user, "is_authenticated", False):
        raise PermissionDenied("Нет прав на создание ВОР")
    role = _user_role(user)
    allowed = (
        user.is_superuser
        or _is_project_gip(user, project)
        or (
            role == "admin"
            and _check_company_access(user, project.company_id)
        )
    )
    if not allowed:
        raise PermissionDenied("Нет прав на создание ВОР")

    prepared = []
    for index, item in enumerate(items):
        code = (item.get("code") or "").strip()
        name = (item.get("name") or "").strip()
        unit = (item.get("unit") or "").strip()
        section_code = (item.get("section_code") or "").strip()
        if not code:
            raise ValidationError({f"items[{index}].code": "Код обязателен"})
        if not name:
            raise ValidationError({f"items[{index}].name": "Название обязательно"})
        if not unit:
            raise ValidationError({f"items[{index}].unit": "Ед. изм. обязательна"})
        try:
            quantity = Decimal(str(item.get("quantity")))
        except (InvalidOperation, TypeError, ValueError):
            raise ValidationError({
                f"items[{index}].quantity": "Количество должно быть числом",
            })
        if quantity <= 0:
            raise ValidationError({
                f"items[{index}].quantity": "Количество должно быть > 0",
            })
        prepared.append({
            "section_code": section_code,
            "code": code,
            "name": name,
            "unit": unit,
            "quantity": quantity,
        })

    with transaction.atomic():
        return [
            VorItem.objects.create(project=project, **item)
            for item in prepared
        ]


def sync_issues(
    user: User,
    project: Project,
    issues_data: list[dict],
    rejected: list[dict] | None = None,
) -> list[Issue]:
    """Создаёт или обновляет замечания проекта по данным внешней системы.

    При наличии external_id сопоставление идёт по нему в рамках проекта.
    Без external_id используется прежний fallback: document + description.
    Статус обновляется через сервисный слой с проверкой ролей.

    **Закрытие через внешний канал запрещено** — решение владельца (дословно):
    «Внешний канал (интеграционный шлюз) может сам прислать замечанию статус
    "закрыто" или "аннулировано". закрытие через него запрещаем.» Закрывающие
    статусы ``CLOSED``/``CANCELLED`` не применяются: элемент отклоняется
    целиком (замечание не создаётся и не меняется), причина уходит в
    ``rejected`` — отказ по элементу, остальные элементы принимаются. Правило
    доменное (``external_channel_status_rejection``), а не проверка во вьюхе;
    вызов без списка ``rejected`` падает ``ValueError`` — иначе правило можно
    было бы обойти, вызвав сервис напрямую.
    """
    synced = []
    # Аудит 2026-12-20 (M-2): приём пакета — «ноль записи на отказ», как у
    # остальных маршрутов спайна (apply_backlog/apply_assignment/
    # apply_release_stage). Раньше ValidationError/PermissionDenied в
    # середине пакета оставляли уже записанные элементы: клиент получал
    # 400/403, не зная, что часть пакета применена. Вся запись — в одной
    # транзакции: отказ по любому элементу откатывает её целиком;
    # per-element отказы (закрытие/переоткрытие каналом) — это
    # «пропустить и продолжить», они записи не создают и атомарности не
    # ломают.
    with transaction.atomic():
        for index, item in enumerate(issues_data):
            status = item.get("status") or "NEW"
            external_id = (item.get("external_id") or "").strip() or None
            refusal = external_channel_status_rejection(status)
            if refusal:
                if rejected is None:
                    raise ValueError(refusal)
                rejected.append({
                    "index": index,
                    "external_id": external_id or "",
                    "document_code": item.get("document_code") or "",
                    "reason": EXTERNAL_CLOSE_FORBIDDEN_REASON,
                    "detail": refusal,
                })
                continue

            document = Document.objects.filter(
                project=project,
                code=item["document_code"],
                is_deleted=False,
            ).first()
            if document is None:
                raise ValidationError({
                    f"issues[{index}].document_code": (
                        "Документ с таким кодом не найден в проекте"
                    ),
                })
            if not check_issue_permission(user, document):
                raise PermissionDenied(
                    "Нет прав на синхронизацию замечаний к документу"
                )

            text = (item.get("issue_text") or "").strip()
            if not text:
                raise ValidationError({
                    f"issues[{index}].issue_text": "Текст замечания обязателен",
                })

            if external_id:
                issue = (
                    Issue.objects.filter(
                        document__project=project,
                        external_id=external_id,
                    )
                    .order_by("-created_at")
                    .first()
                )
            else:
                issue = (
                    Issue.objects.filter(
                        document=document,
                        description=text,
                    )
                    .order_by("-created_at")
                    .first()
                )

            if issue is not None:
                # Вторая сторона того же решения: канал не переоткрывает и не
                # меняет терминальное состояние. Элемент без ``status``
                # трактуется как ``NEW`` — раньше он обнулял ``closed_at``/
                # ``closed_by`` у закрытого замечания и отменял решение человека.
                # Отказ — по элементу, до любой записи (аудит §2.2/§3.2).
                terminal_refusal = external_channel_terminal_rejection(
                    issue.status, status,
                )
                if terminal_refusal:
                    if rejected is None:
                        raise ValueError(terminal_refusal)
                    rejected.append({
                        "index": index,
                        "external_id": external_id or "",
                        "document_code": item.get("document_code") or "",
                        "reason": EXTERNAL_REOPEN_FORBIDDEN_REASON,
                        "detail": terminal_refusal,
                    })
                    continue

            if issue is None:
                issue = create_issue(
                    user,
                    document,
                    text,
                    page_number=item.get("page_number"),
                    x_ratio=item.get("x_ratio"),
                    y_ratio=item.get("y_ratio"),
                )
                if external_id:
                    issue.external_id = external_id
                    issue.save(update_fields=["external_id"])
            else:
                update_fields = []
                if issue.description != text:
                    issue.description = text
                    update_fields.append("description")
                if external_id and issue.external_id != external_id:
                    issue.external_id = external_id
                    update_fields.append("external_id")
                if issue.document_id != document.pk:
                    issue.document = document
                    issue.version = None
                    update_fields.extend(["document", "version"])
                if item.get("page_number") is not None:
                    issue.page_number = item["page_number"]
                    issue.x_ratio = item["x_ratio"]
                    issue.y_ratio = item["y_ratio"]
                    update_fields.extend(
                        ["page_number", "x_ratio", "y_ratio"]
                    )
                if update_fields:
                    issue.save(update_fields=update_fields)
            if status != issue.status:
                issue = update_issue_status(user, issue, status)
            synced.append(issue)
    return synced


def get_pending_issues(project: Project):
    """Замечания проекта в открытых статусах (ACTIVE_ISSUE_STATUSES).

    Включает DISCUSSION: спор — открытое состояние, и внешний API
    (Витро-трекер) должен видеть его наравне с NEW/IN_PROGRESS/REJECTED.
    """
    return (
        Issue.objects.filter(
            document__project=project,
            document__is_deleted=False,
            status__in=ACTIVE_ISSUE_STATUSES,
        )
        .select_related("document", "assignee")
        .order_by("-created_at")
    )
