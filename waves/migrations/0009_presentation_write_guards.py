"""Стражи записи протокола и удаления исхода на уровне БД (пакет Ф0.3).

Правка по вердикту аудита Ф0.3 (``docs/audit/2026-12-15-f03-presentation-protocol.md``,
M-1 и M-2). Аудит воспроизвёл пробами два обхода, которые ``waves.0008`` не
закрывала:

* ``PresentationRecord.objects.bulk_create([...])`` и сырой ``INSERT`` создавали
  протокол с ``external_id = NULL`` и **без строки реестра**: ``save()`` (с
  номером, идентификатором и регистрацией) обходился, хотя К5 обязан отдавать
  ``presentation.external_id`` непустым (контракт §1.1, §7.2). Теперь
  ``external_id`` объявлен ``NOT NULL``, ``INSERT`` в ``waves_presentationrecord``
  требует транзакционную настройку ``sod.presentation_record_writer`` (её
  выставляет только ``PresentationRecord.save()``), а ``bulk_create``/
  ``bulk_update``/``update`` отклоняет ``PresentationRecordQuerySet``;
* ``PresentationOutcome._base_manager.all().delete()`` удалял исход молча:
  защиты стояли на ``INSERT`` и ``UPDATE``, но не на ``DELETE``. Теперь
  ``DELETE`` исхода отбивается триггером. Каскад от протокола остаётся рабочим,
  потому что разрешение на удаление исходов ставит ``pre_delete`` протокола и
  снимает ``post_delete`` (каскад Django удаляет исходы отдельным ``DELETE`` и
  от ручной уборки в БД неотличим); удаление протокола сырым SQL, где каскад
  делает сам PostgreSQL, проходит по ``pg_trigger_depth() > 1``.

Отказы поднимаются с ``ERRCODE = 'check_violation'``: Django отображает этот
класс в ``IntegrityError``, то есть вызывающий видит обычный отказ ограничения.

Граница, которая остаётся (та же, что у ``waves.0008``): прямой ``psql``-``INSERT``
или ``DELETE`` с вручную выставленной настройкой БД от сервисного вызова не
отличим — разделять их нечем (как у ``storage_task_estimate_change``, ``0068``).

Обратимость: ``external_id`` возвращается к ``null=True``, ``reverse_sql``
снимает все четыре триггера и три функции.

Внимание: ``ALTER COLUMN … SET NOT NULL`` упадёт, если в базе уже есть протокол
с пустым ``external_id``. Это осознанно: автоматически заполнять идентификатор
нельзя (номер и ``external_id`` присваивает сервис под блокировкой проекта и с
регистрацией в реестре), поэтому такая строка — след обхода, и миграция обязана
остановиться, а не замаскировать её. На dev-базу ``sod`` миграция не
накатывалась.
"""

from django.db import migrations, models

CREATE_GUARDS = """
CREATE OR REPLACE FUNCTION waves_presentation_record_service_only()
RETURNS trigger
LANGUAGE plpgsql AS $function$
BEGIN
    IF coalesce(
        current_setting('sod.presentation_record_writer', true), ''
    ) <> 'on' THEN
        RAISE EXCEPTION
            'waves_presentationrecord: протокол предъявления создаётся только сервисом waves.domain.presentations.present_increments'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$function$;

DROP TRIGGER IF EXISTS presentation_record_insert_guard
    ON waves_presentationrecord;
CREATE TRIGGER presentation_record_insert_guard
    BEFORE INSERT ON waves_presentationrecord
    FOR EACH ROW
    EXECUTE FUNCTION waves_presentation_record_service_only();

CREATE OR REPLACE FUNCTION waves_presentation_outcome_no_delete()
RETURNS trigger
LANGUAGE plpgsql AS $function$
BEGIN
    IF coalesce(
        current_setting('sod.presentation_record_delete', true), ''
    ) = 'on' OR pg_trigger_depth() > 1 THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION
        'waves_presentationoutcome: исход предъявления удаляется только вместе с протоколом предъявления'
        USING ERRCODE = 'check_violation';
END;
$function$;

DROP TRIGGER IF EXISTS presentation_outcome_no_delete
    ON waves_presentationoutcome;
CREATE TRIGGER presentation_outcome_no_delete
    BEFORE DELETE ON waves_presentationoutcome
    FOR EACH ROW
    EXECUTE FUNCTION waves_presentation_outcome_no_delete();
"""

DROP_GUARDS = """
DROP TRIGGER IF EXISTS presentation_outcome_no_delete
    ON waves_presentationoutcome;
DROP TRIGGER IF EXISTS presentation_record_insert_guard
    ON waves_presentationrecord;
DROP FUNCTION IF EXISTS waves_presentation_outcome_no_delete();
DROP FUNCTION IF EXISTS waves_presentation_record_service_only();
"""


class Migration(migrations.Migration):

    dependencies = [
        ('waves', '0008_presentation_protocol_guards'),
    ]

    operations = [
        migrations.AlterField(
            model_name='presentationrecord',
            name='external_id',
            field=models.CharField(
                db_index=True,
                help_text='pres:{код проекта}:{номер} — присваивает СОД (§1.2)',
                max_length=100,
                verbose_name='Внешний ID',
            ),
        ),
        migrations.RunSQL(sql=CREATE_GUARDS, reverse_sql=DROP_GUARDS),
    ]
