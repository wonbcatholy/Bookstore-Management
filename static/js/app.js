(function () {
    "use strict";

    var DESKTOP_BREAKPOINT = "(min-width: 992px)";
    var sidebar = document.getElementById("sidebar");
    var toggleBtn = document.querySelector("[data-sidebar-toggle]");
    var closeBtn = document.querySelector("[data-sidebar-close]");
    var overlay = document.querySelector("[data-sidebar-overlay]");

    function setSidebarOpen(isOpen, options) {
        if (!sidebar || !toggleBtn) {
            return;
        }
        var restoreFocus = options && options.restoreFocus;
        sidebar.classList.toggle("is-open", isOpen);
        toggleBtn.setAttribute("aria-expanded", isOpen ? "true" : "false");
        document.body.classList.toggle("sidebar-open", isOpen);

        if (overlay) {
            if (isOpen) {
                overlay.hidden = false;
                overlay.classList.add("is-visible");
            } else {
                overlay.classList.remove("is-visible");
                overlay.hidden = true;
            }
        }

        if (!isOpen && restoreFocus) {
            toggleBtn.focus();
        }
    }

    if (sidebar && toggleBtn) {
        toggleBtn.addEventListener("click", function () {
            var isCurrentlyOpen = sidebar.classList.contains("is-open");
            setSidebarOpen(!isCurrentlyOpen);
        });

        if (closeBtn) {
            closeBtn.addEventListener("click", function () {
                setSidebarOpen(false, { restoreFocus: true });
            });
        }

        if (overlay) {
            overlay.addEventListener("click", function () {
                setSidebarOpen(false);
            });
        }

        document.addEventListener("keydown", function (event) {
            if (event.key === "Escape" && sidebar.classList.contains("is-open")) {
                setSidebarOpen(false, { restoreFocus: true });
            }
        });

        if (window.matchMedia) {
            var desktopMedia = window.matchMedia(DESKTOP_BREAKPOINT);
            var handleViewportChange = function (event) {
                if (event.matches && sidebar.classList.contains("is-open")) {
                    setSidebarOpen(false);
                }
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
