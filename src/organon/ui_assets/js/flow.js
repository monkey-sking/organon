  /* ==================== TAB 1: LIVE FLOW (MASTER-DETAIL TRACE WORKBENCH) ==================== */
  function shortSessionLabel(sid) {
    const s = String(sid || "live");
    if (s.length <= 20) return s;
    const parts = s.split(":");
    if (parts.length === 2) return `${parts[0]}:${parts[1].slice(0, 8)}…`;
    return s.slice(0, 18) + "…";
  }

  function locateUriInKnowledgeMap(uri) {
    if (!uri) return;
    const base = uri.split("#")[0];
    setActiveTab("map");
    state.branchGroup = "all";
    document.querySelectorAll(".group-chip").forEach((c) => c.classList.toggle("active", c.dataset.bgroup === "all"));
    let resolved = resolveGraphUri(base, false);
    if (!resolved && state.repoFocus) {
      state.repoFocus = false;
      updateCosmosButtonsText();
      rebuildGraphFromSnapshot(false, { userFilter: true });
      resolved = resolveGraphUri(base, false);
    }
    if (resolved) {
      state.selectedMapUri = resolved;
      const node = graphSim.nodeByUri.get(resolved);
      if (node) centerCameraOnNode(node);
      syncStarInspectorCard();
      fireNodeDischarge(resolved, { cascade: true });
    }
  }

  let _lastFlowInspKey = "";
  function renderSliceBox(targetEl, rawText) {
    if (!targetEl || !targetEl.isConnected) return;
    targetEl.dataset.rawSlice = rawText || "";
    const copyBtn = $("flowCopySliceBtn");
    if (copyBtn) copyBtn.style.display = rawText ? "" : "none";
    if (rawText && typeof renderRichMarkdown === "function") {
      targetEl.classList.add("rich-md");
      targetEl.innerHTML = renderRichMarkdown(rawText);
    } else {
      targetEl.classList.remove("rich-md");
      targetEl.textContent = rawText || "";
    }
  }

  async function loadFlowSlicePreview(uri, sourceRoot, targetEl) {
    const tr = t();
    const copyBtn = $("flowCopySliceBtn");
    const rootsToTry = [];
    if (sourceRoot) rootsToTry.push(sourceRoot);
    if (state.currentRoot && !rootsToTry.includes(state.currentRoot)) rootsToTry.push(state.currentRoot);
    rootsToTry.push("");

    for (let i = 0; i < rootsToTry.length; i++) {
      const ck = `${rootsToTry[i]}::${uri}`;
      if (state.slicePreviewCache[ck]) {
        renderSliceBox(targetEl, state.slicePreviewCache[ck]);
        return;
      }
    }
    targetEl.classList.remove("rich-md");
    targetEl.textContent = tr.flowSliceLoading;
    if (copyBtn) copyBtn.style.display = "none";

    try {
      let data = null;
      let matchedRoot = "";
      for (let i = 0; i < rootsToTry.length; i++) {
        const tryRoot = rootsToTry[i];
        const qRoot = tryRoot ? `&root=${encodeURIComponent(tryRoot)}` : "";
        const res = await fetch(`/api/inspect?uri=${encodeURIComponent(uri)}${qRoot}`);
        if (!res.ok) continue;
        const parsed = await res.json();
        if (parsed && parsed.rendered) {
          data = parsed;
          matchedRoot = tryRoot;
          break;
        }
      }
      if (data && data.rendered) {
        const lines = String(data.rendered).split("\n");
        const bodyLines = [];
        for (let i = 0; i < lines.length; i++) {
          const ln = lines[i];
          if (ln.startsWith("[⚡") || ln.startsWith("[🛡️")) break;
          bodyLines.push(ln);
          if (bodyLines.length >= 42) break;
        }
        while (bodyLines.length > 0 && (bodyLines[bodyLines.length - 1].trim() === "" || bodyLines[bodyLines.length - 1].trim() === "---")) {
          bodyLines.pop();
        }
        const preview = bodyLines.join("\n").trim() || String(data.rendered).slice(0, 1800);
        state.slicePreviewCache[`${matchedRoot}::${uri}`] = preview;
        renderSliceBox(targetEl, preview);
      } else if (targetEl.isConnected) {
        targetEl.classList.remove("rich-md");
        targetEl.dataset.rawSlice = "";
        targetEl.textContent = tr.flowSliceUnavailable;
        if (copyBtn) copyBtn.style.display = "none";
      }
    } catch (_) {
      if (targetEl.isConnected) {
        targetEl.classList.remove("rich-md");
        targetEl.dataset.rawSlice = "";
        targetEl.textContent = tr.flowSliceUnavailable;
        if (copyBtn) copyBtn.style.display = "none";
      }
    }
  }

  function renderFlow() {
    const tr = t();
    if (!state.snapshot) return;
    const recent = state.snapshot.live_flow.recent || [];

    $("flowTimelineTitle").textContent = tr.flowTimelineTitle;

    // Populate session & event kind filters
    const sessions = Array.from(new Set(recent.map((ev) => ev.session_id).filter(Boolean)));
    const sessSel = $("flowSessionFilter");
    sessSel.innerHTML = [`<option value="">${esc(tr.flowAllSessions)}</option>`]
      .concat(sessions.map((s) => `<option value="${esc(s)}"${s === state.flowSessionFilter ? " selected" : ""}>${esc(shortSessionLabel(s))}</option>`))
      .join("");

    const kindSel = $("flowKindFilter");
    const kinds = ["activate", "recall", "checkpoint"];
    kindSel.innerHTML = [`<option value="">${esc(tr.flowAllKinds)}</option>`]
      .concat(kinds.map((k) => `<option value="${esc(k)}"${k === state.flowKindFilter ? " selected" : ""}>${esc(k)}</option>`))
      .join("");

    const filtered = recent.filter((ev) => {
      if (state.flowSessionFilter && ev.session_id !== state.flowSessionFilter) return false;
      if (state.flowKindFilter && (ev.event_kind || "activate") !== state.flowKindFilter) return false;
      return true;
    });

    const listEl = $("flowTimelineList");
    const prevListScroll = listEl ? listEl.scrollTop : 0;
    const fallbackActive = state.snapshot.live_flow.active;
    const itemsToShow = filtered.length > 0 ? filtered : (recent.length === 0 && fallbackActive ? [fallbackActive] : []);
    $("flowTimelineCount").textContent = String(itemsToShow.length);

    if (itemsToShow.length > 0) {
      if (!state.activeFlow || (filtered.length > 0 && !filtered.some((ev) => ev.source.uri === state.activeFlow.source.uri && ev.ts === state.activeFlow.ts))) {
        state.activeFlow = itemsToShow[0];
      }
    } else {
      state.activeFlow = null;
    }
    const flow = itemsToShow.length > 0 ? (state.activeFlow || fallbackActive) : null;
    const hasFilters = Boolean(state.flowSessionFilter || state.flowKindFilter);

    if (itemsToShow.length === 0) {
      listEl.innerHTML = `
        <div class="flow-empty-box">
          <div class="promo-meta">${esc(tr.flowNoEvents)}</div>
          ${hasFilters ? `<button type="button" class="mini-action-btn" id="flowResetFiltersBtn">${esc(tr.resetFiltersBtn)}</button>` : ""}
        </div>
      `;
      const resetBtn = $("flowResetFiltersBtn");
      if (resetBtn) {
        resetBtn.addEventListener("click", () => {
          state.flowSessionFilter = "";
          state.flowKindFilter = "";
          renderFlow();
        });
      }
    } else {
      listEl.innerHTML = itemsToShow.map((ev, idx) => {
        const isAct = flow && flow.source.uri === ev.source.uri && flow.ts === ev.ts;
        const kind = ev.event_kind || ev.mode || "activate";
        const recN = (ev.recalled || []).length;
        const shN = (ev.shields || []).length;
        const rep = Number(ev.repeat_count || 1);
        return `
          <button class="trace-item ${isAct ? "active" : ""}" data-tidx="${idx}">
            <div class="trace-top">
              <span class="kind-pill ${esc(kind)}">${esc(kind)}</span>
              <span class="trace-time">${esc(fmtReplayClock(ev.ts))}</span>
              ${rep > 1 ? `<span class="trace-repeat">×${rep}</span>` : ""}
              <span class="trace-repo" title="${esc(ev.root_name || "")}">${esc(ev.root_name || "")}</span>
            </div>
            <div class="trace-name">${esc(ev.source.short_name)}</div>
            <div class="trace-foot">
              <span>${esc(shortSessionLabel(ev.session_id))}</span>
              <span class="trace-badges">
                ${recN > 0 ? `<span class="trace-stat">${uiIcon("bolt", 11)}${recN}</span>` : ""}
                ${shN > 0 ? `<span class="trace-stat" style="color:var(--amber)">${uiIcon("shield", 11)}${shN}</span>` : ""}
              </span>
            </div>
          </button>
        `;
      }).join("");
      listEl.querySelectorAll(".trace-item").forEach((btn) => {
        btn.addEventListener("click", () => {
          state.activeFlow = itemsToShow[Number(btn.dataset.tidx)];
          renderHeader();
          renderFlow();
        });
      });
      listEl.scrollTop = prevListScroll;
    }

    const insp = $("flowInspectorBody");
    if (!flow) {
      _lastFlowInspKey = "";
      insp.innerHTML = `
        <div class="flow-empty-box" style="padding:36px 20px;">
          <div class="promo-meta">${esc(tr.flowNoEvents)}</div>
          ${hasFilters ? `<button type="button" class="mini-action-btn primary" id="flowInspResetFiltersBtn">${esc(tr.resetFiltersBtn)}</button>` : ""}
        </div>
      `;
      const inspReset = $("flowInspResetFiltersBtn");
      if (inspReset) {
        inspReset.addEventListener("click", () => {
          state.flowSessionFilter = "";
          state.flowKindFilter = "";
          renderFlow();
        });
      }
      return;
    }

    const src = flow.source;
    const kind = flow.event_kind || flow.mode || "activate";
    const recalled = flow.recalled || [];
    const shields = flow.shields || [];
    const gates = flow.gates || [];
    const savedPct = flow.metrics ? flow.metrics.saved_pct : 0;
    const nextInspKey = `${state.lang}|${flow.ts}|${src.uri}|${kind}|${flow.repeat_count || 1}|${recalled.length}|${shields.length}`;
    if (nextInspKey === _lastFlowInspKey && insp.childElementCount > 0) {
      return;
    }
    _lastFlowInspKey = nextInspKey;

    let synCardsHtml = "";
    if (recalled.length === 0 && shields.length === 0) {
      synCardsHtml = `<div class="f-card-meta">${esc(tr.noRecalled)}</div>`;
    } else {
      synCardsHtml = `<div class="insp-cards-grid">`;
      recalled.forEach((rc) => {
        const isRule = rc.branch === "rule";
        const badgeText = rc.kind.includes("hebbian")
          ? tr.coUsed(rc.coactivations || 1)
          : (rc.kind.includes("explicit") ? tr.explicitTag : tr.innateTag);
        const badgeCls = (rc.kind.includes("hebbian") || rc.kind.includes("explicit")) ? "blue" : "neutral";
        const cardDesc = rc.summary || rc.reason || "";
        synCardsHtml += `
          <button type="button" class="f-card ${isRule ? "rule-card" : ""}" data-uri="${esc(rc.uri)}" title="${esc(cardDesc)}">
            <div class="f-card-head">
              <div class="f-card-title">${esc(rc.branch)}://${esc(rc.short_name)}</div>
              <span class="f-tag ${badgeCls}">${esc(badgeText)}</span>
            </div>
            <div class="f-card-meta">${esc(cardDesc)}</div>
          </button>
        `;
      });
      shields.forEach((sh) => {
        synCardsHtml += `
          <button type="button" class="f-card shield-card" data-uri="${esc(sh.uri)}" title="${esc(sh.hazard || "")}">
            <div class="f-card-head">
              <div class="f-card-title">${uiIcon("shield", 13)}<span>${esc(sh.short_name)}</span></div>
              <span class="f-tag amber">${esc(tr.pitfallMatch)}</span>
            </div>
            <div class="f-card-meta">${esc(sh.hazard)}</div>
          </button>
        `;
      });
      synCardsHtml += `</div>`;
    }

    const gatesHtml = gates.length === 0
      ? `<div class="f-card-meta" style="margin-top:10px;">${esc(tr.noGates)}</div>`
      : `<div class="gate-strip">${gates.map((g) => `<span class="gate-pill-tag">${uiIcon("bolt", 11)}<span>${esc(g.cmd)}</span>${uiIcon("check", 11)}</span>`).join("")}</div>`;

    const copySliceLabel = state.lang === "en" ? "Copy Slice" : "复制切片";
    insp.innerHTML = `
      <div class="insp-section">
        <div class="insp-section-head">
          <span class="insp-kicker">${esc(tr.step1)}</span>
          <span class="kind-pill ${esc(kind)}">${esc(kind)}</span>
        </div>
        <div class="insp-source-title">${uiIcon(src.branch === "rule" ? "rule" : (src.branch === "skill" ? "bolt" : "doc"), 17)}<span>${esc(src.short_name)}</span></div>
        <div class="insp-uri">${esc(src.uri)}</div>
        ${src.subtitle ? `<div class="f-card-meta" style="margin-top:6px;">${esc(src.subtitle)}</div>` : ""}
        <div class="insp-meta-strip">
          <span class="insp-meta-chip">${esc(fmtReplayClock(flow.ts))}</span>
          <span class="insp-meta-chip">${esc(flow.session_id || "live")}</span>
          ${flow.root_name ? `<span class="insp-meta-chip">${uiIcon("folder", 11)} ${esc(flow.root_name)}</span>` : ""}
          <span class="insp-meta-chip">${esc(tr.linesRead(src.lines_read))}</span>
          <span class="insp-meta-chip good">-${savedPct}% Context</span>
        </div>
        <div class="insp-actions">
          <button class="mini-action-btn primary" id="flowOpenFullBtn">${uiIcon("book", 13)}<span>${esc(stripLeadEmoji(tr.flowOpenFull))}</span></button>
          <button class="mini-action-btn" id="flowLocateMapBtn">${uiIcon("crosshair", 13)}<span>${esc(stripLeadEmoji(tr.flowLocateMap))}</span></button>
        </div>
      </div>

      <div class="insp-section">
        <div class="insp-section-head">
          <span class="insp-kicker">${esc(tr.step2)}</span>
          <span class="flow-pane-count">${recalled.length + shields.length}</span>
        </div>
        ${synCardsHtml}
      </div>

      <div class="insp-section">
        <div class="insp-section-head">
          <span class="insp-kicker">${esc(tr.flowSliceTitle)}</span>
          <button type="button" class="retro-mini-btn" id="flowCopySliceBtn">${uiIcon("copy", 12)}<span>${esc(copySliceLabel)}</span></button>
        </div>
        <div class="slice-preview-box" id="flowSlicePreview">${esc(src.snippet || tr.flowSliceLoading)}</div>
        ${gatesHtml}
      </div>
    `;

    $("flowOpenFullBtn").addEventListener("click", () => openDrawer(src.uri, flow.source_root || ""));
    $("flowLocateMapBtn").addEventListener("click", () => locateUriInKnowledgeMap(src.uri));
    const copyBtn = $("flowCopySliceBtn");
    if (copyBtn) {
      copyBtn.addEventListener("click", async () => {
        const previewEl = $("flowSlicePreview");
        const txt = (previewEl && previewEl.dataset.rawSlice) || (previewEl && previewEl.textContent) || "";
        if (!txt) return;
        try {
          await navigator.clipboard.writeText(txt);
          showToast(state.lang === "en" ? "Copied slice preview" : "已复制切片内容");
        } catch (_) {
          showToast(t().clipboardErr, "error");
        }
      });
    }
    insp.querySelectorAll(".f-card[data-uri]").forEach((el) => {
      el.addEventListener("click", () => openDrawer(el.dataset.uri, flow.source_root || ""));
    });

    const previewEl = $("flowSlicePreview");
    if (previewEl) {
      if (src.snippet) renderSliceBox(previewEl, src.snippet);
      loadFlowSlicePreview(src.uri, flow.source_root || "", previewEl);
    }
  }

  $("flowSessionFilter").addEventListener("change", (ev) => {
    state.flowSessionFilter = ev.target.value || "";
    renderFlow();
  });
  $("flowKindFilter").addEventListener("change", (ev) => {
    state.flowKindFilter = ev.target.value || "";
    renderFlow();
  });

  function drawFlowConnectors() {
    // Master-detail workbench needs no floating SVG lines
  }
