  /* ==================== GLOBAL COMMAND PALETTE (⌘K) & KEYBOARD FLOW ==================== */
  const cmdkState = {
    open: false,
    query: "",
    activeIdx: 0,
    items: [],
    opener: null
  };

  function collectCmdkItems(rawQuery) {
    const tr = t();
    const q = String(rawQuery || "").trim().toLowerCase();
    const en = state.lang === "en";
    const items = [];

    const actions = [
      { kind: "action", icon: "bolt", title: tr.tabFlow, meta: en ? "Tab · Shortcut 1" : "切换标签 · 快捷键 1", run: () => setActiveTab("flow") },
      { kind: "action", icon: "orbit", title: tr.tabMap, meta: en ? "Tab · Shortcut 2" : "切换标签 · 快捷键 2", run: () => setActiveTab("map") },
      { kind: "action", icon: "layers", title: tr.tabDistill, meta: en ? "Tab · Shortcut 3" : "切换标签 · 快捷键 3", run: () => setActiveTab("distill") },
      { kind: "action", icon: "bolt", title: graphSim.replay.open ? (en ? "Close Telemetry Replay" : "关闭回放放电") : stripLeadEmoji(tr.replayIdle), meta: en ? "Toggle Replay · Space to play" : "开关回放 · Space 播放/暂停", run: () => { setActiveTab("map"); toggleReplayDock(); } },
      { kind: "action", icon: "layers", title: state.map3dLayout === "strata" ? (en ? "Switch 3D Layout to Galaxy" : "切换 3D 排布为星云") : (en ? "Switch 3D Layout to Cortical Strata" : "切换 3D 排布为皮层分层"), meta: en ? "3D Layout" : "3D 空间排布", run: () => { setActiveTab("map"); $("strataToggleBtn")?.click(); } },
      { kind: "action", icon: "crosshair", title: en ? "Reset Map Camera" : "重置星图视角", meta: en ? "Shortcut F" : "快捷键 F", run: () => { setActiveTab("map"); fitGraphCamera(graphSim.nodes.length, true); } },
      { kind: "action", icon: "contrast", title: en ? "Cycle Theme (Auto / Light / Dark)" : "切换深浅主题（自动 / 浅色 / 深色）", meta: stripLeadEmoji(tr.themeLabels[state.themePref] || ""), run: () => $("themeBtn").click() },
      { kind: "action", icon: "refresh", title: en ? "Switch Language (EN / 中文)" : "切换界面语言（中 / EN）", meta: state.lang.toUpperCase(), run: () => $("langBtn").click() }
    ];

    actions.forEach((a) => {
      const hay = `${a.title} ${a.meta}`.toLowerCase();
      if (!q || hay.includes(q)) items.push(a);
    });

    // Workspaces from wsSelect
    const wsSel = $("wsSelect");
    if (wsSel) {
      Array.from(wsSel.options).forEach((opt) => {
        if (!opt.value) return;
        const hay = `${opt.textContent} ${opt.value} workspace 工作区`.toLowerCase();
        if (q && !hay.includes(q)) return;
        items.push({
          kind: "workspace",
          icon: "folder",
          title: opt.textContent,
          meta: opt.value,
          run: () => {
            wsSel.value = opt.value;
            wsSel.dispatchEvent(new Event("change"));
          }
        });
      });
    }

    // All Knowledge Map leaves
    const cols = (state.snapshot && state.snapshot.knowledge_map && state.snapshot.knowledge_map.columns) || {};
    const groupOrder = ["shields", "rules", "skills", "docs", "mem_mcp"];
    const nodeHits = [];
    groupOrder.forEach((grp) => {
      (cols[grp] || []).forEach((card) => {
        const hay = `${card.short_name || ""} ${card.title || ""} ${card.uri || ""} ${card.subtitle || ""} ${grp}`.toLowerCase();
        if (q && !hay.includes(q)) return;
        let score = Number(card.degree || 0) + (card.recently_active ? 20 : 0);
        if (q) {
          const sn = String(card.short_name || "").toLowerCase();
          if (sn === q) score += 200;
          else if (sn.startsWith(q)) score += 100;
          else if (sn.includes(q)) score += 50;
        }
        nodeHits.push({
          score,
          kind: "node",
          group: grp,
          icon: grp === "shields" ? "shield" : (grp === "rules" ? "rule" : (grp === "skills" ? "bolt" : "doc")),
          title: card.short_name || card.title || card.uri,
          meta: card.uri,
          uri: card.uri,
          run: (shiftKey) => {
            if (shiftKey) openDrawer(card.uri);
            else locateUriInKnowledgeMap(card.uri);
          }
        });
      });
    });
    nodeHits.sort((a, b) => b.score - a.score);
    const maxNodes = q ? 20 : 8;
    return items.concat(nodeHits.slice(0, maxNodes)).slice(0, 28);
  }

  function renderCmdkList() {
    const list = $("cmdkList");
    if (!list) return;
    const en = state.lang === "en";
    cmdkState.items = collectCmdkItems(cmdkState.query);
    if (cmdkState.activeIdx >= cmdkState.items.length) cmdkState.activeIdx = 0;

    if (cmdkState.items.length === 0) {
      list.innerHTML = `<div class="cmdk-empty">${esc(en ? "No matching nodes, workspaces, or commands" : "未找到匹配的节点、工作区或命令")}</div>`;
      return;
    }

    list.innerHTML = cmdkState.items.map((it, idx) => {
      const badge = it.kind === "node"
        ? it.group
        : (it.kind === "workspace" ? (en ? "Workspace" : "工作区") : (en ? "Action" : "命令"));
      return `
        <button type="button" class="cmdk-item ${idx === cmdkState.activeIdx ? "active" : ""}" data-cidx="${idx}" role="option" aria-selected="${idx === cmdkState.activeIdx ? "true" : "false"}">
          <span class="cmdk-ico ${it.kind === "node" ? esc(it.group || "") : ""}">${uiIcon(it.icon, 14)}</span>
          <span class="cmdk-main">
            <span class="cmdk-title">${esc(it.title)}</span>
            <span class="cmdk-meta">${esc(it.meta || "")}</span>
          </span>
          <span class="cmdk-tag">${esc(badge)}</span>
        </button>
      `;
    }).join("");

    list.querySelectorAll(".cmdk-item").forEach((btn) => {
      btn.addEventListener("mouseenter", () => {
        cmdkState.activeIdx = Number(btn.dataset.cidx);
        list.querySelectorAll(".cmdk-item").forEach((el, i) => {
          el.classList.toggle("active", i === cmdkState.activeIdx);
          el.setAttribute("aria-selected", i === cmdkState.activeIdx ? "true" : "false");
        });
      });
      btn.addEventListener("click", (ev) => {
        executeCmdkIndex(Number(btn.dataset.cidx), ev.shiftKey);
      });
    });
  }

  function executeCmdkIndex(idx, shiftKey = false) {
    const it = cmdkState.items[idx];
    if (!it) return;
    closeCmdk(false);
    it.run(shiftKey);
  }

  function openCmdk(initialQuery = "") {
    cmdkState.opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    cmdkState.open = true;
    cmdkState.query = initialQuery;
    cmdkState.activeIdx = 0;
    const inp = $("cmdkInput");
    const en = state.lang === "en";
    if (inp) {
      inp.value = initialQuery;
      inp.placeholder = en ? "Search nodes, workspaces, or commands..." : "搜索节点、工作区或快捷命令...";
    }
    const foot = $("cmdkFooterHint");
    if (foot) {
      foot.textContent = en
        ? "↑↓ Navigate · Enter Open · Shift+Enter Read Doc · Esc Close"
        : "↑↓ 选择 · Enter 定位/执行 · Shift+Enter 读文档 · Esc 关闭";
    }
    $("cmdkBackdrop").classList.add("open");
    $("cmdkModal").classList.add("open");
    renderCmdkList();
    requestAnimationFrame(() => { if (inp) inp.focus(); });
  }

  function closeCmdk(restoreFocus = true) {
    if (!cmdkState.open) return;
    cmdkState.open = false;
    $("cmdkBackdrop").classList.remove("open");
    $("cmdkModal").classList.remove("open");
    if (restoreFocus && cmdkState.opener && cmdkState.opener.isConnected) {
      cmdkState.opener.focus();
    }
    cmdkState.opener = null;
  }

  function bindGlobalKeyboardAndCmdk() {
    const inp = $("cmdkInput");
    if (inp) {
      inp.addEventListener("input", (ev) => {
        cmdkState.query = ev.target.value || "";
        cmdkState.activeIdx = 0;
        renderCmdkList();
      });
      inp.addEventListener("keydown", (ev) => {
        if (ev.key === "ArrowDown") {
          ev.preventDefault();
          if (cmdkState.items.length > 0) {
            cmdkState.activeIdx = (cmdkState.activeIdx + 1) % cmdkState.items.length;
            renderCmdkList();
            const act = $("cmdkList")?.querySelector(".cmdk-item.active");
            if (act) act.scrollIntoView({ block: "nearest" });
          }
        } else if (ev.key === "ArrowUp") {
          ev.preventDefault();
          if (cmdkState.items.length > 0) {
            cmdkState.activeIdx = (cmdkState.activeIdx - 1 + cmdkState.items.length) % cmdkState.items.length;
            renderCmdkList();
            const act = $("cmdkList")?.querySelector(".cmdk-item.active");
            if (act) act.scrollIntoView({ block: "nearest" });
          }
        } else if (ev.key === "Enter") {
          ev.preventDefault();
          executeCmdkIndex(cmdkState.activeIdx, ev.shiftKey);
        } else if (ev.key === "Escape") {
          ev.preventDefault();
          closeCmdk(true);
        }
      });
    }
    const bd = $("cmdkBackdrop");
    if (bd) bd.addEventListener("click", () => closeCmdk(true));
    const triggerBtn = $("cmdkBtn");
    if (triggerBtn) triggerBtn.addEventListener("click", () => openCmdk(""));

    document.addEventListener("keydown", (ev) => {
      if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === "k") {
        ev.preventDefault();
        if (cmdkState.open) closeCmdk(true);
        else openCmdk("");
        return;
      }
      if (cmdkState.open) return;

      const tag = (ev.target && ev.target.tagName) ? ev.target.tagName.toLowerCase() : "";
      const isTyping = tag === "input" || tag === "textarea" || tag === "select" || (ev.target && ev.target.isContentEditable);

      if (ev.key === "Escape") {
        const pop = $("forcesPopover");
        if (pop && pop.classList.contains("open")) {
          pop.classList.remove("open");
          return;
        }
        if (state.activeTab === "map" && graphSim.replay.open) {
          $("replayCloseBtn")?.click();
          return;
        }
        if (state.activeTab === "map" && state.selectedMapUri) {
          state.selectedMapUri = "";
          state.egoHop = 0;
          clearPathHighlight(true);
          syncStarInspectorCard();
          return;
        }
        return;
      }

      if (isTyping || ev.metaKey || ev.ctrlKey || ev.altKey) return;

      if (ev.key === "1") { setActiveTab("flow"); return; }
      if (ev.key === "2") { setActiveTab("map"); return; }
      if (ev.key === "3") { setActiveTab("distill"); return; }
      if (ev.key === "/") {
        ev.preventDefault();
        if (state.activeTab === "map" && $("mapSearch")) $("mapSearch").focus();
        else openCmdk("");
        return;
      }
      if (state.activeTab === "map") {
        if (ev.key === "f" || ev.key === "F") {
          ev.preventDefault();
          fitGraphCamera(graphSim.nodes.length, true);
          return;
        }
        if (graphSim.replay.open) {
          if (ev.key === " ") {
            ev.preventDefault();
            $("replayPlayBtn")?.click();
            return;
          }
          if (ev.key === "ArrowLeft") {
            ev.preventDefault();
            scrubReplayTo(Math.max(0, graphSim.replay.cursor - 1));
            return;
          }
          if (ev.key === "ArrowRight") {
            ev.preventDefault();
            scrubReplayTo(Math.min(graphSim.replay.events.length - 1, graphSim.replay.cursor + 1));
            return;
          }
        }
      }
    });
  }
