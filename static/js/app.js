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
})();
