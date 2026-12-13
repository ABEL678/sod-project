"""Замечания: права, статусы, ответы, маркапы, экспорт PDF.

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

import base64
import io
import uuid
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone
from storage.domain.models import Document, DocumentVersion, User
from issues.models import Issue, IssueClosureLog, IssueComment, RemarkCategory
from issues.notify import (
    notify_issue_assigned,
    notify_issue_commented,
    notify_issue_discussion_opened,
    notify_issue_status_changed,
)
from storage.domain.design_colors import ISSUE_STATUS_RGB as PDF_ISSUE_COLORS

from storage.domain.services.access import (
    _allowed_section_ids,
    _is_project_gip,
)
from storage.domain.services.permissions import check_read_permission
from storage.domain.services.workflow import (
    _clear_outcome_override,
    sync_outcome_override,
)


ISSUE_DEVELOPER_STATUSES = ('IN_PROGRESS', 'DISCUSSION', 'DONE')
ISSUE_REVIEWER_STATUSES = ('REJECTED', 'CLOSED', 'CANCELLED')
# Закрывающие статусы: снятие (CLOSED) и аннулирование (CANCELLED). Только они
# означают «замечание снято с документа», и ставит их только человек.
ISSUE_CLOSED_STATUSES = ('CLOSED', 'CANCELLED')
ISSUE_CLOSING_LABELS = {
    'CLOSED': 'Снято (закрыто)',
    'CANCELLED': 'Аннулировано',
}

# Код отказа для конверта внешнего канала (``external_api`` issues sync).
EXTERNAL_CLOSE_FORBIDDEN_REASON = 'closing_forbidden_by_external_channel'
EXTERNAL_CLOSE_FORBIDDEN_MESSAGE = (
    'Закрытие и аннулирование замечания через внешний канал запрещено: '
    'решение принимает человек в карточке документа '
    '(статусы CLOSED «закрыто» и CANCELLED «аннулировано» из канала не '
    'принимаются)'
)


# Код отказа для второй стороны того же решения: канал не переоткрывает
# закрытое/аннулированное замечание и не меняет терминальное состояние.
EXTERNAL_REOPEN_FORBIDDEN_REASON = 'reopening_forbidden_by_external_channel'
EXTERNAL_TERMINAL_FORBIDDEN_MESSAGE = (
    'Замечание закрыто или аннулировано человеком: изменение этого состояния '
    'через внешний канал запрещено — снятие, аннулирование и переоткрытие '
    'принимает человек в карточке документа'
)


def external_channel_terminal_rejection(
    current_status: str,
    new_status: str,
) -> str:
    """Причина отказа внешнему каналу или пустая строка, если смена допустима.

    Решение владельца «закрытие через него [внешний канал] запрещаем» имеет
    вторую сторону: канал не должен и **переоткрывать** закрытое замечание.
    Иначе элемент без ``status`` (а он трактуется как ``NEW``) или элемент с
    не-закрывающим статусом обнулял бы ``closed_at``/``closed_by`` и отменял
    состоявшееся решение человека (аудит
    ``docs/audit/2026-12-15-remarks-closure-hardening.md`` §2.2/§3.2).

    Терминальное состояние (``CLOSED``/``CANCELLED``) внешними данными не
    меняется вообще: ни в открытые статусы, ни из одного закрывающего в
    другое. Повтор того же статуса сменой не является и отказа не даёт.
    """
    if current_status in ISSUE_CLOSED_STATUSES and new_status != current_status:
        return EXTERNAL_TERMINAL_FORBIDDEN_MESSAGE
    return ''


def external_channel_status_rejection(status: str) -> str:
    """Причина отказа внешнему каналу или пустая строка, если статус допустим.

    Решение владельца (дословно): «Внешний канал (интеграционный шлюз) может
    сам прислать замечанию статус "закрыто" или "аннулировано". закрытие через
    него запрещаем.»

    Правило живёт в домене, а не во вьюхе: любой вызывающий
    ``sync_issues`` получает один и тот же ответ, а не только HTTP-канал.
    """
    if status in ISSUE_CLOSED_STATUSES:
        return EXTERNAL_CLOSE_FORBIDDEN_MESSAGE
    return ''


def _user_display_name(user: User | None) -> str:
    """Имя человека для снимка (как ``Document.outcome_override_by_name``)."""
    if user is None:
        return ''
    return (user.get_full_name() or user.username or '').strip()[:150]

ISSUE_CREATOR_ROLES = (
    'admin',
    'manager',
    'gip',
    'developer',
    'checker',
    'normocontrol',
    'customer',
    'contractor',
)


def check_issue_permission(user: User, document: Document) -> bool:
    """Право на создание замечания: все ГОСТ-роли, кроме viewer."""
    if user.is_superuser:
        return True
    if not check_read_permission(user, document):
        return False

    profile = getattr(user, 'userprofile', None)
    if profile is None or profile.role not in ISSUE_CREATOR_ROLES:
        return False
    if profile.role == 'contractor':
        return document.section.pk in _allowed_section_ids(user, profile)
    return True


def allowed_issue_statuses(user: User, issue: Issue) -> list[str]:
    """Статусы, которые пользователь может выставить по матрице ролей."""
    if not check_read_permission(user, issue.document):
        return []

    all_statuses = [code for code, _ in Issue.STATUS_CHOICES]
    if user.is_superuser:
        return all_statuses

    profile = getattr(user, 'userprofile', None)
    if profile is None:
        return []

    if (
        issue.status in ISSUE_CLOSED_STATUSES
        and profile.role not in ('admin', 'gip')
    ):
        return []

    if profile.role in ('admin', 'gip'):
        return all_statuses
    if profile.role == 'developer':
        return [code for code in all_statuses if code in ISSUE_DEVELOPER_STATUSES]
    if profile.role in ('checker', 'normocontrol', 'customer'):
        return [code for code in all_statuses if code in ISSUE_REVIEWER_STATUSES]
    return []


def update_issue_status(user: User, issue: Issue, new_status: str) -> Issue:
    """Меняет статус замечания по матрице ГОСТ-ролей.

    **Инвариант принадлежности документу** (решение владельца 22.12.2026,
    дословно): «Замечания сохраняются за документом вплоть до их полного
    снятия/аннулирования человеком, в не зависимости от того, в каком цикле
    находится документ.»

    Следствия, закреплённые здесь:

    * замечание принадлежит документу (``Issue.document``), а не циклу; смена
      цикла, возврат в следующий цикл и переприём статус **не меняют** — эти
      сервисы (``waves.domain.presentation_returns``, ``presentations``,
      ``release_stage_grouping``) вообще не пишут в ``Issue``;
    * единственный путь закрытия — этот метод, вызванный человеком: он же
      фиксирует кто/когда в ``closed_at``/``closed_by`` и в неизменяемом
      журнале ``IssueClosureLog``;
    * повторное открытие не стирает историю: строка журнала остаётся.
    """
    if new_status not in dict(Issue.STATUS_CHOICES):
        raise ValueError("Неверный статус замечания")

    allowed = allowed_issue_statuses(user, issue)
    if new_status not in allowed:
        raise PermissionDenied("Нет прав на установку этого статуса")

    if new_status == issue.status:
        return issue

    profile = getattr(user, 'userprofile', None)
    role = profile.role if profile is not None else None
    current_status = issue.status

    if (
        current_status in ISSUE_CLOSED_STATUSES
        and not user.is_superuser
        and role not in ('admin', 'gip')
    ):
        raise PermissionDenied(
            "Закрытое или аннулированное замечание может изменить только ГИП или администратор"
        )

    if (
        current_status == 'DONE'
        and role == 'developer'
        and new_status not in ('DISCUSSION', 'IN_PROGRESS')
    ):
        raise PermissionDenied(
            "Из статуса «Выполнено» разработчик может перевести замечание "
            "только в «К обсуждению» или «Принято в работу»"
        )

    issue.status = new_status
    update_fields = ['status', 'updated_at']

    if new_status in ISSUE_CLOSED_STATUSES:
        issue.closed_at = timezone.now()
        issue.closed_by = user
        issue.actual_fix_date = timezone.localdate()
        update_fields.extend(
            ['closed_at', 'closed_by', 'actual_fix_date']
        )
    else:
        issue.closed_at = None
        issue.closed_by = None
        issue.actual_fix_date = None
        update_fields.extend(
            ['closed_at', 'closed_by', 'actual_fix_date']
        )

    if new_status == 'IN_PROGRESS' and issue.assignee_id is None:
        issue.assignee = user
        update_fields.append('assignee')

    with transaction.atomic():
        issue.save(update_fields=update_fields)
        if new_status in ISSUE_CLOSED_STATUSES:
            # Кто/когда снял или аннулировал — навсегда, даже если замечание
            # позже откроют заново (поля closed_* при открытии обнуляются).
            # Снимок имени (``closed_by_name``) переживает удаление
            # пользователя: FK ``closed_by`` — SET_NULL (аудит 2026-12-15, M-5).
            IssueClosureLog.objects.create(
                issue=issue,
                status=new_status,
                previous_status=current_status,
                closed_by=user,
                closed_by_name=_user_display_name(user),
            )
        # B-6 (аудит 15.12.2026): снятие последнего блокирующего замечания
        # отменяет переопределение — иначе пометка «C → B» утверждала бы
        # неактуальное, а флаг ожил бы при следующем блокирующем.
        sync_outcome_override(issue.document)
    if new_status == 'DISCUSSION':
        notify_issue_discussion_opened(issue, user)
        notify_issue_status_changed(
            issue,
            user,
            current_status,
            exclude_user_ids={issue.author_id},
        )
    else:
        notify_issue_status_changed(issue, user, current_status)
    return issue


def get_issues_for_version(
    document: Document,
    version: DocumentVersion | None = None,
):
    """Замечания документа; при указании версии — только для неё."""
    queryset = document.issues.select_related('author', 'assignee', 'version')
    if version is not None:
        queryset = queryset.filter(version=version)
    return queryset.order_by('-created_at')


def current_cycle_label(issue: Issue) -> str:
    """Цикл, к которому замечание отнесено сейчас, — подпись для карточки.

    Цикл берётся через протокол предъявления (``Issue.presentation.wave``);
    отдельного поля цикла у ``Issue`` нет. Замечание без протокола — «вне
    цикла»: принадлежность документу от этого не меняется.
    """
    record = issue.presentation if issue.presentation_id else None
    wave = getattr(record, 'wave', None) if record is not None else None
    number = getattr(wave, 'number', None) if wave is not None else None
    if number is None:
        return 'Вне цикла'
    return f'Цикл {number}'


def issue_lifecycle_state(issue: Issue) -> dict:
    """Состояние замечания как факт документа, независимое от цикла.

    Возвращает подписи для карточки: открыто/закрыто, чем и кем снято,
    история закрытия (последняя запись ``IssueClosureLog``) и цикл.
    """
    is_closed = issue.status in ISSUE_CLOSED_STATUSES
    closure = None
    prefetched = getattr(issue, '_prefetched_objects_cache', {}).get(
        'closure_logs',
    )
    if prefetched is not None:
        closure = prefetched[0] if prefetched else None
    else:
        closure = issue.closure_logs.select_related('closed_by').first()

    closed_by = issue.closed_by or (closure.closed_by if closure else None)
    closed_at = issue.closed_at or (closure.closed_at if closure else None)
    closed_by_label = ''
    if closed_by is not None:
        closed_by_label = closed_by.get_full_name() or closed_by.username
    if not closed_by_label and closure is not None:
        # FK ``closed_by`` — SET_NULL: после удаления пользователя «кто снял»
        # читается из снимка имени (аудит 2026-12-15, M-5).
        closed_by_label = (closure.closed_by_name or '').strip()

    if is_closed:
        closure_label = '{} — {}'.format(
            ISSUE_CLOSING_LABELS.get(issue.status, issue.get_status_display()),
            closed_by_label or 'автор не зафиксирован',
        )
        if closed_at is not None:
            closure_label += ', ' + timezone.localtime(closed_at).strftime(
                '%d.%m.%Y %H:%M',
            )
    else:
        closure_label = ''

    return {
        'is_open': not is_closed,
        'is_closed': is_closed,
        'closed_by_label': closed_by_label,
        'closed_at': closed_at,
        'closure_label': closure_label,
        'closure_status': closure.status if closure else '',
        'cycle_label': current_cycle_label(issue),
    }


def document_remarks(document: Document):
    """Все замечания документа — без отбора по версии и циклу.

    Инвариант владельца: замечание живёт за документом, пока человек не снял
    или не аннулировал его. Поэтому карточка документа показывает **весь**
    список (открытые, выполненные, снятые, аннулированные) независимо от того,
    в каком цикле документ и к какому протоколу отнесено замечание.

    Журнал закрытий предзагружается одним запросом: ``issue_lifecycle_state``
    не должна давать N+1 на карточке.
    """
    return (
        document.issues.select_related(
            'author', 'assignee', 'version', 'closed_by',
            'presentation', 'presentation__wave',
        )
        .prefetch_related(
            Prefetch(
                'closure_logs',
                queryset=IssueClosureLog.objects.select_related('closed_by'),
            ),
        )
        .order_by('-created_at')
    )


def decorate_issue_lifecycle(issues) -> list:
    """Проставляет на каждый объект ``Issue`` подписи состояния и цикла."""
    prepared = list(issues)
    for issue in prepared:
        state = issue_lifecycle_state(issue)
        issue.lifecycle_state = state
        issue.cycle_label = state['cycle_label']
        issue.closure_label = state['closure_label']
        issue.is_closed_issue = state['is_closed']
    return prepared


def get_issue_assignees(user: User, document: Document):
    """Разработчики проекта, которых можно назначить ответственным."""
    if not check_read_permission(user, document):
        return User.objects.none()
    return (
        User.objects.filter(
            projectmembership__project=document.project,
            projectmembership__role_in_project='developer',
            is_active=True,
        )
        .distinct()
        .order_by('last_name', 'username')
    )


def _decode_crop_image(crop_image_base64: str | None):
    if not crop_image_base64:
        return None
    payload = crop_image_base64
    if ',' in payload:
        payload = payload.split(',', 1)[1]
    try:
        decoded = base64.b64decode(payload)
    except (TypeError, ValueError) as exc:
        raise ValueError("Некорректное изображение маркапа") from exc
    if not decoded:
        raise ValueError("Пустое изображение маркапа")
    if len(decoded) > 5 * 1024 * 1024:
        raise ValueError("Изображение маркапа слишком большое")
    if not decoded.startswith(b'\xff\xd8'):
        raise ValueError("Маркап должен быть JPEG-изображением")
    return ContentFile(decoded, name=f'issue_crop_{uuid.uuid4().hex}.jpg')


def create_issue(
    user: User,
    document: Document,
    description: str,
    version: DocumentVersion | None = None,
    page_number: int | None = None,
    x_ratio: float | None = None,
    y_ratio: float | None = None,
    assignee: User | None = None,
    x1_ratio: float | None = None,
    y1_ratio: float | None = None,
    x2_ratio: float | None = None,
    y2_ratio: float | None = None,
    crop_image_base64: str | None = None,
    department: str = '',
    project_organization: str = '',
    answer_text: str = '',
    due_date=None,
    revision: str = '',
    is_blocking: bool = False,
    category: str = '',
) -> Issue:
    """Создаёт замечание к документу с проверкой прав и валидацией координат.

    ``is_blocking`` — блокирующий флаг (SPEC 2.0 w0 п. 6). Новое
    блокирующее замечание сбрасывает активное переопределение итога.

    ``category`` — категория замечания (решение владельца, ``RemarkCategory``).
    Если категория задана, блокирующий признак приводится к предварительному
    соглашению ``issues.remark_categories.is_blocking_by_category``: явный
    ``is_blocking`` расширяет, но не отменяет соглашение — категория сильнее.
    Пустая категория («не указана») оставляет ``is_blocking`` как передали.
    """
    from issues.remark_categories import is_blocking_by_category

    if not check_issue_permission(user, document):
        raise PermissionDenied("Нет прав на добавление замечания к документу")

    category = (category or '').strip()
    if category and category not in dict(RemarkCategory.choices):
        raise ValueError("Неизвестная категория замечания")
    blocking_by_category = is_blocking_by_category(category)
    if blocking_by_category is not None:
        is_blocking = blocking_by_category

    markup = (x1_ratio, y1_ratio, x2_ratio, y2_ratio)
    has_markup = any(value is not None for value in markup)
    if has_markup:
        if any(value is None for value in markup):
            raise ValueError("Для маркапа нужны все четыре координаты")
        for value in markup:
            if not (0.0 <= value <= 1.0):
                raise ValueError("Координаты маркапа должны быть в диапазоне 0.0 — 1.0")
        if x1_ratio >= x2_ratio or y1_ratio >= y2_ratio:
            raise ValueError("Координаты маркапа заданы некорректно")
        if page_number is None:
            raise ValueError("Для маркапа нужен номер страницы")
        if x_ratio is None:
            x_ratio = (x1_ratio + x2_ratio) / 2
        if y_ratio is None:
            y_ratio = (y1_ratio + y2_ratio) / 2

    if page_number is None and (x_ratio is not None or y_ratio is not None):
        raise ValueError("x_ratio и y_ratio требуют page_number")

    if page_number is not None:
        if page_number < 1:
            raise ValueError("Номер страницы должен быть больше 0")
        if x_ratio is None or y_ratio is None:
            raise ValueError(
                "При указании page_number необходимо указать x_ratio и y_ratio"
            )
    if x_ratio is not None and not (0.0 <= x_ratio <= 1.0):
        raise ValueError("x_ratio должен быть в диапазоне 0.0 — 1.0")
    if y_ratio is not None and not (0.0 <= y_ratio <= 1.0):
        raise ValueError("y_ratio должен быть в диапазоне 0.0 — 1.0")

    if version is not None and version.document_id != document.pk:
        raise ValueError("Указанная версия не принадлежит данному документу")

    if assignee is not None:
        if not document.project.memberships.filter(
            user=assignee, role_in_project='developer'
        ).exists():
            raise ValueError("Ответственный должен быть разработчиком проекта")

    crop_image = _decode_crop_image(crop_image_base64)

    with transaction.atomic():
        issue = Issue.objects.create(
            document=document,
            version=version,
            author=user,
            assignee=assignee,
            description=description,
            status='NEW',
            is_blocking=bool(is_blocking),
            page_number=page_number,
            x_ratio=x_ratio,
            y_ratio=y_ratio,
            x1_ratio=x1_ratio,
            y1_ratio=y1_ratio,
            x2_ratio=x2_ratio,
            y2_ratio=y2_ratio,
            crop_image=crop_image,
            department=department,
            project_organization=project_organization,
            answer_text=answer_text,
            due_date=due_date,
            revision=revision,
            category=category,
        )
        if issue.is_blocking:
            _clear_outcome_override(document)
    notify_issue_assigned(issue, user)
    return issue


def update_issue_answer(user: User, issue: Issue, answer_text: str) -> Issue:
    """Сохраняет текст ответа на замечание.

    Спринт 5: право ограничено — исполнитель (assignee), ГИП проекта,
    администратор компании или superuser. Роли «только чтение» (viewer,
    customer, checker) больше не могут перезаписывать официальные ответы.
    """
    if not check_read_permission(user, issue.document):
        raise PermissionDenied("Нет доступа к документу")
    if not _can_edit_issue_answer(user, issue):
        raise PermissionDenied("Нет прав на изменение ответа на замечание")
    issue.answer_text = answer_text
    issue.save(update_fields=['answer_text', 'updated_at'])
    return issue


def _can_edit_issue_answer(user: User, issue: Issue) -> bool:
    """Матрица прав на редактирование официального ответа.

    Отвечающая сторона: исполнитель (assignee) и разработчики проекта,
    плюс ГИП проекта и администратор компании. Наблюдатель, заказчик и
    проверяющий — только чтение.
    """
    if user.is_superuser:
        return True
    profile = getattr(user, 'userprofile', None)
    if profile is not None and profile.role == 'admin':
        return True
    if _is_project_gip(user, issue.document.project):
        return True
    if issue.assignee_id == user.pk:
        return True
    if profile is not None and profile.role == 'developer':
        return issue.document.project.memberships.filter(
            user=user, role_in_project__in=('developer', 'gip'),
        ).exists()
    return False


def delete_issue(user: User, issue: Issue) -> None:
    """Удаляет замечание: автор, администратор или суперпользователь.

    **Замечание со следом снятия/аннулирования не удаляется** (аудит
    2026-12-15, M-4): каскад от ``Issue.delete()`` стирал строки
    ``IssueClosureLog`` мимо их защиты, то есть автор замечания мог обнулить
    единственный аудиторский факт «кто и когда снял». Вместо удаления такое
    замечание аннулируется (``update_issue_status(..., 'CANCELLED')``) —
    след остаётся. Исключение — суперпользователь (уборка данных).

    Остающаяся граница: уничтожение документа целиком (очистка корзины,
    ``Document.objects.delete()``) уносит журнал каскадом — следа без объекта
    не существует; граница зафиксирована в ``docs/ISSUE_LIFECYCLE.md`` §2.4.
    """
    profile = getattr(user, 'userprofile', None)
    if not (
        user.is_superuser
        or issue.author_id == user.pk
        or (profile is not None and profile.role == 'admin')
    ):
        raise PermissionDenied("Нет прав на удаление замечания")
    if not user.is_superuser and issue.closure_logs.exists():
        raise PermissionDenied(
            "Замечание со следом снятия/аннулирования не удаляется: история "
            "закрытия — аудиторский факт. Аннулируйте замечание вместо удаления",
        )
    issue.delete()


# Цвета рамок замечаний в экспорте PDF приходят из дизайн-токенов:
# static/design-tokens/tokens.json -> scripts/build_design_tokens.py -> design_colors.py.
# Правится в tokens.json, не здесь.


def export_pdf_with_issues(user: User, document: Document) -> bytes:
    """Возвращает PDF текущей версии с наложенными маркапами замечаний.

    Реализация (замена PyMuPDF, лицензия AGPL): оверлей reportlab (BSD)
    с рамками/подписями замечаний + слияние на страницы pypdf (BSD).
    Координаты маркапов — неповёрнутая система PyMuPDF (TL-начало,
    как page.rect/get_drawings); в пользовательское пространство PDF
    конвертируются без учёта /Rotate — ровно как рисовало PyMuPDF
    (проверено зондом: draw_rect/insert_text пишут контент в потоке
    неповёрнутым даже на повернутых листах).
    """
    from pypdf import PdfReader, PdfWriter
    from reportlab.lib.colors import Color
    from reportlab.pdfgen import canvas as rl_canvas

    if not check_read_permission(user, document):
        raise PermissionDenied('Нет прав на скачивание документа')

    version = document.current_version
    if version is None or not version.file:
        raise ValueError('У документа нет текущей версии')
    if not version.file.storage.exists(version.file.name):
        raise ValueError('Файл текущей версии не найден')

    issues = document.issues.filter(page_number__isnull=False).order_by('pk')

    with open(version.file.path, 'rb') as source_handle:
        reader = PdfReader(source_handle)
        writer = PdfWriter(clone_from=reader)

        markers: dict[int, list[Issue]] = {}
        for issue in issues:
            page_index = issue.page_number - 1
            if page_index < 0 or page_index >= len(reader.pages):
                continue
            markers.setdefault(page_index, []).append(issue)

        buffer = io.BytesIO()
        if markers:
            # Оверлей: страница на каждую страницу исходника — сохраняем
            # соответствие индексов при слиянии.
            overlay_buffer = io.BytesIO()
            canvas = rl_canvas.Canvas(overlay_buffer)
            for page_index, base_page in enumerate(reader.pages):
                cropbox = base_page.cropbox
                width = float(cropbox.width)
                height = float(cropbox.height)
                canvas.setPageSize((width, height))
                # Размеры «display» — как page.rect в PyMuPDF (с учётом
                # /Rotate); сами маркапы при этом рисуются в неповёрнутом
                # потоке (семантика PyMuPDF, проверена зондом).
                rotation = int(base_page.get('/Rotate', 0) or 0) % 360
                if rotation in (90, 270):
                    display_w, display_h = height, width
                else:
                    display_w, display_h = width, height
                for issue in markers.get(page_index, []):
                    color = PDF_ISSUE_COLORS.get(
                        issue.status, PDF_ISSUE_COLORS['NEW'],
                    )
                    _draw_issue_marker(
                        rl_canvas, canvas,
                        float(cropbox.left), float(cropbox.bottom),
                        float(cropbox.right), float(cropbox.top),
                        issue, Color(*color), display_w, display_h,
                    )
                canvas.showPage()
            canvas.save()

            overlay_buffer.seek(0)
            overlay_reader = PdfReader(overlay_buffer)
            for page_index in markers:
                writer.pages[page_index].merge_page(
                    overlay_reader.pages[page_index],
                )

        writer.write(buffer)
        return buffer.getvalue()


def _display_to_user(left, bottom, right, top, x_tl, y_tl):
    """Точка в неповёрнутой TL-системе PyMuPDF -> пользовательское (BL).

    Поворот листа (/Rotate) НЕ учитывается — PyMuPDF пишет контент
    в поток неповёрнутым (проверено зондом на rot 90/180/270).
    """
    return left + x_tl, top - y_tl


def _draw_issue_marker(
    rl_canvas, canvas, left, bottom, right, top,
    issue: Issue, color, display_width, display_height,
):
    """Рисует маркап замечания на оверлей-странице reportlab.

    Эквивалент прежней PyMuPDF-отрисовки: draw_rect/draw_circle +
    insert_text подписи '#<pk>' (шрифт Helvetica 8, как base14 'helv').
    """
    canvas.setStrokeColor(color)
    canvas.setFillColor(color)
    canvas.setLineWidth(2)

    def to_user(x_d, y_d):
        return _display_to_user(left, bottom, right, top, x_d, y_d)

    if (
        issue.x1_ratio is not None and issue.y1_ratio is not None
        and issue.x2_ratio is not None and issue.y2_ratio is not None
    ):
        x1_d = display_width * min(issue.x1_ratio, issue.x2_ratio)
        y1_d = display_height * min(issue.y1_ratio, issue.y2_ratio)
        x2_d = display_width * max(issue.x1_ratio, issue.x2_ratio)
        y2_d = display_height * max(issue.y1_ratio, issue.y2_ratio)
        ux1, uy1 = to_user(x1_d, y1_d)
        ux2, uy2 = to_user(x2_d, y2_d)
        canvas.rect(min(ux1, ux2), min(uy1, uy2),
                    abs(ux2 - ux1), abs(uy2 - uy1), stroke=1, fill=0)
        label_x, label_y = to_user(x1_d + 3, max(y1_d - 3, 8))
    elif issue.x_ratio is not None and issue.y_ratio is not None:
        cx_d = display_width * issue.x_ratio
        cy_d = display_height * issue.y_ratio
        cx, cy = to_user(cx_d, cy_d)
        canvas.circle(cx, cy, 9, stroke=1, fill=0)
        label_x, label_y = to_user(cx_d + 12, max(cy_d - 12, 8))
    else:
        return

    canvas.setFont('Helvetica', 8)
    canvas.drawString(label_x, label_y, f'#{issue.pk}')


def add_issue_comment(user: User, issue: Issue, text: str):
    """Добавляет комментарий к замечанию с проверкой доступа и роли."""
    if not check_read_permission(user, issue.document):
        raise PermissionDenied('Нет доступа к этому замечанию')

    if not user.is_superuser:
        profile = getattr(user, 'userprofile', None)
        if profile is None or profile.role == 'viewer':
            raise PermissionDenied('Наблюдатели не могут комментировать')

    text = (text or '').strip()
    if not text:
        return None
    comment = IssueComment.objects.create(
        issue=issue,
        author=user,
        text=text,
    )
    notify_issue_commented(issue, user)
    return comment


def delete_issue_crop(user: User, issue: Issue) -> Issue:
    """Удаляет прикреплённый маркап замечания с проверкой прав."""
    if not check_read_permission(user, issue.document):
        raise PermissionDenied('Нет доступа')

    profile = getattr(user, 'userprofile', None)
    is_admin = profile is not None and profile.role == 'admin'
    if not (
        user.is_superuser
        or issue.author_id == user.pk
        or is_admin
    ):
        raise PermissionDenied('Нет прав на удаление маркапа')

    if issue.crop_image:
        issue.crop_image.delete(save=False)
        issue.crop_image = None
        issue.save(update_fields=['crop_image'])
    return issue
