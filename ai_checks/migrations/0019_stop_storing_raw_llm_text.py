"""S-03 (ТЗ FR-9, решение D-10): прекратить хранение сырых ответов LLM.

- RagQuery.answer удаляется: колонка с текстом ответа модели исчезает,
  сами записи истории сохраняются (вопрос, источники, модель, время).
- RagQuery.llm_call — обратимая ссылка на журнал вызова (метаданные:
  провайдер, correlation_id, статус); сырого текста в LLMCallLog нет.
- GeneratedReport.payload: из всех ранее сохранённых отчётов удаляются
  ключи summary/llm_summary (сырой текст резюме модели). Детерминированные
  агрегаты и сами отчёты сохраняются.

Обратимость: схема обратима (downgrade возвращает колонку answer пустой
и убирает llm_call), но данные НЕОБРАТИМЫ — удалённые тексты ответов и
резюме модели не восстанавливаются. RunPython reverse — no-op.
Миграция идемпотентна: повторный запуск не меняет строки без ключей.
"""

import django.db.models.deletion
from django.db import migrations, models


def clear_report_llm_text(apps, schema_editor):
    """Удалить сырой текст резюме LLM из payload отчётов (идемпотентно)."""
    GeneratedReport = apps.get_model('ai_checks', 'GeneratedReport')
    for report in GeneratedReport.objects.all().iterator():
        payload = report.payload
        if not isinstance(payload, dict):
            continue
        changed = False
        for key in ('summary', 'llm_summary'):
            if key in payload:
                payload.pop(key)
                changed = True
        if changed:
            report.payload = payload
            report.save(update_fields=['payload'])


def noop_reverse(apps, schema_editor):
    """Данные необратимы: downgrade схему вернёт, тексты — нет."""
    return None


class Migration(migrations.Migration):

    dependencies = [
        ('ai_checks', '0018_llm_call_accounting_limits'),
    ]

    operations = [
        migrations.AddField(
            model_name='ragquery',
            name='llm_call',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='rag_queries',
                to='ai_checks.llmcalllog',
                verbose_name='Вызов LLM',
            ),
        ),
        migrations.RunPython(clear_report_llm_text, noop_reverse),
        migrations.RemoveField(
            model_name='ragquery',
            name='answer',
        ),
    ]
