"""РВИ: черновик, утверждение, подлинники, печать, аннулирование.

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

import hashlib
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.db.models import Max
from django.db import transaction
from django.utils import timezone
from storage.adapters.change_table_print import build_form_not_applicable_pdf
from storage.adapters.rvi_print import build_change_permission_pdf
from storage.domain.models import (
    CHANGE_PERMISSION_REASON_CHOICES,
    ChangePermission,
    ChangePermissionDocument,
    ChangePermissionOriginal,
    ChangePermissionOriginalRegistry,
    ChangePermissionRegistry,
    ChangePermissionStatusLog,
    Company,
    Document,
    DocumentCopyIssue,
    Project,
    User,
)

from storage.domain.services.access import (
    _is_organization_manager,
    _is_project_gip,
    _project_gip_user,
    get_accessible_documents,
)
from storage.domain.services.change_permission_rules import (
    can_view_change_permission,
    get_visible_change_permissions,
)
# Ф2.1 (R20): строки формы 10 — в отдельном модуле (предел «файл ≤ 800
# строк»); имя реэкспортируется, чтобы прежний импорт не менялся.
from storage.domain.services.change_registration import (  # noqa: F401
    SHEET_DATA_MISSING,
    SHEET_NONE_MARK,
    get_document_change_registration_rows,
)
from storage.domain.services.sheet_registry_policy import (
    change_permission_print_blocked_reason,
)


def change_permission_requires_manager(permission: ChangePermission) -> bool:
    """Требуется ли Руководитель: хотя бы один документ РВИ в архиве."""
    return permission.document_links.filter(
        document__state=Document.STATE_ARCHIVED,
    ).exists()


def can_approve_change_permission(
    user: User | None,
    permission: ChangePermission,
) -> bool:
    """Кто утверждает РВИ — вычисляется в момент действия, не хранится.

    - документ РВИ в архиве → только Руководитель организации;
    - все документы вне архива → ГИП проекта или Руководитель;
    - черновик и утверждённое РВИ утверждать нельзя.
    """
    if user is None or not user.is_authenticated:
        return False
    if permission.status != ChangePermission.STATUS_DRAFT:
        return False
    if _is_organization_manager(user, permission.organization):
        return True
    if change_permission_requires_manager(permission):
        return False
    return _is_project_gip(user, permission.project)


def _ensure_change_permission_draft_editor(
    user: User,
    permission: ChangePermission,
) -> None:
    """Черновик РВИ составляет и правит ГИП проекта."""
    if not _is_project_gip(user, permission.project):
        raise PermissionDenied(
            "Составлять и редактировать РВИ может только ГИП проекта"
        )
    if permission.status != ChangePermission.STATUS_DRAFT:
        raise ValidationError(
            "Утверждённое разрешение на внесение изменений неизменяемо"
        )


def create_change_permission_draft(
    user: User,
    project: Project,
    content: str,
    reason_code: str = '',
    note: str = '',
) -> ChangePermission:
    """Создаёт черновик РВИ. Составление — ГИП проекта.

    ``code`` остаётся пустым до утверждения: обозначение выдаёт реестр.
    """
    if not _is_project_gip(user, project):
        raise PermissionDenied("Составить РВИ может только ГИП проекта")
    content = (content or '').strip()
    if not content:
        raise ValueError("Содержание изменения обязательно")
    reason_code = (reason_code or '').strip()
    if reason_code and reason_code not in dict(
        CHANGE_PERMISSION_REASON_CHOICES
    ):
        raise ValueError("Неверный код причины изменения")
    with transaction.atomic():
        permission = ChangePermission.objects.create(
            project=project,
            organization=project.company,
            author=user,
            content=content,
            reason_code=reason_code,
            note=note or '',
            status=ChangePermission.STATUS_DRAFT,
        )
        ChangePermissionStatusLog.objects.create(
            permission=permission,
            old_status='',
            new_status=ChangePermission.STATUS_DRAFT,
            changed_by=user,
            comment='Черновик создан',
        )
    return permission


def update_change_permission_draft(
    user: User,
    permission: ChangePermission,
    **fields,
) -> ChangePermission:
    """Правит содержимое черновика. Утверждённое РВИ неизменяемо."""
    _ensure_change_permission_draft_editor(user, permission)
    editable = {'content', 'reason_code', 'note'}
    unknown = set(fields) - editable
    if unknown:
        raise ValueError(
            "Недопустимые поля РВИ: " + ', '.join(sorted(unknown))
        )

    update_fields = []
    if 'content' in fields:
        content = (fields['content'] or '').strip()
        if not content:
            raise ValueError("Содержание изменения обязательно")
        permission.content = content
        update_fields.append('content')
    if 'reason_code' in fields:
        reason_code = (fields['reason_code'] or '').strip()
        if reason_code and reason_code not in dict(
            CHANGE_PERMISSION_REASON_CHOICES
        ):
            raise ValueError("Неверный код причины изменения")
        permission.reason_code = reason_code
        update_fields.append('reason_code')
    if 'note' in fields:
        permission.note = fields['note'] or ''
        update_fields.append('note')

    if update_fields:
        update_fields.append('updated_at')
        permission.save(update_fields=update_fields)
    return permission


def _next_change_number_for_document(document: Document) -> int:
    """Следующий номер изменения для документа (графа 4).

    Номер — порядковый по документу, а не по РВИ: максимум по всем
    связям этого документа, включая черновики, утверждённые и
    аннулированные, плюс один. Два документа в одном общем РВИ могут
    иметь одинаковый номер изменения — это нормально.

    Черновики участвуют в нумерации, чтобы параллельные черновики не
    получали одинаковый номер (номер занимается в момент добавления
    документа в черновик). Удаление черновика может оставить «дыру» в
    последовательности, если более поздние номера сохранились; это
    ожидаемое поведение, номер не переиспользуется.
    """
    max_number = (
        ChangePermissionDocument.objects
        .filter(
            document=document,
            permission__status__in=(
                ChangePermission.STATUS_DRAFT,
                ChangePermission.STATUS_APPROVED,
                ChangePermission.STATUS_ANNULLED,
            ),
        )
        .aggregate(max_number=Max('change_number'))['max_number']
    )
    return (max_number or 0) + 1


def add_change_permission_document(
    user: User,
    permission: ChangePermission,
    document: Document,
    sheets: str = '',
) -> ChangePermissionDocument:
    """Связывает документ с черновиком РВИ (графы 4 и 5).

    Номер изменения назначает система: следующий порядковый номер
    изменения этого документа (см. ``_next_change_number_for_document``).
    Ручной ввод номера из UI и сервиса удалён (W4-2, задача 0.2).
    """
    _ensure_change_permission_draft_editor(user, permission)
    if document.project_id != permission.project_id:
        raise ValueError("Документ относится к другому проекту")
    with transaction.atomic():
        # Блокировка строки документа сериализует автонумерацию: две
        # параллельные связи одного документа не получат один номер.
        locked_document = (
            Document.objects.select_for_update().get(pk=document.pk)
        )
        if ChangePermissionDocument.objects.filter(
            permission=permission, document=locked_document,
        ).exists():
            raise ValueError("Документ уже включён в это РВИ")
        change_number = _next_change_number_for_document(locked_document)
        return ChangePermissionDocument.objects.create(
            permission=permission,
            document=locked_document,
            change_number=change_number,
            sheets=sheets or '',
        )


def remove_change_permission_document(
    user: User,
    permission: ChangePermission,
    document: Document,
) -> None:
    """Убирает документ из черновика РВИ."""
    _ensure_change_permission_draft_editor(user, permission)
    link = ChangePermissionDocument.objects.filter(
        permission=permission, document=document,
    ).first()
    if link is None:
        raise ValueError("Документ не входит в это РВИ")
    link.delete()


def _next_change_permission_code(organization: Company) -> str:
    """Выдаёт сквозной номер реестра организации атомарно.

    Формат обозначения (приложение К, графа 1) — «номер-YY»: порядковый
    номер по журналу регистрации, дефис и ДВЕ последние цифры года
    (примеры ГОСТ: 15-12, 15/12). Вызывается только внутри
    ``transaction.atomic``.
    """
    registry, _ = ChangePermissionRegistry.objects.get_or_create(
        organization=organization,
    )
    registry = ChangePermissionRegistry.objects.select_for_update().get(
        pk=registry.pk,
    )
    registry.last_number += 1
    registry.save(update_fields=['last_number'])
    year_suffix = timezone.localdate().year % 100
    return f'{registry.last_number}-{year_suffix:02d}'


def _next_change_permission_original_number(organization: Company) -> str:
    """Выдаёт сквозной инвентарный номер подлинника РВИ атомарно.

    Формат — «номер-YY» по аналогии с реестром РВИ; блокировка строки
    реестра ``select_for_update`` сериализует выдачу номеров. Вызывается
    только внутри ``transaction.atomic``.
    """
    registry, _ = ChangePermissionOriginalRegistry.objects.get_or_create(
        organization=organization,
    )
    registry = ChangePermissionOriginalRegistry.objects.select_for_update().get(
        pk=registry.pk,
    )
    registry.last_number += 1
    registry.save(update_fields=['last_number'])
    year_suffix = timezone.localdate().year % 100
    return f'{registry.last_number}-{year_suffix:02d}'


def _change_permission_original_pdf(
    permission: ChangePermission,
    reason: str,
    annulment: bool = False,
):
    """PDF подлинника РВИ: бланк формы 9/9а либо лист «форма не формируется».

    Запрет владельца от 16.12.2026 («документы (формы 9 и 10) не выпускаются
    для изменений версий "В разработке"») действует на **все** пути выпуска
    формы, включая архивный подлинник (аудит 2026-12-15, B-1). Поэтому гейт
    здесь тот же, что у интерактивной печати: если
    ``change_permission_print_blocked_reason()`` даёт причину, в архив
    записывается тот же лист с причиной, что отдаёт печатный PDF
    (``build_form_not_applicable_pdf``), а не бланк формы 9 по рабочим
    версиям. Утверждение РВИ с документом «В разработке» при этом остаётся
    допустимым: РВИ — разрешение на будущее изменение, и запрет владельца
    касается выпуска формы, а не существования разрешения.

    Возвращает объект с ``getvalue()`` (``BytesIO``). ``reason`` — причина
    отказа из ``change_permission_print_blocked_reason()`` (пусто — форма
    выпускается).
    """
    if reason:
        subtitle = 'РВИ {code} — {project}'.format(
            code=permission.code or permission.pk,
            project=permission.project.name,
        )
        if annulment:
            subtitle += ' · аннулирование РВИ'
        return build_form_not_applicable_pdf(
            permission,
            reason,
            title='Форма 9 (приложение К)',
            subtitle=subtitle,
        )
    data = get_change_permission_print_rows(permission, annulment=annulment)
    return build_change_permission_pdf(data)


def _write_change_permission_original(
    permission: ChangePermission,
    record_type: str,
    annulment: bool = False,
) -> ChangePermissionOriginal:
    """Записывает подлинник РВИ (PDF формы 9/9а) в архив организации.

    Insert-only: повторная запись того же типа для РВИ невозможна
    (UniqueConstraint + явная проверка), файл и хэш после записи не
    меняются. Инвентарный номер, хэш и время записи дублируются в
    ``ChangePermissionStatusLog`` той же транзакции.

    Для РВИ, по которому форма 9/9а не выпускается (в составе есть документ
    «В разработке»), в архив записывается лист с причиной — см.
    ``_change_permission_original_pdf``.
    """
    if not ChangePermission.objects.filter(pk=permission.pk).exists():
        raise ValidationError("РВИ не существует")

    existing = ChangePermissionOriginal.objects.filter(
        permission=permission,
        record_type=record_type,
    ).first()
    if existing is not None:
        raise ValidationError(
            "Подлинник РВИ этого типа уже записан и неизменяем"
        )

    block_reason = change_permission_print_blocked_reason(permission)
    content = _change_permission_original_pdf(
        permission, block_reason, annulment=annulment,
    ).getvalue()

    with transaction.atomic():
        inventory_number = _next_change_permission_original_number(
            permission.organization,
        )
        file_name = f'change_permission_originals/{permission.pk}/{record_type}.pdf'
        storage = FileSystemStorage()
        saved_path = storage.save(file_name, ContentFile(content))
        sha256 = hashlib.sha256(content).hexdigest()
        original = ChangePermissionOriginal.objects.create(
            permission=permission,
            file=saved_path,
            sha256=sha256,
            inventory_number=inventory_number,
            recorded_at=timezone.now(),
            record_type=record_type,
        )
        comment = (
            f'Записан подлинник ({original.get_record_type_display()}), '
            f'инв. {inventory_number}, sha256 {sha256[:12]}...'
        )
        if block_reason:
            comment += (
                ' Форма 9/9а не формировалась: в составе РВИ есть документ '
                'в статусе «В разработке» — в архив записан лист с причиной.'
            )
        ChangePermissionStatusLog.objects.create(
            permission=permission,
            old_status=permission.status,
            new_status=permission.status,
            changed_by=permission.approved_by or permission.author,
            comment=comment,
        )
    return original


def approve_change_permission(
    user: User,
    permission: ChangePermission,
) -> ChangePermission:
    """Утверждает РВИ и присваивает обозначение из реестра.

    Утверждающий вычисляется в момент действия: Руководитель организации
    всегда; ГИП проекта — только если ни один документ РВИ не в архиве.
    После утверждения записывается подлинник РВИ (форма 9/9а).
    """
    with transaction.atomic():
        locked = (
            ChangePermission.objects
            .select_for_update()
            .select_related('project', 'organization')
            .get(pk=permission.pk)
        )
        if locked.status != ChangePermission.STATUS_DRAFT:
            raise ValidationError(
                "Утвердить можно только черновик разрешения"
            )
        if not can_approve_change_permission(user, locked):
            if change_permission_requires_manager(locked):
                raise PermissionDenied(
                    "Документ РВИ находится в архиве — утверждать может "
                    "только Руководитель организации"
                )
            raise PermissionDenied(
                "Утвердить РВИ может ГИП проекта или Руководитель "
                "организации"
            )
        locked.code = _next_change_permission_code(locked.organization)
        locked.status = ChangePermission.STATUS_APPROVED
        locked.approved_by = user
        locked.approved_at = timezone.now()
        locked.save(update_fields=[
            'code', 'status', 'approved_by', 'approved_at', 'updated_at',
        ])
        ChangePermissionStatusLog.objects.create(
            permission=locked,
            old_status=ChangePermission.STATUS_DRAFT,
            new_status=ChangePermission.STATUS_APPROVED,
            changed_by=user,
            comment=f'Утверждено, обозначение {locked.code}',
        )
        _write_change_permission_original(
            locked, ChangePermissionOriginal.TYPE_APPROVAL,
        )
    permission.refresh_from_db()
    return permission


def get_unapplied_change_permission(
    document: Document,
    change_number: int | None = None,
) -> ChangePermissionDocument | None:
    """Утверждённое РВИ с нерасходованным изменением для документа.

    Точка срабатывания W4-2 (повторная загрузка версии, вывод из архива,
    аннулирование) будет вызывать этот запрос. Черновики и уже
    израсходованные изменения не возвращаются.
    """
    links = ChangePermissionDocument.objects.filter(
        document=document,
        permission__status=ChangePermission.STATUS_APPROVED,
        applied_at__isnull=True,
    ).select_related('permission')
    if change_number is not None:
        links = links.filter(change_number=change_number)
    return links.order_by('pk').first()


def mark_change_permission_applied(
    permission: ChangePermission,
    document: Document,
    action: str = ChangePermissionDocument.APPLIED_BY_VERSION,
) -> ChangePermissionDocument:
    """Фиксирует расходование изменения РВИ для документа.

    ``action`` — чем именно израсходовано: загрузка версии, вывод из
    архива или аннулирование документа. Повторное расходование одной
    связи запрещено.
    """
    if action not in dict(ChangePermissionDocument.APPLIED_ACTION_CHOICES):
        raise ValueError("Неизвестное действие расходования РВИ")
    with transaction.atomic():
        link = (
            ChangePermissionDocument.objects
            .select_for_update()
            .select_related('permission')
            .filter(permission=permission, document=document)
            .first()
        )
        if link is None:
            raise ValueError("Документ не входит в это РВИ")
        if link.permission.status != ChangePermission.STATUS_APPROVED:
            raise ValidationError(
                "Расходовать можно только утверждённое РВИ"
            )
        if link.applied_at is not None:
            raise ValidationError(
                "Изменение по этому РВИ уже израсходовано"
            )
        link.applied_at = timezone.now()
        link.applied_action = action
        link.save(update_fields=['applied_at', 'applied_action'])
    return link


# ---------------------------------------------------------------------
# W4-3: печатные формы 9/9а, 10 и аннулирование РВИ
# ---------------------------------------------------------------------


def abbreviate_document_codes(codes, base_code: str = '') -> str:
    """Обозначения документов для графы 2 формы 9/9а.

    Первый документ печатается полностью, у последующих допускается
    сокращение базовой части (пример ГОСТ: «2345-12-АР; КЖ; ОВ»).
    База берётся из ``Project.base_code``; если её нет или коды не
    начинаются с неё, общая часть вычисляется по самим обозначениям.
    """
    codes = [str(code).strip() for code in codes if str(code).strip()]
    if not codes:
        return '—'
    if len(codes) == 1:
        return codes[0]

    base = (base_code or '').strip()
    prefix = ''
    if base and all(code.startswith(f'{base}-') for code in codes):
        prefix = f'{base}-'
    else:
        common = codes[0]
        for code in codes[1:]:
            while common and not code.startswith(common):
                common = common[:-1]
        cut = common.rfind('-')
        if cut > 0:
            prefix = common[:cut + 1]

    if not prefix:
        return '; '.join(codes)
    shortened = []
    for index, code in enumerate(codes):
        if index and code.startswith(prefix):
            shortened.append(code[len(prefix):])
        else:
            shortened.append(code)
    return '; '.join(shortened)


def get_change_permission_print_rows(permission: ChangePermission, annulment: bool = False) -> dict:
    """Данные печатной формы 9/9а (приложение К).

    Возвращает шапку формы, обозначения для графы 2 и строки по каждому
    документу РВИ. Содержание изменения повторяется в каждой строке с
    подчёркнутым обозначением документа — документы разделяются линией.
    Если документов нет, печатается одна строка с прочерками.

    При ``annulment=True`` в ``note`` каждой строки добавляется
    «АННУЛИРОВАНО» (метка аннул-подлинника; отдельная графа ГОСТ не
    предусмотрена).
    """
    links = list(
        permission.document_links
        .select_related('document')
        .order_by('document__code', 'change_number', 'pk')
    )
    codes = [link.document.code for link in links]
    designations = abbreviate_document_codes(
        codes, permission.project.base_code,
    )
    rows = [
        {
            'document_code': link.document.code,
            'document_name': link.document.name,
            'change_number': link.change_number,
            'sheets': (link.sheets or '').strip() or 'Все',
            'content': permission.content,
            'reason_code': permission.reason_code or '—',
            'note': permission.note or '—',
        }
        for link in links
    ]
    if not rows:
        rows = [{
            'document_code': '—',
            'document_name': '',
            'change_number': '—',
            'sheets': '—',
            'content': permission.content,
            'reason_code': permission.reason_code or '—',
            'note': permission.note or '—',
        }]
    if annulment:
        rows = [
            dict(row, note=f'{row["note"]} | АННУЛИРОВАНО')
            for row in rows
        ]
    return {
        'permission': permission,
        'code': permission.code or '—',
        'project_name': permission.project.name,
        'project_code': permission.project.code,
        'designations': designations,
        'rows': rows,
        # Графа 12 нижнего блока: наименование проектной организации
        # (подразделение/отдел отдельным полем не ведётся).
        'organization': permission.organization.name,
        'author': permission.author,
        'gip': _project_gip_user(permission.project),
        'approved_by': permission.approved_by,
        'approved_at': permission.approved_at,
        'created_at': permission.created_at,
    }


def can_annul_change_permission(
    user: User | None,
    permission: ChangePermission,
) -> bool:
    """Кто может аннулировать РВИ.

    - черновик — ГИП-автор черновика или Руководитель организации;
    - утверждённое — Руководитель всегда; ГИП проекта — только если
      все документы РВИ вне архива;
    - аннулированное — уже никто (только просмотр).
    """
    if user is None or not user.is_authenticated:
        return False
    if permission.status == ChangePermission.STATUS_DRAFT:
        return (
            user.pk == permission.author_id
            or _is_organization_manager(user, permission.organization)
        )
    if permission.status == ChangePermission.STATUS_APPROVED:
        if _is_organization_manager(user, permission.organization):
            return True
        if change_permission_requires_manager(permission):
            return False
        return _is_project_gip(user, permission.project)
    return False


def annul_change_permission(
    user: User,
    permission: ChangePermission,
    comment: str = '',
) -> ChangePermission:
    """Аннулирует РВИ с записью в истории статусов.

    Обозначение остаётся занятым в журнале регистрации и не
    переиспользуется: реестр не откатывается, связь ``code`` уникальна.
    Аннулированное РВИ доступно только для просмотра; запрос
    нерасходованного изменения его не возвращает (там фильтр approved).
    """
    with transaction.atomic():
        locked = (
            ChangePermission.objects
            .select_for_update()
            .select_related('project', 'organization')
            .get(pk=permission.pk)
        )
        if locked.status == ChangePermission.STATUS_ANNULLED:
            raise ValidationError("Разрешение уже аннулировано")
        if not can_annul_change_permission(user, locked):
            if (
                locked.status == ChangePermission.STATUS_APPROVED
                and change_permission_requires_manager(locked)
            ):
                raise PermissionDenied(
                    "Документ РВИ находится в архиве — аннулировать может "
                    "только Руководитель организации"
                )
            if locked.status == ChangePermission.STATUS_DRAFT:
                raise PermissionDenied(
                    "Аннулировать черновик может его автор-ГИП или "
                    "Руководитель организации"
                )
            raise PermissionDenied(
                "Аннулировать утверждённое РВИ может Руководитель "
                "организации или ГИП, если все документы вне архива"
            )
        old_status = locked.status
        locked.status = ChangePermission.STATUS_ANNULLED
        locked.save(
            update_fields=['status', 'updated_at'],
            allow_annulment=True,
        )
        ChangePermissionStatusLog.objects.create(
            permission=locked,
            old_status=old_status,
            new_status=ChangePermission.STATUS_ANNULLED,
            changed_by=user,
            comment=comment or 'РВИ аннулировано',
        )
        _write_change_permission_original(
            locked, ChangePermissionOriginal.TYPE_ANNULMENT,
            annulment=True,
        )
    permission.refresh_from_db()
    return permission


def issue_document_copy(
    user: User,
    change_permission: ChangePermission,
    document: Document,
    issued_to: User,
    basis: str = '',
) -> DocumentCopyIssue:
    """Выдаёт электронную копию архивного документа по утверждённому РВИ.

    Канон процесса (постановка W5-2, п. 1–7):
    1. доступно только для РВИ по документу в Архиве (state ARCHIVED) с
       утверждённым РВИ (status APPROVED);
    2. выдаёт только Руководитель организации (UserProfile.role='manager');
    3. получатель — любой пользователь с доступом к проекту
       (``get_accessible_documents`` / видимость РВИ по матрице W4-2);
    4. выдач может быть несколько — каждая строка журнала, constraint на
       «одну открытую выдачу» отсутствует намеренно;
    5. выдача самому себе НЕ запрещается.

    Запись insert-only после создания, кроме ``returned_at`` (автозакрытие
    в точке загрузки версии со статусом А в Архив — существующий механизм
    W4-2, без ручной операции).
    """
    if change_permission is None:
        raise ValidationError("РВИ не существует")
    if document is None:
        raise ValidationError("Документ не существует")
    if not ChangePermission.objects.filter(pk=change_permission.pk).exists():
        raise ValidationError("РВИ не существует")
    if not Document.objects.filter(pk=document.pk).exists():
        raise ValidationError("Документ не существует")
    if change_permission.status != ChangePermission.STATUS_APPROVED:
        raise ValidationError("Выдача копии возможна только по утверждённому РВИ")
    if document.state != Document.STATE_ARCHIVED:
        raise ValidationError(
            "Выдача электронной копии возможна только для документа в Архиве"
    )
    if not ChangePermissionDocument.objects.filter(
        permission=change_permission, document=document,
    ).exists():
        raise ValidationError("Документ не входит в это РВИ")
    if not _is_organization_manager(user, change_permission.organization):
        raise PermissionDenied(
            "Выдавать электронную копию архивного документа может только "
            "Руководитель организации"
        )
    if issued_to is None or not issued_to.is_authenticated:
        raise ValidationError("Получатель копии обязателен")
    if not can_view_change_permission(issued_to, change_permission):
        raise PermissionDenied("Получатель не имеет доступа к проекту РВИ")

    basis = (basis or '').strip()
    if not basis:
        raise ValueError("Основание выдачи (ссылка на РВИ) обязательно")

    with transaction.atomic():
        issue = DocumentCopyIssue.objects.create(
            change_permission=change_permission,
            document=document,
            issued_to=issued_to,
            issued_by=user,
            issued_at=timezone.now(),
            basis=basis,
        )
    return issue


def close_document_copy_issues_on_archive_return(document: Document) -> int:
    """Автозакрытие открытых выдач при возврате документа в Архив (W5-2 п.5).

    Вызывается в точке загрузки версии со статусом А в Архив (существующий
    механизм W4-2): ``returned_at`` заполняется автоматически, без ручной
    операции. Согласование цикла не меняется. Возвращает число закрытых
    выдач.
    """
    if document is None or document.state != Document.STATE_ARCHIVED:
        return 0
    return DocumentCopyIssue.objects.filter(
        document=document,
        returned_at__isnull=True,
    ).update(returned_at=timezone.now())


def can_issue_document_copy(user: User, change_permission: ChangePermission) -> bool:
    """Может ли пользователь выдать копию (только Руководитель организации)."""
    if user is None or not user.is_authenticated:
        return False
    if change_permission is None:
        return False
    return _is_organization_manager(user, change_permission.organization)


def get_visible_document_copy_issues(user: User):
    """Журнал выдач копий, видимый пользователю (по доступу к проекту РВИ)."""
    if user is None or not user.is_authenticated:
        return DocumentCopyIssue.objects.none()
    return DocumentCopyIssue.objects.filter(
        change_permission__in=get_visible_change_permissions(user),
    ).select_related('document', 'change_permission', 'issued_to', 'issued_by')


def get_document_copy_issues_for_user(user: User, document: Document):
    """Выдачи по документу, видимые пользователю (доступ к проекту)."""
    if user is None or not user.is_authenticated:
        return DocumentCopyIssue.objects.none()
    if not get_accessible_documents(user).filter(pk=document.pk).exists():
        return DocumentCopyIssue.objects.none()
    return document.copy_issues.select_related(
        'change_permission', 'issued_to', 'issued_by',
    ).order_by('-issued_at', '-pk')


def can_download_change_permission_original(user: User, original: ChangePermissionOriginal) -> bool:
    """Скачивание PDF 9/9а открыто всем с доступом к проекту РВИ (W5-2 п.7)."""
    return can_view_change_permission(user, original.permission)
