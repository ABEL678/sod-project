# ISSUE_LIFECYCLE.md — замечание принадлежит документу, закрывает его человек

**Версия:** 1.1 (13.12.2026 — закрытие обходов аудита 2026-12-15, ветка `feat/remarks-closure-hardening`)
**Статус:** доменное правило, обязательно к соблюдению. Источник — решение владельца.

## 1. Решение владельца (дословно)

> «Замечания сохраняются за документом вплоть до их полного снятия/аннулирования человеком,
> в не зависимости от того, в каком цикле находится документ.»

Вторая часть решения — про внешний канал (закрывает обход M-6 аудита):

> «Внешний канал (интеграционный шлюз) может сам прислать замечанию статус "закрыто"
> или "аннулировано". закрытие через него запрещаем.»

Решение действует с 22.12.2026 и распространяется на все каналы: интерфейс карточки
документа, реестр замечаний, внешний API (Витро-трекер), фоновые задачи.

## 2. Что из этого следует (инвариант)

1. **Владелец замечания — документ.** `Issue.document` обязателен; `Issue.version`
   (`SET_NULL`) и `Issue.presentation` (`SET_NULL` → `PresentationRecord.wave`) —
   необязательные уточнения. Цикл замечания читается через протокол предъявления;
   отдельного поля цикла у замечания нет (вторая правда об отнесении разошлась бы с первой).
2. **Замечание не закрывается само.** Ни смена цикла документа, ни возврат замечаний в
   следующий цикл (журнал `PresentationRemarkReturn`, пакет R8-2), ни переприём
   (принятие протокола следующего цикла) не меняют статус замечания и не заполняют
   `closed_at`/`closed_by`. Эти сервисы вообще не пишут в `Issue`.
3. **Закрытие — только человек.** Снятие — статус `CLOSED` («Закрыто»), аннулирование —
   `CANCELLED` («Аннулировано»). Единственная точка закрытия — `update_issue_status()`
   (`storage/domain/services/issues.py`).
   **Внешний канал статус не ставит:** `POST /api/v1/projects/<code>/issues/sync/`
   (`api_gateway.sync_issues`) закрывающие статусы `CLOSED`/`CANCELLED` **не применяет** —
   элемент отклоняется целиком (замечание не создаётся и не меняется), причина уходит
   в `rejected[]` ответа `200` с кодом `closing_forbidden_by_external_channel`, остальные
   элементы принимаются (`status="partial"`). Правило доменное
   (`external_channel_status_rejection`), а не проверка во вьюхе: вызов `sync_issues`
   без сборщика отказов падает `ValueError` — обойти правило вызовом сервиса нельзя.
4. **Кто и когда — фиксируются.** При закрытии заполняются `closed_at`/`closed_by` и
   создаётся неизменяемая строка журнала `IssueClosureLog` (`issue`, `status`,
   `previous_status`, `closed_by`, **`closed_by_name`** — снимок имени на момент
   закрытия, `closed_at`). Повторное открытие обнуляет текущие `closed_*`, но
   **историю не стирает**: «кто снял» остаётся в журнале. Снимок `closed_by_name`
   нужен потому, что FK `closed_by` — `SET_NULL`: после удаления пользователя
   подпись «кто снял» читается из снимка (как `Document.outcome_override_by_name`, B-1).

5. **`DONE` — не закрытие.** «Выполнено» ставит исполнитель; замечание при этом остаётся
   за документом и ждёт решения человека (снятие или аннулирование).
6. **Видимость не зависит от цикла.** Карточка документа показывает все замечания
   документа — открытые, выполненные, снятые, аннулированные — с подписью цикла
   («Цикл N» / «Вне цикла») и состоянием закрытия («Снято (закрыто) — кто, когда»).

### 2.4 Неизменяемость журнала и её границы (правки по аудиту 2026-12-15, M-1…M-5)

Пункты ниже закрывают обходы, найденные аудитом `docs/audit/2026-12-15-remarks-stay-with-document.md`:
журнал «append-only» держался только на `save()`/`delete()` экземпляра.

1. **Админка статус не меняет** (M-1): `Issue.status` — `readonly_fields` (`issues/admin.py`);
   закрытие/переоткрытие — только из карточки через `update_issue_status()`.
2. **Из админки журнал не удаляется** (M-2): у `IssueClosureLogAdmin` `has_add_permission`/
   `has_change_permission`/`has_delete_permission` = `False`, поэтому штатное действие
   «удалить выбранные» (оно вызывает `QuerySet.delete()`, а не `delete()` экземпляра)
   недоступно.
3. **Набор запросов закрыт** (M-3): `IssueClosureLogQuerySet` отклоняет
   `update`/`delete`/`bulk_create`/`bulk_update` (`ValueError`); образец —
   `waves/domain/presentation_return_models.py`. Триггера БД у журнала нет — строку
   журнала пишет ровно одна доменная функция в транзакции смены статуса.
4. **Удаление замечания со следом закрытия запрещено** (M-4): `delete_issue()` отбивает
   удаление замечания, у которого есть строки журнала (`PermissionDenied`), — вместо
   удаления замечание **аннулируется** (`CANCELLED`), след остаётся. Исключение —
   суперпользователь (уборка данных).
   *Осознанная граница:* уничтожение замечания/документа целиком массовой уборкой
   (`Issue.objects.filter(...).delete()`, очистка корзины) уносит журнал каскадом
   (`IssueClosureLog.issue` — `CASCADE`): следа без объекта не существует, и держать
   `PROTECT` значило бы сломать очистку корзины. Поведение зафиксировано тестом
   (`test_deleting_issue_queryset_still_cascades`).
5. **Автор закрытия не теряется** (M-5): `IssueClosureLog.closed_by_name` — снимок имени
   на момент закрытия (миграция `issues/0014`); `issue_lifecycle_state()` берёт подпись
   из снимка, когда FK `closed_by` стал `NULL` после удаления пользователя.

## 3. Границы

- Правило А/В/С (`storage/domain/outcomes.py`), агрегация статусов, формы 9/10 и
  переопределение итога решением **не менялись**.
- Контракт спайна К0–К5 (`docs/SPINE_CONTRACTS_K1_K5.md`) не правился.
- Массовое автозакрытие замечаний при переприёме **не реализовано и запрещено**
  действующим правилом; если понадобится продуктовый сценарий массового снятия —
  это отдельная форма с явным действием человека, решение за владельцем.

## 4. Где смотреть код и тесты

| Что | Где |
|---|---|
| Модель замечания и журнал закрытия | `issues/models.py` (`Issue`, `IssueClosureLog`, `IssueClosureLogQuerySet`), миграции `issues/0013_issueclosurelog.py`, `issues/0014_issueclosurelog_closed_by_name.py` |
| Инвариант, закрытие, чтение для карточки | `storage/domain/services/issues.py` (`update_issue_status`, `delete_issue`, `external_channel_status_rejection`, `document_remarks`, `issue_lifecycle_state`, `decorate_issue_lifecycle`, `current_cycle_label`) |
| Внешний канал (запрет закрытия) | `storage/domain/services/api_gateway.py::sync_issues`, `external_api/views.py::IssueSyncView`, `external_api/serializers.py::IssueSyncSerializer` |
| Админка (только чтение) | `issues/admin.py` |
| Карточка документа | `storage/adapters/views/documents_detail.py`, `storage/adapters/templates/storage/document_detail.html` |
| Возврат в следующий цикл (не меняет статус) | `waves/domain/presentation_returns.py` |
| Отнесение замечания к протоколу/циклу | `waves/domain/presentations.py::assign_issue_to_presentation` |
| Тесты | `issues/tests/test_issue_lifecycle.py`, `issues/tests/test_issue_closure_hardening.py`, `external_api/tests/test_issue_sync_closure_block.py`, `waves/tests/test_remarks_stay_with_document.py` |

Записка разведки и разбор пробелов — `_analysis/sod_remarks_document.md`; закрытие
обходов аудита — `_analysis/sod_remarks_closure.md`.
