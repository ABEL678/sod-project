# Приёмочный аудит пакета P2 (T7–T9) фичи «Клиент подключает свой ИИ (LLM + эмбеддинги) через вьюшку в СОД»

**Пакет:** P2 = T7–T9 плана v2 (`company_ai_settings_PLAN_rev2.md`).
**Диапазон пакета:** `293b132..dbb6add` — 3 коммита: `752544f` (T7 — вьюха/форма/права/шаблон/ссылка), `bb7d235` (T8 — проба «Проверить подключение»), `dbb6add` (T9 — синхронные доки и финальные проверки).
**Ветка / HEAD:** `feat/company-ai-settings`, HEAD `dbb6add` (родитель T7 — `293b132`).
**Дата:** 15.12.2026 (проектная дата).
**Аудитор:** 代码审查员 (независимая проверка; код не менялся; в репозиторий добавлен только этот файл отчёта).
**Вердикт:** **APPROVE** (0 BLOCKER, 0 MAJOR, 2 MINOR, 4 INFO; остаточные замечания ниже не блокируют приёмку).

---

## 0. Метод, что прочитано и что прогнано

| Проверка | Способ | Результат |
|---|---|---|
| состояние дерева | `git status --short --branch`, `git log --oneline --parents -4`, `git rev-parse HEAD` | ветка `feat/company-ai-settings`, HEAD `dbb6add`; чужие untracked на начало аудита: `.dsh/`, `_analysis/*.md`, `ai_checks_media_cey9kvoi/`, `ai_checks_media_ga2up67g/` — не тронуты |
| состав пакета | `git show --name-only --format="%h %s"` по `752544f`, `bb7d235`, `dbb6add`; `git diff --numstat 293b132..dbb6add` | 11 файлов, все ожидаемые: `ai_checks/views_ai_settings.py` (450), `ai_checks/forms.py` (387), `ai_checks/urls.py` (+4/−1), `ai_checks/templates/ai_checks/ai_settings.html` (285), `storage/adapters/templates/storage/dashboard.html` (+20), `ai_checks/tests/test_ai_settings_view.py` (628), `ai_checks/tests/test_ai_settings_probe.py` (506), `ai_checks/adapters/net_guard.py` (только докстринг, +8/−6), `docs/ARCHITECTURE.md`, `docs/PROGRESS.md`, `docs/MASTER_SPEC_4.0.md`; чужих файлов, `ai_checks_media_*`, `_analysis`, `.dsh` в коммитах нет |
| план и регламент | `company_ai_settings_PLAN_rev2.md` §2.3–§2.10, §3 T7–T9 (§3.2), §4, §10; `HARNESS_RULES.md` (§3, §6, §8); `AGENTS.md` (в контексте) | прочитано |
| контекст P1 | `docs/audit/2026-12-15-company-ai-settings-p1.md`, `...-p1-recheck.md`; код P1-механизмов: `ai_checks/domain/ai_settings.py` (619 строк), `ai_checks/domain/crypto.py`, `ai_checks/domain/url_rules.py`, `ai_checks/adapters/net_guard.py`, `llm_openai.py`, `embedding_openai.py`, `llm_http.py` (фрагменты), `embedding_gigachat.py` (фрагменты), `embedding_onnx.py` (grep), `ai_checks/domain/models.py` (choices) | прочитано; P2 использует P1-механизмы (резолверы, `save_company_ai_settings`, `net_guard`, `base_url_from_company`, криптообёртку) и не ослабляет их (в T8 изменён только докстринг `net_guard`) |
| код P2 | `ai_checks/views_ai_settings.py`, `ai_checks/forms.py`, `ai_checks/templates/ai_checks/ai_settings.html`, `ai_checks/urls.py`, `storage/adapters/templates/storage/dashboard.html`, `ai_checks/tests/test_ai_settings_view.py`, `ai_checks/tests/test_ai_settings_probe.py` — целиком; `ai_checks/context_processors.py`, `sod_core/urls.py`, `sod_core/settings.py` (grep `AI_*`) | прочитано |
| синхронные доки | diff `docs/ARCHITECTURE.md` (1.85–1.87, §3.2, §5.4, §8.9–8.11), `docs/PROGRESS.md` (записи T7–T9), `docs/MASTER_SPEC_4.0.md` (§11, §12/12.1) | прочитано; сверено с кодом и фактическими прогонами |
| точечные тесты P2 | `manage.py test ai_checks.tests.test_ai_settings_view ai_checks.tests.test_ai_settings_probe --settings=accept_settings --parallel 4 --verbosity=1` | **45 тестов, OK** (29 view + 16 probe) |
| регресс P1-механизмов | `manage.py test ai_checks.tests.test_company_ai_url_guard ai_checks.tests.test_ai_settings_resolver ai_checks.tests.test_company_ai_services ai_checks.tests.test_openai_compatible ai_checks.tests.test_company_ai_adapters ai_checks.tests.test_embedding_space ai_checks.tests.test_company_ai_settings_model mail.tests.test_crypto --settings=accept_settings --parallel 4 --verbosity=1` | **242 теста, OK** |
| `ai_checks` целиком (агрегированно) | `manage.py test ai_checks --settings=accept_settings --parallel 4 --verbosity=1` | **441 тест, OK (skipped=1)** — совпадает с записью T9 в `PROGRESS.md` |
| Django check / миграционный дрейф | `manage.py check --settings=accept_settings`; `manage.py makemigrations --check --dry-run --settings=accept_settings` | `System check identified no issues (0 silenced)`; `No changes detected` (при проверке было предупреждение о несуществующей `sod_p2_audit` — имя тестовой БД аудитора, а не дефект репозитория) |
| гигиена / лимит строк / зависимости | `git diff --check 293b132..dbb6add`; grep добавленных строк на `print(`/`TODO`/`FIXME`; проверка изменения `requirements.txt`; подсчёт строк | diff-check чист, запрещённых конструкций нет, `requirements.txt` не менялся, новых зависимостей нет; все новые/изменённые файлы < 800 строк (максимум — `test_ai_settings_view.py`, 628); `ai_checks/views.py` (754) не трогался |

Команды запускались через `.venv\Scripts\python.exe`, `PYTHONPATH=C:\Users\abelo\AppData\Local\Temp\sod_accept`; для прогонов, чтобы не занимать `test_sod`, использовалось отдельное имя `POSTGRES_DB=sod_p2_audit` (раннер создал и удалил `test_sod_p2_audit`); dev-база `sod` не использовалась. Контейнер `sod-db-dev` — healthy, порт 5433. Замеры времени не снимались.

**Побочный артефакт прогона:** после агрегированного прогона `ai_checks` в дереве появился новый untracked-каталог `ai_checks_media_as6ur5li/` (нулевые stub-PDF из существующих тестов приложения). Он не создавался целенаправленно, не чистился (правила разрешают уборку только в `%TEMP%`) и в отчётный коммит не включён; при сверке `git status` учтён как артефакт аудиторского прогона.

---

## 1. Права и изоляция

Проверено по коду и тестам:

- `@login_required` (аноним GET/POST → 302 на `/login/`), `@require_http_methods(['GET', 'POST'])`, `@never_cache`; гейт `AI_CHECKS_ENABLED=False` → 404 (`views_ai_settings.py:96-99,411-418`).
- Компания — единственный источник `request.user.userprofile.company`; `company_id`/`company` из запроса не читаются (`views_ai_settings.py:102-126,417-418`). Тесты: `test_post_ignores_company_id_from_request`, `test_superuser_works_only_in_own_profile_company` — изменения только в компании A, B не тронута.
- Роли не `admin` (gip/manager/developer/viewer/normocontrol/checker) → 403 на GET и POST, запись не меняется (`test_non_admin_roles_forbidden`); admin без компании → 403; суперпользователь без компании → 403; суперпользователь со своей компанией работает только в ней (`test_superuser_without_company_forbidden`, `test_superuser_works_only_in_own_profile_company`).
- Проба `action=test` проходит те же проверки до ветвления: не-admin → 403 без вызовов адаптеров, аноним → 302, `AI_CHECKS_ENABLED=False` → 404 (`test_ai_settings_probe.py:471-496`); `company_id` и поля формы из того же POST игнорируются, проверяется сохранённая конфигурация (`:446-468`).
- CSRF: форма и форма-кнопка пробы содержат `{% csrf_token %}` (`ai_settings.html:49,263`); тест с `enforce_csrf_checks=True` без токена → 403, с токеном → 302 (`test_ai_settings_view.py:223-241`). Защита действует на весь POST (включая `action=test`) middleware-ом.
- Ссылка в `dashboard.html` — только `ai_checks_enabled` и `role == 'admin'` (`dashboard.html:184`), это навигационная подсказка, а не защита; вьюха проверяет права сама.

Замечаний по этому направлению нет. **BLOCKER/MAJOR — 0.**

---

## 2. Утечки ключей и санитизация

- Поля ключей — `PasswordInput(render_value=False)`, без `value`; в HTML только маска «ключ задан / ключ не задан» через булевы `llm_key_set`/`embedding_key_set` из `_render_page` (`forms.py:87-98,130-141,162-168`; `views_ai_settings.py:394-408`; шаблон `ai_settings.html:125-129,212-216`).
- Тесты `response.content`: нет открытых ключей и Fernet-токенов; `type="password"` и отсутствие `value` у обоих полей; после PRG поле пустое (`test_ai_settings_view.py:252-271,281-314`); при ошибке формы введённый ключ в HTML не возвращается (`:420-447,538-550`).
- Пустое поле не затирает сохранённый ключ; «Очистить ключ» очищает (в т. ч. без `AI_SECRET_KEY`), но при активных своих настройках без нового ключа даёт ошибку (`:328-375`); «Очистить ключ» старше введённого ключа — согласовано с `save_company_ai_settings` (`ai_settings.py:490-511`).
- Сервис сохранения шифрует ключи Fernet-токенами до записи, ошибка без `AI_SECRET_KEY` — до любой записи (`ai_settings.py:503-511,571-607`); тест создания записи без `AI_SECRET_KEY` — ошибка формы, запись не создана (`:538-550`).
- Проба: `_row_secrets` собирает токены строки и best-effort расшифрованные ключи; `_sanitize` заменяет их и Fernet-подобные токены на `***`, текст обрезается до 300 символов (`views_ai_settings.py:132-186`). Исключение с ключом/токеном маскируется и в HTML, и в логах (`test_ai_settings_probe.py:318-359`); `httpx.TimeoutException` → отдельный статус «таймаут» (`:395-409`); `AI_SECRET_KEY` отсутствует → обе секции fail-closed без ключей/токенов (`:378-393`).
- Ключи системной конфигурации также добавляются в список секретов после резолва (`views_ai_settings.py:290-291,326-327`). Адаптеры в тексты ошибок ключи и тела ответов не подставляют (проверено по `llm_openai.py:20-23,124-152`, `embedding_openai.py:26,160-191`, `llm_http.py:296-336`).
- Проба не меняет настройки и не пишет `LLMCallLog` (`test_probe_does_not_change_settings_or_write_call_log`); `updated_by` не трогается. `AI_CHECKS_ENABLED=False` → 404.

Замечаний по утечкам нет. **BLOCKER/MAJOR — 0.**

---

## 3. Валидация формы и сохранения

- `*_use_system=False` требует ключ (введённый или сохранённый); для `gigachat`-эмбеддингов засчитывается ключ LLM (`forms.py:204-272,299-308`; тесты `test_own_settings_require_key`, `test_gigachat_embeddings_use_llm_key_as_fallback`).
- `openai_compatible` требует `base_url` + модель + ключ для LLM и эмбеддингов (`forms.py:226-260`; тест `test_openai_compatible_requires_url_model_and_key`).
- Провайдеры ограничены choices модели (`forms.py:72-75,117-121`); модель LLM у `gigachat` — из `AI_AVAILABLE_MODELS` (`forms.py:213-225`; тест `test_unknown_gigachat_model_rejected`). Модель эмбеддингов при этом свободная (см. INFO-1).
- URL: `validate_base_url(value, resolve=True)` — https, хост, без userinfo/query/fragment, без пути эндпоинта, allowlist `AI_COMPANY_AI_ALLOWED_HOSTS`, DNS-резолв и запрет непубличных адресов (`forms.py:277-292`; `net_guard.py:135-158`; `url_rules.py:56-122`). Тесты формы: http, userinfo, query, fragment, `/chat/completions`, `/embeddings`, приватный IP → ошибка поля, запись не изменена; публичный хост → 302 (`test_ai_settings_view.py:420-477`). Allowlist покрыт тестами `test_company_ai_url_guard` (общая функция).
- Ввод ключа без `AI_SECRET_KEY` → `AIProviderConfigError` формы, запись не изменена (см. выше).
- Смена пространства эмбеддингов: `space_change_warning` считается в `clean()`; после успешного сохранения — `messages.warning`; в шаблоне постоянная подсказка о переиндексации (`forms.py:310-358`; `views_ai_settings.py:443-446`; `ai_settings.html:158-167`; тесты `test_space_change_warning_after_save`, `test_same_space_has_no_warning`).
- Сохранение — только через `save_company_ai_settings` (шифрование, «пусто = не менять», очистка, `updated_by`, одна транзакция) (`views_ai_settings.py:433-446`; `ai_settings.py:532-619`); успех → `messages.success` + PRG на ту же страницу.

---

## 4. Проба «Проверить подключение»

- Проверяется сохранённая конфигурация: `row = get_company_ai_settings(company)`, резолверы вызываются по `company`, черновик POST не используется (`views_ai_settings.py:420-429,287-388`). Тест с полями формы/чужим `company_id` это подтверждает.
- LLM: `timeout=min(cfg.timeout, 12)`, `retries=1` для `OpenAICompatibleProvider` и `GigaChatProvider` (один проход цикла); сообщение ровно `ping`; успех — «LLM: подключение OK (провайдер, модель)»; системный GigaChat без ключа — заглушка и статус «подключение не проверялось» (`views_ai_settings.py:189-228,287-320`; тесты `:246-312`).
- Эмбеддинги: `timeout=min(cfg.timeout, 10)`, один `embed_texts(['проверка подключения'])`, проверка `len(vectors[0]) == cfg.dim` и явный текст «получена размерность N вместо 1024 — модель несовместима с индексом»; пустой ответ — отдельная ошибка; успех — пространство и размерность (`views_ai_settings.py:231-284,323-371`; тесты `:361-376`).
- Ошибки: `AIProviderConfigError`/`AISecretKeyError` (через резолвер), `UnsafeURL`, `RuntimeError`, `httpx.HTTPError`, `ValueError` и прочие перехватываются, страница не падает; `UnsafeURL` на непубличный адрес — отказ без создания `httpx.Client` (тест `:411-428`); `RuntimeError` с ключом/токеном маскируется; `httpx.ReadTimeout` → «таймаут» (тест `:395-409`); `AI_SECRET_KEY` отсутствует → fail-closed.
- `LLMCallLog` не пишется, настройки не меняются, `updated_by` не трогается (тест `:446-468`); права/гейт — как у страницы.

**Оценка таймаутов/ретраев.** Формально требование «таймаут ≤ 12/10 с» выполнено как ограничение **на попытку**: LLM-адаптеры получают `retries=1`, эмбеддинг-адаптеры — таймаут 10 с, их модульные `RETRIES=3` не увеличиваются. Однако суммарное время пробы может превышать 10 с: у `OpenAICompatibleEmbedding`/`CloudRuEmbedding`/`GigaChatEmbedding` три попытки с паузами 0.5 и 1.0 с (≈31.5 с при таймауте на запрос; у `GigaChatEmbedding` каждая попытка включает ещё и OAuth-запрос с тем же таймаутом — до ≈61.5 с), а LLM GigaChat при `retries=1` делает OAuth + chat (до ≈24 с). Это укладывается в `--timeout 120` gunicorn (`deploy/gunicorn.service:12`), но противоречит буквальному «проба ≤ 10 с» в UI-подсказке; план R9 («ретраи пробы не увеличивать») соблюдён, и §8.11 ARCHITECTURE честно фиксирует превышение для эмбеддингов. Оценка: **не блокер**, но формулировку UI/доки стоит уточнить «на попытку» (см. F-2).

---

## 5. Регресс и качество

- Существующие тесты не ослаблены: в P2 нет изменений старых тест-файлов, только два новых; регресс P1-механизмов — 242 OK, `ai_checks` целиком — 441 OK (skipped=1), `mail.tests.test_crypto` в составе 242 — OK.
- Заявленные критерии T7–T9 покрыты: права/изоляция, маска ключей и отсутствие ключей в HTML/логах, PRG/пустое поле/очистка, валидация URL (включая приватный IP), `openai_compatible`-обязательности, allowlist GigaChat-модели, ошибка без `AI_SECRET_KEY`, предупреждение о смене пространства, проба (успех/ошибки/размерность/таймаут/unsafe URL/без побочных эффектов/права), ссылка в дашборде. Пробелы — в INFO-2.
- Состав коммитов: явные пути, ровно 11 ожидаемых файлов на пакет; `ai_checks_media_*`, `_analysis/*`, `.dsh/` отсутствуют; T9 — только 3 дока; синхронные доки в T7/T8 идут в тех же коммитах, что и код.
- Синхронные доки соответствуют коду: `ARCHITECTURE` 1.87 с §3.2/§5.4/§8.9–8.11, `PROGRESS` с записями T7–T9 (включая честную оговорку о ретраях пробы), `MASTER_SPEC` §12/12.1; заявленные в T9 441 тест/OK/skipped=1 и 41 файл `+9007/−161` до T9 — подтверждены фактическими командами (42 файла `+9052/−162` уже с T9).
- Лимит 800 строк: новые файлы 387–628 строк, изменённые — меньше; существующий долг `services.py` не входит в P2. `print`/`TODO`/`FIXME` в добавленных строках нет, новых зависимостей нет.

---

## 6. Находки

```
ai_checks/forms.py:198-225,274 / Валидация URL и модели GigaChat выполняется и при *_use_system=True, хотя поля выключенной секции резолвером игнорируются: если сохранённый base_url перестал проходить DNS/allowlist (или модель убрана из AI_AVAILABLE_MODELS), админ не сможет сохранить страницу и вернуть секцию на системные настройки, пока вручную не очистит неактивное поле / MINOR / проверять URL/модель только для секций с *_use_system=False (или не добавлять ошибки по полям выключенной секции) и добавить тест «возврат на системные при недоступном сохранённом URL»
```

```
ai_checks/templates/ai_checks/ai_settings.html:255-257 (и ai_checks/views_ai_settings.py:77-80) / Подпись «эмбеддинги — один текст с таймаутом до 10 с» вводит в заблуждение: таймаут ограничен на попытку, а адаптеры эмбеддингов делают до 3 попыток с паузами (OpenAI/Cloud.ru ≈31.5 с, GigaChat с OAuth ≈61.5 с); LLM GigaChat при retries=1 делает OAuth+chat (до ≈24 с). План R9 («ретраи пробы не увеличивать») и per-attempt лимиты соблюдены, gunicorn timeout 120 с выдерживает, §8.11 ARCHITECTURE оговорку содержит, но UI обещает меньший бюджет / MINOR / уточнить текст UI «на попытку» и, при желании, добавить в адаптеры эмбеддингов параметр attempts для пробы (=1) либо явно описать worst-case в подсказке; добавить тест фактического числа попыток пробы
```

```
ai_checks/forms.py:329 / Импорт приватной функции `_system_embedding_model` из доменного модуля ради расчёта пространства в форме — связность через непубличный API, ломается при рефакторинге резолвера / INFO / вынести публичный helper (например, `system_embedding_model(provider)`) и использовать его в форме
```

```
ai_checks/forms.py:245-272 / Для эмбеддингов `gigachat`/`cloudru` модель не проверяется по allowlist (в настройках есть только `AI_AVAILABLE_MODELS` для LLM); опечатка в имени модели сохраняется и выявляется только пробой/индексацией. В PROGRESS T7 это зафиксировано как осознанное ограничение / INFO / при желании ввести отдельный allowlist моделей эмбеддингов или оставить как есть с явной оговоркой в UI; блокером не является
```

```
ai_checks/tests/test_ai_settings_view.py (нет теста), ai_checks/tests/test_ai_settings_probe.py:471-496 / Не покрыты отдельными тестами: admin с ролью admin, но без профиля (403), отказ формы по allowlist `AI_COMPANY_AI_ALLOWED_HOSTS`, CSRF именно для `action=test`, admin без компании для пробы. Поведение следует из общего кода (одна вьюха/общий middleware), но тесты не фиксируют его явно / INFO / добавить 2–4 коротких теста; текущее покрытие критичных сценариев достаточно
```

```
ai_checks/views_ai_settings.py:189-284 / Проба собирает адаптеры напрямую, а не через фабрики `get_llm_provider`/`get_embedding_service` (чтобы задать retries=1 у LLM); при будущем изменении логики фабрик проба может разойтись с рабочим путём. Отклонение зафиксировано в PROGRESS T8 (п. 8b) / INFO / при рефакторинге предусмотреть параметр retries/attempts в фабрике или общий конструктор; сейчас расхождения с текущими фабриками нет
```

---

## 7. Остаточные замечания

- **Артефакт прогона:** `ai_checks_media_as6ur5li/` — untracked-каталог, созданный агрегированным прогоном `ai_checks` (нулевые stub-PDF); не коммитится и не чистился (уборка вне `%TEMP%` запрещена). Чужие untracked на начало аудита не изменялись.
- **Остаточные риски P1** (DNS rebinding, `services.py` > 800, необратимость сужения `0017` после эксплуатации) остаются принятыми P1-аудитом и в P2 не менялись.
- **Документная ссылка на P2-отчёт:** в `MASTER_SPEC_4.0.md` §12.1 и `PROGRESS.md` (T9) написано, что ссылка на отчёт P2 появится после приёмки; настоящий файл — `docs/audit/2026-12-15-company-ai-settings-p2.md`; отдельной правки доков аудитор не вносил (код/доки проекта не меняются).
- **Рекомендация (не блокирует):** при следующем касании формы закрыть F-1 (валидация неактивных секций) и уточнить формулировку о таймауте пробы; остальные INFO — по желанию.

---

## 8. Итоговый вердикт

**APPROVE.**

Основание: пакет P2 (T7–T9) реализован по плану v2 и не ослабляет P1-механизмы. Права проверяются на сервере для GET/POST/пробы, компания берётся только из профиля, чужой `company_id` игнорируется, суперпользователь ограничен своей компанией; ключи не рендерятся в HTML (маска, `PasswordInput` без value, PRG), ошибки пробы санитизируются (`***`), в логи и `LLMCallLog` ключи не попадают, проба ничего не пишет. Валидация формы покрывает обязательности, провайдеров, GigaChat-allowlist, URL-правила, allowlist, DNS/приватные IP; `save_company_ai_settings` — единственная точка записи. Проба проверяет сохранённую конфигурацию, ограничивает таймаут на попытку, проверяет размерность и пространство, безопасно обрабатывает все классы ошибок, не меняет настройки и не пишет `LLMCallLog`; `AI_CHECKS_ENABLED=False` → 404, права на `action=test` — как у страницы. Точечные тесты 45 OK, регресс P1-механизмов 242 OK, `ai_checks` целиком 441 OK (skipped=1); `check` — 0 issues; `makemigrations --check` — `No changes detected`; состав коммитов чистый, синхронные доки соответствуют коду, лимит 800 и гигиена соблюдены. Находки — только MINOR (валидация неактивных полей формы; формулировка таймаута пробы при ретраях) и INFO (приватный helper, allowlist моделей эмбеддингов, тестовые пробелы, прямой конструктор адаптеров в пробе); блокирующих и существенных дефектов нет.

---

*Аудитор: 代码审查员. Отчёт — только этот файл; код, миграции, доки проекта и чужие untracked не изменялись. Пуш не выполнялся.*
