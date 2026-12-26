/* Единый каталог тем и разделов для всех 3 оболочек (1 ядро -> 3 оболочки) */
(function () {
  "use strict";

  const THEMES = [
    { id: "proxmox", label: "Proxmox VE", shortLabel: "1. Proxmox VE (default)", cliPath: "proxmox" },
    { id: "mikrotik", label: "MikroTik WebFig", shortLabel: "2. MikroTik WebFig", cliPath: "mikrotik" },
    { id: "cockpit", label: "Linux Cockpit", shortLabel: "3. Linux Cockpit", cliPath: "cockpit" }
  ];

  const LANGUAGES = [
    { id: "ru", label: "Русский (RU)" },
    { id: "en", label: "English (EN)" },
    { id: "zh", label: "中文 (ZH)" }
  ];

  const COLOR_SCHEMES = [
    { id: "dark", labelKey: "scheme_dark" },
    { id: "light", labelKey: "scheme_light" },
    { id: "warm", labelKey: "scheme_warm" },
    { id: "system", labelKey: "scheme_system" }
  ];

  function formatPostBadge(post) {
    if (!post) return "";
    const synced = typeof post.plugins_synced_present === "number" ? post.plugins_synced_present : post.plugins_installed;
    if (post.missing_names && post.missing_names.length) {
      return `${post.post_status} (${synced}/${post.plugins_expected})`;
    }
    if (post.plugins_local_extra > 0) {
      return `${post.post_status} (${synced}/${post.plugins_expected} +${post.plugins_local_extra})`;
    }
    return `${post.post_status} (${post.plugins_installed}/${post.plugins_expected})`;
  }

  const SECTIONS = [
    {
      id: "overview",
      icon: "⚡",
      get title() { return window.AGI18n ? window.AGI18n.sectionTitle("overview") : "Обзор"; },
      cli: "/system/overview",
      group: "cluster",
      badge: (st) => (st.post ? formatPostBadge(st.post) : st.prefs.theme),
      get help() { return window.AGI18n ? window.AGI18n.sectionHelp("overview") : ""; }
    },
    {
      id: "dialogs",
      icon: "💬",
      get title() { return window.AGI18n ? window.AGI18n.sectionTitle("dialogs") : "Диалоги и Decay %"; },
      cli: "/ai/dialogs-decay",
      group: "cluster",
      badge: (st) => `${(st.dialogs && st.dialogs.max_decay) || 0}%`,
      get help() { return window.AGI18n ? window.AGI18n.sectionHelp("dialogs") : ""; }
    },
    {
      id: "storage",
      icon: "💾",
      get title() { return window.AGI18n ? window.AGI18n.sectionTitle("storage") : "Данные, Диск и Память"; },
      cli: "/storage/data-disk",
      group: "cluster",
      badge: (st) => (st.diskAudit ? `${st.diskAudit.total_mb} MB` : String((st.legacy.memory_stats && st.legacy.memory_stats.total_entries) || 0)),
      get help() { return window.AGI18n ? window.AGI18n.sectionHelp("storage") : ""; }
    },
    {
      id: "ai_safety",
      icon: "🧠",
      get title() { return window.AGI18n ? window.AGI18n.sectionTitle("ai_safety") : "Smart Router и Safety Gate"; },
      cli: "/router-safety/rules",
      group: "node",
      badge: (st) => (st.legacy.smart_router && st.legacy.smart_router.auto_routing ? "AUTO" : "OFF"),
      get help() { return window.AGI18n ? window.AGI18n.sectionHelp("ai_safety") : ""; }
    },
    {
      id: "plugins",
      icon: "🧩",
      get title() { return window.AGI18n ? window.AGI18n.sectionTitle("plugins") : "Плагины и OxyPet"; },
      cli: "/plugins/modules",
      group: "node",
      badge: (st) => String((st.legacy.plugins && st.legacy.plugins.length) || 0),
      get help() { return window.AGI18n ? window.AGI18n.sectionHelp("plugins") : ""; }
    },
    {
      id: "system_tray",
      icon: "🪟",
      get title() { return window.AGI18n ? window.AGI18n.sectionTitle("system_tray") : "Трей и Журналы"; },
      cli: "/system/tray-journals",
      group: "node",
      badge: (st) => (st.prefs.show_tray_icon ? "Tray:ON" : "Tray:OFF"),
      get help() { return window.AGI18n ? window.AGI18n.sectionHelp("system_tray") : ""; }
    }
  ];

  window.AGRegistry = { THEMES, LANGUAGES, COLOR_SCHEMES, SECTIONS, formatPostBadge };
})();
