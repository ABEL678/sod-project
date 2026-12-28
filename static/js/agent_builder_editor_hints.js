/*
 * Подсказки редактора графа ИИ-агента (host-side, без изменения React-острова).
 *
 * Что делает:
 *  - проставляет title кнопкам и палитре узлов по их видимому тексту/подписи;
 *  - добавляет подсказки/примеры-плейсхолдеры к полям инспектора (prompt,
 *    tools, max_steps, handoffs, tool_name, rule, message, operation и др.);
 *  - полю «Входные данные запуска (JSON)» — placeholder/title с примером;
 *  - для графа должности ([data-role="position-run-hint"]) отключает общие
 *    кнопки запуска в панели «Выполнение запуска» и поясняет, откуда запускать;
 *  - дописывает человеческое пояснение к известным кодам ошибок валидации и
 *    запуска (missing_guardrail, tool_not_allowed, invalid_handoff,
 *    no_matching_edge, unbounded_cycle и др.) без смены кодов API.
 *
 * Скрипт ничего не перехватывает и не перерисовывает остров: только DOM-атрибуты
 * и поясняющие подписи; отсутствующие элементы пропускаются. Наблюдение за
 * перерисовками React ограничено контейнером #agent-builder-root.
 */
(function () {
  'use strict';

  var root = document.getElementById('agent-builder-root');
  if (!root) {
    return;
  }

  var POSITION_BUTTON_TITLE = 'Граф должности запускается из карточки должности';
  var isPositionGraph = !!document.querySelector('[data-role="position-run-hint"]');

  /* Код ошибки → понятное объяснение (контракт API не меняется). */
  var ERROR_HINTS = {
    project_required:
      'Для запуска агента должности нужен проект — откройте карточку должности и нажмите «Запустить агента должности».',
    no_available_skills:
      'У должности нет активных аттестованных навыков для выбранного проекта и стадии — попросите администратора выдать и аттестовать навыки.',
    position_unknown:
      'Должность не найдена в реестре — проверьте, что граф привязан к заведённой должности.',
    graph_not_bound:
      'К должности не привязан граф — создайте граф из шаблона должности или привяжите существующий в «Графах агентов».',
    cost_unknown:
      'Не удалось оценить стоимость запуска — проверьте лимиты и тарифы; в контуре координатора при заданном лимите и неизвестном тарифе прогон останавливается.',
    tool_not_allowed:
      'Инструмент не разрешён для этой должности или узла. Используйте только имена из allowlist должности; в режиме agent проверьте список tools у LLM-узла.',
    missing_guardrail:
      'Опасный инструмент доступен от старта без проверки. Поставьте перед ним узел guardrail или human-in-the-loop.',
    invalid_handoff:
      'Передача работы не объявлена. В режиме multi-agent добавьте получателя и порт в handoffs у LLM-узла и проверьте, что узел-получатель существует.',
    no_matching_edge:
      'Ни одно условие ветвления не подошло. Добавьте ветку по умолчанию с условием true (ребро default).',
    unbounded_cycle:
      'В графе есть цикл без ограничителя. Задайте max_steps или stop_rule у одного из узлов цикла.',
    human_rejected:
      'Человек отклонил запрос на паузе human-in-the-loop — запуск завершён как failed.',
    human_timeout:
      'Истекло время ожидания решения человека (approval_timeout_ms) — запуск завершён как failed.',
    budget_exceeded:
      'Достигнут лимит запуска (шагов, токенов, времени, стоимости или передач) — увеличьте лимит в графе или сократите задачу.',
    invalid_condition:
      'Условие на ребре router записано неверно — проверьте синтаксис выражения в поле «Условие» у связи.'
  };

  /* Точные подписи кнопок → title. */
  var BUTTON_TITLES = {
    'Отменить': 'Отменить последнее действие на холсте (отмена правки).',
    'Повторить': 'Вернуть только что отменённое действие.',
    'Сохранить': 'Сохранить граф как новую версию — запуск идёт по сохранённой версии.',
    'Шаблоны': 'Готовые схемы графов: чат-бот, RAG, подтверждение человеком, агенты должностей.',
    'Импорт JSON': 'Загрузить граф из JSON-файла (как новую версию).',
    'Экспорт JSON': 'Скачать текущий граф в JSON-файл.',
    'Удалить выделенное': 'Удалить выделенные на холсте узлы и связи.',
    'Запустить': 'Запустить граф по сохранённой версии с указанными входными данными.',
    'Завершённые запуски': 'Показать список завершённых запусков этого графа.',
    'Остановить': 'Остановить текущий запуск.',
    'Сохранить и запустить': 'Сохранить новую версию графа и сразу запустить её.',
    'Сохранить как новую': 'Сохранить ваши правки отдельной новой версией графа.',
    'Повторить опрос': 'Ещё раз запросить события запуска.'
  };

  /* Подписи-префиксы (номер запуска меняется). */
  var PREFIX_TITLES = [
    ['Воспроизвести запуск', 'Пошагово повторить сохранённую трассу запуска без вызова LLM.'],
    ['Запустить сохранённую версию', 'Запустить последнюю сохранённую версию графа.']
  ];

  /* data-testid палитры → пояснение узла. */
  var PALETTE_TITLES = {
    'start': 'Старт — точка входа графа: с неё начинается выполнение.',
    'llm': 'LLM — узел с запросом к нейросети: модель отвечает по промпту; в режимах agent/multi-agent выбирает инструмент, завершение или передачу.',
    'tool': 'Инструмент — вызов разрешённого инструмента (например, поиск по документам проекта или калькулятор).',
    'router': 'Маршрутизатор — выбирает ветку выполнения по условию; без подходящего условия — no_matching_edge.',
    'memory': 'Память — читает, пишет или дописывает данные в память запуска (read/write/append).',
    'guardrail': 'Ограждение — проверка входа, выхода или вызова инструмента; может остановить выполнение.',
    'human-in-the-loop': 'Подтверждение человеком — граф останавливается и ждёт решения: одобрить, отклонить или отредактировать.',
    'end': 'Завершение — конец графа: результат возвращается пользователю.'
  };

  /* data-field инспектора → подсказка в одну строку. */
  var FIELD_HINTS = {
    prompt: 'Что нейросеть должна сделать. Пример: «Ответь на вопрос по проекту и укажи документ и лист».',
    system_prompt: 'Роль и ограничения модели. Пример: «Ты — ассистент по документам проекта; не меняй статусы документов».',
    tools: 'Имена инструментов по одному в строке: search_project_documents, calculator. В режиме agent список обязателен.',
    max_steps: 'Сколько шагов может сделать узел или агент; для цикла и режима agent нужен лимит.',
    max_tokens: 'Лимит токенов узла; у шаблона должности — 20 000.',
    timeout_ms: 'Таймаут узла в миллисекундах; у шаблона должности — 60 000.',
    retries: 'Повторы только для идемпотентных инструментов.',
    handoffs: 'Только для multi-agent: получатель | порт | подпись | условие. Необъявленная передача даст invalid_handoff.',
    tool_name: 'Имя разрешённого инструмента: например, search_project_documents или calculator.',
    input_schema: 'JSON-схема входных данных инструмента. Пример: {"type":"object","properties":{"query":{"type":"string"}}}.',
    dangerous: 'Отметьте, если действие инструмента опасное: понадобится guardrail или human-in-the-loop.',
    requires_approval: 'Нужно подтверждение человека перед вызовом инструмента.',
    idempotent: 'Повторный вызов безопасен — только для таких инструментов работают retries.',
    rule: 'Правило проверки: injection_defense, max_length, forbidden_patterns или регулярное выражение.',
    rules: 'Список правил по одному в строке.',
    stage: 'Когда проверять: input — вход, output — выход, tool — вызов инструмента.',
    action: 'Что делать при срабатывании: block — остановить, mask — замаскировать.',
    message: 'Что увидит человек на паузе. Пример: «Подтвердите отправку ответа клиенту».',
    options: 'Варианты решения по одному в строке: approve, reject, edit.',
    approval_timeout_ms: 'Сколько ждать решения человека, мс; по истечении — human_timeout.',
    key: 'Ключ памяти запуска. Пример: draft_answer.',
    operation: 'read — прочитать, write — записать, append — дописать в список.',
    conditions: 'Условия перехода; для ветки по умолчанию используйте условие true.',
    default_edge: 'id ребра по умолчанию (ветка default).',
    model: 'Поле сохраняется в графе, но применяется единая модель компании из /ai/settings/.'
  };

  /* Примеры-плейсхолдеры для полей инспектора. */
  var FIELD_PLACEHOLDERS = {
    prompt: 'Например: Ответь на вопрос по проекту и укажи документ и лист',
    system_prompt: 'Например: Ты — ассистент по документам проекта…',
    tools: 'search_project_documents\ncalculator',
    handoffs: 'llm_2 | to_writer | передать автору | true',
    tool_name: 'search_project_documents',
    message: 'Например: Подтвердите отправку ответа клиенту',
    key: 'draft_answer',
    conditions: 'true'
  };

  var RUN_INPUT_PLACEHOLDER = 'JSON-объект, например {"query":"Проверь RFI"}';

  function normalize(text) {
    return (text || '').replace(/\s+/g, ' ').trim();
  }

  function setAttr(el, name, value) {
    if (el && el.getAttribute(name) !== value) {
      el.setAttribute(name, value);
    }
  }

  function isRunButton(btn) {
    var id = btn.getAttribute('data-testid') || '';
    if (id === 'run-start' || id === 'run-save-and-start' || id === 'run-start-saved') {
      return true;
    }
    var text = normalize(btn.textContent);
    if (text !== 'Запустить' && text.indexOf('Запустить ') !== 0) {
      return false;
    }
    return !!btn.closest('[data-testid="execution-panel"]');
  }

  function applyPositionGuard() {
    if (!isPositionGraph) {
      return;
    }
    var buttons = root.querySelectorAll(
      '[data-testid="execution-panel"] button, [data-testid="run-start"]'
    );
    for (var i = 0; i < buttons.length; i++) {
      var btn = buttons[i];
      if (!isRunButton(btn)) {
        continue;
      }
      if (!btn.disabled) {
        btn.disabled = true;
      }
      setAttr(btn, 'title', POSITION_BUTTON_TITLE);
      setAttr(btn, 'aria-disabled', 'true');
      setAttr(btn, 'data-hints-position-disabled', 'true');
    }
  }

  function applyButtonTitles() {
    var buttons = root.querySelectorAll('button');
    for (var i = 0; i < buttons.length; i++) {
      var btn = buttons[i];
      if (btn.getAttribute('data-hints-position-disabled') === 'true') {
        continue;
      }
      var text = normalize(btn.textContent);
      if (Object.prototype.hasOwnProperty.call(BUTTON_TITLES, text)) {
        setAttr(btn, 'title', BUTTON_TITLES[text]);
        continue;
      }
      for (var j = 0; j < PREFIX_TITLES.length; j++) {
        if (text.indexOf(PREFIX_TITLES[j][0]) === 0) {
          setAttr(btn, 'title', PREFIX_TITLES[j][1]);
          break;
        }
      }
    }
  }

  function applyPaletteTitles() {
    var items = root.querySelectorAll('[data-testid^="palette-"]');
    for (var i = 0; i < items.length; i++) {
      var item = items[i];
      var id = item.getAttribute('data-testid') || '';
      var key = id.slice('palette-'.length);
      if (Object.prototype.hasOwnProperty.call(PALETTE_TITLES, key)) {
        setAttr(item, 'title', PALETTE_TITLES[key]);
      }
    }
  }

  function applyFieldHints() {
    var fields = root.querySelectorAll('[data-testid="node-inspector"] [data-field]');
    for (var i = 0; i < fields.length; i++) {
      var field = fields[i];
      var name = field.getAttribute('data-field') || '';
      if (!Object.prototype.hasOwnProperty.call(FIELD_HINTS, name)) {
        continue;
      }
      var control = field.querySelector('input, textarea, select');
      if (control && Object.prototype.hasOwnProperty.call(FIELD_PLACEHOLDERS, name)) {
        if (!control.getAttribute('placeholder')) {
          control.setAttribute('placeholder', FIELD_PLACEHOLDERS[name]);
        }
        setAttr(control, 'title', FIELD_HINTS[name]);
      }
      if (field.querySelector('[data-role="field-hint"]')) {
        continue;
      }
      var hint = document.createElement('span');
      hint.className = 'agent-inspector__hint d-block small text-secondary';
      hint.setAttribute('data-role', 'field-hint');
      hint.setAttribute('data-hint-field', name);
      hint.textContent = FIELD_HINTS[name];
      field.appendChild(hint);
    }
  }

  function applyRunInputHint() {
    var inputs = root.querySelectorAll('[data-testid="run-input"]');
    for (var i = 0; i < inputs.length; i++) {
      var input = inputs[i];
      if (input.getAttribute('placeholder') !== RUN_INPUT_PLACEHOLDER) {
        input.setAttribute('placeholder', RUN_INPUT_PLACEHOLDER);
      }
      setAttr(input, 'title', RUN_INPUT_PLACEHOLDER);
    }
  }

  /* Коды ошибок в тексте: сам код либо узнаваемая фраза сообщения API. */
  var ERROR_PATTERNS = [
    ['project_required', /project_required|требует проект/i],
    ['no_available_skills', /no_available_skills/i],
    ['position_unknown', /position_unknown/i],
    ['graph_not_bound', /graph_not_bound/i],
    ['cost_unknown', /cost_unknown/i],
    ['tool_not_allowed', /tool_not_allowed/i],
    ['missing_guardrail', /missing_guardrail/i],
    ['invalid_handoff', /invalid_handoff/i],
    ['no_matching_edge', /no_matching_edge/i],
    ['unbounded_cycle', /unbounded_cycle/i],
    ['human_rejected', /human_rejected/i],
    ['human_timeout', /human_timeout/i],
    ['budget_exceeded', /budget_exceeded/i],
    ['invalid_condition', /invalid_condition/i]
  ];

  function appendHint(node, code) {
    if (!Object.prototype.hasOwnProperty.call(ERROR_HINTS, code)) {
      return;
    }
    if (node.querySelector('[data-hint-code="' + code + '"]')) {
      return;
    }
    var hint = document.createElement('span');
    hint.className = 'd-block small text-secondary';
    hint.setAttribute('data-role', 'error-explanation');
    hint.setAttribute('data-hint-code', code);
    hint.textContent = 'Что это значит: ' + ERROR_HINTS[code];
    node.appendChild(hint);
  }

  function applyErrorHints() {
    var issueItems = root.querySelectorAll('[data-issue-code]');
    for (var i = 0; i < issueItems.length; i++) {
      var item = issueItems[i];
      var issueCode = item.getAttribute('data-issue-code') || '';
      appendHint(item, issueCode);
    }
    var nodes = root.querySelectorAll(
      '[data-testid="run-error"], [data-testid^="trace-event-"], [role="alert"], .agent-builder__error, .agent-inspector__error'
    );
    for (var k = 0; k < nodes.length; k++) {
      var node = nodes[k];
      if (node.getAttribute('data-role') === 'error-explanation') {
        continue;
      }
      var text = node.textContent || '';
      for (var j = 0; j < ERROR_PATTERNS.length; j++) {
        var code = ERROR_PATTERNS[j][0];
        if (!ERROR_PATTERNS[j][1].test(text)) {
          continue;
        }
        appendHint(node, code);
      }
    }
  }

  function applyAll() {
    applyPositionGuard();
    applyButtonTitles();
    applyPaletteTitles();
    applyFieldHints();
    applyRunInputHint();
    applyErrorHints();
  }

  var applying = false;
  var scheduled = false;

  function runApply() {
    scheduled = false;
    if (applying) {
      return;
    }
    applying = true;
    try {
      applyAll();
    } finally {
      observer.takeRecords();
      applying = false;
    }
  }

  function scheduleApply() {
    if (scheduled || applying) {
      return;
    }
    scheduled = true;
    if (typeof window.requestAnimationFrame === 'function') {
      window.requestAnimationFrame(runApply);
    } else {
      window.setTimeout(runApply, 0);
    }
  }

  var observer = new MutationObserver(function () {
    if (!applying) {
      scheduleApply();
    }
  });

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', scheduleApply);
  } else {
    scheduleApply();
  }
  observer.observe(root, {
    childList: true,
    subtree: true,
    characterData: true,
    attributes: true,
    attributeFilter: ['disabled', 'title', 'placeholder']
  });
})();
