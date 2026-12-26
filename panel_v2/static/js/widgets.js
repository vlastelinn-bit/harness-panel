/* Общие рендереры всех виджетов и метрик ядра v2.6.0 (работают сразу во всех 3 оболочках) */
(function () {
  "use strict";

  let memoryLoading = false;
  let journalsLoading = false;
  let lllmPolling = false;

  const TIP_DELAY_MS = 500;
  let tipPopupEl = null;
  let tipTimerId = null;
  let tipAnchorEl = null;
  let tipPinned = false;
  let tipEventsBound = false;

  function hideFloatingTip() {
    if (tipTimerId) {
      clearTimeout(tipTimerId);
      tipTimerId = null;
    }
    tipAnchorEl = null;
    tipPinned = false;
    if (tipPopupEl) {
      tipPopupEl.classList.remove("visible");
    }
  }

  function showTipNow(anchor, pinned) {
    if (!tipPopupEl || !anchor || !anchor.isConnected || !anchor.dataset.tip) return;
    if (tipTimerId) {
      clearTimeout(tipTimerId);
      tipTimerId = null;
    }
    tipAnchorEl = anchor;
    tipPinned = !!pinned;
    tipPopupEl.textContent = anchor.dataset.tip;
    positionFloatingTip(anchor);
    tipPopupEl.classList.add("visible");
  }

  function positionFloatingTip(anchor) {
    if (!tipPopupEl || !anchor || !anchor.isConnected) return;
    const rect = anchor.getBoundingClientRect();
    tipPopupEl.style.left = "0px";
    tipPopupEl.style.top = "0px";
    const popW = tipPopupEl.offsetWidth || 240;
    const popH = tipPopupEl.offsetHeight || 48;
    const margin = 8;

    let left = rect.left + rect.width / 2 - popW / 2;
    left = Math.max(margin, Math.min(left, window.innerWidth - popW - margin));

    let top = rect.bottom + 7;
    if (top + popH > window.innerHeight - margin) {
      top = rect.top - popH - 7;
    }
    top = Math.max(margin, top);

    tipPopupEl.style.left = `${Math.round(left)}px`;
    tipPopupEl.style.top = `${Math.round(top)}px`;
  }

  function ensureTooltipEngine() {
    if (!tipPopupEl) {
      tipPopupEl = document.getElementById("ag-floating-tip");
      if (!tipPopupEl) {
        tipPopupEl = document.createElement("div");
        tipPopupEl.id = "ag-floating-tip";
        tipPopupEl.className = "ag-floating-tip";
        tipPopupEl.setAttribute("role", "tooltip");
        document.body.appendChild(tipPopupEl);
      }
    }
    if (tipEventsBound) return;
    tipEventsBound = true;

    const scheduleShow = (target) => {
      const anchor = target && target.closest ? target.closest("[data-tip]") : null;
      if (!anchor || !anchor.dataset.tip) return;
      if (tipPinned && tipAnchorEl === anchor) return;
      hideFloatingTip();
      tipAnchorEl = anchor;
      tipTimerId = setTimeout(() => {
        if (!tipAnchorEl || !tipAnchorEl.isConnected) return;
        showTipNow(tipAnchorEl, false);
      }, TIP_DELAY_MS);
    };

    document.addEventListener("mouseover", (e) => scheduleShow(e.target));
    document.addEventListener("focusin", (e) => scheduleShow(e.target));
    document.addEventListener("mouseout", (e) => {
      if (!tipAnchorEl || tipPinned) return;
      const anchor = e.target && e.target.closest ? e.target.closest("[data-tip]") : null;
      if (anchor === tipAnchorEl && (!e.relatedTarget || !anchor.contains(e.relatedTarget))) {
        hideFloatingTip();
      }
    });
    document.addEventListener("focusout", (e) => {
      if (tipAnchorEl && !tipPinned && e.target === tipAnchorEl) hideFloatingTip();
    });
    document.addEventListener("click", (e) => {
      const icon = e.target && e.target.closest ? e.target.closest(".ag-tip-icon") : null;
      if (icon && icon.dataset.tip) {
        e.preventDefault();
        e.stopPropagation();
        if (tipPinned && tipAnchorEl === icon && tipPopupEl && tipPopupEl.classList.contains("visible")) {
          hideFloatingTip();
        } else {
          showTipNow(icon, true);
        }
        return;
      }
      if (tipPinned) hideFloatingTip();
    });
    document.addEventListener("scroll", hideFloatingTip, true);
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") hideFloatingTip();
    });
  }

  function makeTipIcon(tipText) {
    ensureTooltipEngine();
    const icon = el("span", "ag-tip-icon", "?");
    icon.tabIndex = 0;
    icon.setAttribute("role", "img");
    icon.setAttribute("aria-label", tipText);
    icon.dataset.tip = tipText;
    return icon;
  }

  function makeHeadingWithTip(tag, text, tipText) {
    const hdr = el(tag, "ag-title-with-tip", "");
    hdr.appendChild(el("span", "", text));
    if (tipText) hdr.appendChild(makeTipIcon(tipText));
    return hdr;
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function matchesFilter(text, query) {
    if (!query) return true;
    return String(text || "").toLowerCase().includes(query.toLowerCase());
  }

  function renderThemeControls(container) {
    container.innerHTML = "";
    const st = window.AGStore.getState();
    const wrap = el("div", "ag-theme-bar");

    const shellWrap = el("label", "ag-lang-wrap");
    shellWrap.appendChild(el("span", "ag-lang-label", window.AGI18n.t("lbl_shell")));
    const shellSel = el("select", "ag-lang-select");
    shellSel.dataset.control = "shell";
    shellSel.setAttribute("aria-label", window.AGI18n.t("lbl_shell"));
    (window.AGRegistry.THEMES || []).forEach((t) => {
      const suffix = st.prefs.is_custom_pinned && st.prefs.theme === t.id ? " ★" : "";
      const opt = el("option", "", `${t.label}${suffix}`);
      opt.value = t.id;
      if ((st.prefs.theme || "proxmox") === t.id) opt.selected = true;
      shellSel.appendChild(opt);
    });
    shellSel.addEventListener("change", () => window.AGThemeManager.switchTheme(shellSel.value, true));
    shellWrap.appendChild(shellSel);
    shellWrap.appendChild(makeTipIcon(window.AGI18n.t("tip_shell")));
    wrap.appendChild(shellWrap);

    if (st.prefs.is_custom_pinned) {
      const resetBtn = el("button", "ag-btn ag-reset-btn", "↺");
      resetBtn.type = "button";
      resetBtn.setAttribute("aria-label", window.AGI18n.t("theme_reset_title"));
      resetBtn.dataset.tip = window.AGI18n.t("theme_reset_title");
      resetBtn.addEventListener("click", () => window.AGThemeManager.resetThemeToDefault());
      wrap.appendChild(resetBtn);
    }

    const schemeWrap = el("label", "ag-lang-wrap");
    schemeWrap.appendChild(el("span", "ag-lang-label", window.AGI18n.t("lbl_theme")));
    const schemeSel = el("select", "ag-lang-select");
    schemeSel.dataset.control = "scheme";
    schemeSel.setAttribute("aria-label", window.AGI18n.t("lbl_theme"));
    (window.AGRegistry.COLOR_SCHEMES || []).forEach((s) => {
      const opt = el("option", "", window.AGI18n.t(s.labelKey));
      opt.value = s.id;
      if ((st.prefs.color_scheme || "dark") === s.id) opt.selected = true;
      schemeSel.appendChild(opt);
    });
    schemeSel.addEventListener("change", () => window.AGThemeManager.setColorScheme(schemeSel.value));
    schemeWrap.appendChild(schemeSel);
    schemeWrap.appendChild(makeTipIcon(window.AGI18n.t("tip_theme")));
    wrap.appendChild(schemeWrap);

    const langWrap = el("label", "ag-lang-wrap");
    langWrap.appendChild(el("span", "ag-lang-label", "Language"));
    const langSel = el("select", "ag-lang-select");
    langSel.dataset.control = "language";
    langSel.setAttribute("aria-label", "Language");
    (window.AGRegistry.LANGUAGES || []).forEach((l) => {
      const opt = el("option", "", l.label);
      opt.value = l.id;
      if ((st.prefs.language || "ru") === l.id) opt.selected = true;
      langSel.appendChild(opt);
    });
    langSel.addEventListener("change", () => window.AGThemeManager.setLanguage(langSel.value));
    langWrap.appendChild(langSel);
    langWrap.appendChild(makeTipIcon(window.AGI18n.t("tip_lang")));
    wrap.appendChild(langWrap);

    container.appendChild(wrap);
  }

  function makeInlineRow(titleText, hintText, helpText, rightNode, extraClass) {
    let cls = "ag-row";
    if (!rightNode) {
      cls += " ag-row-single";
    } else if (
      rightNode.tagName === "SELECT" ||
      (rightNode.classList && (rightNode.classList.contains("ag-control-inline") || rightNode.classList.contains("ag-select-inline")))
    ) {
      cls += " has-inline-control";
    }
    if (extraClass) cls += " " + extraClass;

    const row = el("div", cls);
    const meta = el("div", "ag-row-meta");

    const titleLine = el("div", "ag-title-with-tip", "");
    titleLine.style.flexWrap = "wrap";
    titleLine.appendChild(el("strong", "", titleText));

    if (helpText) {
      titleLine.appendChild(makeTipIcon(helpText));
    }
    meta.appendChild(titleLine);

    if (hintText) {
      const isPath = /[\\/]/.test(hintText);
      meta.appendChild(el("div", isPath ? "muted ag-path" : "muted mono", hintText));
    }

    row.appendChild(meta);
    if (rightNode) row.appendChild(rightNode);
    return row;
  }

  function makeBoolCheckbox(checked, onChange) {
    const chk = el("input");
    chk.type = "checkbox";
    chk.checked = !!checked;
    chk.addEventListener("change", () => onChange(chk.checked, chk));
    return chk;
  }

  async function withBusyButton(btn, busyText, fn) {
    const prev = btn.textContent;
    btn.disabled = true;
    if (busyText) btn.textContent = busyText;
    try {
      await fn();
    } finally {
      btn.disabled = false;
      btn.textContent = prev;
    }
  }

  function formatPostCheckDetail(c, post, st) {
    const t = window.AGI18n.t;
    if (!post) return c.detail || "";
    if (c.id === "plugins") {
      const synced = typeof post.plugins_synced_present === "number" ? post.plugins_synced_present : post.plugins_installed;
      if (Array.isArray(post.missing_names) && post.missing_names.length) {
        return t("post_plugins_missing", { s: synced, e: post.plugins_expected, m: post.missing_names.join(", ") });
      }
      if (post.plugins_local_extra > 0) {
        return t("post_plugins_sync_extra", { s: synced, e: post.plugins_expected, x: post.plugins_local_extra });
      }
      return t("post_plugins_active", { i: post.plugins_installed, e: post.plugins_expected });
    }
    if (c.id === "mcp") {
      const list = Array.isArray(post.mcp_servers) ? post.mcp_servers : [];
      if (!list.length) return t("post_mcp_none");
      const preview = list.slice(0, 5).join(", ") + (list.length > 5 ? `, +${list.length - 5}` : "");
      return t("post_mcp_some", { c: list.length, list: preview });
    }
    if (c.id === "tools" && post.tools) {
      const ok = t("yes_ok");
      const no = t("no_missing");
      return `Python ${post.tools.python || ""} · Git ${post.tools.git ? ok : no} · GH ${post.tools.gh ? ok : no} · Node ${post.tools.node ? ok : no}`;
    }
    if (c.id === "sync" && post.sync_repo) {
      if (!post.sync_repo.present) return t("post_sync_none");
      return `${post.sync_repo.branch || "main"} @ ${post.sync_repo.commit || "?"}`;
    }
    if (c.id === "critic") {
      const ok = t("yes_ok");
      const no = t("no_missing");
      return `Groq=${post.groq_key_set ? ok : no} · OpenRouter=${post.openrouter_key_set ? ok : no}`;
    }
    if (c.id === "self_hosted" && post.self_hosted) {
      const sh = post.self_hosted;
      const lang = (st && st.prefs && st.prefs.language) || "ru";
      const total = typeof sh.total_listeners === "number" ? sh.total_listeners : 0;
      const port = sh.current_port || 47821;
      const ver = sh.current_version || "2.6.0";
      const others = Array.isArray(sh.other_antigravity_panels) ? sh.other_antigravity_panels : [];
      if (!others.length && !sh.port_conflict) {
        if (lang === "en") return `127.0.0.1:${port} active (v${ver}) · ${total} local · no conflicts`;
        if (lang === "zh") return `127.0.0.1:${port} 运行中 (v${ver}) · 本地 ${total} · 无冲突`;
      }
    }
    return c.detail || "";
  }

  function localizeZone(z, st) {
    const t = window.AGI18n.t;
    const oxy = (st && st.legacy && st.legacy.oxypet) || {};
    const syncRepo = (st && st.post && st.post.sync_repo) || {};
    if (z.zone === "local_secrets") {
      return { title: t("zone_local_secrets_title"), storage: t("zone_local_secrets_storage"), sync: t("zone_local_secrets_sync") };
    }
    if (z.zone === "local_runtime") {
      return { title: t("zone_local_runtime_title"), storage: t("zone_local_runtime_storage"), sync: t("zone_local_runtime_sync") };
    }
    if (z.zone === "git_sync_core") {
      return { title: t("zone_git_sync_core_title"), storage: z.storage, sync: t("zone_git_sync_core_sync", { c: syncRepo.commit || "HEAD" }) };
    }
    if (z.zone === "optional_projects") {
      return {
        title: t("zone_optional_projects_title"),
        storage: z.storage,
        sync: oxy.installed ? t("zone_optional_projects_sync_on", { b: oxy.branch || "main", c: oxy.commit || "?" }) : t("zone_optional_projects_sync_off")
      };
    }
    if (z.zone === "cloud_and_account") {
      return { title: t("zone_cloud_and_account_title"), storage: t("zone_cloud_and_account_storage"), sync: t("zone_cloud_and_account_sync") };
    }
    return { title: z.title, storage: z.storage, sync: z.sync };
  }

  // -------------------------------------------------------------------------
  // 1. Обзор и Статус окружения (ровно 4 KPI в ряд без сироты 3+1 и без дубля OxyPet)
  // -------------------------------------------------------------------------
  function renderOverview(container, query) {
    const t = window.AGI18n.t;
    const st = window.AGStore.getState();
    const leg = st.legacy || {};
    const mem = leg.memory_stats || {};
    const so = leg.second_opinion || {};
    const lllm = st.localLlm || {};
    const syncRepo = (st.post && st.post.sync_repo) || {};
    const pluginsCount = Array.isArray(leg.plugins) ? leg.plugins.length : 0;
    const backupsCount = Array.isArray(leg.backups) ? leg.backups.length : 0;

    const lllmShort = !lllm.installed
      ? t("lllm_short_na")
      : lllm.status === "online"
      ? t("lllm_short_on")
      : t("lllm_short_off");

    const kpiGrid = el("div", "ag-grid-cards");
    const cardsData = [
      {
        label: t("kpi_device"),
        val: st.device.id || "local-pc",
        sub: `${st.device.os || "OS"} · Python ${st.device.python || "3.12"}`
      },
      {
        label: t("kpi_plugins_mem"),
        val: t("kpi_plugins_val", { p: pluginsCount, m: mem.total_entries || 0 }),
        sub: `context.db: ${mem.size_kb || 0} KB (mode=ro)`
      },
      {
        label: t("kpi_ai_reserve"),
        val: so.enabled ? `${(so.primary_provider || "groq").toUpperCase()} ON` : t("kpi_critic_off"),
        sub: t("kpi_ai_reserve_sub", { st: lllmShort })
      },
      {
        label: t("kpi_sync_bak"),
        val: syncRepo.present ? `${syncRepo.branch || "main"} @ ${syncRepo.commit || "HEAD"}` : "local",
        sub: t("kpi_backups_sub", { n: backupsCount })
      }
    ];

    cardsData
      .filter((c) => matchesFilter(`${c.label} ${c.val} ${c.sub}`, query))
      .forEach((c) => {
        const card = el("div", "ag-card");
        card.appendChild(el("div", "muted", c.label));
        card.appendChild(el("div", "ag-stat", c.val));
        card.appendChild(el("div", "muted", c.sub));
        kpiGrid.appendChild(card);
      });
    container.appendChild(kpiGrid);

    const actCard = el("div", "ag-card");
    actCard.appendChild(makeHeadingWithTip("h3", t("quick_actions"), t("tip_quick")));
    const bar = el("div", "ag-theme-bar");

    const btnRefresh = el("button", "ag-btn", t("btn_refresh"));
    btnRefresh.type = "button";
    btnRefresh.addEventListener("click", () =>
      withBusyButton(btnRefresh, "...", async () => {
        try {
          await window.AGStore.refreshAll();
          window.AGStore.logTask("State refreshed");
        } catch (err) {
          window.AGStore.showToast(err.message, true);
        }
      })
    );
    bar.appendChild(btnRefresh);

    const btnSnap = el("button", "ag-btn ag-btn-primary", t("btn_snapshot"));
    btnSnap.type = "button";
    btnSnap.addEventListener("click", () =>
      withBusyButton(btnSnap, "...", async () => {
        try {
          const res = await window.AGApi.runBackup("manual-panel");
          window.AGStore.updateLegacy({ backups: res.backups || [] });
          window.AGStore.logTask("Snapshot created (backup.ps1)");
          window.AGStore.showToast(t("bk_saved_toast"));
        } catch (err) {
          window.AGStore.showToast(err.message, true);
        }
      })
    );
    bar.appendChild(btnSnap);

    const btnPush = el("button", "ag-btn", t("btn_push"));
    btnPush.type = "button";
    btnPush.addEventListener("click", () =>
      withBusyButton(btnPush, "...", async () => {
        try {
          await window.AGApi.runSync("push");
          await window.AGStore.refreshAll();
          window.AGStore.logTask("Git Push completed");
          window.AGStore.showToast("Git Push OK");
        } catch (err) {
          window.AGStore.showToast(err.message, true);
        }
      })
    );
    bar.appendChild(btnPush);

    const btnPull = el("button", "ag-btn", t("btn_pull"));
    btnPull.type = "button";
    btnPull.addEventListener("click", () =>
      withBusyButton(btnPull, "Pull...", async () => {
        try {
          await window.AGApi.runSync("pull");
          await window.AGStore.refreshAll();
          window.AGStore.logTask("Git Pull completed");
          window.AGStore.showToast(t("pull_done_toast"));
        } catch (err) {
          window.AGStore.showToast(err.message, true);
        }
      })
    );
    bar.appendChild(btnPull);
    actCard.appendChild(bar);
    container.appendChild(actCard);

    const postCard = el("div", "ag-card");
    const post = st.post;
    const postHdr = el("div", "ag-toolbar");
    const postTitle = makeHeadingWithTip("h3", t("post_title"), t("tip_post"));
    const postRight = el("div", "ag-theme-bar");
    if (post) {
      postRight.appendChild(
        el("span", `ag-pill ${post.post_status === "PASS" ? "ag-pill-ok" : "ag-pill-warn"}`, window.AGRegistry.formatPostBadge(post))
      );
    }
    const btnPost = el("button", "ag-btn", t("post_recheck"));
    btnPost.type = "button";
    btnPost.addEventListener("click", () =>
      withBusyButton(btnPost, "...", async () => {
        try {
          const res = await window.AGApi.getPost();
          window.AGStore.setPost(res);
          window.AGStore.logTask(`${t("env_short")}: ${window.AGRegistry.formatPostBadge(res)}`);
        } catch (err) {
          window.AGStore.showToast(err.message, true);
        }
      })
    );
    postRight.appendChild(btnPost);
    postHdr.appendChild(postTitle);
    postHdr.appendChild(postRight);
    postCard.appendChild(postHdr);

    if (post && Array.isArray(post.checks)) {
      const pGrid = el("div", "ag-post-grid");
      post.checks
        .filter((c) => c.id !== "oxypet")
        .filter((c) => {
          const checkKey = "check_" + c.id;
          const locLabel = t(checkKey);
          const labelText = locLabel !== checkKey ? locLabel : c.label;
          const detailText = formatPostCheckDetail(c, post, st);
          return matchesFilter(`${labelText} ${detailText} ${c.status}`, query);
        })
        .forEach((c) => {
          const cls = c.status === "ok" ? "ag-pill-ok" : c.status === "warn" ? "ag-pill-warn" : "ag-pill-accent";
          const checkKey = "check_" + c.id;
          const localizedLabel = t(checkKey);
          const labelText = localizedLabel !== checkKey ? localizedLabel : c.label;
          const detailText = formatPostCheckDetail(c, post, st);
          pGrid.appendChild(makeInlineRow(labelText, detailText, "", el("span", `ag-pill ${cls}`, c.status.toUpperCase())));
        });
      postCard.appendChild(pGrid);
    } else {
      postCard.appendChild(el("div", "muted", t("post_hint")));
    }
    container.appendChild(postCard);
  }

  // -------------------------------------------------------------------------
  // 2. Smart Router и Safety Gate (разделён на 2 быстрые подвкладки)
  // -------------------------------------------------------------------------
  function renderAiSafety(container, query) {
    const t = window.AGI18n.t;
    const st = window.AGStore.getState();
    const sr = (st.legacy && st.legacy.smart_router) || {};
    const mea = (st.legacy && st.legacy.model_escalation) || {};
    const wmcp = (st.legacy && st.legacy.windows_mcp) || {};
    const so = (st.legacy && st.legacy.second_opinion) || {};
    const activeTab = st.aiSafetyTab || "routing";
    const showBothForSearch = !!query;

    const subtabs = el("div", "ag-subtabs");
    subtabs.setAttribute("role", "tablist");
    [
      ["routing", `🧠 ${t("ai_tab_routing")}`],
      ["protection", `🛡️ ${t("ai_tab_protection")}`]
    ].forEach(([tabId, label]) => {
      const btn = el("button", "ag-subtab-btn" + (activeTab === tabId ? " active" : ""), label);
      btn.type = "button";
      btn.setAttribute("role", "tab");
      btn.setAttribute("aria-selected", activeTab === tabId ? "true" : "false");
      btn.addEventListener("click", () => {
        if (window.AGStore.setAiSafetyTab) {
          window.AGStore.setAiSafetyTab(tabId);
        } else {
          st.aiSafetyTab = tabId;
          renderSection("ai_safety", container, { filterQuery: query });
        }
      });
      subtabs.appendChild(btn);
    });
    container.appendChild(subtabs);

    const saveSrField = async (patch, label, chkEl, revertFn) => {
      try {
        const res = await window.AGApi.saveSmartRouter(patch);
        window.AGStore.updateLegacy({ smart_router: res.smart_router });
        window.AGStore.logTask(`Smart Router: ${label}`);
        window.AGStore.showToast(t("sr_saved_toast"));
        return true;
      } catch (err) {
        if (chkEl) chkEl.checked = !chkEl.checked;
        if (revertFn) revertFn();
        window.AGStore.showToast(err.message, true);
        return false;
      }
    };

    // --- Подвкладка 1: Маршрутизация и AI-модели ---
    if (activeTab === "routing" || showBothForSearch) {
      const routingGridTop = el("div", "ag-grid-2");

      // 1A. Smart Router
      const srCard = el("div", "ag-card");
      srCard.appendChild(makeHeadingWithTip("h3", t("sr_card_title"), t("tip_sr")));
      if (sr.installed === false) {
        srCard.appendChild(el("div", "ag-locked-banner", t("sr_missing_banner")));
      }

      [
        ["auto_routing", t("sr_auto_title"), t("sr_auto_help")],
        ["pro_escalation", t("sr_pro_title"), t("sr_pro_help")],
        ["show_badge", t("sr_badge_title"), t("sr_badge_help")],
        ["preflight_ai", t("sr_preflight_title"), t("sr_preflight_help")],
        ["overkill_lock", t("sr_lock_title"), t("sr_lock_help")]
      ]
        .filter(([k, lbl]) => matchesFilter(`${k} ${lbl}`, query))
        .forEach(([key, title, help]) => {
          const valDefault = key === "show_badge" ? (sr[key] !== false) : !!sr[key];
          const chk = makeBoolCheckbox(valDefault, (val, elChk) => saveSrField({ [key]: val }, `${key}=${val}`, elChk));
          srCard.appendChild(makeInlineRow(title, "", help, chk));
        });

      if (matchesFilter(`plugin_profile ${t("sr_profile_title")}`, query)) {
        const selProfile = el("select", "ag-select ag-control-inline");
        selProfile.setAttribute("aria-label", t("sr_profile_title"));
        [
          ["economy", t("sr_profile_economy")],
          ["standard", t("sr_profile_standard")],
          ["ui", t("sr_profile_ui")],
          ["marathon", t("sr_profile_marathon")]
        ].forEach(([v, lbl]) => {
          const o = el("option", "", lbl);
          o.value = v;
          if ((sr.plugin_profile || "standard") === v) o.selected = true;
          selProfile.appendChild(o);
        });
        let prevProfile = selProfile.value;
        selProfile.addEventListener("change", async () => {
          const nextVal = selProfile.value;
          const ok = await saveSrField({ plugin_profile: nextVal }, `plugin_profile=${nextVal}`, null, () => {
            selProfile.value = prevProfile;
          });
          if (ok) prevProfile = nextVal;
        });
        srCard.appendChild(makeInlineRow(t("sr_profile_title"), "", t("sr_profile_help"), selProfile));

        const plugins = Array.isArray(sr.plugins) ? sr.plugins : [];
        if (plugins.length) {
          let okCount = 0;
          let extraCount = 0;
          let needCount = 0;
          const chipGrid = el("div", "ag-chip-grid");

          plugins.forEach((p) => {
            let dot = "🟢";
            let stateLbl = t("sr_plug_on");
            let chipCls = "chip-ok";
            let pillCls = "ag-pill-ok";

            if (!p.installed) {
              dot = "⚪";
              stateLbl = t("sr_plug_absent");
              chipCls = "chip-muted";
              pillCls = "";
            } else if (p.enabled && p.wanted) {
              okCount += 1;
              dot = "🟢";
              stateLbl = t("sr_plug_on");
              chipCls = "chip-ok";
              pillCls = "ag-pill-ok";
            } else if (p.enabled && !p.wanted) {
              extraCount += 1;
              dot = "🟠";
              stateLbl = t("sr_plug_extra");
              chipCls = "chip-warn";
              pillCls = "ag-pill-warn";
            } else if (!p.enabled && p.wanted) {
              needCount += 1;
              dot = "🟡";
              stateLbl = t("sr_plug_need");
              chipCls = "chip-warn";
              pillCls = "ag-pill-warn";
            } else {
              dot = "⚪";
              stateLbl = t("sr_plug_off");
              chipCls = "chip-muted";
              pillCls = "";
            }

            const chip = el("div", `ag-chip ${chipCls}`);
            chip.title = `${p.name} — ${p.wanted ? t("sr_plug_wanted") : t("sr_plug_not_wanted")}`;
            chip.appendChild(el("span", "ag-chip-name", `${dot} ${p.name}`));
            chip.appendChild(el("span", `ag-pill ${pillCls}`, stateLbl));
            chipGrid.appendChild(chip);
          });

          const summaryLine = el("div", "muted", t("sr_profile_summary", { ok: okCount, extra: extraCount, need: needCount }));
          summaryLine.style.marginTop = "2px";
          srCard.appendChild(summaryLine);
          srCard.appendChild(chipGrid);
          srCard.appendChild(el("div", "muted", t("sr_profile_note")));
        }
      }

      [
        ["trivial_max_chars", t("sr_trivial_title"), 40, 200, 5],
        ["deep_min_chars", t("sr_deep_title"), 200, 1000, 25]
      ].forEach(([key, title, minV, maxV, stepV]) => {
        if (!matchesFilter(`${key} ${title}`, query)) return;
        const box = el("div", "ag-row ag-row-single");
        const meta = el("div", "ag-row-meta");
        const top = el("div", "ag-toolbar");
        top.style.marginBottom = "4px";
        top.appendChild(el("strong", "", title));
        const badge = el("span", "ag-pill ag-pill-accent", t("unit_chars", { n: sr[key] || minV }));
        top.appendChild(badge);
        meta.appendChild(top);
        let prevVal = String(sr[key] || minV);
        const rng = el("input", "ag-range");
        rng.type = "range";
        rng.min = String(minV);
        rng.max = String(maxV);
        rng.step = String(stepV);
        rng.value = prevVal;
        rng.addEventListener("input", () => {
          badge.textContent = t("unit_chars", { n: rng.value });
        });
        rng.addEventListener("change", async () => {
          const nextVal = rng.value;
          const ok = await saveSrField({ [key]: Number(nextVal) }, key, null, () => {
            rng.value = prevVal;
            badge.textContent = t("unit_chars", { n: prevVal });
          });
          if (ok) prevVal = nextVal;
        });
        meta.appendChild(rng);
        box.appendChild(meta);
        srCard.appendChild(box);
      });
      routingGridTop.appendChild(srCard);

      // 1B. Model Escalation Advisor (step="0.1" so 2.5s lands on grid!)
      const meaCard = el("div", "ag-card");
      meaCard.appendChild(makeHeadingWithTip("h3", t("mea_card_title"), t("tip_mea")));
      if (mea.installed === false) {
        meaCard.appendChild(el("div", "ag-locked-banner", t("mea_missing_banner")));
      }
      const saveMea = async (patch, label, chkEl, revertFn, customToast) => {
        try {
          const res = await window.AGApi.saveModelEscalation(patch);
          window.AGStore.updateLegacy({ model_escalation: res.model_escalation });
          window.AGStore.logTask(`Model Escalation Advisor: ${label}`);
          window.AGStore.showToast(customToast || t("mea_saved_toast"));
          return true;
        } catch (err) {
          if (chkEl) chkEl.checked = !chkEl.checked;
          if (revertFn) revertFn();
          window.AGStore.showToast(err.message, true);
          return false;
        }
      };

      [
        ["enabled", t("mea_enable_title"), t("mea_enable_help"), mea.enabled !== false],
        ["sub_llm_enabled", t("mea_sub_title"), t("mea_sub_help"), mea.sub_llm_enabled !== false],
        ["pause_before_run", t("mea_pause_title"), t("mea_pause_help"), !!mea.pause_before_run]
      ]
        .filter(([k, lbl]) => matchesFilter(`${k} ${lbl}`, query))
        .forEach(([key, title, help, val]) => {
          const chk = makeBoolCheckbox(val, (nextVal, elChk) => saveMea({ [key]: nextVal }, `${key}=${nextVal}`, elChk));
          meaCard.appendChild(makeInlineRow(title, "", help, chk));
        });

      const mtBox = el("div", "ag-row ag-row-single");
      const mtMeta = el("div", "ag-row-meta");
      const mtTop = el("div", "ag-toolbar");
      mtTop.style.marginBottom = "4px";
      mtTop.appendChild(el("strong", "", t("mea_timeout_title")));
      let prevMeaTimeout = Number(mea.timeout_seconds || 2.5).toFixed(1);
      const mtBadge = el("span", "ag-pill ag-pill-accent", t("unit_sec", { n: prevMeaTimeout }));
      mtTop.appendChild(mtBadge);
      mtMeta.appendChild(mtTop);
      const mtRng = el("input", "ag-range");
      mtRng.type = "range";
      mtRng.min = "0.8";
      mtRng.max = "6.0";
      mtRng.step = "0.1";
      mtRng.value = prevMeaTimeout;
      mtRng.addEventListener("input", () => {
        mtBadge.textContent = t("unit_sec", { n: Number(mtRng.value).toFixed(1) });
      });
      mtRng.addEventListener("change", async () => {
        const nextVal = Number(mtRng.value).toFixed(1);
        const ok = await saveMea({ timeout_seconds: Number(nextVal) }, `timeout=${nextVal}`, null, () => {
          mtRng.value = prevMeaTimeout;
          mtBadge.textContent = t("unit_sec", { n: prevMeaTimeout });
        });
        if (ok) prevMeaTimeout = nextVal;
      });
      mtMeta.appendChild(mtRng);
      mtBox.appendChild(mtMeta);
      meaCard.appendChild(mtBox);

      const btnClearCache = el("button", "ag-btn", t("mea_btn_clear_cache"));
      btnClearCache.type = "button";
      btnClearCache.addEventListener("click", () =>
        withBusyButton(btnClearCache, "...", async () => {
          await saveMea({ clear_cache: true }, "cache cleared", null, null, t("mea_cache_cleared_toast"));
        })
      );
      meaCard.appendChild(
        makeInlineRow(
          t("mea_cache_row", { n: mea.cache_entries || 0 }),
          "",
          `${t("mea_cache_help")} (%TEMP%/ag_model_escalation_cache.json)`,
          btnClearCache
        )
      );
      routingGridTop.appendChild(meaCard);
      container.appendChild(routingGridTop);

      // 1C + 1D. Second Opinion + Local LLM ("Запасная дверь" :8080)
      const routingGridBottom = el("div", "ag-grid-2");

      const soCard = el("div", "ag-card");
      soCard.appendChild(makeHeadingWithTip("h3", t("so_card_title"), t("tip_so")));
      const saveSo = async (patch, label, chkEl) => {
        try {
          const res = await window.AGApi.saveSecondOpinion(patch);
          window.AGStore.updateLegacy({ second_opinion: res.second_opinion });
          window.AGStore.logTask(`Second Opinion: ${label}`);
          window.AGStore.showToast(t("so_saved_toast"));
          return true;
        } catch (err) {
          if (chkEl) chkEl.checked = !chkEl.checked;
          window.AGStore.showToast(err.message, true);
          return false;
        }
      };

      soCard.appendChild(
        makeInlineRow(t("so_enable_title"), "", t("so_enable_sub"), makeBoolCheckbox(!!so.enabled, (v, elChk) => saveSo({ enabled: v }, `enabled=${v}`, elChk)))
      );
      soCard.appendChild(
        makeInlineRow(t("so_failover_title"), "", t("so_failover_sub"), makeBoolCheckbox(!!so.auto_failover, (v, elChk) => saveSo({ auto_failover: v }, `failover=${v}`, elChk)))
      );
      soCard.appendChild(
        makeInlineRow(
          t("so_local_fb_title"),
          "",
          t("so_local_fb_help"),
          makeBoolCheckbox(so.local_llm_fallback !== false, (v, elChk) => saveSo({ local_llm_fallback: v }, `local_llm_fallback=${v}`, elChk))
        )
      );

      const form = el("div", "ag-form-grid");
      const selProv = el("select", "ag-select");
      [["groq", t("so_prov_groq")], ["openrouter", t("so_prov_or")]].forEach(([v, lbl]) => {
        const o = el("option", "", lbl);
        o.value = v;
        if (so.primary_provider === v) o.selected = true;
        selProv.appendChild(o);
      });
      let prevProv = so.primary_provider || "groq";
      selProv.addEventListener("change", async () => {
        const nextVal = selProv.value;
        const ok = await saveSo({ primary_provider: nextVal }, `primary=${nextVal}`);
        if (ok) prevProv = nextVal;
        else selProv.value = prevProv;
      });
      form.appendChild(selProv);

      const selGroq = el("select", "ag-select");
      const groqPresets = ["openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b"];
      const groqList = so.groq_model && !groqPresets.includes(so.groq_model) ? [so.groq_model, ...groqPresets] : groqPresets;
      groqList.forEach((m) => {
        const o = el("option", "", `Groq: ${m}`);
        o.value = m;
        if (so.groq_model === m) o.selected = true;
        selGroq.appendChild(o);
      });
      let prevGroq = selGroq.value;
      selGroq.addEventListener("change", async () => {
        const nextVal = selGroq.value;
        const ok = await saveSo({ groq_model: nextVal }, `groq_model=${nextVal}`);
        if (ok) prevGroq = nextVal;
        else selGroq.value = prevGroq;
      });
      form.appendChild(selGroq);

      const selOr = el("select", "ag-select");
      const orPresets = ["openrouter/free", "meta-llama/llama-3.3-70b-instruct:free", "google/gemma-3-27b-it:free"];
      const orList = so.openrouter_model && !orPresets.includes(so.openrouter_model) ? [so.openrouter_model, ...orPresets] : orPresets;
      orList.forEach((m) => {
        const o = el("option", "", `OR: ${m}`);
        o.value = m;
        if (so.openrouter_model === m) o.selected = true;
        selOr.appendChild(o);
      });
      let prevOr = selOr.value;
      selOr.addEventListener("change", async () => {
        const nextVal = selOr.value;
        const ok = await saveSo({ openrouter_model: nextVal }, `or_model=${nextVal}`);
        if (ok) prevOr = nextVal;
        else selOr.value = prevOr;
      });
      form.appendChild(selOr);
      soCard.appendChild(form);

      const keyForm = el("div", "ag-form-grid");
      const inGroq = el("input", "ag-input");
      inGroq.type = "password";
      inGroq.placeholder = so.groq_key_set ? t("so_groq_set") : t("so_groq_unset");
      const inOr = el("input", "ag-input");
      inOr.type = "password";
      inOr.placeholder = so.openrouter_key_set ? t("so_or_set") : t("so_or_unset");
      keyForm.appendChild(inGroq);
      keyForm.appendChild(inOr);
      soCard.appendChild(keyForm);

      const soActions = el("div", "ag-theme-bar");
      const btnSaveKeys = el("button", "ag-btn ag-btn-primary", t("so_btn_save_keys"));
      btnSaveKeys.type = "button";
      btnSaveKeys.addEventListener("click", async () => {
        const gKey = inGroq.value.trim();
        const oKey = inOr.value.trim();
        if (!gKey && !oKey) {
          window.AGStore.showToast(t("so_keys_empty"), true);
          return;
        }
        const ok = await saveSo({ groq_api_key: gKey, openrouter_api_key: oKey }, "API keys updated");
        if (ok) {
          inGroq.value = "";
          inOr.value = "";
        }
      });
      soActions.appendChild(btnSaveKeys);

      const btnTest = el("button", "ag-btn", t("so_btn_test"));
      btnTest.type = "button";
      const testStatus = el("span", "muted mono", "");
      btnTest.addEventListener("click", () =>
        withBusyButton(btnTest, t("so_btn_testing"), async () => {
          try {
            const res = await window.AGApi.testSecondOpinion("auto");
            if (res.ok) {
              testStatus.textContent = `OK: ${res.provider_used} (${res.model_used}, ${res.latency_ms} ms)`;
              window.AGStore.logTask(`Second Opinion test OK: ${res.provider_used} ${res.latency_ms}ms`);
            } else {
              testStatus.textContent = t("so_err_prefix", { e: res.error || "failed" });
              window.AGStore.showToast(res.error || "Second Opinion error", true);
            }
          } catch (err) {
            testStatus.textContent = err.message;
            window.AGStore.showToast(err.message, true);
          }
        })
      );
      soActions.appendChild(btnTest);
      soActions.appendChild(testStatus);
      soCard.appendChild(soActions);
      routingGridBottom.appendChild(soCard);

      // Local LLM ("Запасная дверь", 127.0.0.1:8080) — repaired on standard helpers!
      const lllm = st.localLlm || {
        installed: false,
        status: "offline",
        url: "http://127.0.0.1:8080",
        display_name: "Qwen3.6-35B-A3B UD-Q3_K_M",
        idle_timeout_minutes: 15,
        allowed_timeouts: [0, 5, 10, 15, 30, 60]
      };
      const lllmCard = el("div", "ag-card");
      let lllmBadgeText = t("lllm_status_offline");
      let lllmPillCls = "ag-pill";
      if (!lllm.installed) {
        lllmBadgeText = t("lllm_status_missing");
        lllmPillCls = "ag-pill ag-pill-warn";
      } else if (lllm.status === "online") {
        lllmBadgeText = t("lllm_status_online");
        lllmPillCls = "ag-pill ag-pill-ok";
      } else if (lllm.status === "starting") {
        lllmBadgeText = t("lllm_status_starting");
        lllmPillCls = "ag-pill ag-pill-warn";
      }
      const lllmHdr = el("div", "ag-toolbar");
      lllmHdr.appendChild(makeHeadingWithTip("h3", t("lllm_title"), t("lllm_help")));
      lllmHdr.appendChild(el("span", lllmPillCls, lllmBadgeText));
      lllmCard.appendChild(lllmHdr);

      const lllmMeta = el("div", "muted mono", `${lllm.display_name || lllm.model || ""} · ${lllm.url || "http://127.0.0.1:8080"}`);
      lllmMeta.style.marginBottom = "10px";
      lllmCard.appendChild(lllmMeta);

      if (!lllm.installed) {
        const hint = el("div", "muted ag-path", t("lllm_missing_hint", { root: lllm.root || "local-llm" }));
        hint.style.marginBottom = "10px";
        lllmCard.appendChild(hint);
      } else if (lllm.status === "online" && typeof lllm.idle_remaining_seconds === "number" && lllm.idle_timeout_minutes > 0) {
        const remMin = Math.max(1, Math.ceil(lllm.idle_remaining_seconds / 60));
        const remEl = el("div", "muted", t("lllm_idle_rem", { m: remMin }));
        remEl.style.marginBottom = "10px";
        lllmCard.appendChild(remEl);
      }

      const selIdle = el("select", "ag-select ag-control-inline");
      selIdle.setAttribute("aria-label", t("lllm_idle_label"));
      const idleOpts = Array.isArray(lllm.allowed_timeouts) && lllm.allowed_timeouts.length
        ? lllm.allowed_timeouts.slice()
        : [0, 5, 10, 15, 30, 60];
      const curIdle = typeof lllm.idle_timeout_minutes === "number" ? lllm.idle_timeout_minutes : 15;
      if (!idleOpts.includes(curIdle)) idleOpts.push(curIdle);
      idleOpts.forEach((m) => {
        const opt = el("option", "", m === 0 ? t("lllm_idle_off") : t("lllm_idle_min", { m }));
        opt.value = String(m);
        if (m === curIdle) opt.selected = true;
        selIdle.appendChild(opt);
      });
      let prevIdle = selIdle.value;
      selIdle.addEventListener("change", async () => {
        const nextVal = Number(selIdle.value);
        try {
          const res = await window.AGApi.saveLocalLlmConfig({ idle_timeout_minutes: nextVal });
          if (res && res.local_llm) window.AGStore.setLocalLlm(res.local_llm);
          prevIdle = selIdle.value;
          window.AGStore.logTask(`Local LLM idle_timeout=${nextVal}m`);
          window.AGStore.showToast(t("saved_toast"));
        } catch (err) {
          selIdle.value = prevIdle;
          window.AGStore.showToast(err.message, true);
        }
      });
      lllmCard.appendChild(makeInlineRow(t("lllm_idle_label"), "", t("lllm_idle_help"), selIdle));

      const lllmActions = el("div", "ag-theme-bar");
      lllmActions.style.marginTop = "4px";
      const btnStartLllm = el("button", "ag-btn ag-btn-primary", t("lllm_btn_start"));
      btnStartLllm.type = "button";
      btnStartLllm.disabled = !lllm.installed || lllm.status === "online" || lllm.status === "starting";
      btnStartLllm.addEventListener("click", () =>
        withBusyButton(btnStartLllm, t("lllm_btn_starting"), async () => {
          try {
            const res = await window.AGApi.startLocalLlm();
            if (res && res.local_llm) window.AGStore.setLocalLlm(res.local_llm);
            if (!res.ok) {
              window.AGStore.showToast(res.error || "Start failed", true);
              return;
            }
            if (lllmPolling) return;
            lllmPolling = true;
            window.AGStore.logTask("Local LLM starting (127.0.0.1:8080)...");
            try {
              for (let i = 0; i < 45; i++) {
                await new Promise((r) => setTimeout(r, 2000));
                const stNow = await window.AGApi.getLocalLlm();
                window.AGStore.setLocalLlm(stNow);
                if (stNow.status === "online" || stNow.status === "offline") break;
              }
            } finally {
              lllmPolling = false;
            }
          } catch (err) {
            window.AGStore.showToast(err.message, true);
          }
        })
      );
      lllmActions.appendChild(btnStartLllm);

      const btnStopLllm = el("button", "ag-btn", t("lllm_btn_stop"));
      btnStopLllm.type = "button";
      btnStopLllm.disabled = lllm.status === "offline";
      btnStopLllm.addEventListener("click", () =>
        withBusyButton(btnStopLllm, t("lllm_btn_stopping"), async () => {
          try {
            const res = await window.AGApi.stopLocalLlm();
            if (res && res.local_llm) window.AGStore.setLocalLlm(res.local_llm);
            window.AGStore.logTask("Local LLM unloaded from VRAM/RAM");
            window.AGStore.showToast(t("lllm_status_offline"));
          } catch (err) {
            window.AGStore.showToast(err.message, true);
          }
        })
      );
      lllmActions.appendChild(btnStopLllm);

      const btnRefLllm = el("button", "ag-btn", t("lllm_btn_refresh"));
      btnRefLllm.type = "button";
      btnRefLllm.addEventListener("click", async () => {
        try {
          const stNow = await window.AGApi.getLocalLlm();
          window.AGStore.setLocalLlm(stNow);
        } catch (err) {
          window.AGStore.showToast(err.message, true);
        }
      });
      lllmActions.appendChild(btnRefLllm);

      lllmCard.appendChild(lllmActions);
      routingGridBottom.appendChild(lllmCard);
      container.appendChild(routingGridBottom);
    }

    // --- Подвкладка 2: Защита и Десктоп ---
    if (activeTab === "protection" || showBothForSearch) {
      const protGrid = el("div", "ag-grid-2");

      // 2A. Safety Gate
      const sgCard = el("div", "ag-card");
      sgCard.appendChild(makeHeadingWithTip("h3", t("sg_card_title"), t("tip_sg")));
      const sgChk = makeBoolCheckbox(!!sr.safety_gate, (val, elChk) => saveSrField({ safety_gate: val }, "safety_gate", elChk));
      sgCard.appendChild(
        makeInlineRow(
          t("sg_master_title"),
          t("sg_master_sub"),
          t("sg_master_help"),
          sgChk
        )
      );
      sgCard.appendChild(el("div", "ag-locked-banner", t("sg_locked_banner")));

      const checkGrid = el("div", "ag-check-grid");
      [
        ["guard_ssh", t("guard_ssh")],
        ["guard_kernel", t("guard_kernel")],
        ["guard_services", t("guard_services")],
        ["guard_db", t("guard_db")],
        ["guard_git", t("guard_git")],
        ["guard_registry", t("guard_registry")]
      ]
        .filter(([k, lbl]) => matchesFilter(`${k} ${lbl}`, query))
        .forEach(([key, label]) => {
          const lbl = el("label", "ag-check-item");
          const chk = makeBoolCheckbox(!!sr[key], (val, elChk) => saveSrField({ [key]: val }, key, elChk));
          lbl.appendChild(chk);
          lbl.appendChild(el("span", "", label));
          checkGrid.appendChild(lbl);
        });
      sgCard.appendChild(checkGrid);
      protGrid.appendChild(sgCard);

      // 2B. Windows-MCP
      const wCard = el("div", "ag-card");
      wCard.appendChild(makeHeadingWithTip("h3", t("wmcp_card_title"), t("tip_wmcp")));
      const saveWmcp = async (patch, label, chkEl, revertFn) => {
        try {
          const res = await window.AGApi.saveWindowsMcp(patch);
          window.AGStore.updateLegacy({ windows_mcp: res.windows_mcp });
          window.AGStore.logTask(`Windows-MCP: ${label}`);
          window.AGStore.showToast(t("wmcp_saved_toast"));
          return true;
        } catch (err) {
          if (chkEl) chkEl.checked = !chkEl.checked;
          if (revertFn) revertFn();
          window.AGStore.showToast(err.message, true);
          return false;
        }
      };
      const wChk = makeBoolCheckbox(!!wmcp.enabled, (val, elChk) => saveWmcp({ enabled: val }, `enabled=${val}`, elChk));
      wCard.appendChild(makeInlineRow(t("wmcp_enable_title"), "", t("wmcp_enable_help"), wChk));

      const polWrap = el("div", "ag-row ag-row-single");
      const polMeta = el("div", "ag-row-meta");
      polMeta.appendChild(el("strong", "", t("wmcp_policy_title")));
      const seg = el("div", "ag-segmented");
      ["relaxed", "balanced", "strict"].forEach((p) => {
        const b = el("button", "ag-seg-btn" + (wmcp.policy === p ? " active" : ""), p);
        b.type = "button";
        b.addEventListener("click", () => saveWmcp({ policy: p }, `policy=${p}`));
        seg.appendChild(b);
      });
      polMeta.appendChild(seg);
      polWrap.appendChild(polMeta);
      wCard.appendChild(polWrap);

      const tBox = el("div", "ag-row ag-row-single");
      const tMeta = el("div", "ag-row-meta");
      const tTop = el("div", "ag-toolbar");
      tTop.style.marginBottom = "4px";
      tTop.appendChild(el("strong", "", t("wmcp_timeout_title")));
      const tBadge = el("span", "ag-pill ag-pill-accent", t("unit_sec", { n: wmcp.idle_timeout_seconds || 10 }));
      tTop.appendChild(tBadge);
      tMeta.appendChild(tTop);
      let prevTimeout = String(wmcp.idle_timeout_seconds || 10);
      const tRng = el("input", "ag-range");
      tRng.type = "range";
      tRng.min = "3";
      tRng.max = "60";
      tRng.step = "1";
      tRng.value = prevTimeout;
      tRng.addEventListener("input", () => {
        tBadge.textContent = t("unit_sec", { n: tRng.value });
      });
      tRng.addEventListener("change", async () => {
        const nextTimeout = tRng.value;
        const ok = await saveWmcp({ idle_timeout_seconds: Number(nextTimeout) }, `timeout=${nextTimeout}`, null, () => {
          tRng.value = prevTimeout;
          tBadge.textContent = t("unit_sec", { n: prevTimeout });
        });
        if (ok) prevTimeout = nextTimeout;
      });
      tMeta.appendChild(tRng);
      tBox.appendChild(tMeta);
      wCard.appendChild(tBox);
      protGrid.appendChild(wCard);

      container.appendChild(protGrid);
    }
  }

  // -------------------------------------------------------------------------
  // 3. Аудит синхронизации сборок (plugin-sync-audit с защитой от даунгрейда), Плагины и OxyPet
  // -------------------------------------------------------------------------
  function renderPlugins(container, query) {
    const t = window.AGI18n.t;
    const st = window.AGStore.getState();
    const leg = st.legacy || {};
    const psa = leg.plugin_sync_audit || {};
    const oxy = leg.oxypet || {};
    const plugins = Array.isArray(leg.plugins) ? leg.plugins : [];

    if (matchesFilter(`plugin-sync-audit plugins_manifest.json ${t("psa_card_title")}`, query) || query) {
      const psaCard = el("div", "ag-card");
      const psaHdr = el("div", "ag-toolbar");
      psaHdr.appendChild(makeHeadingWithTip("h3", t("psa_card_title"), t("tip_psa")));

      const syncStatus = psa.sync_status || "no_manifest";
      const statusMap = {
        in_sync: ["ag-pill-ok", t("psa_status_in_sync")],
        out_of_sync: ["ag-pill-warn", t("psa_status_out_of_sync")],
        local_newer: ["ag-pill-accent", t("psa_status_local_newer")],
        kept_local: ["ag-pill-accent", t("psa_status_kept_local")],
        integrity_error: ["ag-pill-danger", t("psa_status_integrity_err")],
        no_manifest: ["ag-pill-accent", t("psa_status_no_manifest")]
      };
      const [pillCls, pillText] = statusMap[syncStatus] || statusMap.no_manifest;
      psaHdr.appendChild(el("span", `ag-pill ${pillCls}`, pillText));
      psaCard.appendChild(psaHdr);

      const mVer = psa.manifest_version || "";
      const bSha = (psa.bundle_sha256 || "").slice(0, 12);
      const counts = psa.counts || {};
      const metaText = mVer
        ? t("psa_meta_line", { v: mVer, sha: bSha || "—", u: counts.unchanged || 0 })
        : t("psa_meta_none");
      psaCard.appendChild(el("div", "muted mono", metaText));

      if ((counts.local_newer || 0) > 0) {
        const guardBanner = el("div", "ag-locked-banner", t("psa_local_newer_hint"));
        guardBanner.style.marginTop = "8px";
        psaCard.appendChild(guardBanner);
      }

      const bar = el("div", "ag-theme-bar");
      bar.style.marginTop = "8px";
      bar.style.marginBottom = "8px";

      const btnCheck = el("button", "ag-btn", t("psa_btn_check"));
      btnCheck.type = "button";
      btnCheck.addEventListener("click", () =>
        withBusyButton(btnCheck, t("psa_btn_checking"), async () => {
          try {
            const pullAllowed = !st.safeMode;
            const res = await window.AGApi.checkPluginSyncAudit(pullAllowed);
            window.AGStore.updateLegacy({ plugin_sync_audit: res.plugin_sync_audit });
            window.AGStore.logTask(`Plugin Sync Audit check: ${res.plugin_sync_audit.sync_status}`);
            window.AGStore.showToast(t("psa_checked_toast"));
          } catch (err) {
            window.AGStore.showToast(err.message, true);
          }
        })
      );
      bar.appendChild(btnCheck);

      const hasLocalNewer = (counts.local_newer || 0) > 0;
      const hasActionable = ((counts.added || 0) + (counts.updated || 0) + (counts.replaced || 0) + (counts.removed || 0)) > 0;
      const btnApply = el("button", "ag-btn ag-btn-primary", t("psa_btn_apply"));
      btnApply.type = "button";
      btnApply.disabled = !psa.manifest_present || !mVer || !hasActionable || hasLocalNewer;
      btnApply.addEventListener("click", () => {
        if (!window.confirm(t("psa_confirm_apply", { v: mVer }))) return;
        withBusyButton(btnApply, t("psa_btn_applying"), async () => {
          try {
            const res = await window.AGApi.applyPluginSyncAudit(mVer, psa.bundle_sha256 || "");
            const patch = { plugin_sync_audit: res.audit };
            if (Array.isArray(res.plugins)) patch.plugins = res.plugins;
            window.AGStore.updateLegacy(patch);
            window.AGStore.logTask(`Plugin Sync Audit applied v${mVer} (${(res.applied || []).length} updated)`);
            window.AGStore.showToast(t("psa_applied_toast", { v: mVer }));
          } catch (err) {
            window.AGStore.showToast(err.message, true);
          }
        });
      });
      bar.appendChild(btnApply);

      const btnKeep = el("button", "ag-btn", t("psa_btn_keep"));
      btnKeep.type = "button";
      btnKeep.disabled = !psa.manifest_present || !mVer || (!hasActionable && syncStatus === "in_sync");
      btnKeep.addEventListener("click", () => {
        if (!window.confirm(t("psa_confirm_keep", { v: mVer }))) return;
        withBusyButton(btnKeep, t("psa_btn_keeping"), async () => {
          try {
            const res = await window.AGApi.keepPluginSyncAudit(mVer, psa.bundle_sha256 || "");
            window.AGStore.updateLegacy({ plugin_sync_audit: res.audit });
            window.AGStore.logTask(`Plugin Sync Audit kept current (deferred v${mVer})`);
            window.AGStore.showToast(t("psa_kept_toast", { v: mVer }));
          } catch (err) {
            window.AGStore.showToast(err.message, true);
          }
        });
      });
      bar.appendChild(btnKeep);
      psaCard.appendChild(bar);

      const changes = Array.isArray(psa.changes) ? psa.changes : [];
      const visibleChanges = changes.filter((ch) =>
        matchesFilter(`${ch.name} ${ch.kind} ${ch.reason} ${(ch.hashtags || []).join(" ")}`, query)
      );
      if (!visibleChanges.length) {
        psaCard.appendChild(el("div", "muted", t("psa_empty_diffs")));
      } else {
        const diffList = el("div", "ag-plugin-list");
        const kindMap = {
          added: ["ag-pill-ok", t("psa_kind_added")],
          updated: ["ag-pill-warn", t("psa_kind_updated")],
          local_newer: ["ag-pill-accent", t("psa_kind_local_newer")],
          replaced: ["ag-pill-warn", t("psa_kind_replaced")],
          removed: ["ag-pill-danger", t("psa_kind_removed")],
          local_only: ["ag-pill-accent", t("psa_kind_local_only")]
        };
        visibleChanges.forEach((ch) => {
          const [kCls, kLbl] = kindMap[ch.kind] || ["ag-pill-accent", String(ch.kind || "").toUpperCase()];
          const verInfo =
            ch.local_version && ch.cloud_version && ch.local_version !== ch.cloud_version
              ? `v${ch.local_version} → v${ch.cloud_version}`
              : ch.cloud_version
              ? `v${ch.cloud_version}`
              : ch.local_version
              ? `v${ch.local_version}`
              : "";
          const replInfo = ch.replaced_by ? ` → ${ch.replaced_by}` : ch.replaced_from ? ` ← ${ch.replaced_from}` : "";
          const tagStr = Array.isArray(ch.hashtags) && ch.hashtags.length ? ` · ${ch.hashtags.join(" ")}` : "";
          const rawReason = String(ch.reason || "")
            .replace(/^v[0-9.]+\s*->\s*v[0-9.]+(?:;\s*)?/, "")
            .trim();
          const subtitle = [verInfo, rawReason, tagStr ? tagStr.slice(3) : ""].filter(Boolean).join(" · ");
          diffList.appendChild(
            makeInlineRow(`${ch.scope}:${ch.name}${replInfo}`, subtitle, "", el("span", `ag-pill ${kCls}`, kLbl))
          );
        });
        psaCard.appendChild(diffList);
      }

      const allTags = Array.isArray(psa.hashtags) ? psa.hashtags : [];
      if (allTags.length) {
        const tagText = allTags.map((x) => x.raw).join("  ");
        psaCard.appendChild(makeInlineRow(t("psa_hashtags_hdr", { n: allTags.length }), tagText, "", null));
      }
      container.appendChild(psaCard);
    }

    // OxyPet opt-in
    const oxyCard = el("div", "ag-card");
    oxyCard.appendChild(makeHeadingWithTip("h3", t("oxy_card_title"), t("tip_oxy")));
    const statusText = oxy.installed
      ? t("oxy_status_on", { b: oxy.branch || "main", c: oxy.commit || "?", p: oxy.path })
      : t("oxy_status_off", { p: oxy.path || "opt-in" });
    const btnOxy = el("button", "ag-btn ag-btn-primary", oxy.installed ? t("oxy_btn_update") : t("oxy_btn_pull"));
    btnOxy.type = "button";
    btnOxy.addEventListener("click", () =>
      withBusyButton(btnOxy, t("oxy_busy"), async () => {
        try {
          const res = await window.AGApi.pullOxyPet();
          window.AGStore.updateLegacy({ oxypet: res.oxypet });
          window.AGStore.logTask(`OxyPet (${res.action}): ok`);
          window.AGStore.showToast(t("oxy_synced_toast"));
        } catch (err) {
          window.AGStore.showToast(err.message, true);
        }
      })
    );
    oxyCard.appendChild(
      makeInlineRow(
        t("oxy_row_title"),
        statusText,
        t("oxy_row_help"),
        btnOxy
      )
    );
    container.appendChild(oxyCard);

    // Installed Plugins list
    const plCard = el("div", "ag-card");
    plCard.appendChild(makeHeadingWithTip("h3", t("plugins_card_title", { n: plugins.length }), t("tip_plugins")));
    const list = el("div", "ag-plugin-list");

    const filtered = plugins.filter((p) => matchesFilter(`${p.displayName} ${p.name} ${p.description} ${(p.skills || []).join(" ")}`, query));
    if (!filtered.length) {
      list.appendChild(el("div", "muted", t("plugins_empty")));
    } else {
      filtered.forEach((p) => {
        const right = el("button", "ag-btn", t("plugins_copy_uri"));
        right.type = "button";
        right.addEventListener("click", async () => {
          try {
            await navigator.clipboard.writeText(p.customization_uri);
            window.AGStore.showToast(t("copied_toast", { v: p.customization_uri }));
          } catch (e) {
            window.AGStore.showToast(p.customization_uri);
          }
        });
        const tags = [
          p.version ? `v${p.version}` : "",
          p.mcp_servers && p.mcp_servers.length ? `MCP:${p.mcp_servers.join(",")}` : "",
          p.has_hooks ? "Hooks" : "",
          p.has_rules ? "Rules" : "",
          p.skills && p.skills.length ? `Skills:${p.skills.length}` : ""
        ].filter(Boolean).join(" · ");
        list.appendChild(makeInlineRow(p.displayName || p.name, tags || p.customization_uri, p.description || p.customization_uri, right));
      });
    }
    plCard.appendChild(list);
    container.appendChild(plCard);
  }

  // -------------------------------------------------------------------------
  // 4. Карта данных, Аудит диска, Память FTS5 (2-строчная форма), Бэкапы+Git Sync и SSD
  // -------------------------------------------------------------------------
  function renderStorage(container, query) {
    const t = window.AGI18n.t;
    const st = window.AGStore.getState();

    const mapCard = el("div", "ag-card");
    mapCard.appendChild(makeHeadingWithTip("h3", t("datamap_title"), t("tip_datamap")));
    const zGrid = el("div", "ag-zone-grid");
    const zones = Array.isArray(st.dataMap) ? st.dataMap : [];
    zones
      .map((z) => ({ z, loc: localizeZone(z, st) }))
      .filter(({ z, loc }) => matchesFilter(`${loc.title} ${loc.storage} ${loc.sync} ${z.path}`, query))
      .forEach(({ z, loc }) => {
        const zc = el("div", `ag-zone-card tone-${z.tone || "accent"}`);
        const top = el("div", "ag-toolbar");
        top.style.marginBottom = "4px";
        top.appendChild(el("strong", "", loc.title));
        top.appendChild(el("span", `ag-pill ${z.exists ? "ag-pill-ok" : ""}`, z.exists ? t("exists_yes") : t("exists_no")));
        zc.appendChild(top);
        zc.appendChild(el("div", "muted", loc.storage));
        zc.appendChild(el("div", "muted", loc.sync));
        zc.appendChild(el("div", "muted ag-path", z.path));
        zGrid.appendChild(zc);
      });
    mapCard.appendChild(zGrid);
    container.appendChild(mapCard);

    const diskCard = el("div", "ag-card");
    const diskHdr = el("div", "ag-toolbar");
    const da = st.diskAudit;
    diskHdr.appendChild(
      makeHeadingWithTip(
        "h3",
        da ? t("disk_total", { mb: da.total_mb, t: da.scanned_at }) : t("disk_title"),
        t("tip_disk")
      )
    );
    const btnAudit = el("button", "ag-btn ag-btn-primary", da ? t("disk_recalc") : t("disk_btn"));
    btnAudit.type = "button";
    btnAudit.addEventListener("click", () =>
      withBusyButton(btnAudit, t("disk_busy"), async () => {
        try {
          const res = await window.AGApi.runDiskAudit();
          window.AGStore.setDiskAudit(res);
          window.AGStore.logTask(`Disk audit done: ${res.total_mb} MB`);
          window.AGStore.showToast(t("disk_toast_total", { mb: res.total_mb }));
        } catch (err) {
          window.AGStore.showToast(err.message, true);
        }
      })
    );
    diskHdr.appendChild(btnAudit);
    diskCard.appendChild(diskHdr);

    if (!da) {
      diskCard.appendChild(el("div", "muted", t("disk_hint")));
    } else {
      (da.items || [])
        .filter((it) => matchesFilter(`${it.name} ${it.path}`, query))
        .forEach((it) => {
          const row = el("div", "ag-row ag-row-single");
          const meta = el("div", "ag-row-meta");
          const line = el("div", "ag-toolbar");
          line.style.marginBottom = "2px";
          line.appendChild(el("strong", "", it.name));
          line.appendChild(el("span", "mono", `${t("unit_mb", { n: it.mb })} (${it.pct}%) · ${t("unit_files", { n: it.file_count })}`));
          meta.appendChild(line);
          const track = el("div", "ag-meter");
          const fill = el("div", "ag-meter-fill");
          fill.style.width = `${Math.min(100, Math.max(2, Number(it.pct || 0)))}%`;
          track.appendChild(fill);
          meta.appendChild(track);
          row.appendChild(meta);
          diskCard.appendChild(row);
        });
    }
    container.appendChild(diskCard);

    if (st.memoryItems === null && !memoryLoading) {
      memoryLoading = true;
      window.AGApi.queryMemory("", "", 50)
        .then((res) => window.AGStore.setMemoryPayload(res, ""))
        .catch(() => {})
        .finally(() => { memoryLoading = false; });
    }

    const memCard = el("div", "ag-card");
    const stats = (st.legacy && st.legacy.memory_stats) || {};
    const mHead = el("div", "ag-toolbar");
    mHead.appendChild(makeHeadingWithTip("h3", `${t("mem_title")}: ${stats.total_entries || 0} (${stats.size_kb || 0} KB)`, t("tip_mem")));

    const searchWrap = el("div", "ag-theme-bar");
    const inSearch = el("input", "ag-input");
    inSearch.type = "search";
    inSearch.style.width = "200px";
    inSearch.style.maxWidth = "100%";
    inSearch.placeholder = t("mem_search_ph");
    inSearch.value = st.memoryQuery || "";
    const btnFind = el("button", "ag-btn", t("btn_find"));
    btnFind.type = "button";
    const doSearch = async () => {
      try {
        const res = await window.AGApi.queryMemory(inSearch.value, "", 50);
        window.AGStore.setMemoryPayload(res, inSearch.value);
      } catch (err) {
        window.AGStore.showToast(err.message, true);
      }
    };
    btnFind.addEventListener("click", doSearch);
    inSearch.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); doSearch(); }
    });
    searchWrap.appendChild(inSearch);
    searchWrap.appendChild(btnFind);
    mHead.appendChild(searchWrap);
    memCard.appendChild(mHead);

    // 2-строчная форма добавления записи памяти FTS5 (никогда не вылезает за край!)
    const addForm = el("form", "ag-mem-form");
    const rowTop = el("div", "ag-mem-form-top");
    const inProj = el("input", "ag-input");
    inProj.placeholder = t("mem_proj_ph");
    inProj.value = "global";
    const inKey = el("input", "ag-input");
    inKey.placeholder = t("mem_key_ph");
    inKey.required = true;
    const selCat = el("select", "ag-select");
    ["fact", "decision", "preference", "env", "todo"].forEach((c) => {
      const o = el("option", "", c);
      o.value = c;
      selCat.appendChild(o);
    });
    rowTop.appendChild(inProj);
    rowTop.appendChild(inKey);
    rowTop.appendChild(selCat);

    const rowBottom = el("div", "ag-mem-form-bottom");
    const inContent = el("input", "ag-input");
    inContent.placeholder = t("mem_content_ph");
    inContent.required = true;
    const btnAddMem = el("button", "ag-btn ag-btn-primary", t("btn_save"));
    btnAddMem.type = "submit";
    rowBottom.appendChild(inContent);
    rowBottom.appendChild(btnAddMem);

    addForm.appendChild(rowTop);
    addForm.appendChild(rowBottom);
    addForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await window.AGApi.saveMemory({
          project: inProj.value,
          key: inKey.value,
          category: selCat.value,
          content: inContent.value,
          importance: 3
        });
        inKey.value = "";
        inContent.value = "";
        const res = await window.AGApi.queryMemory(inSearch.value, "", 50);
        window.AGStore.setMemoryPayload(res, inSearch.value);
        window.AGStore.logTask("context.db entry saved");
        window.AGStore.showToast(t("mem_saved_toast"));
      } catch (err) {
        window.AGStore.showToast(err.message, true);
      }
    });
    memCard.appendChild(addForm);

    const memList = el("div", "ag-scroll-list");
    const mItems = st.memoryItems || [];
    if (st.memoryItems === null) {
      memList.appendChild(el("div", "muted", t("mem_loading")));
    } else if (!mItems.length) {
      memList.appendChild(el("div", "muted", t("mem_empty")));
    } else {
      mItems
        .filter((it) => matchesFilter(`${it.project} ${it.key} ${it.content} ${it.tags}`, query))
        .forEach((it) => {
          const btnDel = el("button", "ag-btn ag-btn-danger", t("btn_delete"));
          btnDel.type = "button";
          btnDel.addEventListener("click", async () => {
            if (!window.confirm(t("confirm_delete_mem", { proj: it.project, key: it.key }))) {
              return;
            }
            try {
              await window.AGApi.deleteMemory(it.project, it.key);
              const res = await window.AGApi.queryMemory(inSearch.value, "", 50);
              window.AGStore.setMemoryPayload(res, inSearch.value);
              window.AGStore.logTask(`Deleted memory: ${it.project}/${it.key}`);
            } catch (err) {
              window.AGStore.showToast(err.message, true);
            }
          });
          memList.appendChild(
            makeInlineRow(`${it.project} / ${it.key} [${it.category} ★${it.importance}]`, it.content, `${t("updated_short")}: ${it.updated_at}`, btnDel)
          );
        });
    }
    memCard.appendChild(memList);
    container.appendChild(memCard);

    const grid2 = el("div", "ag-grid-2");

    // Объединённая карточка Локальные бэкапы и Git Sync (снапшоты + Push / Pull + коммит sync-repo)
    const bkCard = el("div", "ag-card");
    const bkHdr = el("div", "ag-toolbar");
    bkHdr.appendChild(el("h3", "", t("backups_title")));
    const syncRepo = (st.post && st.post.sync_repo) || {};
    const syncBadgeTxt = syncRepo.present
      ? `${syncRepo.branch || "main"} @ ${syncRepo.commit || "HEAD"}`
      : t("post_sync_none");
    bkHdr.appendChild(el("span", `ag-pill ${syncRepo.present ? "ag-pill-ok" : "ag-pill-accent"}`, syncBadgeTxt));
    bkCard.appendChild(bkHdr);

    const bkBar = el("div", "ag-theme-bar");
    bkBar.style.marginBottom = "10px";
    bkBar.appendChild(el("span", "muted", t("bk_label_caption")));
    const inLbl = el("input", "ag-input");
    inLbl.style.width = "145px";
    inLbl.value = "manual-panel";
    inLbl.setAttribute("aria-label", t("bk_label_caption"));
    const btnBk = el("button", "ag-btn ag-btn-primary", t("bk_btn_snap"));
    btnBk.type = "button";
    btnBk.addEventListener("click", () =>
      withBusyButton(btnBk, t("bk_busy"), async () => {
        try {
          const res = await window.AGApi.runBackup(inLbl.value);
          window.AGStore.updateLegacy({ backups: res.backups || [] });
          window.AGStore.logTask(`Snapshot "${inLbl.value}" created`);
          window.AGStore.showToast(t("bk_saved_toast"));
        } catch (err) {
          window.AGStore.showToast(err.message, true);
        }
      })
    );
    const btnStoragePush = el("button", "ag-btn", t("btn_push"));
    btnStoragePush.type = "button";
    btnStoragePush.addEventListener("click", () =>
      withBusyButton(btnStoragePush, "...", async () => {
        try {
          await window.AGApi.runSync("push");
          await window.AGStore.refreshAll();
          window.AGStore.logTask("Git Push completed");
          window.AGStore.showToast("Git Push OK");
        } catch (err) {
          window.AGStore.showToast(err.message, true);
        }
      })
    );
    const btnStoragePull = el("button", "ag-btn", t("btn_pull"));
    btnStoragePull.type = "button";
    btnStoragePull.addEventListener("click", () =>
      withBusyButton(btnStoragePull, "...", async () => {
        try {
          await window.AGApi.runSync("pull");
          await window.AGStore.refreshAll();
          window.AGStore.logTask("Git Pull completed");
          window.AGStore.showToast(t("pull_done_toast"));
        } catch (err) {
          window.AGStore.showToast(err.message, true);
        }
      })
    );
    bkBar.appendChild(inLbl);
    bkBar.appendChild(btnBk);
    bkBar.appendChild(btnStoragePush);
    bkBar.appendChild(btnStoragePull);
    bkCard.appendChild(bkBar);

    const bkList = el("div", "ag-scroll-list");
    const backups = (st.legacy && st.legacy.backups) || [];
    if (!backups.length) {
      bkList.appendChild(el("div", "muted", t("bk_empty")));
    } else {
      backups.forEach((b) => {
        bkList.appendChild(makeInlineRow(`${b.hash} · ${b.message}`, b.date, "", null));
      });
    }
    bkCard.appendChild(bkList);
    grid2.appendChild(bkCard);

    const ssdCard = el("div", "ag-card");
    ssdCard.appendChild(makeHeadingWithTip("h3", t("ssd_title"), t("tip_ssd")));
    const ssdBar = el("div", "ag-toolbar");
    const btnSsd = el("button", "ag-btn ag-btn-primary", t("ssd_btn"));
    btnSsd.type = "button";
    btnSsd.addEventListener("click", () =>
      withBusyButton(btnSsd, "...", async () => {
        try {
          const res = await window.AGApi.getDiskWriters(10);
          window.AGStore.setDiskWriters(res.items || []);
          window.AGStore.logTask("SSD top writers scanned");
        } catch (err) {
          window.AGStore.showToast(err.message, true);
        }
      })
    );
    ssdBar.appendChild(btnSsd);
    ssdBar.appendChild(el("span", "muted", t("ssd_hint")));
    ssdCard.appendChild(ssdBar);

    const ssdList = el("div", "ag-scroll-list");
    if (st.diskWriters === null) {
      ssdList.appendChild(el("div", "muted", t("ssd_idle")));
    } else if (!st.diskWriters.length) {
      ssdList.appendChild(el("div", "muted", t("ssd_empty")));
    } else {
      st.diskWriters.forEach((w) => {
        const mb = Number(w.WriteMB || 0);
        const cls = mb >= 20000 ? "row-danger" : mb >= 5000 ? "row-warn" : "";
        ssdList.appendChild(
          makeInlineRow(`${w.Name} (PID ${w.ProcessId})`, "", "", el("span", "ag-pill", t("unit_mb", { n: mb })), cls)
        );
      });
    }
    ssdCard.appendChild(ssdList);
    grid2.appendChild(ssdCard);

    container.appendChild(grid2);
  }

  // -------------------------------------------------------------------------
  // 5. Трей (100% автоматический индикатор без 4 ручных кнопок) и Журналы по устройствам
  // -------------------------------------------------------------------------
  function renderSystemTray(container, query) {
    const t = window.AGI18n.t;
    const st = window.AGStore.getState();

    if (st.journalsData === null && !journalsLoading) {
      journalsLoading = true;
      window.AGApi.getJournals()
        .then((res) => window.AGStore.setJournalsData(res))
        .catch(() => {})
        .finally(() => { journalsLoading = false; });
    }

    const card = el("div", "ag-card");
    const tr = st.tray || {};
    const curState = st.safeMode ? "offline" : (tr.icon_state || "online");
    const stateLabelMap = {
      online: [t("st_auto_online"), "ag-pill-ok"],
      syncing: [t("st_auto_syncing"), "ag-pill-accent"],
      warning: [t("st_auto_warning"), "ag-pill-warn"],
      offline: [t("st_auto_offline"), ""]
    };
    const [curStateText, curPillCls] = stateLabelMap[curState] || stateLabelMap.online;

    const hdr = el("div", "ag-toolbar");
    hdr.appendChild(makeHeadingWithTip("h3", t("tray_title"), t("tip_tray")));
    hdr.appendChild(
      el(
        "span",
        `ag-pill ${tr.win32_active ? "ag-pill-ok" : "ag-pill-accent"}`,
        tr.win32_active ? "Win32 Tray: ON" : "Win32 Tray: Standby"
      )
    );
    card.appendChild(hdr);

    if (matchesFilter(`${t("tray_autostart")} автозапуск windows autostart`, query)) {
      const chkAuto = makeBoolCheckbox(!!st.prefs.autostart_windows, async (val, elChk) => {
        try {
          const res = await window.AGApi.updateTray({ autostart_windows: val });
          window.AGStore.setPrefs(res.prefs);
          if (res.tray) window.AGStore.setTray(res.tray);
          window.AGStore.logTask(`Autostart: ${val ? "ON" : "OFF"}`);
        } catch (err) {
          elChk.checked = !val;
          window.AGStore.showToast(err.message, true);
        }
      });
      card.appendChild(
        makeInlineRow(
          t("tray_autostart"),
          "",
          t("tray_autostart_help"),
          chkAuto
        )
      );
    }

    if (matchesFilter(`${t("tray_show")} значок трей tray icon`, query)) {
      const chkTray = makeBoolCheckbox(!!st.prefs.show_tray_icon, async (val, elChk) => {
        try {
          const res = await window.AGApi.updateTray({ show_tray_icon: val });
          window.AGStore.setPrefs(res.prefs);
          if (res.tray) window.AGStore.setTray(res.tray);
          window.AGStore.logTask(`Win11 Tray icon: ${val ? "ON" : "HIDDEN"}`);
        } catch (err) {
          elChk.checked = !val;
          window.AGStore.showToast(err.message, true);
        }
      });
      card.appendChild(
        makeInlineRow(
          t("tray_show"),
          "",
          t("tray_show_help"),
          chkTray
        )
      );
    }

    // Read-only automatic tray state row (computed in server RAM, 0 background SSD writes)
    const autoPill = el("span", `ag-pill ${curPillCls}`, t("tray_auto_now", { s: curStateText }));
    card.appendChild(makeInlineRow(t("tray_auto_label"), "", t("tip_tray_auto"), autoPill));
    container.appendChild(card);

    const jCard = el("div", "ag-card");
    jCard.appendChild(makeHeadingWithTip("h3", t("journals_title"), t("tip_journals")));
    const jd = st.journalsData;
    if (!jd) {
      jCard.appendChild(el("div", "muted", t("journals_loading")));
    } else {
      const files = jd.files || [];
      const tabs = el("div", "ag-tabs-inline");
      files.forEach((f) => {
        const b = el("button", "ag-btn" + (st.activeJournalFile === f.filename ? " ag-btn-active" : ""), `${f.device}${f.is_current ? t("journals_this_pc") : ""}`);
        b.type = "button";
        b.addEventListener("click", () => {
          st.activeJournalFile = f.filename;
          renderSection("system_tray", container, { filterQuery: query });
        });
        tabs.appendChild(b);
      });
      jCard.appendChild(tabs);

      const curFile = files.find((f) => f.filename === st.activeJournalFile) || files[0];
      jCard.appendChild(el("pre", "ag-journal-view", curFile ? curFile.content : t("journals_empty_file", { f: jd.current_file })));

      const jForm = el("form", "ag-mem-form");
      const inJTitle = el("input", "ag-input");
      inJTitle.placeholder = t("journals_title_ph");
      inJTitle.required = true;

      const jBottom = el("div", "ag-mem-form-bottom");
      const inJSum = el("textarea", "ag-input ag-textarea");
      inJSum.rows = 2;
      inJSum.placeholder = t("journals_sum_ph");
      inJSum.required = true;
      const btnJAdd = el("button", "ag-btn ag-btn-primary", t("btn_add_journal"));
      btnJAdd.type = "submit";
      jBottom.appendChild(inJSum);
      jBottom.appendChild(btnJAdd);

      jForm.appendChild(inJTitle);
      jForm.appendChild(jBottom);
      jForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const res = await window.AGApi.appendJournal(inJTitle.value, inJSum.value);
          inJTitle.value = "";
          inJSum.value = "";
          st.activeJournalFile = res.current_file;
          window.AGStore.setJournalsData(res);
          window.AGStore.logTask(`Journal appended: ${res.current_file}`);
          window.AGStore.showToast(t("journals_saved_toast"));
        } catch (err) {
          window.AGStore.showToast(err.message, true);
        }
      });
      jCard.appendChild(jForm);
    }
    container.appendChild(jCard);
  }

  // -------------------------------------------------------------------------
  // 6. Диалоги, Decay %, Классификатор субагентов и Двухконтурный Архив
  // -------------------------------------------------------------------------
  function renderDialogs(container, query) {
    const t = window.AGI18n.t;
    const st = window.AGStore.getState();
    const dlg = st.dialogs || { total: 0, hidden_counts: { archived: 0, service: 0 }, counts: {}, max_decay: 0, items: [] };
    const counts = dlg.counts || {};
    const hidden = dlg.hidden_counts || { archived: 0, service: 0 };
    const showArchived = !!(st.prefs && st.prefs.show_archived_dialogs);
    const showService = !!(st.prefs && st.prefs.show_service_dialogs);

    const kpi = el("div", "ag-grid-cards");
    [
      [t("dialogs_total"), String(dlg.total || 0), t("dialogs_max", { n: dlg.max_decay || 0 })],
      [t("dialogs_fresh"), String(counts.fresh || 0), t("dialogs_fresh_sub")],
      [t("dialogs_warm"), String(counts.warm || 0), t("dialogs_warm_sub")],
      [t("dialogs_hot"), String((counts.stale || 0) + (counts.rotten || 0)), t("dialogs_hot_sub")]
    ].forEach(([lbl, val, sub]) => {
      const c = el("div", "ag-card");
      c.appendChild(el("div", "muted", lbl));
      c.appendChild(el("div", "ag-stat", val));
      c.appendChild(el("div", "muted", sub));
      kpi.appendChild(c);
    });
    container.appendChild(kpi);

    const card = el("div", "ag-card");
    const hdr = el("div", "ag-toolbar");
    hdr.appendChild(makeHeadingWithTip("h3", t("dialogs_list_hdr", { t: dlg.scanned_at || "boot" }), t("tip_dialogs")));

    const controls = el("div", "ag-theme-bar");
    const selStatus = el("select", "ag-select ag-control-inline");
    selStatus.style.minWidth = "155px";
    [
      ["all", t("filter_all")],
      ["fresh", t("dialogs_fresh")],
      ["warm", t("dialogs_warm")],
      ["stale", `${window.AGI18n.decayLabel("stale")} (70-89%)`],
      ["rotten", `${window.AGI18n.decayLabel("rotten")} (90-100%)`]
    ].forEach(([v, txt]) => {
      const o = el("option", "", txt);
      o.value = v;
      if (st.dialogFilterStatus === v) o.selected = true;
      selStatus.appendChild(o);
    });
    selStatus.addEventListener("change", () => {
      st.dialogFilterStatus = selStatus.value;
      renderSection("dialogs", container, { filterQuery: query });
    });
    controls.appendChild(selStatus);

    const selSort = el("select", "ag-select ag-control-inline");
    selSort.style.minWidth = "165px";
    [
      ["decay", t("sort_decay")],
      ["recent", t("sort_recent")]
    ].forEach(([v, txt]) => {
      const o = el("option", "", txt);
      o.value = v;
      if (st.dialogSort === v) o.selected = true;
      selSort.appendChild(o);
    });
    selSort.addEventListener("change", () => {
      st.dialogSort = selSort.value;
      renderSection("dialogs", container, { filterQuery: query });
      window.AGApi.getDialogs(80, st.dialogSort)
        .then((res) => window.AGStore.setDialogs(res))
        .catch(() => {});
    });
    controls.appendChild(selSort);

    const btnRescan = el("button", "ag-btn ag-btn-primary", t("btn_rescan"));
    btnRescan.type = "button";
    btnRescan.addEventListener("click", () =>
      withBusyButton(btnRescan, "...", async () => {
        try {
          const res = await window.AGApi.getDialogs(80, st.dialogSort || "decay");
          window.AGStore.setDialogs(res);
          window.AGStore.logTask(`Dialogs scanned: ${res.total}, max Decay=${res.max_decay}%`);
        } catch (err) {
          window.AGStore.showToast(err.message, true);
        }
      })
    );
    controls.appendChild(btnRescan);
    hdr.appendChild(controls);
    card.appendChild(hdr);

    // Переключатели видимости Архивных и Служебных/Субагентных диалогов
    const chipsBar = el("div", "ag-filter-chips");
    const chipArch = el(
      "button",
      "ag-filter-chip" + (showArchived ? " active" : ""),
      t("dlg_chip_archived", { n: hidden.archived || 0 })
    );
    chipArch.type = "button";
    chipArch.setAttribute("aria-pressed", showArchived ? "true" : "false");
    chipArch.addEventListener("click", async () => {
      const next = !showArchived;
      try {
        const res = await window.AGApi.savePrefs({ show_archived_dialogs: next });
        window.AGStore.setPrefs(res.prefs);
      } catch (err) {
        window.AGStore.showToast(err.message, true);
      }
    });
    chipsBar.appendChild(chipArch);

    const chipSrv = el(
      "button",
      "ag-filter-chip" + (showService ? " active" : ""),
      t("dlg_chip_service", { n: hidden.service || 0 })
    );
    chipSrv.type = "button";
    chipSrv.setAttribute("aria-pressed", showService ? "true" : "false");
    chipSrv.addEventListener("click", async () => {
      const next = !showService;
      try {
        const res = await window.AGApi.savePrefs({ show_service_dialogs: next });
        window.AGStore.setPrefs(res.prefs);
      } catch (err) {
        window.AGStore.showToast(err.message, true);
      }
    });
    chipsBar.appendChild(chipSrv);
    card.appendChild(chipsBar);

    card.appendChild(
      makeInlineRow(
        t("formula_title"),
        t("formula_sub"),
        t("tip_formula"),
        null
      )
    );

    let items = Array.isArray(dlg.items) ? dlg.items.slice() : [];
    items = items.filter((d) => {
      const kind = d.dialog_kind || "user";
      if (d.archived && !showArchived) return false;
      if (!d.archived && kind !== "user" && !showService) return false;
      return true;
    });
    if (st.dialogFilterStatus && st.dialogFilterStatus !== "all") {
      items = items.filter((d) => d.status === st.dialogFilterStatus);
    }
    if (query) {
      items = items.filter((d) => matchesFilter(`${d.title} ${d.id} ${d.model} ${d.status_label} ${d.dialog_kind}`, query));
    }
    if (st.dialogSort === "recent") {
      items.sort((a, b) => {
        const diff = Number(b.updated_ts || 0) - Number(a.updated_ts || 0);
        return diff !== 0 ? diff : String(b.updated_at).localeCompare(String(a.updated_at));
      });
    } else {
      items.sort((a, b) => Number(b.decay_pct) - Number(a.decay_pct));
    }

    if (!items.length) {
      card.appendChild(el("div", "muted", t("dialogs_empty")));
    } else {
      items.forEach((d) => {
        const row = el("div", "ag-dialog-row" + (d.archived ? " is-archived" : ""));
        const top = el("div", "ag-dialog-top");

        const titleWrap = el("div", "ag-row-meta");
        const titleLine = el("div", "ag-dialog-title-line");
        titleLine.appendChild(el("strong", "", d.title || d.short_id));
        titleLine.appendChild(el("span", "ag-tag", `#${d.short_id}`));

        if (d.dialog_kind === "subagent") {
          titleLine.appendChild(
            el("span", "ag-pill ag-pill-accent", t("dlg_badge_subagent", { p: d.parent_short_id || "?" }))
          );
        } else if (d.dialog_kind === "service") {
          titleLine.appendChild(el("span", "ag-pill", t("dlg_badge_service")));
        }
        if (d.archived) {
          const archLabel = d.archived_source === "ide" ? `${t("dlg_badge_archived")} (IDE)` : t("dlg_badge_archived");
          titleLine.appendChild(el("span", "ag-pill ag-pill-warn", archLabel));
        }
        titleWrap.appendChild(titleLine);

        const subText = `${d.tail_kb} KB · tokens ${d.context_tokens || 0} · steps ${d.steps} · age ${d.idle_days}d · compacts ${d.compacts}${d.model ? " · " + d.model : ""}`;
        titleWrap.appendChild(el("div", "muted mono", subText));
        top.appendChild(titleWrap);

        const actions = el("div", "ag-theme-bar");
        actions.appendChild(el("span", `ag-pill ag-decay-${d.status}`, `${d.decay_pct}% · ${window.AGI18n.decayLabel(d.status)}`));
        if (d.compact_health === "exhausted") {
          actions.appendChild(el("span", "ag-pill ag-pill-danger", t("compact_badge_exhausted", { n: d.compacts || 0 })));
        } else if (d.compact_health === "worn") {
          actions.appendChild(el("span", "ag-pill ag-pill-warn", t("compact_badge_worn", { n: d.compacts || 0 })));
        }
        if (d.weight_level === "huge" || d.weight_level === "heavy") {
          const wPill = el(
            "span",
            `ag-pill ${d.weight_level === "huge" ? "ag-pill-danger" : "ag-pill-warn"}`,
            t(`weight_badge_${d.weight_level}`, { w: d.weight || 0, s: d.week_share_pct || 0 })
          );
          wPill.title = t("weight_tip", { kb: d.total_kb || 0, a: d.agent_calls || 0, n: d.compacts || 0 });
          actions.appendChild(wPill);
        }

        const btnCompact = el("button", "ag-btn ag-btn-sm", t("btn_copy_compact"));
        btnCompact.type = "button";
        btnCompact.addEventListener("click", async () => {
          try {
            await navigator.clipboard.writeText("/compact");
            window.AGStore.showToast(t("compact_copied_toast", { id: d.short_id }));
          } catch (e) {
            window.AGStore.showToast("/compact");
          }
        });
        actions.appendChild(btnCompact);

        const btnCopyId = el("button", "ag-btn ag-btn-sm", "ID");
        btnCopyId.type = "button";
        btnCopyId.title = t("copy_id_title", { id: d.id });
        btnCopyId.addEventListener("click", async () => {
          try {
            await navigator.clipboard.writeText(d.id);
            window.AGStore.showToast(t("id_copied_toast", { id: d.short_id }));
          } catch (e) {
            window.AGStore.showToast(d.id);
          }
        });
        actions.appendChild(btnCopyId);

        if (!(d.archived && !d.manual_archived)) {
          const isManArch = !!d.manual_archived;
          const btnArch = el("button", "ag-btn ag-btn-sm", isManArch ? t("dlg_btn_unarchive") : t("dlg_btn_archive"));
          btnArch.type = "button";
          btnArch.addEventListener("click", () =>
            withBusyButton(btnArch, "...", async () => {
              try {
                const res = await window.AGApi.archiveDialog(d.id, !isManArch);
                if (res.prefs) window.AGStore.setPrefs(res.prefs);
                if (res.dialogs) window.AGStore.setDialogs(res.dialogs);
                window.AGStore.showToast(
                  !isManArch
                    ? t("dlg_archived_toast", { id: d.short_id })
                    : t("dlg_unarchived_toast", { id: d.short_id })
                );
              } catch (err) {
                window.AGStore.showToast(err.message, true);
              }
            })
          );
          actions.appendChild(btnArch);
        }

        top.appendChild(actions);
        row.appendChild(top);

        const track = el("div", "ag-meter");
        const fill = el("div", `ag-meter-fill ag-fill-${d.status}`);
        fill.style.width = `${Math.min(100, Math.max(3, Number(d.decay_pct || 0)))}%`;
        track.appendChild(fill);
        row.appendChild(track);
        const recText = d.recommendation_key
          ? t(d.recommendation_key, { n: d.compacts || 0 })
          : d.recommendation;
        row.appendChild(el("div", "muted", `${recText} · ${t("updated_short")}: ${d.updated_at}`));

        card.appendChild(row);
      });
    }

    container.appendChild(card);
  }

  function renderSection(sectionId, container, options) {
    container.innerHTML = "";
    const query = (options && options.filterQuery) || "";
    if (sectionId === "overview") return renderOverview(container, query);
    if (sectionId === "ai_safety") return renderAiSafety(container, query);
    if (sectionId === "plugins") return renderPlugins(container, query);
    if (sectionId === "storage") return renderStorage(container, query);
    if (sectionId === "system_tray") return renderSystemTray(container, query);
    return renderDialogs(container, query);
  }

  window.AGWidgets = {
    el,
    renderThemeControls,
    renderSection
  };
})();
