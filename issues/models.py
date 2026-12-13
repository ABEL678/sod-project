from django.contrib.auth.models import User
from django.db import models
from django.db.models import CheckConstraint, Q

from storage.domain.models import Document, DocumentVersion, Project


class RemarkCategory(models.TextChoices):
    """Категория замечания (решение владельца, дословно).

    «Категории замечаний: корректное (требует внесения изменений в проектные
    решения); формальное (требует поправить оформление или дополнить
    информацию); доп. требование (отсутствует в ТЗ, необходимо выделение
    часов и согласования объема)».

    Категория — самостоятельный признак: она **дополняет** блокирующий флаг
    (``Issue.is_blocking``), а не заменяет его. Соответствие «категория →
    блокирует» задано одной функцией ``issues.remark_categories
    .is_blocking_by_category`` и является **предварительным соглашением**,
    не подтверждённым владельцем.
    """

    CORRECT = 'CORRECT', 'корректное'
    FORMAL = 'FORMAL', 'формальное'
    EXTRA_REQUIREMENT = 'EXTRA_REQUIREMENT', 'доп. требование'


class Issue(models.Model):
    STATUS_CHOICES = [
        ('NEW', 'Новое'),
        ('IN_PROGRESS', 'Принято в работу'),
        ('REJECTED', 'Не принято'),
        ('DISCUSSION', 'К обсуждению'),
        ('DONE', 'Выполнено'),
        ('CLOSED', 'Закрыто'),
        ('CANCELLED', 'Аннулировано'),
    ]

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='issues')
    version = models.ForeignKey(
        DocumentVersion,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='issues',
    )
    author = models.ForeignKey(User, on_delete=models.PROTECT, related_name='created_issues')
    assignee = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_issues',
    )
    description = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='NEW')
    # SPEC 2.0, волна 0, п. 6: блокирующий флаг замечания. Итог A/B/C
    # вычисляется из открытых замечаний и этого флага; смена флага — только
    # через сервис с обязательным обоснованием и записью в IssueFlagLog.
    is_blocking = models.BooleanField(
        default=False,
        verbose_name="Блокирующее замечание",
    )
    # Категория замечания (решение владельца, см. ``RemarkCategory``).
    # Пустое значение = «категория не указана»: так остаются все замечания,
    # созданные до появления поля, — их блокирующий признак не меняется.
    # Значения по умолчанию для новых замечаний нет намеренно: категорию
    # выбирает человек, догадка о категории исказила бы соглашение о
    # блокировании.
    category = models.CharField(
        max_length=20,
        choices=RemarkCategory.choices,
        blank=True,
        default='',
        verbose_name="Категория замечания",
    )
    external_id = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        db_index=True,
        verbose_name="Внешний ID",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='closed_issues',
    )
    page_number = models.PositiveIntegerField(null=True, blank=True)
    x_ratio = models.FloatField(null=True, blank=True)
    y_ratio = models.FloatField(null=True, blank=True)
    x1_ratio = models.FloatField(null=True, blank=True)
    y1_ratio = models.FloatField(null=True, blank=True)
    x2_ratio = models.FloatField(null=True, blank=True)
    y2_ratio = models.FloatField(null=True, blank=True)
    crop_image = models.ImageField(
        upload_to='issues/crops/%Y/%m/',
        null=True,
        blank=True,
    )
    department = models.CharField(max_length=255, blank=True)
    project_organization = models.CharField(max_length=255, blank=True)
    due_date = models.DateField(null=True, blank=True)
    actual_fix_date = models.DateField(null=True, blank=True)
    revision = models.CharField(max_length=100, blank=True)
    answer_text = models.TextField(blank=True)

    # Протокол предъявления, к которому отнесено замечание (пакет Ф0.3).
    # Замечание предъявления — замечание протокола, а не документа состава
    # (spec 4.0 §2.2; разведка К5 §2, п. 4). Через ``presentation.wave``
    # замечание получает цикл и этап выпуска (``release_stage_external_id``) —
    # отдельного поля этапа у ``Issue`` нет: вторая правда об отнесении
    # разошлась бы с первой.
    presentation = models.ForeignKey(
        'waves.PresentationRecord',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='issues',
        verbose_name="Протокол предъявления",
    )
    # Этап C (ISSUES_TAB_PLAN, раздел 3.4): M2M-связи блокировки.
    blocked_design_tasks = models.ManyToManyField(
        'storage.DesignTask', blank=True, related_name='blocking_issues',
        verbose_name="Блокирует задания",
    )
    blocked_rfi_tasks = models.ManyToManyField(
        'storage.RfiTask', blank=True, related_name='blocking_issues',
        verbose_name="Блокирует RFI",
    )

    class Meta:
        ordering = ['-created_at']
        constraints = [
            CheckConstraint(
                condition=Q(
                    Q(page_number__isnull=True, x_ratio__isnull=True, y_ratio__isnull=True)
                    | Q(page_number__isnull=False, x_ratio__isnull=False, y_ratio__isnull=False)
                ),
                name='issue_pin_coords_consistency',
            )
        ]

    def __str__(self):
        return f'Замечание #{self.pk} — {self.document.code} ({self.get_status_display()})'


class IssueFlagLog(models.Model):
    """Протокол смены блокирующего флага (SPEC 2.0, волна 0, п. 6).

    Каждая смена флага — с обязательным обоснованием; запись создаётся
    атомарно с переключением в ``issues.services.set_issue_blocking``.
    """

    issue = models.ForeignKey(
        Issue,
        on_delete=models.CASCADE,
        related_name='flag_logs',
        verbose_name='Замечание',
    )
    old_value = models.BooleanField(verbose_name='Было блокирующим')
    new_value = models.BooleanField(verbose_name='Стало блокирующим')
    justification = models.TextField(verbose_name='Обоснование')
    changed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='issue_flag_changes',
        verbose_name='Кто изменил',
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='Дата изменения',
    )

    class Meta:
        ordering = ['-created_at', '-pk']
        verbose_name = 'Запись журнала флага замечания'
        verbose_name_plural = 'Журнал флагов замечаний'

    def __str__(self):
        return 'Флаг замечания #{}: {} → {}'.format(
            self.issue_id, self.old_value, self.new_value,
        )


class IssueClosureLogQuerySet(models.QuerySet):
    """Журнал закрытия — только вставка сервисом: правка и удаление отклоняются.

    «Append-only по соглашению» не защищает: одна строка
    ``IssueClosureLog.objects.filter(...).update(status=...)`` переписала бы
    факт «кто и чем снял», а ``.delete()`` стёрла бы историю молча. Защита
    экземпляра (``save()``/``delete()`` модели) эти пути не закрывает.
    Образец — ``waves/domain/presentation_return_models.py`` (аудит
    ``docs/audit/2026-12-15-remarks-stay-with-document.md``, M-3).
    """

    def update(self, **kwargs):
        raise ValueError(
            'Журнал закрытия замечания неизменяем: строки не изменяются',
        )

    def delete(self):
        raise ValueError(
            'Журнал закрытия замечания неизменяем: строки не удаляются',
        )

    def bulk_create(self, *args, **kwargs):
        raise ValueError(
            'Журнал закрытия замечания неизменяем: строки добавляются '
            'только сервисом закрытия замечания',
        )

    def bulk_update(self, *args, **kwargs):
        raise ValueError(
            'Журнал закрытия замечания неизменяем: строки не изменяются',
        )


class IssueClosureLog(models.Model):
    """Журнал снятия/аннулирования замечания человеком (append-only).

    Решение владельца (22.12.2026, дословно): «Замечания сохраняются за
    документом вплоть до их полного снятия/аннулирования человеком, в не
    зависимости от того, в каком цикле находится документ.»

    Замечание закрывает только человек — статусами ``CLOSED`` («снято») или
    ``CANCELLED`` («аннулировано»). Смена цикла документа, возврат замечаний в
    следующий цикл и переприём закрывающих записей **не создают**. Запись
    неизменяема (образец — ``IssueFlagLog`` и ``PresentationRemarkReturn``):
    повторное открытие замечания не стирает историю того, кто и когда его снял.

    Границы неизменяемости (аудит 2026-12-15, M-3/M-4): правка и удаление
    отклоняются и набором запросов (``IssueClosureLogQuerySet``), и админка
    (только чтение, удаление запрещено); индивидуальное удаление замечания со
    следом закрытия запрещено (``delete_issue``). Каскад при уничтожении
    документа или замечания целиком (очистка корзины, ``QuerySet.delete()``
    замечаний документа) историю удаляет — осознанная граница: следа без
    объекта не существует (``docs/ISSUE_LIFECYCLE.md`` §2.4).
    """

    CLOSED = 'CLOSED'
    CANCELLED = 'CANCELLED'
    STATUS_CHOICES = [
        (CLOSED, 'Снято (закрыто)'),
        (CANCELLED, 'Аннулировано'),
    ]

    issue = models.ForeignKey(
        Issue,
        on_delete=models.CASCADE,
        related_name='closure_logs',
        verbose_name='Замечание',
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        verbose_name='Чем закрыто',
    )
    previous_status = models.CharField(
        max_length=20,
        choices=Issue.STATUS_CHOICES,
        verbose_name='Прежний статус',
    )
    closed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='closed_issue_logs',
        verbose_name='Кто закрыл',
    )
    # Снимок имени автора на момент закрытия (аудит 2026-12-15, M-5): FK
    # ``closed_by`` — ``SET_NULL``, поэтому удаление пользователя стирало бы
    # «кто снял» навсегда. Ровно та же мера уже принята для переопределения
    # итога (``Document.outcome_override_by_name``, B-1).
    closed_by_name = models.CharField(
        max_length=150,
        blank=True,
        default='',
        verbose_name='Кто закрыл (имя на момент закрытия)',
    )
    closed_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='Когда закрыл',
    )

    objects = IssueClosureLogQuerySet.as_manager()

    class Meta:
        ordering = ['-closed_at', '-pk']
        verbose_name = 'Запись журнала закрытия замечания'
        verbose_name_plural = 'Журнал закрытия замечаний'

    def __str__(self):
        return 'Закрытие замечания #{}: {}'.format(
            self.issue_id, self.get_status_display(),
        )

    def save(self, *args, **kwargs):
        """Запись неизменяема: повторный ``save()`` существующей строки запрещён."""
        if self.pk is not None:
            raise ValueError(
                'Журнал закрытия замечания неизменяем: строка только добавляется',
            )
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        """Удаление строки журнала закрытия запрещено (история — не цель уборки)."""
        raise ValueError(
            'Журнал закрытия замечания неизменяем: строка не удаляется',
        )


class IssueComment(models.Model):
    issue = models.ForeignKey(
        Issue,
        on_delete=models.CASCADE,
        related_name='comments',
        verbose_name='Замечание',
    )
    author = models.ForeignKey(
        'auth.User',
        on_delete=models.CASCADE,
        verbose_name='Автор',
    )
    text = models.TextField(verbose_name='Текст комментария')
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='Дата создания',
    )

    class Meta:
        ordering = ['created_at']
        verbose_name = 'Комментарий'
        verbose_name_plural = 'Комментарии'

    def __str__(self):
        return f'Комментарий от {self.author.username} к #{self.issue.pk}'


class Notification(models.Model):
    """Внутреннее уведомление (Волна 3): колокольчик в топбаре.

    Создаётся в сервисных функциях при смене статуса/назначении/комментарии
    замечания и при workflow-переходах зон ISO 19650. Личный инбокс —
    экран «Мои замечания» /issues/my-issues/.
    """

    VERB_CHOICES = [
        ('assigned', 'Назначено замечание'),
        ('commented', 'Новый комментарий'),
        ('status_changed', 'Изменён статус замечания'),
        ('doc_submitted', 'Документ подан на согласование'),
        ('doc_published', 'Документ опубликован'),
        ('doc_returned', 'Документ возвращён в работу'),
        ('doc_archived', 'Документ отправлен в архив'),
        ('discussion_opened', 'Замечание переведено в обсуждение'),
        ('blocking_changed', 'Изменён блокирующий флаг замечания'),
    ]

    recipient = models.ForeignKey(
        'auth.User',
        on_delete=models.CASCADE,
        related_name='notifications',
        verbose_name='Получатель',
    )
    actor = models.ForeignKey(
        'auth.User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='+',
        verbose_name='Инициатор',
    )
    issue = models.ForeignKey(
        Issue,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='notifications',
        verbose_name='Замечание',
    )
    document = models.ForeignKey(
        Document,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='notifications',
        verbose_name='Документ',
    )
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='notifications',
        verbose_name='Проект',
    )
    verb = models.CharField(max_length=30, choices=VERB_CHOICES)
    message = models.CharField(max_length=300, blank=True, default='')
    url = models.CharField(max_length=300, blank=True, default='')
    is_read = models.BooleanField(default=False, verbose_name='Прочитано')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['recipient', 'is_read', '-created_at']),
        ]
        verbose_name = 'Уведомление'
        verbose_name_plural = 'Уведомления'

    def __str__(self):
        return f'{self.get_verb_display()} → {self.recipient.username}'
