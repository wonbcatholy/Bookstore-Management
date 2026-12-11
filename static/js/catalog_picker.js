(function () {
    "use strict";

    var uidCounter = 0;
    var pickers = [];

    function nextUid() {
        uidCounter += 1;
        return uidCounter;
    }

    function normalizeSearchText(value) {
        return String(value || "")
            .normalize("NFD")
            .replace(/[\u0300-\u036f]/g, "")
            .replace(/\u0111/g, "d")
            .replace(/\u0110/g, "d")
            .toLowerCase()
            .trim()
            .replace(/\s+/g, " ");
    }

    function readOptionsFromSelect(select) {
        var list = [];
        for (var i = 0; i < select.options.length; i += 1) {
            var opt = select.options[i];
            if (!opt.value) {
                continue;
            }
            list.push({
                value: opt.value,
                label: opt.text,
                normalized: normalizeSearchText(opt.text),
                isInactive: opt.getAttribute("data-inactive") === "true",
            });
        }
        return list;
    }

    function findOptionByValue(rowState, value) {
        if (!value) {
            return null;
        }
        for (var i = 0; i < rowState.options.length; i += 1) {
            if (rowState.options[i].value === value) {
                return rowState.options[i];
            }
        }
        return null;
    }

    function getSelectedCounts(pickerState) {
        var counts = Object.create(null);
        for (var i = 0; i < pickerState.rows.length; i += 1) {
            var val = pickerState.rows[i].select.value;
            if (val) {
                counts[val] = (counts[val] || 0) + 1;
            }
        }
        return counts;
    }

    function updateClearButton(rowState) {
        var hasContent = Boolean(rowState.input.value || rowState.select.value);
        rowState.clearBtn.hidden = !hasContent;
    }

    function syncInputFromSelect(rowState) {
        var selected = findOptionByValue(rowState, rowState.select.value);
        rowState.committedValue = selected ? selected.value : "";
        rowState.input.value = selected ? selected.label : "";
        updateClearButton(rowState);
    }

    function updateRowDescribedBy(pickerState, rowState, index, hasError) {
        var ids = [];
        if (index === 0 && pickerState.fieldDescribedBy) {
            ids.push(pickerState.fieldDescribedBy);
        }
        if (hasError && rowState.errorEl.id) {
            ids.push(rowState.errorEl.id);
        }
        if (ids.length > 0) {
            rowState.input.setAttribute("aria-describedby", ids.join(" "));
        } else {
            rowState.input.removeAttribute("aria-describedby");
        }
    }

    function findFirstEnabledIndex(rendered) {
        for (var i = 0; i < rendered.length; i += 1) {
            if (!rendered[i].disabled) {
                return i;
            }
        }
        return -1;
    }

    function findNextEnabledIndex(rendered, startIndex, delta) {
        var total = rendered.length;
        if (total === 0) {
            return -1;
        }
        var index = startIndex;
        for (var step = 0; step < total; step += 1) {
            if (index < 0) {
                index = delta > 0 ? 0 : total - 1;
            } else {
                index = (index + delta + total) % total;
            }
            if (!rendered[index].disabled) {
                return index;
            }
        }
        return -1;
    }

    function setActiveIndex(rowState, nextIndex, shouldScroll) {
        var items = rowState.listbox.querySelectorAll('[role="option"]');
        for (var i = 0; i < items.length; i += 1) {
            items[i].classList.remove("is-active");
        }
        rowState.activeIndex = nextIndex;
        if (nextIndex >= 0 && nextIndex < items.length) {
            var activeEl = items[nextIndex];
            activeEl.classList.add("is-active");
            rowState.input.setAttribute("aria-activedescendant", activeEl.id);
            if (shouldScroll && typeof activeEl.scrollIntoView === "function") {
                activeEl.scrollIntoView({ block: "nearest" });
            }
        } else {
            rowState.input.removeAttribute("aria-activedescendant");
        }
    }

    function renderListbox(pickerState, rowState, showAllWhenMatched) {
        var counts = getSelectedCounts(pickerState);
        var currentVal = rowState.select.value;
        var currentOpt = findOptionByValue(rowState, currentVal);
        var rawInput = rowState.input.value;
        var query =
            showAllWhenMatched && currentOpt && rawInput === currentOpt.label
                ? ""
                : normalizeSearchText(rawInput);

        var rendered = [];
        for (var i = 0; i < rowState.options.length; i += 1) {
            var opt = rowState.options[i];
            if (opt.isInactive && opt.value !== rowState.committedValue && opt.value !== currentVal) {
                continue;
            }
            if (query && opt.normalized.indexOf(query) === -1) {
                continue;
            }
            var chosenElsewhere = opt.value !== currentVal && (counts[opt.value] || 0) > 0;
            rendered.push({
                option: opt,
                selected: opt.value === currentVal,
                disabled: chosenElsewhere,
            });
        }

        rowState.rendered = rendered;
        rowState.listbox.textContent = "";

        if (rendered.length === 0) {
            var emptyItem = document.createElement("li");
            emptyItem.className = "catalog-combobox__empty";
            emptyItem.setAttribute("role", "presentation");
            emptyItem.textContent = pickerState.noResultsLabel;
            rowState.listbox.appendChild(emptyItem);
            rowState.activeIndex = -1;
            rowState.input.removeAttribute("aria-activedescendant");
            return;
        }

        var selectedIdx = -1;
        for (var j = 0; j < rendered.length; j += 1) {
            var entry = rendered[j];
            var li = document.createElement("li");
            li.id = pickerState.baseId + "_opt_" + rowState.uid + "_" + j;
            li.className = "catalog-combobox__option";
            li.setAttribute("role", "option");
            li.setAttribute("data-option-index", String(j));
            li.setAttribute("aria-selected", entry.selected ? "true" : "false");
            if (entry.selected) {
                li.classList.add("is-selected");
                if (!entry.disabled) {
                    selectedIdx = j;
                }
            }
            if (entry.disabled) {
                li.classList.add("is-disabled");
                li.setAttribute("aria-disabled", "true");
                li.textContent = entry.option.label + " — đã chọn";
            } else {
                li.textContent = entry.option.label;
            }
            rowState.listbox.appendChild(li);
        }

        var initialIdx = selectedIdx >= 0 ? selectedIdx : findFirstEnabledIndex(rendered);
        setActiveIndex(rowState, initialIdx, false);
    }

    function openListbox(pickerState, rowState, showAllWhenMatched) {
        for (var i = 0; i < pickers.length; i += 1) {
            var otherPicker = pickers[i];
            for (var j = 0; j < otherPicker.rows.length; j += 1) {
                var otherRow = otherPicker.rows[j];
                if (otherRow !== rowState && otherRow.isOpen) {
                    reconcileRow(otherPicker, otherRow);
                }
            }
        }
        renderListbox(pickerState, rowState, showAllWhenMatched);
        rowState.isOpen = true;
        rowState.listbox.hidden = false;
        rowState.input.setAttribute("aria-expanded", "true");
    }

    function closeListbox(rowState) {
        rowState.isOpen = false;
        rowState.listbox.hidden = true;
        rowState.activeIndex = -1;
        rowState.input.setAttribute("aria-expanded", "false");
        rowState.input.removeAttribute("aria-activedescendant");
    }

    function selectOption(pickerState, rowState, option) {
        var counts = getSelectedCounts(pickerState);
        if (option.value !== rowState.select.value && (counts[option.value] || 0) > 0) {
            return;
        }
        rowState.select.value = option.value;
        rowState.committedValue = option.value;
        rowState.input.value = option.label;
        updateClearButton(rowState);
        closeListbox(rowState);
        syncPickerState(pickerState);
    }

    function clearSelection(pickerState, rowState, keepOpen) {
        rowState.select.value = "";
        rowState.committedValue = "";
        rowState.input.value = "";
        updateClearButton(rowState);
        syncPickerState(pickerState);
        if (keepOpen) {
            openListbox(pickerState, rowState, false);
            rowState.input.focus();
        }
    }

    function reconcileRow(pickerState, rowState) {
        var trimmed = rowState.input.value.trim();
        if (!trimmed) {
            rowState.select.value = "";
            rowState.committedValue = "";
            rowState.input.value = "";
        } else if (!rowState.select.value) {
            var normalized = normalizeSearchText(trimmed);
            var counts = getSelectedCounts(pickerState);
            var exactMatches = [];
            for (var i = 0; i < rowState.options.length; i += 1) {
                var opt = rowState.options[i];
                if (opt.isInactive && opt.value !== rowState.committedValue) {
                    continue;
                }
                if (opt.normalized === normalized && (counts[opt.value] || 0) === 0) {
                    exactMatches.push(opt);
                }
            }
            if (exactMatches.length === 1) {
                rowState.select.value = exactMatches[0].value;
                rowState.committedValue = exactMatches[0].value;
                rowState.input.value = exactMatches[0].label;
            } else {
                var fallback = findOptionByValue(rowState, rowState.committedValue);
                rowState.select.value = fallback ? fallback.value : "";
                rowState.committedValue = fallback ? fallback.value : "";
                rowState.input.value = fallback ? fallback.label : "";
            }
        } else {
            var current = findOptionByValue(rowState, rowState.select.value);
            rowState.committedValue = current ? current.value : "";
            rowState.input.value = current ? current.label : "";
        }
        updateClearButton(rowState);
        closeListbox(rowState);
        syncPickerState(pickerState);
    }

    function syncPickerState(pickerState) {
        var rows = pickerState.rows;
        var counts = getSelectedCounts(pickerState);
        var onlyOne = rows.length <= 1;
        var firstInvalidInput = null;

        for (var i = 0; i < rows.length; i += 1) {
            var rowState = rows[i];
            var position = i + 1;
            rowState.input.id = pickerState.baseId + "_" + i;
            rowState.select.id = pickerState.baseId + "_" + i + "_native";
            rowState.input.setAttribute(
                "aria-label",
                pickerState.itemLabel + " " + position
            );
            rowState.listbox.setAttribute(
                "aria-label",
                "Danh sách " + pickerState.itemLabel.toLowerCase() + " " + position
            );
            rowState.removeBtn.setAttribute(
                "aria-label",
                pickerState.removeLabel + " " + position
            );
            rowState.removeBtn.disabled = onlyOne;
            rowState.removeBtn.hidden = onlyOne;

            var val = rowState.select.value;
            var isDuplicate = Boolean(val && counts[val] > 1);
            if (isDuplicate) {
                var opt = findOptionByValue(rowState, val);
                var label = opt ? opt.label : val;
                rowState.errorEl.textContent = pickerState.duplicateMessage.replace(
                    "{name}",
                    label
                );
                rowState.errorEl.hidden = false;
                rowState.el.classList.add("catalog-picker__row--error");
                rowState.input.setAttribute("aria-invalid", "true");
                if (!firstInvalidInput) {
                    firstInvalidInput = rowState.input;
                }
            } else {
                rowState.errorEl.textContent = "";
                rowState.errorEl.hidden = true;
                rowState.el.classList.remove("catalog-picker__row--error");
                rowState.input.removeAttribute("aria-invalid");
            }
            updateRowDescribedBy(pickerState, rowState, i, isDuplicate);

            if (rowState.isOpen) {
                renderListbox(pickerState, rowState, false);
            }
        }

        return firstInvalidInput;
    }

    function enhanceRow(pickerState, rowEl) {
        var controlEl = rowEl.querySelector("[data-picker-control]");
        var selectEl = rowEl.querySelector("[data-picker-select]");
        var removeBtn = rowEl.querySelector("[data-picker-remove]");
        var errorEl = rowEl.querySelector("[data-picker-row-error]");
        var uid = nextUid();
        var listboxId = pickerState.baseId + "_listbox_" + uid;
        errorEl.id = pickerState.baseId + "_row_error_" + uid;

        if (!pickerState.fieldDescribedBy && selectEl.hasAttribute("aria-describedby")) {
            pickerState.fieldDescribedBy = selectEl.getAttribute("aria-describedby") || "";
        }
        selectEl.removeAttribute("aria-describedby");
        selectEl.classList.add("sr-only");
        selectEl.setAttribute("tabindex", "-1");
        selectEl.setAttribute("aria-hidden", "true");

        var combobox = document.createElement("div");
        combobox.className = "catalog-combobox";

        var input = document.createElement("input");
        input.type = "text";
        input.className = "catalog-combobox__input";
        input.placeholder = pickerState.placeholder;
        input.setAttribute("role", "combobox");
        input.setAttribute("autocomplete", "off");
        input.setAttribute("aria-autocomplete", "list");
        input.setAttribute("aria-expanded", "false");
        input.setAttribute("aria-controls", listboxId);

        var clearBtn = document.createElement("button");
        clearBtn.type = "button";
        clearBtn.className = "catalog-combobox__clear";
        clearBtn.setAttribute("tabindex", "-1");
        clearBtn.setAttribute("aria-label", "Xóa lựa chọn");
        clearBtn.textContent = "\u00d7";
        clearBtn.hidden = true;

        var listbox = document.createElement("ul");
        listbox.id = listboxId;
        listbox.className = "catalog-combobox__listbox";
        listbox.setAttribute("role", "listbox");
        listbox.hidden = true;

        combobox.appendChild(input);
        combobox.appendChild(clearBtn);
        combobox.appendChild(listbox);
        controlEl.appendChild(combobox);

        var rowState = {
            uid: uid,
            el: rowEl,
            combobox: combobox,
            select: selectEl,
            input: input,
            clearBtn: clearBtn,
            listbox: listbox,
            removeBtn: removeBtn,
            errorEl: errorEl,
            options: readOptionsFromSelect(selectEl),
            rendered: [],
            committedValue: "",
            isOpen: false,
            activeIndex: -1,
            suppressNextFocusOpen: false,
        };

        syncInputFromSelect(rowState);

        input.addEventListener("focus", function () {
            if (rowState.suppressNextFocusOpen) {
                rowState.suppressNextFocusOpen = false;
                return;
            }
            if (!rowState.isOpen) {
                openListbox(pickerState, rowState, true);
            }
        });

        input.addEventListener("click", function () {
            if (!rowState.isOpen) {
                openListbox(pickerState, rowState, true);
            }
        });

        input.addEventListener("input", function () {
            var currentOpt = findOptionByValue(rowState, rowState.select.value);
            if (!currentOpt || input.value !== currentOpt.label) {
                rowState.select.value = "";
            }
            if (!input.value.trim()) {
                rowState.committedValue = "";
            }
            updateClearButton(rowState);
            syncPickerState(pickerState);
            openListbox(pickerState, rowState, false);
        });

        input.addEventListener("keydown", function (event) {
            if (event.key === "ArrowDown") {
                event.preventDefault();
                if (!rowState.isOpen) {
                    openListbox(pickerState, rowState, true);
                    return;
                }
                var nextIdx = findNextEnabledIndex(rowState.rendered, rowState.activeIndex, 1);
                setActiveIndex(rowState, nextIdx, true);
                return;
            }
            if (event.key === "ArrowUp") {
                event.preventDefault();
                if (!rowState.isOpen) {
                    openListbox(pickerState, rowState, true);
                    var lastIdx = findNextEnabledIndex(rowState.rendered, -1, -1);
                    setActiveIndex(rowState, lastIdx, true);
                    return;
                }
                var prevIdx = findNextEnabledIndex(rowState.rendered, rowState.activeIndex, -1);
                setActiveIndex(rowState, prevIdx, true);
                return;
            }
            if (event.key === "Enter" && rowState.isOpen) {
                event.preventDefault();
                var chosen =
                    rowState.activeIndex >= 0 ? rowState.rendered[rowState.activeIndex] : null;
                if (chosen && !chosen.disabled) {
                    selectOption(pickerState, rowState, chosen.option);
                }
                return;
            }
            if (event.key === "Escape" && rowState.isOpen) {
                event.preventDefault();
                var prevOpt = findOptionByValue(rowState, rowState.committedValue);
                rowState.select.value = prevOpt ? prevOpt.value : "";
                rowState.input.value = prevOpt ? prevOpt.label : "";
                updateClearButton(rowState);
                closeListbox(rowState);
                syncPickerState(pickerState);
                return;
            }
            if (event.key === "Tab" && rowState.isOpen) {
                reconcileRow(pickerState, rowState);
            }
        });

        combobox.addEventListener("focusout", function (event) {
            if (event.relatedTarget && combobox.contains(event.relatedTarget)) {
                return;
            }
            reconcileRow(pickerState, rowState);
        });

        clearBtn.addEventListener("mousedown", function (event) {
            event.preventDefault();
        });

        clearBtn.addEventListener("click", function () {
            clearSelection(pickerState, rowState, true);
        });

        listbox.addEventListener("mousedown", function (event) {
            if (event.target.closest('[role="option"]')) {
                event.preventDefault();
            }
        });

        listbox.addEventListener("click", function (event) {
            var itemEl = event.target.closest('[role="option"]');
            if (!itemEl || itemEl.getAttribute("aria-disabled") === "true") {
                return;
            }
            var idx = parseInt(itemEl.getAttribute("data-option-index"), 10);
            var entry = rowState.rendered[idx];
            if (entry && !entry.disabled) {
                selectOption(pickerState, rowState, entry.option);
                if (document.activeElement !== input) {
                    rowState.suppressNextFocusOpen = true;
                    input.focus();
                }
            }
        });

        selectEl.addEventListener("change", function () {
            syncInputFromSelect(rowState);
            syncPickerState(pickerState);
        });

        removeBtn.addEventListener("click", function () {
            if (pickerState.rows.length <= 1) {
                return;
            }
            var idx = pickerState.rows.indexOf(rowState);
            if (idx === -1) {
                return;
            }
            pickerState.rows.splice(idx, 1);
            rowEl.remove();
            syncPickerState(pickerState);
            var focusTarget = pickerState.rows[Math.max(0, idx - 1)];
            if (focusTarget) {
                focusTarget.input.focus();
            }
        });

        return rowState;
    }

    function bindFormSubmitGuard(form) {
        if (!form || form.getAttribute("data-catalog-picker-bound") === "true") {
            return;
        }
        form.setAttribute("data-catalog-picker-bound", "true");
        form.addEventListener("submit", function (event) {
            var firstInvalid = null;
            for (var i = 0; i < pickers.length; i += 1) {
                var pickerState = pickers[i];
                if (pickerState.root.closest("form") !== form) {
                    continue;
                }
                for (var j = 0; j < pickerState.rows.length; j += 1) {
                    reconcileRow(pickerState, pickerState.rows[j]);
                }
                var invalidInPicker = syncPickerState(pickerState);
                if (!firstInvalid && invalidInPicker) {
                    firstInvalid = invalidInPicker;
                }
            }
            if (firstInvalid) {
                event.preventDefault();
                firstInvalid.focus();
            }
        });
    }

    function initPicker(root) {
        var rowsContainer = root.querySelector("[data-picker-rows]");
        var addBtn = root.querySelector("[data-picker-add]");
        var templateEl = root.querySelector("[data-picker-template]");
        if (!rowsContainer || !addBtn || !templateEl) {
            return;
        }

        var pickerState = {
            root: root,
            rowsContainer: rowsContainer,
            addBtn: addBtn,
            templateEl: templateEl,
            baseId: root.getAttribute("data-base-id") || "",
            itemLabel: root.getAttribute("data-item-label") || "",
            placeholder: root.getAttribute("data-placeholder") || "",
            removeLabel: root.getAttribute("data-remove-label") || "Xóa dòng",
            duplicateMessage:
                root.getAttribute("data-duplicate-message") ||
                "Giá trị bị trùng: {name}.",
            noResultsLabel:
                root.getAttribute("data-no-results-label") || "Không tìm thấy",
            fieldDescribedBy: "",
            rows: [],
        };

        var initialRows = rowsContainer.querySelectorAll("[data-picker-row]");
        for (var i = 0; i < initialRows.length; i += 1) {
            pickerState.rows.push(enhanceRow(pickerState, initialRows[i]));
        }

        addBtn.hidden = false;
        addBtn.addEventListener("click", function () {
            var fragment = templateEl.content.cloneNode(true);
            var newRowEl = fragment.querySelector("[data-picker-row]");
            if (!newRowEl) {
                return;
            }
            rowsContainer.appendChild(fragment);
            var newRowState = enhanceRow(pickerState, newRowEl);
            pickerState.rows.push(newRowState);
            syncPickerState(pickerState);
            newRowState.input.focus();
        });

        pickers.push(pickerState);
        syncPickerState(pickerState);
        bindFormSubmitGuard(root.closest("form"));
    }

    document.addEventListener("mousedown", function (event) {
        for (var i = 0; i < pickers.length; i += 1) {
            var pickerState = pickers[i];
            for (var j = 0; j < pickerState.rows.length; j += 1) {
                var rowState = pickerState.rows[j];
                if (rowState.isOpen && !rowState.combobox.contains(event.target)) {
                    reconcileRow(pickerState, rowState);
                }
            }
        }
    });

    var nodes = document.querySelectorAll("[data-catalog-picker]");
    for (var i = 0; i < nodes.length; i += 1) {
        initPicker(nodes[i]);
    }
})();
