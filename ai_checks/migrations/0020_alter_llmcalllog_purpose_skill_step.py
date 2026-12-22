# S-31a: назначение вызова LLM «шаг скилла» (координатор института).
# Обратимо: откат — обратное AlterField к списку назначений из 0014.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ai_checks', '0019_stop_storing_raw_llm_text'),
    ]

    operations = [
        migrations.AlterField(
            model_name='llmcalllog',
            name='purpose',
            field=models.CharField(choices=[('rag_answer', 'Ответ RAG'), ('gip_report', 'Отчёт ГИПа'), ('mail_classify', 'Сортировка почты'), ('skill_step', 'Шаг скилла (координатор)')], max_length=30, verbose_name='Назначение'),
        ),
    ]
