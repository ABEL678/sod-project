"""Монотонный счётчик номеров комплектов — §1.2 (правка по MAJOR K-1).

Зачем. Номер комплекта — часть его ``external_id``
(``inc:{project_code}:{number}``, формат-рекомендация §1.2 контракта спайна),
а присвоенный идентификатор «неизменяем и не переиспользуется» (§1.2).
Прежняя выдача ``max(number) + 1`` этого не держала: физически удалённый
комплект исчезал из таблицы вместе со своим номером, и после удаления тот же
``external_id`` доставался **другому** объекту. Таблица
``waves_increment_number_sequence`` хранит наибольший выданный номер проекта;
``Increment.save()`` поднимает его на любой вставке (включая комплекты,
заведённые в обход сервиса), а удаление комплекта счётчик не откатывает.

Прямой ход — только данные, схема дополняется операцией ``CreateModel``:
счётчики заполняются наибольшим **уже выданным** номером проекта по двум
источникам:

1. ``waves_increment.number`` — живые комплекты;
2. ``spine_external_id.external_id`` с ``object_type="increment"`` — реестр
   §7.2 помнит идентификаторы физически удалённых комплектов, то есть номера,
   которых в таблице комплектов уже нет. Без этого источника удалённый до
   миграции комплект отдал бы свой номер заново ровно один раз.

Числа «до/после» пишутся в лог миграции: сколько строк в таблице комплектов и
в реестре было, сколько счётчиков создано, какой наибольший номер получился.
Пустая база — цикл не выполняется, лог «0/0/0». Повторный прямой ход
идемпотентен: существующий счётчик только поднимается, никогда не понижается.

Обратный ход удаляет строки счётчиков (с отчётом их числа и наибольшего
номера) — выдача номеров возвращается к ``max(number) + 1``.
"""

import logging

import django.db.models.deletion
from django.db import migrations, models

logger = logging.getLogger(__name__)

OBJECT_TYPE_INCREMENT = 'increment'


def _tail_number(external_id):
    """Номер из ``inc:{project_code}:{number}``; ``None`` — формат не тот."""
    tail = (external_id or '').rsplit(':', 1)[-1]
    return int(tail) if tail.isdigit() else None


def seed_increment_number_sequences(apps, schema_editor):
    """Поднять счётчики по истории выданных номеров (с отчётом чисел)."""
    Increment = apps.get_model('waves', 'Increment')
    Registry = apps.get_model('storage', 'SpineExternalId')
    Sequence = apps.get_model('waves', 'IncrementNumberSequence')

    increments_before = Increment.objects.count()
    projects_before = (
        Increment.objects.values('project_id').distinct().count()
    )
    registry_before = Registry.objects.filter(
        object_type=OBJECT_TYPE_INCREMENT,
    ).count()
    sequences_before = Sequence.objects.count()

    highest = {}
    for project_id, number in Increment.objects.values_list(
        'project_id', 'number',
    ):
        if number and number > highest.get(project_id, 0):
            highest[project_id] = number
    for project_id, external_id in Registry.objects.filter(
        object_type=OBJECT_TYPE_INCREMENT,
    ).values_list('project_id', 'external_id'):
        number = _tail_number(external_id)
        if number and number > highest.get(project_id, 0):
            highest[project_id] = number

    created = raised = 0
    for project_id, number in sorted(highest.items()):
        sequence, was_created = Sequence.objects.get_or_create(
            project_id=project_id,
            defaults={'last_number': number},
        )
        if was_created:
            created += 1
        elif sequence.last_number < number:
            Sequence.objects.filter(pk=sequence.pk).update(last_number=number)
            raised += 1

    sequences_after = Sequence.objects.count()
    last_numbers = list(Sequence.objects.values_list('last_number', flat=True))
    logger.info(
        'waves.0006: до — комплектов %s (проектов %s), строк реестра '
        'increment %s, счётчиков %s; после — счётчиков %s (создано %s, '
        'поднято %s), наибольший номер %s',
        increments_before, projects_before, registry_before, sequences_before,
        sequences_after, created, raised, max(last_numbers, default=0),
    )


def drop_increment_number_sequences(apps, schema_editor):
    """Снять счётчики: выдача возвращается к ``max(number) + 1`` (с отчётом)."""
    Sequence = apps.get_model('waves', 'IncrementNumberSequence')

    sequences_before = Sequence.objects.count()
    last_numbers = list(Sequence.objects.values_list('last_number', flat=True))
    deleted, _ = Sequence.objects.all().delete()
    logger.info(
        'waves.0006 (обратный ход): счётчиков было %s (наибольший номер %s), '
        'удалено строк %s',
        sequences_before, max(last_numbers, default=0), deleted,
    )


class Migration(migrations.Migration):

    dependencies = [
        ('storage', '0064_spine_release_stage_call'),
        ('waves', '0005_increment_external_id_backfill'),
    ]

    operations = [
        migrations.CreateModel(
            name='IncrementNumberSequence',
            fields=[
                (
                    'id',
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False,
                        verbose_name='ID',
                    ),
                ),
                (
                    'last_number',
                    models.PositiveIntegerField(
                        default=0, verbose_name='Наибольший выданный номер',
                    ),
                ),
                (
                    'updated_at',
                    models.DateTimeField(
                        auto_now=True, verbose_name='Дата обновления',
                    ),
                ),
                (
                    'project',
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='increment_number_sequence',
                        to='storage.project',
                        verbose_name='Проект',
                    ),
                ),
            ],
            options={
                'verbose_name': 'Счётчик номеров комплектов',
                'verbose_name_plural': 'Счётчики номеров комплектов',
            },
        ),
        migrations.RunPython(
            seed_increment_number_sequences,
            drop_increment_number_sequences,
        ),
    ]
