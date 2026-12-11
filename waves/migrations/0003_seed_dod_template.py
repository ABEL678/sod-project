"""Сид активного шаблона контроля готовности (пакет Ф0.2, спека §2.2).

Спека §2.2 «Стартовые данные»: активный шаблон из пяти пунктов —
Нормоконтроль, Внутренняя проверка, Комплектность, Подпись ГИПа,
XML-проверка. XML-проверка заводится **необязательной**
(``is_required=False``): для комплектов без XML её закрывать не нужно.
Пункты «Готовность раздела» в шаблон не входят — они создаются снимком
по разделам состава при сборке комплекта (§2.2, сценарий ГИПа).

Миграция идемпотентна (``get_or_create`` по названию шаблона): повторный
накат на базу, где шаблон уже создан или отредактирован, ничего не
меняет. Откат удаляет только шаблон с этим названием.
"""

from django.db import migrations

SEED_TEMPLATE_NAME = 'Стандартный контроль готовности ПД'

# (label, kind, order, is_required)
SEED_ITEMS = (
    ('Нормоконтроль', 'normocontrol', 1, True),
    ('Внутренняя проверка', 'internal_check', 2, True),
    ('Комплектность', 'completeness', 3, True),
    ('Подпись ГИПа', 'gip_sign', 4, True),
    ('XML-проверка', 'xml_check', 5, False),
)


def seed_template(apps, schema_editor):
    DoDTemplate = apps.get_model('waves', 'DoDTemplate')
    DoDTemplateItem = apps.get_model('waves', 'DoDTemplateItem')

    template, created = DoDTemplate.objects.get_or_create(
        name=SEED_TEMPLATE_NAME,
        defaults={'scope': 'pd', 'is_active': True, 'created_by': None},
    )
    if not created:
        return
    for label, kind, order, is_required in SEED_ITEMS:
        DoDTemplateItem.objects.create(
            template=template,
            label=label,
            kind=kind,
            order=order,
            is_required=is_required,
        )


def unseed_template(apps, schema_editor):
    DoDTemplate = apps.get_model('waves', 'DoDTemplate')
    DoDTemplate.objects.filter(name=SEED_TEMPLATE_NAME).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('waves', '0002_increment_dod_and_templates'),
    ]

    operations = [
        migrations.RunPython(seed_template, unseed_template),
    ]
