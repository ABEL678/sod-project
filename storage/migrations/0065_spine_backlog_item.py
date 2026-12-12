# К1 вниз (Э5): хранилище **принятого** состава работ — таблица
# `spine_backlog_item` (§1.1, §13 контракта спайна ред. 2.6).
#
# Почему новая таблица, а не поле существующей модели: **состава работ в СОД не
# было вовсе** — ни `BacklogItem`, ни `WorkItem`, ни `Estimate` (проверено по
# `storage/domain/models.py` и `storage/domain/spine_models.py`). Источник
# состава работ и оценок нормо-часов — ГИП (`BacklogItem`), СОД их принимает и
# хранит, не переопределяя (§1.1): поэтому таблица — приёмник конверта, а не
# проектная модель. Запись этапа (`spine_release_stage`, К2) тоже не подходит:
# этап — управленческое решение, состав работ к нему не «прикрепляется»
# (§9: состав работ у этапа не живёт, П2).
#
# Поля — из конверта ГИП, сверено с отправителем `_element_payload`
# (`backend/src/domain/services/spine_sync_service.py` в `gip-assistant`):
# `external_id`, `formulation`, `estimate_norm_hours` (Decimal 10.2 — нормо-часы
# не float), `priority` (1–5), `order_index`, `section_code`, `state` плюс
# необязательный `implementation_plan` и реквизит размещения
# `release_stage_external_id`.
#
# Чего здесь нет и почему:
# * **FK на `Section` нет.** `section_code` — код К0-a (разделы — правда СОД,
#   П1), валидируется при приёме по актуальному составу (§3.5), включая
#   архивные: архив (§3.5) код в проекте сохраняет. FK сделал бы невозможной
#   запись факта на архивный раздел и превратил бы отклонение элемента в
#   ограничение БД.
# * **FK на `spine_release_stage` нет.** Этап принимается отдельным потоком
#   (К2), порядок «К2 раньше К1» контрактом не гарантирован; ссылка на ещё не
#   принятую запись отклонила бы корректный конверт. `external_id` этапа
#   хранится строкой (денормализация конверта).
# * **Уникальность `(project, external_id)`**, без глобальной: `external_id`
#   принадлежит ГИП, но изоляция проекта (§7.2) означает, что один и тот же
#   идентификатор в двух компаниях не конфликтует.
# * **История версий не здесь**, а в реестре `spine_external_id`
#   (`object_type="backlog_item"`, append-only, §7.2); колонки
#   `payload_version`/`payload_hash` — денормализация активного факта, как у
#   `spine_release_stage`.
#
# **Обратимость.** `downgrade` удаляет таблицу (штатный разворот
# `CreateModel`). Данные при этом теряются, но это **принятый** состав работ, а
# не правда СОД: правда — в ГИП (§1.1), и повторная отправка К1 восстанавливает
# строки (идентификаторы обмена — `external_id` ГИП, они не пересоздаются).

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('storage', '0064_spine_release_stage_call'),
    ]

    operations = [
        migrations.CreateModel(
            name='SpineBacklogItem',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('external_id', models.CharField(max_length=100, verbose_name='Внешний ID элемента (ГИП)')),
                ('release_stage_external_id', models.CharField(blank=True, default='', help_text='Из конверта; FK не заводится — этап принимается потоком К2', max_length=100, verbose_name='Внешний ID этапа выпуска (ГИП)')),
                ('section_code', models.CharField(help_text='Валидируется по актуальному составу проекта при приёме (§3.5)', max_length=20, verbose_name='Код раздела (К0-a)')),
                ('formulation', models.CharField(max_length=500, verbose_name='Формулировка работы')),
                ('estimate_norm_hours', models.DecimalField(decimal_places=2, max_digits=10, verbose_name='Оценка, нормо-часы')),
                ('priority', models.PositiveSmallIntegerField(verbose_name='Приоритет (1–5)')),
                ('order_index', models.IntegerField(default=0, verbose_name='Порядок в составе')),
                ('state', models.CharField(choices=[('draft', 'Черновик'), ('ready', 'Готов к работе'), ('in_progress', 'В работе'), ('done', 'Завершён'), ('cancelled', 'Отменён')], max_length=20, verbose_name='Состояние элемента в ГИП')),
                ('implementation_plan', models.JSONField(blank=True, default=None, help_text='plan_start_date, plan_end_date, man_hours, dod_criteria', null=True, verbose_name='План реализации (необязательный блок конверта)')),
                ('payload_version', models.CharField(blank=True, default='', max_length=80, verbose_name='Версия активного факта')),
                ('payload_hash', models.CharField(blank=True, default='', max_length=64, verbose_name='SHA-256 канонического JSON факта')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Получен')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='Обновлён')),
                ('project', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='spine_backlog_items', to='storage.project', verbose_name='Проект')),
            ],
            options={
                'verbose_name': 'Элемент состава работ (К1)',
                'verbose_name_plural': 'Состав работ (К1)',
                'db_table': 'spine_backlog_item',
                'ordering': ['order_index', 'id'],
                'indexes': [models.Index(fields=['project', 'section_code'], name='spine_backlog_section_idx')],
                'constraints': [models.UniqueConstraint(fields=('project', 'external_id'), name='uniq_spine_backlog_item_external_id')],
            },
        ),
    ]
