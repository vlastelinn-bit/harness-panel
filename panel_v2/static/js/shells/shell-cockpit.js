/* Тонкий адаптер оболочки #3: Linux Cockpit (PatternFly) */
(function () {
  "use strict";

  const SCOPE = "shell";
  let rootRef = null;

  function mount(root) {
    rootRef = root;
    root.innerHTML = "";
    const st = window.AGStore.getState();

    // Левый чистый сайдбар
    const side = window.AGWidgets.el("aside", "cp-sidebar");
    const brand = window.AGWidgets.el("div", "cp-brand");
    brand.appendChild(window.AGWidgets.el("strong", "", "Antigravity Cockpit"));
    brand.appendChild(window.AGWidgets.el("div", "muted mono", `${st.device.id} · v${st.version || "2.6.0"}`));
    side.appendChild(brand);

    const navWrap = window.AGWidgets.el("div", "");
    navWrap.style.display = "flex";
    navWrap.style.flexDirection = "column";
    navWrap.style.gap = "5px";
    side.appendChild(navWrap);
    root.appendChild(side);

    // Правая область
    const main = window.AGWidgets.el("main", "cp-main");
    const topbar = window.AGWidgets.el("div", "cp-topbar");
    const hdrTitle = window.AGWidgets.el("h2", "", "");
    hdrTitle.style.margin = "0";
    topbar.appendChild(hdrTitle);

    const themeSlot = window.AGWidgets.el("div", "");
    topbar.appendChild(themeSlot);
    main.appendChild(topbar);

    const content = window.AGWidgets.el("div", "");
    main.appendChild(content);
    root.appendChild(main);

    const renderNav = (cur) => {
      navWrap.innerHTML = "";
      window.AGRegistry.SECTIONS.forEach((sec) => {
        const b = window.AGWidgets.el(
          "button",
          "cp-nav-btn" + (cur.activeSection === sec.id ? " active" : "")
        );
        b.type = "button";
        b.appendChild(window.AGWidgets.el("span", "", `${sec.icon} ${sec.title}`));
        b.appendChild(window.AGWidgets.el("span", "ag-pill", sec.badge(cur)));
        b.addEventListener("click", () => window.AGStore.setActiveSection(sec.id));
        navWrap.appendChild(b);
      });
    };

    const refresh = () => {
      const cur = window.AGStore.getState();
      renderNav(cur);

      const activeSec = window.AGRegistry.SECTIONS.find((s) => s.id === cur.activeSection) || window.AGRegistry.SECTIONS[0];
      hdrTitle.textContent = `${activeSec.icon} ${activeSec.title}`;
      window.AGWidgets.renderThemeControls(themeSlot);
      window.AGWidgets.renderSection(cur.activeSection, content, {});
    };

    window.AGBus.on("section:changed", refresh, SCOPE);
    window.AGBus.on("prefs:updated", refresh, SCOPE);
    window.AGBus.on("state:updated", refresh, SCOPE);
    window.AGBus.on("dialogs:updated", () => {
      const cur = window.AGStore.getState();
      renderNav(cur);
      if (cur.activeSection === "dialogs") {
        window.AGWidgets.renderSection("dialogs", content, {});
      }
    }, SCOPE);

    refresh();
  }

  function unmount() {
    window.AGBus.clearScope(SCOPE);
    if (rootRef) rootRef.innerHTML = "";
    rootRef = null;
  }

  window.AGShells = window.AGShells || {};
  window.AGShells.cockpit = { id: "cockpit", mount, unmount };
})();
