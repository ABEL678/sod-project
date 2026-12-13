"""Плановый объём работ в чел-часах (нормо-часах) по разделам проекта.

**Решение владельца (дословно):** «объем работ в чел-часах вводят
Руководители разделов по результату своей оценки».

Отсюда три следствия, которые и определяют модель:

1. **Вводит руководитель раздела**, а не ГИП и не администратор по
   умолчанию. Права считается по назначению ``SectionAssignment``
   (пара «проект × раздел», роль профиля ``group_leader``) плюс админ
   компании — правила живут в сервисе
   :mod:`storage.domain.services.plan_volume`, не здесь.
2. **Объём — по разделу проекта**, а не по циклу и не по этапу: разбор
   «сколько человеко-часов у моей дисциплины в этом проекте» делает
   руководитель раздела (в ``SectionAssignment`` это записано как его
   обязанность: «подготовка человеко-часов по своей группе/дисциплине»).
   Суммы по проекту, циклу и этапу — агрегация этого числа, а не отдельные
   источники правды (деление плана по циклам было бы выдумкой: плана по
   циклам никто не вводит).
3. **Автор и время изменения видны**, полная история — append-only
   :class:`SectionPlanVolumeChange`. Ровно тот же приём, что у оценок
   заданий (``TaskEstimate`` / ``TaskEstimateChange``, Ф2.1): «кто, когда,
   что и почему» не должно теряться при правке плана.

Чего здесь нет и почему: планового объёма по циклу/этапу (см. п. 2),
версий плана «базовый ↔ текущий» (решение о заморозке базового плана не
принималось) и единиц, отличных от нормо-часов (в СОД нет ставок и
календарей, чтобы переводить часы в деньги или дни).
"""

from decimal import Decimal

from django.conf import settings
from django.db import models

# Границы те же, что у оценки задания (``TaskEstimate``): это одна и та же
# величина в одних и тех же единицах, и разные границы у «плана» и «факта»
# означали бы, что часть плана нельзя сравнить с фактом. Источник — модуль
# оценок, чтобы правило не двоилось.
from storage.domain.estimate_models import (
    NORM_HOURS_MAX,
    NORM_HOURS_MIN,
    NORM_HOURS_QUANTUM,
)

PLAN_HOURS_MIN = NORM_HOURS_MIN
PLAN_HOURS_MAX = NORM_HOURS_MAX
PLAN_HOURS_QUANTUM = NORM_HOURS_QUANTUM


class PlanVolumeHistoryImmutable(ValueError):
    """Попытка изменить/удалить строку истории планового объёма (append-only)."""


class SectionPlanVolume(models.Model):
    """Плановый объём работ раздела в проекте, в нормо-часах.

    Одна строка на пару «проект × раздел» (``uniq_section_plan_volume``):
    у раздела в проекте один план, который руководитель раздела правит по
    результату своей оценки. Строка без ``plan_hours`` невозможна —
    «план не введён» выражается **отсутствием строки**, а не нулём: ноль
    часов и «никто не оценил» — разные факты, и агрегаты обязаны их
    различать (иначе отклонение от плана молча считалось бы от нуля).
    """

    project = models.ForeignKey(
        'storage.Project',
        on_delete=models.CASCADE,
        related_name='section_plan_volumes',
        verbose_name='Проект',
    )
    section = models.ForeignKey(
        'storage.Section',
        on_delete=models.CASCADE,
        related_name='plan_volumes',
        verbose_name='Раздел',
    )
    plan_hours = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        verbose_name='Плановый объём, нормо-часы',
    )
    # SET_NULL, а не PROTECT: увольнение сотрудника не должно блокировать
    # план раздела; автор-человек фиксируется отдельной строкой истории
    # (``SectionPlanVolumeChange.author`` — PROTECT), как у оценок заданий.
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='authored_section_plan_volumes',
        verbose_name='Кто ввёл (руководитель раздела)',
    )
    comment = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name='Комментарий',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Дата создания')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Дата изменения')

    class Meta:
        db_table = 'storage_section_plan_volume'
        ordering = ['section__order', 'section_id']
        constraints = [
            models.UniqueConstraint(
                fields=['project', 'section'],
                name='uniq_section_plan_volume',
            ),
            # Границы держатся в БД, а не только в сервисе: мусор нельзя
            # вставить мимо API (скрипт/ORM/админка) — иначе он попадёт в
            # отклонение от плана и в агрегаты по проекту.
            models.CheckConstraint(
                condition=(
                    models.Q(plan_hours__gte=PLAN_HOURS_MIN)
                    & models.Q(plan_hours__lte=PLAN_HOURS_MAX)
                ),
                name='section_plan_volume_range',
            ),
        ]
        verbose_name = 'Плановый объём раздела (нормо-часы)'
        verbose_name_plural = 'Плановые объёмы разделов (нормо-часы)'

    def __str__(self):
        return f'{self.project_id}/{self.section_id}: {self.plan_hours} н/ч'

    @property
    def author_name(self) -> str | None:
        """Отображаемое имя автора (ФИО, иначе логин)."""
        if self.author is None:
            return None
        return self.author.get_full_name() or self.author.username

    def as_dict(self) -> dict:
        """Представление для JSON-API: числа строками, даты ISO 8601."""
        return {
            'id': self.pk,
            'project_id': self.project_id,
            'section_id': self.section_id,
            'section_code': self.section.code,
            'section_name': self.section.name,
            'plan_hours': str(self.plan_hours),
            'author_id': self.author_id,
            'author_name': self.author_name,
            'comment': self.comment,
            'updated_at': self.updated_at.isoformat(),
        }


class SectionPlanVolumeChangeQuerySet(models.QuerySet):
    """История планового объёма — append-only: правка и удаление запрещены.

    Запрет на уровне QuerySet — потому что «append-only по соглашению» не
    защищает: один ``queryset.update(...)`` переписал бы историю молча.
    Дополнительно в БД стоит триггер (миграция ``0074``), который отбивает
    ``UPDATE``/``DELETE`` в обход ORM.
    """

    def update(self, **kwargs):
        raise PlanVolumeHistoryImmutable(
            'история планового объёма append-only: изменение строк запрещено'
        )

    def delete(self):
        raise PlanVolumeHistoryImmutable(
            'история планового объёма append-only: удаление строк запрещено'
        )


class SectionPlanVolumeChange(models.Model):
    """История изменений планового объёма раздела — append-only.

    Одна строка на **фактическое** изменение значения. ``plan_hours_old=None``
    — первая запись плана по разделу (прежнего значения не было).

    Строка не переписывается и не удаляется: ``save()`` на существующей
    строке и ``delete()`` поднимают :class:`PlanVolumeHistoryImmutable`,
    ``QuerySet.update()/delete()`` — тоже. ``volume`` — ``PROTECT``: история
    не должна уезжать каскадом от удаления раздела/проекта; удаление плана
    с историей требует явного решения, а не тихого CASCADE.
    """

    volume = models.ForeignKey(
        SectionPlanVolume,
        on_delete=models.PROTECT,
        related_name='changes',
        verbose_name='Плановый объём',
    )
    plan_hours_old = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        default=None,
        verbose_name='Было, нормо-часы',
    )
    plan_hours_new = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        verbose_name='Стало, нормо-часы',
    )
    # PROTECT, как в журналах статусов: автора изменения «терять» нельзя,
    # поэтому удаление пользователя требует сначала разобраться с журналом.
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='section_plan_volume_changes',
        verbose_name='Кто изменил',
    )
    comment = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name='Комментарий',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Дата изменения')

    objects = SectionPlanVolumeChangeQuerySet.as_manager()

    class Meta:
        db_table = 'storage_section_plan_volume_change'
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(
                fields=['volume', 'created_at'],
                name='section_plan_volume_change_idx',
            ),
        ]
        verbose_name = 'Изменение планового объёма раздела'
        verbose_name_plural = 'Изменения плановых объёмов разделов'

    def __str__(self):
        return f'{self.volume_id}: {self.description}'

    def save(self, *args, **kwargs):
        """Запрет перезаписи строки истории (append-only)."""
        if not self._state.adding or self.pk is not None:
            raise PlanVolumeHistoryImmutable(
                'история планового объёма append-only: изменение строк запрещено'
            )
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        """Запрет удаления строки истории (append-only)."""
        raise PlanVolumeHistoryImmutable(
            'история планового объёма append-only: удаление строк запрещено'
        )

    @property
    def description(self) -> str:
        """Человекочитаемая суть записи (для API и интерфейса истории)."""
        old = '—' if self.plan_hours_old is None else self.plan_hours_old
        return f'плановый объём: {old} → {self.plan_hours_new}'

    def as_dict(self) -> dict:
        """Представление для JSON-API: числа строками, даты ISO 8601."""
        return {
            'id': self.pk,
            'volume_id': self.volume_id,
            'plan_hours_old': (
                None if self.plan_hours_old is None else str(self.plan_hours_old)
            ),
            'plan_hours_new': str(self.plan_hours_new),
            'description': self.description,
            'author_id': self.author_id,
            'author_name': (
                None if self.author is None
                else (self.author.get_full_name() or self.author.username)
            ),
            'comment': self.comment,
            'created_at': self.created_at.isoformat(),
        }


__all__ = [
    'PLAN_HOURS_MAX',
    'PLAN_HOURS_MIN',
    'PLAN_HOURS_QUANTUM',
    'PlanVolumeHistoryImmutable',
    'SectionPlanVolume',
    'SectionPlanVolumeChange',
]
