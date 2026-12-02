"""Сервисы почтового контура — P-1 (правило 1 Спеки: бизнес-логика
только в services.py; вьюхи тонкие).

Границы этапа P-1 (Спека P1 + решение по п. «Фаза 3» задания):

- сбор письма из RawEmail транспорта с идемпотентностью по
  (email_account, message_id), вложения → FileStorage + SHA-256;
- номера «П-YY-N» (при создании письма в реестре) и «ИСХ-YY-N»
  (при отправке) — счётчики на компанию, select_for_update;
- смена статуса/категории/привязки проекта и исполнителя с проверкой
  прав; «спам» — скрытие из общих списков, восстановимо;
- конвертации «Создать задание» / «Зарегистрировать документ» /
  «Перенаправить» и LLM-сортировка — этапы P-3 и P-5, здесь только
  статусы и связи.

Отложено в P-2 (Спека P2): ImapSmtpAdapter, Celery-задача fetch_mail_all,
redis-лок от параллельных запусков, шифрование секрета, лимиты цикла.
"""

from __future__ import annotations

import hashlib
import re
from datetime import timedelta
from typing import Iterable

from django.contrib.auth.models import User  # type: ignore[attr-defined]
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from mail.adapters.null_transport import NullTransport
from mail.domain.models import (
    EmailAccount,
    EmailAttachment,
    EmailNumberRegistry,
    IncomingEmail,
    OutgoingEmail,
)
from mail.ports.mail_transport import RawEmail
from storage.domain.models import Company, Project, UserProfile

# ---------------------------------------------------------------------------
# Роли и права (Спека P1: «просмотр реестра — все штатные; привязка
# проекта/исполнителя — ГИП, РО; смена категории — ГИП, РО, инженер ПДО;
# „спам“ — ПДО»).
#
# P-1.2 (решение владельца от 02.12.2026): роль pdo («Инженер ПДО»)
# введена в UserProfile.ROLE_CHOICES (миграция storage 0053). Временная
# связка ролей («ГИП, РО, админ») удалена; прежние роли
# своих прав не теряют — скоуп «категория» и «спам» расширен до
# (pdo, gip, manager, admin). Отклонение от Спеки P1 по «спам»
# (ожидалось «только ПДО») зафиксировано в отчёте P-1.2; Спека не
# правилась (расхождение Спека↔код — только в отчёт).
# ---------------------------------------------------------------------------

# Штатные роли (ТЗ 2.4, таблица 2: администратор, ГИП, руководитель
# отдела, инженер, нормоконтролёр, сметчик, инженер ПДО, наблюдатель).
# Сметчика в коде ядра нет; customer/contractor — внешние (не штатные)
# и в реестр почты не допускаются.
STAFF_ROLES = (
    'admin', 'manager', 'gip', 'developer', 'checker', 'normocontrol', 'pdo', 'viewer',
)
# Привязка проекта/исполнителя: ГИП и руководитель отдела.
MAIL_ASSIGN_ROLES = ('gip', 'manager')
# Смена категории и «спам»/восстановление: инженер ПДО + прежний скоуп
# P-1 («ГИП, РО, админ» прав не теряют — решение владельца, P-1.2).
MAIL_PDO_ROLES = ('pdo', 'gip', 'manager', 'admin')

# Стартовый набор категорий P5 (Спека). Конфигурируемость — за этапом
# P5, поэтому в модели choices не зафиксированы, валидация — здесь.
EMAIL_CATEGORY_CODES = (
    'TASK_REQUEST',
    'IRD_REQUEST',
    'REVIEW_REMARK',
    'DOC_DELIVERY',
    'CONTRACT',
    'INFO',
    'SPAM',
)

# Разрешённые переходы статуса (правило 2 Спеки; смена в in_task/
# registered выполняется конвертациями P-3, здесь — хвостовые ветки).
STATUS_TRANSITIONS: dict[str, frozenset[str]] = {
    'new': frozenset({'classified'}),
    'classified': frozenset({'in_task', 'registered', 'archived'}),
    'in_task': frozenset({'registered', 'archived'}),
    'registered': frozenset({'archived'}),
    'archived': frozenset(),
    'spam': frozenset(),
}


def get_mail_company(user: User) -> Company | None:
    """Компания пользователя для почтового контура (мультитенантность)."""
    profile = getattr(user, 'userprofile', None)
    if profile is None:
        return None
    return profile.company


def _profile_role(user: User) -> str:
    profile = getattr(user, 'userprofile', None)
    return getattr(profile, 'role', '') or ''


def can_view_mail_registry(user: User) -> bool:
    """Просмотр реестра — все штатные роли своей компании."""
    if user.is_superuser:
        return True
    return _profile_role(user) in STAFF_ROLES and get_mail_company(user) is not None


def can_assign_email(user: User) -> bool:
    """Привязка проекта/исполнителя — ГИП и РО (суперюзер — по конвенции ядра)."""
    if user.is_superuser:
        return True
    return _profile_role(user) in MAIL_ASSIGN_ROLES


def can_change_category(user: User) -> bool:
    """Смена категории — инженер ПДО, ГИП, РО, админ.

    Скоуп P-1 («ГИП, РО, админ») сохранён целиком, роль pdo добавлена
    к нему (решение владельца, P-1.2).
    """
    if user.is_superuser:
        return True
    return _profile_role(user) in MAIL_PDO_ROLES


def can_mark_spam(user: User) -> bool:
    """«Спам»/восстановление — инженер ПДО, ГИП, РО, админ.

    Спека P1 ожидала после введения роли ПДО «только ПДО»; решение
    владельца (P-1.2): прежние роли прав не теряют, pdo добавляется
    к скоупу. Отклонение зафиксировано в отчёте P-1.2.
    """
    if user.is_superuser:
        return True
    return _profile_role(user) in MAIL_PDO_ROLES


def visible_emails(user: User):
    """Реестр писем компании пользователя; спам скрыт из общих списков.

    «Спам» виден только тем, кто вправе его помечать (восстановление),
    и только при явном фильтре статуса.
    """
    company = get_mail_company(user)
    if company is None:
        return IncomingEmail.objects.none()
    queryset = (
        IncomingEmail.objects
        .filter(company=company)
        .select_related('project', 'assigned_to', 'email_account')
        .prefetch_related('attachments')
    )
    if not can_mark_spam(user):
        queryset = queryset.exclude(status=IncomingEmail.Status.SPAM)
    return queryset


# ---------------------------------------------------------------------------
# Сбор почты (путь «сбор → карточка» критерия P1; транспорт — за портом)
# ---------------------------------------------------------------------------


def _sanitize_message_id(message_id: str) -> str:
    """Имя файла исходного письма из Message-ID (безопасные символы)."""
    cleaned = re.sub(r'[^A-Za-z0-9._-]+', '_', message_id or 'no-id').strip('_')
    return (cleaned or 'no-id')[:100]


def _save_raw_file(email: IncomingEmail, raw: RawEmail) -> None:
    """Исходное письмо (RFC822) — в хранилище файлов, SHA-256 не нужен
    (архивная копия), тело и вложения уже разобраны адаптером."""
    if raw.raw_bytes is None:
        return
    email.raw_file.save(
        f'{_sanitize_message_id(raw.message_id)}.eml',
        ContentFile(raw.raw_bytes),
        save=False,
    )


def create_incoming_email(account: EmailAccount, raw: RawEmail):
    """Создаёт письмо реестра из сырого письма транспорта.

    - идемпотентность: повтор по (account, message_id) возвращает
      существующее письмо, ничего не создавая (Спека P1);
    - вложения: файл → хранилище (FileStorage), sha256 и размер;
    - рег. номер «П-YY-N» — при постановке в реестр, счётчик компании.

    Возвращает (email, created: bool).
    """
    existing = IncomingEmail.objects.filter(
        email_account=account, message_id=raw.message_id,
    ).first()
    if existing is not None:
        return existing, False

    with transaction.atomic():
        registered_no = _next_incoming_no(account.company)
        email = IncomingEmail(
            company=account.company,
            email_account=account,
            message_id=raw.message_id,
            subject=raw.subject or '',
            sender_name=raw.sender_name or '',
            sender_email=raw.sender_email or '',
            received_at=raw.received_at,
            registered_no=registered_no,
            status=IncomingEmail.Status.NEW,
            body_text=raw.body_text or '',
            body_html=raw.body_html or '',
        )
        _save_raw_file(email, raw)
        email.save()
        for attachment in raw.attachments:
            content = attachment.content or b''
            record = EmailAttachment(
                incoming_email=email,
                filename=attachment.filename or 'attachment.bin',
                size=len(content),
                sha256=hashlib.sha256(content).hexdigest(),
                ocr_status=EmailAttachment.OcrStatus.PENDING,
            )
            record.file.save(attachment.filename or 'attachment.bin', ContentFile(content), save=False)
            record.save()
    return email, True


def _next_incoming_no(company: Company) -> str:
    """Сквозной номер входящего «П-YY-N» на компанию (атомарно).

    Паттерн ядра — ``_next_change_permission_code``: строка реестра
    блокируется ``select_for_update``; YY — две последние цифры года
    выдачи. Вызывается только внутри ``transaction.atomic``.
    """
    registry, _ = EmailNumberRegistry.objects.get_or_create(company=company)
    registry = EmailNumberRegistry.objects.select_for_update().get(pk=registry.pk)
    registry.last_incoming += 1
    registry.save(update_fields=['last_incoming'])
    year_suffix = timezone.localdate().year % 100
    return f'П-{year_suffix:02d}-{registry.last_incoming}'


def _next_outgoing_no(company: Company) -> str:
    """Сквозной номер исходящего «ИСХ-YY-N» на компанию (атомарно)."""
    registry, _ = EmailNumberRegistry.objects.get_or_create(company=company)
    registry = EmailNumberRegistry.objects.select_for_update().get(pk=registry.pk)
    registry.last_outgoing += 1
    registry.save(update_fields=['last_outgoing'])
    year_suffix = timezone.localdate().year % 100
    return f'ИСХ-{year_suffix:02d}-{registry.last_outgoing}'


def fetch_new_emails(account_id: int, transport=None) -> dict:
    """Один цикл сбора ящика (критерий P1: «сбор → карточка»).

    Транспорт — за портом MailTransport; в P-1 доступен NullTransport,
    ImapSmtpAdapter — P-2. Celery Beat / redis-лок / лимиты цикла —
    P-2 (Спека P2); здесь синхронный вызов для тестов и ручного сбора.
    """
    account = (
        EmailAccount.objects
        .select_related('company')
        .filter(pk=account_id, active=True)
        .first()
    )
    if account is None:
        raise ValueError('Активный почтовый ящик не найден')
    transport = transport or NullTransport()
    raws = transport.fetch_new(account)
    created_count = 0
    skipped_count = 0
    for raw in raws:
        _, created = create_incoming_email(account, raw)
        if created:
            created_count += 1
        else:
            skipped_count += 1
    return {
        'fetched': len(raws),
        'created': created_count,
        'skipped': skipped_count,
    }


# ---------------------------------------------------------------------------
# Статусы, категория, привязки — с проверкой прав
# ---------------------------------------------------------------------------


def _get_company_email(user: User, email_id: int) -> IncomingEmail:
    """Письмо компании пользователя или отказ (мультитенантность)."""
    email = (
        IncomingEmail.objects
        .select_related('company', 'email_account')
        .filter(pk=email_id)
        .first()
    )
    if email is None:
        raise ValueError('Письмо не найдено')
    company = get_mail_company(user)
    if not user.is_superuser and (company is None or email.company_id != company.pk):
        # Чужие письма не видны вовсе (критерий приёмки P-1).
        raise ValueError('Письмо не найдено')
    return email


def assign_email(
    user: User,
    email_id: int,
    project_id: int | None = None,
    assignee_id: int | None = None,
) -> IncomingEmail:
    """Привязка письма к проекту и исполнителю — ГИП и РО."""
    if not can_assign_email(user):
        raise PermissionDenied('Привязка письма — право ГИПа и руководителя отдела')
    email = _get_company_email(user, email_id)
    if project_id is not None:
        project = (
            Project.objects
            .filter(pk=project_id, company=email.company, is_deleted=False)
            .first()
        )
        if project is None:
            raise ValueError('Проект не найден в компании письма')
        email.project = project
    if assignee_id is not None:
        profile = (
            UserProfile.objects
            .filter(user_id=assignee_id, company=email.company)
            .exclude(role__in=('customer', 'contractor'))
            .first()
        )
        if profile is None:
            raise ValueError('Исполнитель не найден в компании письма')
        email.assigned_to = profile.user
    email.save(update_fields=['project', 'assigned_to', 'updated_at'])
    return email


def set_email_category(
    user: User,
    email_id: int,
    category: str,
    confidence: float | None = None,
) -> IncomingEmail:
    """Смена категории — инженер ПДО, ГИП, РО, админ (скоуп P-1.2).

    Ручное подтверждение категории по правилу P5 переводит письмо из
    ``new`` в ``classified``; категория SPAM скрывает письмо (статус
    spam, восстановимо).
    """
    if not can_change_category(user):
        raise PermissionDenied('Смена категории — право инженера ПДО, ГИПа, РО и админа')
    email = _get_company_email(user, email_id)
    if category not in EMAIL_CATEGORY_CODES:
        raise ValueError(f'Неизвестная категория: {category}')
    email.category = category
    email.category_confidence = confidence
    if email.status == IncomingEmail.Status.NEW:
        email.status = IncomingEmail.Status.CLASSIFIED
    if category == 'SPAM':
        email.status = IncomingEmail.Status.SPAM
    email.save(update_fields=['category', 'category_confidence', 'status', 'updated_at'])
    return email


def change_status(user: User, email_id: int, new_status: str) -> IncomingEmail:
    """Смена статуса по матрице переходов (правило 2 Спеки).

    Права: хвостовые ветки (archived) — право привязки (ГИП/РО);
    конвертации in_task/registered выполняют действия P-3; «спам» —
    только mark_email_as_spam.
    """
    if not can_assign_email(user):
        raise PermissionDenied('Смена статуса письма — право ГИПа и руководителя отдела')
    email = _get_company_email(user, email_id)
    allowed = STATUS_TRANSITIONS.get(email.status, frozenset())
    if new_status not in allowed:
        raise ValueError(f'Переход {email.status} → {new_status} запрещён')
    email.status = new_status
    email.save(update_fields=['status', 'updated_at'])
    return email


def mark_email_as_spam(user: User, email_id: int) -> IncomingEmail:
    """«Спам» — скрыть из общих списков (восстановимо; право ПДО,
    ГИП/РО/админ — решение владельца, P-1.2)."""
    if not can_mark_spam(user):
        raise PermissionDenied('Пометка «Спам» — право инженера ПДО, ГИПа, РО и админа')
    email = _get_company_email(user, email_id)
    if email.status == IncomingEmail.Status.SPAM:
        return email
    email.status = IncomingEmail.Status.SPAM
    email.save(update_fields=['status', 'updated_at'])
    return email


def restore_email_from_spam(user: User, email_id: int) -> IncomingEmail:
    """Восстановление из спама — тот же скоуп, что и can_mark_spam.

    Письмо возвращается в classified, если категория известна, иначе в new.
    """
    if not can_mark_spam(user):
        raise PermissionDenied('Восстановление из спама — право инженера ПДО, ГИПа, РО и админа')
    email = _get_company_email(user, email_id)
    if email.status != IncomingEmail.Status.SPAM:
        raise ValueError('Письмо не в спаме')
    email.status = (
        IncomingEmail.Status.CLASSIFIED
        if email.category
        else IncomingEmail.Status.NEW
    )
    email.save(update_fields=['status', 'updated_at'])
    return email


# ---------------------------------------------------------------------------
# Исходящие письма (минимум P-1: черновик и отправка через порт)
# ---------------------------------------------------------------------------


def _validate_addresses(addresses: Iterable[str], field_name: str) -> list[str]:
    cleaned: list[str] = []
    for address in addresses or []:
        address = (address or '').strip()
        if not address:
            continue
        if '@' not in address:
            raise ValueError(f'{field_name}: некорректный адрес {address!r}')
        cleaned.append(address)
    return cleaned


def create_outgoing_email(
    user: User,
    subject: str,
    to_addresses: Iterable[str],
    cc_addresses: Iterable[str] | None = None,
    body_text: str = '',
    related_object=None,
) -> OutgoingEmail:
    """Черновик исходящего письма («ИСХ-YY-N» присваивается при отправке)."""
    to_cleaned = _validate_addresses(list(to_addresses or []), 'Кому')
    if not to_cleaned:
        raise ValueError('Указание хотя бы одного адресата обязательно')
    cc_cleaned = _validate_addresses(list(cc_addresses or []), 'Копия')
    email = OutgoingEmail(
        company=get_mail_company(user),
        subject=subject or '',
        to_addresses=to_cleaned,
        cc_addresses=cc_cleaned,
        body_text=body_text or '',
        status=OutgoingEmail.Status.DRAFT,
        created_by=user,
    )
    if related_object is not None:
        from django.contrib.contenttypes.models import ContentType

        email.content_type = ContentType.objects.get_for_model(related_object)
        email.object_id = related_object.pk
    email.save()
    return email


def send_outgoing_email(user: User, email_id: int, transport=None) -> OutgoingEmail:
    """Отправка через порт MailTransport с регистрацией «ИСХ-YY-N».

    Права отправки — как у привязки (ГИП/РО); боевой конверт-адаптер —
    P-2. Правило 9 Спеки соблюдается в P-3: отправка — явное действие
    человека, LLM только черновики.
    """
    if not can_assign_email(user):
        raise PermissionDenied('Отправка письма — право ГИПа и руководителя отдела')
    email = OutgoingEmail.objects.filter(pk=email_id).first()
    if email is None:
        raise ValueError('Письмо не найдено')
    company = get_mail_company(user)
    if not user.is_superuser and (company is None or email.company_id != company.pk):
        raise ValueError('Письмо не найдено')
    if email.status not in (OutgoingEmail.Status.DRAFT, OutgoingEmail.Status.FAILED):
        raise ValueError(f'Отправка возможна из черновика или после ошибки, текущий статус: {email.status}')
    transport = transport or NullTransport()
    accepted = transport.send(email)
    with transaction.atomic():
        if accepted:
            email.status = OutgoingEmail.Status.SENT
            email.sent_at = timezone.now()
            email.registered_no = _next_outgoing_no(email.company)
        else:
            email.status = OutgoingEmail.Status.FAILED
        email.save(update_fields=['status', 'sent_at', 'registered_no'])
    return email


def overdue_email_ids(user: User, within_days: int | None = None) -> list[int]:
    """ID писем с просроченным сроком отработки (фильтр «срок» реестра)."""
    queryset = visible_emails(user).filter(due_date__isnull=False)
    today = timezone.localdate()
    if within_days is not None:
        queryset = queryset.filter(due_date__lte=today + timedelta(days=within_days))
    else:
        queryset = queryset.filter(due_date__lt=today)
    return list(queryset.values_list('pk', flat=True))
