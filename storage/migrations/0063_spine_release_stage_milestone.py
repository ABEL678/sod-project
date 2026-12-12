# Пакет С4-Б: **вехи этапа — отдельной таблицей** (решение владельца 15.12.2026).
#
# `docs/SPINE_CONTRACTS_K1_K5.md` ред. 2.5, §5.3 шаг 3 требует поштучного приёма
# вех: «новые создаются, изменённые обновляются, отсутствующий `external_id` →
# `cancelled` (не удаляется)». Пакет С4 реализовал это над снимком JSON в записи
# этапа (`spine_release_stage.milestones`); решение владельца — вести вехи
# отдельной таблицей. Пока строки и снимок сосуществуют, о вехах два источника
# правды: снимок устаревает молча и расходится со строками. Поэтому миграция
# делает три шага и **ни одного компромисса**:
#
# 1. создаёт таблицу `spine_release_stage_milestone` (признаки вехи — дословно
#    из схемы §5.2: `external_id`, `formulation`, `milestone_type`,
#    `planned_date`; плюс `state` `active`/`cancelled`, версия и хеш факта
#    вехи, время приёма/изменения);
# 2. переносит данные: каждая веха каждого снимка становится строкой
#    (data-шаг, обратимая функция — обратный ход собирает снимок обратно);
# 3. удаляет колонку снимка `spine_release_stage.milestones`.
#
# **Обратимость.** `downgrade` возвращает колонку, наполняет её снимком из
# строк (в прежнем формате: `{external_id, formulation, milestone_type,
# planned_date, state}`, отсортировано по `external_id`) и удаляет таблицу;
# `upgrade` после этого снова переносит всё в строки. Цикл
# `upgrade → migrate --check → downgrade → upgrade` прогоняется на dev-базе
# `sod` (порт 5433, `SELECT datname` сверен) — транскрипт в worklog пакета.
#
# Чего здесь нет и почему: `Wave.release_stage_external_id` (группировка циклов,
# §5.3 шаг 5) — пакет С5, отдельным пакетом; вычисляемого покрытия разделов
# (§5.8.1 правило 5 — не хранится); признаков удаления вехи (удаления нет:
# только `state="cancelled"`, §5.4); нового `object_type` в реестре
# `spine_external_id` — §7.2 перечисляет типы объектов, и вех среди них нет,
# версионируется этап, а строка вехи хранит версию факта, под которой записана.

import datetime
import hashlib
import json
import logging

import django.db.models.deletion
from django.db import migrations, models

logger = logging.getLogger(__name__)


def _canonical_json(data):
    """Канонический JSON спайна (как `services/spine_sections.canonical_json`).

    Продублирован в миграции намеренно: миграция должна оставаться
    работоспособной, даже если сервисный модуль переименуют или удалят —
    иначе историческая миграция перестанет запускаться.
    """
    return json.dumps(
        data,
        sort_keys=True,
        separators=(',', ':'),
        ensure_ascii=False,
    )


def _planned_date(value):
    """Дата вехи из снимка: `str` `YYYY-MM-DD`, `date` либо `None`.

    Испорченное значение не роняет миграцию: веха переносится без даты —
    данные живого контура важнее строгости формы, а повторный приём из ГИП
    (полный набор §5.2) всё равно перезапишет реквизиты.
    """
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.date.fromisoformat(value.strip())
        except ValueError:
            logger.warning(
                'веха: planned_date %r не дата — перенесена без даты', value,
            )
            return None
    return None


def _fact(row):
    """Факт вехи строкой — та же форма, что у элемента §5.2, плюс `state`."""
    return {
        'external_id': row.external_id,
        'formulation': row.formulation,
        'milestone_type': row.milestone_type,
        'planned_date': (
            row.planned_date.isoformat() if row.planned_date else None
        ),
        'state': row.state,
    }


def copy_snapshot_to_rows(apps, schema_editor):
    """Data-шаг: вехи из снимка `spine_release_stage.milestones` → строки.

    Переносится всё, что снимок нёс: четыре признака §5.2 и `state`, поэтому
    после миграции отменённая веха остаётся отменённой, а не «пропадает из
    набора». Версия факта строки — версия этапа, под которой снимок был
    принят (веха отдельной версии в реестре не имеет, §7.2).

    Снимок читается **прямым SQL**, а не атрибутом модели: в состоянии между
    `CreateModel` и `RemoveField` у исторической модели этапа одновременно есть
    JSON-поле `milestones` и обратная связь FK с тем же именем
    (`related_name="milestones"`), и обращение к атрибуту разрешается в связь,
    а не в поле. Прямой запрос к колонке не зависит от этого разрешения имён.
    """
    Milestone = apps.get_model('storage', 'SpineReleaseStageMilestone')

    created = 0
    skipped = 0
    cursor = schema_editor.connection.cursor()
    cursor.execute(
        'SELECT id, payload_version, milestones FROM spine_release_stage '
        'ORDER BY id',
    )
    for stage_id, payload_version, snapshot in cursor.fetchall():
        # jsonb приходит из драйвера строкой (адаптация JSON в Django не
        # включена), поэтому снимок разбирается явно.
        if isinstance(snapshot, (str, bytes)):
            snapshot = json.loads(snapshot)
        seen = set()
        for item in snapshot or ():
            if not isinstance(item, dict):
                skipped += 1
                continue
            external_id = item.get('external_id')
            if not isinstance(external_id, str) or not external_id.strip():
                skipped += 1
                continue
            external_id = external_id.strip()
            # Снимок адресовался по `external_id`; второй экземпляр того же
            # идентификатора — тот же факт, а не новая веха (§5.3 шаг 3).
            if external_id in seen:
                skipped += 1
                continue
            seen.add(external_id)
            state = item.get('state')
            if state not in ('active', 'cancelled'):
                # Значение вне перечня в снимке мог поставить только сам
                # `merge_milestones`, поэтому подстановка «угадывает» — и по
                # правилу data-шага обязана быть шумной (MINOR-5 аудита
                # С4+С12): иначе отменённая веха «оживёт» без следа.
                logger.warning(
                    'веха %r этапа id=%s: state=%r вне перечня '
                    'active/cancelled — записана как active',
                    external_id, stage_id, state,
                )
                state = 'active'
            milestone_type = item.get('milestone_type')
            if not isinstance(milestone_type, str) or not milestone_type:
                milestone_type = None
            fact = {
                'external_id': external_id,
                'formulation': (item.get('formulation') or '')[:500],
                'milestone_type': milestone_type,
                'planned_date': _planned_date(item.get('planned_date')),
                'state': state,
            }
            canonical = {
                **fact,
                'planned_date': (
                    fact['planned_date'].isoformat()
                    if fact['planned_date'] else None
                ),
            }
            Milestone.objects.create(
                stage_id=stage_id,
                payload_version=payload_version or '',
                payload_hash=hashlib.sha256(
                    _canonical_json(canonical).encode('utf-8'),
                ).hexdigest(),
                **fact,
            )
            created += 1

    logger.info(
        'вехи этапов: перенесено строк %s, пропущено записей снимка %s',
        created, skipped,
    )


def copy_rows_to_snapshot(apps, schema_editor):
    """Обратный ход: строки → снимок в прежнем формате (для `downgrade`).

    Формат снимка воспроизводится дословно (`external_id`, `formulation`,
    `milestone_type`, `planned_date`, `state`, порядок — по `external_id`),
    поэтому `downgrade` возвращает состояние, с которым пакет С4 работал до
    выноса вех в таблицу. Запись — прямым SQL по той же причине, что и чтение
    в :func:`copy_snapshot_to_rows`: в этом состоянии модели имя `milestones`
    разрешается в обратную связь FK, а не в поле.
    """
    Milestone = apps.get_model('storage', 'SpineReleaseStageMilestone')
    Stage = apps.get_model('storage', 'SpineReleaseStage')

    for stage_id in Stage.objects.values_list('id', flat=True):
        snapshot = [
            _fact(row)
            for row in Milestone.objects.filter(stage_id=stage_id).order_by(
                'external_id',
            )
        ]
        schema_editor.execute(
            'UPDATE spine_release_stage SET milestones = %s::jsonb WHERE id = %s',
            [json.dumps(snapshot, ensure_ascii=False), stage_id],
        )


class Migration(migrations.Migration):

    dependencies = [
        ('storage', '0062_spine_release_stage'),
    ]

    operations = [
        migrations.CreateModel(
            name='SpineReleaseStageMilestone',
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
                    'external_id',
                    models.CharField(
                        max_length=100,
                        verbose_name='Внешний ID вехи (ГИП)',
                    ),
                ),
                (
                    'formulation',
                    models.CharField(
                        max_length=500,
                        verbose_name='Формулировка вехи',
                    ),
                ),
                (
                    'milestone_type',
                    models.CharField(
                        blank=True,
                        default=None,
                        max_length=40,
                        null=True,
                        verbose_name='Тип вехи',
                    ),
                ),
                (
                    'planned_date',
                    models.DateField(
                        blank=True,
                        default=None,
                        null=True,
                        verbose_name='Плановая дата',
                    ),
                ),
                (
                    'state',
                    models.CharField(
                        choices=[
                            ('active', 'Действует'),
                            ('cancelled', 'Отменена'),
                        ],
                        default='active',
                        max_length=20,
                        verbose_name='Состояние вехи',
                    ),
                ),
                (
                    'payload_version',
                    models.CharField(
                        blank=True,
                        default='',
                        max_length=80,
                        verbose_name=(
                            'Версия факта этапа при записи строки'
                        ),
                    ),
                ),
                (
                    'payload_hash',
                    models.CharField(
                        blank=True,
                        default='',
                        max_length=64,
                        verbose_name='SHA-256 канонического JSON факта вехи',
                    ),
                ),
                (
                    'created_at',
                    models.DateTimeField(
                        auto_now_add=True,
                        verbose_name='Получена',
                    ),
                ),
                (
                    'updated_at',
                    models.DateTimeField(
                        auto_now=True,
                        verbose_name='Обновлена',
                    ),
                ),
                (
                    'stage',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='milestones',
                        to='storage.spinereleasestage',
                        verbose_name='Этап выпуска',
                    ),
                ),
            ],
            options={
                'verbose_name': 'Веха этапа выпуска',
                'verbose_name_plural': 'Вехи этапа выпуска',
                'db_table': 'spine_release_stage_milestone',
                'ordering': ['external_id'],
                'indexes': [
                    models.Index(
                        fields=['stage', 'state'],
                        name='spine_stage_ms_state_idx',
                    ),
                ],
                'constraints': [
                    models.UniqueConstraint(
                        fields=('stage', 'external_id'),
                        name='uniq_spine_release_stage_ms_external_id',
                    ),
                ],
            },
        ),
        # Data-шаг между созданием таблицы и удалением колонки: порядок
        # обязателен — переносить ещё некуда, пока таблицы нет, и нечего
        # переносить, когда снимок уже удалён.
        migrations.RunPython(
            copy_snapshot_to_rows,
            copy_rows_to_snapshot,
        ),
        migrations.RemoveField(
            model_name='spinereleasestage',
            name='milestones',
        ),
    ]
