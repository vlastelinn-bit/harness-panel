/* Тонкий адаптер оболочки #2: MikroTik WebFig / WinBox */
(function () {
  "use strict";

  const SCOPE = "shell";
  let rootRef = null;

  function mount(root) {
    rootRef = root;
    root.innerHTML = "";
    const st = window.AGStore.getState();

    // Шапка WinBox + Safe Mode + Фильтр
    const topbar = window.AGWidgets.el("header", "wf-topbar");
    const left = window.AGWidgets.el("div", "ag-theme-bar");
    left.appendChild(window.AGWidgets.el("strong", "", `WinBox · Antigravity@${st.device.id}`));

    const safeBtn = window.AGWidgets.el(
      "button",
      "ag-btn" + (st.safeMode ? " ag-btn-pinned" : ""),
      st.safeMode ? window.AGI18n.t("safemode_on") : window.AGI18n.t("safemode_off")
    );
    safeBtn.type = "button";
    safeBtn.addEventListener("click", () => window.AGStore.setSafeMode(!window.AGStore.getState().safeMode));
    left.appendChild(safeBtn);

    const filterInput = window.AGWidgets.el("input", "wf-filter-input");
    filterInput.type = "search";
    filterInput.placeholder = window.AGI18n.t("filter_placeholder");
    filterInput.value = st.filterQuery;
    filterInput.addEventListener("input", (e) => window.AGStore.setFilterQuery(e.target.value));
    left.appendChild(filterInput);
    topbar.appendChild(left);

    const themeSlot = window.AGWidgets.el("div", "");
    window.AGWidgets.renderThemeControls(themeSlot);
    topbar.appendChild(themeSlot);
    root.appendChild(topbar);

    // Полоса телеметрии (читает единые метрики AGStore.post / diskAudit)
    const strip = window.AGWidgets.el("div", "wf-post-strip");
    const sPc = window.AGWidgets.el("span", "", "");
    const sPost = window.AGWidgets.el("span", "", "");
    const sMcp = window.AGWidgets.el("span", "", "");
    const sGit = window.AGWidgets.el("span", "", "");
    const sDisk = window.AGWidgets.el("span", "", "");
    const sDecay = window.AGWidgets.el("span", "", "");
    strip.appendChild(sPc);
    strip.appendChild(sPost);
    strip.appendChild(sMcp);
    strip.appendChild(sGit);
    strip.appendChild(sDisk);
    strip.appendChild(sDecay);
    root.appendChild(strip);

    // Левое CLI-меню + тело
    const layout = window.AGWidgets.el("div", "wf-layout");
    const menuEl = window.AGWidgets.el("nav", "wf-menu");
    const bodyEl = window.AGWidgets.el("main", "wf-body");
    layout.appendChild(menuEl);
    layout.appendChild(bodyEl);
    root.appendChild(layout);

    const refresh = () => {
      const cur = window.AGStore.getState();
      const post = cur.post;
      safeBtn.className = "ag-btn" + (cur.safeMode ? " ag-btn-pinned" : "");
      safeBtn.textContent = cur.safeMode ? window.AGI18n.t("safemode_on") : window.AGI18n.t("safemode_off");
      filterInput.placeholder = window.AGI18n.t("filter_placeholder");
      sPc.textContent = `PC: ${cur.device.id} (v${cur.version || "2.6.0"})`;
      sPost.textContent = post
        ? `${window.AGI18n.t("env_short")}: ${window.AGRegistry.formatPostBadge(post)}`
        : `${window.AGI18n.t("env_short")}: ...`;
      sMcp.textContent = post ? `MCP: ${post.mcp_servers_count}` : "MCP: ...";
      sGit.textContent = post && post.sync_repo && post.sync_repo.present ? `Git: ${post.sync_repo.commit || "?"}` : "Git: local";
      sDisk.textContent = cur.diskAudit ? `Disk: ${window.AGI18n.t("unit_mb", { n: cur.diskAudit.total_mb })}` : `${window.AGI18n.t("lbl_shell")}: ${cur.prefs.theme}`;
      sDecay.textContent = cur.dialogs ? `Decay max: ${cur.dialogs.max_decay || 0}%` : "Decay: 0%";

      menuEl.innerHTML = "";
      window.AGRegistry.SECTIONS.forEach((sec) => {
        const b = window.AGWidgets.el(
          "button",
          "wf-nav-btn" + (cur.activeSection === sec.id ? " active" : "")
        );
        b.type = "button";
        b.title = `${sec.title} (${sec.cli})`;
        b.appendChild(window.AGWidgets.el("span", "wf-nav-title", `${sec.icon} ${sec.title}`));
        b.appendChild(window.AGWidgets.el("span", "wf-nav-cli", sec.cli));
        b.addEventListener("click", () => window.AGStore.setActiveSection(sec.id));
        menuEl.appendChild(b);
      });

      window.AGWidgets.renderThemeControls(themeSlot);
      window.AGWidgets.renderSection(cur.activeSection, bodyEl, { filterQuery: cur.filterQuery });
    };

    window.AGBus.on("section:changed", refresh, SCOPE);
    window.AGBus.on("prefs:updated", refresh, SCOPE);
    window.AGBus.on("state:updated", refresh, SCOPE);
    window.AGBus.on("dialogs:updated", () => {
      const cur = window.AGStore.getState();
      sDecay.textContent = cur.dialogs ? `Decay max: ${cur.dialogs.max_decay || 0}%` : "Decay: 0%";
      if (cur.activeSection === "dialogs") {
        window.AGWidgets.renderSection("dialogs", bodyEl, { filterQuery: cur.filterQuery });
      }
    }, SCOPE);
    window.AGBus.on("safemode:changed", refresh, SCOPE);
    window.AGBus.on("filter:changed", () => {
      const cur = window.AGStore.getState();
      window.AGWidgets.renderSection(cur.activeSection, bodyEl, { filterQuery: cur.filterQuery });
    }, SCOPE);

    refresh();
  }

  function unmount() {
    window.AGBus.clearScope(SCOPE);
    if (rootRef) rootRef.innerHTML = "";
    rootRef = null;
  }

  window.AGShells = window.AGShells || {};
  window.AGShells.mikrotik = { id: "mikrotik", mount, unmount };
})();
