"""Идентификатор комплекта в реестре ``spine_external_id`` — §7.2 (пакет К3-6).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.6: §1.2
(идентификатор присваивает сторона-источник, он неизменяем и не
переиспользуется; формат-рекомендация комплекта — ``inc:{project_code}:{number}``),
§4 (снимок К3: у комплекта ``external_id`` непустой), §7.1 (версия факта
``<schema>.<sha256(canonical_json факта)[:12]>``) и §7.2 (реестр — единственный
источник истины о соответствии, поле ``Increment.external_id`` — денормализация;
уникальность в пределах ``(project, source)``, перевешивание строки на другой
объект запрещено).

Зачем отдельный модуль: до пакета К3-6 реестр комплектов **никем не писался** —
``register_external_id`` вызывался только для ``assignment`` и ``release_stage``,
а ``create_increment`` поле не заполнял. В результате К3 отдавал
``external_id: null`` для всех комплектов, а приёмник (ГИП) отклоняет **весь**
снимок К3 из-за одной пустой строки: пустой ``external_id`` — это не «нет
данных», а остановленная синхронизация этапа. Здесь собрана одна точка, которая
этот идентификатор присваивает и регистрирует.

Домен чистый: модуль работает с моделями и доменными сервисами, ни вьюх, ни
схем запросов здесь нет.
"""

import hashlib
import logging

from django.utils import timezone

from storage.domain.services import canonical_json, register_external_id
from storage.domain.services.spine_external_ids import (
    SOURCE_SOD,
    ExternalIdRegistryError,
)
from storage.domain.spine_models import SpineExternalId
from waves.domain.k3_sets import SCHEMA_SETS
from waves.domain.models import increment_external_id, reserve_increment_number

logger = logging.getLogger(__name__)

INCREMENT_OBJECT_TYPE = SpineExternalId.ObjectType.INCREMENT


def external_id_taken(project, number) -> bool:
    """Занят ли ``external_id`` этого номера строкой реестра (§7.2).

    Проверяются и активные, и закрытые строки: реестр — append-only история
    (§7.2), поэтому занятый номер остаётся занятым и после того, как комплект
    удалён (``delete_draft_increment`` **закрывает** строку, а не удаляет её).
    Это одно из двух условий «``external_id`` не переиспользуется» (§1.2);
    второе — монотонный счётчик номера (``IncrementNumberSequence``), он
    срабатывает и там, где строки реестра нет.
    """
    return SpineExternalId.objects.filter(
        project=project,
        source=SOURCE_SOD,
        object_type=INCREMENT_OBJECT_TYPE,
        external_id=increment_external_id(project.code, number),
    ).exists()


def increment_fact(increment) -> tuple[str, str]:
    """Канонический факт комплекта и его версия (§7.1).

    Факт — **личность** комплекта (идентификатор, проект, номер), а не снимок
    его реквизитов: реестр §7.2 отвечает на вопрос «какой объект носит этот
    ``external_id``», а версия снимка К3 считается отдельно (§5.8.1 п. 3).
    Поэтому состав факта не растёт от смены названия или статуса, и повторная
    регистрация при правке комплекта не нужна.
    """
    fact = {
        'external_id': increment.external_id,
        'project_code': increment.project.code,
        'number': increment.number,
    }
    payload_hash = hashlib.sha256(
        canonical_json(fact).encode('utf-8'),
    ).hexdigest()
    return f'{SCHEMA_SETS}.{payload_hash[:12]}', payload_hash


def register_increment(increment) -> None:
    """Регистрация идентификатора комплекта в реестре (§7.2, К3-6).

    Вызывается в той же транзакции, что создание комплекта: отказ реестра
    откатывает и комплект, поэтому состояния «комплект есть, записи в реестре
    нет» не возникает. Ограничения §7.2 (уникальность в пределах
    ``(project, source)``, запрет перевешивания строки на другой объект,
    откат версии) проверяет сам реестр — второй копии правил здесь нет.
    """
    payload_version, payload_hash = increment_fact(increment)
    register_external_id(
        project=increment.project,
        source=SOURCE_SOD,
        external_id=increment.external_id,
        object_type=INCREMENT_OBJECT_TYPE,
        object_id=str(increment.pk),
        payload_version=payload_version,
        payload_hash=payload_hash,
    )


def claim_increment_identity(increment) -> bool:
    """Занять номер и записать строку реестра на **любом** пути создания (K-1).

    Вызывается из ``Increment.save()`` при вставке, то есть покрывает и
    комплект, заведённый в обход сервиса (скрипт, фикстура, импорт): реестр
    §7.2 не должен расходиться с фактом только потому, что создание прошло не
    через ``create_increment``.

    Порядок шагов существен:

    1. сначала номер уходит в монотонный счётчик проекта —
       ``reserve_increment_number``. Этот шаг не может отказать и не зависит от
       реестра, поэтому номер остаётся занятым даже при отказе ниже;
    2. затем пишется строка реестра. Отказ реестра (§7.2 — перевешивание,
       конфликт версии, невалидный факт) при вставке в обход сервиса не
       роняющий: данные уже существуют, и «уронить» их задним числом нельзя.
       Факт уходит WARNING-ом — расхождение диагностируемо, а повторного
       использования номера не будет: его держит счётчик.

    Возвращает ``True``, если строка реестра записана (или уже была).
    """
    reserve_increment_number(increment.project, increment.number)
    if not increment.external_id:
        logger.warning(
            'комплект pk=%s проекта %s создан без external_id — строка реестра '
            'не пишется (номер %s занят счётчиком)',
            increment.pk, increment.project_id, increment.number,
        )
        return False
    try:
        register_increment(increment)
    except ExternalIdRegistryError as exc:
        logger.warning(
            'комплект pk=%s проекта %s: идентификатор %r не зарегистрирован в '
            'реестре — %s',
            increment.pk, increment.project_id, increment.external_id, exc,
        )
        return False
    return True


def close_increment_registration(increment) -> int:
    """Закрыть активную строку реестра удаляемого комплекта (K-3, §7.2).

    ``is_active``/``superseded_at`` — история версий факта (§7.2), поэтому
    строка удалённого объекта не остаётся активной: иначе
    ``list_external_ids(active_only=True)`` показывал бы несуществующие
    объекты, а отчёт о дублях (§7.2/В11) — призраки. Строка не удаляется:
    занятость номера и запрет переиспользования идентификатора держатся на
    истории реестра (``external_id_taken`` фильтрует без ``is_active``).
    """
    closed = SpineExternalId.objects.filter(
        project=increment.project,
        source=SOURCE_SOD,
        object_type=INCREMENT_OBJECT_TYPE,
        external_id=increment.external_id,
        object_id=str(increment.pk),
        is_active=True,
    ).update(is_active=False, superseded_at=timezone.now())
    logger.info(
        'спина: строка реестра комплекта pk=%s (%r) закрыта, строк %s',
        increment.pk, increment.external_id, closed,
    )
    return closed
