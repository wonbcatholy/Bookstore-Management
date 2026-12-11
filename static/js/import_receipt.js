(function () {
    "use strict";

    var UNSIGNED_INT_PATTERN = /^[0-9]+$/;

    function formatDigitsVnd(digits) {
        return digits.replace(/\B(?=(\d{3})+(?!\d))/g, ".") + " ₫";
    }

    function parseNonNegativeInt(rawValue) {
        var text = (rawValue || "").trim();
        if (!UNSIGNED_INT_PATTERN.test(text)) {
            return null;
        }
        if (typeof BigInt === "function") {
            return BigInt(text);
        }
        var parsed = parseInt(text, 10);
        return isNaN(parsed) ? null : parsed;
    }

    function computeRowTotal(row) {
        var qtyInput = row.querySelector("[data-line-quantity]");
        var priceInput = row.querySelector("[data-line-price]");
        var totalCell = row.querySelector("[data-line-total]");
        var zero = typeof BigInt === "function" ? BigInt(0) : 0;

        if (!qtyInput || !priceInput || !totalCell) {
            return zero;
        }

        var qty = parseNonNegativeInt(qtyInput.value);
        var price = parseNonNegativeInt(priceInput.value);
        if (qty === null || price === null || qty <= zero || price < zero) {
            totalCell.textContent = "0 ₫";
            return zero;
        }

        var lineTotal = qty * price;
        totalCell.textContent = formatDigitsVnd(lineTotal.toString());
        return lineTotal;
    }

    function escapeRegExp(value) {
        return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    }

    function initImportLinesEditor(editor) {
        var prefix = editor.getAttribute("data-prefix") || "lines";
        var rawMaxLines = parseInt(editor.getAttribute("data-max-lines") || "", 10);
        var maxLines = !isNaN(rawMaxLines) && rawMaxLines > 0 ? rawMaxLines : null;
        var totalFormsInput = editor.querySelector('input[name="' + prefix + '-TOTAL_FORMS"]');
        var tbody = editor.querySelector("[data-import-lines-body]");
        var template = editor.querySelector("[data-import-line-template]");
        var addButton = editor.querySelector("[data-add-import-line]");
        var maxLinesNotice = editor.querySelector("[data-import-max-lines-notice]");
        var grandTotalCell = editor.querySelector("[data-import-grand-total]");
        var indexPattern = new RegExp(escapeRegExp(prefix) + "-(?:[0-9]+|__prefix__)-", "g");

        if (!totalFormsInput || !tbody) {
            return;
        }

        var PREFIX_ATTRS = ["name", "id", "for", "aria-describedby"];

        function setRowIndex(root, index) {
            var replacement = prefix + "-" + String(index) + "-";
            var nodes = root.querySelectorAll("*");
            for (var i = 0; i < nodes.length; i += 1) {
                var node = nodes[i];
                for (var j = 0; j < PREFIX_ATTRS.length; j += 1) {
                    var attr = PREFIX_ATTRS[j];
                    var val = node.getAttribute(attr);
                    if (val) {
                        var updated = val.replace(indexPattern, replacement);
                        if (updated !== val) {
                            node.setAttribute(attr, updated);
                        }
                    }
                }
            }
        }

        function updateAddButtonState(rowCount) {
            var atLimit = maxLines !== null && rowCount >= maxLines;
            if (addButton) {
                addButton.disabled = atLimit;
            }
            if (maxLinesNotice) {
                maxLinesNotice.hidden = !atLimit;
            }
        }

        function reindexRows() {
            var rows = tbody.querySelectorAll("[data-import-line-row]");
            for (var i = 0; i < rows.length; i += 1) {
                setRowIndex(rows[i], i);
            }
            totalFormsInput.value = String(rows.length);
            updateAddButtonState(rows.length);
        }

        function recalculateAll() {
            var rows = tbody.querySelectorAll("[data-import-line-row]");
            var total = typeof BigInt === "function" ? BigInt(0) : 0;
            for (var i = 0; i < rows.length; i += 1) {
                total = total + computeRowTotal(rows[i]);
            }
            if (grandTotalCell) {
                grandTotalCell.textContent = formatDigitsVnd(total.toString());
            }
            updateAddButtonState(rows.length);
        }

        function cloneRowWithIndex(index) {
            var fragment = template.content.cloneNode(true);
            setRowIndex(fragment, index);
            return fragment.querySelector("[data-import-line-row]");
        }

        if (addButton && template) {
            addButton.addEventListener("click", function () {
                var currentRows = tbody.querySelectorAll("[data-import-line-row]");
                if (maxLines !== null && currentRows.length >= maxLines) {
                    updateAddButtonState(currentRows.length);
                    return;
                }
                var newRow = cloneRowWithIndex(currentRows.length);
                if (!newRow) {
                    return;
                }
                tbody.appendChild(newRow);
                reindexRows();
                recalculateAll();

                var bookSelect = newRow.querySelector("[data-line-book]");
                if (bookSelect) {
                    bookSelect.focus();
                }
            });
        }

        tbody.addEventListener("click", function (event) {
            var removeButton = event.target.closest("[data-remove-import-line]");
            if (!removeButton || !tbody.contains(removeButton)) {
                return;
            }
            var row = removeButton.closest("[data-import-line-row]");
            if (row) {
                row.remove();
                reindexRows();
                recalculateAll();
            }
        });

        tbody.addEventListener("input", function (event) {
            var target = event.target;
            if (!target) {
                return;
            }
            if (target.hasAttribute("data-line-quantity") || target.hasAttribute("data-line-price")) {
                recalculateAll();
            }
        });

        recalculateAll();
    }

    function initSingleSubmitForm(form) {
        var submitButton = form.querySelector("[data-single-submit-button]");
        if (!submitButton) {
            return;
        }

        form.addEventListener("submit", function (event) {
            if (form.dataset.submitting === "true") {
                event.preventDefault();
                return;
            }
            form.dataset.submitting = "true";
            if (!submitButton.dataset.originalLabel) {
                submitButton.dataset.originalLabel = submitButton.textContent;
            }
            submitButton.disabled = true;
            submitButton.textContent =
                submitButton.getAttribute("data-loading-label") || "Đang xử lý...";
        });

        window.addEventListener("pageshow", function (event) {
            if (!event.persisted || form.dataset.submitting !== "true") {
                return;
            }
            delete form.dataset.submitting;
            submitButton.disabled = false;
            if (submitButton.dataset.originalLabel) {
                submitButton.textContent = submitButton.dataset.originalLabel;
            }
        });
    }

    var editors = document.querySelectorAll("[data-import-lines-editor]");
    for (var i = 0; i < editors.length; i += 1) {
        initImportLinesEditor(editors[i]);
    }

    var singleSubmitForms = document.querySelectorAll("[data-single-submit-form]");
    for (var j = 0; j < singleSubmitForms.length; j += 1) {
        initSingleSubmitForm(singleSubmitForms[j]);
    }
})();
