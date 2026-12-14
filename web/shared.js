/* 歲計會計隨身法典 — Shared Shell (Theme, Font Size, Preferences Popover, Header Height) */

(function initLawsShell() {
    function getStored(key, fallback) {
        try {
            const v = localStorage.getItem(key);
            return v === null ? fallback : JSON.parse(v);
        } catch {
            return fallback;
        }
    }

    function setStored(key, value) {
        try {
            if (value === null || value === undefined) localStorage.removeItem(key);
            else localStorage.setItem(key, JSON.stringify(value));
        } catch {}
    }

    function syncPrefsUI() {
        const theme = getStored("theme", null) || "auto";
        document.querySelectorAll("[data-theme-opt]").forEach(btn => {
            btn.setAttribute("aria-pressed", String(btn.dataset.themeOpt === theme));
        });
        const fs = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--fs")) || 17;
        const display = document.getElementById("font-display");
        if (display) display.textContent = `${Math.round(fs)}px`;
    }

    function applyTheme(opt) {
        const next = opt === "auto" ? null : opt;
        const root = document.documentElement;
        root.classList.add("theme-switching");
        if (next) root.dataset.theme = next;
        else delete root.dataset.theme;
        setTimeout(() => root.classList.remove("theme-switching"), 60);
        setStored("theme", next);
        syncPrefsUI();
        window.dispatchEvent(new CustomEvent("laws-theme-change", { detail: { theme: next || "auto" } }));
    }

    function stepFont(delta) {
        const root = document.documentElement;
        const now = parseFloat(getComputedStyle(root).getPropertyValue("--fs")) || 17;
        const size = Math.min(26, Math.max(14, now + 2 * Number(delta)));
        root.style.setProperty("--fs", size + "px");
        setStored("fontSize", size);
        syncPrefsUI();
    }

    function closePrefsMenu() {
        const menu = document.getElementById("prefs-menu");
        const btn = document.getElementById("prefs-btn");
        if (menu && !menu.hidden) {
            menu.hidden = true;
            btn?.setAttribute("aria-expanded", "false");
        }
    }

    function syncHeaderHeight() {
        const hdr = document.querySelector("header.topbar");
        if (!hdr) return;
        const h = Math.round(hdr.getBoundingClientRect().height);
        if (h > 0) document.documentElement.style.setProperty("--hdr-h", h + "px");
    }

    document.addEventListener("DOMContentLoaded", () => {
        const prefsBtn = document.getElementById("prefs-btn");
        const prefsMenu = document.getElementById("prefs-menu");
        if (prefsBtn && prefsMenu) {
            prefsBtn.addEventListener("click", e => {
                e.stopPropagation();
                const open = prefsMenu.hidden;
                prefsMenu.hidden = !open;
                prefsBtn.setAttribute("aria-expanded", String(open));
            });
        }

        const hdr = document.querySelector("header.topbar");
        if (hdr && typeof ResizeObserver !== "undefined") {
            new ResizeObserver(syncHeaderHeight).observe(hdr);
        }
        syncHeaderHeight();
        syncPrefsUI();
    });

    document.addEventListener("click", e => {
        if (!e.target.closest(".prefs-anchor")) closePrefsMenu();

        const themeOpt = e.target.closest("[data-theme-opt]");
        if (themeOpt) {
            applyTheme(themeOpt.dataset.themeOpt);
            return;
        }

        const fontBtn = e.target.closest("[data-font]");
        if (fontBtn) {
            stepFont(fontBtn.dataset.font);
            return;
        }
    });

    document.addEventListener("keydown", e => {
        if (e.key === "Escape") {
            const menu = document.getElementById("prefs-menu");
            const btn = document.getElementById("prefs-btn");
            if (menu && !menu.hidden) {
                closePrefsMenu();
                btn?.focus();
            }
        }
    });

    window.addEventListener("storage", e => {
        if (e.key === "theme") {
            const next = getStored("theme", null);
            if (next) document.documentElement.dataset.theme = next;
            else delete document.documentElement.dataset.theme;
            syncPrefsUI();
        } else if (e.key === "fontSize") {
            const fs = getStored("fontSize", null);
            if (fs) document.documentElement.style.setProperty("--fs", fs + "px");
            syncPrefsUI();
        }
    });

    window.LawsShell = {
        syncPrefsUI,
        closePrefsMenu,
        applyTheme,
        stepFont,
        syncHeaderHeight,
    };
})();
