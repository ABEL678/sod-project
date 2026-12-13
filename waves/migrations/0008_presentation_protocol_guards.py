"""Стражи протокола предъявления на уровне БД (пакет Ф0.3).

Зачем триггеры, если запреты уже есть в модели. Аудит К5-A1 нашёл ровно этот
дефект в стражах контура: закрытая ``save()`` не мешала ни
``QuerySet.update()``, ни ``objects.create()``, ни сырому SQL — «запрещено по
соглашению» на практике означает «разрешено». Поэтому правила пакета Ф0.3
продублированы в БД:

1. **протокол неизменяем** — ``UPDATE`` в ``waves_presentationrecord``
   отклоняется: факт предъявления не переписывается, исправление — новый
   протокол. ``DELETE`` не запрещён намеренно: он нужен каскаду от проекта
   (демо-команда ``--reset``), а активную строку реестра закрывает сигнал
   ``pre_delete`` модели;
2. **исход пишется только доменным сервисом** — ``INSERT`` в
   ``waves_presentationoutcome`` проходит, только если в текущей транзакции
   выставлена настройка ``sod.presentation_outcome_writer = 'on'``. Её ставит
   и сразу снимает единственная функция
   ``waves.domain.presentations.record_outcome``, поэтому исход, созданный
   скриптом, фикстурой или админкой мимо сервиса, отбивается БД;
3. **исход неизменяем** — ``UPDATE`` отклоняется.

Все отказы поднимаются с ``ERRCODE = 'check_violation'``: Django отображает
этот класс ошибок в ``IntegrityError``, то есть вызывающий код видит обычный
отказ ограничения, а не «сломался SQL».

Граница, которая остаётся (и фиксируется, а не замалчивается): прямой
``INSERT`` через ``psql`` с вручную выставленной настройкой БД не отличит от
сервисного вызова — разделять их нечем. Та же граница у
``storage_task_estimate_change`` (миграция ``storage.0068``).

Обратимость: ``reverse_sql`` снимает триггеры и функции.
"""

from django.db import migrations

CREATE_GUARDS = """
CREATE OR REPLACE FUNCTION waves_presentation_record_immutable()
RETURNS trigger
LANGUAGE plpgsql AS $function$
BEGIN
    RAISE EXCEPTION
        'waves_presentationrecord: протокол предъявления неизменяем, UPDATE запрещён'
        USING ERRCODE = 'check_violation';
END;
$function$;

DROP TRIGGER IF EXISTS presentation_record_no_update
    ON waves_presentationrecord;
CREATE TRIGGER presentation_record_no_update
    BEFORE UPDATE ON waves_presentationrecord
    FOR EACH ROW
    EXECUTE FUNCTION waves_presentation_record_immutable();

CREATE OR REPLACE FUNCTION waves_presentation_outcome_service_only()
RETURNS trigger
LANGUAGE plpgsql AS $function$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF coalesce(
            current_setting('sod.presentation_outcome_writer', true), ''
        ) <> 'on' THEN
            RAISE EXCEPTION
                'waves_presentationoutcome: исход предъявления создаётся только сервисом waves.domain.presentations.record_outcome'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    RAISE EXCEPTION
        'waves_presentationoutcome: исход предъявления неизменяем, % запрещён',
        TG_OP
        USING ERRCODE = 'check_violation';
END;
$function$;

DROP TRIGGER IF EXISTS presentation_outcome_insert_guard
    ON waves_presentationoutcome;
CREATE TRIGGER presentation_outcome_insert_guard
    BEFORE INSERT ON waves_presentationoutcome
    FOR EACH ROW
    EXECUTE FUNCTION waves_presentation_outcome_service_only();

DROP TRIGGER IF EXISTS presentation_outcome_no_update
    ON waves_presentationoutcome;
CREATE TRIGGER presentation_outcome_no_update
    BEFORE UPDATE ON waves_presentationoutcome
    FOR EACH ROW
    EXECUTE FUNCTION waves_presentation_outcome_service_only();
"""

DROP_GUARDS = """
DROP TRIGGER IF EXISTS presentation_outcome_no_update
    ON waves_presentationoutcome;
DROP TRIGGER IF EXISTS presentation_outcome_insert_guard
    ON waves_presentationoutcome;
DROP TRIGGER IF EXISTS presentation_record_no_update
    ON waves_presentationrecord;
DROP FUNCTION IF EXISTS waves_presentation_outcome_service_only();
DROP FUNCTION IF EXISTS waves_presentation_record_immutable();
"""


class Migration(migrations.Migration):

    dependencies = [
        ('waves', '0007_presentationrecord_presentationoutcome_and_more'),
    ]

    operations = [
        migrations.RunSQL(sql=CREATE_GUARDS, reverse_sql=DROP_GUARDS),
    ]
