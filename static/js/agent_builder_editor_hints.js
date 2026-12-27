/*
 * Подсказки редактора графа ИИ-агента (host-side, без изменения React-острова).
 *
 * Что делает:
 *  - проставляет title кнопкам и палитре узлов по их видимому тексту/подписи;
 *  - полю «Входные данные запуска (JSON)» — placeholder/title с примером;
 *  - для графа должности ([data-role="position-run-hint"]) отключает общие
 *    кнопки запуска в панели «Выполнение запуска» и поясняет, откуда запускать;
 *  - дописывает человеческое пояснение к известным кодам ошибок
 *    (project_required и др.) в сообщениях и трассе запуска.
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
    cost_unknown:
      'Не удалось оценить стоимость запуска — проверьте лимиты и политику должности.',
    tool_not_allowed:
      'Инструмент не разрешён политикой должности — используйте только инструменты из её allowlist.'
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
    'llm': 'LLM — шаг, на котором модель отвечает на запрос по промпту из инспектора.',
    'tool': 'Инструмент — вызов разрешённого инструмента (поиск, HTTP-запрос, расчёт и др.).',
    'router': 'Маршрутизатор — выбирает ветку выполнения по условию.',
    'memory': 'Память — сохраняет и читает данные между шагами.',
    'guardrail': 'Ограждение — проверка ограничений; может остановить выполнение.',
    'human-in-the-loop': 'Подтверждение человеком — граф останавливается и ждёт решения человека.',
    'end': 'Завершение — конец графа: результат возвращается пользователю.'
  };

  var RUN_INPUT_PLACEHOLDER = 'JSON-объект, например {"input":"текст поручения"}';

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
    ['cost_unknown', /cost_unknown/i],
    ['tool_not_allowed', /tool_not_allowed/i]
  ];

  function applyErrorHints() {
    var nodes = root.querySelectorAll(
      '[data-testid="run-error"], [data-testid^="trace-event-"], [role="alert"]'
    );
    for (var i = 0; i < nodes.length; i++) {
      var node = nodes[i];
      var text = node.textContent || '';
      for (var j = 0; j < ERROR_PATTERNS.length; j++) {
        var code = ERROR_PATTERNS[j][0];
        if (!ERROR_PATTERNS[j][1].test(text)) {
          continue;
        }
        if (node.querySelector('[data-hint-code="' + code + '"]')) {
          continue;
        }
        var hint = document.createElement('span');
        hint.className = 'd-block small text-secondary';
        hint.setAttribute('data-role', 'error-explanation');
        hint.setAttribute('data-hint-code', code);
        hint.textContent = 'Что это значит: ' + ERROR_HINTS[code];
        node.appendChild(hint);
      }
    }
  }

  function applyAll() {
    applyPositionGuard();
    applyButtonTitles();
    applyPaletteTitles();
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
