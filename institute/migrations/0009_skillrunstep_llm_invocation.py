# S-31a: durable-маркер намерения вызвать LLM (at-most-once, MAJOR-3).
# Обратимо: обратная операция удаляет только добавленное поле шага.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('institute', '0008_skillrun_skillrunstep'),
    ]

    operations = [
        migrations.AddField(
            model_name='skillrunstep',
            name='llm_invocation_started_at',
            field=models.DateTimeField(
                blank=True, null=True,
                verbose_name='Намерение вызвать LLM зафиксировано (at-most-once)',
            ),
        ),
    ]
