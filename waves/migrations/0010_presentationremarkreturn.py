"""Журнал возврата замечаний предъявления (Ф2.1, R8-часть 2).

Модель ``PresentationRemarkReturn`` — append-only факт «замечание протокола
возвращено в состав работ следующего цикла». Источник — ``docs/MASTER_SPEC_4.0.md``
§Ф2.1 и ``docs/ТЗ_4.0.md`` R8 («Модель Issue не меняется»).

Стражи записи на уровне БД повторяют решение пакета Ф0.3 (``waves.0008``/
``waves.0009``), потому что аудит дважды ловил «защита только на ``save()``»:

* ``INSERT`` требует транзакционную настройку ``sod.presentation_remark_return_writer``
  — её выставляет только ``waves.domain.presentation_returns.return_remarks``
  (через ``write_remark_return``) и снимает сразу после записи;
* ``UPDATE`` отбивается всегда — запись журнала не переписывается;
* ``DELETE`` отбивается, кроме удаления в составе удаления протокола:
  разрешение ``sod.presentation_record_delete`` ставит ``pre_delete``
  протокола (``waves.domain.presentation_models``) и снимает ``post_delete``.
  Без этой лазейки каскад от протокола (нужный демо-команде ``--reset`` и
  удалению компании) перестал бы работать.

Отказы поднимаются с ``ERRCODE = 'check_violation'``: Django отображает этот
класс в ``IntegrityError``, то есть вызывающий видит обычный отказ ограничения.

Граница, которая остаётся (та же, что у ``storage_task_estimate_change``,
``0068``): прямой ``psql``-``INSERT``/``DELETE`` с вручную выставленной
настройкой от сервисного вызова неотличим — разделять их нечем.

На dev-базу ``sod`` миграция не накатывалась (только файлы).
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

CREATE_GUARDS = """
CREATE OR REPLACE FUNCTION waves_presentation_remark_return_service_only()
RETURNS trigger
LANGUAGE plpgsql AS $function$
BEGIN
    IF coalesce(
        current_setting('sod.presentation_remark_return_writer', true), ''
    ) <> 'on' THEN
        RAISE EXCEPTION
            'waves_presentation_remark_return: запись журнала возврата замечаний создаётся только доменным сервисом waves.domain.presentation_returns.return_remarks'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$function$;

DROP TRIGGER IF EXISTS presentation_remark_return_insert_guard
    ON waves_presentation_remark_return;
CREATE TRIGGER presentation_remark_return_insert_guard
    BEFORE INSERT ON waves_presentation_remark_return
    FOR EACH ROW
    EXECUTE FUNCTION waves_presentation_remark_return_service_only();

CREATE OR REPLACE FUNCTION waves_presentation_remark_return_append_only()
RETURNS trigger
LANGUAGE plpgsql AS $function$
BEGIN
    IF TG_OP = 'DELETE' AND coalesce(
        current_setting('sod.presentation_record_delete', true), ''
    ) = 'on' THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION
        'waves_presentation_remark_return: журнал возврата замечаний append-only, правка и удаление записей запрещены'
        USING ERRCODE = 'check_violation';
END;
$function$;

DROP TRIGGER IF EXISTS presentation_remark_return_no_update
    ON waves_presentation_remark_return;
CREATE TRIGGER presentation_remark_return_no_update
    BEFORE UPDATE ON waves_presentation_remark_return
    FOR EACH ROW
    EXECUTE FUNCTION waves_presentation_remark_return_append_only();

DROP TRIGGER IF EXISTS presentation_remark_return_no_delete
    ON waves_presentation_remark_return;
CREATE TRIGGER presentation_remark_return_no_delete
    BEFORE DELETE ON waves_presentation_remark_return
    FOR EACH ROW
    EXECUTE FUNCTION waves_presentation_remark_return_append_only();
"""

DROP_GUARDS = """
DROP TRIGGER IF EXISTS presentation_remark_return_no_delete
    ON waves_presentation_remark_return;
DROP TRIGGER IF EXISTS presentation_remark_return_no_update
    ON waves_presentation_remark_return;
DROP TRIGGER IF EXISTS presentation_remark_return_insert_guard
    ON waves_presentation_remark_return;
DROP FUNCTION IF EXISTS waves_presentation_remark_return_append_only();
DROP FUNCTION IF EXISTS waves_presentation_remark_return_service_only();
"""


class Migration(migrations.Migration):

    dependencies = [
        ('issues', '0011_issue_presentation'),
        ('waves', '0009_presentation_write_guards'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='PresentationRemarkReturn',
            fields=[
                (
                    'id',
                    models.BigAutoField(
                        auto_created=True, primary_key=True,
                        serialize=False, verbose_name='ID',
                    ),
                ),
                (
                    'basis',
                    models.CharField(
                        choices=[
                            ('accepted', 'Принят'),
                            ('accepted_with_remarks', 'Принят с замечаниями'),
                            ('rejected', 'Отклонён'),
                        ],
                        help_text='Исход протокола, по которому замечание возвращено',
                        max_length=30, verbose_name='Основание',
                    ),
                ),
                (
                    'comment',
                    models.CharField(
                        blank=True, default='', max_length=255,
                        verbose_name='Комментарий',
                    ),
                ),
                (
                    'created_at',
                    models.DateTimeField(
                        auto_now_add=True, verbose_name='Дата возврата',
                    ),
                ),
                (
                    'issue',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='presentation_returns',
                        to='issues.issue', verbose_name='Замечание',
                    ),
                ),
                (
                    'record',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='remark_returns',
                        to='waves.presentationrecord', verbose_name='Протокол',
                    ),
                ),
                (
                    'returned_by',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='presentation_remark_returns',
                        to=settings.AUTH_USER_MODEL, verbose_name='Кто вернул',
                    ),
                ),
                (
                    'target_wave',
                    models.ForeignKey(
                        help_text=(
                            'Цикл, в состав работ которого возвращается замечание'
                        ),
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='returned_remark_returns',
                        to='waves.wave', verbose_name='Цикл возврата',
                    ),
                ),
            ],
            options={
                'verbose_name': 'Возврат замечания предъявления',
                'verbose_name_plural': 'Возвраты замечаний предъявлений',
                'db_table': 'waves_presentation_remark_return',
                'ordering': ['-created_at', '-id'],
                'indexes': [
                    models.Index(
                        fields=['target_wave', 'created_at'],
                        name='remark_return_wave_idx',
                    ),
                ],
                'constraints': [
                    models.UniqueConstraint(
                        fields=('record', 'issue', 'target_wave'),
                        name='uniq_remark_return_once',
                    ),
                ],
            },
        ),
        migrations.RunSQL(sql=CREATE_GUARDS, reverse_sql=DROP_GUARDS),
    ]
