"""Идентификатор протокола предъявления в реестре ``spine_external_id`` (§7.2).

Зачем отдельный модуль (по образцу ``waves.domain.increment_registry``): реестр
— единственный источник истины о соответствии «``external_id`` → объект»
(``docs/SPINE_CONTRACTS_K1_K5.md`` §7.2), а К5 отдаёт
``presentation.external_id`` непустым (§1.1, §4/:510). Идентификатор
``pres:{project_code}:{number}`` присваивает сторона-источник — СОД (§1.2),
формат — рекомендация того же пункта.

Три правила, которые держит этот модуль:

1. **номер не переиспользуется** (§1.2). Проверяется по **всей** истории
   реестра, включая закрытые строки: ``delete`` протокола закрывает строку, а
   не удаляет её, поэтому номер удалённого протокола занят навсегда;
2. **``external_id`` заполняется при создании** — пустое значение недопустимо
   (иначе снимок К5 не соберётся);
3. **регистрация идёт в той же транзакции**, что вставка протокола: отказ
   реестра откатывает протокол, состояния «факт есть, идентификатора нет» не
   возникает.

Домен чистый: модуль работает с моделями и сервисами реестра, ни вьюх, ни схем
запросов здесь нет.
"""

import hashlib
import logging

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from storage.domain.models import Project
from storage.domain.services import canonical_json, register_external_id
from storage.domain.services.spine_external_ids import SOURCE_SOD
from storage.domain.spine_models import SpineExternalId
from waves.domain.presentation_models import (
    PresentationRecord,
    presentation_external_id,
)

logger = logging.getLogger(__name__)

PRESENTATION_OBJECT_TYPE = SpineExternalId.ObjectType.PRESENTATION

#: Схема снимка К5 (§4 контракта): входит в ``payload_version`` факта (§7.1).
SCHEMA_PRESENTATIONS = 'k5-presentations-v1'

#: Отказ «номер занят» — один текст на все пути создания.
PRESENTATION_NUMBER_REUSE_ERROR = (
    'Номер {number} в проекте {code} уже выдавался: номер протокола и его '
    'external_id не переиспользуются (§1.2)'
)


def external_id_taken(project, number) -> bool:
    """Занят ли ``external_id`` этого номера строкой реестра (любой активности).

    Проверяются и активные, и закрытые строки: реестр — append-only история
    (§7.2), поэтому номер остаётся занятым и после удаления протокола.
    """
    return SpineExternalId.objects.filter(
        project=project,
        source=SOURCE_SOD,
        object_type=PRESENTATION_OBJECT_TYPE,
        external_id=presentation_external_id(project.code, number),
    ).exists()


def next_presentation_number(project) -> int:
    """Следующий свободный номер протокола в проекте.

    Берётся ``max(number) + 1`` по живым протоколам и поднимается выше, пока
    номер не занят историей реестра: пропуски («1, 3») — штатное следствие
    удаления протокола, а не дефект. Вызывать внутри ``atomic()`` и после
    ``select_for_update`` строки проекта — как ``_allocate_increment_number``.
    """
    last_number = (
        PresentationRecord.objects.filter(project=project)
        .aggregate(last=Max('number'))['last']
        or 0
    )
    candidate = last_number + 1
    while external_id_taken(project, candidate):
        candidate += 1
    return candidate


def prepare_presentation_identity(record) -> None:
    """Номер и ``external_id`` протокола до ``INSERT``.

    Вызывается из ``PresentationRecord.save()`` при вставке, то есть покрывает
    **все** ORM-пути создания. Строка проекта блокируется на время транзакции:
    две параллельные первые вставки не могут получить один номер.

    Явно заданный номер (или ``external_id``) проверяется на занятость по
    истории реестра и отклоняется ``ValidationError`` **до** ``INSERT``:
    уникальность ``(project, number)`` свободна после удаления протокола, а
    проверка личности в реестре смотрит только активную строку, поэтому без
    этой проверки ``external_id`` удалённого протокола уехал бы на новый
    объект — обход §1.2.
    """
    project = record.project
    if project is None or project.pk is None:
        return
    with transaction.atomic():
        # Порядок блокировок: проект → строки реестра (как в
        # ``register_external_id``). Обратный порядок дал бы дедлок.
        Project.objects.select_for_update().only('pk').get(pk=project.pk)
        if record.number:
            if (
                PresentationRecord.objects.filter(
                    project=project, number=record.number,
                ).exists()
            ):
                return  # живой протокол с этим номером — страж уникальности
            if external_id_taken(project, record.number):
                raise ValidationError(
                    PRESENTATION_NUMBER_REUSE_ERROR.format(
                        number=record.number, code=project.code,
                    )
                )
        else:
            record.number = next_presentation_number(project)
        if not record.external_id:
            record.external_id = presentation_external_id(
                project.code, record.number,
            )


def presentation_fact(record) -> tuple[str, str]:
    """Канонический факт протокола и его версия (§7.1).

    Факт — **личность** протокола (идентификатор, проект, номер, дата), а не
    снимок исходов: реестр §7.2 отвечает на вопрос «какой объект носит этот
    ``external_id``». Дата входит в факт, потому что она присваивается при
    создании и дальше не меняется (протокол неизменяем).
    """
    fact = {
        'external_id': record.external_id,
        'project_code': record.project.code,
        'number': record.number,
        'date': record.date.isoformat() if record.date else None,
    }
    payload_hash = hashlib.sha256(
        canonical_json(fact).encode('utf-8'),
    ).hexdigest()
    return f'{SCHEMA_PRESENTATIONS}.{payload_hash[:12]}', payload_hash


def register_presentation(record) -> None:
    """Регистрация идентификатора протокола в реестре (§7.2).

    Ограничения §7.2 (уникальность в пределах ``(project, source)``, запрет
    перевешивания строки на другой объект) проверяет сам реестр — второй копии
    правил здесь нет.
    """
    payload_version, payload_hash = presentation_fact(record)
    register_external_id(
        project=record.project,
        source=SOURCE_SOD,
        external_id=record.external_id,
        object_type=PRESENTATION_OBJECT_TYPE,
        object_id=str(record.pk),
        payload_version=payload_version,
        payload_hash=payload_hash,
    )


def claim_presentation_identity(record) -> None:
    """Записать строку реестра на **любом** пути создания протокола.

    Вызывается из ``PresentationRecord.save()`` после ``INSERT`` внутри той же
    транзакции: отказ реестра (конфликт, невалидный факт) откатывает и
    протокол — молчаливого расхождения реестра с фактом не остаётся. Это
    отличие от ``claim_increment_identity`` (там отказ мягкий) осознанно: у
    протоколов нет исторических данных без идентификатора, поэтому мягкий путь
    был бы только способом потерять строку реестра.
    """
    register_presentation(record)


def close_presentation_registration(record) -> int:
    """Закрыть активную строку реестра удаляемого протокола (§7.2).

    ``is_active``/``superseded_at`` — история версий факта (§7.2), поэтому
    строка удалённого протокола не остаётся активной: иначе
    ``list_external_ids(active_only=True)`` показывал бы несуществующий объект.
    Строка не удаляется — занятость номера держится на истории реестра.
    """
    closed = SpineExternalId.objects.filter(
        project_id=record.project_id,
        source=SOURCE_SOD,
        object_type=PRESENTATION_OBJECT_TYPE,
        external_id=record.external_id,
        object_id=str(record.pk),
        is_active=True,
    ).update(is_active=False, superseded_at=timezone.now())
    logger.info(
        'спина: строка реестра протокола pk=%s (%r) закрыта, строк %s',
        record.pk, record.external_id, closed,
    )
    return closed
