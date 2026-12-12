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

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from storage.domain.models import Project
from storage.domain.services import canonical_json, register_external_id
from storage.domain.services.spine_external_ids import (
    SOURCE_SOD,
    ExternalIdRegistryError,
)
from storage.domain.spine_models import SpineExternalId
from waves.domain.k3_sets import SCHEMA_SETS
from waves.domain.models import (
    Increment,
    increment_external_id,
    increment_number_high_water,
    reserve_increment_number,
)

logger = logging.getLogger(__name__)

INCREMENT_OBJECT_TYPE = SpineExternalId.ObjectType.INCREMENT

# Отказ «идентификатор занят» — один текст на все пути создания.
INCREMENT_NUMBER_REUSE_ERROR = (
    'Номер {number} в проекте {code} уже выдавался: номер комплекта и его '
    'external_id не переиспользуются (§1.2)'
)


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


def reserve_increment_identity(increment) -> None:
    """Проверить занятость номера и занять его **до** вставки (H-1, H-2).

    Зачем отдельный шаг до ``INSERT``: до правки номер занимался только
    счётчиком «только вверх» (``reserve_increment_number``) и только после
    вставки, поэтому вызывающий, задавший ``number`` **явно**, мог занять
    номер удалённого комплекта: уникальность ``(project, number)`` свободна,
    а проверка личности в реестре (``register_external_id``) смотрит только
    **активную** строку — закрытая история удалённого объекта не мешала, и
    тот же ``external_id`` уезжал на новый объект (обход §1.2). Здесь отказ
    приходит до создания объекта: переиспользования нет, строки-сироты нет.

    Занятость определяется по двум независимым источникам истории:

    1. **реестр** (``external_id_taken``) — строки ``spine_external_id``
       любой активности, включая закрытые строки удалённых комплектов;
    2. **счётчик** (``IncrementNumberSequence``) — наибольший выданный номер
       проекта: ``number <= last_number`` значит «номер уже выдавался».
       Счётчик нужен для случаев, где строки реестра нет (запись реестра
       отказала мягко, данные попали в базу до миграции ``0006``).

    Порядок блокировок — **проект → счётчик** (H-2), как в
    ``create_increment`` (``_allocate_increment_number``) и в
    ``register_external_id``: обратный порядок давал бы цикл
    «счётчик → проект» и дедлок между сервисным созданием и созданием мимо
    сервиса в одном проекте. Строка проекта берётся первой и держится до
    конца блока, поэтому проверка и занятие номера сериализованы.

    Вызывается из ``Increment.save()`` при вставке, то есть покрывает **все**
    ORM-пути создания (сервис, скрипт, фикстура, импорт).
    """
    project = increment.project
    number = increment.number
    if project is None or project.pk is None or not number:
        return
    # Живой комплект с тем же номером — страж уникальности
    # ``uniq_increment_number_per_project`` (IntegrityError на INSERT), а не
    # переиспользование идентификатора: отказ оставляем прежнему механизму.
    if Increment.objects.filter(project_id=project.pk, number=number).exists():
        return
    message = INCREMENT_NUMBER_REUSE_ERROR.format(
        number=number, code=project.code,
    )
    with transaction.atomic():
        # Порядок блокировок: проект → счётчик (H-2), см. докстринг.
        Project.objects.select_for_update().only('pk').get(pk=project.pk)
        if external_id_taken(project, number):
            raise ValidationError(message)
        if number <= increment_number_high_water(project):
            raise ValidationError(message)
        reserve_increment_number(project, number)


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

    Порядок блокировок внутри — **проект → счётчик → строки реестра** (H-2).
    Реестр сам берёт строку проекта (``register_external_id``), поэтому проект
    берётся здесь **до** счётчика: иначе пути «сервис» (проект → счётчик) и
    «мимо сервиса» (счётчик → проект) образовывали бы цикл и дедлок.

    Возвращает ``True``, если строка реестра записана (или уже была).
    """
    with transaction.atomic():
        # Порядок блокировок: проект → счётчик (H-2), см. докстринг.
        Project.objects.select_for_update().only('pk').get(
            pk=increment.project_id,
        )
        reserve_increment_number(increment.project, increment.number)
        if not increment.external_id:
            logger.warning(
                'комплект pk=%s проекта %s создан без external_id — строка '
                'реестра не пишется (номер %s занят счётчиком)',
                increment.pk, increment.project_id, increment.number,
            )
            return False
        try:
            register_increment(increment)
        except ExternalIdRegistryError as exc:
            logger.warning(
                'комплект pk=%s проекта %s: идентификатор %r не '
                'зарегистрирован в реестре — %s',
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
