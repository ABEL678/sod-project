"""``Increment.external_id`` и его строка реестра — §1.2/§7.1/§7.2 (пакет К3-6).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.6: §1.2
(идентификатор присваивает сторона-источник, формат-рекомендация комплекта —
``inc:{project_code}:{number}``, присвоенный ``external_id`` неизменяем и не
переиспользуется), §4 (в снимке К3 у комплекта ``external_id`` непустой —
приёмник отклоняет весь снимок из-за одной пустой строки), §7.1 (версия факта
``<schema>.<sha256(canonical_json факта)[:12]>``), §7.2 (реестр
``spine_external_id`` — единственный источник истины о соответствии,
уникальность в пределах ``(project, source)``, перевешивание строки на другой
объект запрещено).

**Схема не меняется — это миграция данных.** До пакета поле не заполнял никто
(``create_increment`` его не передавал, админка комплектов только читает),
поэтому у комплектов, собранных через продукт, значение было ``NULL``.

Прямой ход:

1. комплектам с пустым ``external_id`` присваивается формат §1.2;
2. пишется строка реестра ``object_type="increment"``, ``source="sod"``,
   ``object_id`` = PK комплекта, факт — личность комплекта (идентификатор,
   проект, номер), версия — по §7.1 (тот же расчёт, что в
   ``waves/domain/increment_registry.py``);
3. если ``external_id``, размеченный вручную, уже занят в проекте другим
   объектом или повторяется у двух комплектов, строка реестра **не** пишется:
   §7.2 запрещает перевешивание, а переписать чужой идентификатор молча —
   потерять связь. Такие строки перечисляются WARNING-ом в лог миграции;
   денормализация у них остаётся, то есть К3 продолжает отдавать непустое
   значение. Поимённый разбор — задача отчёта о дублях (§7.2, В11).

Обратный ход снимает строки реестра, созданные прямым ходом: удаляются только
**активные** строки комплектов этого проекта (``source="sod"``), совпадающие с
комплектом по ``object_id`` и ``external_id`` **и по версии факта**
(``payload_version``/``payload_hash`` по §7.1 — тот же расчёт ``_fact()``).
Строки с другой версией (разметка вручную, история прежних версий) и закрытые
строки остаются: обратимость точна «по объекту, идентификатору и версии
факта», но не «по факту создания» — совпадающую по всем трём признакам ручную
строку от созданной миграцией отличить нечем. Значение поля снимается, если
оно совпадает с форматом §1.2. Состав, чек-лист и статусы комплектов не
затрагиваются. Повторный прямой ход идемпотентен: существующая активная строка
реестра не переписывается. Числа «до/после» пишутся в лог миграции.

Зависимости — ``waves.0004`` (поле ``Wave.release_stage_external_id``) и
``storage.0059`` (таблица ``spine_external_id``): миграция пишет в реестр
спайна, поэтому таблица обязана существовать.
"""

import hashlib
import json
import logging

from django.db import migrations

logger = logging.getLogger(__name__)

# §4 — имя схемы снимка К3: в ней живёт строка `increments[]`, чей
# идентификатор регистрируется. Формат версии — §7.1.
SCHEMA_SETS = 'k3-sets-v1'
# §7.1 — сторона, присвоившая идентификатор: комплект ведёт СОД.
SOURCE_SOD = 'sod'
# §7.2 — тип объекта реестра.
OBJECT_TYPE_INCREMENT = 'increment'
# §1.2 — формат-рекомендация идентификатора комплекта.
EXTERNAL_ID_TEMPLATE = 'inc:{project_code}:{number}'


def _external_id(project_code, number):
    """``external_id`` комплекта по формату §1.2."""
    return EXTERNAL_ID_TEMPLATE.format(
        project_code=project_code, number=number,
    )


def _canonical_json(data):
    """Канонический JSON спайна: ключи сортированы, без пробелов, UTF-8."""
    return json.dumps(
        data, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
    )


def _fact(external_id, project_code, number):
    """Версия и хеш факта личности комплекта (§7.1)."""
    payload_hash = hashlib.sha256(
        _canonical_json({
            'external_id': external_id,
            'project_code': project_code,
            'number': number,
        }).encode('utf-8'),
    ).hexdigest()
    return f'{SCHEMA_SETS}.{payload_hash[:12]}', payload_hash


def assign_increment_external_ids(apps, schema_editor):
    """Присвоить идентификаторы существующим комплектам и внести их в реестр."""
    Increment = apps.get_model('waves', 'Increment')
    Registry = apps.get_model('storage', 'SpineExternalId')

    increments_before = Increment.objects.count()
    empty_before = (
        Increment.objects.filter(external_id__isnull=True).count()
        + Increment.objects.filter(external_id='').count()
    )
    registry_before = Registry.objects.filter(
        source=SOURCE_SOD, object_type=OBJECT_TYPE_INCREMENT,
    ).count()

    assigned = registered = skipped = 0
    for increment in (
        Increment.objects.select_related('project').order_by('pk').iterator()
    ):
        project = increment.project
        if not increment.external_id:
            increment.external_id = _external_id(project.code, increment.number)
            increment.save(update_fields=['external_id'])
            assigned += 1

        rows = Registry.objects.filter(
            project_id=project.pk,
            source=SOURCE_SOD,
            external_id=increment.external_id,
        )
        active = rows.filter(is_active=True).first()
        if active is not None:
            if (
                active.object_type != OBJECT_TYPE_INCREMENT
                or active.object_id != str(increment.pk)
            ):
                skipped += 1
                logger.warning(
                    'waves.0005: external_id %r проекта %s уже связан с '
                    '%s#%s — комплект pk=%s оставлен без строки реестра '
                    '(§7.2: перевешивание запрещено)',
                    increment.external_id, project.code, active.object_type,
                    active.object_id, increment.pk,
                )
            continue

        payload_version, payload_hash = _fact(
            increment.external_id, project.code, increment.number,
        )
        if rows.filter(payload_version=payload_version).exists():
            # Строка этой версии уже есть в истории (повторный запуск).
            continue
        Registry.objects.create(
            project_id=project.pk,
            source=SOURCE_SOD,
            external_id=increment.external_id,
            object_type=OBJECT_TYPE_INCREMENT,
            object_id=str(increment.pk),
            payload_version=payload_version,
            payload_hash=payload_hash,
            is_active=True,
        )
        registered += 1

    logger.info(
        'waves.0005: до — комплектов %s (без external_id %s), строк реестра '
        'increment %s; после — строк реестра %s; присвоено %s, добавлено %s, '
        'пропущено из-за занятого external_id %s',
        increments_before, empty_before, registry_before,
        Registry.objects.filter(
            source=SOURCE_SOD, object_type=OBJECT_TYPE_INCREMENT,
        ).count(),
        assigned, registered, skipped,
    )


def clear_increment_external_ids(apps, schema_editor):
    """Снять присвоенное: строки реестра этой миграции и поле по формату.

    Удаляются только активные строки, совпадающие с комплектом по
    ``object_id``, ``external_id`` и версии факта (§7.1) — строки с другой
    версией и закрытые строки не трогаются. Числа до/после — в лог.
    """
    Increment = apps.get_model('waves', 'Increment')
    Registry = apps.get_model('storage', 'SpineExternalId')

    registry_before = Registry.objects.filter(
        source=SOURCE_SOD, object_type=OBJECT_TYPE_INCREMENT,
    ).count()

    removed = cleared = 0
    for increment in (
        Increment.objects.select_related('project').order_by('pk').iterator()
    ):
        if not increment.external_id:
            continue
        payload_version, payload_hash = _fact(
            increment.external_id, increment.project.code, increment.number,
        )
        removed += Registry.objects.filter(
            project_id=increment.project_id,
            source=SOURCE_SOD,
            object_type=OBJECT_TYPE_INCREMENT,
            external_id=increment.external_id,
            object_id=str(increment.pk),
            is_active=True,
            payload_version=payload_version,
            payload_hash=payload_hash,
        ).delete()[0]
        if increment.external_id == _external_id(
            increment.project.code, increment.number,
        ):
            increment.external_id = None
            increment.save(update_fields=['external_id'])
            cleared += 1

    logger.info(
        'waves.0005 (обратный ход): строк реестра increment было %s, стало %s '
        '(удалено %s); идентификаторов снято %s',
        registry_before,
        Registry.objects.filter(
            source=SOURCE_SOD, object_type=OBJECT_TYPE_INCREMENT,
        ).count(),
        removed, cleared,
    )


class Migration(migrations.Migration):

    dependencies = [
        ('waves', '0004_wave_release_stage_external_id'),
        ('storage', '0059_spine_external_id_registry'),
    ]

    operations = [
        migrations.RunPython(
            assign_increment_external_ids,
            clear_increment_external_ids,
        ),
    ]
