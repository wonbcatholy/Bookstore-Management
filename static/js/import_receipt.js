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

    function initImportLinesEditor(editor) {
        var prefix = editor.getAttribute("data-prefix") || "lines";
        var totalFormsInput = editor.querySelector('input[name="' + prefix + '-TOTAL_FORMS"]');
        var tbody = editor.querySelector("[data-import-lines-body]");
        var template = editor.querySelector("[data-import-line-template]");
        var addButton = editor.querySelector("[data-add-import-line]");
        var grandTotalCell = editor.querySelector("[data-import-grand-total]");

        if (!totalFormsInput || !tbody) {
            return;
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
        }

        var PREFIX_ATTRS = ["name", "id", "for", "aria-describedby"];

        function cloneRowWithIndex(indexText) {
            var fragment = template.content.cloneNode(true);
            var nodes = fragment.querySelectorAll("*");
            for (var i = 0; i < nodes.length; i += 1) {
                var node = nodes[i];
                for (var j = 0; j < PREFIX_ATTRS.length; j += 1) {
                    var attr = PREFIX_ATTRS[j];
                    var val = node.getAttribute(attr);
                    if (val && val.indexOf("__prefix__") !== -1) {
                        node.setAttribute(attr, val.replace(/__prefix__/g, indexText));
                    }
                }
            }
            return fragment.querySelector("[data-import-line-row]");
        }

        if (addButton && template) {
            addButton.addEventListener("click", function () {
                var nextIndex = parseInt(totalFormsInput.value, 10);
                if (isNaN(nextIndex) || nextIndex < 0) {
                    nextIndex = 0;
                }
                var newRow = cloneRowWithIndex(String(nextIndex));
                if (!newRow) {
                    return;
                }
                tbody.appendChild(newRow);
                totalFormsInput.value = String(nextIndex + 1);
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
