/* M-4-UI-3: массовые действия реестра и очереди почты.
   Выделение действует только на текущую страницу: после HTMX-свопа
   таблицы (фильтры/страница) панель скрывается и счётчик обнуляется.
   Скрипт — static/js/mail_bulk.js; здесь только вид панели.

   М-4-UI-3-fix: все элементы ищутся внутри формы с
   data-role="mail-bulk-form" (у реестра и очереди разные id формы, и это
   не важно). Скрипт не хардкодит ни один id формы: смена id или второй
   экран ничего не ломают. Панель в разметке изначально hidden,
   показывает её только этот скрипт. */
(function () {
    'use strict';

    var FORM_SELECTOR = '[data-role="mail-bulk-form"]';

    function root() {
        return document.querySelector(FORM_SELECTOR) || document;
    }

    function rowChecks() {
        return Array.prototype.slice.call(
            root().querySelectorAll('input[data-role="mail-row-check"]')
        );
    }

    function sync() {
        var scope = root();
        var boxes = rowChecks();
        var count = 0;
        boxes.forEach(function (box) {
            if (box.checked) {
                count += 1;
            }
        });
        var panel = scope.querySelector('[data-role="mail-bulk-panel"]');
        if (panel) {
            panel.hidden = count === 0;
        }
        var counter = scope.querySelector('[data-role="mail-bulk-count"]');
        if (counter) {
            counter.textContent = String(count);
        }
        var master = scope.querySelector('[data-role="mail-select-all"]');
        if (master) {
            master.checked = count > 0 && count === boxes.length;
            master.indeterminate = count > 0 && count < boxes.length;
        }
        return count;
    }

    document.addEventListener('change', function (event) {
        var target = event.target;
        if (!target || !target.matches) {
            return;
        }
        if (target.matches('[data-role="mail-select-all"]')) {
            rowChecks().forEach(function (box) {
                box.checked = target.checked;
            });
            sync();
            return;
        }
        if (target.matches('input[data-role="mail-row-check"]')) {
            sync();
        }
    });

    /* HTMX-своп списка реестра (#mail-list): в новой разметке чекбоксы
       не отмечены, поэтому панель и счётчик сбрасываются. */
    document.addEventListener('htmx:afterSwap', function (event) {
        var target = event.target;
        if (!target) {
            return;
        }
        if (target.id === 'mail-list'
            || (target.matches && target.matches('[data-role="mail-list"]'))) {
            sync();
        }
    });

    function init() {
        sync();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

    /* Диагностический признак для проверки в Chrome DevTools:
       mail_bulk.js действительно выполнился на странице. */
    window.__mailBulkReady = true;
})();
