"""Предъявляемый комплект и контроль готовности (R2, R3, спека 4.0, §2.2).

Публичный API пакета Ф0.2:

- сборка и правка состава — ``create_increment``, ``add_item``,
  ``remove_item``, ``delete_draft_increment`` (только «Черновик»);
- контроль готовности — ``set_dod_item``, ``require_dod_complete``,
  ``mark_ready``; «Готов» недостижим в обход гейта, потому что статус
  комплекта меняется только сервисом (модель отклоняет прямую смену);
- просмотр — ``increment_items``, ``increment_issues``,
  ``increment_progress``, ``list_wave_increments``.

Состав ссылается на версии документов (``IncrementItem`` →
``DocumentVersion``, PROTECT), копий файлов нет: загрузка новой версии
документа не меняет уже собранный комплект (правило 0.3.2).

Права (спека §2.2): собирает комплекты и закрывает «Готов» ГИП проекта
или администратор; пункты гейта закрываются по виду пункта (матрица
``can_close_dod_item``); заказчик комплектов не видит вовсе.
"""

import logging

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Count, Max, Q
from django.utils import timezone

from storage.domain.models import DocumentVersion, Project, Section, User
from storage.domain.services import get_accessible_projects
from issues.models import Issue
from issues.services import ACTIVE_ISSUE_STATUSES

from waves.domain import dod
from waves.domain.increment_registry import (
    external_id_taken,
    register_increment,
)
from waves.domain.models import (
    DoDItem,
    DoDKind,
    Increment,
    IncrementItem,
    IncrementStatusLog,
    Wave,
    increment_external_id,
    increment_number_high_water,
)
from waves.domain.services import (
    can_manage_cycles,
    can_view_cycles,
)

logger = logging.getLogger(__name__)

# Подписи и Bootstrap-классы статус-чипов комплекта (UI-подсказка, не права).
INCREMENT_STATUS_BADGES = {
    Increment.Status.DRAFT: 'text-bg-secondary',
    Increment.Status.READY: 'text-bg-primary',
    Increment.Status.PRESENTED: 'text-bg-info',
    Increment.Status.ACCEPTED: 'text-bg-success',
    Increment.Status.ACCEPTED_WITH_REMARKS: 'text-bg-warning',
    Increment.Status.REJECTED: 'text-bg-danger',
}

# Тексты отказов.
SINGLE_DRAFT_ERROR = (
    'Изменять состав можно только у комплекта в статусе «Черновик»'
)
GATE_FROZEN_ERROR = (
    'Пункты контроля готовности меняются только у комплекта в статусе '
    '«Черновик»'
)
MANAGE_INCREMENTS_ERROR = (
    'Собирать комплекты и переводить их в «Готов» может ГИП проекта '
    'или администратор'
)
EMPTY_COMPOSITION_ERROR = (
    'В комплекте нет ни одной версии документа — добавьте состав'
)

# Роли, закрывающие пункт гейта, — по виду пункта (спека §3).
_DOD_KIND_ROLE_LABELS = {
    DoDKind.NORMOCONTROL: 'нормоконтроль',
    DoDKind.INTERNAL_CHECK: 'проверяющий',
    DoDKind.GIP_SIGN: 'ГИП проекта',
    DoDKind.SECTION_READINESS: 'руководитель группы этого раздела',
    DoDKind.COMPLETENESS: 'проверяющий, нормоконтроль, ГИП или администратор',
    DoDKind.XML_CHECK: 'проверяющий, нормоконтроль, ГИП или администратор',
    DoDKind.CUSTOM: 'проверяющий, нормоконтроль, ГИП или администратор',
}


# =====================================================================
# Предикаты прав
# =====================================================================


def _profile(user):
    return getattr(user, 'userprofile', None)


def _role(user) -> str | None:
    profile = _profile(user)
    return profile.role if profile is not None else None


def _is_admin(user) -> bool:
    """Администратор: технический суперпользователь или роль ``admin``."""
    if user is None or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return _role(user) == 'admin'


def _has_project_access(user: User, project: Project) -> bool:
    if project is None:
        return False
    return get_accessible_projects(user).filter(pk=project.pk).exists()


def _is_project_gip(user: User, project: Project) -> bool:
    """ГИП именно этого проекта (членство с ролью gip), без обходов.

    Подпись ГИПа в контроле готовности — его личная подпись, поэтому
    роли admin/superuser здесь не подставляются: администратор
    закрывает пункты видов «Комплектность», «XML-проверка», «особый» и
    «Готовность раздела», но не подпись ГИПа (матрица спеки §3).
    """
    if user is None or not user.is_authenticated or project is None:
        return False
    return project.memberships.filter(
        user=user, role_in_project='gip',
    ).exists()


def can_view_increments(user: User, project: Project) -> bool:
    """Комплекты видят участники проекта, кроме заказчика (спека §5)."""
    return can_view_cycles(user, project)


def can_manage_increments(user: User, project: Project) -> bool:
    """Сборка комплекта и переход «Готов»: ГИП проекта или админ."""
    return can_manage_cycles(user, project)


def _ensure_can_manage(user: User, project: Project) -> None:
    if not can_manage_increments(user, project):
        raise PermissionDenied(MANAGE_INCREMENTS_ERROR)


def close_dod_item_permission_error(dod_item: DoDItem) -> str:
    """Текст отказа «Пункт закрывается ролью: …» (спека §4)."""
    label = _DOD_KIND_ROLE_LABELS.get(dod_item.kind, 'проверяющий или ГИП')
    return f'Пункт закрывается ролью: {label}'


def close_dod_item_rights(user: User, project: Project) -> dict:
    """Предрасчёт прав для пунктов гейта — по одному разу на запрос.

    ``can_close_dod_item`` сам по себе ходит в БД за доступом к проекту,
    правом просмотра комплектов, членством ГИПа и назначениями
    руководителя группы. В карточке комплекта он вызывается на каждый
    пункт (7–10 пунктов гейта), т.е. давал ~20 запросов на карточку.
    Вьюха считает права один раз и передаёт результат в предикат —
    матрица прав при этом не меняется, меняется только число запросов.
    """
    rights = {
        'role': None,
        'is_admin': False,
        'is_project_gip': False,
        'can_manage': False,
        'has_access': False,
        'can_view': False,
        'leader_section_ids': frozenset(),
    }
    if user is None or not user.is_authenticated or project is None:
        return rights
    rights.update(
        role=_role(user),
        is_admin=_is_admin(user),
        is_project_gip=_is_project_gip(user, project),
        can_manage=can_manage_increments(user, project),
        has_access=_has_project_access(user, project),
        can_view=can_view_increments(user, project),
    )
    if rights['role'] == 'group_leader':
        from storage.domain.models import SectionAssignment

        rights['leader_section_ids'] = frozenset(
            SectionAssignment.objects.filter(
                user=user, section__project=project,
            ).values_list('section_id', flat=True)
        )
    return rights


def can_close_dod_item(
    user: User,
    dod_item: DoDItem,
    rights: dict | None = None,
) -> bool:
    """Может ли пользователь закрыть пункт гейта — по виду пункта.

    Матрица (спека §3): normocontrol → нормоконтроль; internal_check →
    проверяющий; gip_sign → ГИП проекта; section_readiness →
    руководитель группы этого раздела (или ГИП/админ); completeness,
    xml_check, custom → проверяющий/нормоконтроль/ГИП/админ.

    ``rights`` — предрасчитанный результат ``close_dod_item_rights``
    (карточка комплекта считает его один раз на все пункты). Без него
    права считаются здесь же — цикл «запрос на пункт» остаётся только
    у единичных вызовов (``set_dod_item``).
    """
    if user is None or not user.is_authenticated or dod_item is None:
        return False
    increment = dod_item.increment
    if rights is None:
        rights = close_dod_item_rights(user, increment.project)
    if not rights['has_access']:
        return False
    if not rights['can_view']:
        return False

    kind = dod_item.kind
    role = rights['role']
    if kind == DoDKind.NORMOCONTROL:
        return role == 'normocontrol'
    if kind == DoDKind.INTERNAL_CHECK:
        return role == 'checker'
    if kind == DoDKind.GIP_SIGN:
        return rights['is_project_gip']
    if kind == DoDKind.SECTION_READINESS:
        if rights['can_manage']:
            return True
        return dod_item.section_id in rights['leader_section_ids']
    # completeness, xml_check, custom
    if rights['is_admin']:
        return True
    if role in ('normocontrol', 'checker'):
        return True
    if role == 'gip':
        return rights['is_project_gip']
    return False


# =====================================================================
# Чтение
# =====================================================================


def list_wave_increments(wave):
    """Комплекты цикла для блока «Комплекты»: прогресс без N+1.

    ``dod_done``/``dod_total`` считаются одним аннотированным запросом
    (``distinct`` — из-за двух счётчиков в одном JOIN), ``items_count``
    — состав. Сортировка — номер комплекта.
    """
    return (
        Increment.objects.filter(wave=wave)
        .select_related('wave', 'created_by')
        .annotate(
            items_count=Count('items', distinct=True),
            dod_total=Count('dod_items', distinct=True),
            dod_done=Count(
                'dod_items', filter=Q(dod_items__is_done=True), distinct=True,
            ),
        )
        .order_by('number')
    )


def increment_items(increment: Increment):
    """Состав комплекта для карточки (таблица документ/версия/дата)."""
    return (
        increment.items
        .select_related(
            'document_version__document__section',
            'document_version__uploaded_by',
        )
        .order_by('document_version__document__section__order',
                  'document_version__document__code',
                  'document_version__version_number')
    )


def increment_dod_items(increment: Increment):
    """Пункты гейта комплекта по порядку."""
    return increment.dod_items.select_related('section', 'done_by').order_by(
        'order', 'pk',
    )


def increment_progress(increment: Increment) -> tuple[int, int]:
    """Прогресс «закрыто/всего» по пунктам гейта (для «3/7» в UI)."""
    totals = increment.dod_items.aggregate(
        total=Count('pk'),
        done=Count('pk', filter=Q(is_done=True)),
    )
    return totals['done'] or 0, totals['total'] or 0


def open_required_dod_items(increment: Increment):
    """Незакрытые обязательные пункты — блокируют переход «Готов»."""
    return increment.dod_items.filter(is_required=True, is_done=False).order_by(
        'order', 'pk',
    )


def _plural_item(count: int) -> str:
    """Согласование слова «пункт» с числом (1 пункт, 2 пункта, 5 пунктов)."""
    if count % 10 == 1 and count % 100 != 11:
        return 'пункт'
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return 'пункта'
    return 'пунктов'


def dod_incomplete_error(count: int) -> str:
    """Текст отказа «Контроль готовности не закрыт: N пунктов» (спека §4)."""
    return f'Контроль готовности не закрыт: {count} {_plural_item(count)}'


def require_dod_complete(increment: Increment) -> None:
    """Гейт готовности: незакрытые обязательные пункты → ``ValueError``.

    Единственная точка проверки перехода «Готов»: текст отказа
    «Контроль готовности не закрыт: N пунктов» (спека §4).
    """
    count = open_required_dod_items(increment).count()
    if count:
        raise ValueError(dod_incomplete_error(count))


def increment_issues(increment: Increment):
    """Открытые замечания документов состава (R8-часть 1, только чтение).

    Замечания комплекта = замечания его документов: выборка идёт по
    документам версий состава, модель ``Issue`` не меняется.
    """
    document_ids = increment.items.values('document_version__document_id')
    return (
        Issue.objects.filter(
            document_id__in=document_ids,
            status__in=ACTIVE_ISSUE_STATUSES,
        )
        .select_related('document', 'document__section', 'version', 'author',
                        'assignee')
        .order_by('document__section__order', 'document__code', 'created_at')
    )


# =====================================================================
# Сборка комплекта
# =====================================================================


def _allocate_increment_number(project: Project) -> int:
    """Номер комплекта: ``max(счётчик, max(number)) + 1`` под блокировкой проекта.

    Блокировка строки проекта сериализует выдачу номеров, как в
    ``waves.domain.services._allocate_wave_number``. Вызывать только
    внутри ``transaction.atomic()``.

    **Номер не переиспользуется** (§1.2): присвоенный ``external_id``
    «неизменяем и не переиспользуется», а ``external_id`` комплекта —
    производная номера (``inc:{project_code}:{number}``). Держат это два
    независимых механизма, поэтому оба учтены при выдаче:

    1. **монотонный счётчик проекта** (``IncrementNumberSequence``) — хранит
       наибольший выданный номер и растёт на любой вставке комплекта, включая
       заведённые в обход сервиса; удаление комплекта его не откатывает
       (правка K-1 — до неё ``max(number) + 1`` отдавал номер удалённого
       черновика заново);
    2. **занятость в реестре** (``external_id_taken``) — номера, чья строка
       ``spine_external_id`` осталась историей удалённого комплекта. Шаг
       оставлен как страховка для данных, попавших в базу до появления
       счётчика.

    Сам номер занимается не здесь, а в ``Increment.save()``
    (``reserve_increment_identity``, правки H-1/H-2): там же проверяется
    занятость номера, и там же номер уходит в счётчик под тем же порядком
    блокировок «проект → счётчик». Двойное занятие здесь было бы вторым
    источником истины и расходилось бы с отказом при явном номере.

    Пропуски номеров («1, 3») — штатное следствие: реестр §7.2 отверг бы
    перевешивание уже связанной строки на другой объект.
    """
    Project.objects.select_for_update().filter(pk=project.pk).exists()
    last_number = (
        Increment.objects.filter(project=project).aggregate(
            last=Max('number'),
        )['last']
        or 0
    )
    candidate = max(increment_number_high_water(project), last_number) + 1
    while external_id_taken(project, candidate):
        candidate += 1
    return candidate

def _load_versions(project: Project, version_ids) -> list[DocumentVersion]:
    """Версии состава: того же проекта, документа не в корзине, без дублей."""
    ids = []
    for version_id in version_ids or ():
        try:
            value = int(version_id)
        except (TypeError, ValueError) as exc:
            raise ValueError('Некорректная версия документа в составе') from exc
        if value not in ids:
            ids.append(value)
    if not ids:
        raise ValueError('Добавьте в комплект хотя бы одну версию документа')

    versions = list(
        DocumentVersion.objects.filter(
            pk__in=ids,
            document__project=project,
            document__is_deleted=False,
        ).select_related('document__section')
    )
    if len(versions) != len(ids):
        raise ValueError(
            'Версии документов должны принадлежать проекту комплекта и '
            'не быть в корзине'
        )
    by_pk = {version.pk: version for version in versions}
    return [by_pk[version_id] for version_id in ids]


def _composition_sections(increment: Increment) -> list[Section]:
    """Разделы документов состава — по одному пункту готовности на раздел."""
    return list(
        Section.objects.filter(
            documents__versions__increment_items__increment=increment,
        )
        .distinct()
        .order_by('order', 'code')
    )


def _sync_section_readiness(increment: Increment, company=None) -> None:
    """Собрать пункты «Готовность раздела» по составу комплекта.

    Состав мог измениться (добавили или убрали версию документа):
    пункт готовности заводится на каждый раздел состава и снимается с
    разделов, которых в составе не осталось. Уже закрытые пункты
    сохраняются — пересобираются только набор и подписи новых.
    M-1 (аудит 2026-12-20): подписи берутся из активного шаблона
    КОМПАНИИ комплекта (``company``), иначе из системного.
    """
    sections = _composition_sections(increment)
    section_ids = {section.pk for section in sections}
    existing = {
        item.section_id: item
        for item in increment.dod_items.filter(kind=DoDKind.SECTION_READINESS)
    }
    stale = [
        item.pk for section_id, item in existing.items()
        if section_id not in section_ids
    ]
    if stale:
        increment.dod_items.filter(pk__in=stale).delete()

    missing = [s for s in sections if s.pk not in existing]
    if not missing:
        return
    template = dod.get_active_template(company)
    template_items = dod.template_section_items(template) if template else {}
    last_order = (
        increment.dod_items.aggregate(last=Max('order'))['last'] or 0
    )
    DoDItem.objects.bulk_create(
        DoDItem(
            increment=increment,
            label=(
                template_items[section.pk].label
                if section.pk in template_items
                else dod.section_label(section)
            ),
            kind=DoDKind.SECTION_READINESS,
            section=section,
            order=last_order + offset,
            is_required=(
                template_items[section.pk].is_required
                if section.pk in template_items
                else True
            ),
        )
        for offset, section in enumerate(missing, start=1)
    )


def _build_dod_snapshot(increment: Increment, company=None) -> None:
    """Снимок гейта из активного шаблона + пункты готовности разделов.

    Пункты «Готовность раздела» из шаблона не копируются как есть: они
    разворачиваются по разделам фактического состава (спека §2.2,
    сценарий ГИПа), подпись и обязательность берутся из шаблона, если
    раздел там заведён.
    M-1 (аудит 2026-12-20): активный шаблон — компании комплекта.
    """
    template = dod.require_active_template(company)
    items = [
        item for item in dod.template_items(template)
        if item.kind != DoDKind.SECTION_READINESS
    ]
    DoDItem.objects.bulk_create(
        DoDItem(
            increment=increment,
            label=item.label,
            kind=item.kind,
            section=None,
            order=index,
            is_required=item.is_required,
        )
        for index, item in enumerate(items, start=1)
    )
    _sync_section_readiness(increment)


def create_increment(
    user: User,
    project: Project,
    wave,
    name: str,
    version_ids,
) -> Increment:
    """Сборка комплекта из существующих версий документов (спека §4).

    Инварианты: ГИП проекта или админ; цикл того же проекта и в статусе
    «Планируется»/«В работе»; версии — того же проекта; номер = max+1;
    чек-лист гейта — снимок активного шаблона плюс пункт «Готовность
    раздела» на каждый раздел состава.
    """
    if project is None:
        raise ValueError('Проект не найден')
    _ensure_can_manage(user, project)
    if wave is None:
        raise ValueError('Укажите цикл комплекта')
    if wave.project_id != project.pk:
        raise ValueError('Цикл должен принадлежать проекту комплекта')
    if wave.status not in (Wave.Status.PLANNED, Wave.Status.IN_PROGRESS):
        raise ValueError(
            'Собрать комплект можно только в цикле в статусе '
            '«Планируется» или «В работе»'
        )
    cleaned_name = (name or '').strip()
    if not cleaned_name:
        raise ValueError('Название комплекта обязательно')
    if len(cleaned_name) > 255:
        raise ValueError('Название комплекта не должно превышать 255 символов')
    versions = _load_versions(project, version_ids)
    # Активный шаблон проверяем до создания записи: без него чек-листа нет.
    # М-1 (аудит 2026-12-20): активный шаблон — компании проекта.
    dod.require_active_template(project.company)

    with transaction.atomic():
        number = _allocate_increment_number(project)
        increment = Increment.objects.create(
            project=project,
            wave=wave,
            number=number,
            name=cleaned_name,
            status=Increment.Status.DRAFT,
            # К3-6 (ред. 2.6): идентификатор присваивает СОД при создании —
            # без него ГИП отклоняет весь снимок К3 (§4).
            external_id=increment_external_id(project.code, number),
            created_by=user,
        )
        IncrementItem.objects.bulk_create(
            IncrementItem(increment=increment, document_version=version)
            for version in versions
        )
        _build_dod_snapshot(increment, project.company)
        # §7.2: реестр — источник истины о соответствии. В той же транзакции.
        register_increment(increment)
    logger.info(
        "create_increment: user=%s increment=%s project=%s wave=%s items=%s "
        "external_id=%s",
        user.pk, increment.pk, project.code, wave.pk, len(versions),
        increment.external_id,
    )
    return increment


def add_item(
    user: User,
    increment: Increment,
    document_version: DocumentVersion,
    comment: str = '',
) -> IncrementItem:
    """Добавление версии в состав — только в «Черновике» (спека §4)."""
    _ensure_can_manage(user, increment.project)
    if increment.status != Increment.Status.DRAFT:
        raise ValueError(SINGLE_DRAFT_ERROR)
    if document_version is None:
        raise ValueError('Укажите версию документа')
    if document_version.document.project_id != increment.project_id:
        raise ValueError('Версия документа должна принадлежать проекту комплекта')
    if document_version.document.is_deleted:
        raise ValueError('Документ в корзине — добавьте действующий документ')

    with transaction.atomic():
        try:
            with transaction.atomic():
                item = IncrementItem.objects.create(
                    increment=increment,
                    document_version=document_version,
                    comment=(comment or '').strip()[:255],
                )
        except IntegrityError as exc:
            raise ValueError('Эта версия уже входит в комплект') from exc
        _sync_section_readiness(increment, increment.project.company)
    logger.info(
        "add_item: user=%s increment=%s version=%s",
        user.pk, increment.pk, document_version.pk,
    )
    return item


def remove_item(
    user: User,
    increment: Increment,
    document_version: DocumentVersion,
) -> bool:
    """Удаление версии из состава — только в «Черновике».

    Пересобирает пункты «Готовность раздела»: раздел, документов
    которого в составе не осталось, теряет свой пункт гейта.
    """
    _ensure_can_manage(user, increment.project)
    if increment.status != Increment.Status.DRAFT:
        raise ValueError(SINGLE_DRAFT_ERROR)
    if document_version is None:
        raise ValueError('Укажите версию документа')

    with transaction.atomic():
        deleted, _ = increment.items.filter(
            document_version=document_version,
        ).delete()
        if not deleted:
            raise ValueError('Эта версия не входит в комплект')
        _sync_section_readiness(increment, increment.project.company)
    logger.info(
        "remove_item: user=%s increment=%s version=%s",
        user.pk, increment.pk, document_version.pk,
    )
    return True


# =====================================================================
# Контроль готовности и переход «Готов»
# =====================================================================


def set_dod_item(user: User, dod_item: DoDItem, comment: str = '') -> DoDItem:
    """Закрыть или снять пункт гейта (матрица прав по виду пункта).

    Спека §4 отдаёт сюда и закрытие, и снятие: сервис переключает
    пункт. Пункты гейта меняются только у «Черновика» — после «Готов»
    гейт зафиксирован (инвариант сервиса). Отказ без права —
    ``ValueError('Пункт закрывается ролью: …')`` (спека §4).
    """
    if dod_item is None:
        raise ValueError('Пункт контроля готовности не найден')
    increment = dod_item.increment
    if not can_close_dod_item(user, dod_item):
        raise ValueError(close_dod_item_permission_error(dod_item))
    if increment.status != Increment.Status.DRAFT:
        raise ValueError(GATE_FROZEN_ERROR)

    was_done = dod_item.is_done
    with transaction.atomic():
        dod_item.is_done = not was_done
        dod_item.done_by = None if was_done else user
        dod_item.done_at = None if was_done else timezone.now()
        dod_item.comment = (comment or '').strip()
        dod_item.save(update_fields=[
            'is_done', 'done_by', 'done_at', 'comment',
        ])
    logger.info(
        "set_dod_item: user=%s increment=%s item=%s done=%s",
        user.pk, increment.pk, dod_item.pk, dod_item.is_done,
    )
    return dod_item


def mark_ready(user: User, increment: Increment) -> Increment:
    """Переход «Черновик» → «Готов» — только при закрытом гейте.

    Единственный путь к статусу «Готов»: ``require_dod_complete``
    проверяется здесь, а прямая смена статуса отклоняется моделью.
    Проверки идут под блокировкой строки комплекта: параллельное закрытие
    пункта гейта не может проскочить между проверкой и записью статуса.
    """
    _ensure_can_manage(user, increment.project)
    if increment.status != Increment.Status.DRAFT:
        raise ValueError(
            'В статус «Готов» переводится только комплект в статусе «Черновик»'
        )

    with transaction.atomic():
        locked = (
            Increment.objects.select_for_update()
            .filter(pk=increment.pk)
            .first()
        )
        if locked is None:
            raise ValueError('Комплект не найден')
        if locked.status != Increment.Status.DRAFT:
            raise ValueError(
                'В статус «Готов» переводится только комплект в статусе '
                '«Черновик»'
            )
        if not locked.items.exists():
            raise ValueError(EMPTY_COMPOSITION_ERROR)
        require_dod_complete(locked)

        old_status = locked.status
        locked.status = Increment.Status.READY
        locked.save(
            update_fields=['status', 'updated_at'], allow_status_change=True,
        )
        IncrementStatusLog.objects.create(
            increment=locked,
            old_status=old_status,
            new_status=locked.status,
            changed_by=user,
            comment='Контроль готовности закрыт',
        )
    # Синхронизируем инстанс вызывающего: журнал и статус — из транзакции.
    increment.status = locked.status
    increment.updated_at = locked.updated_at
    logger.info(
        "mark_ready: user=%s increment=%s", user.pk, increment.pk,
    )
    return increment


def delete_draft_increment(user: User, increment: Increment) -> None:
    """Удаление комплекта в «Черновике» (спека §4).

    Строка удаляется физически, но **идентичность не освобождается** (§1.2):
    активная строка реестра ``spine_external_id`` закрывается
    (``is_active=False``, ``superseded_at``) в той же транзакции — история §7.2
    не показывает удалённый объект живым, — а занятость номера остаётся и в
    реестре, и в монотонном счётчике проекта (``IncrementNumberSequence``),
    поэтому новый комплект не получит ни прежний номер, ни прежний
    ``external_id``.

    Закрытие строки реестра делает сигнал ``pre_delete`` модели
    (``waves.domain.models._close_increment_registration_on_delete``, правка
    H-3), а не этот сервис: иначе путь удаления мимо сервиса оставлял бы
    активную строку-призрак. Здесь остаётся только проверка прав, статуса и
    границы транзакции.
    """
    _ensure_can_manage(user, increment.project)
    if increment.status != Increment.Status.DRAFT:
        raise ValueError(
            'Удалить можно только комплект в статусе «Черновик»'
        )
    increment_pk = increment.pk
    with transaction.atomic():
        increment.delete()
    logger.info(
        "delete_draft_increment: user=%s increment=%s",
        user.pk, increment_pk,
    )
