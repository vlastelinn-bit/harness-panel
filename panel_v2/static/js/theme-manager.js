/* Менеджер оболочек: проверка темы/языка при старте, переключение 1-3 и Language RU/EN/ZH */
(function () {
  "use strict";

  const VALID_THEMES = ["proxmox", "mikrotik", "cockpit"];
  const VALID_LANGS = ["ru", "en", "zh"];
  const VALID_SCHEMES = ["dark", "light", "warm", "system"];
  let currentShell = null;
  let mediaWatcherBound = false;

  function resolveColorScheme(scheme) {
    const clean = VALID_SCHEMES.includes(scheme) ? scheme : "dark";
    if (clean !== "system") return clean;
    try {
      return window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
    } catch (e) {
      return "dark";
    }
  }

  function applyColorScheme(scheme) {
    document.documentElement.dataset.colorScheme = resolveColorScheme(scheme);
  }

  function bindSystemSchemeListener() {
    if (mediaWatcherBound || !window.matchMedia) return;
    mediaWatcherBound = true;
    const mql = window.matchMedia("(prefers-color-scheme: light)");
    const onSysChange = () => {
      const st = window.AGStore && window.AGStore.getState();
      const active = (st && st.prefs && st.prefs.color_scheme) || "dark";
      if (active === "system") applyColorScheme("system");
    };
    if (typeof mql.addEventListener === "function") {
      mql.addEventListener("change", onSysChange);
    } else if (typeof mql.addListener === "function") {
      mql.addListener(onSysChange);
    }
  }

  function syncDocumentLang() {
    const lang = window.AGI18n ? window.AGI18n.getLang() : "ru";
    document.documentElement.lang = lang;
    if (window.AGI18n) {
      document.title = window.AGI18n.t("page_title");
    }
  }

  function renderSafeBanner() {
    const host = document.getElementById("safe-banner-root");
    if (!host) return;
    const st = window.AGStore.getState();
    host.innerHTML = "";
    if (!st.safeMode) return;

    const banner = window.AGWidgets.el("div", "ag-safe-banner");
    banner.appendChild(
      window.AGWidgets.el("span", "", window.AGI18n ? window.AGI18n.t("safe_banner") : "Safe Mode ON")
    );
    const btnOff = window.AGWidgets.el("button", "ag-btn", window.AGI18n ? window.AGI18n.t("safe_exit") : "Exit Safe Mode");
    btnOff.type = "button";
    btnOff.addEventListener("click", () => window.AGStore.setSafeMode(false));
    banner.appendChild(btnOff);
    host.appendChild(banner);
  }

  function mountShell(themeId) {
    const safeId = VALID_THEMES.includes(themeId) ? themeId : "proxmox";
    const shells = window.AGShells || {};
    const nextShell = shells[safeId] || shells.proxmox;
    if (!nextShell) return;

    if (currentShell && typeof currentShell.unmount === "function") {
      currentShell.unmount();
    }
    syncDocumentLang();
    document.body.dataset.theme = safeId;
    const appRoot = document.getElementById("app-root");
    currentShell = nextShell;
    nextShell.mount(appRoot);
  }

  async function switchTheme(themeId, persistForPc) {
    if (!VALID_THEMES.includes(themeId)) {
      window.AGStore.showToast(`Unknown theme: ${themeId}`, true);
      return;
    }
    if (persistForPc) {
      try {
        const res = await window.AGApi.savePrefs({ theme: themeId });
        window.AGStore.setPrefs(res.prefs);
        window.AGStore.logTask(`Theme "${themeId}" pinned for this PC`);
        window.AGStore.showToast(window.AGI18n.t("theme_pinned_toast", { theme: themeId }));
      } catch (err) {
        window.AGStore.showToast(err.message, true);
        return;
      }
    }
    mountShell(themeId);
  }

  async function resetThemeToDefault() {
    try {
      const res = await window.AGApi.savePrefs({ reset_theme: true });
      window.AGStore.setPrefs(res.prefs);
      window.AGStore.logTask("Theme reset -> Proxmox VE (default)");
      window.AGStore.showToast(window.AGI18n.t("theme_reset_toast"));
      mountShell("proxmox");
    } catch (err) {
      window.AGStore.showToast(err.message, true);
    }
  }

  async function setLanguage(langCode) {
    const clean = String(langCode || "ru").toLowerCase();
    if (!VALID_LANGS.includes(clean)) return;
    try {
      const res = await window.AGApi.savePrefs({ language: clean });
      window.AGStore.setPrefs(res.prefs);
      syncDocumentLang();
      renderSafeBanner();
      window.AGStore.logTask(`Language switched: ${clean.toUpperCase()}`);
      window.AGStore.showToast(window.AGI18n.t("lang_toast", { lang: clean.toUpperCase() }));
    } catch (err) {
      window.AGStore.showToast(err.message, true);
    }
  }

  async function setColorScheme(scheme) {
    const clean = String(scheme || "dark").toLowerCase();
    if (!VALID_SCHEMES.includes(clean)) return;
    applyColorScheme(clean);
    try {
      const res = await window.AGApi.savePrefs({ color_scheme: clean });
      window.AGStore.setPrefs(res.prefs);
      window.AGStore.logTask(`Color scheme: ${clean}`);
      window.AGStore.showToast(window.AGI18n.t("scheme_toast", { scheme: window.AGI18n.t("scheme_" + clean) }));
    } catch (err) {
      window.AGStore.showToast(err.message, true);
    }
  }

  async function boot() {
    bindSystemSchemeListener();
    window.AGBus.on("safemode:changed", renderSafeBanner, "global");
    window.AGBus.on("prefs:updated", () => {
      const st = window.AGStore.getState();
      applyColorScheme((st.prefs && st.prefs.color_scheme) || "dark");
      syncDocumentLang();
      renderSafeBanner();
    }, "global");
    try {
      const statePayload = await window.AGApi.getState();
      window.AGStore.applyServerState(statePayload);
      const prefs = statePayload.prefs || {};
      applyColorScheme(prefs.color_scheme || "dark");
      const resolved = VALID_THEMES.includes(prefs.theme) ? prefs.theme : "proxmox";
      if (prefs.fallback_used) {
        window.AGStore.logTask("Invalid local prefs detected -> fallback to Proxmox VE (default)");
      } else {
        window.AGStore.logTask(
          `Boot check: shell=${resolved}, scheme=${prefs.color_scheme || "dark"}, lang=${prefs.language || "ru"}`
        );
      }
      renderSafeBanner();
      mountShell(resolved);
    } catch (err) {
      const root = document.getElementById("app-root");
      if (root) {
        root.textContent = `Control Panel v2 boot error: ${err.message}`;
      }
    }
  }

  window.AGThemeManager = {
    boot,
    switchTheme,
    resetThemeToDefault,
    setLanguage,
    setColorScheme,
    applyColorScheme
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
