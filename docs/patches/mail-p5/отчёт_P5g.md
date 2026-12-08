# P-5g — отчёт исполнителя (промпт v4: якорь «реклама и рассылки → SPAM», temperature=0)

**Дата:** 05.12.2026
**База:** `p2` @ `7fcd2d3` (P-5f + docs), основное дерево
**Миграции:** нет (`makemigrations --check` — No changes detected)
**Коммит кода:** `fc39769` (5 файлов)

---

## 1. Версии промпта

Промпт — в коде `mail/domain/classify.py`; в БД версии нет.

- Активная версия: `MAIL_CLASSIFY_PROMPT_VERSION = 'mail_classify_v4'`
  (`_system_prompt_v4()`).
- Сохранены для воспроизводимости:
  - `mail_classify_v1` — `_system_prompt_v1()`;
  - `mail_classify_v2` — `_system_prompt_v2()`;
  - `mail_classify_v3` — `_system_prompt_v3()`.
- `_system_prompt_v4()` собирается из v3 без переписывания CONTRACT-якорей,
  различителя IRD_REQUEST/TASK_REQUEST и шкалы уверенности; перед шкалой
  добавлен блок «Реклама и рассылки vs целевое уведомление».
- Версия пишется в `LLMCallLog.prompt_version` — после прогона там будет
  `mail_classify_v4`.

## 2. Якорь v4 (пункты a–c)

### a) «Реклама и рассылки → SPAM»

Реклама услуг и товаров (включая кредиты, банковские офферы, «одобрение за
N минут»), приглашения оформить подписку, рассылки новостей, акции и
промо-материалы партнёров — **SPAM**, даже если письмо в спокойном
«информационном» тоне и без грубых признаков спама.

### b) Граница с INFO

INFO — только целевые уведомления по проекту/договору (сроки, изменения
регламента, нормативные требования, статусы работ) в рабочем контексте
переписки. Массовый оффер без адресата и без проектного действия — не INFO.

### c) Примеры (не дословно из контрольного набора)

- «Банковский кредит для проектных компаний, решение за пару минут» — SPAM.
- «Подпишитесь на дайджест отраслевых новостей» — SPAM.
- «Напоминаем: срок сдачи раздела АР по договору — 20 декабря» — INFO.
- «С 1 января заявки на согласование принимаются только через СОД» — INFO.
- Ключевая пара: «Оформите подписку на дайджест» — SPAM;
  «Срок сдачи раздела АР — 20 декабря» — INFO.

CONTRACT-якоря v3 и различитель IRD_REQUEST/TASK_REQUEST не переписывались;
шкала уверенности v2 (1.0 / 0.8 / 0.6 и ниже) сохранена.

## 3. Детерминизм: temperature=0

- В `mail/adapters/classify_llm.py` температура уже была жёстко зашита в
  payload (`'temperature': 0`), но не была настройкой.
- Добавлено:
  - `MAIL_CLASSIFY_LLM_TEMPERATURE` в `sod_core/settings.py` — чтение из
    окружения, значение по умолчанию `0.0`;
  - `LocalLLMClassifier(..., temperature=0.0)`, payload берёт
    `self.temperature`;
  - фабрика `get_mail_classify_provider()` передаёт настройку;
  - `MAIL_CLASSIFY_LLM_TEMPERATURE=0` в `.env.example`.
- Эффективное значение в текущем окружении: **0.0** (в `.env` не задано,
  сработал default). Температура зафиксирована 0 — одинаковый текст даёт
  одинаковый ответ в каждом прогоне.

## 4. MAIL_CLASSIFY_LLM_TIMEOUT

- Текущее эффективное значение: **30 секунд** (в `.env` не задано,
  default).
- Читается в `sod_core/settings.py`:
  `MAIL_CLASSIFY_LLM_TIMEOUT = int(os.environ.get('MAIL_CLASSIFY_LLM_TIMEOUT', '30') or 30)`.
- Передаётся в `mail/adapters/classify_llm.py`:
  `timeout=float(getattr(settings, 'MAIL_CLASSIFY_LLM_TIMEOUT', 30) or 30)`.
- Владелец может поднять значение в `.env` (`MAIL_CLASSIFY_LLM_TIMEOUT=...`);
  при повторном прогоне таймаут применяется автоматически.

## 5. Тесты

`mail/tests/test_classification.py` обновлён (количество — **260**, новых
методов не добавлял):
- версия в журнале — `mail_classify_v4`;
- новый якорь «Реклама и рассылки vs целевое уведомление», примеры SPAM/INFO;
- сохранение v1/v2/v3 (сборка по версии, отсутствие v4-якоря в v3);
- проверка `settings.MAIL_CLASSIFY_LLM_TEMPERATURE == 0.0` и
  `LocalLLMClassifier(...).temperature == 0.0`;
- прежние проверки JSON, неизменности категории/статуса, SPAM-подсказки,
  журнала без raw/тела письма — сохранены.

## 6. Прогоны

| Проверка | Результат |
|---|---|
| `manage.py check` | 0 issues |
| `makemigrations --check --dry-run` | No changes detected |
| `manage.py test mail --noinput --parallel 4` | **260/260 OK** (757,1 с) |
| `test_classification` точечно | 17/17 OK |

## 7. Коммит и пуш

- `fc39769` — `mail: P-5g — промпт классификации v4: якорь «реклама и
  рассылки → SPAM», граница с INFO; фиксация temperature=0 для
  воспроизводимости; v1/v2/v3 сохранены; тесты 260/260`.
- Состав: `.env.example`, `mail/adapters/classify_llm.py`,
  `mail/domain/classify.py`, `mail/tests/test_classification.py`,
  `sod_core/settings.py` — 5 файлов, +100/−22.
- `git push origin p2` — `7fcd2d3..fc39769  p2 -> p2`.
- Отчёт — отдельным docs-коммитом (как в P-5f).

## 8. Прогон контрольного набора для владельца

```bat
.venv\Scripts\python.exe manage.py generate_mail_control_set --company-id <id>
.venv\Scripts\python.exe manage.py run_mail_control_set --company-id <id>
```

`--fake` для оценки не передавать. В `LLMCallLog.prompt_version` должен быть
`mail_classify_v4`; температура — 0 (настройка по умолчанию). Оценка v4 —
только по новому прогону.
