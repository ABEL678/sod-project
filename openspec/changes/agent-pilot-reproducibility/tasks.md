# Tasks

- [x] 1.1 Создать OpenSpec change `agent-pilot-reproducibility` (proposal, delta-спека `agent-pilot-activation`, design, tasks) и проверить `openspec validate agent-pilot-reproducibility --strict`.
- [x] 1.2 Реализовать management-команду `institute_pilot_activation` (`--manifest`, `--dry-run|--apply`, `--actor`, `--reason`, `--protocol`) поверх `seed.import_seed`; без манифеста/актора/причины `--apply` запрещён, `expected_counts` при наличии проверяется до импорта.
- [x] 1.3 Добавить тесты `institute/tests/test_pilot_activation.py`: обязательность манифеста, валидация meta, dry-run откатывает записи, apply создаёт approved-навыки и active-выдачи, повторный apply идемпотентен, протокол содержит SHA-256/актора/причину/decision_ref, несовпадение `expected_counts` → ошибка без записи.
- [x] 1.4 Обновить `docs/help/ai-agents.md`: ссылка на команду и манифест, пометка о дате прод-фактов 27.12.2026 и прод-дрейфе.
- [x] 1.5 Синхронизировать `docs/PROGRESS.md` записью о change (28.12.2026; ветка `main`; локальный коммит, push не выполнялся).
- [x] 1.6 Проверить: `manage.py check` — 0 issues; `manage.py test institute.tests.test_pilot_activation help --parallel 4 --verbosity=1` — 26 тестов OK; `manage.py makemigrations --check --dry-run` — No changes detected; `openspec validate agent-pilot-reproducibility --strict` — valid.
- [ ] 1.7 `--apply` на проде и загрузка боевого манифеста — только по отдельному решению владельца (в этом change не выполняется).
