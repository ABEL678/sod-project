/*
 * Живой счётчик задач и переключатели полей формы создания пакета «Конвейер»
 * (шаги 2.2, 4.1, 6.1/6.3).
 *
 * Ванильный fetch (по образцу формы Заданий, без фреймворков): при выборе
 * якоря запрашивает число задач по маршруту preview (с параметром kind) и
 * блокирует кнопку «Создать пакет», если состав пуст (для «Отчёт по пакету»
 * всегда одна задача). Вид задач переключает видимость полей «Дисциплина»
 * (только ВОР) и «Граф агента» (только запуск графа) и доступность режима
 * «Автопилот» (только для отчёта). Без JS форма работает обычным POST.
 */
(function () {
  'use strict';

  var KIND_HINTS = {
    graph_run: 'Запуск графа агента по документу.',
    vor_generation: 'ВОР из спецификаций состава; полуавтомат.',
    report: 'Сводка диспетчера; доступен автопилот.'
  };
  var AUTO_DISABLED_TEXT = 'Автопилот (позже) — только для отчёта';
  var AUTO_ENABLED_TEXT = 'Автопилот';

  function init() {
    var form = document.querySelector('[data-role="conveyor-batch-form"]');
    if (!form) {
      return;
    }
    var typeSelect = form.querySelector('#conveyorAnchorType');
    var counter = form.querySelector('[data-role="conveyor-task-count"]');
    var submit = form.querySelector('[data-role="conveyor-submit"]');
    var previewUrl = form.getAttribute('data-preview-url') || '';
    var kindSelect = form.querySelector('#conveyorKind');
    var kindHint = form.querySelector('[data-role="conveyor-kind-hint"]');
    var disciplineGroup = form.querySelector('[data-role="conveyor-discipline-group"]');
    var disciplineInput = form.querySelector('#conveyorDiscipline');
    var graphGroup = form.querySelector('[data-role="conveyor-graph-group"]');
    var graphSelect = form.querySelector('#conveyorGraph');
    var modeSelect = form.querySelector('#conveyorMode');
    if (!typeSelect || !counter) {
      return;
    }
    var EMPTY_TEXT = 'Состав пуст — пакет не будет создан.';
    var requestSeq = 0;

    function currentKind() {
      return kindSelect ? (kindSelect.value || 'graph_run') : 'graph_run';
    }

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

    function updateKindFields() {
      var kind = currentKind();
      var isVor = kind === 'vor_generation';
      var isGraph = kind === 'graph_run';
      var isReport = kind === 'report';
      if (disciplineGroup) {
        disciplineGroup.hidden = !isVor;
      }
      if (disciplineInput) {
        disciplineInput.required = isVor;
      }
      if (graphGroup) {
        graphGroup.hidden = !isGraph;
      }
      if (graphSelect) {
        graphSelect.required = isGraph;
      }
      if (modeSelect) {
        var autoOption = modeSelect.querySelector('option[value="auto"]');
        if (autoOption) {
          autoOption.disabled = !isReport;
          autoOption.textContent = isReport ? AUTO_ENABLED_TEXT : AUTO_DISABLED_TEXT;
          if (!isReport && modeSelect.value === 'auto') {
            modeSelect.value = 'manual';
          }
        }
      }
      if (kindHint) {
        kindHint.textContent = KIND_HINTS[kind] || '';
      }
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
      var kind = currentKind();
      var url = previewUrl + '?anchor_type=' + encodeURIComponent(type) +
        '&anchor_id=' + encodeURIComponent(id) +
        '&kind=' + encodeURIComponent(kind);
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
          if (kind === 'report') {
            setCounter('1 задача', false);
          } else {
            setCounter('Задач в пакете: ' + count + '.', false);
          }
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
    if (kindSelect) {
      kindSelect.addEventListener('change', function () {
        updateKindFields();
        updatePreview();
      });
    }

    updateGroups();
    updateKindFields();
    updatePreview();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
