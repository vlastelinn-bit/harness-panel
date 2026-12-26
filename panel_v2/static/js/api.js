/* Единый клиент локального API 127.0.0.1 (v1 совместимый + v2.6) */
(function () {
  "use strict";

  const SAFE_MODE_ALLOWED_POSTS = new Set(["/api/v2/disk-audit", "/api/second-opinion/test"]);

  async function requestJson(url, options) {
    const opts = options || {};
    const method = String(opts.method || "GET").toUpperCase();
    if ((method === "POST" || method === "DELETE") && window.AGStore && window.AGStore.getState().safeMode) {
      const pathname = String(url || "").split("?")[0];
      let safeAllowed = method === "POST" && SAFE_MODE_ALLOWED_POSTS.has(pathname);
      if (!safeAllowed && method === "POST" && pathname === "/api/v2/plugin-sync-audit/check") {
        try {
          const parsedBody = JSON.parse(opts.body || "{}");
          safeAllowed = parsedBody && parsedBody.pull === false;
        } catch (e) {
          safeAllowed = false;
        }
      }
      if (!safeAllowed && method === "POST" && pathname === "/api/v2/tray") {
        try {
          const parsedBody = JSON.parse(opts.body || "{}");
          const keys = Object.keys(parsedBody || {});
          safeAllowed = keys.length === 1 && keys[0] === "safe_mode";
        } catch (e) {
          safeAllowed = false;
        }
      }
      if (!safeAllowed) {
        window.AGStore.logTask(`[Safe Mode] Blocked: ${method} ${pathname}`);
        throw new Error(window.AGI18n ? window.AGI18n.t("safe_blocked_toast") : "Safe Mode: write blocked");
      }
    }
    const resp = await fetch(url, Object.assign({ headers: { "Content-Type": "application/json" } }, opts));
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.error || `HTTP ${resp.status}`);
    }
    return data;
  }

  window.AGApi = {
    getHealth: () => requestJson("/api/health"),
    getPrefs: () => requestJson("/api/v2/prefs"),
    savePrefs: (patch) => requestJson("/api/v2/prefs", { method: "POST", body: JSON.stringify(patch || {}) }),
    updateTray: (patch) => requestJson("/api/v2/tray", { method: "POST", body: JSON.stringify(patch || {}) }),
    getState: () => requestJson("/api/v2/state"),
    getPost: () => requestJson("/api/v2/post"),
    getDataMap: () => requestJson("/api/v2/data-map"),
    runDiskAudit: () => requestJson("/api/v2/disk-audit", { method: "POST", body: "{}" }),
    getDialogs: (limit, sort) =>
      requestJson(`/api/v2/dialogs?limit=${encodeURIComponent(String(limit || 80))}&sort=${encodeURIComponent(String(sort || "decay"))}`),
    archiveDialog: (id, archived) =>
      requestJson("/api/v2/dialogs/archive", {
        method: "POST",
        body: JSON.stringify({ id: id || "", archived: !!archived })
      }),
    saveSmartRouter: (patch) => requestJson("/api/smart-router", { method: "POST", body: JSON.stringify(patch || {}) }),
    saveModelEscalation: (patch) => requestJson("/api/v2/model-escalation", { method: "POST", body: JSON.stringify(patch || {}) }),
    getPluginSyncAudit: () => requestJson("/api/v2/plugin-sync-audit"),
    checkPluginSyncAudit: (pull) => requestJson("/api/v2/plugin-sync-audit/check", { method: "POST", body: JSON.stringify({ pull: pull !== false }) }),
    applyPluginSyncAudit: (expectedVersion, expectedSha256) =>
      requestJson("/api/v2/plugin-sync-audit/apply", {
        method: "POST",
        body: JSON.stringify({
          expected_manifest_version: expectedVersion || "",
          expected_bundle_sha256: expectedSha256 || ""
        })
      }),
    keepPluginSyncAudit: (expectedVersion, expectedSha256) =>
      requestJson("/api/v2/plugin-sync-audit/keep", {
        method: "POST",
        body: JSON.stringify({
          expected_manifest_version: expectedVersion || "",
          expected_bundle_sha256: expectedSha256 || ""
        })
      }),
    saveWindowsMcp: (patch) => requestJson("/api/windows-mcp", { method: "POST", body: JSON.stringify(patch || {}) }),
    saveSecondOpinion: (patch) => requestJson("/api/second-opinion", { method: "POST", body: JSON.stringify(patch || {}) }),
    testSecondOpinion: (provider) => requestJson("/api/second-opinion/test", { method: "POST", body: JSON.stringify({ provider: provider || "auto" }) }),
    getLocalLlm: () => requestJson("/api/v2/local-llm"),
    startLocalLlm: () => requestJson("/api/v2/local-llm/start", { method: "POST", body: "{}" }),
    stopLocalLlm: () => requestJson("/api/v2/local-llm/stop", { method: "POST", body: "{}" }),
    saveLocalLlmConfig: (patch) => requestJson("/api/v2/local-llm/config", { method: "POST", body: JSON.stringify(patch || {}) }),
    pullOxyPet: () => requestJson("/api/oxypet/pull", { method: "POST", body: "{}" }),
    queryMemory: (q, project, limit) => {
      const qs = new URLSearchParams({ q: q || "", project: project || "", limit: String(limit || 50) });
      return requestJson(`/api/memory?${qs.toString()}`);
    },
    saveMemory: (payload) => requestJson("/api/memory", { method: "POST", body: JSON.stringify(payload || {}) }),
    deleteMemory: (project, key) => {
      const qs = new URLSearchParams({ project: project || "global", key: key || "" });
      return requestJson(`/api/memory?${qs.toString()}`, { method: "DELETE" });
    },
    runBackup: (name) => requestJson("/api/backup", { method: "POST", body: JSON.stringify({ name: name || "manual-panel" }) }),
    runSync: (action) => requestJson("/api/sync", { method: "POST", body: JSON.stringify({ action: action || "status" }) }),
    getJournals: () => requestJson("/api/journals"),
    appendJournal: (title, summary) => requestJson("/api/journals", { method: "POST", body: JSON.stringify({ title, summary }) }),
    getDiskWriters: (limit) => requestJson(`/api/disk-writers?limit=${encodeURIComponent(String(limit || 10))}`)
  };
})();
