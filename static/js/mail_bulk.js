/* M-4-UI-3: массовые действия реестра и очереди почты.
   Выделение действует только на текущую страницу: после HTMX-свопа
   таблицы (фильтры/страница) панель скрывается и счётчик обнуляется.
   Скрипт — static/js/mail_bulk.js; здесь только вид панели. */
(function () {
    'use strict';

    function rowChecks() {
        return Array.prototype.slice.call(
            document.querySelectorAll('input[data-role="mail-row-check"]')
        );
    }

    function sync() {
        var boxes = rowChecks();
        var checked = boxes.filter(function (box) {
            return box.checked;
        });
        var count = checked.length;
        var panel = document.querySelector('[data-role="mail-bulk-panel"]');
        if (panel) {
            panel.hidden = count === 0;
        }
        var counter = document.querySelector('[data-role="mail-bulk-count"]');
        if (counter) {
            counter.textContent = String(count);
        }
        var master = document.querySelector('[data-role="mail-select-all"]');
        if (master) {
            master.checked = count > 0 && count === boxes.length;
            master.indeterminate = count > 0 && count < boxes.length;
        }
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

    document.addEventListener('htmx:afterSwap', function (event) {
        if (event.target && event.target.id === 'mail-list') {
            sync();
        }
    });

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', sync);
    } else {
        sync();
    }
})();
