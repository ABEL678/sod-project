# Независимая ревизия ветки `feat/institute-grants-ui` @ `0c5c9ca` (СОД) перед выкладкой

**Рецензент:** code-reviewer (независимый субагент-ревьюер)
**Дата:** 2026-12-27
**Репо:** `C:\Users\abelo\sod-project`
**Диапазон:** `a9b9c62..0c5c9ca` (27 файлов, +2093/−71)
**Режим:** read-only (код не изменялся, коммитов/пушей не было; запускались только тесты на тестовой БД 5433)

## Факты, зафиксированные до ревизии (git, только чтение)

- `HEAD` = `0c5c9cabc08dce3b6e6d121490a0ab7bf9d13f6f` = `feat/institute-grants-ui` = `origin/feat/institute-grants-ui`.
- `main` = `origin/main` = `a9b9c628ecf15bc6323c1bdd9bc22a2c61fc67b9` (прод-код не тронут).
- `git status`: отслеживаемых (tracked) изменений в рабочем дереве НЕТ — только untracked-файлы других сессий (`.dsh-wt-w4/`, `.dsh/`, `_analysis/*.md`, `ai_checks_media_*/`). Ничего не удалялось и не восстанавливалось.
- В диапазоне нет изменений `sod_core/*`, `institute/domain/models.py`, `*/migrations/*`, `agent_builder/models.py` — модель/миграции не менялись (подтверждено `git diff --stat` — пусто).

## ВЕРДИКТ: **CHANGES REQUIRED**

Причина: новые POST-эндпоинты выдачи/аттестации/приостановки/отзыва не применяют компанейную область действия (company scope), которую S-35-слой кадровых действий применяет к тем же выдачам (`ensure_grant_scope` → `ensure_attestation_company_access`); плюс аттестация/выдача/отзыв через `registry.*` не пишут append-only журнал `AttestationEvent`, хотя докстринг вьюхи заявляет его сохранение. Остальное (CSRF/POST-only, 403 без прав, отсутствие admin-ссылок, алиасы, тесты) — в порядке.

## Сводная таблица находок

| ID | Серьёзность | Файл:строка | Суть |
|---|---|---|---|
| B-1 | BLOCKER | `institute/views_grants.py:326-327`, `:365-366`, `:405-406`, `:435-436` (и `institute/domain/access.py:254-266`) | Нет company-scope: staff-администратор компании A может выдавать/аттестовать/приостанавливать/отзывать выдачи должностей компании B |
| M-1 | MAJOR | `institute/views_grants.py:22-23`, `:338-343`, `:379-384`, `:442` vs `institute/domain/services/registry.py:355-415, 419-476, 480-491` | `issue_grant`/`attest_grant`/`revoke_grant` не создают `AttestationEvent`; «журнал аттестации сохраняется» неверно для 4 из 5 действий (журнал пишет только `suspend_grant`) |
| M-2 | MAJOR | `institute/views_grants.py:374-378` | Авто-подстановка фиктивного `attestation_ref = ui-attestation:<user>:<date>` при пустом поле: допуск открывается без протокола аттестации, в поле «ссылка на протокол» пишется синтетическая строка |
| m-1 | MINOR | `institute/templates/institute/agent_detail.html:138` | Текст «Привязка — в разделе «Графы агентов» (поле «Должность института»)» вводит в заблуждение: такого поля в UI конструктора нет (только Django-admin `AgentGraph.position`); сообщение сервиса запуска (`agent_position_runs.py:269`) по-прежнему говорит «в админке» |
| m-2 | MINOR | `institute/views_grants.py:410-416` | Проверка `grant.status == ACTIVE` вне блокировки сервиса; `suspend_grant` не отвергает не-ACTIVE, поэтому при гонке (revoke/archive между проверкой и захватом строки) событие `grant_suspended` и сброс `attestation_status=REQUIRED` запишутся на уже отозванной выдаче |
| m-3 | MINOR | `institute/views_grants.py:440-442` | `grant_revoke` принимает пустую причину (формат UI «причина отзыва» не обязателен) — в отличие от suspend; причина отзыва остаётся пустой в журнале выдачи |
| i-1 | INFO | `institute/views_grants.py:156-203`, `:208-288` | Списки выдач/навыков видны любому company-bound пользователю панели (любая компания) и показывают все компании: `granted_by`, `attested_by`, `attestation_ref`, `eval_ref`. Если реестр института задуман глобальным — ок; если нет — читать тоже надо по своей компании |
| i-2 | INFO | `institute/domain/access.py:254-266` | Круг прав действий (staff ∧ role ∈ {admin,gip} ∨ superuser) совпадает с прежним предикатом видимости ссылок в карточке (`staff ∧ can_manage_attestation`), т.е. относительно заявленного права не расширены. Но раньше `SkillGrant` в админке был read-only, теперь эта группа реально мутирует выдачи. Superuser без `is_staff=True` получит 403 |
| i-3 | INFO | `institute/views_grants.py:129-145`, `:189`, `:269` | Счётчики статусов/«всего» глобальные, не фильтруются — «Найдено X из Y» это подразумевает; не баг |
| i-4 | INFO | `institute/views_grants.py:299-306` | `approve_skill` — глобальное действие над `Skill` (реестр общий), в отличие от company-scoped выдач; если Skill-версии института глобальны — согласовано, но это стоит явно закрепить (см. B-1) |

## Детали по находкам

### B-1 (BLOCKER) — действия не ограничены компанией; S-35-граница обходится

**Где:** `institute/views_grants.py:326-327` (`grant_issue`), `:365-366` (`grant_attest`), `:405-406` (`grant_suspend`), `:435-436` (`grant_revoke`); предикат — `institute/domain/access.py:254-266` (`can_manage_skill_registry` = `is_staff ∧ can_manage_attestation`, без проверки компании).

**Проблема.** В проекте выдача `SkillGrant` привязана к компании через `PositionEmployment` (`institute/domain/attestation_models.py:40-58`: `position` — OneToOne на компанию; `attestation_core.company_id_for_grant`, `attestation_core.ensure_grant_scope` → `access.ensure_attestation_company_access`: «Кадровое действие над должностью/выдачей другой компании запрещено», superuser — любая). Единственный прежний путь мутации выдачи (admin-действия `reattestate_selected`/`rollback_selected`, `institute/admin.py:217-236`) идёт через `attestation.reattestate`/`rollback_grant`, которые вызывают `ensure_grant_scope(actor, grant)` (проверено: `attestation.py:424-436`, `:471`, `:123`, `attestation_core.py:179-193`).

Новые вьюхи:
1. проверяют только `ensure_panel_access(user)` (любой пользователь, привязанный к ЛЮБОЙ компании) и `ensure_manage_skill_registry(user)` (staff + роль admin/gip, без компании);
2. вызывают `registry.issue_grant/attest_grant/revoke_grant` (не принимают актора/не проверяют доступ) и `attestation_core.suspend_grant` (проверено по коду `attestation_core.py:426-453` — `access.*` не вызывается);
3. `skill_list` отдаёт в селект `Position.objects.order_by(...)` ВСЕ должности (`views_grants.py:257-260`), а `grant_issue` принимает любой `position` pk (`:331`);
4. списки (`:158-188`) отдают выдачи всех должностей всех компаний.

Итог: не-суперпользовательский staff-администратор (role=admin/gip) компании A может POST'ом выдать навык должности компании B, аттестовать (pending→active), приостановить или отозвать чужую выдачу (pk перебором; страница показывает pk в `data-grant-id`). Это ровно класс «IDOR между компаниями / чужими должностями» и регресс относительно границы, которую держал прежний путь мутации. Суперпользователь — без изменений (ему можно).

Тесты этого не ловят: фикстура `GrantsUiBase` создаёт `staff_admin` в компании «Компания выдач (фикстура)», а должности — без `PositionEmployment` (`test_institute_grants_ui.py:48-83`), проверяются только viewer/nonstaff/staff_viewer/no_company/superuser.

**Как исправить (варианты):**
- В каждом действии после загрузки объекта вызывать `attestation_core.ensure_grant_scope(request.user, grant)` (для `grant_attest`/`grant_suspend`/`grant_revoke`), для `grant_issue` — `ensure_position_scope(request.user, position)` (или `ensure_attestation_company_access(request.user, company_id_for_position(position))`); `PermissionDenied` уже даёт 403.
- В `skill_list` фильтровать `positions` по компании пользователя (superuser — все), в `grant_issue` проверять выбранную должность на доступность.
- Если продукт осознанно считает реестр института глобальным (Skill/Position/выдачи — институтские, не компанейские) — это нужно зафиксировать в решении владельца и снять/переопределить правило `ensure_grant_scope` для этого пути; сейчас код S-35 утверждает обратное, поэтому как есть — BLOCKER.
- Добавить тест: staff-admin компании A POST на grant/position компании B → 403 и БД без изменений.

### M-1 (MAJOR) — журнал `AttestationEvent` не пополняется для issue/attest/revoke

**Где:** докстринг `institute/views_grants.py:20-23` («Все записи идут через доменные сервисы: инварианты И6 и журнал аттестации сохраняются»); факт — `registry.issue_grant` (`registry.py:355-415`), `attest_grant` (`:419-476`), `revoke_grant` (`:480-491`) не вызывают `record_event` (в `registry.py` нет ни одного `record_event(` — проверено grep). Журнал `AttestationEvent` (append-only: `attestation_models.py:7`) пишут только S-35-сервисы: `attestation_core.py:395` `grant_revoked`, `:417` `grant_activated`, `:446` `grant_suspended`; `attestation.py:158` `grant_issued` и др. `suspend_grant` (используется UI) событие пишет — и тест `test_suspend_active_grant_writes_status_and_event` это подтверждает; для approve/issue/attest/revoke таких проверок нет.

**Проблема.** UI-аттестация переводит pending→active, но в журнале нет ни `grant_activated`, ни `grant_issued`/`grant_revoked` с `company_id`; журнал аттестации (единственный append-only аудит S-35, на него опираются отчёты `attestation_core.py:773` и т.п.) не отражает действия, сделанные через новую страницу. Это расходится с заявлением в докстринге и с прежним путём (admin actions шли через `attestation.reattestate` → `evaluate_grant` → `record_event`). Событие `grant_suspended` пишется, остальные — нет: аудит неполный и непоследовательный.

**Как исправить.** Либо вести действия через S-35-сервисы с актором (например, для аттестации — `attestation_core`-функцию активации выдачи, которая пишет `grant_activated`/`grant_suspended` с actor/company), либо в `registry.*`/вьюхах явно вызывать `record_event(action=..., actor=request.user, company_id=company_id_for_grant(grant), ...)` до/после сохранения; во вьюхе не писать в докстринге «журнал сохраняется», пока это не так. Покрыть тестами наличие `AttestationEvent` для attest/issue/revoke (как уже сделано для suspend).

### M-2 (MAJOR) — синтетический `attestation_ref` открывает допуск без протокола

**Где:** `institute/views_grants.py:374-378`:
`if not attestation_ref: attestation_ref = f'ui-attestation:{username}:{date}'`, далее `registry.attest_grant(...)` → `status=ACTIVE`, `attestation_status=ATTESTED`, CheckConstraint `institute_grant_active_requires_attestation` удовлетворён непустой синтетикой. Поле в форме (`skill_grant_list.html:155-156`) не `required` и не помечено как необязательное; тест `test_attest_grant_default_refs_and_now` закрепляет это поведение.

**Проблема.** И6 и модель требуют «ссылку на протокол аттестации» (`SkillGrant.attestation_ref`). Автогенерация строки вида `ui-attestation:admin:2026-12-27` при пустом поле записывает в поле протокола фиктивное значение, неотличимое от настоящей ссылки, и позволяет открыть допуск (pending→active) одним кликом без указания протокола. `eval_ref` тоже можно не указывать — подставится `skill.eval_ref` (это ок), но протокол — обязательный человеческий артефакт.

**Как исправить.** Сделать `attestation_ref` обязательным на сервере (как `reason` в suspend): при пустом — `ValidationError('Укажите протокол аттестации')` и сообщение в форму; в шаблоне `required`. Если авто-метка нужна как временная — писать её в отдельное поле/явно помечать и не выдавать за протокол; тест заменить на негативный.

### m-1 (MINOR) — недостоверный текст о привязке графа
`institute/templates/institute/agent_detail.html:138`: «Привязка — в разделе «Графы агентов» (поле «Должность института»)». В UI конструктора такого поля нет (grep по `agent_builder/templates`, `views_graphs.py`: только координаты узлов; поле `position` есть лишь в модели `agent_builder/models.py:48` и в Django-admin). Сервис запуска (`agent_position_runs.py:269`) по-прежнему пишет «в админке». Правка убрала слово «админке», но поле от этого в UI не появилось → пользователь ищет его в «Графах агентов» и не находит. Исправить: вернуть «в админке «Графы агентов» (поле «Должность института»)» (это привязка графа, не выдача/аттестация — под запрет admin-ссылок в рамках задачи не подпадает) или добавить поле в UI графов.

### m-2 (MINOR) — гонка в suspend
`views_grants.py:410-416`: статус проверяется по объекту, прочитанному вне транзакции; `attestation_core.suspend_grant:431-451` под `select_for_update` НЕ проверяет, что `current.status == ACTIVE` — при любом статусе сбрасывает `attestation_status=REQUIRED`/baseline и пишет `grant_suspended` (`result='blocked'`). Если между проверкой и блокировкой выдачу отозвали/архивировали, событие и сброс лягут на не-ACTIVE выдачу. Исправить: в `suspend_grant` под локом `if current.status != Active: raise ValidationError(...)` (или передавать ожидаемый статус), во вьюхе ловить и показывать ошибку.

### m-3 (MINOR) — пустая причина отзыва
`views_grants.py:440-442`: `reason` не валидируется, `revoke_grant(..., reason='')` запишет пустой `revoke_reason`. В UI поле с placeholder «причина отзыва», но не обязательное. Для симметрии с suspend — требовать непустую причину (или осознанно разрешить и убрать placeholder-обман).

### i-1 (INFO/вопрос) — область видимости чтения
Страницы `/institute/grants/` и `/institute/skills/` доступны любому пользователю панели, привязанному к любой компании (`_gated` → login → `ensure_panel_access`), и показывают выдачи/навыки всех компаний, включая ФИО `granted_by/attested_by`, `attestation_ref`, `eval_ref`. Если реестр института — глобальный справочник, это нормально; если нет — чтение тоже нужно ограничивать (через `PositionEmployment.company` / `accessible_*`), как это сделано для находок/пробегов. Прошу подтвердить владельца/тить.

### i-2 (INFO) — права действий
`can_manage_skill_registry` (`access.py:254-266`) = `is_staff ∧ can_manage_attestation` (роль admin/gip или superuser). Совпадает с прежним условием показа ссылок в карточке (`views_agents._manage_links` до ветки: `user.is_staff and access.can_manage_attestation(user)`) — т.е. круг не шире заявленного. Замечания: (а) раньше `SkillGrant` в админке был read-only для всех (`institute/admin.py:184-215`: `has_add/change/delete_permission → False`), теперь эта группа реально мутирует выдачи — это и есть цель «всё в своём интерфейсе», но закрепляю как осознанное расширение возможностей внутри той же роли; (б) superuser без `is_staff=True` получает 403 на действиях (при обычной конфигурации Django superuser staff, но стоит знать); (в) `can_manage_attestation` не company-scoped сам по себе — компанейность обеспечивается только сервисами S-35, что и приводит к B-1.

## Направления проверки (итог)

### 1. Права/безопасность UI
- Просмотр: `_gated` (флаг `AI_CHECKS_ENABLED` → 404, иначе `login_required` → 302) + `ensure_panel_access` → 403 без компании. Подтверждено тестами (302 аноним, 403 без компании, 404 при выключенном флаге).
- Действия: `@_gated @require_POST` + `ensure_panel_access` + `ensure_manage_skill_registry`; POST viewer / nonstaff admin / staff-viewer → 403 и БД без изменений; аноним POST → 302 на login; GET на action-URL → 405; CSRF enforced (`test_csrf_enforced`: без токена 403, с токеном 302 и статус revoked). Проверено и кодом, и тестами.
- GET-действий, меняющих состояние, нет; open redirect нет (редиректы только `reverse(...)` + `urlencode`); SQL-инъекций нет (ORM, фильтры через `Q`/`icontains`/`__in`, значения ограничены по длине и валидируются по choices для статусов/стадии/функции); XSS — шаблоны автоэкранируют `filters.*`, `message`, поля Grant/Skill; `page_prefix` — `urlencode` (безопасно); тест с `<script>` проходит.
- Действия идут через доменные сервисы: `registry.approve_skill`, `registry.issue_grant`, `registry.attest_grant`, `attestation_core.suspend_grant`, `registry.revoke_grant`; невалидные переходы ловятся (`ValidationError`/`InvariantViolation`/`ValueError` → flash-error + 302, без 500; `_MANAGE_ERRORS` покрывает типы, которые эти сервисы реально бросают — проверено по коду). Ошибки: approve не-draft, approve без eval_ref, issue на draft / дубль / пустой выбор, attest не-pending / неверный eval_ref, suspend не-active / без причины, revoke уже отозванной — всё покрыто тестами, статусы не меняются.
- **Не соблюдено:** company scope (B-1), журнал (M-1), фиктивный протокол (M-2).

### 2. Замена админ-ссылок
- В `institute/templates` и `agent_builder/templates` не осталось `admin:`/`/admin/`-ссылок (grep по 28 шаблонам — 0 совпадений). `manage_urls` в шаблонах используются только `grants`/`skills` (agent_detail.html:120-121, skill_coverage.html:161-162); удалённые ключи (`attestation_cycles`, `position`) нигде не читаются.
- Ссылки ведут на нативные страницы с корректными фильтрами: карточка → `/institute/grants/?position=<code>` (для kept slug 'architect' → фильтр понимает обе формы, тест `test_catalog_card_links_to_native_pages`), покрытие → `?position=<row.position_code>&skill=<row.skill_code>` (urlencode), каталог/покрытие/новые страницы — без `/admin/`.
- Вкладка «Выдачи навыков» в `_agent_builder_nav.html:37-41` внутри `{% if ai_checks_enabled and institute_agents_allowed %}` — видна тем же, кому доступны страницы института (по правам), активна на `skill_grant_list`/`skill_list`. Тесты навигации обновлены (6 вкладок) и зелёные.
- Существующие страницы/навигация не сломаны (см. прогоны).

### 3. Алиасы kept-должностей
- 12 пар `PROD_CODE_BY_CANONICAL` (`institute/domain/position_aliases.py:20-33`) сверены с `openspec/changes/institute-agent-skills/mapping-v2.md` §1 (строки «kept»: 1,2,3,5,6,7,8,11,12,16,17,18) и с отчётом `_analysis/prod-activate-institute-agents-2026-12-27.md` (строка 17: `GIP-ASIST-01→assistant-gip`, `GIP-DISP-01→brigade-dispatcher`, `АР-АРХ-01→architect`, `ВЕРИФ-01→independent-verifier`, `ВК-ИНЖ-01→vk-engineer`, `ГП-ИНЖ-01→genplan-engineer`, `КВОТ-01→limit-control`, `НКОНТР-01→normcontrol`, `ОВ-ИНЖ-02→ov-engineer`, `СС-ИНЖ-01→ss-engineer`, `ЭКСП-01→external-expertise`, `ЭОМ-ИНЖ-01→eom-engineer`) — совпадение 12/12, включая переименованные 26.12 коды. Предшественники (`АР-ЧЕРТ-01`, `КР-РАСЧ-01`, `ОВ-РАСЧ-01`, `ПРОВ-АРХ-01`, `ПРОВ-РАСЧ-01`, `КР-КОНСТР-01`) в алиасы не входят — соответствует заявлению.
- Маппинг не ослабляет доступ/тенантность: это чистое сопоставление кодов должностей (канонизация входа в `resolve_skills`, `agent_tools.*`, `agent_position_runs.resolve_position_run_context/launch_position_run`, `agent_catalog._registry_positions/build_detail`, `skill_coverage.clean_filters/_load_facts/build_coverage`, `views_agents.agent_catalog_detail`, `graphs._bind_institute_position`). Проверок прав/company он не касается и не подменяет чужие должности: неизвестный код возвращается как есть; при наличии и канонического, и прод-кода предпочтение каноническому (документировано в `agent_catalog.py:80-102`, `skill_coverage.py:109-120`); `find_position` — точное совпадение по вариантам, без `icontains`.
- 24 графа/выдачи не ломаются: для не-алиасовых кодов `canonical_position_code` — тождественна; `position_code_variants` для них = (code,); `_registry_positions`/`build_coverage` ведут себя как раньше. Каталог на 28 позиций, выдача/покрытие/запуск по slug и прод-коду — тесты `test_position_aliases` (все зелёные). Регрессий K7/шаблонов/навигации нет (2052 OK).
- Изменение `position_code` в возвращаемом контексте `resolve_position_run_context` (теперь канонический slug вместо прод-кода) — для kept-должностей ранее путь не работал (`position_unknown`, отчёт), поэтому регрессии для них нет; для остальных значение то же.

### 4. Качество/тесты
- Новые тесты доказательные: права (аноним/без компании/флаг/роли/superuser), POST меняет состояние (approve/issue/attest/suspend/revoke — проверяются поля и статусы в БД), негативные (невалидные переходы, дубли, пустые поля, неверный eval_ref — статусы не меняются), CSRF, 405 на GET, XSS, пагинация/фильтры/счётчики, отсутствие `/admin/` на 5 страницах, ссылки/фильтры, журнал для suspend. Пробелы: company-scope негатив (B-1), журнал для attest/issue/revoke (M-1), отсутствие теста «обязательный attestation_ref» (наоборот, тест закрепляет авто-подстановку — M-2).
- Правки существующих тестов не ослабили проверки: в `test_agent_catalog_ui.py` admin-ассерты заменены на нативные + `assertNotIn('/admin/institute/')`/`/admin/`; в `test_agent_wave4.py` — аналогично; `test_nav_link.py`/`test_s44_observability_ui.py` — счётчик вкладок 5→6 с добавлением новой роли в EXPECTED. Удалённых проверок без замены нет.
- `test_position_aliases.py` — 12 пар, обратимость, неизвестные коды, варианты, unit на `resolve_skills`/`agent_tools`, на коде: `find_position`, каталог 28/28, карточка/покрытие/контекст/launch/граф, фильтр страницы выдач по каноническому slug.

### 5. Совместимость
- `main`/`origin/main` = `a9b9c62` — не изменён; ветка только добавляет поверх базы; миграций и изменений моделей нет (`makemigrations --check --dry-run` → «No changes detected»); `openspec validate institute-agent-skills` → «Change ... is valid».

## Что запускалось (воспроизведено)

| Команда | Результат |
|---|---|
| `.venv\Scripts\python.exe manage.py check` | System check identified no issues (0 silenced) |
| `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run` | No changes detected |
| `.venv\Scripts\python.exe manage.py test institute.tests.test_institute_grants_ui institute.tests.test_position_aliases agent_builder.tests.test_nav_link institute.tests.test_agent_catalog_ui institute.tests.test_agent_wave4 institute.tests.test_s44_observability_ui --parallel 4 --verbosity=1` | Ran 155 tests in 9.5s — OK |
| `.venv\Scripts\python.exe manage.py test institute agent_builder external_api.tests.test_k7_agent_builder_api --parallel 4 --verbosity=1` | Ran 2052 tests in 255.1s — OK (skipped=1) |
| `.venv\Scripts\python.exe manage.py test help --parallel 4 --verbosity=1` | Ran 18 tests in 2.9s — OK |
| `openspec validate institute-agent-skills` | Change 'institute-agent-skills' is valid |

БД: контейнер `sod-db-dev` (5433, healthy), тестовая БД `test_*` создаётся/уничтожается Django; dev-база `sod` не трогалась.

## Что не проверялось

- Живой прод/реальная БД и реальные данные компаний (только код, тесты и отчёт пилота): не проверял, сколько компаний реально имеют `PositionEmployment` в проде и есть ли у них отдельные staff-администраторы — от этого зависит фактическая эксплуатируемость B-1, но не сам факт дыры.
- Рендер в браузере (только HTML из Django test client / чтение шаблонов), UX-поведение без JS-зависимостей.
- S-35a-семантика допуска (EvalRun PASS) за пределами прочитанного кода; вывод, что `attestation_status=ATTESTED` из `registry.attest_grant` не открывает допуск без EvalRun, сделан по комментариям/коду (`registry.py:391-396`, `:438-440`) и не проверялся отдельным тестом.
- Ветки/окружения других сессий (`.dsh-wt-w4/` и пр.) — только зафиксированы как untracked, не трогались.

## Заключение

Код ветки аккуратный, тесты сильные, алиасы и замена ссылок сделаны корректно; но перед выкладкой нужно закрыть B-1 (company scope на действиях выдачи/аттестации/приостановки/отзыва — и, по решению владельца, определиться с областью чтения), M-1 (журнал `AttestationEvent` для issue/attest/revoke либо правка заявления), M-2 (реальный протокол аттестации вместо авто-подстановки), и поправить m-1..m-3. После этого — повторный прогон затронутых модулей.

---

# Повторная проверка дельты 0c5c9ca..61b4eee

**Ревизор:** code-reviewer (независимая повторная ревизия)
**Дата:** 2026-12-27
**Объект:** единственный новый коммит `61b4eeea462b24b871b8648b620b63e87ebb0c3e` (`feat/institute-grants-ui`, локально и в origin): 9 файлов, +481/−34 — `institute/domain/access.py`, `institute/domain/services/attestation_core.py`, `institute/domain/services/registry.py`, `institute/views_grants.py`, `institute/templates/institute/agent_detail.html`, `institute/templates/institute/skill_grant_list.html`, `institute/tests/test_institute_grants_ui.py`, `institute/tests/test_position_aliases.py`, `docs/PROGRESS.md`.
**Репо:** `C:\Users\abelo\sod-project`; код не менялся, коммитов/пушей/checkout/restore/clean не выполнялось.

## Вердикт: APPROVE

Все обязательные находки прошлой ревизии (BLOCKER B-1, MAJOR-1, MAJOR-2, MINOR m-1..m-3) в `61b4eee` закрыты по коду и подтверждены прогоном; INFO i-1 закрыт для страниц `/institute/grants/` и `/institute/skills/`, глобальность `Skill`/каталога обоснована. Остались только ненарушающие замечания (MINOR/INFO ниже). Регрессий не найдено: полный прогон затронутых приложений 2082 OK (skipped=1).

## Таблица находок

| Находка @0c5c9ca | Уровень | Статус в 61b4eee | Чем подтверждено |
|---|---|---|---|
| B-1: действия issue/attest/suspend/revoke без company scope; селект должностей отдаёт все | BLOCKER | **Закрыта** | `views_grants.py:361,397,438,470`; `attestation_core.py:178-193`; `access.py:281-323`; тесты `GrantsUiCompanyScopeTests` (9 шт.) |
| MAJOR-1: issue/attest/revoke не пишут `AttestationEvent` | MAJOR | **Закрыта** | `registry.py:354-373,375-444,447-519,522-543`; `views_grants.py:369,411,446,476`; тесты на события |
| MAJOR-2: фиктивный `ui-attestation:<user>:<date>` при пустом `attestation_ref` | MAJOR | **Закрыта** | `views_grants.py:399-405`; шаблон `skill_grant_list.html:155-156` (`required`); `test_attest_requires_attestation_ref`; grep `ui-attestation` по коду/шаблонам/докам — 0 (кроме журнала PROGRESS) |
| m-1: текст `agent_detail.html` про привязку графа | MINOR | **Закрыта** | `agent_detail.html:138` согласован с `agent_position_runs.py:269-270`; админка реальна: `agent_builder/admin.py:35-43`, `agent_builder/models.py:48` |
| m-2: гонка `suspend_grant` (статус проверялся до лока) | MINOR | **Закрыта** | `attestation_core.py:426-455` (проверка `:442` под `select_for_update`); `:602` (`evaluate_grant` → `OPEN_GRANT_STATUSES`); `test_suspend_service_rejects_non_active_under_lock` |
| m-3: пустая причина revoke | MINOR | **Закрыта** | `views_grants.py:471-477`; `skill_grant_list.html:176` (`required`); `test_revoke_requires_reason` |
| i-1 (INFO): чтение выдач всех компаний | INFO | **Закрыта** для `/institute/grants/` и `/institute/skills/`; `Skill`/каталог/покрытие оставлены глобальными — обосновано | `views_grants.py:140-149,170-172,228-242,280-284`; `access.py:281-323` |
| i-2/i-3/i-4 (INFO) | INFO | Без изменений / принято | Круг прав `can_manage_skill_registry` прежний (`access.py:254-266`); счётчики теперь company-scoped; `approve_skill` глобален осознанно |

## Находки повторной ревизии (все ненарушающие)

### MINOR-1 (edge-case, не блокирует) — superuser-исключение не абсолютно для должностей без `PositionEmployment`
`institute/domain/services/attestation_core.py:178-181` (`_ensure_scope`) бросает `PermissionDenied` при `company_id is None` ДО проверки `is_superuser`; поэтому `ensure_position_scope` (`:184-187`) и `ensure_grant_scope` (`:190-193`) дают 403 даже superuser'у для несвязанной должности/выдачи. Это совпадает с S-35 (`_ensure_scope` был таким и раньше) и с заявленным «fail-closed», но сужает поведение относительно `0c5c9ca`: для legacy-должностей, созданных вне `hire()` (без кадровой привязки), UI-действия issue/attest/suspend/revoke теперь недоступны никому, включая superuser. Тест `test_unbound_position_denied_for_company_admin` проверяет только company-админа; поведение superuser на несвязанной должности не закреплено.
**Как исправить (на решение владельца):** если такие должности в проде есть — в `_ensure_scope` пропускать superuser до проверки `company_id is None` (`if getattr(actor, 'is_superuser', False): return`); если fail-closed — оставить и добавить тест на superuser + строку в справку/докстринг.

### MINOR-2 (предложение) — сервисные гарды M-2/m-3 живут только во view
`institute/domain/services/registry.py:448-471` (`attest_grant`) по-прежнему принимает пустой `attestation_ref` при прямом вызове, а `revoke_grant` (`:523-535`) — пустую причину. Сегодня единственный не-тестовый вызывающий — `views_grants.py` (grep по `issue_grant(`/`attest_grant(`/`revoke_grant(`: также `attestation.py:147,276`, `seed.py:326,333` — все без `attestation_ref`/причины/актора, поведение прежнее), так что дыры нет; но будущий вызов в обход view сможет создать аттестацию без протокола.
**Как исправить:** в `attest_grant` добавить `if not (attestation_ref or '').strip(): raise ValidationError('Укажите протокол аттестации.')`, в `revoke_grant` — `if not (reason or '').strip(): raise ValidationError('Укажите причину отзыва.')` (либо явно задокументировать, что сервис допускает пустые значения для системных вызовов).

### INFO — остаточное глобальное чтение выдач в карточке каталога (вне дельты)
`institute/domain/services/agent_catalog.py:241-248` (`SkillGrant.objects.filter(position=position)`) и `institute/templates/institute/agent_detail.html:194-216` показывают выдачи любой должности (включая `granted_by`, `attested_by`, `attestation_ref`) любому пользователю панели. Это не изменение `61b4eee` и согласуется с заявленным «каталог/покрытие глобальны»; фиксируется как остаток i-1 на решение владельца, не блокирует.

## Подробно по направлениям

### 1. B-1 — company scope (BLOCKER) — ЗАКРЫТА
- **Мутации.** `grant_issue` (`views_grants.py:361`) вызывает `ensure_position_scope(request.user, position)` до `registry.issue_grant` (`:364-370`); `grant_attest` (`:397`), `grant_suspend` (`:438`), `grant_revoke` (`:470`) — `ensure_grant_scope(request.user, grant)` сразу после `get_object_or_404` и до любых изменений/событий. `PermissionDenied` не входит в `_MANAGE_ERRORS` (`:75`) и пробрасывается → HTTP 403, как в S-35.
- **Семантика скоупа.** `ensure_position_scope`/`ensure_grant_scope` → `company_id_for_position`/`company_id_for_grant` (`attestation_core.py:87-98`) → `PositionEmployment` по должности (OneToOne `attestation_models.py:43-46`, значит одна компания на должность, `.first()` однозначен) → `_ensure_scope` (`:178-181`, fail-closed при `None`) → `access.ensure_attestation_company_access` (`access.py:326-340`): `ensure_manage_attestation` + `profile.company_id == company_id` + `_check_company_access`. Superuser пропускается в `:329-330` (для должностей с привязкой — любая компания; см. MINOR-1 про несвязанные).
- **Подмена компании из запроса.** Компания берётся только из `user.userprofile` (`get_user_company`, `storage/domain/services/access.py:21-24`); POST-поля влияют лишь на id должности/навыка и текст. `is_superuser` — атрибут пользователя из БД. Обычный staff с ролью admin/gip своей компании чужую должность не получит: `_check_company_access` сверяет компанию профиля с компанией должности; при отсутствии профиля/компании/несовпадении `_company_position_ids` (`access.py:281-303`) возвращает пустой queryset (fail-closed).
- **Чтение/селекты.** `skill_grant_list`: queryset из `access.accessible_skill_grants` (`views_grants.py:170-172`), фильтры и пагинация поверх него (утечки через фильтр по коду/названию невозможны), счётчики статусов — `_grant_counts(user)` на том же скоупе (`:140-149`). `skill_list`: счётчики `active_grants`/`pending_grants` ограничены `Q(grants__position__in=accessible_institute_positions(user))` (`:228-242`); селект должностей формы выдачи — `accessible_institute_positions(...).order_by(...)` (`:280-284`). Глобальный остаток `Skill` и `approve_skill` — осознанное решение (модель `Skill` без компании, общий реестр; счётчики `_skill_counts`/`skills_total` — по реестру), принято.
- **Тесты.** `GrantsUiCompanyScopeTests` (9 тестов): A→B issue/attest/suspend/revoke = 403, статусы и `AttestationEvent` не меняются (issue — выдачи нет), B у себя успешно issue(pending)→attest(active)→suspend(suspended)→revoke(revoked) с событиями actor=b и company_id=B; селект должностей: A видит только A, B только B, superuser все; список/счётчики: viewer A видит 2 свои выдачи, не видит B, superuser 4; счётчики навыков A=(1,0), superuser=(2,0); должность без компании → 403. Прогон зелёный.

### 2. M-1 — журнал `AttestationEvent` (MAJOR) — ЗАКРЫТА
- **Реализация.** `_record_grant_event` (`registry.py:354-373`) пишет только при `actor is not None` через append-only `attestation_core.record_event` (`attestation_core.py:124-155`): `actor` — пользователь, `actor_label` — username (через `actor_label`), `company_id=core.company_id_for_grant(grant)` (из `PositionEmployment`), `grant/position/skill` — из выдачи, payload — `grant_snapshot` (`:158-175`): status, owner, granted_by/attested_by, attestation_ref, eval_ref, baseline, revoke_reason.
- **События.** issue → `grant_issued`, result = `grant.status` (`registry.py:441-443`), внутри `@transaction.atomic` (`:375`); attest → на каждую замещённую active-выдачу `grant_revoked` с reason замещения (`:494-497`), затем `grant_activated` с result `active` (`:515-518`), всё в одном `@transaction.atomic` (`:447`), причём `ensure_valid` (`:509-513`) выполняется после временных сохранений, но в той же транзакции — при `InvariantViolation` откатываются и изменения, и события; revoke → `grant_revoked` с reason отзыва (`:539-542`) в `@transaction.atomic` (`:522`). suspend пишет `grant_suspended` сам (как и раньше), дублей нет.
- **Атомарность/откат.** Все сервисы обёрнуты `@transaction.atomic`; `core.record_event` — обычный `AttestationEvent.objects.create` в той же транзакции; при откате/ошибке событие не остаётся. Внешних `try/except Exception` вокруг сервисов во view нет (`_MANAGE_ERRORS` — только `ValidationError, ValueError, InvariantViolation`, `:75`), так что 500/исключение → откат транзакции и flash-error для валидных ошибок.
- **Дублей и регресса S-35 нет.** S-35 `hire_position` вызывает `registry.issue_grant` без актора (`attestation.py:147-150`) и сам пишет `grant_issued` (`:157-161`); `_ensure_successor_grant` (`:276-279`) и `seed.py:326,333` — без актора; `evaluate_grant`/`transfer_skill_version` идут через `activate_grant`/`suspend_grant`, не через `registry.attest_grant`; сигналов на `SkillGrant`, создающих события, нет (`cache_signals.py:88-96` — только инвалидация кэша). Вьюхи передают `actor=request.user` во всех четырёх действиях (`views_grants.py:369,411,446,476`).
- **m-2 не ломает S-35.** `suspend_grant(..., expected_statuses=(GrantStatus.ACTIVE,))` (`attestation_core.py:426-455`); `evaluate_grant` передаёт `OPEN_GRANT_STATUSES` (`:602`) — pending/suspended в цикле оценки остаются в своём статусе и требуют реаттестации, как раньше; остальные вызовы `suspend_grant` передают только active-выдачи: `attestation.py:365-369` (проверка `fresh.status == ACTIVE`), `attestation_core.py:678-702` (фильтр `status=GrantStatus.ACTIVE`); `_suspend_if_open` — отдельная функция. Полный прогон зелёный.
- **Тесты.** issue — `grant_issued` с actor/actor_label/company_id/result=pending; attest — `grant_activated` с actor/actor_label/company_id и `payload.attestation_ref`; suspend — `grant_suspended` с actor и company_id; revoke — `grant_revoked` с actor/actor_label/company_id/reason; у компании B — те же проверки. Замещение (`grant_revoked` по вытесненной active-выдаче) отдельным тестом в дельте не покрыто — проверено чтением кода (`:479-497`); это пробел покрытия, а не дефект.

### 3. M-2 — обязательный `attestation_ref` (MAJOR) — ЗАКРЫТА
- `views_grants.py:399-405`: значение strip'ается; пустое → `ValidationError('Укажите протокол аттестации (ссылку на протокол).')` → `_MANAGE_ERRORS` → flash-error + PRG-редирект; `registry.attest_grant` не вызывается, статус/поля/события не меняются. Авто-подстановка `ui-attestation:…` удалена, неиспользуемый импорт `timezone` убран. Шаблон `skill_grant_list.html:155-156`: `required` на поле.
- `test_attest_requires_attestation_ref` заменил прежний тест авто-подстановки: кейсы `''`, `'   '`, `'\t\n'`; проверяет `alert-danger`, текст ошибки, `status=pending`, `attested_at=None`, `attestation_ref=''`, отсутствие `grant_activated`. `eval_ref` по-прежнему валидируется И6 (`test_attest_with_wrong_eval_ref_gives_error_and_stays_pending` зелёный). Остаточное сервисное послабление — см. MINOR-2.

### 4. MINOR/INFO
- **m-1.** `agent_detail.html:138`: текст «Привязка — в админке «Графы агентов» (поле «Должность института»); либо граф привязывается автоматически, если создать его из шаблона `institute:<code>`». Соответствует сообщению сервиса запуска (`agent_position_runs.py:269-270`); админка существует: `AgentGraphAdmin` (`agent_builder/admin.py:35-43`) с полем `position`, `verbose_name='Должность института'` (`agent_builder/models.py:48`), `verbose_name_plural='Графы агентов'` (миграция `agent_builder/migrations/0001_agentgraph_agentgraphversion.py:33`). Ссылок на `/admin/` не добавлено (простой текст).
- **m-2.** `attestation_core.py:426-455`: статус читается заново под `select_for_update` и проверяется на вхождение в `expected_statuses` (`:442-446`) до любых изменений полей и до `record_event`; не-active (по умолчанию) → `ValidationError`, сброс `attestation_status=REQUIRED`/baseline и событие не пишутся. `evaluate_grant` → `OPEN_GRANT_STATUSES` (`:602`). Оптимистичная проверка во view (`views_grants.py:441-442`) оставлена — безвредна. Тест `test_suspend_service_rejects_non_active_under_lock`: прямой вызов на pending и revoked → исключение, статус и число событий без изменений. Гонка проверена чтением кода и прямым вызовом сервиса, не двумя реальными параллельными транзакциями.
- **m-3.** `views_grants.py:471-477`: пустая/пробельная причина → `ValidationError('Укажите причину отзыва.')` до `registry.revoke_grant`; шаблон `:176` — `required`; `test_revoke_requires_reason` (`''`, `'   '`) — статус active, `revoke_reason=''`, события нет. `test_action_forms_mark_required_fields` проверяет `required` в HTML обеих форм.
- **i-1.** Закрыта для `/institute/grants/` (список, счётчики, фильтры) и `/institute/skills/` (счётчики выдач, селект должностей). `Skill` (список версий, «Одобрить версию») и каталог/покрытие — глобальные по дизайну (у `Skill` нет компании), зафиксировано в докстринге `views_grants.py` и в PROGRESS; принято. Остаточное глобальное чтение выдач в карточке каталога — INFO выше (вне дельты).
- **i-2/i-3/i-4.** Круг прав `ensure_manage_skill_registry` (`views_grants.py:351,393,434,466`) и `can_manage_skill_registry` (`access.py:254-266`) не менялся; superuser без `is_staff` по-прежнему получает 403 (не расширение); счётчики статусов согласованы со списком.

### 5. Тесты не ослаблены
- В `test_institute_grants_ui.py` из diff только один тест заменён: `test_attest_grant_default_refs_and_now` → `test_attest_requires_attestation_ref` (замена слабее не стала: три вида пустых значений + статус + отсутствие события). Остальные правки — усиление (actor/company_id в существующей проверке suspend) и фикстуры (`PositionEmployment` в `GrantsUiBase`, пагинации, XSS). Удалённых проверок без замены нет. Новых тестовых методов +12 (файл: 41 → 53 `def test_`). В `test_position_aliases.py` — только фикстура `PositionEmployment` для двух должностей (+9 строк), проверки не тронуты.
- `registry.attest_grant` пишет `grant_revoked` по замещённым выдачам — отдельного теста на это в дельте нет (см. раздел M-1); рекомендуется добавить при следующем касании.

### 6. Git / совместимость
- `feat/institute-grants-ui` (локально и `origin/…`) = `61b4eeea462b24b871b8648b620b63e87ebb0c3e`; `main` = `origin/main` = `a9b9c628ecf15bc6323c1bdd9bc22a2c61fc67b9` — не изменён; `a9b9c62` — предок `61b4eee` (`merge-base --is-ancestor` = 0); в диапазоне `0c5c9ca..61b4eee` ровно один коммит; от `a9b9c62` до `61b4eee` — только изменения ветки (6 A, 23 M, без удалений).
- Отслеживаемое рабочее дерево чисто (`git status --short --untracked-files=no` пуст); untracked-файлы других сессий (`.dsh-wt-w4/`, `.dsh/`, `_analysis/*`, `ai_checks_media_*/`) не трогались; `checkout --`/`restore`/`clean` не выполнялись.
- Модели/миграции не менялись (`makemigrations --check --dry-run` → «No changes detected»).

## Что проверялось запуском (мои прогоны, 27.12.2026; контейнер `sod-db-dev` 5433 healthy; тестовая БД `test_*` создаётся/уничтожается Django, dev-база `sod` не трогалась)

| Команда | Результат |
|---|---|
| `.venv\Scripts\python.exe manage.py check` | System check identified no issues (0 silenced) |
| `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run` | No changes detected |
| `.venv\Scripts\python.exe manage.py test institute.tests.test_institute_grants_ui institute.tests.test_position_aliases institute.tests.test_agent_catalog_ui institute.tests.test_agent_wave4 agent_builder.tests.test_nav_link institute.tests.test_s44_observability_ui --parallel 4 --verbosity=1` | **Ran 167 tests in 11.287s — OK** (exit 0) |
| `.venv\Scripts\python.exe manage.py test institute agent_builder external_api.tests.test_k7_agent_builder_api help --parallel 4 --verbosity=1` | **Ran 2082 tests in 260.444s — OK (skipped=1)** (exit 0) |
| `openspec validate institute-agent-skills` | Change 'institute-agent-skills' is valid |

Заявленные исполнителем цифры воспроизведены: 2082 OK (skipped=1); `check`/`makemigrations` чистые. Логи: `%TEMP%\grants_recheck_targeted.log`, `%TEMP%\grants_recheck_full.log`.

## Что не проверялось
- Живая/прод-БД и реальные данные: сколько должностей без `PositionEmployment` существует (влияет на практическую значимость MINOR-1), но не на корректность скоупа.
- Браузерный рендер и поведение HTML5-`required` в JS (проверены только атрибут в HTML и серверная валидация).
- Реальная конкурентная гонка suspend двумя транзакциями (m-2 подтверждена кодом и прямым вызовом сервиса на pending/revoked).
- Страницы вне дельты (`agent_catalog`, `skill_coverage`) — только точечный grep/чтение на предмет остаточного глобального чтения выдач (INFO выше).

## Заключение повторной ревизии

Дельта `0c5c9ca..61b4eee` добросовестно закрывает B-1 (company scope действий, чтения и селектов через `PositionEmployment`, superuser-исключение, fail-closed), MAJOR-1 (события `grant_issued`/`grant_activated`/`grant_revoked` в той же транзакции с актором и компанией, без дублей S-35), MAJOR-2 (обязательный `attestation_ref`, фиктивных значений нет) и MINOR m-1..m-3. Обязательных находок не осталось. **Вердикт: APPROVE.** Ненарушающие к исполнению пожелания: решить по MINOR-1 (superuser на должностях без привязки), при случае закрыть MINOR-2 (валидация в сервисах) и добавить тест на `grant_revoked` по замещённой выдаче.

— code-reviewer
