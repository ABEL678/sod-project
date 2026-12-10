# Приёмочный аудит пакета Ф0.1 «Каркас цикла» (веха Ф0, контур циклов СОД)

**Объект:** репозиторий `C:\Users\abelo\sod-project`, ветка `f01-cycle-frame`, диапазон **`afff093..27cd1b2`**.
**Коммиты:** `7a8d37c` feat(cycles) каркас цикла; `27cd1b2` docs(spec) канон 10 ролей.
**Источник истины:** `docs/MASTER_SPEC_4.0.md` §2.1 (девять разделов стандарта §0.4), §0.4, `docs/ТЗ_4.0.md` (R1, R22), `docs/ARCHITECTURE.md` 1.21/1.21.1, `AGENTS.md`, бриф `Stream-cad/docs/СОД_Stream-CAD_план_волн_и_промпты_Harness.md` §8.1.
**Режим аудита:** только чтение репозитория; git-команд записи и правок файлов не выполнялось. Каталог `.dsh-wt-p5` исключён из рассмотрения.
**Метод:** чтение диффа и целевых файлов + сверка с текстом спеки построчно; независимо проверен `makemigrations --check`. Тесты не перезапускались (база — подтверждённый владельцем прогон `manage.py test waves storage --parallel 4`: 1195 тестов, OK, 1426 с).
**Дата аудита:** 10.12.2026 (независимый аудитор, код не менялся). **Файл в репозитории оформлен:** 10.12.2026 — дата сессии, в которую отчёт перенесён в `docs/audit/` (по требованию `AGENTS.md` п.7 и `HARNESS_RULES.md` п.6). Источник: `C:\Users\abelo\Stream Harness\_analysis\audit_sod_f01.md` — перенесено без изменения фактов: числа, ссылки и формулировки находок сохранены; добавлен §6 «Правки по вердикту».

---

## 1. Вердикт

**CHANGES REQUIRED** — один MAJOR (инвариант «удаление только из `planned`» обходится штатным действием админки Django, при этом `docs/ARCHITECTURE.md` утверждает обратное), остальное — MINOR/INFO. BLOCKER по критериям §2.1 п.8 **не обнаружено**: цикл с пустой целью не стартует (`waves/domain/services.py:326`), смена статуса в UI/админке закрыта (`waves/domain/models.py:98-107`, `waves/admin.py:22`), заказчик вкладку и карточки не видит (`waves/adapters/views.py:187-188`, `waves/templates/waves/_cycles_tab.html:7`, тесты `waves/tests/test_wave_views.py:123-130`, `:319-325`). После правки M1 пакет по объёму §2.1 соответствует спеке и готов к APPROVE.

---

## 2. Находки

| файл:строка | проблема | уровень | как исправить |
|---|---|---|---|
| `waves/domain/models.py:110-117`, `waves/admin.py:14-28` | **Инвариант «физическое удаление только из `planned`» обходится.** Guard живёт в `Wave.delete()` (`models.py:110-117`), но `ModelAdmin` не ограничивает удаление: экшен «Удалить выбранные» вызывает `queryset.delete()`, а `QuerySet.delete()` (по документации Django) **не вызывает** `Model.delete()`. Итог: staff может снести цикл в `in_progress/review/closed` из админки — задания молча открепятся (`SET_NULL`, `storage/domain/models.py:1912-1919`), записи в PROGRESS.md не будет. Дополнительно `docs/ARCHITECTURE.md:694` утверждает, что «модель отклоняет … удаление не из `planned`» — это неверно для `QuerySet.delete()`. | **MAJOR** | (1) В `WaveAdmin` добавить `def has_delete_permission(self, request, obj=None): return obj is None or obj.status == Wave.Status.PLANNED` и `def get_actions(...): actions.pop('delete_selected', None)`; (2) в `docs/ARCHITECTURE.md:694` уточнить: «модель отклоняет удаление не из `planned` при вызове `Model.delete()`; массовое удаление через `QuerySet.delete()` модель не проходит — закрыто правами админки»; (3) регресс-тест: `client.post(reverse('admin:waves_wave_changelist'), {'action': 'delete_selected', '_selected_action': [pk], 'post': 'yes'})` для цикла в `in_progress` → объект на месте. |
| `storage/migrations/0054_designtask_wave_sectionassignment.py:8-9` | Докстринг новой миграции утверждает: «в спеке 4.0 **ошибочно** указано „итог: 10“». После `27cd1b2` спека говорит обратное — 10 это канон, а лишний в коде `pdo` подлежит удалению (`docs/MASTER_SPEC_4.0.md:105`), так же и `docs/ARCHITECTURE.md:265`. Файл новый, менять текст безопасно (миграция текст-онли). | MINOR | Переписать абзац: «в коде остаётся 11 значений, т.к. `pdo` подлежит удалению (решение владельца, MASTER_SPEC 4.0 §2.1)». |
| `docs/MASTER_SPEC_4.0.md:121` | Внутреннее противоречие спеки: строка таблицы «Приложение» всё ещё говорит «миграция 0001 — запланирована в Ф0.1, **в коде отсутствует** (проверено … на 06.12.2026)», тогда как строка статуса той же §2.1 (`:103`) сообщает, что пакет реализован и миграция `waves.0001_initial` существует. | MINOR | Заменить на «миграция `waves.0001_initial` — реализована в Ф0.1» (правка документа, не кода; дефект — рассинхрон спеки сама с собой). |
| `waves/domain/services.py:242-243`, `:245-250` | Докстринг обещает пересечение **полуинтервалов**, а запрос `start_date__lte=end_date, end_date__gte=start_date` — замкнутые интервалы: два смежных цикла (14.12 → 15.12) не пересекаются, но (14.12 → 14.12) уже даёт предупреждение. Формулировка вводит в заблуждение при разборе. | MINOR | Либо исправить текст («интервалы включительно»), либо перейти на `start_date__lt=end_date, end_date__gt=start_date` — выбрать одно и зафиксировать в тесте `test_overlap_notice_does_not_block` (`waves/tests/test_wave_services.py:208-221`). |
| `waves/domain/services.py:282-297` | Нумерация `Max('number')+1` без блокировки строки: два одновременных `create_wave` в одном проекте получат одинаковый номер → `IntegrityError` из `uniq_wave_number_per_project` (`waves/domain/models.py:66-71`) → 500 вместо сообщения. Окно узкое (один ГИП на проект), но защита есть только на уровне БД. | MINOR | `select_for_update()` по строкам проекта (`Project.objects.select_for_update().get(pk=project.pk)`) внутри `transaction.atomic()`, либо retry на `IntegrityError`; тест на повторный номер не нужен — достаточно комментария и блокировки. |
| `waves/admin.py:31-48` | Журнал `WaveStatusLog` заявлен как append-only («записи только добавляются», `waves/domain/models.py:122-126`, `docs/ARCHITECTURE.md:706`), но `has_delete_permission` не ограничен → записи журнала удаляемы в админке (в т.ч. массово). | MINOR | Добавить `def has_delete_permission(self, request, obj=None): return False` в `WaveStatusLogAdmin`. |
| `storage/admin.py:131-147` (класс `DesignTaskAdmin` — правка не внесена) | Новое поле `DesignTask.wave` не исключено из админ-формы задания: staff может привязать задание к циклу другого проекта или к циклу в `review/closed`, обойдя инварианты `assign_task` (`waves/domain/services.py:446-452`). | MINOR | В `DesignTaskAdmin` добавить `readonly_fields = ('wave',)` (или `exclude = ('wave',)`) — привязка только через карточку задания/сервис. |
| `waves/domain/services.py:490-537` vs `:133-146`, `storage/domain/services/permissions.py:75-76` | `assign_section_leader` не проверяет, что у `target` роль профиля `group_leader`. Итог — несогласованное состояние: `is_section_leader(target, …)` → `True` (`services.py:146`), а `check_write_permission` → `False` (`permissions.py:75-76`, ветка `developer/contractor` — по `allowed_sections`). Ф0.2 будет строиться на `is_section_leader` как на «хелпере прав» (`services.py:133-139`), и расхождение станет источником ложных прав. Тесты этого не видят: в `SectionLeaderTests` цели всегда создаются с ролью `group_leader` (`waves/tests/test_wave_services.py:409-415`). | MINOR | В `assign_section_leader` либо требовать `role == 'group_leader'` (`ValueError('Руководитель группы должен иметь роль «Руководитель группы»')`), либо документировать, что назначение без роли прав не даёт, и синхронизировать `is_section_leader` с `check_write_permission`; добавить негативный тест. |
| `storage/domain/services/permissions.py:223-245` | Ветка `group_leader` добавлена в `get_readable_documents` (`:273-276`), но перечень правил в докстринге (`:232-240`) не дополнен; там же сказано «Расхождение с `check_read_permission` покрывает тест сервиса … при изменении правил проверять обе функции синхронно» — теста на `group_leader` для `get_readable_documents` нет (покрыт только `check_read_permission`, `waves/tests/test_wave_services.py:533-535`). | MINOR | Дописать пункт про `group_leader` в докстринг и добавить тест: `get_readable_documents(leader)` отдаёт документ проекта-участия и не отдаёт документ чужого проекта. |
| `waves/domain/services.py:74-93` | Докстринг `can_view_cycles`: «**Участники проекта** видят циклы», код же пускает любого сотрудника компании (`get_accessible_projects` — компания, `:87`), т.е. видимость циклов шире, чем чтение документов у той же роли (`permissions.py:195-198` требует `ProjectMembership`). Не дефект прав по спеке (§5 запрещает только заказчику), но документация расходится с поведением. | MINOR | Привести докстринг к факту («все, кто видит проект, кроме заказчика») либо сузить проверку до `ProjectMembership` — решение владельцу; тест `test_gip_and_developer_see_cycles` (`:140-142`) дополнить кейсом «не-участник компании». |
| `waves/adapters/views.py:288-290` | Асимметрия кодов ответа: `GET` карточки/формы для неуполномоченного даёт 403 (`:104-109`, `:187-188`), а `POST` перехода статуса ловит `PermissionDenied` и отдаёт `302` + flash — проверка «403 на прямые URL» (п.3 задания, §5 спеки) для POST формально не выполняется. Тест `test_action_forbidden_for_developer` (`waves/tests/test_wave_views.py:276-285`) это фиксирует как ожидаемое, т.е. осознанное решение исполнителя, но оно нигде не описано. | MINOR | Либо возвращать 403 на POST без прав (проверять `can_manage_cycles` до `try`), либо явно записать в PROGRESS/спеке, что POST отвечает 302+flash. |
| `waves/domain/services.py:356-382`, `waves/adapters/views.py:264-276` | §2.1 п.3: «незакрытые задания фиксируются **фактом в комментарии**» при `review → closed`. Фактически комментарий журнала — только текст пользователя из textarea; число незакрытых заданий попадает лишь в транзиентный flash (`views.py:266-272`) и в журнал не сохраняется. | MINOR | В `close_cycle` дописывать к комментарию строку вида `Незакрытых заданий на момент закрытия: N (№…)` перед `_log_status_change`, либо возвращать готовый `comment` во вьюху и подставлять его в форму. Тест: после `close_cycle` с 2 открытыми заданиями `log.comment` содержит их число. |
| `waves/adapters/views.py:146-147` | `str(ValidationError)` в списке ошибок формы даёт repr списка (`"['Статус цикла меняется…']"`), а не текст. Достижимо, если guard модели когда-нибудь сработает на этом пути. | MINOR | Ловить отдельно: `except ValidationError as exc: errors.extend(exc.messages)`. |
| `waves/templates/waves/_cycles_tab.html:11`, `:42-44` | §5 спеки: список показывает «счётчики заданий **и комплектов**». Счётчика комплектов нет (комплекты — Ф0.2, антиобъём §9), т.е. отклонение обосновано, но нигде не зафиксировано как осознанное. | MINOR | Строка в PROGRESS.md «счётчик комплектов отложен до Ф0.2» либо сноска в спеке §2.1 п.5. |
| `waves/tests/test_wave_services.py:573-585`, `:588-590` | Имя `test_derived_status_matches_workflow` не соответствует содержанию (проверяется, что `CANCELLED` не попадает в незакрытые); хелпер `_advance_to_review` — обёртка в одну строку, только шум. | MINOR | Переименовать в `test_cancelled_tasks_not_counted_as_open`, развернуть хелпер. |
| `waves/tests/*` | Пробелы в негативах: нет теста «`group_leader` не создаёт цикл и не двигает статус» (`can_manage_cycles`, `waves/domain/services.py:95-113`); нет теста на `manager`/`contractor`/`viewer` в `can_view_cycles`; нет регресс-теста на M1 (см. выше). | MINOR | Добавить 3–4 короткие кейс-теста в `RoleGateTests` и один в `AdminRoleTests`. |
| `docs/PROGRESS.md` (запись 10.12.2026, п.7 и п.9) | Запись говорит: «`--parallel 4` в песочнице падает до запуска — `WinError 5`, прогон последовательный» и «полный `storage` … результат до сдачи отчёта не получен». Владелец подтвердил прогон `waves storage --parallel 4` → 1195 OK. Журнал устарел по двум пунктам. | INFO | Дописать факт прогона владельца (дата, 1195 OK) — запись останется достоверной хронологически. |
| `waves/domain/models.py:98-103` | Guard делает лишний `SELECT` на каждый `save()` цикла. Приемлемо (мало объектов), но при массовых операциях станет заметно. | INFO | Оставить; при необходимости — `_status_cache` на инстансе. |

**Итог по уровням:** BLOCKER — 0; MAJOR — 1; MINOR — 12; INFO — 2.

---

## 3. Соответствие §2.1 спеки — чек-лист

### п.1 Цель
- [x] Цикл с обязательной целью и датами, задание привязывается к циклу, вкладка «Циклы», роль «Руководитель группы» в модели и матрице: `waves/domain/models.py:38-60`, `storage/domain/models.py:1912-1920`, `storage/adapters/templates/storage/project_detail.html:250-259`, `storage/domain/models.py:1473`.

### п.2 Сценарии по ролям
- [x] ГИП: создание → «Запустить» → привязка задания в карточке → блок «Комплект работ»: `waves/adapters/views.py:114-171`, `:255-292`, `storage/adapters/templates/storage/task_detail.html:120-167`, `waves/templates/waves/wave_detail.html:54-106`.
- [x] Руководитель группы: назначение через админку Django, модель + матрица без «кнопок»: `storage/admin.py:131-147`, `docs/ARCHITECTURE.md:9`, `:271`.
- [x] Разработчик видит поле «Цикл»: `storage/adapters/views/tasks.py:507-520` (`can_view_cycles`), `task_detail.html:122-137`.
- [x] Администратор назначает роль в профиле и назначение на раздел: `storage/domain/models.py:1473`, `storage/admin.py:131-147`.
- [x] Заказчик вкладку не видит: `storage/adapters/views/project_context.py:88-95`, `project_detail.html:250`, тест `waves/tests/test_wave_views.py:123-130`.

### п.3 Спецификация данных
- [x] `Wave`: `project` CASCADE + `related_name='waves'`; `number` PositiveInteger + `UniqueConstraint(project, number)`; `goal` CharField(500) обязательное; `start_date`/`end_date`; статусы `planned/in_progress/review/closed` (default `planned`, db_index); `created_by` PROTECT; timestamps — `waves/domain/models.py:32-71`.
- [x] Индексы `(project, status)`, `(project, start_date)` — `models.py:72-83`; в миграции `waves/migrations/0001_initial.py:60-67`.
- [x] `WaveStatusLog` по образцу `DesignTaskStatusLog` (CASCADE, `old/new_status`, `changed_by` PROTECT, `comment` blank, `created_at`) — `models.py:120-151`.
- [x] `DesignTask.wave` = FK `waves.Wave`, SET_NULL, null/blank, db_index, миграция storage — `storage/domain/models.py:1912-1920`, `storage/migrations/0054_…py:46-50`.
- [x] `UserProfile.role` + `group_leader` (AlterField label-only) — `storage/domain/models.py:1473`, `0054…py:51-55`.
- [x] `SectionAssignment` (project CASCADE / section PROTECT / user PROTECT / `is_gap` / `created_by` / UniqueConstraint(project, section)) — `storage/domain/models.py:1531-1595`, `0054…py:30-45`, `:56-59`.
- [x] Матрица прав: `group_leader` только в назначенных (проект × раздел) — `storage/domain/services/permissions.py:75-76`, `:145-149`, `:195-198`, `:273-276`.
- [ ] **Расхождение (MINOR):** §2.1 п.3 утверждает, что миграции 0001 «в коде отсутствует» (`MASTER_SPEC_4.0.md:121`) — см. находку в §2 отчёта.
- [x] Статусная машина и «все переходы — только сервисами»: 3 перехода + удаление только из `planned` (`waves/domain/models.py:98-117`); обход через `QuerySet.delete()` — MAJOR M1.

### п.4 Сервисная логика
- [x] Сигнатуры и тексты ошибок совпадают со спекой: `create_wave` (`services.py:263-306`, сообщение «Цель цикла обязательна: одно предложение о том, что предъявляем» `:208-210`), `start_cycle` (`:314-335`, повторная проверка цели `:326`), `move_cycle_to_review` (`:338-353`), `close_cycle` (`:356-382`), `remove_planned_cycle` (`:385-415`), `assign_task` (`:423-459`), `assign_section_leader` (`:490-537`, «Подпись ГАП допустима только для раздела АР» `:487`), `remove_section_leader` (`:540-564`), `is_section_leader` (`:133-146`).
- [x] Каждый переход пишет `WaveStatusLog` — `services.py:330-333`, `:348-351`, `:372-377` (журнал в одной транзакции с переходом).
- [x] Права на каждом действии: `_ensure_can_manage` в начале каждого сервиса (`:278`, `:320`, `:340`, `:363`, `:393`, `:508`, `:547`).
- [x] Запреты реально срабатывают: пустая цель (`waves/tests/test_wave_services.py:159-168`), даты (`:170-179`), `is_gap` не-АР (`:450-471`), цикл чужого проекта (`:348-364`), привязка в `review/closed` (`:366-376`), смена статуса вне сервиса (`:297-303`), удаление не из `planned` (`:305-314`).
- [ ] **Замечания:** `assign_section_leader` не сверяет роль цели (MINOR), нумерация без блокировки (MINOR), факт незакрытых заданий не пишется в журнал (MINOR) — см. §2.
- [~] **Вопрос:** §2.1 п.4 даёт права `create_wave` как «gip (**участник проекта**) / admin», код требует «ГИП **этого проекта**» (`Project.gip` или `ProjectMembership.role_in_project='gip'`, `services.py:106-113`). Это ужесточение относительно буквы спеки; в сценарии §2 (действует ГИП проекта) не проявляется. Дефект кода или неточность спеки — решение владельцу; если код верен, поправить формулировку п.4.

### п.5 UI
- [x] `?tab=cycles`: гейт вкладки и откат на «Документы» — `storage/adapters/views/project_context.py:88-103`, `:420-424`.
- [x] Список: статус-чип, даты, цель, счётчик заданий — `waves/templates/waves/_cycles_tab.html:28-49`.
- [x] Счётчики без N+1: `Count('design_tasks')` + `select_related('created_by')` (`services.py:161-166`), тест на равенство числа запросов `waves/tests/test_wave_views.py:153-171`.
- [x] Пустое состояние с призывом — `_cycles_tab.html:50-63`, тест `test_wave_views.py:114-121`.
- [x] Форма цикла: textarea, `maxlength="500"`, счётчик `x/500`, подсказка «Цель — одно предложение…», даты-календарь — `waves/templates/waves/_wave_form.html:29-41`, `:46-64`.
- [x] Карточка цикла: цель, даты, статус, «Комплект работ» со статусами, заглушки «Комплекты» (Ф0.2) и «Протоколы» (Ф0.3), кнопки по матрице статусов, история переходов — `waves/templates/waves/wave_detail.html:45-124`, `:128-176`, `:178-210`; матрица кнопок `waves/adapters/views.py:46-51`.
- [x] Поле «Цикл» в карточке задания (значение / «без цикла» / выбор) — `storage/adapters/templates/storage/task_detail.html:120-167`.
- [x] Скрыто от заказчика целиком (вкладка, карточка, поле задания, прямые URL → 403) — `project_detail.html:250`, `wave_detail` 403 (`waves/adapters/views.py:187-188`), тесты `test_wave_views.py:123-130`, `:319-325`, `:354-360`.
- [ ] Счётчик комплектов отсутствует (отложен) — MINOR.

### п.6 Тесты
- [x] 61 тестовый метод, сверено подсчётом: `waves/tests/test_wave_services.py` — 38, `waves/tests/test_wave_views.py` — 23 (итого 61; совпадает с PROGRESS и с прогоном владельца).
- [x] Юнит по §2.1 п.6: `create_wave` (пустая цель/даты/нумерация после удаления/пересечение), переходы + журнал, `assign_task` (права, границы проекта, статусы), `assign_section_leader` (`is_gap` только АР, уникальность/замена), `is_section_leader` true/false — `test_wave_services.py:148-546`.
- [x] Интеграционные: вкладка 200/403, создание через форму (302/204 HX-Redirect/400), поле «Цикл», негатив «заказчик не создаёт» — `test_wave_views.py:112-388`.
- [x] Роль: миграция применяет выбор (`test_wave_services.py:132-135`), негатив «руководитель без назначения прав не получает» (`:503-509`), «чужие разделы закрыты» (`:511-531`).
- [x] Отсутствие N+1 — `test_wave_views.py:153-171`.
- [x] Декоративных (проходящих при сломанном коде) тестов не найдено: негативы проверяют изменение состояния в БД, а не только код ответа (`:276-285`, `:378-387`); `test_status_values_are_four` и `test_group_leader_choice_exists_in_role_choices` — дешёвые, но осмысленные стражи контракта.
- [ ] Не хватает: негативы `group_leader` на `can_manage_cycles`, регресс на массовое удаление из админки, тест `get_readable_documents` для `group_leader` — MINOR.

### п.7 Критерии готовности
- [x] `makemigrations --check --dry-run` — **«No changes detected»** (проверено аудитором независимо, модели и миграции согласованы).
- [x] Миграции только новые; `Document` и `Issue` не тронуты: в `storage/domain/models.py` изменения только `UserProfile` choice (`:1473`), новый `SectionAssignment` (`:1531`), `DesignTask.wave` (`:1912`); `storage/migrations/0054…py:29-59` содержит лишь CreateModel/AddField/AlterField/AddConstraint; каталог `issues/` в диффе отсутствует; `Document` — без изменений.
- [~] `waves` + `storage` зелёные — по подтверждению владельца (1195 OK).
- [x] ARCHITECTURE.md (`1.21`, `1.21.1`, модели Wave/WaveStatusLog/SectionAssignment, `DesignTask.wave`) и PROGRESS.md обновлены в том же патче.
- [~] Живая проверка на клоне — по записи PROGRESS п.8 (аудитором не повторялась).

### п.8 Критерии приёмочного аудита
- BLOCKER: **не найдено** (цикл с пустой целью не стартует; переходы вне сервисов закрыты в UI/админке; заказчик циклов не видит).
- MAJOR: **1** — удаление не из `planned` обходится массовым действием админки (M1).
- MINOR: **12** — см. §2.
- INFO: **2** — см. §2.

### п.9 Антиобъём
- [x] Комплекты/контроль готовности/протокол/панель не реализованы — вместо них заглушки (`waves/templates/waves/wave_detail.html:108-124`) и явные пометки Ф0.2/Ф0.3.
- [x] UI назначений руководителей отсутствует (только админка) — `storage/admin.py:131-147`.
- [x] Полного фильтра «по циклам» нет.
- [x] Новых зависимостей нет (дифф `requirements`/`pyproject` отсутствует); Celery/Redis/pgvector не вводились.

### Нерушимое ограничение вехи
- [x] `Document` и `Issue` не изменены (см. п.7 выше). Внешние контракты: `external_api` не тронут, сериализаторы используют явные поля (`external_api/serializers.py:7-20`) — новое FK аддитивно.

---

## 4. Что не проверено

1. **Тесты не перезапускались** (запрет на полные/серийные прогоны + режим «только чтение»); база — подтверждённый владельцем прогон 1195 OK. Соответствие заявленного числа тестов проверено статически (61 метод).
2. **`manage.py check` и применение миграций на чистом клоне** — не выполнялись (нужны запись в БД/создание базы). Независимо проверен только `makemigrations --check --dry-run`.
3. **Живая проверка на клоне** (DEMO-2026, `demo_gip/demo12345`, цикл → статусы) — не повторялась; принята по записи `docs/PROGRESS.md` п.8.
4. **Поведение массового удаления из админки** (M1) доказано по семантике Django (`ModelAdmin.delete_queryset → QuerySet.delete()` не вызывает `Model.delete()`), но не воспроизведено запуском теста из-за режима «только чтение» — рекомендую закрыть регресс-тестом при правке.
5. **Полнота матрицы прав за пределами диффа:** проверено, что новый `group_leader` не получает прав по «дефолтным» веткам (`workflow.py:209-213` — allow-list `TRANSITION_ROLES`; `issues.py:81-87` — allow-list; `mail/domain/services.py:94` — `MAIL_PDO_ROLES`), т.е. fail-closed. Сплошной регресс ролевой модели 10×7 — задача Ф0.4 (R22-часть 4), в объём Ф0.1 не входит.
6. **Шаблоны вне фокуса патча** (`storage/base.html`, `_topbar.html`) на регресс не проверялись.
7. **Отчёт для репозитория** (`docs/audit/<ГГГГ-ММ-ДД>-ф01.md`, AGENTS.md п.7 свода) не создан: репозиторий в режиме «только чтение». Файл должен добавить координатор тем же коммитом, что и правки по вердикту.

---

## 5. Что сделано хорошо

- Разделение «тонкие вьюхи / доменные сервисы» выдержано: в `waves/adapters/views.py` нет ни одной записи в БД, все инварианты в `waves/domain/services.py` (проверено по всему файлу).
- Двойная защита инварианта «цикл без цели не стартует»: и `create_wave`, и `start_cycle` (`services.py:279`, `:326`) + тест на повреждённую запись (`test_wave_services.py:244-252`).
- `is_gap` защищён тремя слоями: сервис (`services.py:485-487`), `clean()` для модельных форм и `save()` для shell/ORM (`storage/domain/models.py:1597-1607`).
- Тест N+1 сделан честно — сравнением числа запросов на 1 и 3 циклах, а не абсолютной константой (`test_wave_views.py:153-171`).
- Кэш назначений на раздел с явной инвалидацией в том же запросе (`permissions.py:17-38`, `services.py:473-482`).
- Документация синхронна коду, включая честную фиксацию расхождения «10 в спеке / 11 в коде» и причины (`MASTER_SPEC_4.0.md:105`, `ARCHITECTURE.md:265`).
- Новый код без `print`/`TODO`, ни один файл не превышает 800 строк (максимум — `waves/domain/services.py`, 564).

---

## 6. Правки по вердикту (координатор, 10.12.2026)

Закрыто в ветке `f01-cycle-frame` отдельным коммитом правок по вердикту; код, тесты и документы — в том же изменении.

| Находка | Что сделано | Файл | Тест |
|---|---|---|---|
| MAJOR M1 (обход инварианта удаления) | Запрет удаления на трёх путях: `Wave.delete()` (прямой вызов), `WaveQuerySet.delete()` (массовое действие админки `delete_selected`, `.filter().delete()`), сигнал `pre_delete` (каскад от `Project.delete()`). В `WaveAdmin` удаление выключено целиком (`has_delete_permission → False`) и `delete_selected` убран из `get_actions`. **Уточнение (см. §7):** слои `Wave.delete()` и `WaveQuerySet.delete()` позже удалены как непроверяемые дубли сигнала; финальный сторож — сигнал `pre_delete` с проверкой статуса по БД. | `waves/domain/models.py:20-51`, `:137-157`; `waves/admin.py:35-48` | `test_bulk_delete_rejected_for_non_planned`, `test_bulk_delete_allowed_for_planned`, `test_cascade_project_delete_rejected_for_non_planned` (`waves/tests/test_wave_services.py`); `AdminDeleteProtectionTests` (5 тестов, `waves/tests/test_wave_views.py`) |
| Докстринг миграции `storage.0054` | Переписан: 11 значений в коде при каноне спеки 10, `pdo` подлежит удалению (решение владельца, MASTER_SPEC §2.1). Миграция не менялась по существу (только текст). | `storage/migrations/0054_designtask_wave_sectionassignment.py:2-14` | — (документация) |
| «Полуинтервалы» | Код оставлен (пересечение по замкнутым интервалам), докстринг приведён к факту: общий день на границе — пересечение, смежные интервалы — нет. | `waves/domain/services.py:246-255` | `test_overlap_shared_boundary_day_flagged`, `test_overlap_adjacent_days_not_flagged` |
| Нумерация без блокировки | Номер выдаёт `_allocate_wave_number()` под `select_for_update()` строки проекта; конфликт номера → `ValueError('Номер цикла уже занят другим циклом проекта — повторите создание')` вместо `IntegrityError` (вложенный `atomic` = savepoint, транзакция остаётся рабочей). | `waves/domain/services.py:274-291`, `:294-336` | `test_numbering_locks_project_row` (поиск `FOR UPDATE` в SQL), `test_number_conflict_reports_clear_error` |
| Журнал `WaveStatusLog` удаляем | `WaveStatusLogAdmin.has_delete_permission → False` (штучное и массовое удаление). | `waves/admin.py:70-74` | `test_status_log_cannot_be_deleted`, `test_status_log_bulk_delete_leaves_logs` |
| `DesignTaskAdmin` не исключает `wave` | Поле `wave` переведено в `readonly_fields` — видно для диагностики, но привязка только сервисом `assign_task`. | `storage/admin.py:176-197` | проверяется `manage.py check` + существующие тесты админки; поведение чтения не меняется |
| `is_section_leader` без роли | Флаг учитывает **и** роль профиля `group_leader`, **и** назначение на раздел — согласован с `check_write_permission`; докстринг `assign_section_leader` уточняет, что назначение без роли прав не даёт. | `waves/domain/services.py:133-160`, `:526-548` | `test_assignment_without_group_leader_role_grants_nothing` |
| **Не правилось (вопрос владельцу):** противоречие внутри спеки | `docs/MASTER_SPEC_4.0.md:121` («миграция 0001 … в коде отсутствует») против `:103` («реализовано … миграции `waves.0001_initial`»). Спека — источник истины, поэтому код не подгонялся и текст спеки не менялся. | — | — |

**Проверки после правок:** `manage.py test waves storage --keepdb --noinput` — **1208 тестов, OK** (1195 до правок + 13 новых; ни один тест не удалён и не ослаблен); `manage.py check` — 0 issues; `makemigrations --check --dry-run` — «No changes detected». Прямой прогон полного сьюта в песочнице DSH даёт 371 `ERROR`, и все они — `PermissionError` на запись в `media\`, `.cache\` и каталоги `tempfile.mkdtemp()` (ограничение окружения, не код: песочница разрешает запись только в workspace и `%TEMP%`); чистый прогон получен временным settings-модулем и `sitecustomize`-шимом в `%TEMP%`, файлы репозитория не менялись. Подробности — запись `docs/PROGRESS.md` от 10.12.2026 (правки по вердикту Ф0.1).

---

## 7. Правки по повторному аудиту (10.12.2026)

Повторный аудит (`_analysis/audit_sod_f01_round2.md`, коммит `bcb0aa1`) дал вердикт CHANGES REQUIRED: новый MAJOR (каскад от `Project`/`Company` даёт необработанный `ValidationError`), MINOR по непроверяемому слою `WaveQuerySet.delete()`, TOCTOU в `pre_delete`, расхождение документации. Правки внесены в ветке `f01-cycle-frame`; код, тесты и документы — в одном изменении.

| Находка | Что сделано | Файл | Тест |
|---|---|---|---|
| **MAJOR — каскад даёт ValidationError → 500/трейсбек** | **Админка:** `storage.admin.WaveCascadeGuardMixin` (у `ProjectAdmin` и `CompanyAdmin`). (1) `get_deleted_objects` при живом цикле отдаёт непустой `protected` — штатная страница отказа с перечнем циклов и без выполнения POST (штучное и массовое удаление); (2) `delete_model`/`delete_queryset` ловят доменное `ValidationError` в собственном `atomic()` (savepoint) и показывают `messages.ERROR`; (3) `response_delete` не показывает «удалено успешно» после отказа; (4) `perms_needed` очищается от `Wave`/`WaveStatusLog` — иначе админка цикла (удаление выключено политикой) запрещала и законный каскад с плановыми циклами. Уточнение к анализу аудита: штучное удаление проекта с циклом уже давало не 500, а страницу «не удастся удалить / нет прав на удаление: Цикл работ» (её даёт `perms_needed` из `WaveAdmin.has_delete_permission → False`) — пользователь видел ложную причину, законный каскад был заблокирован. **Команда:** `create_demo_project._replan_waves_for_removal` возвращает живые циклы демо-проекта в `planned` с записью в `WaveStatusLog` (прежний статус и автор сохраняются) и только затем удаляет проект — `--reset` снова работает и остаётся идемпотентным. Выбор варианта: демо-данные одноразовые, `--reset` — регламентный способ пересборки dev-базы (`AGENTS.md`), а отказ команде сломал бы регламент. | `storage/admin.py:1-210`; `storage/management/commands/create_demo_project.py:715-764` | `waves/tests/test_wave_views.ProjectCascadeAdminTests` (6 тестов: страница отказа, POST по проекту и по компании без 500, законный каскад с плановым циклом, перехват в `delete_model` и `delete_queryset`); `storage/tests/test_demo_command.py::test_reset_removes_project_with_live_wave`, `::test_replan_waves_logs_status_change_before_removal` |
| **MINOR — `WaveQuerySet.delete()` избыточен и не покрыт тестом** | Слой **удалён** вместе с `Wave.delete()`: единственный сторож — сигнал `pre_delete` (плюс политика админки). Их отключение не ломало ни одного теста, наблюдаемого эффекта не было — непроверяемую защиту не оставляем. Все ORM-пути (экземпляр, `QuerySet.delete()`, `project.waves.delete()`, каскад, прямой `Collector.delete()`) проходят через сигнал. | `waves/domain/models.py:19-22`, `:102-146` | `test_bulk_delete_rejected_for_non_planned`, `test_bulk_delete_mixed_status_deletes_nothing`, `test_cascade_project_delete_rejected_for_non_planned`, `test_stale_status_refreshed_from_db` |
| **MINOR — TOCTOU в `pre_delete`** | Статус перечитывается из БД: `Wave.objects.select_for_update().filter(pk=instance.pk).values_list('status', flat=True).first()`; расхождение с памятью и отсутствующая строка → отказ. Читается внутри транзакции удаления (коллектор Django) — блокировка строки реальна. | `waves/domain/models.py:102-146` | `test_stale_status_refreshed_from_db` (в памяти `planned`, `update()` в БД → `in_progress` → отказ) |
| **MINOR — нет теста смешанного набора и позитивного каскада** | Добавлены тесты: массовое удаление со смешанными статусами ничего не удаляет; каскад проекта, где все циклы `planned`, проходит. | `waves/tests/test_wave_services.py` | `test_bulk_delete_mixed_status_deletes_nothing`, `test_cascade_project_delete_allowed_for_planned` |
| **MINOR — документация шире кода** | `docs/ARCHITECTURE.md` 1.21.3 и раздел `Wave`: финальный набор слоёв (сигнал с проверкой по БД + политика админки), поведение каскада (страница отказа, перехват, `perms_needed`, `--reset`), граница защиты (сырой SQL, `flush`, `TRUNCATE` сигналы не проходят). | `docs/ARCHITECTURE.md:11`, `:698` | — (документация) |

**Проверки после правок:** `manage.py test waves storage --keepdb --noinput` — **1219 тестов, OK** (1208 + 11 новых); `manage.py check` — 0 issues; `makemigrations --check --dry-run` — «No changes detected». `PermissionError` на запись в `media/`/`tempfile.mkdtemp()` в песочнице DSH — пре-существующее ограничение окружения (см. §6 и `docs/PROGRESS.md`), прогон выполнен с временным `sitecustomize`-шимом вне репозитория; файлы репозитория не менялись. Мутационная проверка слоёв — `docs/PROGRESS.md`, запись от 10.12.2026 (правки по повторному аудиту).

---

**Подпись аудитора:** `code-reviewer`
**Дата аудита:** 10.12.2026 · диапазон `afff093..27cd1b2` · ветка `f01-cycle-frame`
