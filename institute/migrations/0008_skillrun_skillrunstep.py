# S-31a: FSM/очередь исполнения скилла — SkillRun/SkillRunStep (состояние в БД).
# Обратимо: обратные операции удаляют только таблицы координатора.

import decimal

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    # Интеграция wave2b: ревизия перенесена 0007→0008 после 0007 сборщика/верификатора
    # (S-15/S-16). Зависимость от ai_checks оставлена на 0019 (как в исходной 0007):
    # таблица журнала нужна для FK, а AlterField purpose (0020/0021) — только choices,
    # поэтому откат новых ревизий ai_checks не должен сносить таблицы координатора.
    dependencies = [
        ('ai_checks', '0019_stop_storing_raw_llm_text'),
        ('institute', '0007_finding_collector_verifier_fields'),
    ]

    operations = [
        migrations.CreateModel(
            name='SkillRun',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('correlation_id', models.CharField(max_length=64, unique=True, verbose_name='Идентификатор корреляции')),
                ('status', models.CharField(choices=[('queued', 'В очереди'), ('running', 'Выполняется'), ('done', 'Готово'), ('failed', 'Ошибка/стоп'), ('canceled', 'Отменён')], db_index=True, default='queued', max_length=16, verbose_name='Статус прогона')),
                ('attempts', models.PositiveSmallIntegerField(default=0, verbose_name='Попыток исполнения прогона')),
                ('worker_id', models.CharField(blank=True, default='', max_length=128, verbose_name='Воркер попытки')),
                ('lease_expires_at', models.DateTimeField(blank=True, null=True, verbose_name='Аренда прогона до')),
                ('cost_limit', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True, verbose_name='Лимит стоимости прогона (снимок)')),
                ('time_limit_seconds', models.PositiveIntegerField(blank=True, null=True, verbose_name='Лимит длительности прогона, с (снимок)')),
                ('cost_spent', models.DecimalField(decimal_places=4, default=decimal.Decimal('0'), max_digits=12, verbose_name='Израсходовано по priced-вызовам, USD')),
                ('cost_unknown', models.BooleanField(default=False, verbose_name='Есть вызов с неизвестной ценой')),
                ('prompt_tokens', models.BigIntegerField(default=0, verbose_name='Токенов промпта (итого)')),
                ('completion_tokens', models.BigIntegerField(default=0, verbose_name='Токенов ответа (итого)')),
                ('manual_review_required', models.BooleanField(default=False, verbose_name='Требует проверки человеком (стоп/эскалация)')),
                ('failure_reason', models.CharField(blank=True, default='', max_length=40, verbose_name='Причина остановки (код)')),
                ('last_error', models.TextField(blank=True, default='', verbose_name='Последняя ошибка/эскалация')),
                ('artifact', models.JSONField(blank=True, default=dict, verbose_name='Артефакт прогона (итог по шагам)')),
                ('started_at', models.DateTimeField(blank=True, null=True, verbose_name='Начало')),
                ('finished_at', models.DateTimeField(blank=True, null=True, verbose_name='Завершение')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('grant', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='skill_runs', to='institute.skillgrant', verbose_name='Выдача, по которой идёт прогон')),
                ('position', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='skill_runs', to='institute.position', verbose_name='Должность-исполнитель')),
                ('skill', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='skill_runs', to='institute.skill', verbose_name='Версия скилла')),
                ('task', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='skill_runs', to='institute.reviewtask', verbose_name='Задача сверки')),
            ],
            options={
                'verbose_name': 'Прогон скилла',
                'verbose_name_plural': 'Прогоны скиллов',
                'ordering': ['-created_at'],
                'indexes': [models.Index(fields=['task', 'status'], name='institute_skillrun_task_idx'), models.Index(fields=['status', 'lease_expires_at'], name='institute_skillrun_lease_idx')],
                'constraints': [models.CheckConstraint(condition=models.Q(('status__in', ['queued', 'running', 'done', 'failed', 'canceled'])), name='institute_skillrun_status_valid'), models.CheckConstraint(condition=models.Q(('cost_limit__isnull', True), ('cost_limit__gt', 0), _connector='OR'), name='institute_skillrun_cost_limit_positive'), models.CheckConstraint(condition=models.Q(('time_limit_seconds__isnull', True), ('time_limit_seconds__gt', 0), _connector='OR'), name='institute_skillrun_time_limit_positive'), models.CheckConstraint(condition=models.Q(('cost_spent__gte', 0)), name='institute_skillrun_cost_spent_nonneg')],
            },
        ),
        migrations.CreateModel(
            name='SkillRunStep',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('step_id', models.CharField(max_length=64, verbose_name='ID шага (снимок)')),
                ('order', models.PositiveSmallIntegerField(default=0, verbose_name='Порядок')),
                ('kind', models.CharField(choices=[('deterministic', 'Детерминированный шаг'), ('llm', 'Модельный шаг')], max_length=16, verbose_name='Вид шага')),
                ('action', models.CharField(blank=True, default='', max_length=128, verbose_name='Действие')),
                ('prompt_ref', models.CharField(blank=True, default='', max_length=128, verbose_name='Версия промпта шага')),
                ('status', models.CharField(choices=[('pending', 'Ожидает'), ('running', 'Выполняется'), ('done', 'Готово'), ('failed', 'Ошибка/стоп'), ('canceled', 'Отменён')], default='pending', max_length=16, verbose_name='Статус шага')),
                ('attempts', models.PositiveSmallIntegerField(default=0, verbose_name='Попыток шага')),
                ('max_attempts', models.PositiveSmallIntegerField(default=3, verbose_name='Лимит попыток шага')),
                ('worker_id', models.CharField(blank=True, default='', max_length=128, verbose_name='Воркер')),
                ('lease_expires_at', models.DateTimeField(blank=True, null=True, verbose_name='Аренда шага до')),
                ('model', models.CharField(blank=True, default='', max_length=128, verbose_name='Модель вызова')),
                ('provider', models.CharField(blank=True, default='', max_length=50, verbose_name='Провайдер')),
                ('prompt_tokens', models.BigIntegerField(default=0, verbose_name='Токенов промпта')),
                ('completion_tokens', models.BigIntegerField(default=0, verbose_name='Токенов ответа')),
                ('cost_est', models.DecimalField(blank=True, decimal_places=4, max_digits=10, null=True, verbose_name='Оценка стоимости вызова, USD')),
                ('cost_status', models.CharField(blank=True, default='', max_length=16, verbose_name='Статус стоимости')),
                ('latency_ms', models.PositiveIntegerField(blank=True, null=True, verbose_name='Латентность, мс')),
                ('stop_reason', models.CharField(blank=True, default='', max_length=32, verbose_name='Код причины останова/ошибки')),
                ('error', models.TextField(blank=True, default='', verbose_name='Ошибка (текст)')),
                ('correlation_id', models.CharField(blank=True, db_index=True, default='', max_length=64, verbose_name='Идентификатор корреляции прогона')),
                ('output', models.JSONField(blank=True, default=dict, verbose_name='Результат шага')),
                ('started_at', models.DateTimeField(blank=True, null=True, verbose_name='Начало шага')),
                ('finished_at', models.DateTimeField(blank=True, null=True, verbose_name='Конец шага')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('llm_call', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='ai_checks.llmcalllog', verbose_name='Запись журнала LLM')),
                ('run', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='steps', to='institute.skillrun', verbose_name='Прогон')),
                ('skill_step', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='run_steps', to='institute.skillstep', verbose_name='Шаг версии скилла')),
            ],
            options={
                'verbose_name': 'Шаг прогона скилла',
                'verbose_name_plural': 'Шаги прогонов скиллов',
                'ordering': ['run', 'order', 'step_id'],
                'constraints': [models.UniqueConstraint(fields=('run', 'step_id'), name='institute_skillrunstep_run_step_uniq'), models.CheckConstraint(condition=models.Q(('status__in', ['pending', 'running', 'done', 'failed', 'canceled'])), name='institute_skillrunstep_status_valid'), models.CheckConstraint(condition=models.Q(('kind__in', ['deterministic', 'llm'])), name='institute_skillrunstep_kind_valid'), models.CheckConstraint(condition=models.Q(('max_attempts__gte', 1)), name='institute_skillrunstep_max_attempts_positive'), models.CheckConstraint(condition=models.Q(('attempts__lte', models.F('max_attempts'))), name='institute_skillrunstep_attempts_within_limit')],
            },
        ),
    ]
