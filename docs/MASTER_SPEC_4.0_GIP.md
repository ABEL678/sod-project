# MASTER_SPEC 4.0 GIP — заглушка: спека ГИП-Ассистента в этом репозитории не ведётся

**Статус:** действует (решение владельца №11 от 08.12.2026 — ТЗ 4.0 ред. 4, §1.5 и раздел 10).

**ГИП-Ассистент — отдельный продукт в отдельном репозитории:**
- Репозиторий: github.com/ABEL678/gip-assistant (FastAPI, гексагон, HEAD 366ab96).
- Документы продукта: **ТЗ 8.0** (ред. 4 от 07.12.2026) и **МАСТЕР-СПЕКА 8.0** (ред. 4 от 07.12.2026) — ведутся и исполняются в репозитории `gip-assistant`.
- Здесь (sod-project) исполняется только СОД-сторона спайна: серверные эндпоинты К1–К5, реестр external_id, контрактные тесты — см. `docs/MASTER_SPEC_4.0.md` (раздел 5, Ф3) и `docs/SPINE_CONTRACTS_K1_K5.md`.

**Запрещено (решение №11):**
1. Добавлять пакеты ГИП-Ассистента (R9, R10, R12, R13, R15-2, продуктовые метрики, каналы 2–3) в `docs/MASTER_SPEC_4.0.md` — эта спека описывает один продукт, СОД «Стрим-кад».
2. Править код ГИП-Ассистента в этом репозитории.
3. Вести здесь календарь или аудиты стороны ГИП-Ассистента — они ведутся в `gip-assistant`.

История: в редакциях 3 и ниже ТЗ/Спеки 4.0 пакеты Ф3.1–Ф3.3 частично описывали сторону ГИП-Ассистента — это смешение продуктов исправлено ред. 4 (решение №11); контракты спайна вынесены в `docs/SPINE_CONTRACTS_K1_K5.md`.

---

**Статус СОД-стороны интеграции (волна 2.6, 25.12.2026).** Пакет ГИП-Ассистента
в этом репозитории исполняется на СОД-стороне спайна — внешний API К7
«Конструктор агентов» (`/api/v1/agent-builder/*`, `external_api/views_k7.py` и
`k7_*.py`, приложение `agent_builder`), адаптер инструментов GIP
(`agent_builder/adapters/tools/gip_tools.py`) и контрактные артефакты:

- контракт К7 — `docs/SPINE_CONTRACTS_K7_AGENT_BUILDER.md` ред. 1.2 (маршруты,
  scopes `agent:read|write|run|resume`, контекст запуска, идемпотентность,
  коды ошибок, аудит; §12 — выкатка, откат, smoke);
- общие JSON-фикстуры К7 — `agent_builder/contracts/k7/` (19 файлов +
  `manifest.json` SHA-256; копия в GIP `backend/tests/fixtures/k7/`);
- тесты СОД — `external_api/tests/test_k7_agent_builder_api.py` (51),
  `external_api/tests/test_k7_contract_fixtures.py` (16), `agent_builder/tests/`
  (включая `test_tool_gip.py`, `test_run_gip_tools.py`);
- проверки волны 2.6: `manage.py check` — 0 issues; `makemigrations --check
  --dry-run` — `No changes detected`; `manage.py test
  external_api.tests.test_k7_agent_builder_api agent_builder --parallel 4
  --verbosity=1` — Ran 915, `OK (skipped=1)`.

**Согласованное отклонение от буквы задачи 7.7:** пункт «обновить
`docs/MASTER_SPEC_4.0.md`» в СОД не выполняется — AGENTS.md СОД (решение
владельца №11 от 08.12.2026) запрещает вносить пакеты ГИП-Ассистента в
`docs/MASTER_SPEC_4.0.md`; этот файл-заглушка закрепляет запрет. Статус
СОД-стороны отражён здесь, а не в `docs/MASTER_SPEC_4.0.md` (файл не изменялся).
GIP-сторона ведётся в репозитории `gip-assistant` (change
`gip-agent-builder-integration`, `docs/AGENT_BUILDER_INTEGRATION.md`).
