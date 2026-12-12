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

from storage.domain.services import canonical_json, register_external_id
from storage.domain.services.spine_external_ids import SOURCE_SOD
from storage.domain.spine_models import SpineExternalId
from waves.domain.k3_sets import SCHEMA_SETS
from waves.domain.models import increment_external_id


def external_id_taken(project, number) -> bool:
    """Занят ли ``external_id`` этого номера строкой реестра (§7.2).

    Проверяются и активные, и закрытые строки: реестр — append-only история
    (§7.2), поэтому занятый номер остаётся занятым и после того, как комплект
    удалён (``delete_draft_increment`` удаляет строку физически). Это и есть
    условие «``external_id`` не переиспользуется» (§1.2).
    """
    return SpineExternalId.objects.filter(
        project=project,
        source=SOURCE_SOD,
        object_type=SpineExternalId.ObjectType.INCREMENT,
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
        object_type=SpineExternalId.ObjectType.INCREMENT,
        object_id=str(increment.pk),
        payload_version=payload_version,
        payload_hash=payload_hash,
    )
