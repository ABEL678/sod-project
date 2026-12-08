"""Обратная связь: приём, реестр, статусы, лимиты.

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

from datetime import timedelta
from django.conf import settings
import uuid
from PIL import Image, UnidentifiedImageError
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.storage import default_storage
from django.core.validators import validate_email
from django.db.models import Count, Min
from django.utils import timezone
from storage.domain.models import Company, Feedback, UserProfile

from storage.domain.services.common import logger


FEEDBACK_SCREENSHOT_MAX_SIZE = 10 * 1024 * 1024
FEEDBACK_SCREENSHOT_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}
FEEDBACK_SCREENSHOT_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
FEEDBACK_ADMIN_COMMENT_MAX_LENGTH = 2000
# Аудит-5, волна 2 (W2-3): защита от спама через модалку обратной связи.
FEEDBACK_SUBMIT_RATE_LIMIT = 10
FEEDBACK_SUBMIT_RATE_WINDOW_SECONDS = 60 * 60


class FeedbackRateLimited(Exception):
    """Превышен лимит отправок обратной связи (HTTP 429 на уровне вьюхи)."""

    def __init__(self, retry_after: int):
        self.retry_after = max(1, int(retry_after))
        super().__init__(
            "Слишком много обращений за короткое время. Попробуйте позже."
        )


def _check_feedback_rate_limit(user) -> None:
    """Ограничивает число сохранённых обращений пользователя за окно.

    Считаем именно созданные записи Feedback, а не попытки: это защищает
    от спама в БД, не наказывает за опечатки в форме и не требует
    внешнего кэша (лимит остаётся корректным при нескольких воркерах).
    """
    limit = int(
        getattr(settings, "FEEDBACK_SUBMIT_RATE_LIMIT", FEEDBACK_SUBMIT_RATE_LIMIT)
    )
    window = int(
        getattr(
            settings,
            "FEEDBACK_SUBMIT_RATE_WINDOW_SECONDS",
            FEEDBACK_SUBMIT_RATE_WINDOW_SECONDS,
        )
    )
    if limit <= 0 or window <= 0 or not getattr(user, "pk", None):
        return

    since = timezone.now() - timedelta(seconds=window)
    aggregate = Feedback.objects.filter(
        author=user, created_at__gte=since
    ).aggregate(count=Count("pk"), oldest=Min("created_at"))
    if aggregate["count"] < limit:
        return

    oldest = aggregate["oldest"]
    if oldest is None:
        retry_after = window
    else:
        retry_after = (
            oldest + timedelta(seconds=window) - timezone.now()
        ).total_seconds()
    raise FeedbackRateLimited(retry_after)


def _notify_feedback_status_changed(feedback, actor, old_status: str) -> None:
    """Сообщает автору обратной связи о смене статуса по email.

    In-app Notification завязан на Issue/Document и не подходит для
    Feedback; у автора обращения нет админского экрана обратной связи.
    Ошибка отправки не должна откатывать смену статуса.
    """
    author = feedback.author
    if author is None or author.pk == getattr(actor, "pk", None):
        return

    recipient_email = (author.email or feedback.contact_email or "").strip()
    if not recipient_email:
        return

    old_label = Feedback.Status(old_status).label
    new_label = feedback.get_status_display()
    subject = f"Обратная связь #{feedback.pk}: статус изменён"
    lines = [
        "Здравствуйте!",
        "",
        (
            "Статус вашего обращения "
            f"от {feedback.created_at:%d.%m.%Y} изменён: "
            f"{old_label} → {new_label}."
        ),
    ]
    if feedback.admin_comment:
        lines += ["", f"Комментарий: {feedback.admin_comment}"]
    if feedback.page_url:
        lines += ["", f"Страница: {feedback.page_url}"]

    try:
        from storage.tasks import send_notification_email

        send_notification_email.delay(
            recipient_email,
            subject,
            "\n".join(lines),
        )
    except Exception:  # noqa: BLE001 — статус важнее письма
        logger.exception(
            "Не удалось отправить email автору обратной связи #%s",
            feedback.pk,
        )


def _resolve_feedback_company(user, company):
    """Определяет компанию для обратной связи.

    Superuser без профиля/компании привязывается к первой компании или
    к новой «Stream-CAD». Обычный пользователь без компании получает
    понятную ValidationError.
    """
    profile = getattr(user, "userprofile", None)

    if user.is_superuser:
        if company is None:
            if profile is not None and profile.company_id is not None:
                company = profile.company
            else:
                company = Company.objects.order_by("pk").first()
                if company is None:
                    company, _ = Company.objects.get_or_create(
                        name="Stream-CAD"
                    )

        if profile is None:
            UserProfile.objects.create(
                user=user,
                company=company,
                role="admin",
            )
        elif profile.company_id is None:
            profile.company = company
            profile.save(update_fields=["company"])
        elif profile.company_id != company.pk:
            raise PermissionDenied("Пользователь не привязан к этой компании")

        return company

    if profile is None or profile.company_id is None:
        raise ValidationError(
            "У вас не указана компания. Обратитесь к администратору."
        )
    if company is None:
        return profile.company
    if profile.company_id != company.pk:
        raise PermissionDenied("Пользователь не привязан к этой компании")
    return company


def submit_feedback(
    user,
    company,
    message: str,
    category: str = "BUG",
    page_url: str = "",
    contact_email: str = "",
    screenshot=None,
    file_storage=None,
) -> Feedback:
    """Создаёт запись обратной связи от пользователя.

    Скриншот сохраняется через FileStorage-порт: адаптер передаёт view,
    по умолчанию используется Django default_storage.
    """
    if user is None or not user.is_authenticated:
        raise PermissionDenied("Отправить обратную связь может только пользователь")

    company = _resolve_feedback_company(user, company)
    _check_feedback_rate_limit(user)

    message = (message or "").strip()
    if not message:
        raise ValidationError({"message": "Сообщение не может быть пустым"})
    if len(message) > 5000:
        raise ValidationError(
            {"message": "Сообщение не может быть длиннее 5000 символов"}
        )

    category = category or Feedback.Category.BUG
    if category not in Feedback.Category.values:
        raise ValidationError({"category": "Неверная категория обратной связи"})

    page_url = (page_url or "").strip()
    if len(page_url) > 500:
        raise ValidationError(
            {"page_url": "URL страницы не может быть длиннее 500 символов"}
        )

    contact_email = (contact_email or "").strip() or (user.email or "").strip()
    if contact_email:
        try:
            validate_email(contact_email)
        except ValidationError as exc:
            raise ValidationError({"contact_email": exc.messages}) from exc

    feedback = Feedback(
        company=company,
        author=user,
        category=category,
        message=message,
        page_url=page_url,
        contact_email=contact_email,
    )

    saved_path = None
    if screenshot is not None:
        size = getattr(screenshot, "size", 0) or 0
        if size > FEEDBACK_SCREENSHOT_MAX_SIZE:
            raise ValidationError(
                {"screenshot": "Скриншот не должен превышать 10 МБ"}
            )

        content_type = (
            getattr(screenshot, "content_type", "") or ""
        ).split(";", 1)[0].strip().lower()
        original_name = getattr(screenshot, "name", "") or ""
        original_ext = (
            original_name.rsplit(".", 1)[-1].lower()
            if "." in original_name
            else ""
        )

        if content_type:
            extension = FEEDBACK_SCREENSHOT_TYPES.get(content_type)
        else:
            extension = original_ext
            if extension not in FEEDBACK_SCREENSHOT_EXTENSIONS:
                extension = None

        if extension is None:
            raise ValidationError(
                {"screenshot": "Допустимы только JPEG, PNG, WebP"}
            )
        if extension == "jpeg":
            extension = "jpg"

        # Спринт 7: content_type приходит от клиента и подделывается —
        # проверяем, что байты действительно являются изображением.
        try:
            screenshot.open("rb")
            screenshot.seek(0)
        except (AttributeError, OSError):
            pass
        try:
            with Image.open(screenshot) as _img:
                _img.verify()
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise ValidationError(
                {"screenshot": "Файл не является корректным изображением"}
            ) from exc
        finally:
            try:
                screenshot.seek(0)
            except (AttributeError, OSError):
                pass

        storage = file_storage or default_storage
        upload_to = Feedback._meta.get_field("screenshot").upload_to
        if isinstance(upload_to, str):
            folder = timezone.now().strftime(upload_to)
        else:
            folder = f"feedback/screenshots/{timezone.now():%Y/%m}/"
        path = f"{folder}{uuid.uuid4().hex}.{extension}"
        saved_path = storage.save(path, screenshot)
        feedback.screenshot.name = saved_path
        feedback.screenshot._committed = True

    try:
        feedback.save()
    except Exception:
        if saved_path is not None:
            storage.delete(saved_path)
        raise

    return feedback


def list_feedback(
    user,
    company,
    status: str | None = None,
    category: str | None = None,
):
    """Возвращает обратную связь компании для администратора или superuser."""
    if user is None or not user.is_authenticated:
        raise PermissionDenied("Нет доступа к обратной связи")

    if not user.is_superuser:
        profile = getattr(user, "userprofile", None)
        if (
            company is None
            or profile is None
            or profile.role != "admin"
            or profile.company_id != company.pk
        ):
            raise PermissionDenied("Нет доступа к обратной связи")

    if company is None:
        raise PermissionDenied("Компания не указана")

    queryset = (
        Feedback.objects.filter(company=company)
        .select_related("author")
        .order_by("-created_at")
    )

    if status is not None:
        if status not in Feedback.Status.values:
            raise ValidationError({"status": "Неверный статус обратной связи"})
        queryset = queryset.filter(status=status)

    if category is not None:
        if category not in Feedback.Category.values:
            raise ValidationError({"category": "Неверная категория обратной связи"})
        queryset = queryset.filter(category=category)

    return queryset


def update_feedback_status(
    user,
    feedback,
    new_status: str,
    admin_comment: str | None = None,
) -> Feedback:
    """Меняет статус обратной связи и, при необходимости, комментарий админа.

    ``admin_comment=None`` — комментарий не трогаем (быстрая смена статуса);
    ``admin_comment=""`` — очищаем комментарий;
    непустая строка — заменяем комментарий.
    """
    if user is None or not user.is_authenticated:
        raise PermissionDenied("Нет доступа к обратной связи")

    if not user.is_superuser:
        profile = getattr(user, "userprofile", None)
        if (
            profile is None
            or profile.role != "admin"
            or profile.company_id != feedback.company_id
        ):
            raise PermissionDenied("Нет доступа к обратной связи")

    if new_status not in Feedback.Status.values:
        raise ValidationError({"status": "Неверный статус обратной связи"})

    if admin_comment is None:
        comment = None
    else:
        comment = admin_comment.strip()
        if len(comment) > FEEDBACK_ADMIN_COMMENT_MAX_LENGTH:
            raise ValidationError(
                {
                    "admin_comment": (
                        "Комментарий не может быть длиннее "
                        f"{FEEDBACK_ADMIN_COMMENT_MAX_LENGTH} символов"
                    )
                }
            )

    old_status = feedback.status
    feedback.status = new_status
    update_fields = ["status", "updated_at"]
    if comment is not None:
        feedback.admin_comment = comment
        update_fields.append("admin_comment")
    feedback.save(update_fields=update_fields)
    if old_status != feedback.status:
        _notify_feedback_status_changed(feedback, user, old_status)
    return feedback
