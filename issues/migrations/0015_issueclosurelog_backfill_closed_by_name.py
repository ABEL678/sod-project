"""Ретро-заполнение снимка «кто закрыл» в журнале закрытия (M-5).

Аудит ``docs/audit/2026-12-15-remarks-closure-hardening.md`` §2.3/§3.3: поле
``closed_by_name`` добавлено миграцией ``0014`` с ``default=''``, поэтому у
строк журнала, созданных до выката, подписи не было — обещание M-5 («подпись
переживает удаление пользователя») действовало только на новые записи.

Миграция заполняет пустые снимки у строк, где автор ещё существует
(``closed_by`` не ``NULL``); у строк с уже удалённым пользователем имени не
восстановить — там остаётся пусто, и это честная граница, а не ошибка.
Строки с непустым снимком не перезаписываются (идемпотентность).

Замечание: ``IssueClosureLog.objects`` для приложения — ``IssueClosureLogQuerySet``
(``update()`` отбит, M-3), но в миграции работает историческая модель с обычным
``Manager``, поэтому массовое заполнение допустимо.
"""

from django.db import migrations


def backfill_closed_by_name(apps, schema_editor):
    IssueClosureLog = apps.get_model('issues', 'IssueClosureLog')
    User = apps.get_model('auth', 'User')

    rows = list(
        IssueClosureLog.objects.filter(
            closed_by__isnull=False,
            closed_by_name='',
        ).values_list('pk', 'closed_by_id')
    )
    if not rows:
        return

    user_ids = {user_id for _pk, user_id in rows}
    names = {}
    for pk, first_name, last_name, username in User.objects.filter(
        pk__in=user_ids,
    ).values_list('pk', 'first_name', 'last_name', 'username'):
        full = f'{first_name or ""} {last_name or ""}'.strip()
        names[pk] = (full or username or '').strip()[:150]

    for log_pk, user_id in rows:
        label = names.get(user_id, '')
        if not label:
            continue
        IssueClosureLog.objects.filter(
            pk=log_pk, closed_by_name='',
        ).update(closed_by_name=label)


class Migration(migrations.Migration):

    dependencies = [
        ('issues', '0014_issueclosurelog_closed_by_name'),
        ('auth', '0012_alter_user_first_name_max_length'),
    ]

    operations = [
        migrations.RunPython(
            backfill_closed_by_name,
            migrations.RunPython.noop,
        ),
    ]
