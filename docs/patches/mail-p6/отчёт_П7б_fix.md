# Отчёт P-7б-fix — платформенный пул Celery (solo на Windows)

**Задача:** P-7б-fix — корректный запуск Celery-поллера на Windows-дев-стенде.
**Ветка:** `p2`.
**База задания:** `dd69496`; фактический HEAD на момент правки — `d7ccc34`
(`p2` ушла вперёд на два UI-коммита `220df66`, `d7ccc34`; файлы
`sod_core/settings.py` и `.env.example` с `dd69496` не менялись, поэтому
diff от `dd69496` по этим файлам содержит только правки этого шага).
**Дата:** 06.12.2026.
**Статус:** выполнено; `manage.py check` — OK; worker стартует без ошибок
billiard; коммит `dc53015`; пуш `origin/p2` — `d7ccc34..dc53015`.

## 1. Симптом (воспроизведён до правки)

До правки `celery -A sod_core worker` на Windows 10 поднимал prefork-пул
(12 процессов), доходил до `ready.`, после чего все `SpawnPoolWorker`
начинали падать в цикле:

```text
[2026-12-06 00:10:49,369: ERROR/SpawnPoolWorker-11] Pool process <billiard.pool.Worker object at ...> error: PermissionError(13, 'Отказано в доступе', None, 5, None)
...
BrokenPipeError: [WinError 109] Канал был закрыт
...
OSError: [WinError 6] Неверный дескриптор
...
PermissionError: [WinError 5] Отказано в доступе
```

Фактически наблюдается `OSError: [WinError 6]` с текстом «Неверный
дескриптор» (та же природа, что и `OSError(9)` из описания задачи), плюс
`PermissionError: [WinError 5]`. Ошибки повторяются по всем 12
`SpawnPoolWorker`, поэтому тики Beat не обрабатываются.

## 2. Причина

Пул prefork в Celery построен на `billiard`, который на Windows работает
через spawn-модель: дочерние процессы не наследуют дескрипторы/семафоры
родителя так, как в fork-модели POSIX. Передача задач и сигналов через
`billiard.connection`/`queues` падает с `WinError 5/6`, и воркер
фактически не обслуживает очередь. Конфигурацией prefork на Windows не
лечится — нужен другой пул.

## 3. Решение

В [sod_core/settings.py](sod_core/settings.py) добавлена платформенно-
зависимая настройка `CELERY_WORKER_POOL` (через namespace `CELERY` она
попадает в `app.conf.worker_pool`):

```python
CELERY_WORKER_POOL = os.environ.get('CELERY_POOL', 'prefork')
if sys.platform == 'win32' and not os.environ.get('CELERY_POOL'):
    CELERY_WORKER_POOL = 'solo'
```

Поведение:

- `CELERY_POOL` не задан: Windows — `solo`, Linux/прод — `prefork`
  (значение по умолчанию, как и требовалось);
- `CELERY_POOL` задан явно — используется указанный пул на любой
  платформе (например, `threads`); это же позволяет на Windows осознанно
  вернуть prefork, если понадобится.

Для чтения `sys.platform` добавлен `import sys`.

## 4. `.env.example`

Добавлен блок (значение — как в задании):

```dotenv
# --- Celery: пул воркера (P-7б-fix) ---
# Windows-дев: solo; Linux/прод: prefork (по умолчанию).
# CELERY_POOL=solo — только для Windows-дева: на Linux/прод удалите
# строку (или поставьте prefork). Если переменная не задана, worker
# сам выбирает solo на Windows и prefork на остальных платформах.
CELERY_POOL=solo
```

`.env.production.example` не менялся: в нём `CELERY_POOL` отсутствует,
поэтому на проде действует `prefork` по умолчанию.

## 5. Beat-расписание не изменено

`CELERY_BEAT_SCHEDULE` не редактировался. `git diff dd69496 --
sod_core/settings.py` содержит только блок пула (см. п. 3); запись
поллера на месте:

- задача — `mail.tasks.poll_mailboxes` (сервис `poll_all_mailboxes`);
- Beat-тик — `crontab(minute='*/1')` (раз в минуту);
- фактический интервал каждого ящика — `Mailbox.poll_interval`,
  значение по умолчанию **300 с** (проверено по мете модели:
  `Mailbox._meta.get_field('poll_interval').default == 300`);
- `mail/tasks.py`, `mail/domain/models.py`, `mail/domain/services.py` в
  этом шаге не менялись (diff от `dd69496` пуст).

## 6. Валидация

### 6.1. `manage.py check`

```text
System check identified no issues (0 silenced).
```

### 6.2. Эффективные значения пула

| Условие | `app.conf.worker_pool` |
|---|---|
| Windows, `CELERY_POOL` не задан | `solo` |
| Windows, `CELERY_POOL=threads` | `threads` |
| не-Windows (симуляция `sys.platform='linux'`), не задан | `prefork` |

Проверка не-Windows-ветки — только логика настроек (подмена
`sys.platform` после импорта Celery), не запуск прод-воркера.

### 6.3. Запуск worker без флагов

Команда ровно как в задании: `celery -A sod_core worker` (без
`--pool`, без `--loglevel`). Первые строки вывода:

```text
 
 -------------- celery@Administrator v5.7.0 (collider)
--- ***** ----- 
-- ******* ---- Windows-10-10.0.19045-SP0 2026-12-06 00:15:41
- *** --- * --- 
- ** ---------- [config]
- ** ---------- .> app:         sod_core:0x206bf3ddfd0
- ** ---------- .> transport:   redis://:**@localhost:6379/0
- ** ---------- .> results:     disabled://
- *** --- * --- .> concurrency: 12 (solo)
-- ******* ---- .> task events: OFF (enable -E to monitor tasks in this worker)
--- ***** ----- 
 -------------- [queues]
                .> celery           exchange=celery(direct) key=celery
```

Воркер прожил 20 секунд (остановлен вручную), `stderr` пуст: ни
`SpawnPoolWorker`, ни `PermissionError`, ни `OSError`/`WinError` в выводе
нет. В дереве процессов — только цепочка launcher/python, дочерних
12 prefork-воркеров нет (в отличие от прогона «до», где было 12
`SpawnPoolWorker`).

Примечание: `concurrency: 12 (solo)` — отображение Celery
(`worker_concurrency` по умолчанию = число CPU); пул при этом `solo`,
то есть однопроцессный, что подтверждается деревом процессов.

### 6.4. Соблюдение ограничений

`runserver` не запускался, полный сьют и `manage.py test` (в т.ч.
`manage.py test mail`) не запускались, тестовая почта не отправлялась.
На стенде уже были запущены вручную worker (`--pool=solo`) и beat — они
не останавливались и не изменялись.

## 7. Файлы, коммит, пуш

Изменено в коммите:

- `sod_core/settings.py` — `CELERY_WORKER_POOL`, `import sys`;
- `.env.example` — `CELERY_POOL=solo` с комментарием.

Коммит: `dc53015` — `mail: P-7б-fix — платформенный пул Celery (solo на
Windows, prefork по умолчанию)`.

Пуш: `origin/p2` обновлён `d7ccc34..dc53015` (06.12.2026).

## 8. Замечания

- `docs/PROGRESS.md`/`docs/ARCHITECTURE.md` в коммит не включались:
  по условию задачи отчёт неотслеживаемый, а правки кода — один коммит;
  синхронизация доков при необходимости выполняется отдельным доковым
  шагом.
- На Linux/прод поведение не менялось: без `CELERY_POOL` остаётся
  `prefork`; `solo` включается только на Windows или явной переменной.
