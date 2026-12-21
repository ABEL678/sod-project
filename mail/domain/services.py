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
  «Перенаправить» — этап P-3;
- P-5: подсказка LLM-сортировки (отдельный модуль
  ``mail.domain.classify``), очередь «Подтвердить» и бейдж-счётчик,
  дашборд почты (три метрики), постановка новых писем в очередь
  классификации из цикла сбора.

Отложено в P-2 (Спека P2): ImapSmtpAdapter, Celery-задача fetch_mail_all,
redis-лок от параллельных запусков, шифрование секрета, лимиты цикла.
Реализовано в P-2; P-7б добавляет параллельный контур — IMAP-поллер
рабочих ящиков ``Mailbox`` (шифрование секрета тем же механизмом,
дедуп общий с ручным завозом, суточный лимит классификаций,
отказоустойчивость с отключением ящика).
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable

from django.contrib.auth.models import User  # type: ignore[attr-defined]
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone

from mail.adapters import (
    default_fetch_lock,
    default_mailbox_lock,
    default_mailbox_transport,
    default_transport,
)
from mail.adapters.null_transport import NullTransport
from mail.domain.crypto import MailSecretKeyError
from mail.domain.eml import EmlParseError, parse_eml
from mail.domain.models import (
    EmailAccount,
    EmailAttachment,
    EmailCategory,
    EmailDocumentLink,
    EmailNumberRegistry,
    EmailTaskLink,
    IncomingEmail,
    Mailbox,
    MailTask,
    OutgoingEmail,
)
from mail.ports.mail_transport import MailConnectionError, RawEmail
from storage.domain.models import Company, DesignTask, Folder, Project, Section, UserProfile

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Роли и права (Спека P1: «просмотр реестра — все штатные; привязка
# проекта/исполнителя — ГИП, РО; смена категории и „спам“ — операторы
# почты: ГИП, руководитель, администратор»).
#
# Выделенной роли оператора почты в системе нет (решение владельца
# 10.12.2026): почтовый контур ведёт каждый сотрудник самостоятельно,
# поэтому роль pdo («Инженер ПДО») удалена из UserProfile.ROLE_CHOICES.
# ---------------------------------------------------------------------------

# Штатные роли (ТЗ 2.4, таблица 2: администратор, ГИП, руководитель
# отдела, инженер, нормоконтролёр, сметчик, наблюдатель).
# Сметчика в коде ядра нет; customer/contractor — внешние (не штатные)
# и в реестр почты не допускаются.
STAFF_ROLES = (
    'admin', 'manager', 'gip', 'developer', 'checker', 'normocontrol', 'viewer',
)
# Привязка проекта/исполнителя: ГИП и руководитель отдела.
MAIL_ASSIGN_ROLES = ('gip', 'manager')
# Роли оператора почты: смена категории, «спам»/восстановление,
# ручной сбор, конвертации и дашборд почты. ГИП, руководитель, админ.
MAIL_OPERATOR_ROLES = ('gip', 'manager', 'admin')

# ─── P-2: лимиты и пороги цикла сбора (Спека P2, чек-лист P-2) ───
# Лимит писем за цикл соблюдается в адаптере (FETCH_CYCLE_LIMIT); здесь —
# порог вложения и алерта останова.
MAIL_ATTACHMENT_SIZE_LIMIT = 25 * 1024 * 1024  # 25 МБ — сверх — заглушка
# Алерт останова: после N подряд неудачных циклов (предложение чек-листа
# §3.5), один на инцидент; восстановление закрывает инцидент.
MAIL_FETCH_FAILURE_THRESHOLD = 3

# M-4-UI-3: предел POST-выборки массового действия — 200 id. Превышение
# отклоняется целиком (ни одно письмо не меняется), сообщение без
# выполнения; защита от случайной «выделить всё» на большой выборке и
# от тяжёлых транзакций.
MAIL_BULK_MAX_IDS = 200

# Стартовый набор категорий P5 — ИСТОЧНИК СИДОВ И ТЕСТОВ (fallback).
# Боевой путь читает справочник из БД: mail/domain/models.py::EmailCategory
# (ТЗ 5.2/8.3 — конфигурируемые данные, правка без релиза; аудит п. 5).
# Код из этого кортежа обязан совпадать с data-миграцией mail/0005 —
# проверяется тестом.
EMAIL_CATEGORY_CODES = (
    'TASK_REQUEST',
    'IRD_REQUEST',
    'REVIEW_REMARK',
    'DOC_DELIVERY',
    'CONTRACT',
    'INFO',
    'SPAM',
)

# Кэш активных категорий в рамках процесса. Инвалидация — по подписи
# справочника (число строк + max(updated_at)): правка категории в админке
# любого воркера видна остальным без перезапуска и без сигналов.
_ACTIVE_CATEGORIES_CACHE: dict = {'signature': None, 'rows': ()}


def _category_cache_signature() -> tuple:
    from django.db.models import Count, Max, Q

    aggregate = EmailCategory.objects.aggregate(
        count=Count('pk'),
        active=Count('pk', filter=Q(is_active=True)),
        updated=Max('updated_at'),
    )
    return (aggregate['count'], aggregate['active'], aggregate['updated'])


def active_categories() -> list[EmailCategory]:
    """Активные категории справочника P5, порядок — sort_order, pk."""
    signature = _category_cache_signature()
    cache = _ACTIVE_CATEGORIES_CACHE
    if cache['signature'] != signature:
        cache['rows'] = tuple(
            EmailCategory.objects.filter(is_active=True).order_by('sort_order', 'pk')
        )
        cache['signature'] = signature
    return list(cache['rows'])


def active_category_codes() -> tuple[str, ...]:
    """Коды активных категорий — единственный допустимый набор для писем."""
    return tuple(category.code for category in active_categories())


def category_is_active(code: str) -> bool:
    """Код есть в активном справочнике (валидация «неизвестный — fail»)."""
    return bool(code) and code in active_category_codes()


def category_choices() -> list[tuple[str, str]]:
    """Пары (код, название) для фильтров и форм категории."""
    return [(category.code, category.title) for category in active_categories()]


def category_titles(*, include_inactive: bool = False) -> dict[str, str]:
    """Карта «код → человекочитаемое название» справочника EmailCategory.

    Для реестра/карточки (P-5b): показываем название из БД, код — вторичной
    меткой/тултипом. ``include_inactive=True`` нужен для писем со старой
    (отключённой) категорией: название всё равно берём из справочника, а
    если строки нет вовсе — вызывающий показывает код как есть, без падения.
    """
    queryset = EmailCategory.objects.all()
    if not include_inactive:
        queryset = queryset.filter(is_active=True)
    return dict(queryset.values_list('code', 'title'))


# Единый человекочитаемый текст ошибки уверенности (P-5b): в баннер
# django.messages не должен попадать технический текст float()/ValueError.
MAIL_CONFIDENCE_ERROR = 'Уверенность — число от 0 до 1'


def parse_category_confidence(raw) -> float | None:
    """Разбор уверенности из формы: принимает ``0.1`` и ``0,1`` (P-5b).

    Пустое значение — None (поле необязательное). Разделитель-запятая
    нормализуется в точку; нечисловое значение или выход за [0, 1] —
    ValueError с человекочитаемым текстом ``MAIL_CONFIDENCE_ERROR``.
    """
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        value = float(raw)
    else:
        text = str(raw).strip()
        if not text:
            return None
        try:
            value = float(text.replace(',', '.'))
        except (TypeError, ValueError):
            raise ValueError(MAIL_CONFIDENCE_ERROR) from None
    if not 0 <= value <= 1:
        raise ValueError(MAIL_CONFIDENCE_ERROR)
    return value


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
    """Смена категории — оператор почты: ГИП, руководитель, администратор.

    Скоуп P-1 («ГИП, РО, админ») сохранён целиком; выделенная роль
    оператора почты удалена из системы (решение владельца 10.12.2026).
    """
    if user.is_superuser:
        return True
    return _profile_role(user) in MAIL_OPERATOR_ROLES


def can_mark_spam(user: User) -> bool:
    """«Спам»/восстановление — оператор почты: ГИП, руководитель, админ.

    Скоуп P-1 («ГИП, РО, админ») сохранён целиком (решение владельца
    10.12.2026: отдельная роль оператора почты не нужна).
    """
    if user.is_superuser:
        return True
    return _profile_role(user) in MAIL_OPERATOR_ROLES


def can_fetch_mail(user: User) -> bool:
    """Ручной (аварийный) сбор — оператор почты (Спека P2).

    Скоуп — MAIL_OPERATOR_ROLES (gip, manager, admin): ГИП, руководитель
    и администратор ведут почтовый контур; фактическое поведение админа
    зафиксировано в отчёте P-2 — чек-лист §3.1 «доступ admin — по
    конвенции ядра»."""
    if user.is_superuser:
        return True
    return _profile_role(user) in MAIL_OPERATOR_ROLES


def can_view_mail_menu(user: User) -> bool:
    """Пункт меню «Почта» — операционные роли контура.

    Видимость пункта уже доступа к реестру (``can_view_mail_registry``:
    все штатные роли открывают /mail/ по прямой ссылке — поведение не
    меняется). Меню показываем оператору почты — ГИПу, руководителю и
    админу — скоуп MAIL_OPERATOR_ROLES (суперюзер — по конвенции ядра)
    с компанией профиля: без неё реестр отдаёт 403 и пункт был бы
    «мёртвым».
    """
    if user.is_superuser:
        return True
    return (
        _profile_role(user) in MAIL_OPERATOR_ROLES
        and get_mail_company(user) is not None
    )


def visible_emails(user: User):
    """Реестр писем компании пользователя; спам скрыт из общих списков.

    «Спам» виден только тем, кто вправе его помечать (восстановление),
    и только при явном фильтре статуса.

    P-6a (гибридная привязка): письмо, заведённое через ящик сотрудника
    (``mailbox`` заполнен), до подтверждения привязки владельцем видно
    ТОЛЬКО владельцу ящика. После подтверждения — владельцу,
    ответственным заданий по объекту и операторам почты
    (MAIL_OPERATOR_ROLES).

    P-7а-fix (аудит В-1): письма без ящика делятся на два вида:

    - legacy-письма сборщика P-2 (``mailbox`` пуст, ``email_account``
      заполнен) — сохраняют прежние правила видимости реестра компании;
    - осиротевший ручной завоз (``mailbox`` пуст, ``email_account``
      пуст — ящик удалён) — не виден никому, кроме администратора
      (роль ``admin``) и суперюзера. Владелец удалённого ящика его
      больше не видит и не подтверждает (``can_confirm_binding``).
    """
    company = get_mail_company(user)
    if company is None:
        return IncomingEmail.objects.none()
    queryset = (
        IncomingEmail.objects
        .filter(company=company)
        .select_related(
            'project', 'assigned_to', 'email_account', 'mailbox',
            'suggested_object',
        )
        .prefetch_related('attachments')
    )
    if not user.is_superuser:
        role = _profile_role(user)
        # P-2: только legacy-письма сборщика (аккаунт есть), не путать
        # с осиротевшим ручным завозом (аккаунта нет).
        legacy = Q(mailbox__isnull=True, email_account__isnull=False)
        own = Q(mailbox__user=user)
        confirmed = Q(binding_confirmed_at__isnull=False)
        if role == 'admin':
            # Администратор видит и осиротевшие ручные письма.
            visible = Q(mailbox__isnull=True) | own | confirmed
        elif role in MAIL_OPERATOR_ROLES:
            # Ответственный задания видит подтверждённые письма объекта,
            # по которому у него есть задание (досье объекта).
            visible = legacy | own | confirmed
        else:
            assigned_objects = MailTask.objects.filter(
                assignee=user,
            ).values('object_id')
            visible = (
                legacy
                | own
                | (confirmed & Q(project__in=assigned_objects))
            )
        queryset = queryset.filter(visible)
    if not user.is_superuser and _profile_role(user) != 'admin':
        # Осиротевший ручной завоз не показываем никому, кроме админа,
        # даже если привязка была подтверждена до удаления ящика.
        queryset = queryset.exclude(
            mailbox__isnull=True,
            email_account__isnull=True,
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


def _attachment_stub_text(email: IncomingEmail, size: int) -> str:
    """Текст заглушки вложения сверх 25 МБ (Спека P2) с путём к
    исходному письму (RFC822 сохранён в хранилище)."""
    return (
        f'Вложение превышает лимит {MAIL_ATTACHMENT_SIZE_LIMIT // (1024 * 1024)} МБ '
        f'({size} байт) и не сохранено как файл. '
        f'Полное исходное письмо сохранено в СОД: {email.raw_file.name or "(недоступен)"}.'
    )


def create_incoming_email(account: EmailAccount, raw: RawEmail):
    """Создаёт письмо реестра из сырого письма транспорта.

    - идемпотентность: повтор по (account, message_id) возвращает
      существующее письмо, ничего не создавая (Спека P1);
    - вложения: файл → хранилище (FileStorage), sha256 и размер;
      вложение сверх MAIL_ATTACHMENT_SIZE_LIMIT (25 МБ) заменяется
      заглушкой с путём к исходному письму — письмо не теряется
      (Спека P2, чек-лист §3.1);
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
            filename = attachment.filename or 'attachment.bin'
            if len(content) > MAIL_ATTACHMENT_SIZE_LIMIT:
                # Спека P2: вложение сверх лимита — заглушка с путём к
                # исходному письму; письмо и остальные вложения не теряются.
                content = _attachment_stub_text(email, len(content)).encode('utf-8')
                filename = f'{filename}.over-limit.txt'
            record = EmailAttachment(
                incoming_email=email,
                filename=filename,
                size=len(content),
                sha256=hashlib.sha256(content).hexdigest(),
                ocr_status=EmailAttachment.OcrStatus.PENDING,
            )
            record.file.save(filename, ContentFile(content), save=False)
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


def mail_daily_incoming_count(company: Company) -> int:
    """Принятые письма компании за текущие календарные сутки (В11).

    Считаются СОЗДАННЫЕ записи реестра (``created_at`` — серверное время
    приёма), а не ``received_at`` из заголовка письма: дата получения
    управляется отправителем, и по ней суточный лимит обходился бы
    подделкой заголовка. Границы суток — временная зона проекта
    (``created_at__date`` в локальной зоне).
    """
    return IncomingEmail.objects.filter(
        company=company,
        created_at__date=timezone.localdate(),
    ).count()


def _daily_incoming_limit() -> int:
    """Суточный лимит принятых писем на организацию (settings, В11).

    Уровень проекта — ``MAIL_DAILY_INCOMING_LIMIT`` (10 000 по ТЗ 3.10);
    настройки ящика не вводятся (решение владельца). 0/пусто — лимит
    не применяется (значение по умолчанию задано в settings).
    """
    from django.conf import settings as django_settings

    try:
        return max(int(getattr(django_settings, 'MAIL_DAILY_INCOMING_LIMIT', 0) or 0), 0)
    except (TypeError, ValueError):
        logger.error(
            'MAIL_DAILY_INCOMING_LIMIT=%r не является числом — лимит отключён',
            getattr(django_settings, 'MAIL_DAILY_INCOMING_LIMIT', None),
        )
        return 0


def fetch_new_emails(account_id: int, transport=None) -> dict:
    """Один цикл сбора ящика (критерий P1: «сбор → карточка»).

    Транспорт — за портом MailTransport; в P-1 доступен NullTransport,
    ImapSMTP — P-2. Celery Beat / redis-лок / лимиты цикла — P-2.

    В11 (аудит п. 1): перед приёмом очередного письма проверяется
    суточный лимит компании. При исчерпании цикл останавливается:
    письма, принятые до превышения, уже сохранены (fail-safe, не
    fail-atomic — каждая запись в своей транзакции), в отчёт идёт
    ``limit_reached``, в last_error ящика и алерт-канал — сообщение.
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
    limit = _daily_incoming_limit()
    accepted_today = mail_daily_incoming_count(account.company) if limit else 0
    created_count = 0
    skipped_count = 0
    queued_count = 0
    parse_errors = 0
    limit_reached = False
    for raw in raws:
        if limit and accepted_today >= limit:
            limit_reached = True
            break
        # Аудит 2026-12-20 (M-4): «отравленное» письмо не должно останавливать
        # ящик навсегда. Исключение разбора/записи одного письма (битая
        # кодировка, заголовок сверх лимитов, IntegrityError на дедупе и
        # прочее вне MailConnectionError) раньше вылетало из цикла: watermark
        # не сохранялся, и на следующем тике то же письмо выбиралось снова —
        # сбор ящика замирал без алерта (счётчик останова растёт только на
        # MailConnectionError/MailSecretKeyError). Теперь письмо пропускается
        # с WARNING (без тела письма — только UID и ящик), остальные письма
        # цикла сохраняются, watermark по циклу двигается штатно.
        try:
            email, created = create_incoming_email(account, raw)
        except MailConnectionError:
            raise
        except Exception as error:  # noqa: BLE001 — изоляция одного письма
            parse_errors += 1
            logger.warning(
                'Сбор почты: письмо UID %s ящика %s не принято (%s: %s) — '
                'пропущено, сбор продолжается',
                getattr(raw, 'uid', '?'),
                account.pk,
                type(error).__name__,
                error,
            )
            continue
        if created:
            created_count += 1
            accepted_today += 1
            # P-5 (Спека P5, п. 26 конвейера): новое письмо ставится в
            # очередь LLM-сортировки. Это только отметка очереди — LLM в
            # момент сбора НЕ вызывается (разбор очереди — Celery Beat,
            # mail.domain.classify.process_classification_queue).
            from mail.domain.classify import schedule_email_classify

            if schedule_email_classify(email.pk):
                queued_count += 1
        else:
            skipped_count += 1
    if limit_reached:
        _register_limit_stop(account, accepted_today, limit)
    report = {
        'fetched': len(raws),
        'created': created_count,
        'skipped': skipped_count,
        'queued': queued_count,
        # Аудит 2026-12-20 (M-4): письма, отклонённые разбором/записью
        # (изоляция одного письма). Ненулевое значение — повод для
        # владельца проверить ящик, но сбор при этом не останавливается.
        'parse_errors': parse_errors,
    }
    if limit_reached:
        report.update({
            'limit_reached': True,
            'limit': limit,
            'accepted_today': accepted_today,
        })
    return report


# ---------------------------------------------------------------------------
# P-2: оркестрация сбора — лок, watermark, счётчики останова, алерты
# (Спека P2: Celery fetch_mail_all, redis-лок, продолжение с последнего
# UID; алерты — email через существующий SMTP-контур уведомлений + ERROR
# в лог; вебхук отложен — решение владельца 02.12.2026).
# ---------------------------------------------------------------------------


def _fetch_due(account: EmailAccount) -> bool:
    """Пора ли опрашивать ящик: прошло ≥ poll_interval с успешного цикла."""
    if account.last_fetch_at is None:
        return True
    elapsed = (timezone.now() - account.last_fetch_at).total_seconds()
    return elapsed >= max(int(account.poll_interval or 0), 0)


def fetch_mail_account(account_id: int, transport=None) -> dict:
    """Один цикл сбора ящика с учётом останова и watermark (P-2).

    - сбой соединения/аутентификации или отсутствие ключа
      MAIL_SECRET_KEY (fail-closed) → счётчик останова +1, при пороге —
      алерт; письмо в отчёте failed=True, исключение наружу не идёт
      (Beat-цикл продолжает остальные ящики);
    - успех → watermark (last_uid/uidvalidity — от атрибутов адаптера
      last_seen_uid/last_uidvalidity), last_fetch_at, счётчики сброшены.
    """
    account = (
        EmailAccount.objects
        .select_related('company')
        .filter(pk=account_id, active=True)
        .first()
    )
    if account is None:
        raise ValueError('Активный почтовый ящик не найден')
    transport = transport or default_transport()
    try:
        report = fetch_new_emails(account_id, transport=transport)
    except MailSecretKeyError as error:
        return _register_fetch_failure(account, error)
    except MailConnectionError as error:
        return _register_fetch_failure(account, error)
    # В11: при остановке по суточному лимиту last_error несёт сообщение
    # об остановке и не должен затираться успешным циклом.
    _register_fetch_success(
        account, transport, keep_error=bool(report.get('limit_reached')),
    )
    return {'failed': False, 'account': account.name, 'account_id': account.pk, **report}


def fetch_mail_all(
    company: Company | None = None,
    force: bool = False,
    transport=None,
    lock_factory=None,
) -> list[dict]:
    """Цикл Celery Beat / ручной сбор: все активные ящики (или компании).

    - лок (порт FetchLock, боевой адаптер — Redis, ключ
      ``mail:fetch:<id>``, TTL = poll_interval × 2) защищает от
      параллельных запусков одного ящика: занято → skipped;
    - без force ящик опрашивается, только если прошло ≥ poll_interval
      с последнего успешного цикла (_fetch_due);
    - Redis недоступен → acquire() = False (fail-safe «пропуск»,
      решение зафиксировано в отчёте P-2), дублей нет.

    Возвращает список отчётов по ящикам (FetchReport из Спеки P2).
    """
    accounts = (
        EmailAccount.objects
        .filter(active=True)
        .select_related('company')
        .order_by('pk')
    )
    if company is not None:
        accounts = accounts.filter(company=company)
    lock_factory = lock_factory or default_fetch_lock
    reports: list[dict] = []
    for account in accounts:
        try:
            if not force and not _fetch_due(account):
                reports.append({
                    'account': account.name,
                    'account_id': account.pk,
                    'skipped': True,
                    'reason': 'not-due',
                })
                continue
            lock = lock_factory(account)
            if not lock.acquire():
                reports.append({
                    'account': account.name,
                    'account_id': account.pk,
                    'skipped': True,
                    'reason': 'locked',
                })
                continue
            try:
                reports.append(fetch_mail_account(account.pk, transport=transport))
            finally:
                lock.release()
        except Exception as error:  # noqa: BLE001 — приёмка D3: один ящик
            # не валит цикл Beat: остальные продолжают, по упавшему —
            # failed-отчёт. Сообщение ошибки может быть небезопасным
            # (неожиданный класс) — в отчёт идёт только имя класса.
            logger.error(
                'fetch_mail_all: неожиданный сбой цикла ящика %s: %s: %s',
                account.name, type(error).__name__, error,
            )
            reports.append({
                'failed': True,
                'account': account.name,
                'account_id': account.pk,
                'error': type(error).__name__,
                'fetched': 0,
                'created': 0,
                'skipped': 0,
            })
    return reports


def _register_fetch_success(
    account: EmailAccount,
    transport,
    *,
    keep_error: bool = False,
) -> dict:
    """Успешный цикл: watermark + сброс счётчиков останова (инцидент закрыт).

    ``keep_error=True`` — цикл завершился остановкой по суточному лимиту
    (В11): last_error с сообщением об остановке сохраняется.
    """
    account = EmailAccount.objects.get(pk=account.pk)
    was_failing = account.failure_count > 0
    account.last_fetch_at = timezone.now()
    account.failure_count = 0
    if not keep_error:
        account.last_error = ''
    account.alert_sent_at = None
    # Watermark обновляется только реальными значениями адаптера:
    # тестовые транспорты без атрибутов watermark не затирают позицию.
    # P-2-fix: '0' — валидный watermark после сброса UIDVALIDITY (пустая
    # выдача), поэтому пустая строка — единственный признак «адаптер
    # watermark не сообщил».
    last_seen_uid = getattr(transport, 'last_seen_uid', '') or ''
    uidvalidity = getattr(transport, 'last_uidvalidity', '') or ''
    # P-2-fix-2 (F-6): UIDVALIDITY сохраняется только вместе с watermark —
    # пара не расщепляется. Иначе возможен старый last_uid при новом
    # uidvalidity (ровно дефект N3, но со стороны сервиса).
    watermark_saved = False
    if last_seen_uid and str(last_seen_uid).isdigit():
        account.last_uid = str(last_seen_uid)
        watermark_saved = True
    if watermark_saved and uidvalidity:
        account.uidvalidity = uidvalidity
    account.save(update_fields=[
        'last_fetch_at', 'failure_count', 'last_error', 'alert_sent_at',
        'last_uid', 'uidvalidity', 'updated_at',
    ])
    if was_failing:
        logger.info('Сбор почты %s восстановлен (водяной знак: UID %s)', account, account.last_uid)
    return {
        'failed': False,
        'account': account.name,
        'account_id': account.pk,
    }


def _register_fetch_failure(account: EmailAccount, error: Exception) -> dict:
    """Неудачный цикл: счётчик останова +1; по порогу — алерт один на инцидент."""
    account = EmailAccount.objects.get(pk=account.pk)
    account.failure_count = (account.failure_count or 0) + 1
    # Сообщение ошибки безопасно: адаптер не кладёт секрет в тексты.
    account.last_error = f'{type(error).__name__}: {error}'
    # Приёмка D3: счётчик и ошибка сохраняются ДО отправки алерта —
    # падение процесса между send и save больше не теряет инцидент.
    account.save(update_fields=['failure_count', 'last_error', 'updated_at'])
    alert_sent = False
    if (
        account.failure_count >= MAIL_FETCH_FAILURE_THRESHOLD
        and account.alert_sent_at is None
    ):
        alert_sent = _send_fetch_alert(account)
        if alert_sent:
            account.alert_sent_at = timezone.now()
            account.save(update_fields=['alert_sent_at', 'updated_at'])
    logger.error(
        'Сбор почты остановлен: %s — %d подряд неудач: %s',
        account, account.failure_count, account.last_error,
    )
    return {
        'failed': True,
        'account': account.name,
        'account_id': account.pk,
        'error': account.last_error,
        'failure_count': account.failure_count,
        'alert_sent': alert_sent,
        'fetched': 0,
        'created': 0,
        'skipped': 0,
    }


def _alert_recipient() -> str:
    """Адрес алерт-канала mail: MAIL_ALERT_EMAIL, пусто → DEFAULT_FROM_EMAIL."""
    from django.conf import settings as django_settings

    return getattr(django_settings, 'MAIL_ALERT_EMAIL', '') or getattr(
        django_settings, 'DEFAULT_FROM_EMAIL', '',
    )


def _send_fetch_alert(account: EmailAccount) -> bool:
    """Email-алерт останова через существующий SMTP-контур уведомлений.

    Канал утверждён владельцем 02.12.2026: storage.tasks.send_notification_email
    (EMAIL_BACKEND/DEFAULT_FROM_EMAIL) + запись ERROR в лог. Адрес —
    MAIL_ALERT_EMAIL; пусто → DEFAULT_FROM_EMAIL. Вебхук отложен.
    В тексте — ящик, компания, время последнего успеха, класс ошибки;
    секрета нет (ни пароля ящика, ни MAIL_SECRET_KEY).
    """
    recipient = _alert_recipient()
    subject = f'СОД: остановлен сбор почты — {account.name}'
    message = (
        f'Сбор почты остановлен.\n'
        f'Ящик: {account.name} ({account.login}@{account.host})\n'
        f'Компания: {account.company}\n'
        f'Время последнего успеха: '
        f'{account.last_fetch_at.strftime("%d.%m.%Y %H:%M") if account.last_fetch_at else "—"}\n'
        f'Неудачных циклов подряд: {account.failure_count}\n'
        f'Класс ошибки: {account.last_error}\n'
        f'Секреты не передаются в алерте (контракт P-2).'
    )
    if not recipient:
        logger.error('MAIL_ALERT_EMAIL/DEFAULT_FROM_EMAIL не заданы — email-алерт не отправлен')
        return False
    # Существующий контур уведомлений; eager-режим (dev/тесты) — синхронно.
    from storage.tasks import send_notification_email

    send_notification_email.delay(recipient, subject, message)
    logger.error('Алерт останова сбора отправлен на %s: %s', recipient, subject)
    return True


def _register_limit_stop(account: EmailAccount, accepted: int, limit: int) -> bool:
    """Остановка сбора по суточному лимиту компании (В11, ТЗ 3.10).

    Поведение по решению владельца: цикл останавливается; сообщение —
    в last_error ящика и в алерт-канал mail (существующий механизм
    алертов). Письма, принятые до превышения, сохранены (fail-safe).
    ``alert_sent_at`` не трогается: это счётчик инцидентов недоступности
    ящика, а лимит — не сбой соединения.
    """
    message = (
        f'Суточный лимит входящих писем организации исчерпан: '
        f'{accepted} из {limit}. Сбор остановлен до следующих календарных суток.'
    )
    account.last_error = message
    account.save(update_fields=['last_error', 'updated_at'])
    logger.error('Сбор почты остановлен по лимиту: %s — %s', account, message)
    return _send_limit_alert(account, accepted, limit)


def _send_limit_alert(account: EmailAccount, accepted: int, limit: int) -> bool:
    """Email-алерт остановки по суточному лимиту (канал — как у P-2)."""
    recipient = _alert_recipient()
    subject = f'СОД: суточный лимит входящих писем исчерпан — {account.company}'
    message = (
        f'Сбор почты остановлен по суточному лимиту организации.\n'
        f'Компания: {account.company}\n'
        f'Ящик: {account.name} ({account.login}@{account.host})\n'
        f'Принято за сутки: {accepted}\n'
        f'Лимит (MAIL_DAILY_INCOMING_LIMIT): {limit}\n'
        f'Следующие сутки — лимит обнуляется автоматически (счётчик по дате приёма).\n'
        f'Принятые до превышения письма сохранены в реестре.\n'
        f'Секреты не передаются в алерте (контракт P-2).'
    )
    if not recipient:
        logger.error('MAIL_ALERT_EMAIL/DEFAULT_FROM_EMAIL не заданы — email-алерт не отправлен')
        return False
    from storage.tasks import send_notification_email

    send_notification_email.delay(recipient, subject, message)
    logger.error('Алерт суточного лимита отправлен на %s: %s', recipient, subject)
    return True


def stalled_accounts(company: Company | None) -> list[dict]:
    """Данные бейджа «сбор остановлен N минут» для страницы «Почта».

    Ящики компании с достижением порога неудач; N минут — с последнего
    успешного сбора (last_fetch_at). Реестр при этом открывается
    (чек-лист §3.5: бейдж, не 500).
    """
    if company is None:
        return []
    now = timezone.now()
    items = []
    accounts = EmailAccount.objects.filter(
        company=company,
        active=True,
        failure_count__gte=MAIL_FETCH_FAILURE_THRESHOLD,
    ).order_by('pk')
    for account in accounts:
        minutes = None
        if account.last_fetch_at is not None:
            minutes = int((now - account.last_fetch_at).total_seconds() // 60)
        items.append({
            'name': account.name,
            'failure_count': account.failure_count,
            'minutes': minutes,
            'last_error': account.last_error,
        })
    return items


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
    """Смена/подтверждение категории — MAIL_OPERATOR_ROLES.

    Ручное подтверждение категории по правилу P5 переводит письмо из
    ``new`` в ``classified``; категория SPAM скрывает письмо (статус
    spam, восстановимо; В12 — только человеком, модель письмо не скрывает).

    Код категории обязан существовать в активном справочнике
    EmailCategory (неизвестный — ValueError). Действие человека
    фиксируется в ``category_confirmed_by/at``; при смене категории
    прежнее подтверждение сбрасывается (аудит п. 25).
    """
    if not can_change_category(user):
        raise PermissionDenied('Смена категории — право оператора почты: ГИП, руководитель, администратор')
    email = _get_company_email(user, email_id)
    if not category_is_active(category):
        raise ValueError(f'Неизвестная категория: {category}')
    changed = email.category != category
    if changed:
        # Старое подтверждение относится к прежней категории — сброс.
        reset_category_confirmation(email, save=False)
    email.category = category
    email.category_confidence = confidence
    email.category_confirmed_by = user
    email.category_confirmed_at = timezone.now()
    if email.status == IncomingEmail.Status.NEW:
        email.status = IncomingEmail.Status.CLASSIFIED
    if category == 'SPAM':
        email.status = IncomingEmail.Status.SPAM
    email.save(update_fields=[
        'category', 'category_confidence', 'status',
        'category_confirmed_by', 'category_confirmed_at', 'updated_at',
    ])
    return email


def reset_category_confirmation(email: IncomingEmail, *, save: bool = True) -> None:
    """Сброс отметки «категория подтверждена человеком» (аудит п. 25).

    Вызывается при смене категории и при применении предложения модели:
    подтверждение относится к конкретной категории и после её смены
    недействительно (метрика «доля без ручной правки» не завышается).
    """
    email.category_confirmed_by = None
    email.category_confirmed_at = None
    if save:
        email.save(update_fields=[
            'category_confirmed_by', 'category_confirmed_at', 'updated_at',
        ])


def apply_mail_classification(
    email: IncomingEmail,
    *,
    category: str | None,
    confidence: float | None,
    run=None,
) -> IncomingEmail:
    """Применяет результат классификации модели (P-5, журнал Ф0–Ф2).

    Правила:
    - категория — только код активного справочника; SPAM моделью не
      применяется вовсе (В12: автоскрытие письма решением модели
      запрещено — категорию SPAM ставит человек);
    - отметка подтверждения сбрасывается: это решение модели, а не
      человека (аудит п. 25);
    - запись журнала LLM передаётся в ``run`` (llm_run), метаданные
      пишет ``record_mail_classification``; raw-текста ответа в БД нет.
    """
    if category is not None and not category_is_active(category):
        raise ValueError(f'Неизвестная категория: {category}')
    if category == 'SPAM':
        # Предложение модели не применяется: письмо остаётся как было.
        if run is not None and email.llm_run_id != run.pk:
            email.llm_run = run
            email.save(update_fields=['llm_run', 'updated_at'])
        return email
    if category is None:
        email.category = None
        email.category_confidence = None
        if email.status == IncomingEmail.Status.CLASSIFIED:
            email.status = IncomingEmail.Status.NEW
    else:
        email.category = category
        email.category_confidence = confidence
        if email.status == IncomingEmail.Status.NEW:
            email.status = IncomingEmail.Status.CLASSIFIED
    reset_category_confirmation(email, save=False)
    if run is not None:
        email.llm_run = run
    email.save(update_fields=[
        'category', 'category_confidence', 'status', 'llm_run', 'updated_at',
        'category_confirmed_by', 'category_confirmed_at',
    ])
    return email


def record_mail_classification(
    email: IncomingEmail,
    *,
    provider: str,
    model: str,
    latency_ms: int | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    status: str = 'ok',
    error_message: str = '',
    prompt_version: str = '',
    user: User | None = None,
    correlation_id: str = '',
    company_id: int | None = None,
    stop_reason: str = '',
):
    """Журнал LLM для классификации почты — ТОЛЬКО метаданные (аудит п. 25).

    В LLMCallLog (правило приватности 357–364: тексты промптов и
    ответов в БД не хранятся) пишутся run-метаданные вызова:
    purpose=mail_classify (ai_checks Purpose), provider/model, задержка,
    токены, версия промпта, статус; ссылка на письмо — ``llm_run``.
    Ни тело письма, ни raw-вывод модели сюда не попадают — это
    исправление псевдокода Спеки P5 ``llm_log.write(..., raw=out)``.
    Возвращает созданную запись журнала.
    """
    from ai_checks.domain import llm_journal
    from ai_checks.domain.models import LLMCallLog

    # S-01/S-02: единая точка журнала (стоимость по AI_LLM_PRICE_TABLE или
    # явное «цена неизвестна», correlation_id операции, компания-арендатор,
    # статус останова/причина). Тексты писем/ответов сюда не попадают.
    run = llm_journal.record_call(
        purpose=LLMCallLog.Purpose.MAIL_CLASSIFY,
        provider=provider,
        model=model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        latency_ms=latency_ms,
        status=status,
        error_message=error_message,
        prompt_version=prompt_version,
        user=user,
        company_id=company_id if company_id is not None else email.company_id,
        correlation_id=correlation_id,
        stop_reason=stop_reason,
    )
    email.llm_run = run
    email.save(update_fields=['llm_run', 'updated_at'])
    return run


def mail_category_manual_stats(
    company: Company,
    since,
    until=None,
) -> dict:
    """Метрика P5 «доля писем без ручной правки категории» (В14, п. 25).

    Считается по ``category_confirmed_by/at`` и подсказке LLM. Письмо
    попадает в знаменатель, если у него проставлена категория; в
    числитель «без ручной правки» — если человек категорию не
    подтверждал/не исправлял ИЛИ подтвердил предложение модели как есть
    (``category == suggested_category``). Ручная правка — выбор другой
    категории, чем предложила модель, либо выбор категории без
    подсказки. Так метрика осмысленна и в P-5, где модель ничего не
    применяет сама (только подсказывает): «один клик по подсказке» не
    считается ручной правкой, «выбрал другое» — считается.

    Период — по ``received_at`` (объём входящей за период).
    Контрольный набор 200 писем (P-5) в метрику не входит: это
    синтетика для accuracy, не корреспонденция.
    """
    queryset = IncomingEmail.objects.filter(
        company=company,
        received_at__gte=since,
        # P-5: контрольный набор 200 писем — синтетика для accuracy, в
        # бизнес-метрику «доля без ручной правки» не входит.
        is_control_set=False,
    )
    if until is not None:
        queryset = queryset.filter(received_at__lt=until)
    classified = queryset.exclude(category__isnull=True).exclude(category='')
    total = classified.count()
    without_manual = classified.filter(
        Q(category_confirmed_by__isnull=True)
        | (
            Q(suggested_category__isnull=False)
            & Q(category=F('suggested_category'))
        ),
    ).count()
    manual = total - without_manual
    return {
        'total': total,
        'manual': manual,
        'without_manual': without_manual,
        'without_manual_share': (without_manual / total) if total else None,
    }


# ---------------------------------------------------------------------------
# P-5: очередь «Подтвердить», бейдж-счётчик и дашборд почты (Спека P5, В14)
#
# Очередь «Подтвердить» — письма с подсказкой LLM без подтверждения
# человеком (category_confirmed_at пуст). Счётчик бейджа у пункта меню
# «Почта» — ОДИН агрегат на страницу (COUNT через
# pending_confirmation_filter), без выборки писем.
# ---------------------------------------------------------------------------

# Периоды дашборда почты — 7 и 30 дней (Спека P5: селектор).
MAIL_DASHBOARD_PERIODS = (7, 30)
MAIL_DASHBOARD_DEFAULT_PERIOD = 7
# Планка «доля писем без ручной правки категории» — ориентир ≥ 70 %.
MAIL_MANUAL_SHARE_TARGET = 0.70
# Сколько просроченных писем показывает таблица дашборда.
MAIL_DASHBOARD_OVERDUE_LIMIT = 20
# Просроченная отработка — письма с due_date < сегодня ВНЕ статусов
# «в задании» / «зарегистрировано» / «архив» (Спека P5, формулировка
# задания). Спам исключён отдельно: он скрыт из работы и списков.
MAIL_OVERDUE_EXCLUDED_STATUSES = (
    IncomingEmail.Status.IN_TASK,
    IncomingEmail.Status.REGISTERED,
    IncomingEmail.Status.ARCHIVED,
    IncomingEmail.Status.SPAM,
)


def can_view_mail_dashboard(user: User) -> bool:
    """Дашборд почты — операционные роли контура (MAIL_OPERATOR_ROLES)."""
    if user.is_superuser:
        return True
    return _profile_role(user) in MAIL_OPERATOR_ROLES


def pending_confirmation_emails(company: Company, *, only_ids: bool = False):
    """Письма компании в очереди «Подтвердить» (Спека P5)."""
    from mail.domain.classify import pending_confirmation_filter

    queryset = IncomingEmail.objects.filter(company=company)
    if not only_ids:
        queryset = queryset.select_related('project', 'assigned_to')
    return pending_confirmation_filter(queryset)


def pending_confirmation_count(company: Company | None) -> int:
    """Счётчик бейджа меню «Почта»: один агрегат COUNT (Спека P5)."""
    if company is None:
        return 0
    return pending_confirmation_emails(company, only_ids=True).count()


def mail_period_bounds(days: int) -> tuple:
    """Границы периода дашборда: [сейчас − days, сейчас) в UTC-времени."""
    try:
        days = int(days)
    except (TypeError, ValueError):
        days = MAIL_DASHBOARD_DEFAULT_PERIOD
    if days <= 0:
        days = MAIL_DASHBOARD_DEFAULT_PERIOD
    until = timezone.now()
    return until - timedelta(days=days), until


def mail_incoming_volume(company: Company, since, until=None) -> int:
    """Объём входящей корреспонденции компании за период (без контроля)."""
    queryset = IncomingEmail.objects.filter(
        company=company,
        is_control_set=False,
        received_at__gte=since,
    )
    if until is not None:
        queryset = queryset.filter(received_at__lt=until)
    return queryset.count()


def overdue_open_emails(company: Company):
    """Просроченная отработка: due_date < сегодня вне «в работе»/архива."""
    today = timezone.localdate()
    return (
        IncomingEmail.objects
        .filter(
            company=company,
            is_control_set=False,
            due_date__isnull=False,
            due_date__lt=today,
        )
        .exclude(status__in=MAIL_OVERDUE_EXCLUDED_STATUSES)
        .select_related('project', 'assigned_to')
        .order_by('due_date', 'pk')
    )


def mail_dashboard_metrics(
    company: Company,
    days: int = MAIL_DASHBOARD_DEFAULT_PERIOD,
) -> dict:
    """Три метрики дашборда почты за период (Спека P5, В14).

    - объём входящей за период (7/30 дней);
    - доля писем без ручной правки категории (mail_category_manual_stats;
      планка ≥ 70 % — ориентир, не блокирующее правило);
    - просроченная отработка (due_date < сегодня вне
      in_task/registered/archived).

    Контрольный набор 200 писем исключён из всех трёх метрик.
    """
    try:
        days = int(days)
    except (TypeError, ValueError):
        days = MAIL_DASHBOARD_DEFAULT_PERIOD
    if days not in MAIL_DASHBOARD_PERIODS:
        days = MAIL_DASHBOARD_DEFAULT_PERIOD
    since, until = mail_period_bounds(days)
    stats = mail_category_manual_stats(company, since=since, until=until)
    share = stats['without_manual_share']
    overdue = overdue_open_emails(company)
    return {
        'days': days,
        'periods': MAIL_DASHBOARD_PERIODS,
        'since': since,
        'until': until,
        'volume': mail_incoming_volume(company, since, until),
        'manual_total': stats['total'],
        'manual_count': stats['manual'],
        'manual_without': stats['without_manual'],
        'manual_share': share,
        'manual_share_target': MAIL_MANUAL_SHARE_TARGET,
        'manual_share_met': (
            share is not None and share >= MAIL_MANUAL_SHARE_TARGET
        ),
        'overdue_count': overdue.count(),
        'overdue_emails': list(overdue[:MAIL_DASHBOARD_OVERDUE_LIMIT]),
    }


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
    """«Спам» — скрыть из общих списков (восстановимо; право оператора
    почты — ГИП/руководитель/админ, решение владельца 10.12.2026)."""
    if not can_mark_spam(user):
        raise PermissionDenied('Пометка «Спам» — право оператора почты: ГИП, руководитель, администратор')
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
        raise PermissionDenied('Восстановление из спама — право оператора почты: ГИП, руководитель, администратор')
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
# M-4-UI-3: массовые действия реестра и очереди
# ---------------------------------------------------------------------------


@dataclass
class BulkMailResult:
    """Итог массового действия: обработано + причины пропусков.

    ``requested`` — сколько уникальных id пришло в POST (для честного
    счётчика «не в вашей области»); ``skipped`` — причины → количество.
    ``message()`` формирует флеш «Обработано: N, пропущено: M (причина)».
    """

    action: str
    processed: int = 0
    requested: int = 0
    skipped: dict[str, int] = None  # type: ignore[assignment]

    def __post_init__(self):
        if self.skipped is None:
            self.skipped = {}

    @property
    def skipped_total(self) -> int:
        return sum(self.skipped.values())

    def skip(self, reason: str, count: int = 1) -> None:
        """Учитывает пропуск по причине (причина — короткая строка)."""
        if count <= 0:
            return
        self.skipped[reason] = self.skipped.get(reason, 0) + count

    def message(self) -> str:
        """Текст флеша: «Обработано: N, пропущено: M (причина; ...)»."""
        text = f'Обработано: {self.processed}'
        if self.skipped_total:
            reasons = '; '.join(
                f'{reason}: {count}'
                for reason, count in self.skipped.items()
                if count
            )
            text += f', пропущено: {self.skipped_total} ({reasons})'
        return text


def _normalize_bulk_ids(raw_ids) -> list[int]:
    """Уникальные положительные id из POST (порядок сохраняется).

    Нечисловые токены игнорируются: они не могут соответствовать письму
    и не должны превращаться в «чужое id» с отдельной причиной.
    """
    unique: list[int] = []
    seen: set[int] = set()
    for raw in raw_ids or ():
        try:
            pk = int(str(raw).strip())
        except (TypeError, ValueError):
            continue
        if pk <= 0 or pk in seen:
            continue
        seen.add(pk)
        unique.append(pk)
    return unique


def _bulk_visible_emails(user: User, email_ids) -> tuple[dict[int, IncomingEmail], int]:
    """Письма выборки, видимые пользователю; и число невидимых id.

    Построчная проверка — только ``visible_emails(user)``. Чужое и
    несуществующее письмо неотличимы: оба попадают в «не в вашей
    области», ни карточка, ни название не раскрываются.
    """
    normalized = _normalize_bulk_ids(email_ids)
    if len(normalized) > MAIL_BULK_MAX_IDS:
        raise ValueError(
            f'За одно действие можно обработать не более '
            f'{MAIL_BULK_MAX_IDS} писем — выборка из {len(normalized)} '
            'не выполнена.',
        )
    found = {
        email.pk: email
        for email in visible_emails(user).filter(pk__in=normalized)
    }
    return found, len(normalized) - len(found)


def bulk_mark_spam(user: User, email_ids) -> BulkMailResult:
    """Массово «Разметить спамом» (M-4-UI-3).

    Право — ``can_mark_spam`` (gip/manager/admin). Выборка
    проверяется построчно через ``visible_emails``; чужие id молча
    игнорируются. Одна транзакция и один UPDATE на все разрешённые
    письма: частичный успех недопустим. Идемпотентно — уже скрытые
    письма учитываются как пропуск «уже в спаме», состояние не ломается.
    """
    if not can_mark_spam(user):
        raise PermissionDenied(
            'Массовая пометка «Спам» — право оператора почты: ГИП, руководитель, администратор',
        )
    found, inaccessible = _bulk_visible_emails(user, email_ids)
    result = BulkMailResult(
        action='spam', requested=len(found) + inaccessible,
    )
    result.skip('не в вашей области', inaccessible)
    target = [
        pk for pk, email in found.items()
        if email.status != IncomingEmail.Status.SPAM
    ]
    result.skip('уже в спаме', len(found) - len(target))
    if target:
        with transaction.atomic():
            IncomingEmail.objects.filter(pk__in=target).update(
                status=IncomingEmail.Status.SPAM,
                updated_at=timezone.now(),
            )
    result.processed = len(target)
    return result


def bulk_archive(user: User, email_ids) -> BulkMailResult:
    """Массово «В архив» (M-4-UI-3).

    Право — как у одинарного архивирования (``can_assign_email``:
    ГИП/РО, суперюзер). Выборка — построчно ``visible_emails``.
    Одна транзакция/один UPDATE для всех разрешённых писем. Спам
    пропускается (работа скрыта, восстановление — отдельное действие);
    уже архивные — «уже в архиве» (идемпотентность). В отличие от
    одинарного ``change_status`` массовое действие переводит в архив
    письмо из любого рабочего статуса (new/classified/in_task/
    registered): цель действия — убрать выборку из работы одним
    движением, а не провести документооборот по матрице переходов
    (отражено в отчёте).
    """
    if not can_assign_email(user):
        raise PermissionDenied('Архивирование писем — право ГИПа и РО')
    found, inaccessible = _bulk_visible_emails(user, email_ids)
    result = BulkMailResult(
        action='archive', requested=len(found) + inaccessible,
    )
    result.skip('не в вашей области', inaccessible)
    target: list[int] = []
    for pk, email in found.items():
        if email.status == IncomingEmail.Status.ARCHIVED:
            result.skip('уже в архиве')
        elif email.status == IncomingEmail.Status.SPAM:
            result.skip('письмо в спаме')
        else:
            target.append(pk)
    if target:
        with transaction.atomic():
            IncomingEmail.objects.filter(pk__in=target).update(
                status=IncomingEmail.Status.ARCHIVED,
                updated_at=timezone.now(),
            )
    result.processed = len(target)
    return result


def bulk_confirm_binding(user: User, email_ids) -> BulkMailResult:
    """Массово «Подтвердить привязку» (очередь, M-4-UI-3).

    Применяется только к письмам, у которых есть категория
    (подтверждённая или подсказка LLM) и объект (подтверждённый
    ``project`` или подсказка ``suggested_object``). Письма без объекта
    пропускаются со счётчиком «без объекта», без категории — «без
    категории»; уже подтверждённые — «уже подтверждено» (идемпотентный
    повтор). Для каждого разрешённого письма вызывается штатный
    ``confirm_email_binding`` (единичный сценарий не меняется: категория
    человека, задание для TASK_REQUEST, В12). Вся пачка — одна
    транзакция: непредвиденная ошибка на любом разрешённом письме
    откатывает всё, что уже подтверждено в этом действии; некорректные
    данные строки (ValueError) учитываются пропуском «ошибка данных».
    """
    found, inaccessible = _bulk_visible_emails(user, email_ids)
    result = BulkMailResult(
        action='confirm', requested=len(found) + inaccessible,
    )
    result.skip('не в вашей области', inaccessible)

    with transaction.atomic():
        for pk, email in found.items():
            if email.status in (
                IncomingEmail.Status.ARCHIVED,
                IncomingEmail.Status.SPAM,
            ):
                # В очереди таких писем нет (закрытая работа); защита от
                # прямого POST по id из реестра.
                result.skip('закрыто')
                continue
            if email.binding_confirmed_at is not None:
                result.skip('уже подтверждено')
                continue
            if not can_confirm_binding(user, email):
                result.skip('нет прав')
                continue
            category = (email.category or email.suggested_category or '').strip()
            if not category:
                result.skip('без категории')
                continue
            object_id = email.project_id or email.suggested_object_id
            if object_id is None:
                result.skip('без объекта')
                continue
            try:
                confirm_email_binding(
                    user,
                    pk,
                    category=category,
                    object_id=object_id,
                )
            except ValueError:
                # Некорректные данные строки (например, категория
                # отключена в справочнике) — пропуск, остальные
                # разрешённые письма продолжают обрабатываться.
                result.skip('ошибка данных')
                continue
            result.processed += 1
    return result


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

    Права отправки — как у привязки (ГИП/РО). Дефолтный транспорт —
    боевой ImapSmtpAdapter (P-2, SMTP с TLS; 465 SSL / 587 STARTTLS);
    тесты подставляют NullTransport явно (правило 7). Правило 9 Спеки
    соблюдается в P-3: отправка — явное действие человека, LLM только
    черновики.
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
    transport = transport or default_transport()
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


# ---------------------------------------------------------------------------
# P-3 (Спека P3): конвертации «Создать задание / Зарегистрировать документ /
# Перенаправить» вместо заглушек 501; ответы «Re:» из задания; статусы
# in_task/registered. Право — MAIL_OPERATOR_ROLES (действия оператора почты;
# ГИП/руководитель/админ). Исходные статусы
# конвертаций — CONVERSION_SOURCE_STATUSES: archived/spam — терминальные,
# конвертациям недоступны (правило 2 Спеки, схема §10.3 ARCHITECTURE.md).
# Один к одному «письмо → несколько заданий» разрешено (EmailTaskLink —
# many-to-many); каждое задание наследует проект письма, если задан.
# ---------------------------------------------------------------------------

CONVERSION_SOURCE_STATUSES = frozenset({
    IncomingEmail.Status.NEW,
    IncomingEmail.Status.CLASSIFIED,
    IncomingEmail.Status.IN_TASK,
    IncomingEmail.Status.REGISTERED,
})


def can_convert_email(user: User) -> bool:
    """Конвертации письма и черновики ответов — MAIL_OPERATOR_ROLES.

    Спека P3 описывает действия оператора почты; отправка письма — по-прежнему
    can_assign_email (ГИП/РО), черновик может готовить оператор почты.
    """
    if user.is_superuser:
        return True
    return _profile_role(user) in MAIL_OPERATOR_ROLES


def _mark_converted(email: IncomingEmail, new_status: str) -> None:
    """Перевод письма в in_task/registered конвертацией P-3.

    Из архива и спама конвертации не выполняются (терминальные статусы).
    """
    if email.status not in CONVERSION_SOURCE_STATUSES:
        raise ValueError(
            f'Из статуса «{email.get_status_display()}» конвертация не выполняется',
        )
    email.status = new_status
    email.save(update_fields=['status', 'updated_at'])


def create_task_from_email(
    user: User,
    email_id: int,
    *,
    project_id: int,
    source_section_id: int,
    target_section_id: int,
    title: str,
    description: str,
    assignee_id: int | None = None,
    due_date=None,
    priority: str = 'normal',
    copy_attachments: bool = False,
):
    """«Создать задание» из письма (Спека P3 п. 1).

    Задание создаётся в статусе DRAFT ядра DesignTask; письмо → источник
    (EmailTaskLink), статус письма → in_task. Форма предзаполняется
    темой/текстом письма (UI); ГИП выбирает исполнителя и срок.

    Вложения (В8, аудит п. 3): ссылка на письмо (EmailTaskLink)
    создаётся ВСЕГДА; файлы письма физически не копируются, пока в
    форме не отмечен чекбокс «Копировать вложения в задание»
    (``copy_attachments=True``). При копировании файлы EmailAttachment
    читаются и сохраняются как вложения задания (DesignTaskAttachment,
    kind=input); исходные файлы письма не изменяются.

    Автор задания — инициатор конвертации (В9): отправитель письма
    остаётся в карточке письма, авторство действия фиксируется в ядре.

    Почему не storage.create_task: там проверяется write-доступ
    инициатора к разделу-источнику (developer/gip), а конвертацию
    выполняет оператор почты — секционных прав у него по модели прав ядра
    нет (Спека P3 назначает действие оператору почты). Право проверяется здесь
    (can_convert_email) + мультитенантность; отклонение зафиксировано
    в отчёте P-3.
    """
    if not can_convert_email(user):
        raise PermissionDenied('Конвертация письма в задание — право оператора почты: ГИП, руководитель, администратор')
    email = _get_company_email(user, email_id)
    title = (title or '').strip()
    description = (description or '').strip()
    if not title:
        raise ValueError('Название задания обязательно')
    if not description:
        raise ValueError('Описание задания обязательно (предзаполняется текстом письма)')
    if len(title) > 255:
        raise ValueError('Название не должно превышать 255 символов')
    if priority not in DesignTask.Priority.values:
        raise ValueError(f'Неизвестный приоритет: {priority}')
    project = (
        Project.objects
        .filter(pk=project_id, company=email.company, is_deleted=False)
        .first()
    )
    if project is None:
        raise ValueError('Проект не найден в компании письма')
    source_section = Section.objects.filter(pk=source_section_id, project=project).first()
    target_section = Section.objects.filter(pk=target_section_id, project=project).first()
    if source_section is None or target_section is None:
        raise ValueError('Разделы задания должны принадлежать проекту письма')
    assignee = None
    if assignee_id:
        profile = (
            UserProfile.objects
            .filter(user_id=assignee_id, company=email.company)
            .exclude(role__in=('customer', 'contractor'))
            .first()
        )
        if profile is None:
            raise ValueError('Исполнитель не найден в компании письма')
        assignee = profile.user

    with transaction.atomic():
        task = DesignTask.objects.create(
            project=project,
            source_section=source_section,
            target_section=target_section,
            author=user,
            assignee=assignee,
            title=title,
            description=description,
            due_date=due_date,
            status=DesignTask.Status.DRAFT,
            priority=priority,
        )
        EmailTaskLink.objects.get_or_create(
            incoming_email=email,
            task=task,
            defaults={'created_by': user},
        )
        if copy_attachments:
            # В8: копия файлов письма — ТОЛЬКО по явному флагу; файлы
            # письма читаются, не перемещаются и не изменяются.
            from storage.domain.services import add_task_attachment

            for attachment in email.attachments.order_by('pk'):
                add_task_attachment(
                    user=user,
                    task=task,
                    kind='input',
                    file=ContentFile(
                        attachment.file.read(),
                        name=attachment.filename,
                    ),
                )
        _mark_converted(email, IncomingEmail.Status.IN_TASK)
    logger.info(
        'create_task_from_email: user=%s email=%s task=%s (%s)',
        user.pk, email.registered_no, task.pk, project.code,
    )
    return task, email


def register_email_document(
    user: User,
    email_id: int,
    *,
    section_id: int,
    name: str = '',
    code: str = '',
    folder_id: int | None = None,
):
    """«Зарегистрировать документ» из письма (Спека P3 п. 2).

    Вложения письма уходят в регистрацию входящего документа ядра через
    upload_document (единственная точка создания версий; существующий
    контур), создаётся EmailDocumentLink, статус письма → registered.
    Документ один: первое вложение задаёт шифр (пустой → ГОСТ-генерация),
    остальные — версии того же документа.

    skip_section_write_check/skip_zone_check: у оператора почты нет
    секционных/зонных прав ядра (действие назначено оператору почты Спекой P3);
    компенсирующие проверки — can_convert_email, мультитенантность письма
    и раздела, валидация файлов upload_document. Отклонение — в отчёте P-3.
    """
    if not can_convert_email(user):
        raise PermissionDenied('Регистрация документа из письма — право оператора почты: ГИП, руководитель, администратор')
    email = _get_company_email(user, email_id)
    attachments = list(email.attachments.order_by('pk'))
    if not attachments:
        raise ValueError('У письма нет вложений — регистрировать нечего')
    section = (
        Section.objects
        .select_related('project')
        .filter(
            pk=section_id,
            project__company=email.company,
            project__is_deleted=False,
        )
        .first()
    )
    if section is None:
        raise ValueError('Раздел не найден в компании письма')
    folder = None
    if folder_id:
        folder = Folder.objects.filter(pk=folder_id, project=section.project).first()
        if folder is None:
            raise ValueError('Папка не найдена в проекте раздела')
    reason_text = (
        f'Регистрация входящего письма {email.registered_no} (К10, P-3)'
    )
    from storage.domain.services import upload_document

    document = None
    with transaction.atomic():
        for attachment in attachments:
            version = upload_document(
                user=user,
                project=section.project,
                section=section,
                # Документ один: после первого вложения — его шифр.
                code=document.code if document is not None else (code or ''),
                name=(name or email.subject or attachment.filename or '').strip()[:255],
                doc_type='',
                file=attachment.file,
                comment=f'Вложение письма {email.registered_no}',
                folder=folder,
                skip_section_write_check=True,
                skip_zone_check=True,
                reason_type='other',
                reason_text=reason_text,
            )
            document = version.document
        EmailDocumentLink.objects.get_or_create(
            incoming_email=email,
            document=document,
        )
        _mark_converted(email, IncomingEmail.Status.REGISTERED)
    logger.info(
        'register_email_document: user=%s email=%s document=%s versions=%d',
        user.pk, email.registered_no, document.pk, len(attachments),
    )
    return document, email


def forward_email(user: User, email_id: int, *, recipient: str, comment: str = '') -> OutgoingEmail:
    """«Перенаправить» письмо (Спека P3): черновик OutgoingEmail с цитатой
    письма и вводимым получателем; related_object — само письмо
    (прослеживаемость). Отправка — отдельное явное действие
    (send_outgoing_email, право ГИП/РО), статус письма не меняется.
    """
    if not can_convert_email(user):
        raise PermissionDenied('Перенаправление письма — право оператора почты: ГИП, руководитель, администратор')
    email = _get_company_email(user, email_id)
    to_addresses = _validate_addresses([recipient], 'Кому')
    if not to_addresses:
        raise ValueError('Укажите адрес получателя')
    quoted = (
        f'Перенаправление письма {email.registered_no}.\n'
        f'От: {email.sender_name} <{email.sender_email}>\n'
        f'Получено: {timezone.localtime(email.received_at).strftime("%d.%m.%Y %H:%M")}\n'
        f'Тема: {email.subject or "(без темы)"}\n\n'
        f'{email.body_text}\n'
    )
    if (comment or '').strip():
        quoted += f'\nКомментарий: {comment.strip()}\n'
    draft = create_outgoing_email(
        user,
        subject=f'Fwd: {email.subject or "(без темы)"}'[:500],
        to_addresses=to_addresses,
        body_text=quoted,
        related_object=email,
    )
    logger.info(
        'forward_email: user=%s email=%s draft=%s',
        user.pk, email.registered_no, draft.pk,
    )
    return draft


def reply_to_task(user: User, task_id: int, body_text: str = '') -> OutgoingEmail:
    """«Ответить письмом» из задания (Спека P3 п. 3): черновик OutgoingEmail
    с подстановкой адреса отправителя письма-источника и темы «Re: …»;
    related_object — задание. Отправка — send_outgoing_email (ГИП/РО).
    """
    if not can_convert_email(user):
        raise PermissionDenied('Ответ письмом — право оператора почты: ГИП, руководитель, администратор')
    link = (
        EmailTaskLink.objects
        .select_related('incoming_email', 'task')
        .filter(task_id=task_id)
        .order_by('pk')
        .first()
    )
    if link is None:
        raise ValueError('У задания нет источника-письма (EmailTaskLink)')
    email = link.incoming_email
    task = link.task
    company = get_mail_company(user)
    if not user.is_superuser and (company is None or email.company_id != company.pk):
        raise ValueError('Задание не найдено')
    if not email.sender_email:
        raise ValueError('У письма-источника нет адреса отправителя — ответить нельзя')
    subject_value = email.subject or ''
    subject = (
        subject_value
        if subject_value.lower().startswith('re:')
        else f'Re: {subject_value or "(без темы)"}'
    )[:500]
    body = (body_text or '').strip() or (
        f'Ответ по заданию «{task.title}» (#{task.pk}) '
        f'по письму {email.registered_no}.'
    )
    draft = create_outgoing_email(
        user,
        subject=subject,
        to_addresses=[email.sender_email],
        body_text=body,
        related_object=task,
    )
    logger.info(
        'reply_to_task: user=%s task=%s draft=%s',
        user.pk, task.pk, draft.pk,
    )
    return draft


# ---------------------------------------------------------------------------
# P-6a: рабочий почтовый поток сотрудников — ящики, ручной завоз .eml,
# гибридная привязка к объекту, задания по письму, досье объекта.
#
# Продукт этапа: письма сотрудников (переписка ГИПа/сотрудников с
# заказчиком, субподрядчиками, внутри компании) завозятся в систему
# вручную, классифицируются существующим провайдером (промпт
# mail_classify_v4, В12: только подсказка), владелец ящика подтверждает
# привязку к объекту; из подтверждённых TASK_REQUEST рождаются задания с
# ответственным и сроком, по объекту живёт досье. IMAP-поллера и
# SMTP-отправки здесь НЕТ (P-6б/в). Объект — существующая карточка
# storage.Project (код, название, компания); отдельная сущность не
# вводится.
# ---------------------------------------------------------------------------

# Лимит файла .eml при ручном завозе (как у вложения P-2): больше — отказ
# с понятным сообщением (в БД такой файл не пишется).
MAIL_IMPORT_MAX_BYTES = 25 * 1024 * 1024

# Писатель задачи по умолчанию — адресат письма, если он сотрудник
# системы (В-правило P-6a: «по умолчанию — адресат письма»).
MAIL_TASK_MANAGE_ROLES = MAIL_OPERATOR_ROLES


@dataclass
class EmlImportResult:
    """Результат ручного завоза письма (вьюха/команда/тесты)."""

    email: IncomingEmail
    created: bool
    outcome: object | None = None
    duplicate: bool = False
    # P-7а-fix (аудит М-3): дубль принадлежит чужому ящику/legacy — вьюха
    # и команда не показывают его registered_no.
    duplicate_foreign: bool = False


def _duplicate_import_result(user: User, existing: IncomingEmail) -> EmlImportResult:
    """Результат дедупа: своё письмо можно показать, чужое — нейтрально."""
    own = bool(
        existing.mailbox_id
        and existing.mailbox.user_id == user.pk
    )
    return EmlImportResult(
        email=existing,
        created=False,
        duplicate=True,
        duplicate_foreign=not own,
    )


@dataclass
class BindingConfirmationResult:
    """Результат подтверждения привязки: письмо и задание (если создано)."""

    email: IncomingEmail
    task: MailTask | None = None


def owner_mailboxes(user: User):
    """Активные рабочие ящики пользователя (P-6a)."""
    return Mailbox.objects.filter(
        user=user, status=Mailbox.Status.ACTIVE,
    ).select_related('company')


def owner_mailbox(user: User, mailbox_id: int | None = None) -> Mailbox | None:
    """Ящик владельца для завоза/очереди; None — ящиков ещё нет.

    На чтении (страницы) ящик НЕ создаётся: побочных записей в GET нет.
    Создание — только явным действием завоза (ensure_mailbox) или
    администратором.
    """
    queryset = owner_mailboxes(user)
    if mailbox_id is not None:
        return queryset.filter(pk=mailbox_id).first()
    return queryset.order_by('pk').first()


def ensure_mailbox(
    user: User,
    *,
    email_address: str = '',
    display_name: str = '',
) -> Mailbox:
    """Возвращает рабочий ящик владельца, создавая его при первом завозе.

    Адрес — явный аргумент, иначе e-mail пользователя. Ящик чужого
    сотрудника с тем же адресом не присваивается (ValueError): источник
    письма должен быть настоящим владельцем. Креденшелы не создаются и
    не запрашиваются (P-6б).
    """
    if not can_view_mail_registry(user):
        raise PermissionDenied('Рабочий ящик — только для штатных сотрудников компании')
    company = get_mail_company(user)
    if company is None:
        raise ValueError('У пользователя не задана компания — ящик создать нельзя')
    address = (email_address or user.email or '').strip().lower()
    if not address or '@' not in address:
        raise ValueError(
            'Укажите адрес рабочего ящика: у пользователя не заполнен e-mail',
        )
    mailbox = Mailbox.objects.select_related('company').filter(
        company=company, email=address,
    ).first()
    if mailbox is None:
        mailbox = Mailbox.objects.create(
            company=company,
            user=user,
            email=address,
            display_name=(display_name or user.get_full_name() or user.username)[:255],
        )
    elif mailbox.user_id != user.pk:
        raise ValueError(
            f'Ящик {address} уже закреплён за другим сотрудником компании',
        )
    if mailbox.status != Mailbox.Status.ACTIVE:
        raise ValueError(
            f'Ящик {address} отключён — завоз писем в него невозможен',
        )
    return mailbox


def _normalize_match_text(text: str) -> str:
    """Нормализация текста для эвристики объекта (регистр/кавычки/пробелы)."""
    text = (text or '').lower().replace('ё', 'е')
    text = re.sub(r'[«»"\u201c\u201d\u2018\u2019]', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()


def _project_labels(project: Project) -> list[str]:
    """Метки объекта для поиска в письме: код, название, часть в кавычках.

    «ЖК «Северный»» даёт метки «жк северный» и «северный» — письмо
    «поручение по объекту «Северный»» находит объект, даже если полное
    название в письме не написано (требование P-6a: код/название объекта
    из БД в теме или теле).
    """
    labels = {project.code or '', project.name or ''}
    for quoted in re.findall(r'[«"]([^»"]+)[»"]', project.name or ''):
        labels.add(quoted)
    return [label for label in labels if (label or '').strip()]


def guess_object(company: Company, *texts: str) -> Project | None:
    """Подсказка объекта: код/название объекта из БД в тексте письма.

    Регистронезависимо, с нормализацией кавычек и пробелов; из совпадений
    выбирается самая длинная метка (менее случайное совпадение короче не
    перебивает). Слишком короткие метки (< 3 знаков) не участвуют, чтобы
    код вида «СП» не срабатывал на любом тексте.
    """
    haystack = _normalize_match_text(' '.join(text for text in texts if text))
    if not haystack:
        return None
    best: Project | None = None
    best_length = 0
    projects = Project.objects.filter(
        company=company, is_deleted=False,
    ).order_by('pk')
    for project in projects:
        for label in _project_labels(project):
            normalized = _normalize_match_text(label)
            if len(normalized) < 3:
                continue
            if normalized in haystack and len(normalized) > best_length:
                best, best_length = project, len(normalized)
    return best


_RU_MONTHS = {
    'января': 1, 'январь': 1,
    'февраля': 2, 'февраль': 2,
    'марта': 3, 'март': 3,
    'апреля': 4, 'апрель': 4,
    'мая': 5, 'май': 5,
    'июня': 6, 'июнь': 6,
    'июля': 7, 'июль': 7,
    'августа': 8, 'август': 8,
    'сентября': 9, 'сентябрь': 9,
    'октября': 10, 'октябрь': 10,
    'ноября': 11, 'ноябрь': 11,
    'декабря': 12, 'декабрь': 12,
}

# «срок до 20.12.2026», «к 20.12.2026», «не позднее 20.12.2026»,
# «срок — 20.12.2026»: ключевое слово срока перед датой.
_DUE_KEYWORD_DATE_RE = re.compile(
    r'(?:(?<![а-яё])до(?![а-яё])|(?<![а-яё])к(?![а-яё])'
    r'|не\s+позднее|не\s+позже|срок[а-яё]*)'
    r'\s*[:\-–—]?\s*(\d{1,2})[./](\d{1,2})[./](\d{2,4})',
    re.IGNORECASE,
)
# «срок до 20 декабря 2026» / «к 20 декабря 2026» — текстовая форма
# месяца допустима только при ключевом слове срока (P-7а-fix, М-2).
_DUE_KEYWORD_TEXT_RE = re.compile(
    r'(?:(?<![а-яё])до(?![а-яё])|(?<![а-яё])к(?![а-яё])'
    r'|не\s+позднее|не\s+позже|срок[а-яё]*)'
    r'\s*[:\-–—]?\s*(\d{1,2})\s+([а-яё]+)\s+(\d{4})(?!\d)',
    re.IGNORECASE,
)


def _build_due_date(day, month, year) -> date | None:
    """Собирает дату из компонентов; невалидная дата — None (не падаем)."""
    try:
        day, month, year = int(day), int(month), int(year)
    except (TypeError, ValueError):
        return None
    if year < 100:
        year += 2000
    if not 2000 <= year <= 2100:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_due_date(*texts: str) -> date | None:
    """Эвристический разбор срока из темы/тела письма (P-6a).

    Формы с ключевым словом срока: «срок до DD.MM.YYYY», «до/к/не
    позднее/не позже DD.MM.YYYY», «срок — DD.MM.YYYY», «DD.MM.YY»,
    «20 декабря 2026». P-7а-fix (аудит М-2): «первая любая дата» больше
    не используется — дата без контекста срока (дата письма, подпись,
    реквизиты) не превращается в срок. Невалидные даты пропускаются;
    нет срока — None (владелец впишет вручную).
    """
    haystack = ' '.join(text for text in texts if text)
    if not haystack:
        return None
    for match in _DUE_KEYWORD_DATE_RE.finditer(haystack):
        parsed = _build_due_date(*match.groups())
        if parsed is not None:
            return parsed
    for match in _DUE_KEYWORD_TEXT_RE.finditer(haystack):
        day, month_name, year = match.groups()
        month = _RU_MONTHS.get((month_name or '').lower())
        if month is None:
            continue
        parsed = _build_due_date(day, month, year)
        if parsed is not None:
            return parsed
    return None


def default_assignee_for_email(email: IncomingEmail) -> User | None:
    """Ответственный по умолчанию — адресат письма из сотрудников системы.

    Смотрим адресатов To (нижний регистр, P-6a парсер .eml) и ищем
    пользователя компании с таким e-mail; внешние роли
    (customer/contractor) не назначаются — они не штатные.
    """
    addresses = [address.lower() for address in (email.to_addresses or []) if address]
    if not addresses:
        return None
    for address in addresses:
        profile = (
            UserProfile.objects
            .select_related('user')
            .filter(company=email.company, user__email__iexact=address)
            .exclude(role__in=('customer', 'contractor'))
            .first()
        )
        if profile is not None:
            return profile.user
    return None


def _find_email_by_message_id(company: Company, message_id: str):
    """Письмо компании с тем же Message-ID (любой источник) или None.

    Дедуп общий: ручной завоз, поллер Mailbox и legacy-сборщик P-2
    (``email_account``) не создают второе письмо с тем же Message-ID в
    компании. Уникальный индекс БД — частичный (company, message_id)
    WHERE mailbox IS NOT NULL (P-7а-fix): для писем без ящика гарантию
    даёт только этот предварительный поиск.
    """
    return (
        IncomingEmail.objects
        .select_related('mailbox')
        .filter(company=company, message_id=message_id)
        .order_by('pk')
        .first()
    )


def _create_mailbox_email(
    company: Company,
    mailbox: Mailbox,
    parsed,
    *,
    object_hint: Project | None = None,
):
    """Создаёт письмо рабочего ящика с дедупом по Message-ID (P-7а/б).

    Общий путь ручного завоза ``.eml`` и IMAP-поллера: одна семантика
    «рабочая переписка» — ``mailbox`` = ящик, ``email_account`` = NULL.
    Возвращает ``(email, created)``; при дубле (в т.ч. гонке по
    уникальному индексу) — существующее письмо и ``created=False``.
    """
    existing = _find_email_by_message_id(company, parsed.message_id)
    if existing is not None:
        return existing, False
    try:
        with transaction.atomic():
            email = IncomingEmail(
                company=company,
                # Серверного EmailAccount у рабочего ящика нет: источник —
                # Mailbox (ручной завоз и поллер — одна семантика).
                email_account=None,
                mailbox=mailbox,
                message_id=parsed.message_id,
                subject=parsed.subject,
                sender_name=parsed.sender_name,
                sender_email=parsed.sender_email,
                to_addresses=list(parsed.to_addresses),
                received_at=parsed.received_at,
                registered_no=_next_incoming_no(company),
                status=IncomingEmail.Status.NEW,
                body_text=parsed.body_text,
                body_html=parsed.body_html,
                suggested_object=object_hint or guess_object(
                    company, parsed.subject, parsed.body_text,
                ),
            )
            email.raw_file.save(
                f'{_sanitize_message_id(parsed.message_id)}.eml',
                ContentFile(parsed.raw_bytes),
                save=False,
            )
            email.save()
            return email, True
    except IntegrityError:
        # Гонка параллельного завоза/сбора того же Message-ID: частичный
        # уникальный индекс (company, message_id) WHERE mailbox IS NOT NULL
        # уже отсекает дубль; возвращаем найденное письмо.
        existing = _find_email_by_message_id(company, parsed.message_id)
        if existing is not None:
            return existing, False
        raise ValueError(
            'Письмо с таким Message-ID уже зарегистрировано — '
            'повторный завоз невозможен',
        ) from None


def import_eml(
    data: bytes,
    *,
    user: User,
    mailbox: Mailbox | None = None,
    provider=None,
    classify: bool = True,
    object_hint: Project | None = None,
) -> EmlImportResult:
    """Ручной завоз письма .eml: парсинг, дедуп, классификация (P-6a).

    - файл разбирается stdlib-парсером (``mail.domain.eml``); битый файл
      поднимает ``EmlParseError`` (подкласс ValueError) — вьюха показывает
      сообщение, 500 не возникает;
    - дедуп: письмо с тем же Message-ID в компании не создаётся повторно
      (возвращается существующее, ``duplicate=True``);
    - источник письма — ящик владельца, который его завозит
      (``ensure_mailbox`` при первом завозе);
    - подсказка объекта — эвристика по коду/названию объекта из БД;
    - классификация — СИНХРОННО существующим провайдером
      (``get_mail_classify_provider``) через ``classify_email``: пишется
      только ``suggested_category`` (порог 0.6, В12), категория и статус
      письма не меняются; при сбое модели письмо остаётся без подсказки,
      связь с журналом LLMCallLog сохраняется (P-5h).
    """
    from mail.domain.classify import classify_email

    if not can_view_mail_registry(user):
        raise PermissionDenied('Завоз писем — только для штатных сотрудников компании')
    raw = bytes(data or b'')
    if len(raw) > MAIL_IMPORT_MAX_BYTES:
        raise ValueError(
            'Файл больше '
            f'{MAIL_IMPORT_MAX_BYTES // (1024 * 1024)} МБ — завоз невозможен',
        )
    parsed = parse_eml(raw)
    company = get_mail_company(user)
    if company is None:
        raise ValueError('У пользователя не задана компания — завоз невозможен')
    if mailbox is not None:
        if mailbox.company_id != company.pk:
            raise ValueError('Ящик не принадлежит компании пользователя')
        if mailbox.user_id != user.pk and not user.is_superuser:
            raise ValueError('Ящик принадлежит другому сотруднику компании')

    existing = _find_email_by_message_id(company, parsed.message_id)
    if existing is not None:
        logger.info(
            'import_eml: дубль по Message-ID %s — письмо %s уже в реестре',
            parsed.message_id, existing.pk,
        )
        return _duplicate_import_result(user, existing)

    # Ящик создаётся только когда завоз действительно новый: дубль не
    # оставляет побочных записей (владелец без ящика не получает его за
    # повторно загруженное письмо).
    mailbox = mailbox or owner_mailbox(user) or ensure_mailbox(user)
    if mailbox.company_id != company.pk:
        raise ValueError('Ящик не принадлежит компании пользователя')

    email, created = _create_mailbox_email(
        company, mailbox, parsed, object_hint=object_hint,
    )
    if not created:
        logger.info(
            'import_eml: гонка по Message-ID %s — возвращено письмо %s',
            parsed.message_id, email.pk,
        )
        return _duplicate_import_result(user, email)

    outcome = None
    if classify:
        outcome = classify_email(email.pk, provider=provider, user=user)
    logger.info(
        'import_eml: user=%s mailbox=%s email=%s message_id=%s hint=%s',
        user.pk, mailbox.pk, email.pk, parsed.message_id,
        getattr(outcome, 'category', None),
    )
    return EmlImportResult(email=email, created=True, outcome=outcome)


# ---------------------------------------------------------------------------
# P-7б: IMAP-поллер рабочих ящиков Mailbox
# (шифрование секрета — тот же механизм P-2, дедуп — общий с ручным
# завозом, отказоустойчивость — счётчик ошибок и отключение ящика)
# ---------------------------------------------------------------------------


def _mailbox_failure_threshold() -> int:
    """Порог подряд неудачных циклов до отключения ящика (settings, P-7б).

    ``MAIL_MAILBOX_FAILURE_THRESHOLD`` (по умолчанию 3 — как порог алерта
    останова P-2). После порога ящик переводится в ``disabled`` с
    сообщением в ``last_error``; владелец включает его вручную после
    устранения причины.
    """
    from django.conf import settings as django_settings

    try:
        return max(
            int(getattr(django_settings, 'MAIL_MAILBOX_FAILURE_THRESHOLD', 3) or 3),
            1,
        )
    except (TypeError, ValueError):
        return 3


def _daily_classification_limit() -> int:
    """Суточный лимит LLM-классификаций на организацию (settings, P-7б).

    ``MAIL_CLASSIFY_DAILY_LIMIT`` (проект-level; 0 — без лимита).
    Поллер собирает письма всегда, но сверх лимита не вызывает модель:
    письмо остаётся без подсказки и ждёт владельца в очереди
    подтверждения (категорию выбирает человек).
    """
    from django.conf import settings as django_settings

    try:
        return max(
            int(getattr(django_settings, 'MAIL_CLASSIFY_DAILY_LIMIT', 0) or 0),
            0,
        )
    except (TypeError, ValueError):
        logger.error(
            'MAIL_CLASSIFY_DAILY_LIMIT=%r не является числом — лимит отключён',
            getattr(django_settings, 'MAIL_CLASSIFY_DAILY_LIMIT', None),
        )
        return 0


def _daily_classification_count(company_id: int) -> int:
    """Письма компании, у которых текущий ``llm_run`` — mail_classify за сутки.

    Общий счётчик для ``mail_daily_classification_count`` и
    ``classification_remaining`` (P-2-fix: один запрос вместо дублирования).
    """
    from ai_checks.domain.models import LLMCallLog

    return IncomingEmail.objects.filter(
        company_id=company_id,
        llm_run__isnull=False,
        llm_run__purpose=LLMCallLog.Purpose.MAIL_CLASSIFY,
        llm_run__created_at__date=timezone.localdate(),
    ).count()


def mail_daily_classification_count(company) -> int:
    """Сколько писем компании уже получило LLM-классификацию за сутки.

    ``company`` — объект ``Company`` или его pk (второй вариант —
    ``classification_remaining``). Счётчик — записи журнала LLMCallLog
    (purpose ``mail_classify``), связанные с письмами компании, за
    текущие календарные сутки зоны проекта. Считаются и успешные, и
    ошибочные вызовы (письмо связано с журналом и при ошибке — P-5h);
    несостоявшийся вызов без провайдера в журнал не пишется и лимит не
    расходует.
    """
    company_id = company.pk if isinstance(company, Company) else int(company)
    return _daily_classification_count(company_id)


def classification_remaining(company_id: int) -> int | None:
    """Остаток суточного лимита классификаций компании (P-7б-fix).

    None — лимит не задан (0/пусто). Счётчик приблизительный (P-7б-fix,
    п. 6): считаются письма, у которых текущий ``llm_run`` создан сегодня;
    повторная классификация отвязывает прежний лог, retry-логи не связаны
    с письмом, параллельные тики могут кратковременно превысить лимит.
    Для защиты локальной модели этого достаточно; очередь P-5 использует
    остаток, чтобы не обходить лимит.
    """
    limit = _daily_classification_limit()
    if not limit:
        return None
    return max(limit - mail_daily_classification_count(company_id), 0)


def mailbox_is_configured(mailbox: Mailbox) -> bool:
    """Заполнены ли реквизиты IMAP: хост, логин и секрет (P-7б)."""
    return bool(mailbox.host and mailbox.login and mailbox.secret)


def _mailbox_poll_due(mailbox: Mailbox) -> bool:
    """Пора ли опрашивать ящик: прошло ≥ poll_interval с последнего сбора."""
    if mailbox.last_fetch_at is None:
        return True
    elapsed = (timezone.now() - mailbox.last_fetch_at).total_seconds()
    return elapsed >= max(int(mailbox.poll_interval or 0), 0)


def _poll_report(mailbox: Mailbox, **extra) -> dict:
    """Отчёт цикла поллера по одному ящику (без секретов)."""
    report = {
        'mailbox': mailbox.email,
        'mailbox_id': mailbox.pk,
        'fetched': 0,
        'created': 0,
        'duplicates': 0,
        'parse_errors': 0,
        'queued': 0,
        'limit_reached': False,
    }
    report.update(extra)
    return report


def _register_poll_success(
    mailbox: Mailbox,
    transport,
    *,
    fetched: int,
    created: int,
    duplicates: int,
    parse_errors: int,
    queued: int,
    limit_reached: bool = False,
    limit: int = 0,
    accepted_today: int = 0,
    advance_watermark: bool = True,
    touch_fetch_at: bool = True,
    keep_state: bool = False,
) -> dict:
    """Успешный цикл: статус последнего сбора, watermark, сброс ошибок.

    P-7б-fix: при остановке по суточному лимиту В11 watermark и
    ``last_fetch_at`` НЕ двигаются (``advance_watermark=False``,
    ``touch_fetch_at=False``) — продолжение на следующем цикле; ящик
    остаётся активным, счётчик ошибок сбрасывается.

    P-2-fix-2 (F-4): ``keep_state=True`` — пред-проверка В11 до
    ``fetch_new``: сетевой попытки не было, поэтому состояние инцидента
    (``failure_count``/``last_error``) сохраняется, как в P-2
    (``keep_error``). Иначе минутные пропуски по лимиту стирали бы
    серию неудач и текст последней ошибки.
    """
    mailbox = Mailbox.objects.get(pk=mailbox.pk)
    last_seen_uid = getattr(transport, 'last_seen_uid', '') or ''
    uidvalidity = getattr(transport, 'last_uidvalidity', '') or ''
    mailbox.last_fetch_created = created
    update_fields = ['last_fetch_created', 'updated_at']
    if not keep_state:
        mailbox.failure_count = 0
        mailbox.last_error = ''
        update_fields.extend(['failure_count', 'last_error'])
    if touch_fetch_at:
        mailbox.last_fetch_at = timezone.now()
        update_fields.append('last_fetch_at')
    if advance_watermark:
        # P-7б-fix: '0' — валидный watermark после сброса UIDVALIDITY
        # (пустая выдача), поэтому пустая строка — единственный признак
        # «адаптер watermark не сообщил».
        # P-2-fix-2 (F-6): UIDVALIDITY сохраняется только вместе с
        # watermark — пара не расщепляется (иначе возможен старый
        # last_seen_uid при новом uidvalidity).
        watermark_saved = False
        if last_seen_uid and str(last_seen_uid).isdigit():
            mailbox.last_seen_uid = int(last_seen_uid)
            update_fields.append('last_seen_uid')
            watermark_saved = True
        if watermark_saved and uidvalidity:
            mailbox.uidvalidity = uidvalidity
            update_fields.append('uidvalidity')
    mailbox.save(update_fields=update_fields)
    if limit_reached:
        logger.info(
            'Поллер почты: ящик %s — суточный лимит принятых писем В11 '
            'исчерпан (%s из %s), цикл остановлен без сдвига watermark',
            mailbox.email, accepted_today, limit,
        )
    elif created or duplicates or parse_errors or queued:
        logger.info(
            'Поллер почты: ящик %s — получено=%s новых=%s дублей=%s '
            'ошибок разбора=%s в очередь классификации=%s',
            mailbox.email, fetched, created, duplicates, parse_errors,
            queued,
        )
    return _poll_report(
        mailbox,
        failed=False,
        fetched=fetched,
        created=created,
        duplicates=duplicates,
        parse_errors=parse_errors,
        queued=queued,
        limit_reached=limit_reached,
        limit=limit,
        accepted_today=accepted_today,
        last_seen_uid=mailbox.last_seen_uid,
    )


def _register_poll_failure(mailbox: Mailbox, error: Exception) -> dict:
    """Неудачный цикл: счётчик +1; по порогу — ящик отключается (P-7б).

    Ошибка подключения/аутентификации не роняет задачу: в отчёт идёт
    ``failed=True``, сообщение (без секрета — его формирует адаптер)
    пишется в ``last_error`` и в журнал ERROR. Тела писем и вложения
    не логируются (правила журнала P-5).
    """
    mailbox = Mailbox.objects.get(pk=mailbox.pk)
    mailbox.failure_count = (mailbox.failure_count or 0) + 1
    mailbox.last_error = f'{type(error).__name__}: {error}'[:2000]
    threshold = _mailbox_failure_threshold()
    disabled = False
    if mailbox.failure_count >= threshold and mailbox.status == Mailbox.Status.ACTIVE:
        mailbox.status = Mailbox.Status.DISABLED
        disabled = True
        logger.error(
            'Поллер почты: ящик %s (%s) отключён после %d подряд ошибок: %s',
            mailbox.pk, mailbox.email, mailbox.failure_count,
            mailbox.last_error,
        )
    else:
        logger.error(
            'Поллер почты: сбой ящика %s (%s), подряд %d из %d: %s',
            mailbox.pk, mailbox.email, mailbox.failure_count, threshold,
            mailbox.last_error,
        )
    mailbox.save(update_fields=[
        'failure_count', 'last_error', 'status', 'updated_at',
    ])
    return _poll_report(
        mailbox,
        failed=True,
        error=mailbox.last_error,
        failure_count=mailbox.failure_count,
        disabled=disabled,
    )


def poll_mailbox(
    mailbox_id: int,
    *,
    transport=None,
    classify: bool = True,
) -> dict:
    """Один цикл IMAP-поллера рабочего ящика Mailbox (P-7б/б-fix).

    - обход только активных ящиков: неактивный/несуществующий — ValueError;
    - ящик без реквизитов подключения (P-7а-ящики или черновик) —
      ``skipped`` с причиной ``not-configured``, без счётчика ошибок;
    - новое письмо: скачивание → ``parse_eml`` → ``_create_mailbox_email``
      (mailbox = ящик, email_account = NULL), дедуп по Message-ID
      (IntegrityError — дубль, не падение);
    - классификация НЕ синхронная (P-7б-fix №2): письмо ставится в
      очередь P-5 (``classification_queued_at``); разбор —
      ``process_classification_queue``, который уважает
      ``MAIL_CLASSIFY_DAILY_LIMIT``. Ручной ``import_eml`` по-прежнему
      классифицирует синхронно (пользователь у экрана);
    - В11 (P-7б-fix №4, P-2-fix N2): суточный лимит принятых писем
      компании проверяется ДО ``fetch_new`` — при исчерпании цикл
      возвращает ``limit_reached`` без сетевой активности; лимит,
      исчерпанный по ходу цикла, останавливает создание на текущем
      письме. В обоих случаях watermark и ``last_fetch_at`` не двигаются,
      ящик остаётся активным — продолжение следующим циклом;
    - сетевой сбой/аутентификация/ключ и любые неожиданные исключения —
      ``failed`` без исключения, счётчик ошибок и (по порогу) отключение
      ящика.
    """
    from mail.domain.classify import schedule_email_classify

    mailbox = (
        Mailbox.objects
        .select_related('company')
        .filter(pk=mailbox_id, status=Mailbox.Status.ACTIVE)
        .first()
    )
    if mailbox is None:
        raise ValueError('Активный рабочий ящик не найден')
    if not mailbox_is_configured(mailbox):
        logger.info(
            'Поллер почты: ящик %s (%s) пропущен — не заданы реквизиты '
            'подключения (хост/логин/секрет)',
            mailbox.pk, mailbox.email,
        )
        return _poll_report(
            mailbox, skipped=True, reason='not-configured',
        )
    transport = transport or default_mailbox_transport()
    try:
        limit = _daily_incoming_limit()
        accepted_today = (
            mail_daily_incoming_count(mailbox.company) if limit else 0
        )
        if limit and accepted_today >= limit:
            # P-2-fix (N2): лимит уже исчерпан — не открываем сеть вовсе.
            # Watermark и last_fetch_at не двигаются, ящик остаётся
            # активным; письма дождутся восстановления лимита.
            return _register_poll_success(
                mailbox,
                transport,
                fetched=0,
                created=0,
                duplicates=0,
                parse_errors=0,
                queued=0,
                limit_reached=True,
                limit=limit,
                accepted_today=accepted_today,
                advance_watermark=False,
                touch_fetch_at=False,
                keep_state=True,
            )
        messages = transport.fetch_new(mailbox)
        created = duplicates = parse_errors = queued = 0
        limit_reached = False
        for message in messages:
            if limit and accepted_today >= limit:
                # В11: цикл остановлен, watermark не двигаем — письма
                # будут получены следующим циклом.
                limit_reached = True
                break
            try:
                parsed = parse_eml(message.raw_bytes)
            except EmlParseError:
                # Тело письма не логируется: только UID и ящик.
                parse_errors += 1
                logger.warning(
                    'Поллер почты: письмо UID %s ящика %s не разобрано — '
                    'пропущено (исходное письмо остаётся в ящике)',
                    message.uid, mailbox.pk,
                )
                continue
            email, is_new = _create_mailbox_email(
                mailbox.company, mailbox, parsed,
            )
            if not is_new:
                duplicates += 1
                continue
            created += 1
            accepted_today += 1
            if classify and schedule_email_classify(email.pk):
                queued += 1
        return _register_poll_success(
            mailbox,
            transport,
            fetched=len(messages),
            created=created,
            duplicates=duplicates,
            parse_errors=parse_errors,
            queued=queued,
            limit_reached=limit_reached,
            limit=limit,
            accepted_today=accepted_today,
            advance_watermark=not limit_reached,
            touch_fetch_at=not limit_reached,
        )
    except MailSecretKeyError as error:
        return _register_poll_failure(mailbox, error)
    except MailConnectionError as error:
        return _register_poll_failure(mailbox, error)
    except Exception as error:  # noqa: BLE001 — P-7б-fix №7
        # Неожиданный сбой (не сеть/ключ): счётчик ошибок и отключение по
        # порогу. В last_error — только класс, без текста исключения
        # (там теоретически могут оказаться данные письма).
        logger.error(
            'Поллер почты: ящик %s (%s) — неожиданный сбой: %s',
            mailbox.pk, mailbox.email, type(error).__name__,
        )
        return _register_poll_failure(
            mailbox,
            RuntimeError(f'непредвиденный сбой: {type(error).__name__}'),
        )


def poll_all_mailboxes(
    company: Company | None = None,
    force: bool = False,
    *,
    transport=None,
    lock_factory=None,
    classify: bool = True,
) -> list[dict]:
    """Цикл Celery Beat: все активные рабочие ящики (P-7б).

    - обход только ``status=active``; ящик без реквизитов — ``skipped``;
    - без force ящик опрашивается, только если прошло ≥ poll_interval с
      последнего сбора (``_mailbox_poll_due``);
    - лок (порт FetchLock, ключ ``mail:poll:<id>``) отсекает
      параллельные запуски одного ящика; занято/Redis недоступен —
      ``skipped`` (fail-safe, как в P-2);
    - неожиданный сбой одного ящика не валит цикл: остальные
      продолжают, по упавшему — ``failed`` и инкремент ``failure_count``
      (P-7б-fix №7).
    """
    mailboxes = (
        Mailbox.objects
        .filter(status=Mailbox.Status.ACTIVE)
        .select_related('company')
        .order_by('pk')
    )
    if company is not None:
        mailboxes = mailboxes.filter(company=company)
    lock_factory = lock_factory or default_mailbox_lock
    reports: list[dict] = []
    for mailbox in mailboxes:
        try:
            if not mailbox_is_configured(mailbox):
                reports.append(_poll_report(
                    mailbox, skipped=True, reason='not-configured',
                ))
                continue
            if not force and not _mailbox_poll_due(mailbox):
                reports.append(_poll_report(
                    mailbox, skipped=True, reason='not-due',
                ))
                continue
            lock = lock_factory(mailbox)
            if not lock.acquire():
                reports.append(_poll_report(
                    mailbox, skipped=True, reason='locked',
                ))
                continue
            try:
                reports.append(poll_mailbox(
                    mailbox.pk,
                    transport=transport,
                    classify=classify,
                ))
            finally:
                lock.release()
        except Exception as error:  # noqa: BLE001 — один ящик не валит цикл
            # Сообщение ошибки может быть небезопасным — в last_error и
            # отчёт идёт только класс (тела писем/секреты не попадают).
            logger.error(
                'Поллер почты: неожиданный сбой ящика %s (%s): %s',
                mailbox.pk, mailbox.email, type(error).__name__,
            )
            reports.append(_register_poll_failure(
                mailbox,
                RuntimeError(f'непредвиденный сбой: {type(error).__name__}'),
            ))
    return reports


# ─── P-7б: карточка ящика — права, сохранение подключения, проверка ───


def can_manage_mailbox(user: User, mailbox: Mailbox) -> bool:
    """Управление ящиком: владелец, админ компании или суперюзер."""
    if user.is_superuser:
        return True
    if mailbox.user_id == user.pk:
        return True
    if _profile_role(user) != 'admin':
        return False
    company = get_mail_company(user)
    return bool(company is not None and mailbox.company_id == company.pk)


def managed_mailboxes(user: User):
    """Ящики для страницы «Мои ящики»: свои, админу — ящики компании."""
    queryset = Mailbox.objects.select_related('company', 'user')
    if user.is_superuser:
        return queryset.order_by('company__name', 'email')
    company = get_mail_company(user)
    if company is not None and _profile_role(user) == 'admin':
        return queryset.filter(company=company).order_by('email')
    return queryset.filter(user=user).order_by('email')


def manageable_mailbox(user: User, mailbox_id: int) -> Mailbox:
    """Ящик для карточки/проверки с проверкой прав (P-7б).

    LookupError — ящика нет ИЛИ он чужой (вьюха отдаёт 404 в обоих
    случаях, P-7б-fix №8: без оракула существования). Открытые
    креденшелы никогда не возвращаются: только модель.
    """
    mailbox = (
        Mailbox.objects
        .select_related('company', 'user')
        .filter(pk=mailbox_id)
        .first()
    )
    if mailbox is None:
        raise LookupError('Рабочий ящик не найден')
    if not can_manage_mailbox(user, mailbox):
        # P-7б-fix №8: чужой ящик неотличим от несуществующего (404,
        # не 403) — без оракула существования по перебору id.
        raise LookupError('Рабочий ящик не найден')
    return mailbox


def save_mailbox_connection(
    user: User,
    mailbox_id: int,
    *,
    host: str = '',
    port=993,
    encryption: str = Mailbox.Encryption.SSL,
    login: str = '',
    secret: str = '',
    poll_interval=300,
    status: str | None = None,
) -> Mailbox:
    """Сохраняет реквизиты подключения ящика (P-7б, карточка Mailbox).

    Секрет — только на запись: пустое значение означает «не менять»
    (текущий Fernet-токен остаётся); открытое значение шифруется в
    ``Mailbox.save()`` (fail-closed без MAIL_SECRET_KEY). Активный ящик
    без хоста/логина/секрета сохранить нельзя. При включении ранее
    отключённого ящика счётчик ошибок и ``last_error`` сбрасываются.
    """
    mailbox = manageable_mailbox(user, mailbox_id)
    host = (host or '').strip()[:255]
    login = (login or '').strip()[:255]
    try:
        port_number = int(port)
    except (TypeError, ValueError):
        raise ValueError('Порт должен быть числом') from None
    if not 1 <= port_number <= 65535:
        raise ValueError('Порт — от 1 до 65535')
    if encryption not in Mailbox.Encryption.values:
        raise ValueError('Неизвестный режим шифрования IMAP')
    try:
        interval = int(poll_interval)
    except (TypeError, ValueError):
        raise ValueError('Интервал опроса должен быть числом') from None
    if interval < 60:
        raise ValueError('Интервал опроса — не менее 60 секунд')
    target_status = status or mailbox.status
    if target_status not in Mailbox.Status.values:
        raise ValueError('Неизвестный статус ящика')
    secret = (secret or '').strip()
    if target_status == Mailbox.Status.ACTIVE:
        if not host or not login:
            raise ValueError(
                'Для активного ящика укажите сервер IMAP и логин',
            )
        if not secret and not mailbox.secret:
            raise ValueError(
                'Для активного ящика укажите секрет (пароль/app-password)',
            )
    was_disabled = mailbox.status != Mailbox.Status.ACTIVE
    mailbox.host = host
    mailbox.port = port_number
    mailbox.encryption = encryption
    mailbox.login = login
    mailbox.poll_interval = interval
    mailbox.status = target_status
    if secret:
        # Модель зашифрует открытое значение в save() (Fernet, P-2).
        mailbox.secret = secret
    if target_status == Mailbox.Status.ACTIVE and was_disabled:
        mailbox.failure_count = 0
        mailbox.last_error = ''
    mailbox.save()
    logger.info(
        'Карточка ящика: %s сохранил реквизиты %s@%s (статус %s)',
        user.pk, mailbox.login, mailbox.host, mailbox.status,
    )
    return mailbox


def check_mailbox_connection(
    user: User,
    mailbox_id: int,
    *,
    transport=None,
) -> tuple[bool, str]:
    """Синхронная проверка IMAP-логина без сбора (P-7б).

    Возвращает ``(ok, сообщение)``; сообщение безопасно для UI и логов
    (без секрета и ключа). Счётчик ошибок сбора проверка не меняет:
    это явное действие человека, а не цикл поллера.
    """
    mailbox = manageable_mailbox(user, mailbox_id)
    if not mailbox_is_configured(mailbox):
        return False, (
            'Укажите сервер IMAP, логин и секрет — без них проверка '
            'подключения невозможна.'
        )
    transport = transport or default_mailbox_transport()
    try:
        transport.check_connection(mailbox)
    except MailSecretKeyError as error:
        return False, str(error)
    except MailConnectionError as error:
        return False, str(error)
    logger.info(
        'Проверка подключения ящика %s (%s) — успешно',
        mailbox.pk, mailbox.email,
    )
    return True, (
        f'Подключение к {mailbox.host}:{mailbox.port} установлено, '
        'логин принят.'
    )


def owner_inbox_emails(user: User, mailbox: Mailbox | None = None):
    """«Мои входящие» владельца ящика (включая письма с подсказкой SPAM)."""
    mailboxes = owner_mailboxes(user)
    if mailbox is not None:
        mailboxes = mailboxes.filter(pk=mailbox.pk)
    if not mailboxes.exists():
        return IncomingEmail.objects.none()
    return (
        IncomingEmail.objects
        .filter(mailbox__in=mailboxes)
        .select_related('mailbox', 'suggested_object', 'project', 'assigned_to')
        .order_by('-received_at', '-pk')
    )


def owner_confirmation_queue(user: User, mailbox: Mailbox | None = None):
    """Очередь подтверждения привязки владельца ящика (P-6a, п. 4.2).

    В очередь входят все письма ящика без подтверждённой привязки, кроме:

    - спама по уверенной подсказке модели (п. 4.1): письмо остаётся во
      «входящих» владельца, но очередь привязки не засоряет;
    - архивных/скрытых (spam) писем и контрольного набора P-5.

    Письма без подсказки категории тоже в очереди: категорию выбирает
    владелец (модель — только подсказка).
    """
    mailboxes = owner_mailboxes(user)
    if mailbox is not None:
        mailboxes = mailboxes.filter(pk=mailbox.pk)
    if not mailboxes.exists():
        return IncomingEmail.objects.none()
    return (
        IncomingEmail.objects
        .filter(
            mailbox__in=mailboxes,
            binding_confirmed_at__isnull=True,
            is_control_set=False,
        )
        .exclude(status__in=(
            IncomingEmail.Status.ARCHIVED,
            IncomingEmail.Status.SPAM,
        ))
        .exclude(suggested_category='SPAM')
        .select_related('mailbox', 'suggested_object', 'project')
        .order_by('-received_at', '-pk')
    )


def owner_queue_count(user: User) -> int:
    """Счётчик «моей очереди подтверждения» (один COUNT, страница «Почта»)."""
    return owner_confirmation_queue(user).count()


def can_confirm_binding(user: User, email: IncomingEmail) -> bool:
    """Привязку подтверждает владелец ящика (или суперюзер)."""
    if user.is_superuser:
        return True
    return bool(email.mailbox_id and email.mailbox.user_id == user.pk)


def confirm_email_binding(
    user: User,
    email_id: int,
    *,
    category: str,
    object_id: int | None = None,
    assignee_id: int | None = None,
    due_date: date | None = None,
) -> BindingConfirmationResult:
    """Подтверждение владельцем: объект + категория (+ ответственный, срок).

    Одно действие (п. 4.2 задания) фиксирует категорию (человеком — не
    моделью, В12), привязку письма к объекту и — для TASK_REQUEST —
    создаёт задание почтового потока:

    - объект — существующая карточка storage.Project компании письма;
    - ответственный — выбранный в форме, иначе адресат письма, если он
      сотрудник системы; иначе пусто (владелец впишет позже);
    - срок — из формы, иначе эвристика ``parse_due_date`` по теме/телу;
      не найден — пусто;
    - подтверждение письма с другой категорией задания НЕ создаёт;
      категория SPAM скрывает письмо (статус spam, восстановимо) и
      объект не требует.

    Право — владелец ящика (``can_confirm_binding``); повторное
    подтверждение уже привязанного письма — ValueError.
    """
    email = _get_company_email(user, email_id)
    if not can_confirm_binding(user, email):
        raise PermissionDenied('Привязку письма подтверждает владелец ящика')
    if email.binding_confirmed_at is not None:
        raise ValueError('Письмо уже привязано к объекту')
    category = (category or '').strip()
    if not category_is_active(category):
        raise ValueError(f'Неизвестная категория: {category or "—"}')

    project = None
    if category != 'SPAM':
        if object_id is None:
            raise ValueError('Выберите объект привязки письма')
        project = (
            Project.objects
            .filter(pk=object_id, company=email.company, is_deleted=False)
            .first()
        )
        if project is None:
            raise ValueError('Объект не найден в компании письма')

    assignee = None
    if assignee_id is not None:
        profile = (
            UserProfile.objects
            .select_related('user')
            .filter(user_id=assignee_id, company=email.company)
            .exclude(role__in=('customer', 'contractor'))
            .first()
        )
        if profile is None:
            raise ValueError('Ответственный не найден в компании письма')
        assignee = profile.user

    now = timezone.now()
    task: MailTask | None = None
    with transaction.atomic():
        email.category = category
        # Уверенность — только когда человек подтвердил подсказку как есть;
        # ручной выбор другой категории уверенностью модели не является.
        email.category_confidence = (
            email.suggested_confidence
            if category == email.suggested_category else None
        )
        email.category_confirmed_by = user
        email.category_confirmed_at = now
        if category == 'SPAM':
            email.status = IncomingEmail.Status.SPAM
            email.save(update_fields=[
                'category', 'category_confidence', 'status',
                'category_confirmed_by', 'category_confirmed_at', 'updated_at',
            ])
            logger.info(
                'confirm_email_binding: user=%s email=%s — SPAM (скрыто)',
                user.pk, email.pk,
            )
            return BindingConfirmationResult(email=email, task=None)

        email.project = project
        email.binding_confirmed_by = user
        email.binding_confirmed_at = now
        if email.status == IncomingEmail.Status.NEW:
            email.status = IncomingEmail.Status.CLASSIFIED
        if category == 'TASK_REQUEST':
            if assignee is None:
                assignee = default_assignee_for_email(email)
            if due_date is None:
                due_date = parse_due_date(email.subject, email.body_text)
            task = MailTask.objects.create(
                company=email.company,
                object=project,
                email=email,
                title=(email.subject or f'Задание по письму {email.registered_no}')[:255],
                description=(email.body_text or '')[:5000],
                assignee=assignee,
                due_date=due_date,
                status=MailTask.Status.NEW,
                created_by=user,
            )
            email.status = IncomingEmail.Status.IN_TASK
            email.assigned_to = assignee
            email.due_date = due_date
        email.save(update_fields=[
            'category', 'category_confidence', 'category_confirmed_by',
            'category_confirmed_at', 'project', 'binding_confirmed_by',
            'binding_confirmed_at', 'status', 'assigned_to', 'due_date',
            'updated_at',
        ])
    logger.info(
        'confirm_email_binding: user=%s email=%s object=%s category=%s task=%s',
        user.pk, email.pk, project.pk, category,
        task.pk if task is not None else '—',
    )
    return BindingConfirmationResult(email=email, task=task)


def can_manage_mail_task(user: User, task: MailTask) -> bool:
    """Смена статуса задания: ответственный, автор или операционная роль."""
    if user.is_superuser:
        return True
    if task.assignee_id == user.pk or task.created_by_id == user.pk:
        return True
    return _profile_role(user) in MAIL_TASK_MANAGE_ROLES


def my_mail_tasks(user: User):
    """«Мои задания» — задания, где пользователь ответственный (P-6a).

    P-7а-fix (аудит В-1): задания, чьё письмо-источник осиротело (ящик
    удалён), обычным ролям не показываем — иначе через title/description
    утекало бы содержимое скрытого письма. Админ/суперюзер видят.
    """
    company = get_mail_company(user)
    queryset = (
        MailTask.objects
        .select_related('object', 'email', 'assignee')
        .filter(assignee=user)
    )
    if not user.is_superuser:
        if company is None:
            return MailTask.objects.none()
        queryset = queryset.filter(company=company)
    if not user.is_superuser and _profile_role(user) != 'admin':
        queryset = queryset.exclude(
            email__mailbox__isnull=True,
            email__email_account__isnull=True,
        )
    return queryset.order_by(F('due_date').asc(nulls_last=True), '-created_at')


def set_mail_task_status(user: User, task_id: int, status: str) -> MailTask:
    """Статус задания: новое / в работе / готово (P-6a)."""
    task = (
        MailTask.objects
        .select_related('company', 'object', 'email')
        .filter(pk=task_id)
        .first()
    )
    if task is None:
        raise ValueError('Задание не найдено')
    company = get_mail_company(user)
    if not user.is_superuser and (
        company is None or task.company_id != company.pk
    ):
        # Чужие задания не видны вовсе (мультитенантность).
        raise ValueError('Задание не найдено')
    if (
        not user.is_superuser
        and _profile_role(user) != 'admin'
        and task.email.mailbox_id is None
        and task.email.email_account_id is None
    ):
        # P-7а-fix (В-1): осиротевшее письмо скрыто — его задание тоже.
        raise ValueError('Задание не найдено')
    if not can_manage_mail_task(user, task):
        raise PermissionDenied(
            'Смена статуса задания — ответственный, автор задания '
            'или операционная роль почты',
        )
    if status not in MailTask.Status.values:
        raise ValueError(f'Неизвестный статус задания: {status}')
    task.status = status
    task.completed_at = (
        timezone.now() if status == MailTask.Status.DONE else None
    )
    task.save(update_fields=['status', 'completed_at', 'updated_at'])
    return task


def can_view_object_dossier(user: User, project: Project) -> bool:
    """Досье объекта: владелец ящика, ответственный задания, администратор.

    Роли не придумываются: безусловный гейт — существующая роль admin
    (конвенция ядра: администратор видит всё в своей компании);
    суперюзер — по той же конвенции. ГИП и руководитель отдела попадают
    в досье только по прежним основаниям — как владелец ящика, из
    которого пришло подтверждённое письмо объекта, или как ответственный
    задания по нему (ниже). Удаление роли ``pdo`` (10.12.2026) круг лиц,
    видящих досье, не меняет: это не «операторская» проверка.
    Чужой объект/компания — отказ.
    """
    if user.is_superuser:
        return True
    company = get_mail_company(user)
    if company is None or project.company_id != company.pk:
        return False
    if _profile_role(user) == 'admin':
        return True
    # Владелец ящика — если из его ящика есть подтверждённое письмо объекта.
    if IncomingEmail.objects.filter(
        project_id=project.pk,
        binding_confirmed_at__isnull=False,
        mailbox__user=user,
    ).exists():
        return True
    return MailTask.objects.filter(
        object=project, assignee=user,
    ).exists()


def object_dossier_emails(project: Project, *, include_orphaned: bool = False):
    """Подтверждённые письма досье объекта (входящие), новые сверху.

    P-7а-fix (аудит В-1): осиротевший ручной завоз (ящик удалён) в досье
    видят только администратор/суперюзер; ``include_orphaned`` задаёт
    это явно, чтобы обычные роли не получили письмо через досье.
    """
    queryset = (
        IncomingEmail.objects
        .filter(
            company=project.company,
            project=project,
            binding_confirmed_at__isnull=False,
        )
        .exclude(status=IncomingEmail.Status.SPAM)
        .select_related('mailbox', 'mailbox__user', 'assigned_to', 'email_account')
        .order_by('-received_at', '-pk')
    )
    if not include_orphaned:
        queryset = queryset.exclude(
            mailbox__isnull=True,
            email_account__isnull=True,
        )
    return queryset


def object_dossier_tasks(project: Project, *, include_orphaned: bool = False):
    """Задания досье объекта: по сроку (без срока — в конце), потом новые.

    Задания, чьё письмо-источник осиротело, скрыты от обычных ролей:
    их title/description — производные от письма (P-7а-fix, В-1).
    """
    queryset = (
        MailTask.objects
        .filter(company=project.company, object=project)
        .select_related('assignee', 'email', 'created_by')
        .order_by(F('due_date').asc(nulls_last=True), '-created_at')
    )
    if not include_orphaned:
        queryset = queryset.exclude(
            email__mailbox__isnull=True,
            email__email_account__isnull=True,
        )
    return queryset


def object_dossier(user: User, project_id: int) -> dict:
    """Досье объекта: подтверждённые письма + задания (P-6a, п. 6).

    Права — ``can_view_object_dossier``; посторонний пользователь
    получает PermissionDenied (вьюха отвечает 403). Сортировка писем и
    заданий — по дате/сроку.
    """
    project = (
        Project.objects
        .select_related('company', 'customer_org')
        .filter(pk=project_id, is_deleted=False)
        .first()
    )
    if project is None:
        raise ValueError('Объект не найден')
    if not can_view_object_dossier(user, project):
        raise PermissionDenied('Досье объекта доступно владельцу ящика, ответственным заданий и администратору')
    include_orphaned = bool(
        user.is_superuser or _profile_role(user) == 'admin'
    )
    return {
        'object': project,
        'emails': list(object_dossier_emails(
            project, include_orphaned=include_orphaned,
        )),
        'tasks': list(object_dossier_tasks(
            project, include_orphaned=include_orphaned,
        )),
    }
