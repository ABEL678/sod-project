"""Журнал возврата замечаний предъявления (Ф2.1, R8-часть 2, спека §2.2).

Источник требования — ``docs/MASTER_SPEC_4.0.md`` §Ф2.1: «R8-часть 2 — возврат
замечаний предъявления в состав работ следующего цикла (журнал возврата)» и
``docs/ТЗ_4.0.md`` R8: «возврат замечаний предъявления в состав работ
следующего цикла (Ф2.1). **Модель Issue не меняется**».

Отсюда границы модели:

1. **замечание не правится.** Возврат — отдельный факт, а не поле замечания:
   нового признака у ``Issue`` не появляется (ТЗ), «возвращено» — производное
   чтение журнала (``waves.domain.presentation_returns.returned_issue_ids``);
2. **элемент состава работ не создаётся.** Состав работ в СОД — приёмная
   сторона К1 (``SpineBacklogItem``, миграция ``storage.0065``): элементы
   создаёт ГИП и присылает контрактом, владелец ``external_id`` — ГИП
   (``docs/SPINE_CONTRACTS_K1_K5.md`` §7.2). Создавать элемент на стороне СОД
   значило бы завести вторую правду о нумерации. Поэтому журнал фиксирует
   «какое замечание, из какого протокола, в какой цикл, по какому основанию,
   кто и когда» — а строку состава работ следующего цикла заводит ГИП;
3. **журнал append-only** и защищён на трёх уровнях — там же, где у исхода
   предъявления (аудит дважды ловил «защита только на ``save()``»):
   ``save()`` требует ``allow_service_write=True``, ``QuerySet`` отклоняет
   ``update``/``delete``/``bulk_create``/``bulk_update``, а триггер БД
   (миграция ``waves.0010``) требует транзакционную настройку
   ``sod.presentation_remark_return_writer`` — её выставляет только доменный
   сервис.

Осознанная граница (та же, что у ``storage_task_estimate_change``, миграция
``0068``, и у ``waves.0009``): прямой ``psql``-``INSERT`` с вручную выставленной
настройкой от сервисного вызова в БД неотличим.
"""

import logging

from django.core.exceptions import ValidationError
from django.db import models

from storage.domain.models import User
from waves.domain.models import Wave
from waves.domain.presentation_models import (
    PresentationOutcome,
    PresentationRecord,
    service_write_permission,
)

logger = logging.getLogger(__name__)

#: Транзакционное разрешение на ``INSERT`` записи журнала (триггер ``waves.0010``).
RETURN_WRITER_SETTING = 'sod.presentation_remark_return_writer'

#: Отказ «запись журнала пишется только сервисом» — один текст на все пути.
RETURN_WRITE_ERROR = (
    'Запись журнала возврата замечаний создаётся только доменным сервисом '
    'waves.domain.presentation_returns.return_remarks'
)

#: Отказ «журнал append-only» — один текст на правку и удаление.
RETURN_IMMUTABLE_ERROR = (
    'Журнал возврата замечаний append-only: правка и удаление записей запрещены'
)

#: Основания, которые вообще допустимы у записи журнала: возврат дают только
#: «Отклонён» и «Принят с замечаниями». ``accepted`` возврата не даёт, поэтому
#: он не только не предлагается вызывающим кодом, но и **отбивается писателем**
#: (``write_remark_return``) и отсутствует в ``choices`` модели — правка по
#: аудиту R8-части 2 (I-4): проба с ``basis='accepted'`` проходила, потому что
#: проверка шла по ``Outcome.values`` (там ``accepted`` есть).
RETURN_BASIS_VALUES = (
    PresentationOutcome.Outcome.REJECTED,
    PresentationOutcome.Outcome.ACCEPTED_WITH_REMARKS,
)

#: ``choices`` поля ``basis`` — только два основания возврата.
RETURN_BASIS_CHOICES = tuple(
    (value.value, PresentationOutcome.Outcome(value).label)
    for value in RETURN_BASIS_VALUES
)


class RemarkReturnWriteError(ValueError):
    """Попытка записать или изменить журнал в обход доменного сервиса."""


class PresentationRemarkReturnQuerySet(models.QuerySet):
    """Журнал — только вставка через сервис: правка и удаление отклоняются.

    «Append-only по соглашению» не защищает: одна строка
    ``queryset.update(...)`` переписала бы решение о возврате молча, а
    ``bulk_create`` создала бы запись мимо сервиса — без проверки основания,
    прав и цикла. Дополнительно в БД стоит триггер (``waves.0010``).
    """

    def update(self, **kwargs):
        raise RemarkReturnWriteError(RETURN_IMMUTABLE_ERROR)

    def delete(self):
        raise RemarkReturnWriteError(RETURN_IMMUTABLE_ERROR)

    def bulk_create(self, *args, **kwargs):
        raise RemarkReturnWriteError(RETURN_WRITE_ERROR)

    def bulk_update(self, *args, **kwargs):
        raise RemarkReturnWriteError(RETURN_IMMUTABLE_ERROR)


class PresentationRemarkReturn(models.Model):
    """Возврат замечания предъявления в состав работ следующего цикла.

    Одна строка — одно решение: замечание ``issue`` протокола ``record``
    возвращается в цикл ``target_wave`` по основанию ``basis``. Основание —
    исход протокола (``rejected`` / ``accepted_with_remarks``); при смешанном
    протоколе действует самый строгий исход (правило сервиса
    ``RETURN_BASIS_BY_OUTCOME``). Уникальность ``(record, issue, target_wave)``
    держит «повтор не дублирует» на уровне БД, а не на соглашении.

    Ссылки — ``PROTECT``: запись журнала не должна уезжать каскадом от удаления
    замечания, цикла или пользователя. Каскад от протокола оставлен рабочим
    (нужен демо-команде ``--reset`` и удалению компании), но ``DELETE`` в обход
    этого каскада отбивает триггер БД.
    """

    record = models.ForeignKey(
        PresentationRecord,
        on_delete=models.CASCADE,
        related_name='remark_returns',
        verbose_name="Протокол",
    )
    issue = models.ForeignKey(
        'issues.Issue',
        on_delete=models.PROTECT,
        related_name='presentation_returns',
        verbose_name="Замечание",
    )
    target_wave = models.ForeignKey(
        Wave,
        on_delete=models.PROTECT,
        related_name='returned_remark_returns',
        verbose_name="Цикл возврата",
        help_text="Цикл, в состав работ которого возвращается замечание",
    )
    basis = models.CharField(
        max_length=30,
        choices=RETURN_BASIS_CHOICES,
        verbose_name="Основание",
        help_text="Исход протокола, по которому замечание возвращено",
    )
    comment = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name="Комментарий",
    )
    returned_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='presentation_remark_returns',
        verbose_name="Кто вернул",
    )
    created_at = models.DateTimeField(
        auto_now_add=True, verbose_name="Дата возврата",
    )

    objects = PresentationRemarkReturnQuerySet.as_manager()

    class Meta:
        db_table = 'waves_presentation_remark_return'
        ordering = ['-created_at', '-id']
        verbose_name = "Возврат замечания предъявления"
        verbose_name_plural = "Возвраты замечаний предъявлений"
        constraints = [
            models.UniqueConstraint(
                fields=['record', 'issue', 'target_wave'],
                name='uniq_remark_return_once',
            ),
        ]
        indexes = [
            models.Index(
                fields=['target_wave', 'created_at'],
                name='remark_return_wave_idx',
            ),
        ]

    def __str__(self):
        return (
            f'протокол {self.record_id}: замечание {self.issue_id} → '
            f'цикл {self.target_wave_id} ({self.basis})'
        )

    def save(self, *args, **kwargs):
        """Вставка — только по запросу доменного сервиса (append-only).

        ``allow_service_write=True`` ставит единственная функция
        ``waves.domain.presentation_returns.return_remarks``; правка
        существующей строки отклоняется всегда. Триггер БД проверяет то же
        самое транзакционной настройкой ``sod.presentation_remark_return_writer``,
        поэтому ``bulk_create``/``update``/сырой SQL сервисную функцию не
        обходят.
        """
        allow = kwargs.pop('allow_service_write', False)
        if not self._state.adding or self.pk is not None:
            raise RemarkReturnWriteError(RETURN_IMMUTABLE_ERROR)
        if not allow:
            raise RemarkReturnWriteError(RETURN_WRITE_ERROR)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        """Запись журнала не удаляется вручную (append-only)."""
        raise RemarkReturnWriteError(RETURN_IMMUTABLE_ERROR)

    @property
    def basis_label(self) -> str:
        """Человекочитаемое основание (для журнала и API)."""
        return self.get_basis_display()

    def as_dict(self) -> dict:
        """Представление для JSON-API журнала."""
        return {
            'id': self.pk,
            'record_id': self.record_id,
            'record_number': self.record.number,
            'record_external_id': self.record.external_id,
            'issue_id': self.issue_id,
            'issue_description': self.issue.description,
            'document_code': self.issue.document.code,
            'source_wave_id': self.record.wave_id,
            'source_wave_number': self.record.wave.number,
            'target_wave_id': self.target_wave_id,
            'target_wave_number': self.target_wave.number,
            'basis': self.basis,
            'basis_label': self.basis_label,
            'comment': self.comment,
            'returned_by_id': self.returned_by_id,
            'returned_by_name': (
                self.returned_by.get_full_name() or self.returned_by.username
            ),
            'created_at': self.created_at.isoformat(),
        }


def write_remark_return(record, issue, target_wave, basis, user, comment=''):
    """Вставка записи журнала под транзакционным разрешением.

    Единственная точка ``INSERT``: разрешение ``waves.0010`` выставлено ровно на
    вставку и снимается сразу, чтобы код (или тест) в той же транзакции не мог
    писать мимо сервиса. Сервисные проверки (права, отбор замечаний, цикл) — в
    ``waves.domain.presentation_returns.return_remarks``; здесь запись и
    **собственная** проверка основания: допустимы только ``RETURN_BASIS_VALUES``
    («Отклонён» / «Принят с замечаниями»). Проверка живёт в писателе, а не
    только в вызывающем коде: иначе новый вызов с ``basis='accepted'`` обошёл бы
    правило «``accepted`` возврата не даёт» (аудит R8-части 2, I-4).
    """
    if basis not in RETURN_BASIS_VALUES:
        raise ValidationError(
            'Возврат замечаний дают только исходы «Отклонён» и '
            f'«Принят с замечаниями»; получено: {basis}',
        )
    with service_write_permission(RETURN_WRITER_SETTING):
        row = PresentationRemarkReturn(
            record=record,
            issue=issue,
            target_wave=target_wave,
            basis=basis,
            comment=(comment or '').strip(),
            returned_by=user,
        )
        row.save(allow_service_write=True)
    return row
