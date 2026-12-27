(function () {
    "use strict";

    var DESKTOP_BREAKPOINT = "(min-width: 992px)";
    var FOCUSABLE_SELECTOR =
        'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

    var sidebar = document.getElementById("sidebar");
    var toggleBtn = document.querySelector("[data-sidebar-toggle]");
    var closeBtn = document.querySelector("[data-sidebar-close]");
    var overlay = document.querySelector("[data-sidebar-overlay]");
    var desktopMedia = window.matchMedia ? window.matchMedia(DESKTOP_BREAKPOINT) : null;

    function isDesktop() {
        return desktopMedia ? desktopMedia.matches : window.innerWidth >= 992;
    }

    function setInert(element, inert) {
        if ("inert" in element) {
            element.inert = inert;
        }
        if (inert) {
            element.setAttribute("inert", "");
        } else {
            element.removeAttribute("inert");
        }
    }

    function getFocusableElements(container) {
        var nodes = container.querySelectorAll(FOCUSABLE_SELECTOR);
        var result = [];
        for (var i = 0; i < nodes.length; i += 1) {
            var node = nodes[i];
            if (!node.hasAttribute("disabled") && !node.closest("[hidden]")) {
                result.push(node);
            }
        }
        return result;
    }

    function focusInsideSidebar() {
        if (closeBtn && !closeBtn.disabled) {
            closeBtn.focus();
            return;
        }
        var focusables = getFocusableElements(sidebar);
        if (focusables.length > 0) {
            focusables[0].focus();
            return;
        }
        sidebar.focus();
    }

    function setOverlayVisible(visible) {
        if (!overlay) {
            return;
        }
        if (visible) {
            overlay.hidden = false;
            overlay.classList.add("is-visible");
        } else {
            overlay.classList.remove("is-visible");
            overlay.hidden = true;
        }
    }

    function setSidebarOpen(isOpen, options) {
        if (!sidebar || !toggleBtn) {
            return;
        }
        var restoreFocus = Boolean(options && options.restoreFocus);

        if (isDesktop()) {
            sidebar.classList.remove("is-open");
            sidebar.removeAttribute("aria-hidden");
            sidebar.removeAttribute("role");
            sidebar.removeAttribute("aria-modal");
            setInert(sidebar, false);
            toggleBtn.setAttribute("aria-expanded", "false");
            document.body.classList.remove("sidebar-open");
            setOverlayVisible(false);
            return;
        }

        sidebar.classList.toggle("is-open", isOpen);
        toggleBtn.setAttribute("aria-expanded", isOpen ? "true" : "false");
        document.body.classList.toggle("sidebar-open", isOpen);
        setOverlayVisible(isOpen);

        if (isOpen) {
            sidebar.removeAttribute("aria-hidden");
            sidebar.setAttribute("role", "dialog");
            sidebar.setAttribute("aria-modal", "true");
            setInert(sidebar, false);
            focusInsideSidebar();
        } else {
            var hadFocusInside = sidebar.contains(document.activeElement);
            if (restoreFocus || hadFocusInside) {
                toggleBtn.focus();
            }
            sidebar.setAttribute("aria-hidden", "true");
            sidebar.removeAttribute("role");
            sidebar.removeAttribute("aria-modal");
            setInert(sidebar, true);
        }
    }

    if (sidebar && toggleBtn) {
        // Initialize accessibility attributes based on the active breakpoint.
        setSidebarOpen(false);

        toggleBtn.addEventListener("click", function () {
            var isCurrentlyOpen = sidebar.classList.contains("is-open");
            setSidebarOpen(!isCurrentlyOpen, { restoreFocus: isCurrentlyOpen });
        });

        if (closeBtn) {
            closeBtn.addEventListener("click", function () {
                setSidebarOpen(false, { restoreFocus: true });
            });
        }

        if (overlay) {
            overlay.addEventListener("click", function () {
                setSidebarOpen(false, { restoreFocus: true });
            });
        }

        document.addEventListener("keydown", function (event) {
            if (!sidebar.classList.contains("is-open") || isDesktop()) {
                return;
            }
            if (event.key === "Escape") {
                event.preventDefault();
                setSidebarOpen(false, { restoreFocus: true });
                return;
            }
            if (event.key === "Tab") {
                var focusables = getFocusableElements(sidebar);
                if (focusables.length === 0) {
                    event.preventDefault();
                    sidebar.focus();
                    return;
                }
                var first = focusables[0];
                var last = focusables[focusables.length - 1];
                if (event.shiftKey && (document.activeElement === first || document.activeElement === sidebar)) {
                    event.preventDefault();
                    last.focus();
                } else if (!event.shiftKey && document.activeElement === last) {
                    event.preventDefault();
                    first.focus();
                }
            }
        });

        if (desktopMedia) {
            var handleViewportChange = function () {
                setSidebarOpen(false);
            };
            if (typeof desktopMedia.addEventListener === "function") {
                desktopMedia.addEventListener("change", handleViewportChange);
            } else if (typeof desktopMedia.addListener === "function") {
                desktopMedia.addListener(handleViewportChange);
            }
        }
    }

    document.addEventListener("click", function (event) {
        var dismissBtn = event.target.closest("[data-dismiss-alert]");
        if (!dismissBtn) {
            return;
        }
        var alertEl = dismissBtn.closest("[data-alert]");
        if (!alertEl) {
            return;
        }
        var listEl = alertEl.parentElement;
        alertEl.remove();
        if (listEl && listEl.hasAttribute("data-messages-list") && listEl.children.length === 0) {
            listEl.remove();
        }
    });

    var multiselectNodes = document.querySelectorAll("[data-category-multiselect]");
    if (multiselectNodes.length > 0) {
        var PANEL_VIEWPORT_GUTTER = 16;
        var PANEL_MAX_WIDTH = 320;
        var multiselectInstances = [];

        var initCategoryMultiselect = function (details) {
            var trigger = details.querySelector("[data-multiselect-trigger]");
            var summary = details.querySelector("[data-multiselect-summary]");
            var panel = details.querySelector("[data-multiselect-panel]");
            var actions = details.querySelector("[data-multiselect-actions]");
            var clearBtn = details.querySelector("[data-multiselect-clear]");
            var labelId = details.getAttribute("data-label-id");
            var labelEl = labelId ? document.getElementById(labelId) : null;
            var emptyLabel = details.getAttribute("data-empty-label") || "Tất cả";
            var countSuffix = details.getAttribute("data-count-suffix") || "thể loại";

            function resetPanelAlignment() {
                if (!panel) {
                    return;
                }
                panel.style.left = "";
                panel.style.right = "";
                panel.style.maxWidth = "";
            }

            function alignPanel() {
                if (!panel || !details.open) {
                    return;
                }
                resetPanelAlignment();
                var viewportWidth =
                    (document.documentElement && document.documentElement.clientWidth) ||
                    window.innerWidth ||
                    0;
                if (!viewportWidth) {
                    return;
                }
                var availableWidth = Math.max(0, viewportWidth - PANEL_VIEWPORT_GUTTER * 2);
                panel.style.maxWidth = Math.min(PANEL_MAX_WIDTH, availableWidth) + "px";
                var hostRect = details.getBoundingClientRect();
                var panelWidth = panel.getBoundingClientRect().width;
                var maxRight = viewportWidth - PANEL_VIEWPORT_GUTTER;

                if (hostRect.left >= PANEL_VIEWPORT_GUTTER && hostRect.left + panelWidth <= maxRight) {
                    return;
                }
                if (hostRect.right <= maxRight && hostRect.right - panelWidth >= PANEL_VIEWPORT_GUTTER) {
                    panel.style.left = "auto";
                    panel.style.right = "0";
                    return;
                }
                var maxLeft = Math.max(PANEL_VIEWPORT_GUTTER, maxRight - panelWidth);
                var clampedLeft = Math.min(Math.max(hostRect.left, PANEL_VIEWPORT_GUTTER), maxLeft);
                panel.style.left = Math.floor(clampedLeft - hostRect.left) + "px";
                panel.style.right = "auto";
            }

            function getCheckboxes() {
                return details.querySelectorAll('input[type="checkbox"][data-multiselect-checkbox]');
            }

            function updateSummary() {
                if (!summary) {
                    return;
                }
                var checkboxes = getCheckboxes();
                var selectedLabels = [];
                for (var i = 0; i < checkboxes.length; i += 1) {
                    if (checkboxes[i].checked) {
                        selectedLabels.push(checkboxes[i].getAttribute("data-label") || "");
                    }
                }
                var text = emptyLabel;
                var titleText = emptyLabel;
                if (selectedLabels.length === 1) {
                    text = selectedLabels[0];
                    titleText = selectedLabels[0];
                } else if (selectedLabels.length > 1) {
                    text = selectedLabels.length + " " + countSuffix;
                    titleText = selectedLabels.join(", ");
                }
                summary.textContent = text;
                if (trigger) {
                    trigger.setAttribute("title", titleText);
                }
                if (clearBtn) {
                    clearBtn.disabled = selectedLabels.length === 0;
                }
            }

            if (actions) {
                actions.hidden = false;
            }
            updateSummary();
            if (details.open) {
                alignPanel();
            }

            details.addEventListener("change", function (event) {
                if (event.target && event.target.matches("[data-multiselect-checkbox]")) {
                    updateSummary();
                }
            });

            // Clicking anywhere on an option row (text, padding) toggles its checkbox
            // explicitly instead of relying on native label activation, and keeps the
            // panel open. Clicks on the checkbox itself use the native behaviour.
            function getOptionRow(target) {
                var row = target && target.closest ? target.closest("[data-multiselect-option]") : null;
                return row && details.contains(row) ? row : null;
            }

            details.addEventListener("mousedown", function (event) {
                // Keep focus inside the panel so focusout never treats the click as leaving it.
                if (getOptionRow(event.target) && !event.target.matches("[data-multiselect-checkbox]")) {
                    event.preventDefault();
                }
            });

            details.addEventListener("click", function (event) {
                var row = getOptionRow(event.target);
                if (!row || event.target.matches("[data-multiselect-checkbox]")) {
                    return;
                }
                event.preventDefault();
                var checkbox = row.querySelector("[data-multiselect-checkbox]");
                if (!checkbox) {
                    return;
                }
                checkbox.checked = !checkbox.checked;
                checkbox.dispatchEvent(new Event("change", { bubbles: true }));
                checkbox.focus({ preventScroll: true });
            });

            if (clearBtn) {
                clearBtn.addEventListener("click", function () {
                    var checkboxes = getCheckboxes();
                    for (var i = 0; i < checkboxes.length; i += 1) {
                        checkboxes[i].checked = false;
                    }
                    updateSummary();
                    details.dispatchEvent(new Event("change", { bubbles: true }));
                    if (checkboxes.length > 0) {
                        checkboxes[0].focus();
                    } else if (trigger) {
                        trigger.focus();
                    }
                });
            }

            if (labelEl) {
                labelEl.addEventListener("click", function () {
                    details.open = !details.open;
                    if (details.open) {
                        alignPanel();
                    } else {
                        resetPanelAlignment();
                    }
                    if (trigger) {
                        trigger.focus();
                    }
                });
            }

            details.addEventListener("toggle", function () {
                if (!details.open) {
                    resetPanelAlignment();
                    return;
                }
                for (var i = 0; i < multiselectInstances.length; i += 1) {
                    var other = multiselectInstances[i].details;
                    if (other !== details && other.open) {
                        other.open = false;
                    }
                }
                alignPanel();
            });

            details.addEventListener("keydown", function (event) {
                if (event.key === "ArrowDown" && event.target === trigger) {
                    event.preventDefault();
                    details.open = true;
                    alignPanel();
                    var checkboxes = getCheckboxes();
                    if (checkboxes.length > 0) {
                        checkboxes[0].focus();
                    }
                }
            });

            details.addEventListener("focusout", function (event) {
                if (details.open && event.relatedTarget && !details.contains(event.relatedTarget)) {
                    details.open = false;
                }
            });

            multiselectInstances.push({
                details: details,
                trigger: trigger,
                labelEl: labelEl,
                updateSummary: updateSummary,
                alignPanel: alignPanel,
            });
        };

        for (var idx = 0; idx < multiselectNodes.length; idx += 1) {
            initCategoryMultiselect(multiselectNodes[idx]);
        }

        document.addEventListener("click", function (event) {
            for (var i = 0; i < multiselectInstances.length; i += 1) {
                var instance = multiselectInstances[i];
                if (!instance.details.open) {
                    continue;
                }
                var clickedLabel = instance.labelEl && instance.labelEl.contains(event.target);
                var path = typeof event.composedPath === "function" ? event.composedPath() : [];
                var insideDetails =
                    instance.details.contains(event.target) || path.indexOf(instance.details) !== -1;
                if (!insideDetails && !clickedLabel) {
                    instance.details.open = false;
                }
            }
        });

        document.addEventListener("keydown", function (event) {
            if (event.key !== "Escape") {
                return;
            }
            var active = document.activeElement;
            var closedAny = false;
            var triggerToFocus = null;
            for (var i = 0; i < multiselectInstances.length; i += 1) {
                var instance = multiselectInstances[i];
                if (!instance.details.open) {
                    continue;
                }
                var focusInsideOrBody =
                    !active ||
                    active === document.body ||
                    active === document.documentElement ||
                    instance.details.contains(active);
                instance.details.open = false;
                closedAny = true;
                if (focusInsideOrBody && instance.trigger && !triggerToFocus) {
                    triggerToFocus = instance.trigger;
                }
            }
            if (closedAny) {
                event.preventDefault();
                if (triggerToFocus) {
                    triggerToFocus.focus();
                }
            }
        });

        window.addEventListener("resize", function () {
            for (var i = 0; i < multiselectInstances.length; i += 1) {
                if (multiselectInstances[i].details.open) {
                    multiselectInstances[i].alignPanel();
                }
            }
        });

        window.addEventListener("pageshow", function (event) {
            if (!event.persisted) {
                return;
            }
            for (var i = 0; i < multiselectInstances.length; i += 1) {
                multiselectInstances[i].updateSummary();
            }
        });
    }
    // Clickable table rows: <tr data-row-href="..."> opens the URL when the row is
    // clicked. Real links/buttons inside the row keep their own behaviour, text
    // selection does not navigate, and Ctrl/Cmd/middle click opens a new tab.
    // The row still contains a normal <a> for keyboard and screen-reader users.
    document.addEventListener("click", function (event) {
        var row = event.target.closest ? event.target.closest("tr[data-row-href]") : null;
        if (!row || event.defaultPrevented || event.button !== 0) {
            return;
        }
        if (event.target.closest("a, button, input, select, textarea, label, summary")) {
            return;
        }
        var selection = window.getSelection ? window.getSelection() : null;
        if (selection && String(selection).length > 0) {
            return;
        }
        var href = row.getAttribute("data-row-href");
        if (!href) {
            return;
        }
        if (event.ctrlKey || event.metaKey || event.shiftKey) {
            window.open(href, "_blank");
        } else {
            window.location.href = href;
        }
    });

    document.addEventListener("auxclick", function (event) {
        var row = event.target.closest ? event.target.closest("tr[data-row-href]") : null;
        if (!row || event.button !== 1 || event.target.closest("a, button")) {
            return;
        }
        window.open(row.getAttribute("data-row-href"), "_blank");
    });
    // Date picker for dd/mm/yyyy text inputs: <input data-date-picker="dmy">.
    // Clicking or focusing the field opens the browser's native calendar (via a
    // hidden <input type="date">); choosing a day writes dd/mm/yyyy and
    // choosing Clear empties the field. Typing by hand still works and the
    // server keeps validating the text.
    function isValidYmd(year, month, day) {
        if (year < 1) {
            return false;
        }
        var d = new Date(0);
        d.setUTCFullYear(year, month - 1, day);
        return (
            d.getUTCFullYear() === year &&
            d.getUTCMonth() + 1 === month &&
            d.getUTCDate() === day
        );
    }

    function dmyToIso(text) {
        var trimmed = (text || "").trim();
        var m = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(trimmed);
        if (m) {
            return isValidYmd(
                parseInt(m[3], 10),
                parseInt(m[2], 10),
                parseInt(m[1], 10)
            )
                ? m[3] + "-" + m[2] + "-" + m[1]
                : "";
        }
        var iso = /^(\d{4})-(\d{2})-(\d{2})$/.exec(trimmed);
        if (iso) {
            return isValidYmd(
                parseInt(iso[1], 10),
                parseInt(iso[2], 10),
                parseInt(iso[3], 10)
            )
                ? trimmed
                : "";
        }
        return "";
    }

    function isoToDmy(iso) {
        var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || "");
        return m ? m[3] + "/" + m[2] + "/" + m[1] : "";
    }

    var dateInputs = document.querySelectorAll('input[data-date-picker="dmy"]');
    Array.prototype.forEach.call(dateInputs, function (textInput) {
        var probe = document.createElement("input");
        probe.type = "date";
        if (probe.type !== "date" || typeof probe.showPicker !== "function") {
            return; // Old browser: keep plain dd/mm/yyyy typing.
        }
        probe.className = "date-picker-proxy";
        probe.tabIndex = -1;
        probe.setAttribute("aria-hidden", "true");
        textInput.insertAdjacentElement("afterend", probe);
        textInput.parentElement.classList.add("date-picker-wrap");
        textInput.classList.add("date-picker-input");

        function openPicker() {
            probe.value = dmyToIso(textInput.value);
            try {
                probe.showPicker();
            } catch (err) {
                // showPicker needs a user gesture; focus without click is ignored.
            }
        }

        textInput.addEventListener("click", openPicker);
        textInput.addEventListener("keydown", function (event) {
            if (event.key === "ArrowDown" && event.altKey) {
                event.preventDefault();
                openPicker();
            }
        });
        probe.addEventListener("change", function () {
            if (probe.value === "") {
                textInput.value = "";
                textInput.dispatchEvent(new Event("change", { bubbles: true }));
                return;
            }
            var value = isoToDmy(probe.value);
            if (value) {
                textInput.value = value;
                textInput.dispatchEvent(new Event("change", { bubbles: true }));
            }
        });
    });
    // Progressively enhance "Bộ lọc khác" disclosure: upgrade the no-JS
    // checkbox+label into a semantic <button aria-expanded> and keep the
    // collapsed active-filter count badge updated live.
    var moreFilterForms = document.querySelectorAll("[data-more-filters-form]");
    Array.prototype.forEach.call(moreFilterForms, function (form) {
        var control = form.querySelector("[data-more-filters-control]");
        var checkbox = form.querySelector("[data-more-filters-checkbox]");
        var labelToggle = form.querySelector("[data-more-filters-toggle]");
        var panel = form.querySelector("[data-more-filters-panel]");
        var badge = form.querySelector("[data-more-filters-count]");

        if (control && checkbox && labelToggle && panel) {
            var button = document.createElement("button");
            button.type = "button";
            button.className = labelToggle.className;
            button.setAttribute("data-more-filters-toggle", "");
            if (panel.id) {
                button.setAttribute("aria-controls", panel.id);
            }
            while (labelToggle.firstChild) {
                button.appendChild(labelToggle.firstChild);
            }
            checkbox.hidden = true;
            checkbox.setAttribute("tabindex", "-1");
            checkbox.setAttribute("aria-hidden", "true");
            labelToggle.parentNode.replaceChild(button, labelToggle);

            var syncOpenState = function () {
                var isOpen = Boolean(checkbox.checked);
                form.classList.toggle("is-more-open", isOpen);
                button.setAttribute("aria-expanded", isOpen ? "true" : "false");
            };

            syncOpenState();
            button.addEventListener("click", function () {
                checkbox.checked = !checkbox.checked;
                syncOpenState();
            });
        }

        if (panel && badge) {
            var updateMoreFilterCount = function () {
                var count = 0;
                if (panel.querySelectorAll('input[type="checkbox"][name="the_loai"]:checked').length > 0) {
                    count += 1;
                }
                var priceFrom = panel.querySelector('[name="gia_tu"]');
                if (priceFrom && priceFrom.value.trim() !== "") {
                    count += 1;
                }
                var priceTo = panel.querySelector('[name="gia_den"]');
                if (priceTo && priceTo.value.trim() !== "") {
                    count += 1;
                }
                var combine = panel.querySelector('[name="ket_hop"]');
                if (combine && combine.value && combine.value !== "AND") {
                    count += 1;
                }
                badge.textContent = String(count);
                badge.hidden = count === 0;
                badge.setAttribute("aria-label", count + " bộ lọc nâng cao đang chọn");
            };
            panel.addEventListener("change", updateMoreFilterCount);
            panel.addEventListener("input", updateMoreFilterCount);
        }
    });

    // Error summary: move focus to the top summary on failed POST load, and
    // focus the linked control when a summary item is clicked.
    var autoErrorSummary = document.querySelector("[data-error-summary-autofocus]");
    if (autoErrorSummary) {
        autoErrorSummary.focus();
    }

    document.addEventListener("click", function (event) {
        var summaryLink = event.target.closest
            ? event.target.closest('[data-error-summary] a[href^="#"]')
            : null;
        if (!summaryLink) {
            return;
        }
        var targetId = summaryLink.getAttribute("href").slice(1);
        if (!targetId) {
            return;
        }
        var target = document.getElementById(targetId);
        if (!target) {
            return;
        }
        event.preventDefault();
        if (typeof target.scrollIntoView === "function") {
            target.scrollIntoView({ block: "center" });
        }
        target.focus();
    });
})();
