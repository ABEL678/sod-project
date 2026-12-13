(function () {
    'use strict';

    var SIDEBAR_WIDTH_KEY = 'sod:sidebar:width';
    var SIDEBAR_COLLAPSED_KEY = 'sod:sidebar:collapsed';
    var SIDEBAR_MIN_WIDTH = 200;
    var SIDEBAR_MAX_WIDTH = 500;
    var COLUMN_ORDER_PREFIX = 'sod:columns:';
    var shareButtonHandlerBound = false;

    function readStorage(key, fallback) {
        try {
            return window.localStorage.getItem(key) || fallback;
        } catch (error) {
            return fallback;
        }
    }

    function writeStorage(key, value) {
        try {
            window.localStorage.setItem(key, value);
        } catch (error) {
            /* localStorage может быть недоступен */
        }
    }

    function panel() {
        return document.getElementById('documentsPanel');
    }

    function documentsTable() {
        return document.getElementById('documentsTable');
    }

    /* ---------- Sidebar ---------- */

    function initSidebar() {
        var shell = document.getElementById('appShell');
        if (!shell) {
            return;
        }

        if (readStorage(SIDEBAR_COLLAPSED_KEY, '0') === '1') {
            shell.classList.add('sidebar-collapsed');
        }

        var mobileQuery = window.matchMedia('(max-width: 820px)');
        var mobileToggles = Array.prototype.slice.call(
            document.querySelectorAll('[data-role="sidebar-mobile-toggle"]')
        );
        var sidebar = document.getElementById('projectSidebar');
        var backdrop = document.querySelector('[data-role="sidebar-backdrop"]');

        function setMobileSidebar(open) {
            shell.classList.toggle('mobile-sidebar-open', Boolean(open) && mobileQuery.matches);
            mobileToggles.forEach(function (toggle) {
                toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
            });
            if (open && mobileQuery.matches) {
                shell.classList.remove('sidebar-collapsed');
            }
        }

        mobileToggles.forEach(function (toggle) {
            toggle.addEventListener('click', function () {
                setMobileSidebar(!shell.classList.contains('mobile-sidebar-open'));
            });
        });
        if (backdrop) {
            backdrop.addEventListener('click', function () {
                setMobileSidebar(false);
            });
        }
        if (sidebar) {
            sidebar.addEventListener('click', function (event) {
                if (!mobileQuery.matches) {
                    return;
                }
                if (event.target.closest('a, [data-folder-id]')) {
                    setMobileSidebar(false);
                }
            });
        }
        document.addEventListener('keydown', function (event) {
            if (event.key === 'Escape') {
                setMobileSidebar(false);
            }
        });
        var onMobileChange = function () {
            if (!mobileQuery.matches) {
                shell.classList.remove('mobile-sidebar-open');
            }
        };
        if (mobileQuery.addEventListener) {
            mobileQuery.addEventListener('change', onMobileChange);
        } else if (mobileQuery.addListener) {
            mobileQuery.addListener(onMobileChange);
        }

        var collapse = document.getElementById('sidebarCollapse');
        if (collapse) {
            collapse.addEventListener('click', function () {
                if (mobileQuery.matches) {
                    setMobileSidebar(false);
                    return;
                }
                shell.classList.add('sidebar-collapsed');
                writeStorage(SIDEBAR_COLLAPSED_KEY, '1');
            });
        }

        var restore = document.getElementById('sidebarRestore');
        if (restore) {
            restore.addEventListener('click', function () {
                shell.classList.remove('sidebar-collapsed');
                writeStorage(SIDEBAR_COLLAPSED_KEY, '0');
            });
        }

        var resizer = document.getElementById('sidebarResizer');
        if (!resizer) {
            return;
        }

        var storedWidth = parseInt(readStorage(SIDEBAR_WIDTH_KEY, ''), 10);

        function setWidth(width) {
            var next = Math.max(
                SIDEBAR_MIN_WIDTH,
                Math.min(SIDEBAR_MAX_WIDTH, Math.round(width))
            );
            shell.style.setProperty('--app-sidebar-w', next + 'px');
            return next;
        }

        if (!isNaN(storedWidth)) {
            setWidth(storedWidth);
        }

        resizer.addEventListener('mousedown', function (event) {
            event.preventDefault();
            var startX = event.clientX;
            var startWidth = parseInt(
                getComputedStyle(shell).getPropertyValue('--app-sidebar-w'),
                10
            ) || 250;
            resizer.classList.add('is-active');
            document.body.style.cursor = 'col-resize';
            document.body.style.userSelect = 'none';

            function onMove(moveEvent) {
                setWidth(startWidth + (moveEvent.clientX - startX));
            }

            function onUp() {
                resizer.classList.remove('is-active');
                document.body.style.cursor = '';
                document.body.style.userSelect = '';
                document.removeEventListener('mousemove', onMove);
                document.removeEventListener('mouseup', onUp);
                var width = parseInt(
                    getComputedStyle(shell).getPropertyValue('--app-sidebar-w'),
                    10
                );
                if (!isNaN(width)) {
                    writeStorage(SIDEBAR_WIDTH_KEY, String(width));
                }
            }

            document.addEventListener('mousemove', onMove);
            document.addEventListener('mouseup', onUp);
        });
    }

    /* ---------- Bulk selection ---------- */

    function updateBulkBar() {
        var form = document.getElementById('bulkForm');
        var bar = document.getElementById('bulkBar');
        var count = document.getElementById('bulkCount');
        if (!form || !bar || !count) {
            return;
        }
        var selected = form.querySelectorAll('.doc-select:checked').length;
        count.textContent = selected;
        bar.classList.toggle('d-none', selected === 0);

        var selectAll = document.getElementById('selectAllDocuments');
        var all = form.querySelectorAll('.doc-select');
        if (selectAll) {
            selectAll.checked = all.length > 0 && selected === all.length;
            selectAll.indeterminate = selected > 0 && selected < all.length;
        }
    }

    function initBulkSelection() {
        document.addEventListener('change', function (event) {
            if (event.target.id === 'selectAllDocuments') {
                var form = document.getElementById('bulkForm');
                if (!form) {
                    return;
                }
                form.querySelectorAll('.doc-select').forEach(function (box) {
                    box.checked = event.target.checked;
                });
                updateBulkBar();
                return;
            }
            if (event.target.classList && event.target.classList.contains('doc-select')) {
                updateBulkBar();
            }
        });
    }

    /* ---------- Column order (SortableJS) ---------- */

    function columnOrderKey() {
        var root = panel();
        if (!root) {
            return null;
        }
        return COLUMN_ORDER_PREFIX + (root.dataset.projectId || '0') + ':' +
            (root.dataset.viewId || 'none');
    }

    function columnKeys() {
        var table = documentsTable();
        if (!table) {
            return [];
        }
        return Array.prototype.slice.call(
            table.querySelectorAll('thead th[data-column]')
        ).map(function (th) {
            return th.dataset.column;
        });
    }

    function reorderCells(keys) {
        var table = documentsTable();
        if (!table) {
            return;
        }
        var rows = table.querySelectorAll('thead tr, tbody tr');
        rows.forEach(function (row) {
            var cells = {};
            row.querySelectorAll('[data-column]').forEach(function (cell) {
                cells[cell.dataset.column] = cell;
            });
            keys.forEach(function (key) {
                if (cells[key]) {
                    row.appendChild(cells[key]);
                }
            });
        });
    }

    function applyStoredColumnOrder() {
        var key = columnOrderKey();
        var table = documentsTable();
        if (!key || !table) {
            return;
        }
        var stored;
        try {
            stored = JSON.parse(readStorage(key, '[]'));
        } catch (error) {
            stored = [];
        }
        if (!Array.isArray(stored) || !stored.length) {
            return;
        }
        var current = columnKeys();
        var ordered = ['selection'];
        stored.forEach(function (item) {
            if (item !== 'selection' && current.indexOf(item) !== -1 && ordered.indexOf(item) === -1) {
                ordered.push(item);
            }
        });
        current.forEach(function (item) {
            if (ordered.indexOf(item) === -1) {
                ordered.push(item);
            }
        });
        reorderCells(ordered);
    }

    function persistColumnOrder() {
        var key = columnOrderKey();
        if (!key) {
            return;
        }
        var order = columnKeys().filter(function (item) {
            return item !== 'selection';
        });
        writeStorage(key, JSON.stringify(order));
    }

    function initColumnOrder() {
        var table = documentsTable();
        if (!table || typeof window.Sortable === 'undefined') {
            return;
        }
        applyStoredColumnOrder();

        var headerRow = table.querySelector('thead tr');
        if (!headerRow || headerRow.dataset.sortableReady === '1') {
            return;
        }
        headerRow.dataset.sortableReady = '1';
        headerRow.querySelectorAll('th a').forEach(function (link) {
            link.setAttribute('draggable', 'false');
        });

        window.Sortable.create(headerRow, {
            animation: 150,
            draggable: 'th',
            filter: '.doc-select-col',
            onEnd: function () {
                var selection = headerRow.querySelector('th.doc-select-col');
                if (selection && headerRow.firstElementChild !== selection) {
                    headerRow.insertBefore(selection, headerRow.firstElementChild);
                }
                reorderCells(columnKeys());
                persistColumnOrder();
            }
        });
    }

    /* ---------- Upload ---------- */

    function csrfToken() {
        var input = document.querySelector('[name=csrfmiddlewaretoken]');
        if (input) {
            return input.value;
        }
        var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return match ? decodeURIComponent(match[1]) : '';
    }

    function currentUploadTarget() {
        var params = new URLSearchParams(window.location.search);
        var folderId = params.get('folder');
        if (folderId) {
            var node = document.querySelector(
                '.folder-node[data-folder-id="' + folderId + '"]'
            );
            if (node && node.dataset.sectionId) {
                // Бэта-тест 2026-11-08: у корневых супер-папок (ИРД/ПД/РД)
                // sectionId пуст — сервер отклонит загрузку с 400
                // «Не выбран раздел». Возвращаем null -> пользователь
                // получит внятную подсказку «Сначала выберите раздел».
                return {
                    sectionId: node.dataset.sectionId,
                    folderId: folderId,
                    name: node.dataset.folderName || 'выбранную папку'
                };
            }
        }
        var sectionId = params.get('section');
        var section = null;
        if (sectionId) {
            section = document.querySelector(
                '.section-item[data-id="' + sectionId + '"]'
            );
        }
        if (!section) {
            section = document.querySelector('.section-item[data-id]');
        }
        if (!section) {
            return null;
        }
        return {
            sectionId: section.dataset.id,
            folderId: '',
            name: 'раздел ' + (section.dataset.code || '')
        };
    }

    function updateUploadTarget() {
        var target = currentUploadTarget();
        var label = document.getElementById('uploadTarget');
        var dropLabel = document.getElementById('dropTargetName');
        if (!target) {
            if (label) {
                label.textContent = 'Сначала создайте раздел';
            }
            return;
        }
        if (label) {
            label.textContent = 'Загрузка в ' + target.name;
        }
        if (dropLabel) {
            dropLabel.textContent = target.name;
        }
    }

    function setUploadStatus(text, isError) {
        var status = document.getElementById('uploadStatus');
        if (!status) {
            if (isError && text) {
                showDndToast(text, true);
            }
            return;
        }
        status.textContent = text || '';
        status.classList.toggle('d-none', !text);
        status.classList.toggle('is-error', !!isError);
    }

    function showDropOverlay(visible) {
        var overlay = document.getElementById('docDropOverlay');
        var wrap = document.getElementById('documentsTableWrap');
        if (overlay) {
            overlay.hidden = !visible;
        }
        if (wrap) {
            wrap.classList.toggle('is-dragover', visible);
        }
        if (visible) {
            updateUploadTarget();
        }
    }

    function isFileDrag(event) {
        if (!event.dataTransfer || !event.dataTransfer.types) {
            return false;
        }
        return Array.prototype.indexOf.call(event.dataTransfer.types, 'Files') !== -1;
    }

    var uploadInProgress = false;
    var pendingUploadTarget = null;
    var pendingUploadFiles = null;

    async function handleFiles(files, extra) {
        if (uploadInProgress) {
            return;
        }
        var root = panel();
        var target = pendingUploadTarget || currentUploadTarget();
        pendingUploadTarget = null;
        if (!root || !target) {
            setUploadStatus('Сначала выберите раздел', true);
            return;
        }
        var uploadUrl = root.dataset.uploadUrl;
        if (!uploadUrl) {
            return;
        }

        uploadInProgress = true;
        setUploadStatus(
            'Загрузка ' + files.length + ' '
            + pluralizeRu(files.length, 'файл', 'файла', 'файлов') + '…',
            false
        );
        var errors = [];
        var lastDocumentId = null;

        for (var index = 0; index < files.length; index += 1) {
            var file = files[index];
            var formData = new FormData();
            formData.append('section_id', target.sectionId);
            if (target.folderId) {
                formData.append('folder_id', target.folderId);
            }
            formData.append('file', file);
            formData.append('name', file.name);
            // UI-аудит (треб. 2.1/3.1): шифр и тип отправляются только если
            // заданы явно (модалка загрузки). Иначе сервер сам сгенерирует
            // шифр по ГОСТ Р 21.101 и определит тип по расширению файла.
            if (extra && extra.code) {
                formData.append('code', extra.code);
            }
            if (extra && extra.doc_type) {
                formData.append('doc_type', extra.doc_type);
            }
            // SPEC 2.0, волна 0, п. 5: причина версии обязательна.
            if (extra) {
                if (extra.reason_type) {
                    formData.append('reason_type', extra.reason_type);
                }
                if (extra.reason_object) {
                    formData.append('reason_object', extra.reason_object);
                }
                if (extra.reason_text) {
                    formData.append('reason_text', extra.reason_text);
                }
                if (extra.comment) {
                    formData.append('comment', extra.comment);
                }
                if (extra.affected_sheets) {
                    formData.append('affected_sheets', extra.affected_sheets);
                }
                // Р20-v2 (аудит B-1): состав листов новой версии — поле
                // реестра листов. Без передачи этого поля домен отклонял
                // загрузку версии ранее утверждённого документа всегда.
                if (extra.version_sheets) {
                    formData.append('version_sheets', extra.version_sheets);
                }
                if (extra.change_permission_id) {
                    formData.append('change_permission_id', extra.change_permission_id);
                }
            }

            try {
                var response = await fetch(uploadUrl, {
                    method: 'POST',
                    headers: {'X-CSRFToken': csrfToken()},
                    body: formData
                });
                var data = await response.json();
                if (!response.ok) {
                    errors.push((data.error || 'Ошибка загрузки') + ': ' + file.name);
                } else {
                    // JSON-контракт upload-ajax (docs/JSON_CONTRACTS.md §2, № 11):
                    // id передаётся ТОЛЬКО заголовком X-Document-Id, его нет в теле.
                    var documentId = response.headers.get('X-Document-Id');
                    if (documentId) {
                        lastDocumentId = documentId;
                    } else {
                        errors.push(
                            'Сервер не вернул идентификатор документа: ' + file.name
                        );
                    }
                }
            } catch (error) {
                errors.push(error.message + ': ' + file.name);
            }
        }

        if (errors.length) {
            setUploadStatus(errors.join('; '), true);
        }
        if (lastDocumentId) {
            var nextUrl = new URL(window.location.href);
            nextUrl.searchParams.delete('highlight');
            nextUrl.searchParams.set('highlight', lastDocumentId);
            window.location.href = nextUrl.toString();
            return;
        }

        uploadInProgress = false;
        var fileInput = document.getElementById('fileInput');
        if (fileInput) {
            fileInput.value = '';
        }
        if (!errors.length) {
            setUploadStatus('', false);
        }
    }

    function initUpload() {
        // Спринт 6: видимая кнопка «Загрузить» — цель выбирается как при DnD
        document.addEventListener('click', function (event) {
            if (!event.target.closest('[data-role="upload-btn"]')) {
                return;
            }
            event.preventDefault();
            if (uploadInProgress) {
                setUploadStatus('Дождитесь окончания текущей загрузки', true);
                return;
            }
            pendingUploadTarget = null;
            // UI-аудит (треб. 2.2/3.2): кнопка открывает модалку загрузки
            // (data-bs-toggle="modal"); прямой выбор файла — fallback.
            var trigger = event.target.closest('[data-role="upload-btn"]');
            if (trigger.getAttribute('data-bs-toggle') === 'modal') {
                var targetLabel = document.getElementById('uploadModalTarget');
                var target = currentUploadTarget();
                if (targetLabel && target) {
                    targetLabel.value = target.name;
                }
                return;
            }
            var input = document.getElementById('fileInput');
            if (input) {
                input.value = '';
                input.click();
            }
        });

        document.addEventListener('change', function (event) {
            if (event.target.id !== 'fileInput') {
                return;
            }
            if (event.target.files.length) {
                handleFiles(event.target.files);
            } else {
                pendingUploadTarget = null;
            }
        });

        // UI-аудит (треб. 2.2/3.2): отправка формы модалки загрузки —
        // те же ручки, что у DnD, плюс явные «Код документа» и «Тип документа».
        // W7: состояние выбора файлов (подсказка «несколько», отключение
        // «Кода»/«Типа») общее для ручного выбора и drag-and-drop.
        function syncModalFileSelection() {
            var fileField = document.getElementById('uploadModalFile');
            if (!fileField) {
                return;
            }
            var many = fileField.files.length > 1;
            var hint = document.getElementById('uploadModalMultiHint');
            var codeField = document.getElementById('uploadModalCode');
            var typeField = document.getElementById('uploadModalDocType');
            if (hint) {
                hint.textContent = many
                    ? 'Выбрано несколько файлов: шифр и тип будут присвоены автоматически.'
                    : '';
                hint.classList.toggle('d-none', !many);
            }
            if (codeField) { codeField.disabled = many; }
            if (typeField) { typeField.disabled = many; }
        }

        var modalForm = document.getElementById('uploadModalForm');
        if (modalForm) {
            modalForm.addEventListener('submit', function (event) {
                event.preventDefault();
                if (uploadInProgress) {
                    return;
                }
                var fileField = document.getElementById('uploadModalFile');
                var files = (fileField && fileField.files && fileField.files.length)
                    ? fileField.files
                    : pendingUploadFiles;
                if (!files || !files.length) {
                    return;
                }
                var extra = {};
                if (files.length === 1) {
                    var codeField = document.getElementById('uploadModalCode');
                    if (codeField && codeField.value.trim()) {
                        extra.code = codeField.value.trim();
                    }
                    var typeField = document.getElementById('uploadModalDocType');
                    if (typeField && typeField.value) {
                        extra.doc_type = typeField.value;
                    }
                }
                // SPEC 2.0, волна 0, п. 5: причина и состав изменений.
                var reasonTypeField = document.getElementById('uploadModalReasonType');
                var reasonObjectField = document.getElementById('uploadModalReasonObject');
                var reasonTextField = document.getElementById('uploadModalReasonText');
                var commentField = document.getElementById('uploadModalComment');
                var affectedSheetsField = document.getElementById('uploadModalAffectedSheets');
                if (reasonTypeField) {
                    extra.reason_type = reasonTypeField.value;
                }
                if (reasonObjectField && reasonObjectField.value) {
                    extra.reason_object = reasonObjectField.value;
                }
                if (reasonTextField && reasonTextField.value.trim()) {
                    extra.reason_text = reasonTextField.value.trim();
                }
                if (commentField && commentField.value.trim()) {
                    extra.comment = commentField.value.trim();
                }
                if (affectedSheetsField && affectedSheetsField.value.trim()) {
                    extra.affected_sheets = affectedSheetsField.value.trim();
                }
                // Р20-v2 (аудит B-1): «Листы этой версии» — состав реестра
                // листов новой версии, его требует домен для ранее
                // утверждённого документа. Пустое поле не отправляется.
                var versionSheetsField = document.getElementById('uploadModalVersionSheets');
                if (versionSheetsField && versionSheetsField.value.trim()) {
                    extra.version_sheets = versionSheetsField.value.trim();
                }
                var changePermissionField = document.getElementById('uploadModalChangePermission');
                if (changePermissionField && changePermissionField.value) {
                    extra.change_permission_id = changePermissionField.value;
                }
                var modalRoot = document.getElementById('uploadModal');
                if (modalRoot && window.bootstrap && bootstrap.Modal) {
                    var modal = bootstrap.Modal.getInstance(modalRoot);
                    if (modal) { modal.hide(); }
                }
                pendingUploadFiles = null;
                handleFiles(files, extra);
                modalForm.reset();
                syncReasonFields();
            });
            var modalFileField = document.getElementById('uploadModalFile');
            if (modalFileField) {
                modalFileField.addEventListener('change', syncModalFileSelection);
            }
            // Показываем в списке источников только объекты выбранного типа
            // и требуем текст причины для «Другое». «Исходная версия» (W7) —
            // без источника и без текста.
            var reasonTypeField = document.getElementById('uploadModalReasonType');
            var reasonObjectField = document.getElementById('uploadModalReasonObject');
            var reasonSourceBlock = document.getElementById('uploadModalReasonSourceBlock');
            var reasonTextField = document.getElementById('uploadModalReasonText');
            function syncReasonFields() {
                if (!reasonTypeField) {
                    return;
                }
                var type = reasonTypeField.value;
                var isOther = type === 'other';
                var sourceless = isOther || type === 'initial';
                if (reasonSourceBlock) {
                    reasonSourceBlock.classList.toggle('d-none', sourceless);
                }
                if (reasonObjectField) {
                    Array.prototype.forEach.call(reasonObjectField.options, function (option) {
                        if (!option.value) {
                            return;
                        }
                        var matches = option.dataset.reasonType === type;
                        option.hidden = !matches;
                        option.disabled = !matches;
                        if (!matches && option.selected) {
                            reasonObjectField.value = '';
                        }
                    });
                    reasonObjectField.required = !sourceless;
                    if (sourceless) {
                        reasonObjectField.value = '';
                    }
                }
                if (reasonTextField) {
                    reasonTextField.required = isOther;
                }
            }
            if (reasonTypeField) {
                reasonTypeField.addEventListener('change', syncReasonFields);
                syncReasonFields();
            }
            var modalElement = document.getElementById('uploadModal');
            if (modalElement) {
                modalElement.addEventListener('hidden.bs.modal', function () {
                    if (!uploadInProgress) {
                        pendingUploadFiles = null;
                        // W7: после закрытия не оставляем в поле файлы
                        // прежнего перетаскивания — следующее открытие
                        // (кнопка «Загрузить») стартует с чистого поля.
                        var fileField = document.getElementById('uploadModalFile');
                        if (fileField) {
                            fileField.value = '';
                            fileField.required = true;
                        }
                        syncModalFileSelection();
                    }
                });
            }
        }

        document.addEventListener('dragenter', function (event) {
            if (!isFileDrag(event) || !event.target.closest('#documentsTableWrap')) {
                return;
            }
            event.preventDefault();
            showDropOverlay(true);
        });

        document.addEventListener('dragover', function (event) {
            if (!isFileDrag(event) || !event.target.closest('#documentsTableWrap')) {
                return;
            }
            event.preventDefault();
            event.dataTransfer.dropEffect = 'copy';
            showDropOverlay(true);
        });

        document.addEventListener('dragleave', function (event) {
            if (!isFileDrag(event) || !event.target.closest('#documentsTableWrap')) {
                return;
            }
            if (!document.getElementById('documentsTableWrap').contains(event.relatedTarget)) {
                showDropOverlay(false);
            }
        });

        document.addEventListener('drop', function (event) {
            if (!isFileDrag(event) || !event.target.closest('#documentsTableWrap')) {
                return;
            }
            event.preventDefault();
            showDropOverlay(false);
            if (event.dataTransfer.files.length) {
                // SPEC 2.0, волна 0, п. 5: версия без причины не создаётся,
                // поэтому DnD открывает модалку — причину вводит пользователь.
                var modalRoot = document.getElementById('uploadModal');
                if (modalRoot && window.bootstrap && bootstrap.Modal) {
                    pendingUploadFiles = Array.prototype.slice.call(event.dataTransfer.files);
                    // W7 (дефект ручной приёмки): раньше файл оставался только
                    // в pendingUploadFiles, поле «Файл» в модалке было пустым,
                    // а его required блокировало submit — загрузка требовала
                    // повторного ручного выбора. Теперь файлы перетаскивания
                    // кладутся в само поле (модал открыт с предзаполненным
                    // файлом); pendingUploadFiles остаётся запасным путём для
                    // движков без конструируемого DataTransfer.
                    var droppedField = document.getElementById('uploadModalFile');
                    if (droppedField) {
                        try {
                            var staging = new DataTransfer();
                            pendingUploadFiles.forEach(function (file) {
                                staging.items.add(file);
                            });
                            droppedField.files = staging.files;
                        } catch (error) {
                            droppedField.required = false;
                        }
                        syncModalFileSelection();
                    }
                    var targetLabel = document.getElementById('uploadModalTarget');
                    var target = currentUploadTarget();
                    if (targetLabel && target) {
                        targetLabel.value = target.name;
                    }
                    bootstrap.Modal.getOrCreateInstance(modalRoot).show();
                } else {
                    handleFiles(event.dataTransfer.files);
                }
            }
        });
    }

    /* ---------- Drag documents/folders into folders/sections ---------- */

    var dragDocumentId = null;
    var dragFolderId = null;
    var dragDocumentSectionId = null;
    var dragFolderSectionId = null;
    var toastTimer = null;

    function dndTypes(event) {
        if (!event.dataTransfer || !event.dataTransfer.types) {
            return [];
        }
        return Array.prototype.slice.call(event.dataTransfer.types);
    }

    function isFolderDrag(event) {
        return dndTypes(event).indexOf('application/x-sod-folder-id') !== -1;
    }

    function isDocumentDrag(event) {
        var types = dndTypes(event);
        return types.indexOf('text/plain') !== -1 &&
            types.indexOf('Files') === -1 &&
            types.indexOf('application/x-sod-folder-id') === -1;
    }

    function isTreeDrag(event) {
        return isDocumentDrag(event) || isFolderDrag(event);
    }

    function numericEntityId(value) {
        var text = String(value || '').trim();
        if (/^\d+$/.test(text)) {
            return text;
        }
        var match = text.match(/(?:^|\/)(\d+)\/?(?:[?#].*)?$/);
        return match ? match[1] : '';
    }

    function dropTargets() {
        return document.querySelectorAll('[data-drop-folder], [data-drop-section]');
    }

    function clearDropHighlights() {
        dropTargets().forEach(function (target) {
            target.classList.remove('is-dnd-over');
        });
        document.querySelectorAll('#documentsTable tbody tr.is-dragging, .folder-row.is-dragging-folder').forEach(function (row) {
            row.classList.remove('is-dragging', 'is-dragging-folder');
        });
        dragDocumentId = null;
        dragFolderId = null;
        dragDocumentSectionId = null;
        dragFolderSectionId = null;
    }

    function isArchiveZone(target) {
        var folderRow = target.closest('[data-folder-row]');
        if (folderRow && folderRow.dataset.zone === 'ARCHIVE') {
            return true;
        }
        return false;
    }

    function showDndToast(text, isError) {
        var toast = document.getElementById('dndToast');
        if (!toast) {
            return;
        }
        toast.textContent = text;
        toast.classList.remove('d-none');
        toast.classList.toggle('is-error', !!isError);
        window.clearTimeout(toastTimer);
        toastTimer = window.setTimeout(function () {
            toast.classList.add('d-none');
        }, 4500);
    }

    function refreshDocumentsPanel() {
        var current = document.getElementById('documentsPanel');
        if (!current) {
            window.location.reload();
            return;
        }
        fetch(window.location.href, {
            credentials: 'same-origin',
            headers: {'Accept': 'text/html'}
        }).then(function (response) {
            return response.text();
        }).then(function (html) {
            var parsed = new DOMParser().parseFromString(html, 'text/html');
            var freshPanel = parsed.getElementById('documentsPanel');
            if (!freshPanel) {
                window.location.reload();
                return;
            }
            current.replaceWith(freshPanel);
            initDocumentsPanel();
            refreshTreeCounts(parsed);
        }).catch(function () {
            window.location.reload();
        });
    }

    function refreshTreeCounts(sourceDocument) {
        sourceDocument.querySelectorAll('.folder-node[data-folder-id]').forEach(function (node) {
            var folderId = node.getAttribute('data-folder-id');
            var sourceCount = node.querySelector('.folder-count');
            var currentCount = document.querySelector(
                '.folder-node[data-folder-id="' + folderId + '"] .folder-count'
            );
            if (sourceCount && currentCount) {
                currentCount.textContent = sourceCount.textContent;
            }
        });
        sourceDocument.querySelectorAll('.section-count[data-section-id]').forEach(function (node) {
            var sectionId = node.getAttribute('data-section-id');
            var currentCount = document.querySelector(
                '.section-count[data-section-id="' + sectionId + '"]'
            );
            if (currentCount) {
                currentCount.textContent = node.textContent;
            }
        });
    }

    function apiUrl(template, entityId) {
        return String(template || '').replace(
            '/0/',
            '/' + encodeURIComponent(entityId) + '/'
        );
    }

    function postMoveRequest(url, body, successMessage, options) {
        options = options || {};
        fetch(url, {
            method: 'POST',
            headers: {'X-CSRFToken': csrfToken()},
            body: body
        }).then(function (response) {
            return response.json().then(function (data) {
                if (!response.ok) {
                    throw new Error(data.error || 'Не удалось выполнить операцию');
                }
                return data;
            });
        }).then(function (data) {
            showDndToast(successMessage(data), false);
            if (options.reloadTree) {
                window.location.reload();
            } else {
                refreshDocumentsPanel();
            }
        }).catch(function (error) {
            showDndToast(error.message, true);
        });
    }

    function initDocumentDragAndDrop() {
        document.querySelectorAll('[data-folder-row] a, .folder-row a').forEach(function (link) {
            link.setAttribute('draggable', 'false');
        });

        document.addEventListener('dragstart', function (event) {
            var row = event.target.closest('#documentsTable tbody tr[data-document-id]');
            if (row) {
                var documentId = numericEntityId(row.dataset.documentId);
                if (!documentId) {
                    return;
                }
                var zone = row.dataset.zone || '';
                if (zone && zone !== 'WIP') {
                    var zoneLabels = {
                        SHARED: 'на согласовании',
                        PUBLISHED: 'опубликован',
                        ARCHIVE: 'в архиве'
                    };
                    window.alert(
                        'Документ ' + (zoneLabels[zone] || 'вне этапа В работе') +
                        ', перемещение запрещено'
                    );
                    event.preventDefault();
                    return;
                }
                event.stopPropagation();
                dragDocumentId = documentId;
                dragFolderId = null;
                dragDocumentSectionId = row.dataset.sectionId || '';
                dragFolderSectionId = null;
                event.dataTransfer.effectAllowed = 'move';
                event.dataTransfer.clearData();
                event.dataTransfer.setData('text/plain', documentId);
                event.dataTransfer.setData('application/x-sod-document-id', documentId);
                event.dataTransfer.setData(
                    'application/x-sod-section-id',
                    row.dataset.sectionId || ''
                );
                row.classList.add('is-dragging');
                showDropOverlay(false);
                return;
            }

            var folderRow = event.target.closest('[data-folder-row], .folder-row');
            if (!folderRow || event.target.closest('button, .dropdown-menu, input')) {
                return;
            }
            var folderNode = folderRow.closest('[data-folder-id]');
            var folderId = numericEntityId(
                folderRow.dataset.dropFolder ||
                folderRow.dataset.folderId ||
                (folderNode && folderNode.dataset.folderId)
            );
            if (!folderId) {
                return;
            }
            event.stopPropagation();
            dragDocumentId = null;
            dragFolderId = folderId;
            dragDocumentSectionId = null;
            dragFolderSectionId = (folderNode && folderNode.dataset.sectionId) || '';
            event.dataTransfer.effectAllowed = 'move';
            event.dataTransfer.clearData();
            event.dataTransfer.setData('application/x-sod-folder-id', folderId);
            event.dataTransfer.setData('text/plain', 'folder:' + folderId);
            event.dataTransfer.setData(
                'application/x-sod-folder-section-id',
                dragFolderSectionId
            );
            folderRow.classList.add('is-dragging-folder');
            showDropOverlay(false);
        });

        document.addEventListener('dragend', function () {
            clearDropHighlights();
        });

        document.addEventListener('dragenter', function (event) {
            var target = event.target.closest('[data-drop-folder], [data-drop-section]');
            if (!target || !isTreeDrag(event)) {
                return;
            }
            event.preventDefault();
            target.classList.add('is-dnd-over');
        });

        document.addEventListener('dragover', function (event) {
            var target = event.target.closest('[data-drop-folder], [data-drop-section]');
            if (!target || !isTreeDrag(event)) {
                return;
            }
            event.preventDefault();
            event.dataTransfer.dropEffect = 'move';
            dropTargets().forEach(function (other) {
                other.classList.toggle('is-dnd-over', other === target);
            });
        });

        document.addEventListener('dragleave', function (event) {
            var target = event.target.closest('[data-drop-folder], [data-drop-section]');
            if (!target) {
                return;
            }
            if (!event.relatedTarget || !target.contains(event.relatedTarget)) {
                target.classList.remove('is-dnd-over');
            }
        });

        document.addEventListener('drop', function (event) {
            var target = event.target.closest('[data-drop-folder], [data-drop-section]');
            if (!target || !isTreeDrag(event)) {
                return;
            }
            // Блокировка drop в зону ARCHIVE
            if (isDocumentDrag(event) && isArchiveZone(target)) {
                showDndToast('Нельзя переместить файл в архив', true);
                event.preventDefault();
                return;
            }
            event.preventDefault();
            event.stopPropagation();

            var transfer = event.dataTransfer;
            var folderRaw = transfer.getData('application/x-sod-folder-id') || dragFolderId;
            var documentRaw = transfer.getData('application/x-sod-document-id') ||
                dragDocumentId ||
                transfer.getData('text/plain');
            var targetName = target.dataset.dropName || 'папку';
            var root = panel();
            clearDropHighlights();

            if (!root) {
                return;
            }

            if (folderRaw) {
                var folderId = numericEntityId(folderRaw);
                if (!folderId) {
                    showDndToast('Не удалось определить папку для перемещения', true);
                    return;
                }
                if (target.dataset.dropFolder === folderId) {
                    return;
                }
                // Спринт 7: DnD не меняет марку. Перенос папки в другой
                // раздел (напрямую или через папку чужой марки) запрещён —
                // подсказываем штатную кнопку «Сменить раздел».
                var targetFolderSection = '';
                if (target.dataset.dropSection) {
                    targetFolderSection = target.dataset.dropSection;
                } else {
                    var targetFolderNode = target.closest('[data-folder-id]');
                    targetFolderSection = (
                        targetFolderNode && targetFolderNode.dataset.sectionId
                    ) || '';
                }
                var sourceFolderSection = transfer.getData(
                    'application/x-sod-folder-section-id'
                ) || dragFolderSectionId || '';
                if (
                    targetFolderSection &&
                    sourceFolderSection &&
                    targetFolderSection !== sourceFolderSection
                ) {
                    showDndToast(
                        'Для смены марки используйте кнопку «Сменить раздел»',
                        true
                    );
                    return;
                }
                var folderBody = new FormData();
                if (target.dataset.dropFolder) {
                    folderBody.append('parent_id', target.dataset.dropFolder);
                } else if (target.dataset.dropSection) {
                    folderBody.append('section_id', target.dataset.dropSection);
                }
                showDndToast('Перемещаем папку в ' + targetName + '…', false);
                postMoveRequest(
                    apiUrl(root.dataset.folderMoveUrlTemplate, folderId),
                    folderBody,
                    function () {
                        return 'Папка перемещена в ' + targetName;
                    },
                    {reloadTree: true}
                );
                return;
            }

            var documentId = numericEntityId(documentRaw);
            if (!documentId) {
                showDndToast('Не удалось определить документ для перемещения', true);
                return;
            }

            var body = new FormData();
            if (target.dataset.dropFolder) {
                body.append('folder_id', target.dataset.dropFolder);
                // Спринт 7: папка в чужой марке — это смена раздела.
                // Сохраняем жест, но требуем явного подтверждения.
                var targetDocFolderNode = target.closest('[data-folder-id]');
                var targetDocSection = (
                    targetDocFolderNode && targetDocFolderNode.dataset.sectionId
                ) || '';
                var sourceDocSection = transfer.getData(
                    'application/x-sod-section-id'
                ) || dragDocumentSectionId || '';
                if (
                    targetDocSection &&
                    sourceDocSection &&
                    targetDocSection !== sourceDocSection
                ) {
                    if (!window.confirm(
                        'Переместить документ в папку другого раздела («'
                        + targetName + '»)? Это изменит его марку.'
                    )) {
                        return;
                    }
                    body.append('allow_section_change', '1');
                }
            } else if (target.dataset.dropSection) {
                body.append('section_id', target.dataset.dropSection);
                var sourceSection = transfer.getData(
                    'application/x-sod-section-id'
                ) || dragDocumentSectionId || '';
                if (
                    sourceSection &&
                    target.dataset.dropSection !== sourceSection
                ) {
                    if (!window.confirm(
                        'Перенести документ в «' + targetName + '»? '
                        + 'Это изменит его марку (раздел).'
                    )) {
                        return;
                    }
                    body.append('allow_section_change', '1');
                }
            }

            showDndToast('Перемещаем документ в ' + targetName + '…', false);
            postMoveRequest(
                apiUrl(root.dataset.moveUrlTemplate, documentId),
                body,
                function () {
                    return 'Документ перемещён в ' + targetName;
                }
            );
        });
    }

    /* ---------- Tables helpers ---------- */

    function highlightNewRow() {
        var row = document.querySelector('#documentsTable tr.doc-row-new');
        if (!row) {
            return;
        }
        row.scrollIntoView({block: 'center', behavior: 'smooth'});
        window.setTimeout(function () {
            row.classList.remove('doc-row-new');
        }, 5000);
    }

    function hideBootstrapDropdowns(exceptButton) {
        if (!window.bootstrap) {
            return;
        }
        document.querySelectorAll('[data-bs-toggle="dropdown"]').forEach(function (button) {
            if (button === exceptButton) {
                return;
            }
            var instance = window.bootstrap.Dropdown.getInstance(button);
            if (instance) {
                instance.hide();
            }
        });
    }

    function closeDocumentMenu() {
        var menu = document.getElementById('docRowMenu');
        if (!menu) {
            return;
        }
        menu.classList.remove('show');
        menu.setAttribute('aria-hidden', 'true');
        delete menu.dataset.documentId;
        delete menu.dataset.documentUrl;
        delete menu.dataset.shareUrl;
        delete menu.dataset.deleteUrl;
        delete menu.dataset.documentCode;
        delete menu.dataset.sectionId;
        delete menu.dataset.markId;
        delete menu.dataset.shareActive;
        delete menu.dataset.revokeUrl;
    }

    function openDocumentMenu(row, x, y) {
        var menu = document.getElementById('docRowMenu');
        if (!menu) {
            return;
        }
        menu.dataset.documentId = row.dataset.documentId || '';
        menu.dataset.documentUrl = row.dataset.documentUrl || '';
        menu.dataset.shareUrl = row.dataset.shareUrl || '';
        menu.dataset.deleteUrl = row.dataset.deleteUrl || '';
        menu.dataset.documentCode = row.dataset.documentCode || '';
        menu.dataset.sectionId = row.dataset.sectionId || '';
        menu.dataset.markId = row.dataset.markId || '';
        menu.dataset.shareActive = row.dataset.shareActive || '0';
        menu.dataset.revokeUrl = row.dataset.revokeUrl || '';
        var revokeItem = document.getElementById('docRevokeShareItem');
        if (revokeItem) {
            revokeItem.hidden = menu.dataset.shareActive !== '1';
        }
        menu.classList.add('show');
        menu.setAttribute('aria-hidden', 'false');

        var width = menu.offsetWidth || 240;
        var height = menu.offsetHeight || 220;
        var left = Math.max(8, Math.min(x, window.innerWidth - width - 8));
        var top = Math.max(8, Math.min(y, window.innerHeight - height - 8));
        menu.style.left = left + 'px';
        menu.style.top = top + 'px';
    }

    function copyText(text) {
        if (navigator.clipboard && navigator.clipboard.writeText) {
            return navigator.clipboard.writeText(text);
        }
        return new Promise(function (resolve, reject) {
            var textarea = document.createElement('textarea');
            textarea.value = text;
            textarea.style.position = 'fixed';
            textarea.style.opacity = '0';
            document.body.appendChild(textarea);
            textarea.select();
            try {
                document.execCommand('copy');
                resolve();
            } catch (error) {
                reject(error);
            } finally {
                textarea.remove();
            }
        });
    }

    function showShareLinkCopied(data) {
        var expiresAt = data && data.expires_at ? new Date(data.expires_at) : null;
        var message = 'Ссылка скопирована. Действует 1 год';
        if (expiresAt && !Number.isNaN(expiresAt.getTime())) {
            message = 'Ссылка скопирована. Действует до '
                + expiresAt.toLocaleDateString('ru-RU');
        }
        showDndToast(message, false);
    }

    function requestShareLink(url) {
        return fetch(url, {
            method: 'POST',
            headers: {
                'X-CSRFToken': csrfToken(),
                'X-Requested-With': 'XMLHttpRequest'
            },
            credentials: 'same-origin'
        }).then(function (response) {
            return response.json().then(function (data) {
                if (!response.ok) {
                    throw new Error(data.error || 'Не удалось создать ссылку');
                }
                return data;
            });
        });
    }

    function prepareDocumentMoveModal(documentId, sectionId, markId, allowSectionChange) {
        var modalElement = document.getElementById('documentMoveModal');
        if (!modalElement || !window.bootstrap) {
            return null;
        }
        var moveId = document.getElementById('documentMoveId');
        var moveFolder = document.getElementById('documentMoveFolder');
        var allowInput = document.getElementById('documentMoveAllowSection');
        var title = document.getElementById('documentMoveTitle');
        var hint = document.getElementById('documentMoveHint');
        if (moveId) {
            moveId.value = documentId || '';
        }
        if (moveFolder) {
            moveFolder.value = '';
            Array.prototype.forEach.call(moveFolder.options, function (option) {
                if (!option.value) {
                    return;
                }
                var allowed = option.dataset.allowed === '1';
                var sameSection = (option.dataset.sectionId || '') === (sectionId || '');
                var sameMark = !markId || !option.dataset.markId || option.dataset.markId === markId;
                option.disabled = !allowed || (
                    !allowSectionChange && (!sameSection || !sameMark)
                );
            });
        }
        if (allowInput) {
            allowInput.value = allowSectionChange ? '1' : '0';
        }
        if (title) {
            title.textContent = allowSectionChange ? 'Сменить раздел' : 'Переместить документ';
        }
        if (hint) {
            hint.classList.toggle('d-none', !allowSectionChange);
        }
        return modalElement;
    }

    function runDocumentMenuAction(action, menu) {
        var documentId = menu.dataset.documentId;
        var documentUrl = menu.dataset.documentUrl;
        var shareUrl = menu.dataset.shareUrl;
        var revokeUrl = menu.dataset.revokeUrl;
        var deleteUrl = menu.dataset.deleteUrl;
        var code = menu.dataset.documentCode || 'документ';
        var sectionId = menu.dataset.sectionId || '';
        var markId = menu.dataset.markId || '';
        closeDocumentMenu();

        if (action === 'open') {
            window.location.href = documentUrl;
            return;
        }
        if (action === 'versions') {
            window.location.href = documentUrl + '#versions';
            return;
        }
        if (action === 'share') {
            requestShareLink(shareUrl)
                .then(function (data) {
                    return copyText(data.url).then(function () {
                        var row = document.querySelector(
                            'tr[data-document-id="' + documentId + '"]'
                        );
                        if (row) {
                            row.dataset.shareActive = '1';
                        }
                        showShareLinkCopied(data);
                    });
                })
                .catch(function (error) {
                    showDndToast(error.message, true);
                });
            return;
        }
        if (action === 'revoke-share') {
            if (!revokeUrl || !window.confirm(
                'Отозвать публичную ссылку? Она сразу перестанет работать.'
            )) {
                return;
            }
            fetch(revokeUrl, {
                method: 'POST',
                headers: {'X-CSRFToken': csrfToken()},
                credentials: 'same-origin'
            })
                .then(function (response) {
                    return response.json().then(function (data) {
                        if (!response.ok) {
                            throw new Error(data.error || 'Не удалось отозвать ссылку');
                        }
                        return data;
                    });
                })
                .then(function () {
                    showDndToast('Ссылка отозвана', false);
                    window.setTimeout(function () {
                        window.location.reload();
                    }, 500);
                })
                .catch(function (error) {
                    showDndToast(error.message, true);
                });
            return;
        }
        if (action === 'move') {
            var modalElement = prepareDocumentMoveModal(
                documentId,
                sectionId,
                markId,
                false
            );
            if (modalElement) {
                window.bootstrap.Modal.getOrCreateInstance(modalElement).show();
            }
            return;
        }
        if (action === 'change-section') {
            var changeModal = prepareDocumentMoveModal(
                documentId,
                sectionId,
                markId,
                true
            );
            if (changeModal) {
                window.bootstrap.Modal.getOrCreateInstance(changeModal).show();
            }
            return;
        }
        if (action === 'delete') {
            if (!window.confirm('Удалить документ «' + code + '» в корзину?')) {
                return;
            }
            fetch(deleteUrl, {
                method: 'POST',
                headers: {'X-CSRFToken': csrfToken()}
            }).then(function (response) {
                return response.json().then(function (data) {
                    if (!response.ok) {
                        throw new Error(data.error || 'Не удалось удалить документ');
                    }
                    return data;
                });
            }).then(function () {
                showDndToast('Документ отправлен в корзину', false);
                refreshDocumentsPanel();
            }).catch(function (error) {
                showDndToast(error.message, true);
            });
        }
    }

    var treeContextMenu = null;

    function closeTreeContextMenu() {
        if (treeContextMenu) {
            treeContextMenu.remove();
            treeContextMenu = null;
        }
    }

    function treeMenuItem(label, options) {
        options = options || {};
        var button = document.createElement('button');
        button.type = 'button';
        button.className = 'dropdown-item' + (options.danger ? ' text-danger' : '');
        button.textContent = label;
        if (options.title) {
            button.title = options.title;
        }
        if (options.disabled) {
            button.disabled = true;
        }
        Object.keys(options.attrs || {}).forEach(function (key) {
            button.setAttribute(key, options.attrs[key]);
        });
        if (options.onClick && !options.disabled) {
            button.addEventListener('click', options.onClick);
        }
        return button;
    }

    function openTreeFolderForm(url, bodyId, modalId) {
        if (!url) {
            return;
        }
        bodyId = (bodyId || '').replace(/^#/, '');
        modalId = (modalId || '').replace(/^#/, '');
        fetch(url, {headers: {'X-Requested-With': 'XMLHttpRequest'}})
            .then(function (response) { return response.text(); })
            .then(function (html) {
                var body = document.getElementById(bodyId);
                var modal = document.getElementById(modalId);
                if (!body || !modal) {
                    return;
                }
                body.innerHTML = html;
                initGostFields();
                if (window.bootstrap) {
                    window.bootstrap.Modal.getOrCreateInstance(modal).show();
                }
            })
            .catch(function () {
                showDndToast('Не удалось открыть форму', true);
            });
    }

    function deleteTreeFolder(url, count) {
        var message = 'Переместить папку в корзину?';
        if (count) {
            message = 'В папке ' + count + ' '
                + pluralizeRu(count, 'файл', 'файла', 'файлов')
                + '. Они будут перемещены в корзину вместе с папкой — '
                + 'папку можно восстановить. Продолжить?';
        }
        if (!url || !window.confirm(message)) {
            return;
        }
        var form = document.createElement('form');
        form.method = 'post';
        form.action = url;
        var token = document.createElement('input');
        token.type = 'hidden';
        token.name = 'csrfmiddlewaretoken';
        token.value = csrfToken();
        form.appendChild(token);
        document.body.appendChild(form);
        form.submit();
    }

    function startTreeUpload(target) {
        pendingUploadTarget = {
            sectionId: target.getAttribute('data-upload-section') || '',
            folderId: target.getAttribute('data-upload-folder') || '',
            name: target.getAttribute('data-upload-name') || 'выбранную папку'
        };
        var input = document.getElementById('fileInput');
        if (input) {
            input.value = '';
            input.click();
        }
    }

    function showTreeContextMenu(event, target) {
        closeTreeContextMenu();
        var menu = document.createElement('div');
        menu.className = 'dropdown-menu show tree-context-menu';
        var context = target.getAttribute('data-tree-context');
        var manage = target.getAttribute('data-can-manage') === '1';
        var isSection = context === 'section';
        var createUrl = target.getAttribute('data-create-folder-url');

        if (manage && createUrl) {
            menu.appendChild(treeMenuItem(
                isSection ? 'Создать папку' : 'Создать подпапку',
                {
                    onClick: function () {
                        openTreeFolderForm(
                            createUrl,
                            'folderCreateModalBody',
                            'folderCreateModal'
                        );
                    }
                }
            ));
        }

        if (manage) {
            menu.appendChild(treeMenuItem(
                isSection ? 'Переименовать раздел' : 'Переименовать',
                isSection ? {
                    attrs: {
                        'data-section-rename': '',
                        'data-section-id': target.getAttribute('data-section-id') || '',
                        'data-section-name': target.getAttribute('data-section-name') || '',
                        'data-section-code': target.getAttribute('data-section-code') || '',
                        'data-section-url': target.getAttribute('data-rename-url') || ''
                    }
                } : {
                    onClick: function () {
                        openTreeFolderForm(
                            target.getAttribute('data-rename-url'),
                            'folderRenameModalBody',
                            'folderRenameModal'
                        );
                    }
                }
            ));
            if (!isSection) {
                menu.appendChild(treeMenuItem('Переместить', {
                    attrs: {
                        'data-folder-move': '',
                        'data-folder-id': target.getAttribute('data-folder-id') || '',
                        'data-folder-move-url': target.getAttribute('data-move-url') || ''
                    }
                }));
                menu.appendChild(treeMenuItem('Сменить раздел/марку', {
                    attrs: {
                        'data-folder-change-section': '',
                        'data-folder-id': target.getAttribute('data-folder-id') || '',
                        'data-folder-move-url': target.getAttribute('data-move-url') || ''
                    }
                }));
            }
            menu.appendChild(treeMenuItem('Удалить', {
                danger: true,
                disabled: isSection,
                title: isSection ? 'Удаление раздела пока недоступно' : '',
                onClick: isSection ? null : function () {
                    deleteTreeFolder(
                        target.getAttribute('data-delete-url'),
                        target.getAttribute('data-delete-count') || ''
                    );
                }
            }));
        }

        var upload = document.createElement('button');
        upload.type = 'button';
        upload.className = 'dropdown-item';
        upload.textContent = 'Загрузить документ сюда';
        upload.setAttribute('data-upload-section', isSection
            ? (target.getAttribute('data-section-id') || target.getAttribute('data-upload-section-id') || '')
            : (target.getAttribute('data-section-id') || ''));
        upload.setAttribute('data-upload-folder', isSection ? '' : (target.getAttribute('data-folder-id') || ''));
        upload.setAttribute('data-upload-name', isSection
            ? ('раздел ' + (target.getAttribute('data-section-code') || ''))
            : ('папку ' + (target.getAttribute('data-folder-name') || '')));
        upload.addEventListener('click', function () {
            startTreeUpload(upload);
            closeTreeContextMenu();
        });
        menu.appendChild(upload);

        menu.addEventListener('click', function (event) {
            if (event.target.closest('.dropdown-item')) {
                window.setTimeout(closeTreeContextMenu, 0);
            }
        });

        if (event.clientX || event.clientY) {
            menu.style.left = Math.min(event.clientX, window.innerWidth - 240) + 'px';
            menu.style.top = Math.min(event.clientY, window.innerHeight - 220) + 'px';
        }
        document.body.appendChild(menu);
        treeContextMenu = menu;
    }

    function initTreeContextMenu() {
        document.addEventListener('contextmenu', function (event) {
            var target = event.target.closest('[data-tree-context]');
            if (!target) {
                return;
            }
            event.preventDefault();
            showTreeContextMenu(event, target);
        });

        document.querySelectorAll('[data-tree-context]').forEach(function (target) {
            var timer = null;
            var startX = 0;
            var startY = 0;
            target.addEventListener('touchstart', function (event) {
                if (event.touches.length !== 1) {
                    return;
                }
                startX = event.touches[0].clientX;
                startY = event.touches[0].clientY;
                timer = window.setTimeout(function () {
                    var synthetic = {clientX: startX, clientY: startY};
                    showTreeContextMenu(synthetic, target);
                    timer = null;
                }, 600);
            }, {passive: true});
            target.addEventListener('touchmove', function (event) {
                if (!timer) {
                    return;
                }
                var touch = event.touches[0];
                if (Math.abs(touch.clientX - startX) > 8 || Math.abs(touch.clientY - startY) > 8) {
                    window.clearTimeout(timer);
                    timer = null;
                }
            }, {passive: true});
            target.addEventListener('touchend', function () {
                if (timer) {
                    window.clearTimeout(timer);
                    timer = null;
                }
            });
        });

        document.addEventListener('click', function (event) {
            if (treeContextMenu
                    && !treeContextMenu.contains(event.target)
                    && !event.target.closest('[data-folder-kebab]')) {
                closeTreeContextMenu();
            }
        });
        // Спринт 6: Escape закрывает контекстное меню
        document.addEventListener('keydown', function (event) {
            if (event.key === 'Escape' && treeContextMenu) {
                closeTreeContextMenu();
            }
        });
        // Спринт 6: видимая кнопка меню папки — клавиатура и тач,
        // больше не единственный правый клик
        document.addEventListener('click', function (event) {
            var kebab = event.target.closest('[data-folder-kebab]');
            if (!kebab) {
                return;
            }
            event.preventDefault();
            event.stopPropagation();
            var row = kebab.closest('[data-tree-context]');
            if (!row) {
                return;
            }
            var rect = kebab.getBoundingClientRect();
            var synthetic = {
                clientX: rect.left + rect.width / 2,
                clientY: rect.bottom + 4,
            };
            showTreeContextMenu(synthetic, row);
        });
        window.addEventListener('scroll', closeTreeContextMenu, true);
        window.addEventListener('resize', closeTreeContextMenu);
    }

    function initContextMenus() {
        // Один делегированный обработчик: работает и для старых папок,
        // и для папок/строк, появившихся после HTMX-обновления.
        document.addEventListener('contextmenu', function (event) {
            var folderRow = event.target.closest('[data-folder-row], .folder-row');
            if (!folderRow) {
                var folderNode = event.target.closest('[data-folder-id]');
                if (folderNode) {
                    folderRow = folderNode.matches('[data-folder-row], .folder-row')
                        ? folderNode
                        : folderNode.querySelector('[data-folder-row], .folder-row');
                }
            }
            if (folderRow) {
                var button = folderRow.querySelector('[data-folder-menu], .folder-menu-btn');
                if (button && window.bootstrap) {
                    event.preventDefault();
                    event.stopPropagation();
                    closeDocumentMenu();
                    hideBootstrapDropdowns(button);
                    window.bootstrap.Dropdown.getOrCreateInstance(button).show();
                    return;
                }
            }

            var documentRow = event.target.closest(
                '#documentsTable tbody tr[data-document-id]'
            );
            if (!documentRow) {
                return;
            }
            event.preventDefault();
            event.stopPropagation();
            hideBootstrapDropdowns(null);
            openDocumentMenu(documentRow, event.clientX, event.clientY);
        });

        document.addEventListener('click', function (event) {
            // Видимый кебаб строки — тот же #docRowMenu, что и по правому
            // клику; нужен для тач-устройств, где contextmenu недоступен.
            var kebab = event.target.closest('[data-doc-kebab]');
            if (kebab) {
                event.preventDefault();
                event.stopPropagation();
                var kebabRow = kebab.closest('#documentsTable tbody tr[data-document-id]');
                if (!kebabRow) {
                    return;
                }
                hideBootstrapDropdowns(null);
                var rect = kebab.getBoundingClientRect();
                openDocumentMenu(kebabRow, rect.right, rect.bottom + 4);
                return;
            }

            var menu = document.getElementById('docRowMenu');
            if (!menu) {
                return;
            }
            var actionButton = event.target.closest('#docRowMenu [data-doc-action]');
            if (actionButton) {
                event.preventDefault();
                runDocumentMenuAction(actionButton.dataset.docAction, menu);
                return;
            }
            if (!event.target.closest('#docRowMenu')) {
                closeDocumentMenu();
            }
        });

        document.addEventListener('keydown', function (event) {
            if (event.key === 'Escape') {
                closeDocumentMenu();
            }
        });

        window.addEventListener('scroll', closeDocumentMenu, true);

        var moveForm = document.getElementById('documentMoveForm');
        if (moveForm) {
            moveForm.addEventListener('submit', function (event) {
                event.preventDefault();
                var root = panel();
                var documentId = document.getElementById('documentMoveId');
                var targetFolder = document.getElementById('documentMoveFolder');
                var allowInput = document.getElementById('documentMoveAllowSection');
                var modalElement = document.getElementById('documentMoveModal');
                if (!root || !documentId || !documentId.value) {
                    return;
                }
                var allowSectionChange = allowInput && allowInput.value === '1';
                if (allowSectionChange) {
                    if (!targetFolder || !targetFolder.value) {
                        showDndToast('Выберите раздел и папку для переноса', true);
                        return;
                    }
                    if (!window.confirm(
                        'Вы уверены, что хотите перенести документ в другой раздел? '
                        + 'Это изменит его марку.'
                    )) {
                        return;
                    }
                }
                var body = new FormData();
                if (targetFolder && targetFolder.value) {
                    body.append('folder_id', targetFolder.value);
                }
                if (allowInput) {
                    body.append('allow_section_change', allowInput.value);
                }
                if (modalElement && window.bootstrap) {
                    window.bootstrap.Modal.getOrCreateInstance(modalElement).hide();
                }
                postMoveRequest(
                    apiUrl(root.dataset.moveUrlTemplate, documentId.value),
                    body,
                    function () {
                        return 'Документ перемещён';
                    }
                );
            });
        }
    }

    /* ---------- Спринт 8: видимый фильтр-бар ----------
       Колоночные воронки (.th-filter) убраны: непонятно, когда отфильтровано.
       Теперь — выпадающие фильтры над таблицей + чипы активных условий. */

    function refreshFilters() {
        var form = document.getElementById('filtersForm');
        if (!form) {
            return;
        }
        if (window.htmx) {
            window.htmx.trigger(form, 'submit');
        } else {
            form.submit();
        }
    }

    function initFilterBar() {
        var form = document.getElementById('filtersForm');
        if (!form || form.dataset.filterReady === '1') {
            return;
        }
        form.dataset.filterReady = '1';
        var timer = null;

        function submitNow() {
            if (timer) {
                window.clearTimeout(timer);
                timer = null;
            }
            refreshFilters();
        }

        // Селекты применяются сразу, текст — с задержкой 350 мс.
        form.addEventListener('change', function (event) {
            if (event.target && event.target.matches('select')) {
                submitNow();
            }
        });
        form.addEventListener('input', function (event) {
            if (
                !event.target ||
                !event.target.matches('input[type="search"], input[type="text"]')
            ) {
                return;
            }
            if (timer) {
                window.clearTimeout(timer);
            }
            timer = window.setTimeout(refreshFilters, 350);
        });
        form.addEventListener('keydown', function (event) {
            if (event.key === 'Enter' && event.target.matches('input')) {
                event.preventDefault();
                submitNow();
            }
        });

        // Чипы активных фильтров и «Сбросить всё» живут вне формы
        // (HTMX пересобирает панель — вешаем делегированно).
        document.addEventListener('click', function (event) {
            var chip = event.target.closest('[data-filter-chip-clear]');
            if (chip) {
                event.preventDefault();
                var name = chip.getAttribute('data-filter-chip-clear');
                var field = form.elements[name];
                if (field && field.value !== undefined) {
                    field.value = '';
                }
                submitNow();
                return;
            }
            var reset = event.target.closest('[data-filter-reset]');
            if (reset) {
                event.preventDefault();
                form.reset();
                form.querySelectorAll(
                    'select, input[type="search"], input[type="text"]'
                ).forEach(function (el) {
                    el.value = '';
                });
                var zoneInput = form.querySelector('[data-role="zone-input"]');
                if (zoneInput) {
                    zoneInput.value = '';
                }
                submitNow();
            }
        });
    }

    function initDocumentsPanel() {
        var table = documentsTable();
        if (table) {
            table.querySelectorAll('tbody a').forEach(function (link) {
                link.setAttribute('draggable', 'false');
            });
        }
        if (!shareButtonHandlerBound) {
            shareButtonHandlerBound = true;
            document.addEventListener('click', function (event) {
                var button = event.target.closest('.doc-share-btn');
                if (!button) {
                    return;
                }
                event.preventDefault();
                var shareUrl = button.getAttribute('data-share-url');
                if (!shareUrl) {
                    return;
                }
                requestShareLink(shareUrl)
                    .then(function (data) {
                        return copyText(data.url).then(function () {
                            var row = button.closest('tr[data-document-id]');
                            if (row) {
                                row.dataset.shareActive = '1';
                            }
                            showShareLinkCopied(data);
                        });
                    })
                    .catch(function (error) {
                        showDndToast(error.message, true);
                    });
            });
        }
        initColumnOrder();
        initFilterBar();
        updateBulkBar();
        updateUploadTarget();
        highlightNewRow();
    }

    function initHtmx() {
        document.body.addEventListener('htmx:afterSwap', function (event) {
            if (document.getElementById('documentsPanel')) {
                initDocumentsPanel();
            }
        });
        document.body.addEventListener('htmx:beforeSwap', function (event) {
            if (event.detail && event.detail.target &&
                    event.detail.target.id === 'documentsPanel') {
                showDropOverlay(false);
            }
        });
        document.body.addEventListener('htmx:afterRequest', function (event) {
            if (event.detail && event.detail.target &&
                    event.detail.target.id === 'documentsPanel') {
                updateBulkBar();
            }
        });
        // Спринт 6: сетевые и серверные ошибки HTMX больше не молчат
        document.body.addEventListener('htmx:responseError', function (event) {
            var status = event.detail && event.detail.xhr
                ? event.detail.xhr.status : '';
            showToast('Ошибка сервера' + (status ? ' (' + status + ')' : '')
                + ' — попробуйте ещё раз');
        });
        document.body.addEventListener('htmx:sendError', function () {
            showToast('Сеть недоступна — проверьте подключение');
        });
    }

    /* ---------- Волна 3: зоны ISO 19650 (сегмент-контрол + workflow) ---------- */

    function initZoneWorkflow() {
        var panel = document.getElementById('documentsPanel');
        if (!panel) {
            return;
        }

        // Клик по чипу зоны: подставить zone в скрытый input формы фильтров
        // и отправить её через htmx — фильтры раздела/типа/поиска сохраняются.
        document.addEventListener('click', function (event) {
            var chip = event.target.closest('[data-role="zone-chip"]');
            if (chip) {
                event.preventDefault();
                var form = document.getElementById('filtersForm');
                var input = form && form.querySelector('[data-role="zone-input"]');
                if (form && input) {
                    input.value = chip.getAttribute('data-zone') || '';
                    if (window.htmx) {
                        window.htmx.trigger(form, 'submit');
                    } else {
                        form.submit();
                    }
                }
                return;
            }

            var btn = event.target.closest('[data-workflow-action]');
            if (!btn) {
                return;
            }
            event.preventDefault();
            applyWorkflowAction(btn);
        });
    }

    function applyWorkflowAction(btn) {
        var action = btn.getAttribute('data-workflow-action');
        var url = btn.getAttribute('data-workflow-url');
        if (!action || !url || btn.dataset.busy === '1') {
            return;
        }
        btn.dataset.busy = '1';
        btn.classList.add('is-busy');

        var body = new URLSearchParams();
        body.set('action', action);

        fetch(url, {
            method: 'POST',
            headers: {
                'X-CSRFToken': csrfToken(),
                'X-Requested-With': 'XMLHttpRequest'
            },
            body: body
        })
            .then(function (response) {
                return response.json().then(function (data) {
                    return { ok: response.ok, data: data };
                });
            })
            .then(function (result) {
                if (!result.ok || result.data.status !== 'ok') {
                    showToast(result.data && result.data.error
                        ? result.data.error
                        : 'Не удалось выполнить действие');
                    return;
                }
                updateDocumentRow(result.data);
                updateDocumentCard(result.data);
                updateZoneCounts(result.data.zone_code);
            })
            .catch(function () {
                showToast('Сеть недоступна — попробуйте ещё раз');
            })
            .finally(function () {
                delete btn.dataset.busy;
                btn.classList.remove('is-busy');
            });
    }

    function renderWorkflowButtons(cell, actions, documentId, withKebab) {
        if (!cell) {
            return;
        }
        var kebab = withKebab
            ? '<button type="button" class="doc-kebab" data-doc-kebab ' +
              'title="Действия с документом" aria-label="Действия с документом">' +
              '<i class="bi bi-three-dots-vertical" aria-hidden="true"></i></button>'
            : '';
        if (!actions || !actions.length) {
            cell.innerHTML = withKebab
                ? '<span class="doc-actions">' + kebab + '</span>'
                : '<span class="text-muted">—</span>';
            return;
        }
        var buttons = actions.map(function (item) {
            var url = item.url || urlForWorkflow(documentId);
            return '<button type="button" ' +
                'class="wf-btn wf-btn-text btn btn-sm btn-outline-secondary me-1 mb-1" ' +
                'data-workflow-action="' + escapeHtml(item.code) + '" ' +
                'data-workflow-url="' + escapeHtml(url) + '" ' +
                'title="' + escapeHtml(item.label) + '" ' +
                'aria-label="' + escapeHtml(item.label) + '">' +
                escapeHtml(item.label) + '</button>';
        });
        var buttonGroup = '<span class="wf-actions" data-role="workflow-actions">' +
            buttons.join('') + '</span>';
        cell.innerHTML = withKebab
            ? '<span class="doc-actions">' + buttonGroup + kebab + '</span>'
            : buttonGroup;
    }

    function updateDocumentCard(data) {
        var card = document.querySelector('[data-viewer-actions]');
        if (!card) {
            return;
        }
        var suitability = document.querySelector('[data-viewer-chip="suitability"]');
        if (suitability) {
            suitability.textContent = data.suitability_display || '';
            suitability.title = data.suitability_display || '';
        }
        var internal = document.querySelector('[data-viewer-chip="internal"]');
        if (internal) {
            internal.textContent = data.internal_display || '';
            internal.title = data.internal_display || '';
        }
        renderWorkflowButtons(card, data.actions, data.document_id, false);
    }

    function updateDocumentRow(data) {
        var row = document.querySelector(
            'tr[data-document-id="' + data.document_id + '"]'
        );
        if (!row) {
            return;
        }
        if (data.zone_code) {
            row.dataset.zone = data.zone_code;
            row.dataset.zoneName = data.zone_name || '';
        }
        var zoneCell = row.querySelector('[data-column="zone"]');
        if (zoneCell) {
            var icons = {
                WIP: 'bi-pencil-square',
                SHARED: 'bi-people',
                PUBLISHED: 'bi-shield-check',
                ARCHIVE: 'bi-lock'
            };
            var colors = {
                WIP: 'text-primary',
                SHARED: 'text-warning',
                PUBLISHED: 'text-success',
                ARCHIVE: 'text-secondary'
            };
            zoneCell.innerHTML = data.zone_code
                ? '<i class="bi ' + (icons[data.zone_code] || 'bi-folder') + ' ' +
                  (colors[data.zone_code] || '') + ' me-1" aria-hidden="true"></i>' +
                  escapeHtml(data.zone_name || '')
                : '—';
        }

        var statusCell = row.querySelector('[data-column="status"]');
        if (statusCell) {
            var badge = STATUS_BADGE_CLASSES[data.status_code] || 'doc-badge-draft';
            statusCell.innerHTML = '<span class="doc-badge ' + badge + '">' +
                escapeHtml(data.status_display || '') + '</span>';
        }

        var suitabilityCell = row.querySelector('[data-column="suitability"]');
        if (suitabilityCell) {
            suitabilityCell.innerHTML = '<span class="doc-suitability" title="' +
                escapeHtml(data.suitability_display || '') + '">' +
                escapeHtml(data.suitability_display || '') + '</span>';
        }

        var internalCell = row.querySelector('[data-column="internal-status"]');
        if (internalCell) {
            internalCell.innerHTML = data.zone_code === 'WIP'
                ? '<span class="doc-internal-status" title="' +
                  escapeHtml(data.internal_display || '') + '">' +
                  escapeHtml(data.internal_display || '') + '</span>'
                : '—';
        }

        var issuesCell = row.querySelector('[data-column="issues"]');
        if (issuesCell) {
            var openIssues = Number(data.open_issues || 0);
            issuesCell.innerHTML = openIssues
                ? '<span class="badge bg-danger" title="Открытые замечания">' +
                  openIssues + '</span>'
                : '0';
        }

        var actionsCell = row.querySelector('[data-column="actions"]');
        if (actionsCell && data.actions) {
            renderWorkflowButtons(actionsCell, data.actions, data.document_id, true);
        }

        row.classList.remove('doc-row-flash');
        void row.offsetWidth; /* reflow — перезапуск анимации */
        row.classList.add('doc-row-flash');
        setTimeout(function () {
            row.classList.remove('doc-row-flash');
        }, 1600);
    }

    var STATUS_BADGE_CLASSES = {
        approved: 'doc-badge-approved',
        in_review: 'doc-badge-review',
        archived: 'doc-badge-archived',
        draft: 'doc-badge-draft'
    };

    function urlForWorkflow(documentId) {
        return '/documents/' + documentId + '/workflow/';
    }

    function updateZoneCounts(activeZone) {
        // Точные счётчики пересчитает сервер при следующем запросе панели;
        // здесь — мгновенный локальный сдвиг ±1 для обратной связи.
        var chips = document.querySelectorAll('[data-zone-count]');
        chips.forEach(function (el) {
            var zone = el.getAttribute('data-zone-count') || '';
            var value = parseInt(el.textContent, 10);
            if (isNaN(value)) {
                return;
            }
            if (zone === activeZone) {
                el.textContent = String(value + 1);
            }
        });
    }

    function escapeHtml(text) {
        var div = document.createElement('div');
        div.textContent = text == null ? '' : String(text);
        return div.innerHTML;
    }

    /* Спринт 6: русская плюрализация вместо «файл(ов)» */
    function pluralizeRu(count, one, few, many) {
        var mod100 = Math.abs(count) % 100;
        var mod10 = mod100 % 10;
        if (mod100 > 10 && mod100 < 20) {
            return many;
        }
        if (mod10 > 1 && mod10 < 5) {
            return few;
        }
        if (mod10 === 1) {
            return one;
        }
        return many;
    }

    var TOAST_TIMEOUT = null;

    function showToast(message) {
        var toast = document.getElementById('wfToast');
        if (!toast) {
            toast = document.createElement('div');
            toast.id = 'wfToast';
            toast.className = 'wf-toast';
            toast.setAttribute('role', 'status');
            document.body.appendChild(toast);
        }
        toast.textContent = message;
        toast.classList.add('is-visible');
        clearTimeout(TOAST_TIMEOUT);
        TOAST_TIMEOUT = setTimeout(function () {
            toast.classList.remove('is-visible');
        }, 3500);
    }

    function initFolderMove() {
        var modalElement = document.getElementById('folderMoveModal');
        var form = document.getElementById('folderMoveForm');
        var target = document.getElementById('folderMoveTarget');
        var folderIdInput = document.getElementById('folderMoveId');
        if (!modalElement || !form || !target || !folderIdInput) {
            return;
        }
        var moveUrl = '';
        var currentFolderId = '';
        var allFolderOptions = Array.prototype.slice.call(target.options)
            .filter(function (option) { return Boolean(option.value); })
            .map(function (option) { return option.cloneNode(true); });

        function rebuildFolderMoveOptions(folderId, allowSectionChange) {
            var currentOption = allFolderOptions.filter(function (option) {
                return (option.dataset.folderId || '') === folderId;
            })[0] || null;
            var currentMarkId = currentOption
                ? (currentOption.dataset.markId || '')
                : '';

            target.innerHTML = '';
            var placeholder = document.createElement('option');
            placeholder.value = '';
            placeholder.textContent = 'Выберите папку…';
            target.appendChild(placeholder);

            allFolderOptions.forEach(function (source) {
                var optionId = source.dataset.folderId || '';
                var optionMarkId = source.dataset.markId || '';
                var ancestors = (source.dataset.ancestorIds || '')
                    .split(',')
                    .filter(Boolean);
                var excluded = optionId === folderId ||
                    ancestors.indexOf(folderId) !== -1;
                var otherMark = !allowSectionChange
                    && currentMarkId
                    && optionMarkId !== currentMarkId;
                if (excluded || otherMark) {
                    return;
                }
                target.appendChild(source.cloneNode(true));
            });
            target.value = '';
        }

        function openFolderMoveModal(trigger, allowSectionChange) {
            moveUrl = trigger.getAttribute('data-folder-move-url') || '';
            currentFolderId = trigger.getAttribute('data-folder-id') || '';
            folderIdInput.value = currentFolderId;
            var allowInput = document.getElementById('folderMoveAllowSection');
            var title = document.getElementById('folderMoveTitle');
            var hint = document.getElementById('folderMoveHint');
            if (allowInput) {
                allowInput.value = allowSectionChange ? '1' : '0';
            }
            if (title) {
                title.textContent = allowSectionChange
                    ? 'Сменить раздел/марку'
                    : 'Переместить папку';
            }
            if (hint) {
                hint.classList.toggle('d-none', !allowSectionChange);
            }
            rebuildFolderMoveOptions(currentFolderId, allowSectionChange);
            if (window.bootstrap) {
                window.bootstrap.Modal.getOrCreateInstance(modalElement).show();
            }
        }

        document.addEventListener('click', function (event) {
            var changeTrigger = event.target.closest('[data-folder-change-section]');
            if (changeTrigger) {
                event.preventDefault();
                openFolderMoveModal(changeTrigger, true);
                return;
            }
            var trigger = event.target.closest('[data-folder-move]');
            if (!trigger) {
                return;
            }
            event.preventDefault();
            openFolderMoveModal(trigger, false);
        });

        form.addEventListener('submit', function (event) {
            event.preventDefault();
            if (!moveUrl || !folderIdInput.value || !target.value) {
                return;
            }
            var allowInput = document.getElementById('folderMoveAllowSection');
            var allowSectionChange = allowInput && allowInput.value === '1';
            if (allowSectionChange && !window.confirm(
                'Вы уверены, что хотите перенести папку в другой раздел? '
                + 'Это изменит её марку.'
            )) {
                return;
            }
            var body = new FormData();
            if (target.value.indexOf('section:') === 0) {
                body.append('section_id', target.value.slice('section:'.length));
            } else {
                body.append('parent_id', target.value.slice('folder:'.length));
            }
            if (allowInput) {
                body.append('allow_section_change', allowInput.value);
            }
            fetch(moveUrl, {
                method: 'POST',
                headers: {'X-CSRFToken': csrfToken()},
                body: body,
                credentials: 'same-origin'
            }).then(function (response) {
                return response.json().then(function (data) {
                    return {ok: response.ok, data: data};
                });
            }).then(function (result) {
                if (!result.ok || result.data.status !== 'ok') {
                    showDndToast(
                        (result.data && result.data.error) ||
                        'Не удалось переместить папку',
                        true
                    );
                    return;
                }
                window.location.reload();
            }).catch(function () {
                showDndToast('Не удалось переместить папку', true);
            });
        });
    }

    function initSectionAccordion() {
        document.querySelectorAll('[data-section-toggle]').forEach(function (button) {
            var sectionId = button.getAttribute('data-section-toggle');
            var content = document.querySelector(
                '[data-section-content="' + sectionId + '"]'
            );
            var storageKey = 'section-open-' + sectionId;
            var open = localStorage.getItem(storageKey) !== '0';

            function apply() {
                if (content) {
                    content.classList.toggle('d-none', !open);
                }
                button.setAttribute('aria-expanded', open ? 'true' : 'false');
                button.classList.toggle('collapsed', !open);
                button.title = open ? 'Свернуть раздел' : 'Развернуть раздел';
            }

            apply();
            button.addEventListener('click', function (event) {
                event.preventDefault();
                event.stopPropagation();
                open = !open;
                localStorage.setItem(storageKey, open ? '1' : '0');
                apply();
            });
        });
    }

    function updateGostForm(form) {
        if (!form) {
            return;
        }
        var preview = form.querySelector('[data-gost-preview]');
        if (!preview) {
            return;
        }
        var kind = form.getAttribute('data-gost-kind') || '';
        var base = form.getAttribute('data-gost-base') || '';
        var section = form.getAttribute('data-gost-section') || '';
        var parentPrefix = form.getAttribute('data-gost-parent') || '';
        var markInput = form.querySelector('[data-gost-mark]');
        var codeInput = form.querySelector('[data-gost-folder-code]');
        if (kind === 'section') {
            var mark = markInput ? markInput.value.trim() : '';
            preview.value = [base, mark].filter(Boolean).join('-');
        } else {
            var code = codeInput ? codeInput.value.trim() : '';
            var absolute = base && code.indexOf(base + '-') === 0;
            preview.value = absolute
                ? code
                : (parentPrefix
                    ? [parentPrefix, code].filter(Boolean).join('-')
                    : [base, section, code].filter(Boolean).join('-'));
        }
    }

    function initGostFields() {
        document.querySelectorAll('form[data-gost-kind]').forEach(updateGostForm);
    }

    document.addEventListener('input', function (event) {
        var markInput = event.target.closest('[data-gost-mark]');
        if (markInput) {
            markInput.value = markInput.value
                .toUpperCase()
                .replace(/[^А-ЯЁ0-9]/g, '')
                .slice(0, 3);
            updateGostForm(markInput.closest('form'));
            return;
        }
        var codeInput = event.target.closest('[data-gost-folder-code]');
        if (codeInput) {
            codeInput.value = codeInput.value
                .replace(/[^A-Za-zА-Яа-яЁё0-9._-]/g, '')
                .slice(0, 50);
            updateGostForm(codeInput.closest('form'));
        }
    });

    function initSectionRename() {
        var modalElement = document.getElementById('sectionRenameModal');
        var form = document.getElementById('sectionRenameForm');
        var nameInput = document.getElementById('sectionRenameName');
        var codeInput = document.getElementById('sectionRenameCode');
        if (!modalElement || !form || !nameInput || !codeInput) {
            return;
        }
        document.addEventListener('click', function (event) {
            var trigger = event.target.closest('[data-section-rename]');
            if (!trigger) {
                return;
            }
            event.preventDefault();
            form.action = trigger.getAttribute('data-section-url') || '';
            nameInput.value = trigger.getAttribute('data-section-name') || '';
            codeInput.value = trigger.getAttribute('data-section-code') || '';
            updateGostForm(form);
            if (window.bootstrap) {
                window.bootstrap.Modal.getOrCreateInstance(modalElement).show();
            }
        });
    }

    function initFolderReorder() {
        if (!window.Sortable) {
            return;
        }
        document.querySelectorAll('[data-folder-sortable]').forEach(function (list) {
            if (list.dataset.sortableReady === '1') {
                return;
            }
            list.dataset.sortableReady = '1';
            window.Sortable.create(list, {
                animation: 150,
                draggable: '.folder-node',
                filter: 'button, a, input, select, .dropdown-menu',
                preventOnFilter: false,
                onEnd: function () {
                    var ids = Array.from(list.children)
                        .filter(function (node) {
                            return node.classList.contains('folder-node');
                        })
                        .map(function (node) {
                            return node.getAttribute('data-folder-id');
                        })
                        .filter(Boolean);
                    var url = list.getAttribute('data-folder-reorder-url');
                    if (!url || !ids.length) {
                        return;
                    }
                    var body = new FormData();
                    ids.forEach(function (id) {
                        body.append('ids', id);
                    });
                    fetch(url, {
                        method: 'POST',
                        headers: {'X-CSRFToken': csrfToken()},
                        body: body,
                        credentials: 'same-origin'
                    }).then(function (response) {
                        if (!response.ok) {
                            throw new Error('reorder');
                        }
                        window.location.reload();
                    }).catch(function () {
                        showDndToast('Не удалось сохранить порядок папок', true);
                    });
                }
            });
        });
    }

    function init() {
        initSidebar();
        initBulkSelection();
        initUpload();
        initDocumentDragAndDrop();
        initContextMenus();
        initTreeContextMenu();
        initDocumentsPanel();
        initZoneWorkflow();
        initFolderMove();
        initSectionRename();
        initSectionAccordion();
        initGostFields();
        document.body.addEventListener('htmx:afterSwap', initGostFields);
        initFolderReorder();
        initHtmx();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
