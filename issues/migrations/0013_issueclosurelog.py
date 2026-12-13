"""Журнал закрытия замечаний человеком (решение владельца 22.12.2026).

Замечание сохраняется за документом до полного снятия/аннулирования человеком,
независимо от цикла; кто и когда закрыл — фиксируется append-only журналом.
"""

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('issues', '0011_issue_presentation'),
    ]

    operations = [
        migrations.CreateModel(
            name='IssueClosureLog',
            fields=[
                (
                    'id',
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name='ID',
                    ),
                ),
                (
                    'status',
                    models.CharField(
                        choices=[
                            ('CLOSED', 'Снято (закрыто)'),
                            ('CANCELLED', 'Аннулировано'),
                        ],
                        max_length=20,
                        verbose_name='Чем закрыто',
                    ),
                ),
                (
                    'previous_status',
                    models.CharField(
                        choices=[
                            ('NEW', 'Новое'),
                            ('IN_PROGRESS', 'Принято в работу'),
                            ('REJECTED', 'Не принято'),
                            ('DISCUSSION', 'К обсуждению'),
                            ('DONE', 'Выполнено'),
                            ('CLOSED', 'Закрыто'),
                            ('CANCELLED', 'Аннулировано'),
                        ],
                        max_length=20,
                        verbose_name='Прежний статус',
                    ),
                ),
                (
                    'closed_at',
                    models.DateTimeField(
                        auto_now_add=True, verbose_name='Когда закрыл',
                    ),
                ),
                (
                    'closed_by',
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name='closed_issue_logs',
                        to=settings.AUTH_USER_MODEL,
                        verbose_name='Кто закрыл',
                    ),
                ),
                (
                    'issue',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='closure_logs',
                        to='issues.issue',
                        verbose_name='Замечание',
                    ),
                ),
            ],
            options={
                'verbose_name': 'Запись журнала закрытия замечания',
                'verbose_name_plural': 'Журнал закрытия замечаний',
                'ordering': ['-closed_at', '-pk'],
            },
        ),
    ]
