"""Документы и версии: загрузка, поиск, ведомость, реестр версий.

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.db.models import Max, Prefetch, Q, QuerySet
from django.db import transaction
from django.utils import timezone
from storage.domain.models import (
    ChangePermission,
    ChangePermissionDocument,
    Company,
    DesignTask,
    Document,
    DocumentCopyIssue,
    DocumentVersion,
    Folder,
    Project,
    RfiTask,
    Section,
    User,
    VERSION_REASON_CHOICES_UI,
    VERSION_REASON_INITIAL,
)
from issues.models import Issue
from issues.services import APPROVAL_BLOCKED_MESSAGE, approval_outcome

from storage.domain.services.common import (
    ALLOWED_UPLOAD_EXTENSIONS,
    _document_row,
    _effective_zone,
    _initial_state_for_folder,
    _states_matching,
    logger,
)
from storage.domain.services.access import get_accessible_documents
from storage.domain.services.document_sheets import (
    register_version_sheets,
    require_registry_filled_for_upload,
)
from storage.domain.services.permissions import (
    check_read_permission,
    check_write_permission,
    check_zone_permission,
)
from storage.domain.services.document_move import (
    _create_changeset_approval,
    _create_changeset_release,
)
from storage.domain.services.change_permission_rules import (
    _get_locked_change_permission_link,
    change_permission_required,
)


# Спринт «UI-аудит»: автоопределение типа документа по расширению файла
# (треб. 3.1): .dwg/.dxf/.pdf → чертёж; .doc/.docx/.xls/.xlsx → отчёт;
# .jpg/.png/.tif → другое. Расширения вне словаря → «other».
DOC_TYPE_BY_EXTENSION = {
    'dwg': 'drawing',
    'dxf': 'drawing',
    'pdf': 'drawing',
    'doc': 'report',
    'docx': 'report',
    'xls': 'report',
    'xlsx': 'report',
    'jpg': 'other',
    'jpeg': 'other',
    'png': 'other',
    'tif': 'other',
    'tiff': 'other',
}


def _max_upload_size() -> int:
    """Действующий лимит размера загружаемого файла.

    Значение читается из пакета ``storage.domain.services`` в момент
    проверки: тесты Sprint 5 подменяют ``storage.domain.services.MAX_UPLOAD_SIZE``
    мок-патчем, и перенос логики в подмодуль не должен отвязывать патч
    от самой проверки (шаг ТД-1).
    """
    from storage.domain import services as services_package

    return services_package.MAX_UPLOAD_SIZE


def _detect_doc_type(filename: str) -> str:
    """Тип документа по расширению файла (треб. 3.1)."""
    extension = (
        filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    )
    return DOC_TYPE_BY_EXTENSION.get(extension, 'other')


def _generate_document_code(
    project: Project,
    section: Section,
    folder: Folder | None,
) -> str:
    """Шифр по ГОСТ Р 21.101 (треб. 2.1).

    Формат: [base_code]-[section.code]-[folder.code]-[порядковый номер].
    base_code берётся из проекта (при пустом — его шифр); составная часть
    папки добавляется только если у папки заполнен код. Порядковый номер —
    двузначный, продолжаем нумерацию внутри (проект, раздел) по префиксу,
    коллизии разрешаем перебором (уникальность в рамках project+section).
    """
    base = (project.base_code or project.code or '').strip()
    kit_code = (folder.code or '').strip() if folder is not None else ''
    if kit_code:
        # Шифр комплекта уже полный ({base}-{mark}1 / {base}-ИОС1.N) — основа префикса.
        # Базовое обозначение встречается в шифре ровно один раз (SPEC 2.0 w0 п.9):
        # если код папки начинается с base, префикс берём от него как есть; иначе
        # дописываем base один раз, а не повторяем его поверх готового шифра.
        if base and kit_code.startswith(f'{base}-'):
            prefix = f'{kit_code}-'
        elif base and kit_code.count(base) == 0:
            prefix = f'{base}-{kit_code}-'
        else:
            prefix = f'{kit_code}-'
    else:
        parts = [part for part in (base, (section.code or '').strip()) if part]
        prefix = '-'.join(parts) + '-' if parts else 'DOC-'
    existing_codes = set(
        Document.objects
        .filter(project=project, section=section, code__startswith=prefix)
        .values_list('code', flat=True)
    )
    number = len(existing_codes) + 1
    while f'{prefix}{number:02d}' in existing_codes:
        number += 1
    return f'{prefix}{number:02d}'


def _validate_version_reason(
    project: Project,
    reason_type: str,
    reason_object,
    reason_text: str,
) -> str:
    """Проверяет причину версии (SPEC 2.0, волна 0, п. 5).

    issue/task/rfi требуют объект-источник того же проекта; other —
    непустой текст. «Исходная версия» (W7, решение владельца 01.12.2026):
    источник и текст не требуются; пригодность только для первой версии
    проверяет upload_document (там видно наличие версий документа).
    Возвращает нормализованный текст причины.
    """
    if reason_type not in dict(VERSION_REASON_CHOICES_UI):
        raise ValueError("Неверный тип причины версии")

    reason_text = (reason_text or '').strip()
    if reason_type == VERSION_REASON_INITIAL:
        if reason_object is not None:
            raise ValueError(
                "Для причины «Исходная версия» ссылка на источник "
                "не заполняется"
            )
        return reason_text
    if reason_type == 'other':
        if reason_object is not None:
            raise ValueError(
                "Для причины «Другое» ссылка на источник не заполняется"
            )
        if not reason_text:
            raise ValueError(
                "Для причины «Другое» заполните текст причины версии"
            )
        return reason_text

    expected_models = {
        'issue': Issue,
        'task': DesignTask,
        'rfi': RfiTask,
    }
    expected = expected_models[reason_type]
    if reason_object is None:
        raise ValueError(
            "Для причины версии укажите источник "
            f"«{dict(VERSION_REASON_CHOICES_UI)[reason_type]}»"
        )
    if not isinstance(reason_object, expected):
        raise ValueError("Источник причины не соответствует выбранному типу")

    if reason_type == 'issue':
        source_project_id = reason_object.document.project_id
    else:
        source_project_id = reason_object.project_id
    if source_project_id != project.pk:
        raise ValueError("Источник причины относится к другому проекту")

    return reason_text


def upload_document(
    user: User,
    project: Project,
    section: Section,
    code: str = '',
    name: str = '',
    doc_type: str = '',
    file=None,
    comment: str = "",
    folder: Folder | None = None,
    skip_ai_index: bool = False,
    skip_section_write_check: bool = False,
    skip_zone_check: bool = False,
    reason_type: str = 'other',
    reason_object=None,
    reason_text: str = '',
    affected_sheets: str = '',
    change_permission: ChangePermission | int | None = None,
    version_sheets: str = '',
    require_sheet_registry: bool = False,
) -> DocumentVersion:
    """Единственная точка создания версий документа.

    - Проверка прав через check_write_permission (кроме skip_section_write_check).
    - Проверка прав по зоне через check_zone_permission.
    - Проверка соответствия section.project == project.
    - Поиск/создание документа.
    - Автоинкремент номера версии.
    - Создание DocumentVersion с file_size и uploaded_by.
    - Обновление current_version и updated_at у документа.
    - Этап 20 (треб. 4): автоиндексация PDF-версии для ИИ-поиска
      (Celery-задача ai_checks.index_project_document) — когда включён
      AI_CHECKS_ENABLED и файл PDF. skip_ai_index=True отключает
      постановку задачи (документы базы знаний индексируются отдельно
      в InternalChunk через ai_checks).
    - UI-аудит (треб. 2.1/3.1): пустой code → генерация шифра по
      ГОСТ Р 21.101; пустой doc_type → определение по расширению файла.
    - SPEC 2.0, волна 0, п. 5: причина версии обязательна. Для
      issue/task/rfi — объект-источник того же проекта, для other —
      непустой reason_text; иначе ValueError. «Исходная версия» (W7) —
      источник и текст не требуются, допускает только документ без
      единой версии.
    - SPEC 2.0, волна 0, п. 8: при выпуске версии создаётся запись
      журнала ChangeSetEntry ('version_release'); affected_sheets —
      необязательный свободный текст «затронутые листы».
    - SPEC 2.0, волна 0, п. 7: новый документ, рождённый сразу в
      утверждённом состоянии (папка PUBLISHED), получает запись
      одобрения ('approval') — итог A, создатель как одобривший.
    - W4-2: повторная загрузка версии в документ на этапе SHARED (итог
      A/B), PUBLISHED или ARCHIVE требует основание — утверждённое РВИ
      с нерасходованным изменением (``change_permission``). При успехе
      версия получает ``change_number`` и ссылку на РВИ, а связь
      расходуется атомарно. Для WIP-документов РВИ не требуется.
    - W7 (решение владельца 01.12.2026): РВИ требуется только согласованным
      документам на этапе «На согласовании» и дальше; ИСХОДНАЯ (первая)
      версия — всегда без РВИ, даже если карточка уже в охвате: версия №1
      не является изменением. Статусы А/В на этапе «В разработке» — допуск
      к подаче на согласование, а не основание изменения.
    - R20-v2 (решение владельца 16.12.2026): заполнение реестра листов при
      загрузке новой версии обязательно там, где реестр ведётся. Гейт
      включается флагом ``require_sheet_registry`` (человеческий путь
      загрузки — вьюха ``DocumentUploadAjaxView``): реестр не требуется для
      «В работе» и для первой версии, требуется для ранее утверждённого
      документа (свой реестр у версии) и для «На согласовании» с пустым общим
      реестром. Названные человеком листы (``version_sheets``) заводятся в
      реестр области версии; вид изменения листа не пишется — это решение
      человека на странице реестра (аудит R20, M-3). Флаг по умолчанию
      выключен: системные и почтовые пути (письмо К10, автосоздание) не
      меняют поведение.
    """
    if not skip_section_write_check and not check_write_permission(user, section):
        raise PermissionDenied("Нет прав на запись в этот раздел")

    # Спринт 5: валидация загружаемых файлов — расширение и размер.
    filename = getattr(file, 'name', '') or ''
    extension = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    if extension not in ALLOWED_UPLOAD_EXTENSIONS:
        raise ValueError(
            f"Формат «{extension or 'без расширения'}» не поддерживается. "
            "Разрешены: " + ', '.join(sorted(ALLOWED_UPLOAD_EXTENSIONS))
        )
    file_size = getattr(file, 'size', 0) or 0
    if file_size <= 0:
        raise ValueError("Файл пустой")
    max_upload_size = _max_upload_size()
    if file_size > max_upload_size:
        raise ValueError(
            f"Файл больше {max_upload_size // (1024 * 1024)} МБ — "
            "разбейте его или загрузите через обмен файлами"
        )

    if section.project != project:
        raise ValueError("Раздел не относится к указанному проекту")

    reason_text = _validate_version_reason(
        project,
        reason_type,
        reason_object,
        reason_text,
    )

    # Треб. 2.1: явный шифр от пользователя имеет приоритет; пустой —
    # генерируем по ГОСТ Р 21.101.
    code = (code or '').strip()
    if not code:
        code = _generate_document_code(project, section, folder)

    # Треб. 3.1: тип не указан — определяем по расширению файла.
    doc_type = (doc_type or '').strip()
    if not doc_type:
        doc_type = _detect_doc_type(filename)

    # Проверяем текущую зону документа (если документ уже существует и имеет папку)
    existing_doc = Document.objects.filter(
        project=project,
        section=section,
        code=code,
    ).select_related('folder').first()
    if existing_doc is not None:
        if existing_doc.is_annulled:
            raise PermissionDenied(
                "Документ аннулирован — загрузка новых версий запрещена"
            )
        existing_zone = _effective_zone(existing_doc)
        # W4-2: архивация больше не является безоговорочным запретом.
        # Без утверждённого РВИ загрузка отклоняется сообщением об
        # основании; с РВИ — разрешена (админ), связь расходуется.
        # P-3: проверка уважает skip_zone_check — как и проверка целевой
        # папки ниже (системные пути: RFI, регистрация из письма К10).
        if not skip_zone_check and not check_zone_permission(
            user, existing_doc.folder, section, zone=existing_zone
        ):
            zone_name = (
                existing_doc.folder.get_zone_display()
                if existing_doc.folder is not None
                else dict(Folder.ZONE_CHOICES).get(existing_zone, existing_zone)
            )
            raise PermissionDenied(
                f"Нет прав на запись на текущем этапе «{zone_name}»"
            )

    if folder is not None:
        if folder.project_id != project.pk:
            raise ValueError("Папка относится к другому проекту")
        if folder.is_deleted:
            raise ValueError("Нельзя загрузить файл в удалённую папку")
        if folder.section_id is not None and folder.section_id != section.pk:
            raise ValueError("Папка относится к другому разделу")

        # Проверка прав по целевой зоне
        if not skip_zone_check and not check_zone_permission(user, folder, section):
            zone_name = folder.get_zone_display()
            raise PermissionDenied(
                f"Нет прав на запись на этапе «{zone_name}»"
            )

    # Валидация doc_type
    if doc_type not in dict(Document.DOC_TYPE_CHOICES):
        raise ValueError("Неверный тип документа")

    # Блокируем транзакцией, чтобы избежать гонок версий и потерянных обновлений
    with transaction.atomic():
        # Получаем или создаём документ
        doc, created = Document.objects.select_for_update().get_or_create(
            project=project,
            section=section,
            code=code,
            defaults={
                'name': name,
                'doc_type': doc_type,
                'state': _initial_state_for_folder(folder),
                'folder': folder,
                'created_by': user,
            },
        )
        if not created:
            # Обновляем поля, если документ уже существует.
            # Этап жизненного цикла при повторной загрузке не меняется:
            # переходы этапов — только transition_document_zone
            # (правило о независимости размещения и этапа).
            doc.name = name
            doc.doc_type = doc_type
            doc.save(update_fields=['name', 'doc_type', 'updated_at'])
            # Самостоятельная валидация публикуемого содержимого: даже без
            # смены этапа новая версия не должна попадать в PUBLISHED при
            # итоге C (блокирующие замечания). Это не переход этапа, а
            # запрет загрузки в опубликованную папку.
            if (
                folder is not None
                and folder.zone == 'PUBLISHED'
                and approval_outcome(doc) == 'C'
            ):
                raise ValueError(APPROVAL_BLOCKED_MESSAGE)

        # W7 (решение владельца 01.12.2026): «Исходная версия» — причина
        # первой версии. Документ уже имеет версии (код совпал с
        # существующей карточкой) — причина отклоняется: выпуск версии
        # есть изменение, и его причина — другая.
        if reason_type == VERSION_REASON_INITIAL:
            has_previous_version = (
                doc.current_version_id is not None
                or DocumentVersion.objects.filter(document=doc).exists()
            )
            if has_previous_version:
                raise ValueError(
                    "Причина «Исходная версия» подходит только первой "
                    "версии документа — у документа уже есть версии, "
                    "выберите причину изменения"
                )

        # W4-2: основание изменения для документа в охвате РВИ. Связь
        # блокируется select_for_update внутри той же транзакции, что и
        # создание версии: две параллельные загрузки не израсходуют одно
        # изменение дважды.
        change_link = None
        if not created:
            # W7 (решение владельца 01.12.2026): РВИ — основание ИЗМЕНЕНИЯ.
            # Первая версия документа изменением не является: пока у
            # документа нет ни одной версии, РВИ не требуется — даже если
            # карточка уже стоит в охвате (этап «На согласовании»/
            # «Опубликован»/«Архив», совпавший шифр, корзина). Охват по
            # этапе не меняется (Спека 3.7): на «В разработке» РВИ не
            # требуется никогда, включая итог А/В — это допуск к подаче,
            # а не основание изменения.
            has_previous_version = (
                doc.current_version_id is not None
                or DocumentVersion.objects.filter(document=doc).exists()
            )
            if has_previous_version and change_permission_required(doc):
                change_link, consume = _get_locked_change_permission_link(
                    doc,
                    change_permission,
                    allow_unarchive_reuse=True,
                )
                if consume:
                    change_link.applied_at = timezone.now()
                    change_link.applied_action = (
                        ChangePermissionDocument.APPLIED_BY_VERSION
                    )
                    change_link.save(update_fields=[
                        'applied_at', 'applied_action',
                    ])
            elif change_permission is not None:
                # W4-2: документ вне охвата РВИ правится свободно — РВИ не
                # требуется и не расходуется. Исключение — переиспользование
                # связи, уже израсходованной выводом из архива: версия
                # получает номер изменения того же РВИ без повторного расхода
                # (семантика W4-2, точка «загрузка версии»). Путь
                # переиспользования обязан жить здесь: он допустим ТОЛЬКО
                # при applied_action == APPLIED_BY_UNARCHIVE; при поданном
                # change_permission вне охвата и без такой связи — явная
                # ошибка, а не молчаливое игнорирование.
                permission_id = (
                    change_permission.pk
                    if isinstance(change_permission, ChangePermission)
                    else change_permission
                )
                candidate = (
                    ChangePermissionDocument.objects
                    .select_for_update()
                    .select_related('permission')
                    .filter(
                        document=doc,
                        permission_id=permission_id,
                        permission__status=ChangePermission.STATUS_APPROVED,
                        applied_at__isnull=False,
                        applied_action=(
                            ChangePermissionDocument.APPLIED_BY_UNARCHIVE
                        ),
                    )
                    .first()
                )
                if candidate is not None:
                    change_link = candidate
                else:
                    raise ValueError(
                        "РВИ не требуется для документа в текущем состоянии"
                    )

        # Вычисляем следующую версию
        max_number = DocumentVersion.objects.filter(document=doc).aggregate(Max('version_number'))['version_number__max']
        next_version = (max_number or 0) + 1

        # R20-v2 (решение владельца 16.12.2026): реестр листов при загрузке
        # новой версии заполняется обязательно — но только там, где он
        # ведётся. Отказ приходит до создания версии: незаполненный реестр
        # не оставляет после себя полу-версию.
        sheets_text = ''
        if require_sheet_registry:
            sheets_text = require_registry_filled_for_upload(
                doc, next_version, version_sheets,
            )

        # Создаем DocumentVersion
        version = DocumentVersion.objects.create(
            document=doc,
            version_number=next_version,
            file=file,
            file_size=file.size,
            uploaded_by=user,
            comment=comment,
            reason_type=reason_type,
            content_type=(
                ContentType.objects.get_for_model(reason_object)
                if reason_object is not None
                else None
            ),
            object_id=reason_object.pk if reason_object is not None else None,
            reason_text=reason_text,
            change_permission=(
                change_link.permission if change_link is not None else None
            ),
            change_number=(
                change_link.change_number if change_link is not None else None
            ),
        )
        _create_changeset_release(version, user, affected_sheets)

        # R20-v2: названные человеком листы новой версии попадают в реестр
        # области версии. Вид изменения листа здесь не пишется — это решение
        # человека на странице реестра (аудит R20, M-3).
        if sheets_text:
            register_version_sheets(version, sheets_text)

        # Обновляем документ: текущая версия и отметка времени
        doc.current_version = version
        doc.updated_at = timezone.now()
        doc.save(update_fields=['current_version', 'updated_at'])

        # W5-2: возврат архивного документа в Архив новой версией (статус А)
        # автоматически закрывает открытые выдачи копий по документу —
        # без ручной операции «Отметить возврат». Согласование цикла не
        # меняется: только автозакрытие выдач.
        if (
            not created
            and doc.state == Document.STATE_ARCHIVED
            and approval_outcome(doc) == 'A'
        ):
            DocumentCopyIssue.objects.filter(
                document=doc,
                returned_at__isnull=True,
            ).update(returned_at=timezone.now())

        # SPEC 2.0 w0 п. 7 (решение владельца): «рождение» документа сразу в
        # утверждённом состоянии легально (запись в PUBLISHED — только админ).
        # Одобрение фиксируется после появления текущей версии: у нового
        # документа замечаний нет — итог A.
        if created and doc.state == Document.STATE_APPROVED:
            _create_changeset_approval(doc, user)

    # Этап 20 (треб. 4): после фиксации версии — автоиндексация PDF для
    # ИИ-поиска. Ленивый импорт задачи (домен storage не зависит от
    # ai_checks на уровне модуля); в dev/тестах Celery eager, в проде —
    # воркер. Сбой постановки не должен ронять загрузку документа.
    if (
        not skip_ai_index
        and getattr(settings, 'AI_CHECKS_ENABLED', False)
        and filename.lower().endswith('.pdf')
    ):
        try:
            from ai_checks.tasks import index_project_document_task

            index_project_document_task.delay(version.pk)
        except Exception:  # noqa: BLE001 — загрузка важнее индексации
            logger.exception(
                'Не удалось поставить задачу индексации версии %s',
                version.pk,
            )

    return version


def generate_vedomost(project: Project, section=None, *, company: Company, user: User | None = None) -> list:
    """Формирует список словарей для ведомости документов.

    Проект обязан принадлежать переданной компании — это защита от
    межтенантного доступа. Если передан user, документы дополнительно
    фильтруются через get_accessible_documents() с учётом роли
    (contractor видит только allowed_sections).
    """
    if project.company_id != company.pk:
        raise PermissionDenied("Нет прав на просмотр ведомости этого проекта")

    if user is not None:
        qs = get_accessible_documents(user)
    else:
        qs = Document.objects.filter(is_deleted=False)

    qs = qs.filter(project=project).select_related(
        'current_version',
        'current_version__uploaded_by',
        'created_by',
    ).order_by('section__order', 'code')

    if section is not None:
        qs = qs.filter(section=section)

    return [_document_row(doc) for doc in qs]


def get_document_versions(user: User, document: Document | int) -> QuerySet[DocumentVersion]:
    """Список версий документа, доступных на чтение.

    Проверка доступа — через check_read_permission(). current_version
    не изменяется. Для обратной совместимости принимает и pk документа.
    """
    if not isinstance(document, Document):
        document = Document.objects.get(pk=document)
    if not check_read_permission(user, document):
        raise PermissionDenied("Нет прав на чтение документа")
    return (
        document.versions.select_related('uploaded_by')
        .order_by('-version_number')
    )


def get_document_version_for_view(
    user: User,
    document: Document,
    version_id: int | None,
) -> DocumentVersion:
    """Возвращает версию документа для просмотра с проверкой доступа.

    version_id is None → document.current_version.
    version_id задан → версия обязана принадлежать ЭТОМУ документу
    (защита от IDOR), иначе DocumentVersion.DoesNotExist.
    ValueError возникает только при version_id is None и отсутствии
    current_version; при переданном version_id отсутствующая/чужая
    версия даёт DocumentVersion.DoesNotExist.
    current_version не изменяется.
    """
    if not check_read_permission(user, document):
        raise PermissionDenied("Нет прав на чтение документа")

    if version_id is None:
        version = document.current_version
        if version is None:
            raise ValueError("У документа нет текущей версии")
        return version

    try:
        return document.versions.select_related('uploaded_by').get(pk=version_id)
    except DocumentVersion.DoesNotExist:
        raise DocumentVersion.DoesNotExist(
            "Версия не принадлежит указанному документу"
        ) from None


def search_documents(
    user: User,
    project: Project,
    query: str = "",
    section: Section | None = None,
    doc_type: str | None = None,
    status: str | None = None,
) -> list[Document]:
    """Поиск документов проекта по метаданным с учётом прав пользователя.

    Ищет по шифру, названию и комментариям версий. Пустой query не сужает
    выборку: применяются только переданные фильтры.
    """
    queryset = get_accessible_documents(user).filter(project=project)

    query = (query or "").strip()
    if query:
        queryset = queryset.filter(
            Q(code__icontains=query)
            | Q(name__icontains=query)
            | Q(versions__comment__icontains=query)
        ).distinct()

    if section is not None:
        queryset = queryset.filter(section=section)
    if doc_type:
        queryset = queryset.filter(doc_type=doc_type)
    if status:
        queryset = queryset.filter(state__in=_states_matching(status=status))

    return list(
        queryset.select_related(
            'section',
            'current_version',
            'current_version__uploaded_by',
        )
        .prefetch_related(
            Prefetch(
                'versions',
                queryset=DocumentVersion.objects.order_by('-version_number'),
            )
        )
        .order_by('section__order', 'code')
    )
