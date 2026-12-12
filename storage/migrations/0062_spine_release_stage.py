# К2 контракта спайна (docs/SPINE_CONTRACTS_K1_K5.md ред. 2.5, §5 и §9 строка
# С4): тонкая запись **принятого этапа выпуска**.
#
# **Зачем модель.** Этап выпуска рождается в ГИП как управленческое решение и
# приходит в СОД сверху (К2, направление ГИП → СОД). Ред. 1 рекомендовала завести
# в СОД модель `ReleaseStage` как проектную сущность — П2 эту рекомендацию
# отменила: в СОД этап — группировка циклов, а не проектирование. Поэтому
# таблица держит ровно то, что нужно приёмнику: `external_id` ГИП (ключ upsert),
# снимок реквизитов решения и нормализованную область `section_scope`. Разделы,
# состав работ и комплекты к записи не прикрепляются: `section_scope` — список
# кодов (JSON), а **не FK** на `Section` (§9: «просто список кодов в тонкой
# записи этапа»), привязка циклов появится в `Wave.release_stage_external_id`
# пакетом С5 и этой миграцией не затрагивается.
#
# **Схема.** Одна таблица `spine_release_stage` (имя по образцу реестра §7.2 —
# `spine_external_id`), уникальность `(project, external_id)`: идентификатор
# этапа уникален в проекте и после `cancelled` не переиспользуется (§5.1), а
# изоляция проектов (§7.2) делает один и тот же `external_id` в двух компаниях
# неконфликтующим. Индекс `(project, status)` — под будущие выборки К3/С6
# («что готово к этапу» отдаётся по группировке циклов, но сам этап читается
# здесь); индексов по `section_scope` нет намеренно: это JSON-поле-снимок, по
# нему не ищут — сверка идёт в Python по списку ≤200 кодов (§5.2).
#
# **Данных нет — data-шаг не нужен.** Маршрута `release-stage` в СОД до этого
# пакета не существовало (см. §4, §9: «СОД-роута не существует»), поэтому
# таблица создаётся пустой, а необратимого переноса значений нет. Отсюда и
# полная обратимость: `downgrade` удаляет таблицу, повторный `upgrade` создаёт
# её заново; цикл `upgrade → downgrade → upgrade` состояния не теряет, так как
# терять нечего (проверено в приёмке пакета).
#
# Чего в миграции нет и почему: `Wave.release_stage_external_id` (С5),
# вычисляемого покрытия разделов (§5.8.1 правило 5 — не хранится) и любых
# признаков удаления этапа (§5.4: удаление не поддержано, допустима только
# отмена `status="cancelled"`).

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('storage', '0061_project_object_type_source'),
    ]

    operations = [
        migrations.CreateModel(
            name='SpineReleaseStage',
            fields=[
                (
                    'id',
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name='ID',
                    ),
                ),
                (
                    'external_id',
                    models.CharField(
                        max_length=100,
                        verbose_name='Внешний ID этапа (ГИП)',
                    ),
                ),
                (
                    'name',
                    models.CharField(
                        max_length=255,
                        verbose_name='Название этапа',
                    ),
                ),
                (
                    'stage',
                    models.CharField(
                        choices=[('PP', 'ПП'), ('PD', 'ПД'), ('RD', 'РД')],
                        help_text=(
                            'PP — ПП, PD — ПД, RD — РД; '
                            'EP не принимается (§1.3)'
                        ),
                        max_length=2,
                        verbose_name='Стадия проекта',
                    ),
                ),
                (
                    'status',
                    models.CharField(
                        choices=[
                            ('plan', 'План'),
                            ('in_progress', 'В работе'),
                            ('accepted', 'Принят'),
                            ('closed', 'Закрыт'),
                            ('cancelled', 'Отменён'),
                        ],
                        max_length=20,
                        verbose_name='Состояние этапа в ГИП',
                    ),
                ),
                (
                    'planned_start_date',
                    models.DateField(
                        blank=True,
                        null=True,
                        verbose_name='Плановое начало',
                    ),
                ),
                (
                    'planned_end_date',
                    models.DateField(
                        blank=True,
                        null=True,
                        verbose_name='Плановое окончание',
                    ),
                ),
                (
                    'actual_start_date',
                    models.DateField(
                        blank=True,
                        null=True,
                        verbose_name='Фактическое начало',
                    ),
                ),
                (
                    'actual_end_date',
                    models.DateField(
                        blank=True,
                        null=True,
                        verbose_name='Фактическое окончание',
                    ),
                ),
                (
                    'created_by_label',
                    models.CharField(
                        blank=True,
                        default='',
                        help_text=(
                            'Отображаемое имя, не UUID и не ссылка на '
                            'учётку (§5.2)'
                        ),
                        max_length=255,
                        verbose_name='Создатель (отображаемое имя)',
                    ),
                ),
                (
                    'approved_at',
                    models.DateTimeField(
                        blank=True,
                        null=True,
                        verbose_name='Момент утверждения решения в ГИП',
                    ),
                ),
                (
                    'section_scope',
                    models.JSONField(
                        blank=True,
                        default=None,
                        help_text=(
                            'null — весь проект; список — нормализованные '
                            'коды К0-a'
                        ),
                        null=True,
                        verbose_name='Область этапа (коды разделов)',
                    ),
                ),
                (
                    'milestones',
                    models.JSONField(
                        blank=True,
                        default=list,
                        help_text=(
                            'Полный набор вех; у каждой — state '
                            'active/cancelled'
                        ),
                        verbose_name='Снимок вех этапа',
                    ),
                ),
                (
                    'goal_candidate',
                    models.JSONField(
                        blank=True,
                        default=None,
                        help_text=(
                            '{formulation, approved_at} — цель фиксирует '
                            'СОД (§5.7)'
                        ),
                        null=True,
                        verbose_name='Кандидат цели цикла',
                    ),
                ),
                (
                    'notified_by_owner',
                    models.BooleanField(
                        default=False,
                        verbose_name='Владелец уведомлён',
                    ),
                ),
                (
                    'payload_version',
                    models.CharField(
                        blank=True,
                        default='',
                        max_length=80,
                        verbose_name='Версия активного факта',
                    ),
                ),
                (
                    'payload_hash',
                    models.CharField(
                        blank=True,
                        default='',
                        max_length=64,
                        verbose_name='SHA-256 канонического JSON факта',
                    ),
                ),
                (
                    'created_at',
                    models.DateTimeField(
                        auto_now_add=True,
                        verbose_name='Получен',
                    ),
                ),
                (
                    'updated_at',
                    models.DateTimeField(
                        auto_now=True,
                        verbose_name='Обновлён',
                    ),
                ),
                (
                    'project',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='release_stages',
                        to='storage.project',
                        verbose_name='Проект',
                    ),
                ),
            ],
            options={
                'verbose_name': 'Принятый этап выпуска',
                'verbose_name_plural': 'Принятые этапы выпуска',
                'db_table': 'spine_release_stage',
                'ordering': ['-created_at', '-id'],
                'indexes': [
                    models.Index(
                        fields=['project', 'status'],
                        name='spine_release_stage_status_idx',
                    ),
                ],
                'constraints': [
                    models.UniqueConstraint(
                        fields=('project', 'external_id'),
                        name='uniq_spine_release_stage_external_id',
                    ),
                ],
            },
        ),
    ]
