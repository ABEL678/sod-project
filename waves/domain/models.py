"""Модели контура циклов (веха Ф0, пакеты Ф0.1 и Ф0.2).

Ф0.1 «Каркас цикла»: цикл работ — отрезок времени проекта с
обязательной целью в одно предложение (ТЗ 4.0, R1). Все переходы
статусов выполняются только сервисами ``waves.domain.services``; модель
переходов не разрешает, но журнал ``WaveStatusLog`` пишется сервисом при
каждом переходе.

Ф0.2 «Комплект и контроль готовности»: предъявляемый комплект
``Increment`` (R2) со ссылками на версии документов, шаблон контроля
готовности ``DoDTemplate``/``DoDTemplateItem`` и снимок гейта
``DoDItem`` (R3). Состав комплекта ссылается на версии, а не копирует
их: загрузка новой версии документа не меняет уже собранный комплект.

Связь с заданиями — ``storage.DesignTask.wave`` (FK задаётся в
миграции storage; обратная связь — ``design_tasks``).

``presentation_record`` (FK на протокол предъявления) из спецификации
§2.2 заведён пакетом Ф0.3 (миграция ``waves.0007``): поле заполняет
сервис ``waves.domain.presentations.present_increments`` в той же
транзакции, что протокол и статусы ``presented``.

Модели самого протокола (``PresentationRecord``, ``PresentationOutcome``)
лежат в ``waves.domain.presentation_models`` и импортируются в конце
этого модуля: у приложения ``waves`` нет отдельного ``models.py``, модели
регистрирует импорт ``waves.domain.models`` — так же, как модели Ф0.1/Ф0.2
выше.
"""

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.signals import pre_delete
from django.dispatch import receiver

from storage.domain.models import DocumentVersion, Project, Section, User

# Текст отказа — один на все пути удаления (единственный сторож — сигнал).
NON_PLANNED_DELETE_ERROR = (
    'Снять с планирования можно только цикл в статусе «Планируется»'
)


class Wave(models.Model):
    """Цикл работ проекта.

    ``number`` уникален внутри проекта (порядковый номер цикла);
    ``goal`` обязателен: цикл без цели не стартует (инвариант сервиса
    ``start_cycle``, проверяется повторно).

    Физическое удаление допустимо только из «Планируется»; сторож —
    сигнал ``pre_delete`` ниже (``Model.delete()`` не перекрывается:
    ``QuerySet.delete()`` и каскад родителя его не вызывают, и второй
    сторож был бы непроверяемым дублем).
    """

    class Status(models.TextChoices):
        PLANNED = 'planned', 'Планируется'
        IN_PROGRESS = 'in_progress', 'В работе'
        REVIEW = 'review', 'На ревью'
        CLOSED = 'closed', 'Завершён'

    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name='waves',
        verbose_name="Проект",
    )
    number = models.PositiveIntegerField(verbose_name="Номер цикла")
    goal = models.CharField(
        max_length=500,
        verbose_name="Цель цикла",
        help_text="Одно предложение: какой комплект и зачем предъявляем",
    )
    start_date = models.DateField(verbose_name="Дата начала")
    end_date = models.DateField(verbose_name="Дата окончания")
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PLANNED,
        db_index=True,
        verbose_name="Статус",
    )
    # Отнесение цикла к принятому этапу выпуска — пакет С5 (§5.3 шаг 5
    # контракта спайна). Хранится **external_id ГИП**, а не FK на запись
    # ``SpineReleaseStage``: этап живёт в ``storage``, а цикл — проектная
    # сущность; FK протянул бы зависимость контура циклов на спайн и
    # запретил бы отвязку без удаления строки этапа (§5.4 ``cancelled``).
    # Пусто — цикл ни к какому этапу не отнесён (большинство циклов).
    # Инвариант В2: непустое значение автоматика не трогает никогда,
    # независимо от того, кто его поставил (приём этапа или лид вручную).
    release_stage_external_id = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        verbose_name="Этап выпуска (внешний ID)",
        help_text="Отнесение цикла к принятому этапу ГИП (§5.3 шаг 5)",
    )
    created_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='created_waves',
        verbose_name="Создал",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Дата создания")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Дата обновления")

    class Meta:
        ordering = ['number']
        verbose_name = "Цикл работ"
        verbose_name_plural = "Циклы работ"
        constraints = [
            models.UniqueConstraint(
                fields=['project', 'number'],
                name='uniq_wave_number_per_project',
            ),
        ]
        indexes = [
            # Список вкладки «Циклы» фильтрует по проекту и статусу.
            models.Index(
                fields=['project', 'status'],
                name='wave_proj_status_idx',
            ),
            # Лента циклов проекта — сортировка по дате начала.
            models.Index(
                fields=['project', 'start_date'],
                name='wave_proj_start_idx',
            ),
            # Отнесение циклов к этапу (С5). Индекс **частичный**: поле
            # пусто у большинства циклов, поэтому обычный индекс по нему
            # почти целиком состоит из NULL и выборке не помогает. Условие
            # ``IS NOT NULL`` (PostgreSQL) сужает индекс до отнесённых
            # строк — их и ищет отчёт К3 (§5.8).
            models.Index(
                fields=['release_stage_external_id'],
                name='wave_release_stage_idx',
                condition=models.Q(release_stage_external_id__isnull=False),
            ),
        ]

    def __str__(self):
        return f'{self.project.code}: цикл {self.number} — {self.goal[:60]}'

    def save(self, *args, **kwargs):
        """Запрет смены статуса в обход сервисов.

        Единственный разрешённый путь перехода — сервисы
        ``waves.domain.services``; они передают
        ``allow_status_change=True``. Прямая правка ``wave.status`` (в
        том числе из админки) отклоняется: статусная машина живёт в
        сервисе, а не в UI.
        """
        allow_status_change = kwargs.pop('allow_status_change', False)
        if not self._state.adding and not allow_status_change:
            old_status = (
                Wave.objects.filter(pk=self.pk)
                .values_list('status', flat=True)
                .first()
            )
            if old_status is not None and old_status != self.status:
                raise ValidationError(
                    'Статус цикла меняется только сервисами контура циклов'
                )
        super().save(*args, **kwargs)


@receiver(pre_delete, sender=Wave, dispatch_uid='waves_block_non_planned_delete')
def _block_non_planned_wave_delete(sender, instance, **kwargs):
    """Запрет удаления цикла не из «Планируется» — единственная точка.

    ``QuerySet.delete()`` (массовое действие админки «Удалить
    выбранные», ``.filter(...).delete()``) и каскад от
    ``Project.delete()``/``Company.delete()`` идут через коллектор
    Django и ``Model.delete()`` **не вызывают**. Коллектор отправляет
    ``pre_delete`` для каждого объекта до SQL-DELETE и внутри
    транзакции удаления, поэтому проверка здесь закрывает все
    ORM-пути, включая прямой вызов ``Collector.delete()``.

    Статус перечитывается из БД под блокировкой строки: инстанс в
    памяти мог устареть (цикл запущен параллельным запросом), и
    проверка по ``instance.status`` пропустила бы удаление «живого»
    цикла (TOCTOU). Отсутствующая строка тоже считается расхождением.

    Отказ приходит изнутри транзакции удаления: если вызов сделан
    внутри ``atomic()`` и ошибка перехватывается, транзакция уже
    помечена на откат — вызывающий код должен обернуть удаление в
    собственный ``atomic()`` (savepoint), как это делают админка
    ``storage.admin`` и команда ``create_demo_project``.
    """
    current = (
        Wave.objects.select_for_update()
        .filter(pk=instance.pk)
        .values_list('status', flat=True)
        .first()
    )
    if current != Wave.Status.PLANNED:
        raise ValidationError(NON_PLANNED_DELETE_ERROR)


class WaveStatusLog(models.Model):
    """Журнал смены статусов цикла (по образцу DesignTaskStatusLog).

    Записи только добавляются; пишет сервис при каждом переходе
    статусной машины. ``old_status``/``new_status`` — значения
    ``Wave.Status``.
    """

    wave = models.ForeignKey(
        Wave,
        on_delete=models.CASCADE,
        related_name='status_logs',
        verbose_name="Цикл",
    )
    old_status = models.CharField(max_length=20, verbose_name="Прежний статус")
    new_status = models.CharField(max_length=20, verbose_name="Новый статус")
    changed_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='wave_status_logs',
        verbose_name="Кто изменил",
    )
    comment = models.TextField(blank=True, default='', verbose_name="Комментарий")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Дата создания")

    class Meta:
        ordering = ['created_at']
        verbose_name = "Запись истории статусов цикла"
        verbose_name_plural = "История статусов циклов"

    def __str__(self):
        return f'{self.old_status} → {self.new_status} ({self.wave_id})'


# =====================================================================
# Пакет Ф0.2 «Комплект и контроль готовности» (спека 4.0, §2.2)
# =====================================================================

# Текст отказа — один на все пути (модель и сервис).
INCREMENT_STATUS_CHANGE_ERROR = (
    'Статус комплекта меняется только сервисами контура циклов'
)


class DoDKind(models.TextChoices):
    """Вид пункта контроля готовности (общий для шаблона и снимка).

    Задаёт не только подпись, но и роль, закрывающую пункт: матрица
    прав живёт в сервисе ``waves.domain.increments`` (спека §3).
    """

    NORMOCONTROL = 'normocontrol', 'Нормоконтроль'
    INTERNAL_CHECK = 'internal_check', 'Внутренняя проверка'
    COMPLETENESS = 'completeness', 'Комплектность'
    GIP_SIGN = 'gip_sign', 'Подпись ГИПа'
    XML_CHECK = 'xml_check', 'XML-проверка'
    SECTION_READINESS = 'section_readiness', 'Готовность раздела'
    CUSTOM = 'custom', 'Особый пункт'


class DoDTemplateScope(models.TextChoices):
    """Область применения шаблона контроля готовности."""

    PD = 'pd', 'Проектная документация'
    RD = 'rd', 'Рабочая документация'
    CUSTOM = 'custom', 'Особая'


class DoDTemplate(models.Model):
    """Шаблон контроля готовности (источник чек-листа комплекта).

    Активный шаблон — один в ПРЕДЕЛАХ СВОЕЙ ОРГАНИЗАЦИИ (аудит 2026-12-20,
    M-1: раньше шаблон был один глобально, и админ/ГИП любой компании SaaS
    правил чек-лист всех остальных). Компании принадлежит свой шаблон
    (``company``); ``company IS NULL`` — системный шаблон: он служит
    резервом для компаний без своего активного и правится только
    superuser'ом (правило в ``waves.domain.dod``). Разрешение активного:
    свой активный компании, иначе системный (``get_active_template``).
    Включение нового снимает ``is_active`` с активного того же скоупа
    (сервис ``activate_dod_template``), а частичные уникальные индексы
    ``uniq_active_dod_template_company``/``_global`` не дают обойти правило
    в обход сервиса. Комплект получает **снимок** пунктов при создании:
    правка шаблона уже собранные комплекты не меняет.
    """

    name = models.CharField(max_length=100, verbose_name="Название шаблона")
    scope = models.CharField(
        max_length=20,
        choices=DoDTemplateScope.choices,
        default=DoDTemplateScope.PD,
        verbose_name="Область применения",
    )
    is_active = models.BooleanField(default=False, verbose_name="Активный")
    # Компания-владелец шаблона (M-1, аудит 2026-12-20). NULL — системный
    # шаблон (сид миграции 0003 остаётся системным): резервный активный для
    # компаний без своего и эталон набора пунктов. Правит — только superuser.
    company = models.ForeignKey(
        'storage.Company',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='dod_templates',
        verbose_name="Компания-владелец",
    )
    # Сид активного шаблона создаётся миграцией без пользователя,
    # поэтому автор допускает NULL (спека §2.2 поле не оговаривает).
    created_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='created_dod_templates',
        verbose_name="Создал",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Дата создания")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Дата обновления")

    class Meta:
        ordering = ['name', 'pk']
        verbose_name = "Шаблон контроля готовности"
        verbose_name_plural = "Шаблоны контроля готовности"
        indexes = [
            models.Index(fields=['company', 'is_active']),
        ]
        constraints = [
            # Активный шаблон — один НА КОМПАНИЮ (спека §2.2 + M-1): два
            # частичных уникальных индекса вместо прежнего глобального.
            # Company-скоуп: одна активная строка на компанию.
            models.UniqueConstraint(
                fields=['company'],
                condition=models.Q(is_active=True),
                name='uniq_active_dod_template_company',
            ),
            # Системный скоуп: не более одного активного шаблона с NULL-компанией.
            models.UniqueConstraint(
                fields=['is_active'],
                condition=models.Q(is_active=True, company__isnull=True),
                name='uniq_active_dod_template_global',
            ),
        ]

    def __str__(self):
        return f'{self.name} ({self.get_scope_display()})'


class DoDTemplateItem(models.Model):
    """Пункт шаблона контроля готовности.

    ``order`` задаёт порядок снимка в комплекте, ``is_required`` —
    обязательность пункта для перехода «Готов». ``section`` заполняется
    только для ``kind='section_readiness'`` и задаёт раздел, готовность
    которого подтверждается.
    """

    template = models.ForeignKey(
        DoDTemplate,
        on_delete=models.CASCADE,
        related_name='items',
        verbose_name="Шаблон",
    )
    label = models.CharField(max_length=255, verbose_name="Пункт")
    kind = models.CharField(
        max_length=20,
        choices=DoDKind.choices,
        default=DoDKind.CUSTOM,
        verbose_name="Вид пункта",
    )
    section = models.ForeignKey(
        Section,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='dod_template_items',
        verbose_name="Раздел",
    )
    order = models.PositiveIntegerField(default=1, verbose_name="Порядок")
    is_required = models.BooleanField(default=True, verbose_name="Обязательный")

    class Meta:
        ordering = ['order', 'pk']
        verbose_name = "Пункт шаблона контроля готовности"
        verbose_name_plural = "Пункты шаблонов контроля готовности"

    def __str__(self):
        return f'{self.order}. {self.label}'


INCREMENT_EXTERNAL_ID_TEMPLATE = 'inc:{project_code}:{number}'


def increment_external_id(project_code, number) -> str:
    """``external_id`` комплекта по формату §1.2 контракта спайна (ред. 2.6).

    Идентификатор присваивает **сторона-источник** — СОД (§1.2: «кто
    присваивает — сторона-источник; присвоенный ``external_id`` неизменяем и
    не переиспользуется»). Формат — рекомендация §1.2 дословно:
    ``inc:{project_code}:{number}``. Номер уникален в пределах проекта
    (``uniq_increment_number_per_project``), поэтому строка уникальна в
    ``(project, source)`` — ровно то, что требует §7.2 от реестра
    ``spine_external_id``. Ширина: ``inc:`` + код проекта (≤50) + ``:`` + номер
    (≤10) < 100 символов поля, усечение не нужно.
    """
    return INCREMENT_EXTERNAL_ID_TEMPLATE.format(
        project_code=project_code, number=number,
    )


class IncrementNumberSequence(models.Model):
    """Монотонная выдача номеров комплектов в пределах проекта (правка K-1).

    Зачем отдельная таблица. Номер комплекта — часть его ``external_id``
    (``inc:{project_code}:{number}``, формат-рекомендация §1.2 контракта), а
    присвоенный идентификатор «неизменяем и не переиспользуется» (§1.2).
    ``max(number) + 1`` этого не обеспечивал: физически удалённый комплект
    исчезает из таблицы вместе со своим номером, и следующая сборка получила бы
    тот же ``external_id`` для **другого** объекта. Счётчик хранит наибольший
    выданный номер и растёт в :meth:`Increment.save` на **любой** вставке — в
    том числе когда комплект заведён в обход сервиса и когда строку реестра
    ``spine_external_id`` записать не удалось. Удаление комплекта счётчик не
    откатывает, поэтому номер остаётся занятым навсегда.

    Строка создаётся лениво (первая вставка комплекта в проекте); проекты без
    комплектов строки не имеют.
    """

    project = models.OneToOneField(
        Project,
        on_delete=models.CASCADE,
        related_name='increment_number_sequence',
        verbose_name="Проект",
    )
    last_number = models.PositiveIntegerField(
        default=0,
        verbose_name="Наибольший выданный номер",
    )
    updated_at = models.DateTimeField(
        auto_now=True, verbose_name="Дата обновления",
    )

    class Meta:
        verbose_name = "Счётчик номеров комплектов"
        verbose_name_plural = "Счётчики номеров комплектов"

    def __str__(self):
        return f'{self.project.code}: номера до {self.last_number}'


def increment_number_high_water(project) -> int:
    """Наибольший номер, когда-либо выданный в проекте (правка K-1)."""
    if project is None or project.pk is None:
        return 0
    return (
        IncrementNumberSequence.objects
        .filter(project=project)
        .values_list('last_number', flat=True)
        .first()
        or 0
    )


def reserve_increment_number(project, number) -> None:
    """Занять номер в счётчике проекта (правка K-1).

    Только вверх: ``last_number`` не уменьшается, поэтому удаление комплекта
    номер не освобождает. Условный ``UPDATE`` вместо чтения-записи — операция
    идемпотентна и не откатывает уже выданный номер при гонке.
    """
    if project is None or project.pk is None or not number:
        return
    IncrementNumberSequence.objects.get_or_create(project=project)
    IncrementNumberSequence.objects.filter(
        project=project, last_number__lt=number,
    ).update(last_number=number)


class Increment(models.Model):
    """Предъявляемый комплект (R2, спека §2.2).

    Комплект собирается из существующих версий документов проекта
    (``IncrementItem`` — ссылки, не копии) и проходит контроль
    готовности (``DoDItem``). Статусная машина:

    ``draft → ready`` — только ``mark_ready`` при закрытых обязательных
    пунктах гейта (Ф0.2). Переходы ``ready → presented`` и исходы
    протокола (``accepted`` / ``accepted_with_remarks`` / ``rejected``,
    возврат в ``draft``) — пакет Ф0.3; значения статусов заведены
    сразу, чтобы миграция Ф0.3 не меняла перечень.

    Прямая смена статуса в обход сервисов отклоняется ``save()``
    (``allow_status_change``), как у ``Wave``.
    """

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Черновик'
        READY = 'ready', 'Готов'
        PRESENTED = 'presented', 'Предъявлен'
        ACCEPTED = 'accepted', 'Принят'
        ACCEPTED_WITH_REMARKS = 'accepted_with_remarks', 'Принят с замечаниями'
        REJECTED = 'rejected', 'Отклонён'
        # Промежуточное состояние комплекта по решению владельца 16.12.2026:
        # «Промежуточные состояния комплектов/томов: на согласовании,
        # аннулирован». «На согласовании» — это уже существующий
        # ``PRESENTED`` (подпись в статусах А/В/С — «На согласовании»,
        # см. ``waves.domain.presentation_statuses``); «аннулирован» —
        # отдельное значение, второй статусной машины не заводим.
        ANNULLED = 'annulled', 'Аннулирован'

    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name='increments',
        verbose_name="Проект",
    )
    wave = models.ForeignKey(
        Wave,
        on_delete=models.PROTECT,
        related_name='increments',
        verbose_name="Цикл",
    )
    number = models.PositiveIntegerField(verbose_name="Номер комплекта")
    name = models.CharField(max_length=255, verbose_name="Название комплекта")
    status = models.CharField(
        max_length=30,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
        verbose_name="Статус",
    )
    external_id = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        db_index=True,
        verbose_name="Внешний ID",
    )
    # Протокол, которым комплект предъявлен (пакет Ф0.3, спека §2.2).
    # SET_NULL, а не CASCADE: удаление протокола не должно уносить комплект —
    # факт предъявления исчезает, а сам комплект остаётся в цикле. Поле
    # заполняет единственный сервис ``present_increments``.
    presentation_record = models.ForeignKey(
        'waves.PresentationRecord',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='presented_increments',
        verbose_name="Протокол предъявления",
    )
    note = models.TextField(blank=True, default='', verbose_name="Примечание")
    created_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='created_increments',
        verbose_name="Создал",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Дата создания")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Дата обновления")

    class Meta:
        ordering = ['number']
        verbose_name = "Предъявляемый комплект"
        verbose_name_plural = "Предъявляемые комплекты"
        constraints = [
            models.UniqueConstraint(
                fields=['project', 'number'],
                name='uniq_increment_number_per_project',
            ),
        ]

    def __str__(self):
        return f'{self.project.code}: комплект {self.number} — {self.name}'

    @property
    def status_abc(self) -> str:
        """Статус комплекта А/В/С (решение владельца 16.12.2026).

        ``''`` — статуса ещё нет (черновик/готов); ``in_review`` — «на
        согласовании» (предъявлен); ``annulled`` — «аннулирован». Правило
        отображения — ``waves.domain.presentation_statuses``.
        """
        from waves.domain.presentation_statuses import increment_status
        return increment_status(self)

    def save(self, *args, **kwargs):
        """Запрет смены статуса в обход сервисов (как у ``Wave``).

        Заодно исполняются инварианты ред. 2.6 (``К3-6`` + правка K-1):

        1. **комплекта без ``external_id`` не бывает** — пустое значение при
           вставке заполняется по формату §1.2. Пустая строка недопустима:
           ГИП отклоняет весь снимок К3, если у комплекта пустой
           ``external_id`` (§4), то есть один недозаполненный комплект прячет
           от ГИПа весь этап;
        2. **идентификатор занимается на любом пути создания** — номер уходит в
           монотонный счётчик проекта, а строка реестра ``spine_external_id``
           пишется здесь же (``claim_increment_identity``). Реестр может
           отказать (конфликт размеченного вручную идентификатора) — тогда
           факт уходит WARNING-ом; номер при этом уже занят счётчиком, поэтому
           повторного использования не будет;
        3. **номер не переиспользуется после удаления** — счётчик не
           откатывается (``delete_draft_increment`` строку счётчика не
           трогает);
        4. **занятость номера проверяется до вставки** (правка H-1) — в том
           числе когда вызывающий задал ``number`` (или ``external_id``) явно:
           проверяются история реестра и счётчик, и при занятом номере
           создание отклоняется ``ValidationError`` до ``INSERT``. Иначе явный
           номер удалённого комплекта проходил бы мимо проверки личности
           реестра (она смотрит только активную строку) и ``external_id``
           уезжал бы на новый объект — обход §1.2.

        ``bulk_create`` и ``QuerySet.update()`` ``save()`` обходят — это общий
        контракт Django, а не оговорка этого инварианта; путь импорта данных
        обязан идти через ORM-объекты.

        Штатный путь — ``create_increment``: он выдаёт номер сервисом,
        присваивает идентификатор и регистрирует его в реестре в той же
        транзакции (отказ реестра откатывает комплект).
        """
        allow_status_change = kwargs.pop('allow_status_change', False)
        is_new = self._state.adding
        # Локальный импорт: ``increment_registry`` импортирует эту модель на
        # уровне модуля — обратный импорт был бы циклическим.
        if is_new:
            from waves.domain.increment_registry import (
                claim_increment_identity,
                reserve_increment_identity,
            )

            # H-1/H-2: занятость номера проверяется и номер занимается **до**
            # вставки, порядок блокировок — проект → счётчик.
            reserve_increment_identity(self)
        if is_new and not self.external_id:
            if self.number is not None and self.project_id is not None:
                self.external_id = increment_external_id(
                    self.project.code, self.number,
                )
        if not is_new and not allow_status_change:
            old_status = (
                Increment.objects.filter(pk=self.pk)
                .values_list('status', flat=True)
                .first()
            )
            if old_status is not None and old_status != self.status:
                raise ValidationError(INCREMENT_STATUS_CHANGE_ERROR)
        super().save(*args, **kwargs)
        if is_new:
            claim_increment_identity(self)


@receiver(pre_delete, sender=Increment, dispatch_uid='waves_close_increment_row')
def _close_increment_registration_on_delete(sender, instance, **kwargs):
    """Закрыть строку реестра при удалении комплекта — единственная точка (H-3).

    До правки строку реестра закрывал только сервис
    ``delete_draft_increment``, поэтому любой другой путь удаления
    (``QuerySet.delete()``, админское массовое действие, каскад) оставлял
    активную строку на несуществующий объект: ``list_external_ids`` с
    ``active_only=True`` показывал призрак, а отчёт о дублях врал. Механизм
    «на уровне модели» уже выбран для K-1 (``save()``), здесь — тот же приём,
    по образцу ``_block_non_planned_wave_delete``: ``QuerySet.delete()`` и
    каскад идут через коллектор Django, ``Model.delete()`` не вызывают, а
    ``pre_delete`` отправляется для каждого объекта до SQL-DELETE.

    Строка **не удаляется**, а закрывается (``is_active=False``,
    ``superseded_at``): занятость номера и запрет переиспользования
    ``external_id`` держатся на истории реестра (§7.2), поэтому закрытие
    здесь только убирает объект из активных соответствий.
    """
    # Локальный импорт: ``increment_registry`` импортирует эту модель на
    # уровне модуля — обратный импорт был бы циклическим.
    from waves.domain.increment_registry import close_increment_registration

    close_increment_registration(instance)


class IncrementItem(models.Model):
    """Позиция состава комплекта — ссылка на версию документа.

    Копий файлов нет: состав хранит ``DocumentVersion`` целиком,
    поэтому новая версия того же документа состав не меняет (R2,
    правило 0.3.2).
    """

    increment = models.ForeignKey(
        Increment,
        on_delete=models.CASCADE,
        related_name='items',
        verbose_name="Комплект",
    )
    document_version = models.ForeignKey(
        DocumentVersion,
        on_delete=models.PROTECT,
        related_name='increment_items',
        verbose_name="Версия документа",
    )
    comment = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name="Комментарий",
    )

    class Meta:
        ordering = ['pk']
        verbose_name = "Позиция состава комплекта"
        verbose_name_plural = "Позиции состава комплекта"
        constraints = [
            models.UniqueConstraint(
                fields=['increment', 'document_version'],
                name='uniq_increment_item_version',
            ),
        ]

    def __str__(self):
        return f'{self.increment_id}: {self.document_version_id}'


class IncrementStatusLog(models.Model):
    """Журнал смены статусов комплекта (по образцу DesignTaskStatusLog)."""

    increment = models.ForeignKey(
        Increment,
        on_delete=models.CASCADE,
        related_name='status_logs',
        verbose_name="Комплект",
    )
    old_status = models.CharField(max_length=30, verbose_name="Прежний статус")
    new_status = models.CharField(max_length=30, verbose_name="Новый статус")
    changed_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='increment_status_logs',
        verbose_name="Кто изменил",
    )
    comment = models.TextField(blank=True, default='', verbose_name="Комментарий")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Дата создания")

    class Meta:
        ordering = ['created_at']
        verbose_name = "Запись истории статусов комплекта"
        verbose_name_plural = "История статусов комплектов"

    def __str__(self):
        return f'{self.old_status} → {self.new_status} ({self.increment_id})'


class DoDItem(models.Model):
    """Пункт гейта комплекта — снимок пункта шаблона.

    Снимок создаётся при сборке комплекта и дальше от шаблона не
    зависит: правка шаблона открытые комплекты не меняет. Для
    ``kind='section_readiness'`` пункт заводится по каждому разделу,
    чьи документы вошли в состав, и закрывается руководителем группы
    этого раздела (или ГИПом/админом).
    """

    increment = models.ForeignKey(
        Increment,
        on_delete=models.CASCADE,
        related_name='dod_items',
        verbose_name="Комплект",
    )
    label = models.CharField(max_length=255, verbose_name="Пункт")
    kind = models.CharField(
        max_length=20,
        choices=DoDKind.choices,
        default=DoDKind.CUSTOM,
        verbose_name="Вид пункта",
    )
    section = models.ForeignKey(
        Section,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='dod_items',
        verbose_name="Раздел",
    )
    order = models.PositiveIntegerField(default=1, verbose_name="Порядок")
    is_required = models.BooleanField(default=True, verbose_name="Обязательный")
    is_done = models.BooleanField(default=False, verbose_name="Закрыт")
    done_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='closed_dod_items',
        verbose_name="Кто закрыл",
    )
    done_at = models.DateTimeField(null=True, blank=True, verbose_name="Когда закрыт")
    comment = models.TextField(blank=True, default='', verbose_name="Комментарий")

    class Meta:
        ordering = ['order', 'pk']
        verbose_name = "Пункт контроля готовности комплекта"
        verbose_name_plural = "Пункты контроля готовности комплекта"
        constraints = [
            models.UniqueConstraint(
                fields=['increment', 'order', 'label'],
                name='uniq_dod_item_order_label',
            ),
        ]

    def __str__(self):
        return f'{self.order}. {self.label}'

# =====================================================================
# Пакет Ф0.3 «Предъявление» (спека 4.0, §2.2, §7)
# =====================================================================
# Регистрация моделей протокола предъявления. Импорт в конце модуля, а не
# выше: ``presentation_models`` импортирует ``Increment``/``Wave`` отсюда, и
# обратный импорт на уровне модуля был бы циклическим. У приложения ``waves``
# нет отдельного ``models.py``, поэтому Django узнаёт о моделях только через
# этот модуль — импорт является регистрацией, а не «подключением для
# удобства».
from waves.domain.presentation_models import (  # noqa: E402,F401
    PresentationOutcome,
    PresentationRecord,
    presentation_external_id,
)

# Пакет Ф2.1 «Состав работ и оценки», шаг 3 (R8-часть 2): журнал возврата
# замечаний предъявления. Импорт-регистрация по той же причине, что и выше:
# модуль журнала импортирует модели протокола и цикла.
from waves.domain.presentation_return_models import (  # noqa: E402,F401
    PresentationRemarkReturn,
)
