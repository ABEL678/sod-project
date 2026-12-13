"""Правки по аудиту R8-части 2: основание возврата и окно удаления журнала.

Источник — ``docs/audit/2026-12-15-r8-remarks-return.md``, «важные» находки I-3
и I-4 (вердикт «частично согласен»):

* **I-3.** Окно ``sod.presentation_record_delete`` (``waves.0010``) открывало
  ``DELETE`` **любой** строки журнала: настройка транзакционная, поэтому код,
  удаляющий протокол в той же транзакции, получал право удалить строку другого
  протокола. Здесь условие сужено: разрешение
  ``sod.presentation_remark_return_delete`` несёт **``pk`` удаляемого
  протокола** (его ставит ``pre_delete`` протокола,
  ``waves.domain.presentation_models``), и триггер сверяет ``OLD.record_id`` с
  этим значением. Каскад от протокола (``--reset``, удаление компании) остаётся
  рабочим, а чужая строка под тем же разрешением больше не удаляется.
  ``pg_trigger_depth() > 1`` оставлен по той же причине, что в ``waves.0009``:
  при удалении протокола сырым SQL каскад делает сам PostgreSQL, и от
  ручной уборки это неотличимо.
* **I-4.** ``choices`` поля ``basis`` сужены до двух оснований возврата
  («Отклонён» / «Принят с замечаниями»): ``accepted`` возврата не даёт, и
  записи с ним в журнале быть не может. Проверку в писателе
  (``write_remark_return``) делает ``RETURN_BASIS_VALUES``.

Обратимость: ``reverse_sql`` возвращает прежнюю функцию триггера (условие по
``sod.presentation_record_delete``) и прежние ``choices`` из трёх исходов.

На dev-базу ``sod`` миграция не накатывалась (только файл); ``waves.0010`` на
ней уже применена, поэтому правка сделана отдельной миграцией, а не правкой
``0010``.
"""

from django.db import migrations, models

NARROW_DELETE_SCOPE = """
CREATE OR REPLACE FUNCTION waves_presentation_remark_return_append_only()
RETURNS trigger
LANGUAGE plpgsql AS $function$
BEGIN
    IF TG_OP = 'DELETE' AND (
        coalesce(
            current_setting(
                'sod.presentation_remark_return_delete', true
            ), ''
        ) = OLD.record_id::text
        OR pg_trigger_depth() > 1
    ) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION
        'waves_presentation_remark_return: журнал возврата замечаний append-only, правка и удаление записей запрещены'
        USING ERRCODE = 'check_violation';
END;
$function$;
"""

WIDE_DELETE_SCOPE = """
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
"""


class Migration(migrations.Migration):

    dependencies = [
        ('waves', '0010_presentationremarkreturn'),
    ]

    operations = [
        migrations.AlterField(
            model_name='presentationremarkreturn',
            name='basis',
            field=models.CharField(
                choices=[
                    ('rejected', 'Отклонён'),
                    ('accepted_with_remarks', 'Принят с замечаниями'),
                ],
                help_text='Исход протокола, по которому замечание возвращено',
                max_length=30, verbose_name='Основание',
            ),
        ),
        migrations.RunSQL(
            sql=NARROW_DELETE_SCOPE,
            reverse_sql=WIDE_DELETE_SCOPE,
        ),
    ]
