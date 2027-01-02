/*
 * Живой счётчик задач формы создания пакета «Конвейер» (шаг 2.2).
 *
 * Ванильный fetch (по образцу формы Заданий, без фреймворков): при выборе
 * якоря запрашивает число задач по маршруту preview и блокирует кнопку
 * «Создать пакет», если состав пуст. Без JS форма работает обычным POST.
 */
(function () {
  'use strict';

  function init() {
    var form = document.querySelector('[data-role="conveyor-batch-form"]');
    if (!form) {
      return;
    }
    var typeSelect = form.querySelector('#conveyorAnchorType');
    var counter = form.querySelector('[data-role="conveyor-task-count"]');
    var submit = form.querySelector('[data-role="conveyor-submit"]');
    var previewUrl = form.getAttribute('data-preview-url') || '';
    if (!typeSelect || !counter) {
      return;
    }
    var EMPTY_TEXT = 'Состав пуст — пакет не будет создан.';
    var requestSeq = 0;

    function anchorValue() {
      var type = typeSelect.value || '';
      var select = form.querySelector('select[name="anchor_' + type + '"]');
      return select ? select.value : '';
    }

    function setCounter(text, disableSubmit) {
      counter.textContent = text;
      counter.classList.toggle('text-danger', Boolean(disableSubmit));
      if (submit) {
        submit.disabled = Boolean(disableSubmit);
      }
    }

    function updateGroups() {
      var type = typeSelect.value || '';
      form.querySelectorAll('[data-anchor-group]').forEach(function (group) {
        group.hidden = group.getAttribute('data-anchor-group') !== type;
      });
    }

    function updatePreview() {
      var type = typeSelect.value || '';
      var id = anchorValue();
      if (!previewUrl || !type || !id) {
        setCounter('Выберите якорь — число задач появится здесь.', false);
        return;
      }
      requestSeq += 1;
      var seq = requestSeq;
      var url = previewUrl + '?anchor_type=' + encodeURIComponent(type) +
        '&anchor_id=' + encodeURIComponent(id);
      fetch(url, {
        credentials: 'same-origin',
        headers: { 'Accept': 'application/json' }
      }).then(function (response) {
        if (!response.ok) {
          throw new Error('preview_failed');
        }
        return response.json();
      }).then(function (data) {
        if (seq !== requestSeq) {
          return;
        }
        var count = parseInt(data.count, 10) || 0;
        if (count > 0) {
          setCounter('Задач в пакете: ' + count + '.', false);
        } else {
          setCounter(EMPTY_TEXT, true);
        }
      }).catch(function () {
        if (seq !== requestSeq) {
          return;
        }
        setCounter('Не удалось посчитать задачи — проверьте якорь.', false);
      });
    }

    typeSelect.addEventListener('change', function () {
      updateGroups();
      updatePreview();
    });
    form.querySelectorAll('select[name^="anchor_"]').forEach(function (select) {
      select.addEventListener('change', updatePreview);
    });

    updateGroups();
    updatePreview();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
