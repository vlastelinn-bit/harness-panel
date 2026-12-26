/* Единое реактивное состояние приложения (сохраняется при смене оболочек 1-3) */
(function () {
  "use strict";

  const state = {
    version: "2.6.0",
    device: { id: "local-pc", os: "", python: "" },
    prefs: {
      theme: "proxmox",
      default_theme: "proxmox",
      valid_themes: ["proxmox", "mikrotik", "cockpit"],
      language: "ru",
      default_language: "ru",
      valid_languages: ["ru", "en", "zh"],
      color_scheme: "dark",
      default_color_scheme: "dark",
      valid_color_schemes: ["dark", "light", "warm", "system"],
      is_custom_pinned: false,
      validated_on_boot: true,
      fallback_used: false,
      autostart_windows: false,
      show_tray_icon: true,
      show_archived_dialogs: false,
      show_service_dialogs: false,
      archived_dialog_ids: [],
      prefs_path: ""
    },
    legacy: {
      smart_router: {},
      model_escalation: {},
      windows_mcp: {},
      second_opinion: {},
      plugin_sync_audit: {},
      oxypet: {},
      plugins: [],
      memory_stats: { total_entries: 0, size_kb: 0 },
      backups: []
    },
    post: null,
    dataMap: [],
    diskAudit: null,
    tray: {
      supported: false,
      win32_active: false,
      visible: true,
      icon_state: "online",
      auto_mode: true,
      autostart: false,
      valid_states: ["online", "syncing", "warning", "offline"]
    },
    dialogs: {
      scanned_at: "",
      total: 0,
      all_total: 0,
      hidden_counts: { archived: 0, service: 0 },
      counts: { fresh: 0, warm: 0, stale: 0, rotten: 0 },
      max_decay: 0,
      items: []
    },
    dialogSort: "decay",
    dialogFilterStatus: "all",
    aiSafetyTab: "routing",
    journalsSummary: { count: 0, current_file: "" },
    localLlm: null,
    memoryItems: null,
    memoryQuery: "",
    journalsData: null,
    activeJournalFile: "",
    diskWriters: null,
    blocks: {},
    activeSection: "overview",
    safeMode: false,
    filterQuery: "",
    taskLog: []
  };

  function getState() {
    return state;
  }

  function applyServerState(payload) {
    if (!payload) return;
    if (payload.version) state.version = payload.version;
    if (payload.device) state.device = payload.device;
    if (payload.prefs) state.prefs = Object.assign({}, state.prefs, payload.prefs);
    if (payload.tray) state.tray = Object.assign({}, state.tray, payload.tray);
    if (payload.legacy) state.legacy = payload.legacy;
    if (payload.post) state.post = payload.post;
    if (Array.isArray(payload.data_map)) state.dataMap = payload.data_map;
    if ("disk_audit" in payload) state.diskAudit = payload.disk_audit;
    if (payload.dialogs) state.dialogs = payload.dialogs;
    if (payload.journals_summary) state.journalsSummary = payload.journals_summary;
    if ("local_llm" in payload) state.localLlm = payload.local_llm;
    if (payload.blocks) state.blocks = payload.blocks;
    window.AGBus.emit("state:updated", state);
  }

  function updateLegacy(patch) {
    state.legacy = Object.assign({}, state.legacy, patch || {});
    window.AGBus.emit("state:updated", state);
  }

  async function refreshAll() {
    const payload = await window.AGApi.getState();
    applyServerState(payload);
    return payload;
  }

  function setPrefs(prefs) {
    state.prefs = Object.assign({}, state.prefs, prefs);
    window.AGBus.emit("prefs:updated", state.prefs);
  }

  function setAiSafetyTab(tabId) {
    if (tabId !== "routing" && tabId !== "protection") return;
    if (state.aiSafetyTab === tabId) return;
    state.aiSafetyTab = tabId;
    window.AGBus.emit("state:updated", state);
  }

  function setMemoryPayload(data, query) {
    if (typeof query === "string") state.memoryQuery = query;
    state.memoryItems = (data && data.items) || [];
    if (data && data.stats) {
      state.legacy = Object.assign({}, state.legacy, { memory_stats: data.stats });
    }
    window.AGBus.emit("state:updated", state);
  }

  function setJournalsData(data) {
    state.journalsData = data;
    if (data && Array.isArray(data.files)) {
      state.journalsSummary = {
        count: data.files.length,
        current_file: data.current_file || ""
      };
      if (!state.activeJournalFile && data.files.length) {
        const cur = data.files.find((f) => f.is_current) || data.files[0];
        state.activeJournalFile = cur.filename;
      }
    }
    window.AGBus.emit("state:updated", state);
  }

  function setDiskWriters(items) {
    state.diskWriters = items || [];
    window.AGBus.emit("state:updated", state);
  }

  function setPost(postPayload) {
    state.post = postPayload;
    window.AGBus.emit("state:updated", state);
  }

  function setDiskAudit(auditPayload) {
    state.diskAudit = auditPayload;
    window.AGBus.emit("state:updated", state);
  }

  let _lastDialogsSilentAt = 0;

  async function refreshDialogsSilent(force) {
    const now = Date.now();
    if (!force && now - _lastDialogsSilentAt < 15000) return null;
    if (!window.AGApi || typeof window.AGApi.getDialogs !== "function") return null;
    _lastDialogsSilentAt = now;
    try {
      const res = await window.AGApi.getDialogs(80, state.dialogSort || "decay");
      if (res && typeof res.total === "number") {
        setDialogs(res);
      }
      return res;
    } catch (err) {
      return null;
    }
  }

  function setDialogs(dialogsPayload) {
    state.dialogs = dialogsPayload || { total: 0, hidden_counts: { archived: 0, service: 0 }, counts: {}, max_decay: 0, items: [] };
    window.AGBus.emit("dialogs:updated", state.dialogs);
  }

  function setLocalLlm(localLlmPayload) {
    if (localLlmPayload) state.localLlm = localLlmPayload;
    window.AGBus.emit("state:updated", state);
  }

  function setTray(trayPayload) {
    if (trayPayload) state.tray = Object.assign({}, state.tray, trayPayload);
    window.AGBus.emit("state:updated", state);
  }

  function setActiveSection(sectionId) {
    if (state.activeSection === sectionId) return;
    state.activeSection = sectionId;
    window.AGBus.emit("section:changed", sectionId);
    if (sectionId === "dialogs") {
      refreshDialogsSilent(false);
    }
  }

  if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") {
        refreshDialogsSilent(false);
      }
    });
  }

  function setSafeMode(enabled) {
    state.safeMode = !!enabled;
    logTask(`Safe Mode: ${state.safeMode ? "ON" : "OFF"}`);
    window.AGBus.emit("safemode:changed", state.safeMode);
    if (window.AGApi && typeof window.AGApi.updateTray === "function") {
      window.AGApi.updateTray({ safe_mode: state.safeMode })
        .then((res) => {
          if (res && res.tray) setTray(res.tray);
        })
        .catch(() => {});
    }
  }

  function setFilterQuery(q) {
    state.filterQuery = String(q || "");
    window.AGBus.emit("filter:changed", state.filterQuery);
  }

  function logTask(message) {
    const stamp = new Date().toTimeString().slice(0, 8);
    state.taskLog.unshift(`[${stamp}] ${message}`);
    if (state.taskLog.length > 50) state.taskLog.length = 50;
    window.AGBus.emit("tasklog:updated", state.taskLog);
  }

  function showToast(text, isError) {
    const el = document.getElementById("toast-root");
    if (!el) return;
    el.textContent = text;
    el.classList.toggle("error", !!isError);
    el.classList.add("show");
    clearTimeout(el._timer);
    el._timer = setTimeout(() => el.classList.remove("show"), 2600);
  }

  window.AGStore = {
    getState,
    applyServerState,
    updateLegacy,
    refreshAll,
    setPrefs,
    setAiSafetyTab,
    setMemoryPayload,
    setJournalsData,
    setDiskWriters,
    setPost,
    setDiskAudit,
    setDialogs,
    refreshDialogsSilent,
    setLocalLlm,
    setTray,
    setActiveSection,
    setSafeMode,
    setFilterQuery,
    logTask,
    showToast
  };
})();
