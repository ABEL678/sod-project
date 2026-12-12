"""Отнесение цикла к этапу выпуска — поле и частичный индекс (пакет С5, шаг С5-1).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5, §5.3 шаг 5
(«СОД относит к этапу циклы, попадающие в рамку по пересечению дат»), §5.4
(``cancelled`` — отвязка в ``null``, а не удаление) и §9. Связь хранится
**строкой** ``external_id`` ГИП, а не внешним ключом: этап — управленческое
решение ГИП и живёт в ``storage``, а цикл — проектная сущность, и FK протянул
бы зависимость контура циклов на спайн. Отвязка тогда требовала бы правки
строки этапа, а по §5.4 она обязана быть просто ``null`` в цикле.

Индекс **частичный** (``release_stage_external_id IS NOT NULL``): поле пусто у
подавляющего большинства циклов, поэтому обычный индекс по нему почти целиком
состоит из NULL и выборке К3 (§5.8) не помогает. Условие сужает индекс до
отнесённых строк — это и есть запрос снимка покрытия.

Обратная миграция удаляет поле вместе с индексом; данные о привязке теряются —
это ожидаемо для шага, который сам её и заводит.

Зависимости — только ``('waves', '0003_seed_dod_template')`` (m-9 аудита С5).
Прежние ``('storage', '0064_spine_release_stage_call')`` и
``swappable_dependency(AUTH_USER_MODEL)`` для этого DDL не нужны: поле и индекс
локальны для ``waves``, внешнего ключа на пользователя не вводится, а связь
порядка «циклы группируются после спайна» держится кодом (``group_waves``
вызывается из приёма этапа), а не порядком миграций. Жёсткая зависимость
тянула бы контур циклов за каждой будущей миграцией спайна.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('waves', '0003_seed_dod_template'),
    ]

    operations = [
        migrations.AddField(
            model_name='wave',
            name='release_stage_external_id',
            field=models.CharField(
                blank=True,
                help_text='Отнесение цикла к принятому этапу ГИП (§5.3 шаг 5)',
                max_length=100,
                null=True,
                verbose_name='Этап выпуска (внешний ID)',
            ),
        ),
        migrations.AddIndex(
            model_name='wave',
            index=models.Index(
                condition=models.Q(
                    ('release_stage_external_id__isnull', False),
                ),
                fields=['release_stage_external_id'],
                name='wave_release_stage_idx',
            ),
        ),
    ]
