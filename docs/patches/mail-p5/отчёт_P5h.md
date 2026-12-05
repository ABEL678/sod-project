# P-5h — отчёт исполнителя (ретрай классификации при сбоях локальной LLM)

**Дата:** 05.12.2026
**База:** `p2` @ `7ae22fc` (P-5g + docs), основное дерево
**Миграции:** нет (`makemigrations --check` — No changes detected)
**Коммит кода:** `3349574` (3 файла)

---

## 1. Ретрай при ReadTimeout/сбое связи

- В `mail/adapters/classify_llm.py` добавлены:
  - `MAIL_CLASSIFY_RETRY_ATTEMPTS = 2` — ровно одна повторная попытка;
  - `MAIL_CLASSIFY_RETRY_DELAY = 2.5` с — короткая пауза между попытками;
  - `complete_with_retry(provider, messages, ..., on_attempt_error=...)` —
    вызов провайдера с одним повтором;
  - `is_retryable_llm_error()` — `httpx.TimeoutException` /
    `httpx.TransportError`, а также обёрнутый адаптером
    `MailClassifyLLMError` с признаком `retryable`;
  - `MailClassifyLLMError(RuntimeError)` — сбой локальной модели с флагом
    «можно повторить».
- `LocalLLMClassifier` по-прежнему делает один транспортный вызов
  (`retries=1` в фабрике) — повтор выполняет `complete_with_retry`, чтобы
  не было двойного ретрая. При ReadTimeout/сбое связи адаптер помечает
  ошибку как retryable.
- После второй неудачи поднимается `RuntimeError` (для обёрнутого
  `MailClassifyLLMError` — он сам является `RuntimeError`); письмо
  пропускается, подсказка не пишется, В12 не ослабляется.

## 2. Журнал попыток

- Каждая неудачная попытка пишется в `LLMCallLog` **отдельной записью**:
  `status=error`, `error_message` начинается с `attempt 1/2: <Тип>: ...`.
  Домен делает это через `on_attempt_error` перед паузой/повтором.
- Финальная запись (успех или окончательная ошибка) — отдельная, как и
  раньше; в её `error_message` — `attempt 2/2: ...`.
- Таким образом, при «первый ReadTimeout → второй успех» в журнале две
  записи: ошибка попытки 1 и успех попытки 2; при двух ошибках — две
  записи с разными номерами попыток.

## 3. Связь письма с LLMCallLog при ошибке

- `record_mail_classification()` и раньше проставлял `email.llm_run`, но в
  ошибочной ветке `classify_email` теперь это зафиксировано явно:
  `email.llm_run = run; email.save(update_fields=['llm_run', 'updated_at'])`
  после записи ошибки.
- Тест на две неудачи проверяет: `email.llm_run_id` указывает на
  финальную ошибочную запись; подсказки нет; статус письма `new`.

## 4. Тесты

Добавлены 2 теста в `mail/tests/test_classification.py`
(`ClassificationRetryTests`):
1. первый вызов — `httpx.ReadTimeout`, второй — успешный JSON → подсказка
   записана, в журнале 2 записи (attempt 1/2 error + ok), письмо связано
   с успешной записью; проверены константы: 2 попытки, пауза 2–3 с;
2. оба вызова — `ReadTimeout` → `RuntimeError` (outcome `error`),
   подсказки нет, в журнале 2 ошибочные записи, письмо связано с
   финальной ошибкой.

В тестах пауза ретрая заменена на 0 через
`mock.patch('mail.adapters.classify_llm.MAIL_CLASSIFY_RETRY_DELAY', 0)`,
чтобы прогон не ждал реальные 2,5 с.

## 5. Прогоны

| Проверка | Результат |
|---|---|
| `manage.py check` | 0 issues |
| `makemigrations --check --dry-run` | No changes detected |
| `manage.py test mail --noinput --parallel 4` | **262/262 OK** (670,1 с) |
| `test_classification` точечно | 19/19 OK |

Промпты v1–v4, порог 0.6, правило В12 и `fake_classify.py` не менялись.

## 6. Коммит и пуш

- `3349574` — `mail: P-5h — ретрай классификации при ReadTimeout (одна
  повторная попытка), связь письма с LLMCallLog при падении вызова;
  тесты 262/262`.
- Состав: `mail/adapters/classify_llm.py`, `mail/domain/classify.py`,
  `mail/tests/test_classification.py` — 3 файла, +182/−5.
- `git push origin p2` — `7ae22fc..3349574  p2 -> p2`.
- Отчёт — отдельным docs-коммитом (как в P-5f/P-5g).

## 7. Замечание по прогонам

Ретрай снижает вероятность потери письма из-за разового флика провайдера:
при одном ReadTimeout письмо теперь классифицируется со второй попытки.
Если оба вызова упали — письмо остаётся без подсказки, но связано с
ошибочной записью журнала; при следующем прогоне/очереди его можно
классифицировать повторно.
