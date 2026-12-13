"""Модели протокола предъявления (пакет Ф0.3, спека 4.0 §2.2, §7).

Источник состава моделей — ``docs/MASTER_SPEC_4.0.md`` §7 (строки таблицы
«модели данных»): ``PresentationRecord`` (номер, дата, участники; состав — через
исходы, не дублируется) и ``PresentationOutcome`` (исход по комплекту:
``accepted`` / ``accepted_with_remarks`` / ``rejected``). Перечень исходов
**не выдуман**: он совпадает с перечнем, закреплённым в спеке §7 и в статусной
машине комплекта (§2.2), минус статус ``presented`` (предъявление — не исход).

Идентификатор протокола — ``pres:{project_code}:{number}``: формат-рекомендация
§1.2 контракта спайна (``docs/SPINE_CONTRACTS_K1_K5.md``:180) и требование
§1.1/:510 — К5 отдаёт ``presentation.external_id`` непустым, а присваивает его
сторона-источник, то есть СОД. Поэтому у модели есть поле ``external_id``
(в таблице спеки §7 его нет, но без него К5 нечем наполнить) и номер, который
**не переиспользуется** (§1.2): занятость держит реестр ``spine_external_id``
(``waves.domain.presentation_registry``), а не ``max(number) + 1``.

Связь с этапом выпуска — через цикл (``record.wave.release_stage_external_id``):
своего поля этапа у протокола нет намеренно. В СОД этап — не проектная
сущность, а отнесение цикла (§5.3, пакет С5), и К5 фильтруется по этапу тем же
запросом, что К3: ``waves.domain.k3_sets.stage_wave_ids`` → ``wave_id__in``.
Второе поле этапа на протоколе завело бы вторую правду об отнесении: протокол
цикла с этапом A и собственный этап B разошлись бы молча.

Границы записи (пакет Ф0.3 закрывает дефект, найденный аудитом К5-A1 — «страж
закрывает только ``save()``»):

1. **протокол неизменяем** — ``save()`` на существующей строке отклоняется,
   ``UPDATE`` в обход ORM отбивает триггер БД (миграция ``waves.0007``);
2. **исход пишется только доменным сервисом** — ``save()`` требует
   ``allow_service_write=True`` (его ставит единственная функция
   ``waves.domain.presentations.record_outcome``), ``QuerySet.update()`` и
   ``bulk_create()`` отклоняются на уровне QuerySet, а триггер БД требует
   транзакционную настройку ``sod.presentation_outcome_writer``, которую
   выставляет тот же сервис. Поэтому «обход через ``update()``» и «исход,
   созданный скриптом мимо сервиса» невозможны не по соглашению, а по БД.

   Осознанная граница: прямой ``INSERT`` через ``psql`` с выставленной вручную
   настройкой технически возможен — отличить его от сервисного вызова в БД
   нечем. Это та же граница, что у ``storage_task_estimate_change`` (миграция
   ``0068``), и она зафиксирована, а не замалчивается.

Удаление. Реквизиты протокола не правятся, но физическое удаление не
запрещено: оно нужно каскаду от проекта (демо-команда ``--reset``, удаление
компании). Активную строку реестра при удалении закрывает сигнал
``pre_delete``; сами строки реестра не удаляются, поэтому занятость номера
переживает удаление протокола (§1.2 — «не переиспользуется»).
"""

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models.signals import pre_delete
from django.dispatch import receiver

from storage.domain.models import Project, User
from waves.domain.models import Increment, Wave

#: Отказ «протокол неизменяем» — один текст на все пути правки.
PRESENTATION_RECORD_IMMUTABLE_ERROR = (
    'Протокол предъявления неизменяем: исправление оформляется новым протоколом'
)

#: Отказ «исход пишется только сервисом» — один текст на все пути.
PRESENTATION_OUTCOME_WRITE_ERROR = (
    'Исход предъявления создаётся только доменным сервисом '
    'waves.domain.presentations.record_outcome'
)

#: Отказ «исход неизменяем».
PRESENTATION_OUTCOME_IMMUTABLE_ERROR = (
    'Исход предъявления неизменяем: смена решения оформляется новым протоколом'
)

PRESENTATION_EXTERNAL_ID_TEMPLATE = 'pres:{project_code}:{number}'


def presentation_external_id(project_code, number) -> str:
    """``external_id`` протокола по формату-рекомендации §1.2 контракта.

    Идентификатор присваивает сторона-источник (СОД) один раз; номер уникален
    в пределах проекта (``uniq_presentation_number_per_project``), поэтому
    строка уникальна в ``(project, source)`` — ровно то, что требует §7.2 от
    реестра. Ширина: ``pres:`` + код проекта (≤50) + ``:`` + номер (≤10) < 100
    символов поля, усечение не нужно.
    """
    return PRESENTATION_EXTERNAL_ID_TEMPLATE.format(
        project_code=project_code, number=number,
    )


class PresentationRecord(models.Model):
    """Протокол предъявления комплектов цикла (спека §2.2, §7).

    Протокол — **факт**, а не черновик: он рождается вместе с переходом
    комплектов ``ready → presented`` (единственный писатель —
    ``waves.domain.presentations.present_increments``) и дальше не правится.
    Состав протокола — исходы (``PresentationOutcome``), а не отдельная таблица
    позиций: иначе состав существовал бы в двух местах и расходился бы.
    """

    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name='presentation_records',
        verbose_name="Проект",
    )
    # PROTECT, как у ``Increment.wave``: цикл с протоколом не удаляется —
    # иначе факт предъявления потерял бы своё место в плане работ.
    wave = models.ForeignKey(
        Wave,
        on_delete=models.PROTECT,
        related_name='records',
        verbose_name="Цикл",
    )
    number = models.PositiveIntegerField(verbose_name="Номер протокола")
    external_id = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        db_index=True,
        verbose_name="Внешний ID",
        help_text="pres:{код проекта}:{номер} — присваивает СОД (§1.2)",
    )
    date = models.DateField(verbose_name="Дата предъявления")
    participants = models.TextField(
        verbose_name="Участники",
        help_text="ФИО и роли сторон предъявления",
    )
    created_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='created_presentation_records',
        verbose_name="Создал",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Дата создания")

    class Meta:
        ordering = ['number']
        verbose_name = "Протокол предъявления"
        verbose_name_plural = "Протоколы предъявлений"
        constraints = [
            models.UniqueConstraint(
                fields=['project', 'number'],
                name='uniq_presentation_number_per_project',
            ),
        ]
        indexes = [
            # К5 фильтрует протоколы по этапу через циклы (§5.3): выборка идёт
            # ``wave_id__in``, поэтому индекс по циклу — рабочий.
            models.Index(
                fields=['wave', 'number'],
                name='presentation_wave_number_idx',
            ),
        ]

    def __str__(self):
        return f'{self.project.code}: протокол {self.number} — {self.date}'

    def save(self, *args, **kwargs):
        """Создание протокола: номер, ``external_id`` и строка реестра.

        Правка существующего протокола отклоняется
        (``PRESENTATION_RECORD_IMMUTABLE_ERROR``): реквизиты факта не
        переписываются, исправление — новый протокол.

        При вставке:

        1. номер занимается под блокировкой строки проекта и **не
           переиспользуется** — занятость проверяется по истории реестра
           (``prepare_presentation_identity``); явно заданный номер удалённого
           протокола отклоняется;
        2. ``external_id`` заполняется по формату §1.2, если пуст: К5 обязан
           отдать непустой ``presentation.external_id`` (§4, :798), а пустое
           значение прячет весь снимок;
        3. строка реестра ``spine_external_id`` (``object_type='presentation'``)
           пишется в **той же транзакции**, что вставка: отказ реестра
           откатывает и протокол, поэтому состояния «протокол есть, а
           идентификатор не зарегистрирован» не возникает (§7.2).

        ``bulk_create``/``QuerySet.update()`` ``save()`` обходят — общий
        контракт Django; от переписывания факта их закрывает триггер БД
        (миграция ``waves.0007``).
        """
        if not self._state.adding:
            raise ValidationError(PRESENTATION_RECORD_IMMUTABLE_ERROR)
        # Локальный импорт: реестр протоколов импортирует эту модель на уровне
        # модуля — обратный импорт был бы циклическим.
        from waves.domain.presentation_registry import (
            claim_presentation_identity,
            prepare_presentation_identity,
        )

        with transaction.atomic():
            prepare_presentation_identity(self)
            super().save(*args, **kwargs)
            claim_presentation_identity(self)


@receiver(pre_delete, sender=PresentationRecord,
          dispatch_uid='waves_close_presentation_row')
def _close_presentation_registration_on_delete(sender, instance, **kwargs):
    """Закрыть активную строку реестра удаляемого протокола (§7.2).

    ``QuerySet.delete()`` и каскад родителя ``Model.delete()`` не вызывают, но
    ``pre_delete`` коллектор Django отправляет для каждого объекта до
    SQL-DELETE — тот же приём, что у ``Increment`` (правка H-3). Строка **не
    удаляется**: занятость номера и запрет переиспользования ``external_id``
    держатся на истории реестра, поэтому закрытие только убирает объект из
    активных соответствий.
    """
    from waves.domain.presentation_registry import close_presentation_registration

    close_presentation_registration(instance)


class PresentationOutcomeWriteError(ValueError):
    """Попытка записать исход в обход доменного сервиса."""


class PresentationOutcomeQuerySet(models.QuerySet):
    """Исходы протокола — только вставка через сервис.

    ``update()``/``delete()``/``bulk_create()`` отклоняются на уровне
    QuerySet: «append-only по соглашению» не защищает — одна строка
    ``queryset.update(...)`` молча переписывает решение аттестации, а
    ``bulk_create`` создаёт исход без сервиса, без журнала статуса и без
    проверки статуса комплекта. Дополнительно в БД стоит триггер
    (миграция ``waves.0007``), который отбивает то же самое в обход ORM.
    """

    def update(self, **kwargs):
        raise PresentationOutcomeWriteError(PRESENTATION_OUTCOME_IMMUTABLE_ERROR)

    def delete(self):
        raise PresentationOutcomeWriteError(PRESENTATION_OUTCOME_IMMUTABLE_ERROR)

    def bulk_create(self, *args, **kwargs):
        raise PresentationOutcomeWriteError(PRESENTATION_OUTCOME_WRITE_ERROR)


class PresentationOutcome(models.Model):
    """Исход предъявления по комплекту (спека §2.2, §7).

    Один исход на комплект в протоколе (``uniq_presentation_outcome_once``):
    повторная запись — отказ, а не «вторая строка правды». Смена решения
    оформляется новым протоколом (вопрос владельцу вынесен в записку пакета:
    ТЗ не описывает исправление ошибочного исхода).

    Единственный писатель — ``waves.domain.presentations.record_outcome``:
    он проверяет статус комплекта, пишет исход, переводит комплект в
    ``accepted``/``accepted_with_remarks``/``rejected`` и журналирует переход
    в ``IncrementStatusLog`` одной транзакцией.
    """

    class Outcome(models.TextChoices):
        ACCEPTED = 'accepted', 'Принят'
        ACCEPTED_WITH_REMARKS = 'accepted_with_remarks', 'Принят с замечаниями'
        REJECTED = 'rejected', 'Отклонён'

    record = models.ForeignKey(
        PresentationRecord,
        on_delete=models.CASCADE,
        related_name='outcomes',
        verbose_name="Протокол",
    )
    increment = models.ForeignKey(
        Increment,
        on_delete=models.PROTECT,
        related_name='outcomes',
        verbose_name="Комплект",
    )
    outcome = models.CharField(
        max_length=30,
        choices=Outcome.choices,
        verbose_name="Исход",
    )
    comment = models.TextField(blank=True, default='', verbose_name="Комментарий")
    # Кто и когда записал исход: у протокола есть ``created_by``, но исход
    # может фиксировать другое лицо (секретарь аттестации), а К5 отдаёт
    # замечания и исходы со своими датами.
    created_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='recorded_presentation_outcomes',
        verbose_name="Кто записал",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Дата записи")

    objects = PresentationOutcomeQuerySet.as_manager()

    class Meta:
        ordering = ['record', 'increment']
        verbose_name = "Исход предъявления"
        verbose_name_plural = "Исходы предъявлений"
        constraints = [
            models.UniqueConstraint(
                fields=['record', 'increment'],
                name='uniq_presentation_outcome_once',
            ),
        ]

    def __str__(self):
        return f'протокол {self.record_id}: комплект {self.increment_id} → {self.outcome}'

    def save(self, *args, **kwargs):
        """Вставка исхода — только по запросу доменного сервиса.

        ``allow_service_write=True`` ставит единственная функция
        ``record_outcome``; любой другой путь (админка, скрипт, фикстура)
        отклоняется. Триггер БД проверяет то же самое транзакционной
        настройкой ``sod.presentation_outcome_writer``, поэтому обход через
        ``QuerySet.update()``/``bulk_create``/сырой SQL сервисную функцию не
        обходит.
        """
        allow = kwargs.pop('allow_service_write', False)
        if not self._state.adding:
            raise PresentationOutcomeWriteError(PRESENTATION_OUTCOME_IMMUTABLE_ERROR)
        if not allow:
            raise PresentationOutcomeWriteError(PRESENTATION_OUTCOME_WRITE_ERROR)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PresentationOutcomeWriteError(PRESENTATION_OUTCOME_IMMUTABLE_ERROR)
