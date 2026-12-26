/* Тонкий адаптер оболочки #1: Proxmox VE (тема по умолчанию) */
(function () {
  "use strict";

  const SCOPE = "shell";
  let rootRef = null;

  function renderTree(treeEl) {
    const st = window.AGStore.getState();
    treeEl.innerHTML = "";

    const groups = [
      { key: "cluster", label: window.AGI18n.t("cluster_group", { id: st.device.id }) },
      { key: "node", label: window.AGI18n.t("node_group", { id: st.device.id }) }
    ];

    groups.forEach((g) => {
      const hdr = window.AGWidgets.el("div", "pve-tree-group", g.label);
      treeEl.appendChild(hdr);
      window.AGRegistry.SECTIONS.filter((s) => s.group === g.key).forEach((sec) => {
        const btn = window.AGWidgets.el(
          "button",
          "pve-tree-item" + (st.activeSection === sec.id ? " active" : "")
        );
        btn.type = "button";
        btn.appendChild(window.AGWidgets.el("span", "", `${sec.icon} ${sec.title}`));
        btn.appendChild(window.AGWidgets.el("span", "ag-pill", sec.badge(st)));
        btn.addEventListener("click", () => window.AGStore.setActiveSection(sec.id));
        treeEl.appendChild(btn);
      });
    });
  }

  function renderDrawer(drawerLogEl, lastEl) {
    const st = window.AGStore.getState();
    drawerLogEl.innerHTML = "";
    st.taskLog.forEach((line) => {
      drawerLogEl.appendChild(window.AGWidgets.el("div", "", line));
    });
    if (lastEl) {
      lastEl.textContent = st.taskLog[0] || "";
    }
  }

  function mount(root) {
    rootRef = root;
    root.innerHTML = "";
    const st = window.AGStore.getState();

    // Шапка Proxmox
    const topbar = window.AGWidgets.el("header", "pve-topbar");
    const brand = window.AGWidgets.el("div", "pve-brand");
    brand.appendChild(window.AGWidgets.el("div", "pve-logo", "PVE"));
    const titleBox = window.AGWidgets.el("div", "");
    titleBox.appendChild(window.AGWidgets.el("strong", "", `Antigravity · ${st.device.id} · v${st.version || "2.6.0"}`));
    const subtitleEl = window.AGWidgets.el("div", "muted", window.AGI18n.t("pve_subtitle"));
    titleBox.appendChild(subtitleEl);
    brand.appendChild(titleBox);
    topbar.appendChild(brand);

    const themeSlot = window.AGWidgets.el("div", "");
    window.AGWidgets.renderThemeControls(themeSlot);
    topbar.appendChild(themeSlot);
    root.appendChild(topbar);

    // Основная сетка
    const main = window.AGWidgets.el("div", "pve-main");
    const treeEl = window.AGWidgets.el("aside", "pve-tree");
    const workEl = window.AGWidgets.el("main", "pve-workspace");
    main.appendChild(treeEl);
    main.appendChild(workEl);
    root.appendChild(main);

    // Нижний Task Log Drawer (свёрнут по умолчанию: +125 px полезного экрана)
    const drawer = window.AGWidgets.el("footer", "pve-drawer");
    const drawerBar = window.AGWidgets.el("div", "pve-drawer-bar");
    const drawerTitleEl = window.AGWidgets.el("span", "", window.AGI18n.t("task_drawer_title"));
    drawerBar.appendChild(drawerTitleEl);
    const lastEl = window.AGWidgets.el("span", "mono", "");
    drawerBar.appendChild(lastEl);
    drawerBar.addEventListener("click", () => drawer.classList.toggle("open"));
    const drawerLogEl = window.AGWidgets.el("div", "pve-drawer-log");
    drawer.appendChild(drawerBar);
    drawer.appendChild(drawerLogEl);
    root.appendChild(drawer);

    const refresh = () => {
      subtitleEl.textContent = window.AGI18n.t("pve_subtitle");
      drawerTitleEl.textContent = window.AGI18n.t("task_drawer_title");
      renderTree(treeEl);
      window.AGWidgets.renderThemeControls(themeSlot);
      window.AGWidgets.renderSection(window.AGStore.getState().activeSection, workEl, {});
      renderDrawer(drawerLogEl, lastEl);
    };

    window.AGBus.on("section:changed", refresh, SCOPE);
    window.AGBus.on("prefs:updated", refresh, SCOPE);
    window.AGBus.on("state:updated", refresh, SCOPE);
    window.AGBus.on("dialogs:updated", () => {
      renderTree(treeEl);
      if (window.AGStore.getState().activeSection === "dialogs") {
        window.AGWidgets.renderSection("dialogs", workEl, {});
      }
    }, SCOPE);
    window.AGBus.on("tasklog:updated", () => renderDrawer(drawerLogEl, lastEl), SCOPE);

    refresh();
  }

  function unmount() {
    window.AGBus.clearScope(SCOPE);
    if (rootRef) rootRef.innerHTML = "";
    rootRef = null;
  }

  window.AGShells = window.AGShells || {};
  window.AGShells.proxmox = { id: "proxmox", mount, unmount };
})();
