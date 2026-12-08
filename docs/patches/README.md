# Поставка P-1.2 — роль «Инженер ПДО» (решение владельца от 02.12.2026)

База: bd0960d (текущий origin/main). Формат патча: `git diff --binary`. Коммитов нет, пуш за владельцем.

| Файл | Что это |
|---|---|
| `P-1.2_roles.patch` | Патч инкремента (6 файлов: модели + миграция 0053 + mail-права + ARCHITECTURE.md 1.12 + 4 теста + сводка). Применение: `git apply --binary P-1.2_roles.patch` на чистом bd0960d — проверено |
| `P-1.2_сводка.md` | Отчёт: диф по файлам, миграция, разбивка тестов (+4 → mail 42/42 OK, целевой регресс 116/116 OK), вердикт по гипотезе п.3 (ПОДТВЕРЖДЕНА, с фиксацией отклонения Спеки по «спаму») |

Итоги прогонов (PostgreSQL 16 + pgvector): mail — 42/42 OK; целевой регресс (`test_w2_orm_queries`, `test_w7_correction_upload`, `test_design_tasks_views`, `ai_checks.tests.test_reports`) — 116/116 OK; `manage.py check` — 0 issues; `makemigrations --check` — чисто; `git apply --check` на worktree bd0960d — OK.

Контрольные поиски: `MAIL_PDO_TEMP_ROLES` — 0 в коде; `pdo` — в `ROLE_CHOICES`, проверках прав (`STAFF_ROLES`, `MAIL_PDO_ROLES`), ARCHITECTURE.md.
