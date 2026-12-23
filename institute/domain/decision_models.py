"""Журнал человеческих решений по находкам (S-17, FR-7, И5).

Вынесено из ``institute.domain.models`` (файл на пределе 800 строк).
``FindingHumanDecision`` — append-only: запись только добавляется сервисом
``institute.domain.services.decisions.record_finding_decision``; правка,
удаление и массовые операции запрещены и моделью, и QuerySet-ом.

Решение человека по находке **не** меняет ``Finding.candidate_status``,
``Issue.status`` и ``Document``: «Принято» — вердикт человека по находке, а
не «исправлено». Закрытие замечания остаётся человеческим действием через
``storage.domain.services.update_issue_status()`` с матрицей ролей.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models


class FindingDecision(models.TextChoices):
    """Человеческое решение по находке — строго три значения (FR-7, S-17)."""

    ACCEPTED = 'accepted', 'Принято'
    REJECTED = 'rejected', 'Отклонено'
    NEEDS_REWORK = 'needs_rework', 'На доработку'


class FindingHumanDecisionQuerySet(models.QuerySet):
    """Журнал решений — только вставка: правка и удаление отклоняются.

    Образец — ``issues.models.IssueClosureLogQuerySet``: «append-only по
    соглашению» не защищает от ``.update()``/``.delete()``/``bulk_*``.

    Единственное допустимое массовое изменение — ``update(author=None)``:
    его делает Django-коллектор при удалении пользователя (``on_delete=
    SET_NULL`` для подписи-атрибута ``author``). Содержимое решения
    (находка, решение, комментарий, имя/роль автора, время) неизменно;
    снимок имени в ``author_name`` переживает удаление пользователя.
    """

    _IMMUTABLE_MESSAGE = (
        'Журнал решений по находке неизменяем: строки только добавляются '
        'сервисом record_finding_decision().'
    )

    def update(self, **kwargs):
        if set(kwargs) == {'author'} and kwargs['author'] is None:
            return super().update(**kwargs)
        raise ValueError(self._IMMUTABLE_MESSAGE)

    def delete(self):
        raise ValueError(self._IMMUTABLE_MESSAGE)

    def bulk_create(self, objs, *args, **kwargs):
        raise ValueError(self._IMMUTABLE_MESSAGE)

    def bulk_update(self, objs, fields, *args, **kwargs):
        raise ValueError(self._IMMUTABLE_MESSAGE)


class FindingHumanDecision(models.Model):
    """Человеческое решение по находке (append-only, с подписью-атрибутом).

    Повторное решение — новая строка: история решений сохраняется целиком.
    ``author`` — FK с ``SET_NULL`` (удаление пользователя не стирает факт),
    ``author_name``/``author_role`` — снимок на момент решения (И5: кто/когда/
    что/комментарий; подпись-атрибут человека).
    """

    finding = models.ForeignKey(
        'institute.Finding', on_delete=models.PROTECT,
        related_name='human_decisions', verbose_name='Находка',
    )
    decision = models.CharField(
        max_length=16, choices=FindingDecision.choices,
        verbose_name='Решение человека',
    )
    comment = models.TextField(
        blank=True, default='', verbose_name='Комментарий',
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='finding_human_decisions',
        verbose_name='Автор',
    )
    author_name = models.CharField(
        max_length=150, blank=True, default='',
        verbose_name='Автор (имя на момент решения)',
    )
    author_role = models.CharField(
        max_length=32, blank=True, default='',
        verbose_name='Роль автора на момент решения',
    )
    decided_at = models.DateTimeField(
        auto_now_add=True, verbose_name='Когда решено',
    )

    objects = FindingHumanDecisionQuerySet.as_manager()

    class Meta:
        verbose_name = 'Человеческое решение по находке'
        verbose_name_plural = 'Человеческие решения по находкам'
        ordering = ['-decided_at', '-pk']
        base_manager_name = 'objects'
        indexes = [
            models.Index(
                fields=['finding', '-decided_at'],
                name='institute_fhd_finding_idx',
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    decision__in=['accepted', 'rejected', 'needs_rework'],
                ),
                name='institute_fhd_decision_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(decision='accepted') | ~models.Q(comment=''),
                name='institute_fhd_comment_required',
            ),
        ]

    def __str__(self) -> str:
        return f'Решение по находке #{self.finding_id}: {self.get_decision_display()}'

    def save(self, *args, **kwargs):
        """Запись неизменяема: повторный ``save()`` существующей строки запрещён."""
        if self.pk is not None:
            raise ValueError(
                'Журнал решений по находке неизменяем: строка только добавляется',
            )
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError(
            'Журнал решений по находке неизменяем: строка не удаляется',
        )
