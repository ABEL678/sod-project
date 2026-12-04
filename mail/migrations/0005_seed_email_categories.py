"""Data-миграция: стартовый набор категорий сортировки P5 (аудит п. 5).

ТЗ 5.2/8.3: категории сортировки писем — конфигурируемые данные, правка
администратором без релиза. Справочник EmailCategory (миграция 0004)
наполняется стартовым набором 1:1 из таблицы категорий Спеки P5:
код, русское название, маршрут по умолчанию, порядок.

Источник значений продублирован здесь намеренно (data-миграция должна
быть исторически стабильной и не импортировать текущий код модели);
совпадение с mail.domain.models.EMAIL_CATEGORY_SEED/EMAIL_CATEGORY_CODES
проверяется тестом mail.tests.test_categories.

Обратная миграция удаляет ровно эти 7 кодов; категории, добавленные
администратором, не затрагиваются.
"""

from django.db import migrations

# code, title, description, notify_route, sort_order — как в Спека P5,
# таблица «Категории сортировки» (маршруты зафиксированы на будущее,
# до волны W маршрутизация не выполняется — решение Р5).
SEED_CATEGORIES = (
    (
        'TASK_REQUEST',
        'Запрос/поручение — требует задания',
        'Письмо содержит запрос, поручение или просьбу выполнить работу.',
        'task',
        10,
    ),
    (
        'IRD_REQUEST',
        'Запрос ИРД / исходных данных',
        'Запрос исходно-разрешительной документации или исходных данных.',
        'task',
        20,
    ),
    (
        'REVIEW_REMARK',
        'Замечание к переданной документации',
        'Замечание заказчика/экспертизы к переданной документации.',
        'notify',
        30,
    ),
    (
        'DOC_DELIVERY',
        'Передача документов от контрагента',
        'Контрагент передаёт документы — регистрация входящего документа.',
        'document',
        40,
    ),
    (
        'CONTRACT',
        'Договоры и ОРД',
        'Договоры, соглашения и организационно-распорядительная документация.',
        'none',
        50,
    ),
    (
        'INFO',
        'Информационное, без действия',
        'Информационное письмо, действий не требует.',
        'none',
        60,
    ),
    (
        'SPAM',
        'Спам',
        'Нежелательная корреспонденция; скрытие — только человеком (ПДО).',
        'none',
        70,
    ),
)


def seed_categories(apps, schema_editor):
    EmailCategory = apps.get_model('mail', 'EmailCategory')
    for code, title, description, notify_route, sort_order in SEED_CATEGORIES:
        EmailCategory.objects.update_or_create(
            code=code,
            defaults={
                'title': title,
                'description': description,
                'notify_route': notify_route,
                'sort_order': sort_order,
                'is_active': True,
            },
        )


def unseed_categories(apps, schema_editor):
    EmailCategory = apps.get_model('mail', 'EmailCategory')
    EmailCategory.objects.filter(
        code__in=[row[0] for row in SEED_CATEGORIES],
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('mail', '0004_emailcategory_incomingemail_category_confirmed_at_and_more'),
    ]

    operations = [
        migrations.RunPython(seed_categories, unseed_categories),
    ]
