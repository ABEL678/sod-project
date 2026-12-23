"""S-33 fixes: провайдер прогона EvalRun (MAJOR-2) + baseline действующих
выдач (MAJOR-3, grandfathering).

Обратимость: AddField/AddConstraint откатываются автоматически; RunPython
forward помечает действовавшие active-выдачи ``grandfathered`` с baseline
«провайдер системы + текущие primary/fallback модели должности» (или
``unattested``, если baseline установить нельзя), reverse возвращает такие
выдачи в ``required`` и очищает baseline. EvalRun PASS не подделываются.
"""

from django.db import migrations, models


def _system_provider() -> str:
    """Провайдер системной конфигурации LLM на момент миграции (обычно gigachat)."""
    try:
        from ai_checks.domain.ai_settings import resolve_llm_config

        provider = str(getattr(resolve_llm_config(None), 'provider', '') or '')
    except Exception:  # noqa: BLE001 — конфигурация недоступна → baseline без провайдера
        provider = ''
    return provider.strip().lower()


def grandfather_active_grants(apps, schema_editor):
    """MAJOR-3: зафиксировать baseline для действовавших active-выдач (идемпотентно)."""
    SkillGrant = apps.get_model('institute', 'SkillGrant')
    provider = _system_provider()
    active = SkillGrant.objects.filter(status='active').select_related('position')
    for grant in active.iterator():
        position = grant.position
        primary = str(getattr(position, 'primary_model', '') or '').strip()
        fallback = str(getattr(position, 'fallback_model', '') or '').strip()
        if primary and provider:
            SkillGrant.objects.filter(pk=grant.pk).update(
                attestation_status='grandfathered',
                baseline_provider=provider[:64],
                baseline_primary_model=primary[:128],
                baseline_fallback_model=fallback[:128],
            )
        else:
            # Достоверный baseline не установлен: явно unattested, допуск
            # только по реальному EvalRun PASS (fail-closed).
            SkillGrant.objects.filter(pk=grant.pk).update(
                attestation_status='unattested',
                baseline_provider='',
                baseline_primary_model='',
                baseline_fallback_model='',
            )


def revert_grandfathering(apps, schema_editor):
    """Обратная сторона: grandfathered/unattested → required, baseline очищается."""
    SkillGrant = apps.get_model('institute', 'SkillGrant')
    SkillGrant.objects.filter(
        attestation_status__in=['grandfathered', 'unattested'],
    ).update(
        attestation_status='required',
        baseline_provider='',
        baseline_primary_model='',
        baseline_fallback_model='',
    )


class Migration(migrations.Migration):

    dependencies = [
        ('institute', '0013_links_brigade'),
    ]

    operations = [
        migrations.AddField(
            model_name='evalrun',
            name='provider',
            field=models.CharField(
                blank=True, default='', max_length=64,
                verbose_name='Провайдер модели',
            ),
        ),
        migrations.AddField(
            model_name='skillgrant',
            name='attestation_status',
            field=models.CharField(
                choices=[
                    ('required', 'Требуется PASS S-35a'),
                    ('attested', 'Аттестована (S-33)'),
                    ('grandfathered', 'Действует по baseline (grandfathering)'),
                    ('unattested', 'Baseline не установлен (допуск закрыт)'),
                ],
                default='required', max_length=16,
                verbose_name='Статус привязки аттестации S-35a',
            ),
        ),
        migrations.AddField(
            model_name='skillgrant',
            name='baseline_provider',
            field=models.CharField(
                blank=True, default='', max_length=64,
                verbose_name='Провайдер baseline (grandfathering)',
            ),
        ),
        migrations.AddField(
            model_name='skillgrant',
            name='baseline_primary_model',
            field=models.CharField(
                blank=True, default='', max_length=128,
                verbose_name='Основная модель baseline (grandfathering)',
            ),
        ),
        migrations.AddField(
            model_name='skillgrant',
            name='baseline_fallback_model',
            field=models.CharField(
                blank=True, default='', max_length=128,
                verbose_name='Резервная модель baseline (grandfathering)',
            ),
        ),
        migrations.AddConstraint(
            model_name='skillgrant',
            constraint=models.CheckConstraint(
                condition=models.Q(attestation_status__in=[
                    'required', 'attested', 'grandfathered', 'unattested',
                ]),
                name='institute_grant_attestation_status_valid',
            ),
        ),
        migrations.AddConstraint(
            model_name='skillgrant',
            constraint=models.CheckConstraint(
                condition=~models.Q(attestation_status='grandfathered')
                | (~models.Q(baseline_provider='')
                   & ~models.Q(baseline_primary_model='')),
                name='institute_grant_grandfathered_requires_baseline',
            ),
        ),
        migrations.RunPython(grandfather_active_grants, revert_grandfathering),
    ]
