"""Модели контура циклов (веха Ф0, пакет Ф0.1 «Каркас цикла»).

Цикл работ — отрезок времени проекта с обязательной целью в одно
предложение (ТЗ 4.0, R1). Все переходы статусов выполняются только
сервисами ``waves.domain.services``; модель переходов не разрешает,
но журнал ``WaveStatusLog`` пишется сервисом при каждом переходе.

Связь с заданиями — ``storage.DesignTask.wave`` (FK задаётся в
миграции storage; обратная связь — ``design_tasks``).
"""

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.signals import pre_delete
from django.dispatch import receiver

from storage.domain.models import Project, User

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
