"""Оценки заданий в нормо-часах — Ф2.1, R4 (шаг 1).

Источник истины по составу работ и оценкам — ГИП: ``BacklogItem`` приходит в
СОД потоком К1 вниз и сохраняется как
:class:`storage.domain.spine_models.SpineBacklogItem`; ключ обмена —
``external_id`` ГИП (контракт ``docs/SPINE_CONTRACTS_K1_K5.md`` §1.1 — оценки
нормо-часов правда ГИП).

Требование R4: «оценки заданий в нормо-часах (источник — ``BacklogItem`` по
``external_id``; **локальная корректировка с автором**)». Отсюда три решения
этой модели:

1. Оценка живёт **на задании СОД** (``DesignTask``), потому что скорость цикла
   считается по заданиям принятых комплектов, а сам расчёт — следующий шаг
   Ф2.1/Ф2.2; здесь важно, чтобы данные для него уже были.
2. Связь с ГИП — **через ``external_id`` элемента состава работ**, а не через
   FK на ``spine_backlog_item``: состав работ К1 — миррор присланного ГИП
   (пакет К1 принят, контракт спайна этот шаг не трогает), а элемент может
   быть переслан повторно с новой версией факта. Ключ обмена — ``external_id``,
   и он же хранится рядом с оценкой.
3. Локальная корректировка **с автором и прежним значением**: на строке
   текущей оценки видны автор и ``previous_norm_hours`` (что было до
   последнего изменения) — без джойна истории, чтобы список заданий читался
   одним запросом; полная история изменений — в
   :class:`TaskEstimateChange` (append-only).
"""

from decimal import Decimal

from django.conf import settings
from django.db import models

# Границы оценки — единственный источник для сервиса, модели и миграции.
# Нижняя — шаг квантования поля (``decimal_places=2``), верхняя — предел
# ``DecimalField(max_digits=10, decimal_places=2)``: больше в поле физически
# не влезет, поэтому «принять и обрезать» хуже, чем отказать.
NORM_HOURS_MIN = Decimal('0.01')
NORM_HOURS_MAX = Decimal('99999.99')
NORM_HOURS_QUANTUM = Decimal('0.01')


class EstimateHistoryImmutable(ValueError):
    """Попытка изменить/удалить строку истории оценок (append-only)."""


class TaskEstimate(models.Model):
    """Текущая оценка задания в нормо-часах (локальная корректировка с автором).

    Одна строка на задание (``uniq_task_estimate_task``): скорость цикла и
    форма 10 читают оценку задания, а не набор частичных оценок. Если у
    задания несколько элементов состава работ, ``backlog_external_id``
    указывает на тот, оценку которого СОД корректирует (на шаге 1 Ф2.1 —
    один элемент на задание; расширение до нескольких строк потребует
    отдельного решения владельца и смены уникальности).
    """

    class Source(models.TextChoices):
        # Значение равно оценке ГИП, принятой по К1.
        GIP = 'gip', 'Из ГИП'
        # Значение отличается от оценки ГИП — локальная корректировка СОД.
        LOCAL = 'local', 'Локальная корректировка'

    class GipDecision(models.TextChoices):
        """Решение человека по расхождению «локальная оценка ↔ снимок ГИП».

        Автоматики здесь нет и быть не должно (решение владельца 23.12.2026):
        снимок ГИП **никогда** не перетирает локальную оценку сам, а принять
        значение ГИП или оставить своё — явный выбор человека с записью в
        историю (кто, когда, что и почему).
        """

        NONE = '', 'Решение не принято'
        ACCEPTED_GIP = 'accepted_gip', 'Принято значение ГИП'
        KEPT_LOCAL = 'kept_local', 'Оставлено локальное значение'

    project = models.ForeignKey(
        'storage.Project',
        on_delete=models.CASCADE,
        related_name='task_estimates',
        verbose_name='Проект',
    )
    task = models.ForeignKey(
        'storage.DesignTask',
        on_delete=models.CASCADE,
        related_name='estimates',
        verbose_name='Задание',
    )
    # Ключ обмена К1: ``external_id`` элемента состава работ ГИП. Пустая
    # строка — задание без элемента состава работ (локальное задание СОД).
    backlog_external_id = models.CharField(
        max_length=100,
        blank=True,
        default='',
        verbose_name='Внешний ID элемента состава работ (ГИП)',
    )
    norm_hours = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        verbose_name='Оценка, нормо-часы',
    )
    # Значение до последнего изменения: требование R4 «видно, какое значение
    # было до этого» без чтения истории. None — оценка ещё не менялась.
    previous_norm_hours = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        default=None,
        verbose_name='Прежняя оценка, нормо-часы',
    )
    # Оценка ГИП на момент привязки/изменения — чтобы расхождение
    # «ГИП прислал X, СОД поставил Y» было видно без чтения реестра К1.
    gip_norm_hours = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        default=None,
        verbose_name='Оценка ГИП, нормо-часы',
    )
    source = models.CharField(
        max_length=10,
        choices=Source.choices,
        default=Source.LOCAL,
        verbose_name='Источник значения',
    )
    # --- Ручное разрешение расхождения «локальное ↔ снимок ГИП» -------------
    # Пометка живёт на строке текущей оценки (чтобы список заданий читался
    # одним запросом), автор/время/причина — и здесь, и в append-only истории.
    # Решение действует, пока действует снимок, к которому оно принято: при
    # новом снимке К1 и при новой локальной правке пометка снимается
    # (``sync_gip_snapshots`` / ``set_estimate``), иначе «согласовано» висело
    # бы на другом числе.
    gip_decision = models.CharField(
        max_length=20,
        choices=GipDecision.choices,
        blank=True,
        default=GipDecision.NONE,
        verbose_name='Решение по расхождению с ГИП',
    )
    gip_decision_gip_value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        default=None,
        verbose_name='Снимок ГИП, к которому принято решение',
    )
    gip_decision_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='gip_discrepancy_decisions',
        verbose_name='Кто решил расхождение',
    )
    gip_decision_at = models.DateTimeField(
        null=True,
        blank=True,
        default=None,
        verbose_name='Когда решено расхождение',
    )
    gip_decision_comment = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name='Почему так решено',
    )
    # Автор изменения. SET_NULL, а не PROTECT: увольнение сотрудника не
    # должно блокировать задания, но история изменений хранит автора
    # отдельной строкой (TaskEstimateChange.author — PROTECT).
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='authored_task_estimates',
        verbose_name='Кто изменил',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Дата создания')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Дата изменения')

    class Meta:
        db_table = 'storage_task_estimate'
        ordering = ['task_id']
        constraints = [
            models.UniqueConstraint(
                fields=['project', 'task'],
                name='uniq_task_estimate_task',
            ),
            # Границы держатся в БД, а не только в сервисе: мусор нельзя
            # вставить мимо API (скрипт/ORM/админка) — иначе он попадёт в
            # агрегаты К4 и в форму 10.
            models.CheckConstraint(
                condition=(
                    models.Q(norm_hours__gte=NORM_HOURS_MIN)
                    & models.Q(norm_hours__lte=NORM_HOURS_MAX)
                ),
                name='task_estimate_norm_hours_range',
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(previous_norm_hours__isnull=True)
                    | (
                        models.Q(previous_norm_hours__gte=NORM_HOURS_MIN)
                        & models.Q(previous_norm_hours__lte=NORM_HOURS_MAX)
                    )
                ),
                name='task_estimate_previous_range',
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(gip_norm_hours__isnull=True)
                    | (
                        models.Q(gip_norm_hours__gte=Decimal('0'))
                        & models.Q(gip_norm_hours__lte=NORM_HOURS_MAX)
                    )
                ),
                name='task_estimate_gip_range',
            ),
        ]
        indexes = [
            # Чтение оценок проекта по циклу: фильтр «по циклам» и будущая
            # скорость цикла (К4) идут через проектные/цикловые выборки.
            models.Index(
                fields=['project', 'backlog_external_id'],
                name='task_estimate_backlog_idx',
            ),
        ]
        verbose_name = 'Оценка задания (нормо-часы)'
        verbose_name_plural = 'Оценки заданий (нормо-часы)'

    def __str__(self):
        return f'{self.task_id}: {self.norm_hours} н/ч'

    @property
    def is_local_adjustment(self) -> bool:
        """Отличается ли локальная оценка от присланной ГИП."""
        return (
            self.source == self.Source.LOCAL
            and self.gip_norm_hours is not None
            and self.norm_hours != self.gip_norm_hours
        )

    @property
    def has_author_history(self) -> bool:
        """Было ли уже изменение оценки (есть прежнее значение)."""
        return self.previous_norm_hours is not None

    @property
    def has_open_discrepancy(self) -> bool:
        """Есть ли **неразрешённое** расхождение локальной оценки со снимком ГИП.

        Расхождение — факт (снимок ГИП ≠ локальное значение). Разрешённым оно
        становится только явным решением человека: либо значение ГИП принято
        (тогда числа уже равны и расхождения нет), либо человек оставил своё —
        пометка ``kept_local``. Автоматически это не гаснет.
        """
        if self.gip_norm_hours is None or self.norm_hours == self.gip_norm_hours:
            return False
        return self.gip_decision != self.GipDecision.KEPT_LOCAL

    def decision_is_fresh(self) -> bool:
        """Относится ли записанное решение к текущему снимку ГИП."""
        if self.gip_decision == self.GipDecision.NONE:
            return False
        return self.gip_decision_gip_value == self.gip_norm_hours

    def as_dict(self) -> dict:
        """Представление для JSON-API: числа строками, даты ISO 8601."""
        return {
            'id': self.pk,
            'task_id': self.task_id,
            'backlog_external_id': self.backlog_external_id,
            'norm_hours': str(self.norm_hours),
            'previous_norm_hours': (
                None if self.previous_norm_hours is None
                else str(self.previous_norm_hours)
            ),
            'gip_norm_hours': (
                None if self.gip_norm_hours is None else str(self.gip_norm_hours)
            ),
            'source': self.source,
            'source_label': self.get_source_display(),
            'is_local_adjustment': self.is_local_adjustment,
            # Ручное разрешение расхождения с ГИП: пометка + кто/когда/почему.
            'has_open_discrepancy': self.has_open_discrepancy,
            'gip_decision': self.gip_decision,
            'gip_decision_label': self.get_gip_decision_display(),
            'gip_decision_gip_value': (
                None if self.gip_decision_gip_value is None
                else str(self.gip_decision_gip_value)
            ),
            'gip_decision_by_id': self.gip_decision_by_id,
            'gip_decision_by_name': (
                None if self.gip_decision_by is None
                else (
                    self.gip_decision_by.get_full_name()
                    or self.gip_decision_by.username
                )
            ),
            'gip_decision_at': (
                None if self.gip_decision_at is None
                else self.gip_decision_at.isoformat()
            ),
            'gip_decision_comment': self.gip_decision_comment,
            'author_id': self.author_id,
            'author_name': (
                None if self.author is None
                else (self.author.get_full_name() or self.author.username)
            ),
            'updated_at': self.updated_at.isoformat(),
        }


class TaskEstimateChangeQuerySet(models.QuerySet):
    """История оценок — append-only: правка и удаление строк запрещены.

    Запрет стоит на уровне модели/QuerySet, потому что «append-only по
    соглашению» не защищает: один ``queryset.update(...)`` переписал бы
    историю молча. Дополнительно в БД стоит триггер (миграция ``0068``),
    который отбивает ``UPDATE``/``DELETE`` в обход ORM.
    """

    def update(self, **kwargs):
        raise EstimateHistoryImmutable(
            'история оценок append-only: изменение строк запрещено'
        )

    def delete(self):
        raise EstimateHistoryImmutable(
            'история оценок append-only: удаление строк запрещено'
        )


class TaskEstimateChange(models.Model):
    """История изменений оценки задания — append-only (R4, «с автором»).

    Одна строка на **фактическое** изменение. Записываются три вида событий
    (``kind``):

    * ``value`` — изменилось само значение нормо-часов;
    * ``binding`` — изменилась привязка к элементу состава работ ГИП
      (в том числе явное открепление) — это отдельный факт, а не «правка
      числа», поэтому он не смешивается со сменой значения;
    * ``gip_snapshot`` — обновился снимок оценки ГИП (переприём К1) без
      изменения локального значения;
    * ``gip_accepted`` — человек **явно принял** значение ГИП вместо
      локального (замена с записью «кто, когда, что и почему»);
    * ``gip_rejected`` — человек **явно оставил** локальное значение, отклонив
      снимок ГИП: значения не меняются, фиксируется само решение.

    Строка не переписывается и не удаляется: ``save()`` на существующей
    строке и ``delete()`` поднимают :class:`EstimateHistoryImmutable`,
    ``QuerySet.update()/delete()`` — тоже. ``estimate`` — ``PROTECT``:
    история не должна уезжать каскадом от удаления задания/проекта;
    удаление оценки с историей требует явного решения, а не тихого CASCADE.
    """

    class Kind(models.TextChoices):
        VALUE = 'value', 'Значение'
        BINDING = 'binding', 'Привязка к элементу состава работ'
        GIP_SNAPSHOT = 'gip_snapshot', 'Снимок оценки ГИП'
        GIP_ACCEPTED = 'gip_accepted', 'Принято значение ГИП (вручную)'
        GIP_REJECTED = 'gip_rejected', 'Оставлено локальное значение (вручную)'

    class ActorKind(models.TextChoices):
        USER = 'user', 'Пользователь'
        SYSTEM_K1 = 'system_k1', 'Приём К1 (автоматически)'

    estimate = models.ForeignKey(
        TaskEstimate,
        on_delete=models.PROTECT,
        related_name='changes',
        verbose_name='Оценка',
    )
    kind = models.CharField(
        max_length=20,
        choices=Kind.choices,
        default=Kind.VALUE,
        verbose_name='Вид изменения',
    )
    actor_kind = models.CharField(
        max_length=20,
        choices=ActorKind.choices,
        default=ActorKind.USER,
        verbose_name='Кто инициировал',
    )
    # None — первая запись оценки (прежнего значения не было).
    norm_hours_old = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        default=None,
        verbose_name='Было, нормо-часы',
    )
    norm_hours_new = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        verbose_name='Стало, нормо-часы',
    )
    # Что было и что стало по привязке к К1 — для записей ``binding``.
    backlog_external_id_old = models.CharField(
        max_length=100,
        blank=True,
        default='',
        verbose_name='Была привязка (external_id)',
    )
    backlog_external_id_new = models.CharField(
        max_length=100,
        blank=True,
        default='',
        verbose_name='Стала привязка (external_id)',
    )
    # Снимок оценки ГИП до/после — для записей ``gip_snapshot``.
    gip_norm_hours_old = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        default=None,
        verbose_name='Была оценка ГИП, нормо-часы',
    )
    gip_norm_hours_new = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        default=None,
        verbose_name='Стала оценка ГИП, нормо-часы',
    )
    # PROTECT, как в журналах статусов (WaveStatusLog.changed_by): автора
    # изменения истории «терять» нельзя, поэтому удаление пользователя
    # требует сначала разобраться с журналом. ``null`` — изменение
    # инициировано приёмом К1 (``actor_kind=system_k1``), автора-человека нет.
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='task_estimate_changes',
        verbose_name='Кто изменил',
    )
    comment = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name='Комментарий',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Дата изменения')

    objects = TaskEstimateChangeQuerySet.as_manager()

    class Meta:
        db_table = 'storage_task_estimate_change'
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(
                fields=['estimate', 'created_at'],
                name='task_estimate_change_idx',
            ),
        ]
        verbose_name = 'Изменение оценки задания'
        verbose_name_plural = 'Изменения оценок заданий'

    def __str__(self):
        return f'{self.estimate_id}: {self.description}'

    def save(self, *args, **kwargs):
        """Запрет перезаписи строки истории (append-only)."""
        if not self._state.adding or self.pk is not None:
            raise EstimateHistoryImmutable(
                'история оценок append-only: изменение строк запрещено'
            )
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        """Запрет удаления строки истории (append-only)."""
        raise EstimateHistoryImmutable(
            'история оценок append-only: удаление строк запрещено'
        )

    @property
    def description(self) -> str:
        """Человекочитаемая суть записи (для API и будущего UI истории)."""
        if self.kind == self.Kind.BINDING:
            old = self.backlog_external_id_old or '—'
            new = self.backlog_external_id_new or '—'
            return f'привязка к составу работ ГИП: {old} → {new}'
        if self.kind == self.Kind.GIP_SNAPSHOT:
            old = '—' if self.gip_norm_hours_old is None else self.gip_norm_hours_old
            return f'оценка ГИП: {old} → {self.gip_norm_hours_new}'
        if self.kind == self.Kind.GIP_ACCEPTED:
            old = '—' if self.norm_hours_old is None else self.norm_hours_old
            return (
                f'принято значение ГИП вручную: {old} → {self.norm_hours_new}'
            )
        if self.kind == self.Kind.GIP_REJECTED:
            return (
                f'оставлено локальное значение {self.norm_hours_new} '
                f'вместо снимка ГИП {self.gip_norm_hours_new}'
            )
        old = '—' if self.norm_hours_old is None else self.norm_hours_old
        return f'оценка: {old} → {self.norm_hours_new}'

    def as_dict(self) -> dict:
        """Представление для JSON-API: числа строками, даты ISO 8601."""
        return {
            'id': self.pk,
            'estimate_id': self.estimate_id,
            'kind': self.kind,
            'kind_label': self.get_kind_display(),
            'actor_kind': self.actor_kind,
            'actor_kind_label': self.get_actor_kind_display(),
            'norm_hours_old': (
                None if self.norm_hours_old is None else str(self.norm_hours_old)
            ),
            'norm_hours_new': str(self.norm_hours_new),
            'backlog_external_id_old': self.backlog_external_id_old,
            'backlog_external_id_new': self.backlog_external_id_new,
            'gip_norm_hours_old': (
                None if self.gip_norm_hours_old is None
                else str(self.gip_norm_hours_old)
            ),
            'gip_norm_hours_new': (
                None if self.gip_norm_hours_new is None
                else str(self.gip_norm_hours_new)
            ),
            'description': self.description,
            'author_id': self.author_id,
            'author_name': (
                None if self.author is None
                else (self.author.get_full_name() or self.author.username)
            ),
            'comment': self.comment,
            'created_at': self.created_at.isoformat(),
        }
