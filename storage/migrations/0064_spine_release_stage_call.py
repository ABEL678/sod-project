# Пакет С4+С12, правка по вердикту аудита (M-3): журнал ответов К2
# по `Idempotency-Key` — воспроизведение результата в окне 24 ч (§7.3).
#
# §7.3: «СОД обязан читать заголовок, сохранять его и при повторе того же ключа
# с тем же `payload_hash` отвечать тем же результатом в течение 24 ч». До этой
# правки заголовок только писался в `spine_external_id.call_key` (диагностика,
# §7.2), а повтор `partial`-приёма возвращал `duplicate` с пустым `rejected[]`:
# перечень отклонённых вех — то, по чему ГИП чинит заявку, — из ответа исчезал.
#
# Таблица хранит **тело ответа `200`** целиком под ключом отправки
# `(project, external_id, call_key)`: `status`, `accepted`, `duplicates`,
# `rejected[]`, `payload_version` и `details`. `payload_hash` — хеш факта того
# ответа: он решает, воспроизводить результат или обрабатывать запрос заново.
#
# Чего здесь нет и почему: data-шага нет (журнал заводится с нуля — до правки
# ответы не сохранялись); TTL-уборки нет (окно 24 ч проверяется при чтении по
# `updated_at`, а строка переиспользуется по ключу — планировщика в пакете нет,
# отдельная задача уборки завела бы зависимость, которой здесь нечего делать);
# нового `object_type` в реестре `spine_external_id` нет — §7.2 перечисляет
# типы объектов, и журнал ответов к ним не относится.
#
# **Обратимость.** `downgrade` удаляет таблицу (штатный разворот
# `CreateModel`): данные журнала — кэш ответов, а не факт (факты живут в
# `spine_release_stage`, `spine_release_stage_milestone` и `spine_external_id`),
# поэтому потеря строк на откате не теряет ни одного принятого факта.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('storage', '0063_spine_release_stage_milestone'),
    ]

    operations = [
        migrations.CreateModel(
            name='SpineReleaseStageCall',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('external_id', models.CharField(max_length=100, verbose_name='Внешний ID этапа (ГИП)')),
                ('call_key', models.CharField(help_text='Значение заголовка; пустой ключ не сохраняется (§7.3)', max_length=120, verbose_name='Idempotency-Key')),
                ('payload_hash', models.CharField(max_length=64, verbose_name='SHA-256 факта сохранённого ответа')),
                ('response', models.JSONField(help_text='status, accepted, duplicates, rejected[], payload_version, details', verbose_name='Тело ответа 200 (§5.3 шаг 6)')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Получен')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='Обновлён')),
                ('project', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='release_stage_calls', to='storage.project', verbose_name='Проект')),
            ],
            options={
                'verbose_name': 'Сохранённый ответ приёма этапа',
                'verbose_name_plural': 'Сохранённые ответы приёма этапов',
                'db_table': 'spine_release_stage_call',
                'ordering': ['-updated_at', '-id'],
                'indexes': [models.Index(fields=['project', 'call_key'], name='spine_stage_call_key_idx')],
                'constraints': [models.UniqueConstraint(fields=('project', 'external_id', 'call_key'), name='uniq_spine_release_stage_call_key')],
            },
        ),
    ]
