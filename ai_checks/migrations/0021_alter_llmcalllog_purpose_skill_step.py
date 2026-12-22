# S-31a: назначение вызова LLM «шаг скилла» (координатор института).
# Интеграция wave2b: перенумерована из 0020 (конфликт ID с 0020 сборщика/верификатора
# S-15/S-16); поле одно (LlmCallLog.purpose), список choices объединяет оба вклада.
# Обратимо: откат — обратное AlterField к списку назначений из 0020 сборщика.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ai_checks', '0020_llmcalllog_finding_purposes'),
    ]

    operations = [
        migrations.AlterField(
            model_name='llmcalllog',
            name='purpose',
            field=models.CharField(choices=[('rag_answer', 'Ответ RAG'), ('gip_report', 'Отчёт ГИПа'), ('mail_classify', 'Сортировка почты'), ('finding_collector', 'Сборщик находок'), ('finding_verifier', 'Верификатор находок'), ('skill_step', 'Шаг скилла (координатор)')], max_length=30, verbose_name='Назначение'),
        ),
    ]
