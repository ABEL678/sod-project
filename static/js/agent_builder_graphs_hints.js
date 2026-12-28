/*
 * Подсказки страницы «Графы агентов» (host-side, без React и без API).
 *
 * При выборе шаблона должности (id начинается на «institute:») показывает
 * пояснение, что граф автоматически привяжется к должности и будет иметь вид
 * start → LLM → end без инструментов, guardrail и HITL.
 */
(function () {
  'use strict';

  function init() {
    var select = document.querySelector('[data-role="graph-template-select"]');
    var note = document.querySelector('[data-role="graph-template-position-note"]');
    if (!select || !note) {
      return;
    }
    function update() {
      var value = select.value || '';
      note.hidden = value.indexOf('institute:') !== 0;
    }
    select.addEventListener('change', update);
    update();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
