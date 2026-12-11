"""Стадия ПД в модели переименована: ``P`` → ``PD`` (пакет С15, П6).

Контракт спайна ред. 2.3 (``docs/SPINE_CONTRACTS_K1_K5.md``) переводит обе
стороны на **единый** перечень стадий ``ПП`` / ``ПД`` / ``РД`` (``PP`` / ``PD``
/ ``RD``, §1.3). До этого шага код ПД в СОД был ``P``, и контракт трактовал его
как legacy-алиас ``PD`` (§1.3, правило 4). Здесь значения выравниваются с
контрактом, чтобы ``P`` не жил в данных.

Что делает миграция:

* ``AlterField`` — только подписи и перечень ``choices`` (``ПП`` / ``ПД`` /
  ``РД``). ``max_length=2`` и ``null=True`` прежние, схема БД не меняется
  (``varchar(2)`` вмещает ``PP``/``PD``): DDL нет, операция состояния.
* ``RunPython`` — перенос **значений**: ``stage='P'`` → ``'PD'``. Стадии ``PP``
  и ``RD`` не затрагиваются, ``NULL`` («стадия не заполнена») остаётся ``NULL``.

Обратимость (``reverse_code``) — ``'PD'`` → ``'P'``. Ограничение reverse,
которое нельзя обойти на уровне данных: **стадия ``PP`` до-миграционного
эквивалента не имеет** — перечень ``ПП``/``ПД``/``РД`` введён этим же пакетом,
до него в модели были только ``P``/``RD``. Поэтому reverse возвращает коды
``PD`` в ``P`` и оставляет ``PP`` как есть; после reverse проект стадии ПП
читается моделью того же коммита (``choices`` без ``PP``) как неизвестное
значение, а не как ПД. Откат данных «ПП → нет стадии» сознательно не делается:
он уничтожил бы факт стадии проекта, а не только переименование.

``elidable=False``: миграция значений не сворачивается при squash — иначе
данные остались бы в старом коде ``P``.
"""

from django.db import migrations, models

#: Старое и новое значение кода ПД.
LEGACY_STAGE_CODE = 'P'
STAGE_CODE = 'PD'


def _rename_stage(apps, source, target):
    """Переносит значения ``stage`` со ``source`` на ``target`` (те же строки)."""
    Project = apps.get_model('storage', 'Project')
    Project.objects.filter(stage=source).update(stage=target)


def forward_rename_p_to_pd(apps, schema_editor):
    """ПД: ``P`` → ``PD``; ``PP``/``RD``/``NULL`` не трогаются."""
    _rename_stage(apps, LEGACY_STAGE_CODE, STAGE_CODE)


def reverse_rename_pd_to_p(apps, schema_editor):
    """ПД: ``PD`` → ``P`` (обратимость переименования).

    ``PP`` до-миграционного эквивалента не имеет и остаётся ``PP``; ``RD`` и
    ``NULL`` не трогаются. Возврат затрагивает все строки с ``PD``, включая
    созданные после миграции: соответствие «строка ↔ момент создания» в
    значениях не хранится, поэтому «те же строки» здесь — все строки ПД.
    """
    _rename_stage(apps, STAGE_CODE, LEGACY_STAGE_CODE)


class Migration(migrations.Migration):

    dependencies = [
        ('storage', '0056_alter_project_object_type'),
    ]

    operations = [
        migrations.AlterField(
            model_name='project',
            name='stage',
            field=models.CharField(blank=True, choices=[('PP', 'ПП'), ('PD', 'ПД'), ('RD', 'РД')], default=None, max_length=2, null=True, verbose_name='Стадия'),
        ),
        migrations.RunPython(
            forward_rename_p_to_pd,
            reverse_rename_pd_to_p,
            elidable=False,
        ),
    ]
