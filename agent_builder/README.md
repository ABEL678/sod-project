# agent_builder — конструктор ИИ-агентов

Django-приложение в составе `sod-project`: визуальный конструктор графов
ИИ-агентов (холст на React Flow), их валидация, исполнение и наблюдаемость.
Спецификация изменения — `openspec/changes/visual-agent-builder/`
(`proposal.md`, `design.md`, `tasks.md`, `specs/*/spec.md`).

## Границы приложения

Входит:

- модели графов и версий, запусков, событий, трасс и аудита (волна 2);
- доменная модель графа, валидатор, интерпретатор, ограждения — `domain/`
  (чистый домен: без импортов Django на верхнем уровне);
- порты и адаптеры внешнего мира (LLM, инструменты, сеть) — `ports/`, `adapters/`;
- внутренний JSON API под `/agent-builder/api/` — `api/` (тонкие вьюхи,
  бизнес-логика — в `domain/`);
- типы Django-контракта между островом и шаблонами — `templatetags/`;
- шаблоны страниц СОД — `templates/agent_builder/` (наследуют `storage/base.html`).

Не входит:

- перевод остального интерфейса СОД на SPA: Bootstrap 5 + HTMX/ванильный JS
  остаётся нормой, React разрешён только в острове `frontend/agent-builder/`
  (см. ADR `docs/adr/0001-react-island-agent-builder.md`);
- управление графами через `external_api` (токены ГИП-Ассистента);
- Node в продакшен-рантайме: он нужен только на этапе сборки острова/CI;
- новые Python-зависимости (в том числе LangGraph) — без согласования.

## Зависимости

Зависимости направлены вниз: `agent_builder` → `ai_checks`, `storage`;
обратной зависимости нет (design.md, решение 1).

- `ai_checks`: порт `LLMProvider`, фабрика `get_llm_provider(company=...)`,
  `LLMResponse`, `LLMCallLog`, `CompanyAISettings`, `adapters.net_guard`
  (сетевая защита внешних HTTP-инструментов). В `ai_checks` добавляется
  только новое значение `purpose='agent_builder'` в `LLMCallLog` (волна 2).
- `storage`: `Company`, `UserProfile` (роль, компания), `Project`, шаблон
  `storage/base.html`.
- `sod_core`: настройки, URL (`/agent-builder/`), Celery/Redis ИИ-контура.

## Тесты и проверки

Команды выполняются из корня `sod-project` интерпретатором `.venv`
(`ModuleNotFoundError` на пакете из `requirements.txt` — признак неверного
интерпретатора). Тесты используют только `test_*`-базы; dev-база `sod`
не затрагивается.

```powershell
.venv\Scripts\python.exe manage.py check
.venv\Scripts\python.exe manage.py test agent_builder --parallel 4 --verbosity=1
```

Полный и серийные прогоны тестов запрещены (AGENTS.md, п. 4) — локально
запускаются только затронутые приложения.

## Ветка и процесс

- Рабочая ветка волны — `feat/agent-builder` от `fdc0c3e`
  (`feat/mpi-p3-integrated`); коммиты — по шагам `tasks.md`, только явные
  пути, чужие untracked-файлы не добавляются.
- Пуш, merge, rebase и amend опубликованного — только по явному
  подтверждению владельца (HARNESS_RULES.md, п. 4–5).
- Шаг без синхронных документов (`docs/PROGRESS.md`,
  `docs/MASTER_SPEC_4.0.md`, `docs/ARCHITECTURE.md` при изменении моделей)
  не считается завершённым.

## Документы

- ADR о React-острове: `docs/adr/0001-react-island-agent-builder.md`
- Change: `openspec/changes/visual-agent-builder/`
- Записи журнала: `docs/PROGRESS.md`, раздел «Конструктор ИИ-агентов
  (agent_builder)»
