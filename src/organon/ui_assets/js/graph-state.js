  /* ==================== TAB 2: 3D CORTICAL CONSTELLATION STATE + NEURAL DISCHARGE ==================== */
  const GROUP_COLORS = {
    dark: {
      docs: "#60a5fa",
      rules: "#a78bfa",
      skills: "#22d3ee",
      shields: "#fbbf24",
      mem_mcp: "#34d399"
    },
    light: {
      docs: "#2563eb",
      rules: "#7c3aed",
      skills: "#0891b2",
      shields: "#d97706",
      mem_mcp: "#15803d"
    }
  };

  const SECTOR_ANGLE = {
    docs: 0.0,
    rules: 1.25,
    skills: 2.51,
    shields: 3.77,
    mem_mcp: 5.02
  };

  const SECTOR_VEC3 = {
    docs: [0.64, 0.14, 0.75],
    rules: [-0.46, 0.78, 0.42],
    skills: [0.74, -0.06, -0.67],
    shields: [0.16, 0.88, -0.45],
    mem_mcp: [-0.66, -0.68, -0.32]
  };

  const STRATA_Y = {
    rules: 112,
    shields: 118,
    docs: 6,
    skills: -6,
    mem_mcp: -112
  };

  const graphSim = {
    nodes: [],
    nodeByUri: new Map(),
    edges: [],
    adj: new Map(),
    ripples: [],
    bolts: [],
    alpha: 0.9,
    alphaTarget: 0.0,
    centerForce: 0.015,
    repelForce: 760,
    linkDist: 112,
    width: 960,
    height: 640,
    dpr: 1,
    draggingNode: null,
    timelapse: {
      active: false,
      orderedUris: [],
      revealedSet: new Set(),
      cursor: 0,
      lastSpawnAt: 0
    },
    replay: {
      open: false,
      playing: false,
      loading: false,
      inFlight: false,
      scrubbing: false,
      windowMinutes: 30,
      speed: 1,
      events: [],
      sessions: [],
      sessionFilter: "",
      totalRecorded: 0,
      cursor: -1,
      nextFireAt: 0,
      activeUri: "",
      lastFetchedAt: 0,
      reqSeq: 0,
      refreshTimer: null,
      pendingRefresh: false
    },
    rafId: 0
  };

  function resizeCosmosCanvas() {
    const stage = $("cosmosStage") || $("cosmosShell");
    const labelCanvas = $("cosmosLabelCanvas");
    if (!stage) return;
    const rect = stage.getBoundingClientRect();
    if (rect.width < 40 || rect.height < 40) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    graphSim.width = rect.width;
    graphSim.height = rect.height;
    graphSim.dpr = dpr;
    if (labelCanvas) {
      labelCanvas.width = Math.round(rect.width * dpr);
      labelCanvas.height = Math.round(rect.height * dpr);
    }
    if (typeof cosmos3D !== "undefined" && cosmos3D.ready) {
      cosmos3D.resize(rect.width, rect.height, dpr);
    }
  }

  function centerCameraOnNode(node) {
    if (!node) return;
    if (typeof cosmos3D !== "undefined" && cosmos3D.ready) {
      cosmos3D.centerOnNode(node);
      ensureAnimationLoop();
    }
  }

  function edgePairKey(u1, u2) {
    return u1 <= u2 ? `${u1}|${u2}` : `${u2}|${u1}`;
  }

  function clearPathHighlight(clearArmed = true) {
    if (clearArmed) state.pathSourceUri = "";
    state.pathHighlightUris = new Set();
    state.pathHighlightEdges = new Set();
    state.pathChain = [];
  }

  function computeEgoSubgraph(rootUri, maxHop) {
    if (!rootUri || !maxHop || !graphSim.nodeByUri.has(rootUri)) return null;
    const visited = new Set([rootUri]);
    const queue = [{ uri: rootUri, depth: 0 }];
    let head = 0;
    while (head < queue.length) {
      const cur = queue[head++];
      if (cur.depth >= maxHop) continue;
      const nbrs = graphSim.adj.get(cur.uri) || [];
      for (let i = 0; i < nbrs.length; i++) {
        const nextU = nbrs[i].other.uri;
        if (!visited.has(nextU)) {
          visited.add(nextU);
          queue.push({ uri: nextU, depth: cur.depth + 1 });
        }
      }
    }
    return visited;
  }

  function computeShortestSynapsePath(srcUri, dstUri) {
    if (!srcUri || !dstUri || !graphSim.nodeByUri.has(srcUri) || !graphSim.nodeByUri.has(dstUri)) return null;
    if (srcUri === dstUri) return { uris: [srcUri], edgeKeys: new Set(), totalCost: 0 };
    const dist = new Map([[srcUri, 0]]);
    const prev = new Map();
    const visited = new Set();
    const queue = [{ uri: srcUri, cost: 0 }];
    while (queue.length > 0) {
      queue.sort((a, b) => a.cost - b.cost);
      const cur = queue.shift();
      if (visited.has(cur.uri)) continue;
      visited.add(cur.uri);
      if (cur.uri === dstUri) break;
      const nbrs = graphSim.adj.get(cur.uri) || [];
      for (let i = 0; i < nbrs.length; i++) {
        const { other, edge } = nbrs[i];
        if (visited.has(other.uri)) continue;
        const c = typeof edge.closeness === "number" ? edge.closeness : 0.25;
        const w = Math.max(0.05, 1.05 - 0.6 * c);
        const nextCost = cur.cost + w;
        if (nextCost < (dist.has(other.uri) ? dist.get(other.uri) : Infinity)) {
          dist.set(other.uri, nextCost);
          prev.set(other.uri, cur.uri);
          queue.push({ uri: other.uri, cost: nextCost });
        }
      }
    }
    if (!dist.has(dstUri)) return null;
    const uris = [];
    const edgeKeys = new Set();
    let step = dstUri;
    while (step) {
      uris.push(step);
      const p = prev.get(step);
      if (p) edgeKeys.add(edgePairKey(p, step));
      step = p || null;
    }
    uris.reverse();
    return { uris, edgeKeys, totalCost: dist.get(dstUri) };
  }

  function runPathfindingTo(targetUri) {
    const srcUri = state.pathSourceUri;
    if (!srcUri) return false;
    state.pathSourceUri = "";
    if (!targetUri || targetUri === srcUri) {
      clearPathHighlight(true);
      syncStarInspectorCard();
      return true;
    }
    const res = computeShortestSynapsePath(srcUri, targetUri);
    if (!res) {
      clearPathHighlight(true);
      state.selectedMapUri = targetUri;
      state.egoHop = 0;
      syncStarInspectorCard();
      showToast(t().pathNotFound);
      return true;
    }
    state.pathHighlightUris = new Set(res.uris);
    state.pathHighlightEdges = res.edgeKeys;
    state.pathChain = res.uris.map((u) => {
      const nd = graphSim.nodeByUri.get(u);
      return { uri: u, short_name: nd ? nd.short_name : u };
    });
    state.selectedMapUri = targetUri;
    state.egoHop = 0;
    syncStarInspectorCard();
    showToast(t().pathFoundToast(Math.max(1, res.uris.length - 1)));
    // Pulse bolts sequentially along the discovered path (zero physics reheat)
    for (let i = 0; i < res.uris.length - 1; i++) {
      const aNode = graphSim.nodeByUri.get(res.uris[i]);
      const bNode = graphSim.nodeByUri.get(res.uris[i + 1]);
      if (!aNode || !bNode) continue;
      aNode.energy = Math.max(aNode.energy, 0.92);
      const matchEdge = (graphSim.adj.get(aNode.uri) || []).find((x) => x.other.uri === bNode.uri)?.edge || null;
      if (matchEdge) matchEdge.energy = 1.0;
      setTimeout(() => {
        graphSim.bolts.push({
          from: aNode,
          to: bNode,
          edge: matchEdge,
          t: 0,
          speed: 0.045,
          colorKind: "violet",
          hop: 1,
          allowCascade: false
        });
        ensureAnimationLoop();
      }, i * 160);
    }
    ensureAnimationLoop();
    return true;
  }

  function findExistingNeighborPos(uri, prevMap, allEdges) {
    if (!allEdges || !prevMap || prevMap.size === 0) return null;
    for (let i = 0; i < allEdges.length; i++) {
      const e = allEdges[i];
      if (e.source === uri && prevMap.has(e.target)) return prevMap.get(e.target);
      if (e.target === uri && prevMap.has(e.source)) return prevMap.get(e.source);
    }
    return null;
  }

  function isMobileViewport() {
    return Boolean(window.matchMedia && window.matchMedia("(max-width: 768px)").matches);
  }

  function syncSidebarVisibility() {
    const q = state.mapQuery.trim();
    if (state.sidebarUserPinned !== null) {
      state.sidebarOpen = state.sidebarUserPinned;
    } else if (isMobileViewport()) {
      state.sidebarOpen = false;
    } else {
      state.sidebarOpen = state.branchGroup !== "all" || Boolean(q);
    }
    const sb = $("mapSidebar");
    const sbBackdrop = $("sidebarBackdrop");
    if (sb) {
      const wasCollapsed = sb.classList.contains("collapsed");
      sb.classList.toggle("collapsed", !state.sidebarOpen);
      if (sbBackdrop) sbBackdrop.classList.toggle("open", state.sidebarOpen);
      if (wasCollapsed !== !state.sidebarOpen) {
        requestAnimationFrame(() => {
          resizeCosmosCanvas();
          if (state.activeTab === "map") drawActiveMap();
        });
      }
    }
    const btn = $("dirToggleBtn");
    if (btn) {
      btn.classList.toggle("active", state.sidebarOpen);
      btn.setAttribute("aria-expanded", state.sidebarOpen ? "true" : "false");
    }
  }

  function renderMapSidebar(visibleItems, km) {
    const tr = t();
    const body = $("mapSidebarBody");
    if (!body) return;

    const branchTitleMap = {
      all: tr.grpAll,
      docs: tr.colDocs,
      rules: tr.colRules,
      skills: tr.colSkills,
      shields: tr.colShields,
      mem_mcp: tr.colMem
    };
    $("sidebarTitle").textContent = branchTitleMap[state.branchGroup] || tr.dirTitle;

    const palette = isDarkTheme() ? GROUP_COLORS.dark : GROUP_COLORS.light;
    const q = state.mapQuery.trim().toLowerCase();

    if (state.branchGroup === "shields") {
      const antibodies = (km.antibodies || []).filter((ab) => {
        if (!q) return true;
        return `${ab.source_short} ${ab.target_short} ${ab.hazard} ${ab.source_uri} ${ab.target_uri}`.toLowerCase().includes(q);
      });
      const coveredTargets = new Set(antibodies.map((a) => a.target_uri));
      const retroShields = (km.columns?.shields || []).filter((item) => {
        if (coveredTargets.has(item.uri)) return false;
        if (antibodies.some((a) => a.source_uri === item.uri)) return false;
        if (q && !(`${item.short_name} ${item.subtitle} ${item.uri}`).toLowerCase().includes(q)) return false;
        return item.guards !== undefined;
      });
      $("sidebarCount").textContent = String(antibodies.length + retroShields.length);

      let html = "";
      if (antibodies.length > 0) {
        html += `<details class="dir-group" open><summary><span>🛡️ ${esc(tr.abGroupTitle(antibodies.length))}</span></summary><div class="dir-list">`;
        antibodies.forEach((ab, idx) => {
          const isAct = state.selectedMapUri === ab.target_uri || state.selectedMapUri === ab.source_uri;
          html += `
            <button class="dir-item ${isAct ? "active" : ""}" data-ab-idx="${idx}">
              <div class="dir-item-top">
                <span class="g-dot" style="background:${palette.shields}"></span>
                <span class="dir-item-name" title="${esc(ab.source_uri)} → ${esc(ab.target_uri)}">${esc(ab.source_short)} → ${esc(ab.target_short)}</span>
                <span class="scope-pill shield">${esc(tr.scopeShield)}</span>
              </div>
              <div class="dir-item-sub" title="${esc(ab.hazard)}">${esc(ab.hazard)}</div>
            </button>
          `;
        });
        html += `</div></details>`;
      }
      if (retroShields.length > 0) {
        html += `<details class="dir-group" open><summary><span>📋 ${esc(tr.retroShieldsGrp(retroShields.length))}</span></summary><div class="dir-list">`;
        retroShields.forEach((item) => {
          const isAct = state.selectedMapUri === item.uri;
          html += `
            <button class="dir-item ${isAct ? "active" : ""}" data-dir-uri="${esc(item.uri)}">
              <div class="dir-item-top">
                <span class="g-dot" style="background:${palette.shields}"></span>
                <span class="dir-item-name">${esc(item.short_name)}</span>
                <span class="dir-deg">${item.degree || 0}↗</span>
              </div>
              ${item.subtitle ? `<div class="dir-item-sub">${esc(item.subtitle)}</div>` : ""}
            </button>
          `;
        });
        html += `</div></details>`;
      }
      if (!html) {
        html = `<div class="promo-meta" style="padding:16px 8px;text-align:center;">${esc(tr.dirEmpty)}</div>`;
      }
      body.innerHTML = html;

      body.querySelectorAll(".dir-item[data-ab-idx]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const ab = antibodies[Number(btn.dataset.abIdx)];
          if (!ab) return;
          const focusU = graphSim.nodeByUri.has(ab.target_uri) ? ab.target_uri : ab.source_uri;
          if (state.pathSourceUri && runPathfindingTo(focusU)) {
            renderMapSidebar(visibleItems, km);
            return;
          }
          state.selectedMapUri = focusU;
          const node = graphSim.nodeByUri.get(focusU);
          if (node) centerCameraOnNode(node);
          syncStarInspectorCard();
          if (graphSim.nodeByUri.has(ab.source_uri)) fireNodeDischarge(ab.source_uri, { cascade: true });
          if (graphSim.nodeByUri.has(ab.target_uri)) fireNodeDischarge(ab.target_uri, { cascade: true });
          renderMapSidebar(visibleItems, km);
          openDrawer(ab.target_uri);
        });
      });
      body.querySelectorAll(".dir-item[data-dir-uri]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const uri = btn.dataset.dirUri;
          if (state.pathSourceUri && runPathfindingTo(uri)) {
            renderMapSidebar(visibleItems, km);
            return;
          }
          state.selectedMapUri = uri;
          const node = graphSim.nodeByUri.get(uri);
          if (node) centerCameraOnNode(node);
          syncStarInspectorCard();
          fireNodeDischarge(uri, { cascade: true });
          renderMapSidebar(visibleItems, km);
          openDrawer(uri);
        });
      });
      return;
    }

    $("sidebarCount").textContent = String(visibleItems.length);
    if (visibleItems.length === 0) {
      body.innerHTML = `<div class="promo-meta" style="padding:16px 8px;text-align:center;">${esc(tr.dirEmpty)}</div>`;
      return;
    }

    const byScope = { repo: [], global: [], mount: [] };
    visibleItems.forEach((it) => {
      const sc = it.scope || (it.repo_local === false ? "global" : "repo");
      if (byScope[sc]) byScope[sc].push(it);
      else byScope.global.push(it);
    });

    const scopeOrder = [
      { key: "repo", title: tr.scopeRepoGrp(byScope.repo.length), pill: tr.scopeRepo, showIfEmpty: state.branchGroup === "rules" },
      { key: "global", title: tr.scopeGlobalGrp(byScope.global.length), pill: tr.scopeGlobal, showIfEmpty: false },
      { key: "mount", title: tr.scopeMountGrp(byScope.mount.length), pill: tr.scopeMount, showIfEmpty: false }
    ];

    let html = "";
    scopeOrder.forEach((sg) => {
      const arr = byScope[sg.key];
      if (arr.length === 0 && !sg.showIfEmpty) return;
      const openAttr = arr.length > 0 ? "open" : "";
      html += `<details class="dir-group" ${openAttr}><summary><span>${esc(sg.title)}</span></summary><div class="dir-list">`;
      if (arr.length === 0) {
        html += `<div class="promo-meta" style="padding:6px 8px;">0</div>`;
      } else {
        arr.slice(0, 120).forEach((it) => {
          const isAct = state.selectedMapUri === it.uri;
          const dotCol = palette[it.group] || palette.docs;
          html += `
            <button class="dir-item ${isAct ? "active" : ""}" data-dir-uri="${esc(it.uri)}">
              <div class="dir-item-top">
                <span class="g-dot" style="background:${dotCol}"></span>
                <span class="dir-item-name" title="${esc(it.uri)}">${esc(it.short_name)}</span>
                <span class="scope-pill ${esc(sg.key)}">${esc(sg.pill)}</span>
                ${it.activation_count > 0 ? `<span class="dir-deg">${it.activation_count}×</span>` : (it.degree > 0 ? `<span class="dir-deg">${it.degree}↗</span>` : "")}
              </div>
              ${it.subtitle ? `<div class="dir-item-sub" title="${esc(it.subtitle)}">${esc(it.subtitle)}</div>` : ""}
            </button>
          `;
        });
      }
      html += `</div></details>`;
    });
    body.innerHTML = html;

    body.querySelectorAll(".dir-item[data-dir-uri]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const uri = btn.dataset.dirUri;
        if (state.pathSourceUri && runPathfindingTo(uri)) {
          renderMapSidebar(visibleItems, km);
          return;
        }
        state.selectedMapUri = uri;
        const node = graphSim.nodeByUri.get(uri);
        if (node) centerCameraOnNode(node);
        syncStarInspectorCard();
        fireNodeDischarge(uri, { cascade: true });
        renderMapSidebar(visibleItems, km);
        openDrawer(uri);
      });
    });
  }

  function computeEdgeCloseness(e) {
    const w = Math.max(0.15, Number(e.weight || 0.7));
    const co = Math.max(0, Number(e.coactivations || 0));
    const wNorm = Math.min(1, Math.max(0, (w - 0.5) / 1.5));
    const coNorm = Math.min(1, Math.log1p(co) / Math.log1p(16));
    if (e.kind === "explicit") {
      return Math.min(1, 0.52 + 0.20 * wNorm + 0.28 * coNorm);
    }
    if (e.kind === "hebbian") {
      return Math.min(0.92, 0.22 + 0.38 * wNorm + 0.32 * coNorm);
    }
    if (e.kind === "antibody") {
      return Math.min(0.90, 0.55 + 0.30 * wNorm);
    }
    return Math.min(0.45, 0.08 + 0.34 * wNorm);
  }

  function rebuildGraphFromSnapshot(isFirstLoad, opts = {}) {
    if (!state.snapshot) return;
    const km = state.snapshot.knowledge_map;
    const tr = t();

    $("fltAll").textContent = tr.fltAll(km.counts.total);
    $("fltActive").textContent = tr.fltActive(km.counts.active);
    $("fltFading").textContent = tr.fltFading(km.counts.fading);
    $("fltOrphan").textContent = tr.fltOrphan(km.counts.orphan);
    $("pruneBtn").textContent = tr.sleepPrune;

    syncSidebarVisibility();

    const prevMap = graphSim.nodeByUri;
    const prevUris = new Set(prevMap.keys());
    const prevEdgeKeys = new Set(
      graphSim.edges.map((e) => edgePairKey(e.source.uri, e.target.uri))
    );
    let addedCount = 0;
    const nextNodes = [];
    const nextMap = new Map();
    const sidebarItems = [];
    const q = state.mapQuery.trim().toLowerCase();

    const groups = ["docs", "rules", "skills", "shields", "mem_mcp"];
    const cardByUri = new Map();
    groups.forEach((grp) => {
      (km.columns[grp] || []).forEach((it) => {
        cardByUri.set(it.uri, { ...it, group: grp });
      });
    });

    let idxCounter = 0;
    const addNode = (item, grp) => {
      if (nextMap.has(item.uri)) return;
      const prev = prevMap.get(item.uri);
      const deg = Number(item.degree || 0);
      const co = Number(item.coactivations || 0);
      const act = Number(item.activation_count || 0);
      const actBoost = Math.min(10.8, Math.log1p(act) * 1.65);
      const degBoost = Math.min(3.4, Math.sqrt(deg) * 0.58);
      const coBoost = Math.min(2.4, Math.log1p(co) * 0.62);
      const baseR = Math.min(17.8, 2.5 + actBoost + degBoost + coBoost);

      const golden = idxCounter * 2.3999632;
      const sector = SECTOR_ANGLE[grp] || 0;
      const spiralR = deg > 0
        ? 42 + Math.sqrt(idxCounter + 1) * 28
        : 185 + Math.sqrt(idxCounter + 1) * 22;
      const initAngle = golden * 0.72 + sector * 0.28;
      const sec3 = SECTOR_VEC3[grp] || [0, 0, 1];
      const elev = Math.sin(idxCounter * 1.6180339) * 0.72;
      const initZ = state.map3dLayout === "strata"
        ? Math.sin(initAngle) * spiralR * 0.85
        : (sec3[2] * spiralR * 0.52 + elev * spiralR * 0.56);
      const initY = state.map3dLayout === "strata"
        ? (STRATA_Y[grp] || 0) + (Math.cos(idxCounter * 2.1) * 10)
        : Math.sin(initAngle) * spiralR;

      let initX = Math.cos(initAngle) * spiralR;
      let initYFinal = initY;
      let initZFinal = initZ;
      if (!prev) {
        if (!prevUris.has(item.uri)) addedCount += 1;
        if (!isFirstLoad) {
          const hinted = findExistingNeighborPos(item.uri, prevMap, km.edges);
          if (hinted) {
            const jAng = Math.random() * Math.PI * 2;
            const jDist = 28 + Math.random() * 24;
            initX = hinted.x + Math.cos(jAng) * jDist;
            initYFinal = hinted.y + Math.sin(jAng) * jDist;
            initZFinal = (hinted.z || 0) + (Math.random() - 0.5) * 32;
          }
        }
      }

      const node = {
        uri: item.uri,
        short_name: item.short_name,
        title: item.title || item.short_name,
        subtitle: item.subtitle || "",
        branch: item.branch,
        scope: item.scope || (item.repo_local === false ? "global" : "repo"),
        group: grp,
        status: item.status || "active",
        days_left: item.days_left,
        degree: deg,
        coactivations: co,
        activation_count: act,
        mtime: Number(item.mtime || 0),
        r: baseR,
        x: prev ? prev.x : initX,
        y: prev ? prev.y : initYFinal,
        z: prev && typeof prev.z === "number" ? prev.z : initZFinal,
        vx: prev ? prev.vx : 0,
        vy: prev ? prev.vy : 0,
        vz: prev && typeof prev.vz === "number" ? prev.vz : 0,
        fx: null,
        fy: null,
        fz: null,
        energy: prev ? prev.energy : 0,
        birthScale: prev ? prev.birthScale : 1.0
      };
      idxCounter += 1;
      nextNodes.push(node);
      nextMap.set(node.uri, node);
      sidebarItems.push({ ...item, group: grp, scope: node.scope });
    };

    if (state.branchGroup === "shields") {
      // Include all retro shields + both endpoints of every persisted antibody edge
      (km.columns.shields || []).forEach((item) => {
        if (state.mapFilter !== "all" && item.status !== state.mapFilter) return;
        if (q && !(`${item.short_name} ${item.subtitle} ${item.uri}`).toLowerCase().includes(q)) return;
        addNode(item, "shields");
      });
      (km.antibodies || []).forEach((ab) => {
        if (q && !(`${ab.source_short} ${ab.target_short} ${ab.hazard} ${ab.source_uri} ${ab.target_uri}`).toLowerCase().includes(q)) return;
        [
          { uri: ab.source_uri, short_name: ab.source_short },
          { uri: ab.target_uri, short_name: ab.target_short }
        ].forEach((ep) => {
          const existing = cardByUri.get(ep.uri);
          if (existing) {
            addNode(existing, existing.group === "shields" ? "shields" : existing.group);
          } else {
            addNode({
              uri: ep.uri,
              short_name: ep.short_name,
              title: ep.short_name,
              subtitle: ab.hazard,
              branch: "shield",
              scope: "global",
              status: "active",
              degree: 1,
              coactivations: 0,
              activation_count: 0,
              mtime: 0
            }, "shields");
          }
        });
      });
    } else {
      groups.forEach((grp) => {
        if (state.branchGroup !== "all" && state.branchGroup !== grp) return;
        const items = km.columns[grp] || [];
        items.forEach((item) => {
          if (state.mapFilter !== "all" && item.status !== state.mapFilter) return;
          // In Repo Focus on "all" galaxy, keep repo-local, global rules, shields, and active nodes;
          // when user clicks a specific branch chip (e.g. Rules / Docs / Skills) or searches, never silently hide them!
          if (
            state.branchGroup === "all" &&
            state.repoFocus &&
            !q &&
            item.repo_local === false &&
            item.branch !== "rule" &&
            item.branch !== "shield" &&
            !item.recently_active &&
            Number(item.coactivations || 0) === 0
          ) {
            return;
          }
          if (q && !(`${item.short_name} ${item.subtitle} ${item.uri}`).toLowerCase().includes(q)) return;
          addNode(item, grp);
        });
      });
    }

    const nextEdges = [];
    const nextAdj = new Map();
    nextNodes.forEach((n) => nextAdj.set(n.uri, []));

    (km.edges || []).forEach((e) => {
      if (state.branchGroup === "shields" && e.kind !== "antibody") return;
      const sNode = nextMap.get(e.source);
      const tNode = nextMap.get(e.target);
      if (!sNode || !tNode) return;
      const edgeObj = {
        source: sNode,
        target: tNode,
        kind: e.kind,
        weight: Number(e.weight || 0.7),
        coactivations: Number(e.coactivations || 0),
        distinct_sessions: Number(e.distinct_sessions || 0),
        auto_promoted: Boolean(e.auto_promoted),
        days_left: e.days_left != null ? Number(e.days_left) : null,
        reason: e.reason || "",
        energy: 0
      };
      edgeObj.closeness = computeEdgeCloseness(edgeObj);
      nextEdges.push(edgeObj);
      nextAdj.get(sNode.uri).push({ other: tNode, edge: edgeObj });
      nextAdj.get(tNode.uri).push({ other: sNode, edge: edgeObj });
    });
    nextAdj.forEach((arr) => {
      arr.sort((a, b) => (b.edge.closeness - a.edge.closeness) || (b.edge.weight - a.edge.weight));
    });

    graphSim.nodes = nextNodes;
    graphSim.nodeByUri = nextMap;
    graphSim.edges = nextEdges;
    graphSim.adj = nextAdj;
    if (state.selectedMapUri && !nextMap.has(state.selectedMapUri)) {
      state.selectedMapUri = "";
      state.egoHop = 0;
    }
    if (state.hoveredMapUri && !nextMap.has(state.hoveredMapUri)) {
      state.hoveredMapUri = "";
    }
    if (state.pathSourceUri && !nextMap.has(state.pathSourceUri)) {
      state.pathSourceUri = "";
    }
    if (state.pathHighlightUris.size > 0) {
      for (const pu of state.pathHighlightUris) {
        if (!nextMap.has(pu)) {
          clearPathHighlight(false);
          break;
        }
      }
    }

    const edgesChanged =
      nextEdges.length !== prevEdgeKeys.size ||
      nextEdges.some((e) => !prevEdgeKeys.has(edgePairKey(e.source.uri, e.target.uri)));

    const userFilter = Boolean(opts && opts.userFilter);
    if (isFirstLoad) {
      graphSim.alpha = state.layoutPinned ? 0 : 0.95;
    } else if (state.layoutPinned) {
      graphSim.alpha = 0;
    } else if (userFilter) {
      graphSim.alpha = Math.max(graphSim.alpha, 0.32);
    } else if (addedCount > 0) {
      graphSim.alpha = Math.max(graphSim.alpha, 0.08);
    } else if (edgesChanged) {
      // Routine SSE refresh with 0 new nodes: keep alpha untouched so bolts animate over a stationary map
    }

    if (isFirstLoad && nextNodes.length > 0) {
      fitGraphCamera(nextNodes.length, false);
    }
    renderMapSidebar(sidebarItems, km);
    syncStarInspectorCard();
    ensureAnimationLoop();
  }

  function fitGraphCamera(nodeCount, animate = true) {
    const count = nodeCount || graphSim.nodes.length || 20;
    if (typeof cosmos3D !== "undefined" && cosmos3D.ready) {
      cosmos3D.fitCamera(count, animate);
    }
  }

  /* ==================== 3D NEURAL DISCHARGE ENGINE ==================== */
  function resolveGraphUri(rawUri, allowFallback = false) {
    if (!rawUri) return "";
    if (graphSim.nodeByUri.has(rawUri)) return rawUri;
    const base = rawUri.split("#")[0];
    if (graphSim.nodeByUri.has(base)) return base;
    if (allowFallback && rawUri.startsWith("memory://")) {
      if (graphSim.nodeByUri.has("mcp://memory")) return "mcp://memory";
      const memNode = graphSim.nodes.find((n) => n.branch === "memory" || n.group === "mem_mcp");
      if (memNode) return memNode.uri;
    }
    return "";
  }

  function fireNodeDischarge(rawUri, opts = {}) {
    const uri = resolveGraphUri(rawUri);
    const node = graphSim.nodeByUri.get(uri);
    if (!node) return;
    if (graphSim.timelapse.active && !graphSim.timelapse.revealedSet.has(uri)) return;

    const hop = opts.hop || 0;
    const allowCascade = opts.cascade !== false;
    node.energy = Math.max(node.energy, hop === 0 ? 1.0 : 0.82);

    // Somatic shockwave ring(s)
    graphSim.ripples.push({
      node,
      r: node.r + 1,
      maxR: hop === 0 ? node.r + 48 : node.r + 26,
      alpha: hop === 0 ? 0.92 : 0.62,
      kind: node.group === "shields" ? "amber" : "blue"
    });
    if (hop === 0) {
      setTimeout(() => {
        if (graphSim.nodeByUri.has(uri)) {
          graphSim.ripples.push({
            node,
            r: node.r + 1,
            maxR: node.r + 34,
            alpha: 0.65,
            kind: node.group === "shields" ? "amber" : "violet"
          });
        }
      }, 110);
    }

    // Shoot action-potential bolts along connected synapses
    const neighbors = graphSim.adj.get(uri) || [];
    const maxBolts = hop === 0 ? 14 : 3;
    let fired = 0;
    for (let i = 0; i < neighbors.length && fired < maxBolts; i++) {
      const { other, edge } = neighbors[i];
      if (graphSim.timelapse.active && !graphSim.timelapse.revealedSet.has(other.uri)) continue;
      if (hop > 0 && edge.kind === "innate" && neighbors.length > 3) continue;

      edge.energy = Math.max(edge.energy, hop === 0 ? 1.0 : 0.68);
      const isAmber = edge.kind === "antibody" || other.group === "shields" || node.group === "shields";
      const c = typeof edge.closeness === "number" ? edge.closeness : 0.35;
      graphSim.bolts.push({
        from: node,
        to: other,
        edge,
        t: 0.0,
        speed: (hop === 0 ? 0.022 : 0.027) + c * 0.014 + Math.random() * 0.005,
        colorKind: isAmber ? "amber" : (edge.kind === "hebbian" || edge.kind === "explicit" ? "violet" : "blue"),
        hop,
        allowCascade
      });
      fired += 1;
    }

    ensureAnimationLoop();
  }

  function fireLiveFlowCircuit(flowObj) {
    if (!flowObj || !flowObj.source) return;
    const srcUri = resolveGraphUri(flowObj.source.uri, true);
    const srcNode = srcUri ? graphSim.nodeByUri.get(srcUri) : null;
    if (srcUri) {
      fireNodeDischarge(srcUri, { cascade: true });
    }
    // Also light up recalled & antibody shields after realistic synaptic travel delay
    const recalledList = (flowObj.recalled || []).map((r) => ({ uri: r.uri || r, isAmber: false, kind: r.kind || "hebbian" }));
    const shieldList = (flowObj.shields || []).map((s) => ({ uri: s.uri || s, isAmber: true, kind: "antibody" }));
    const targets = recalledList.concat(shieldList);
    targets.forEach((item, i) => {
      const resolved = resolveGraphUri(item.uri, true);
      const dstNode = resolved ? graphSim.nodeByUri.get(resolved) : null;
      if (srcNode && dstNode && srcNode !== dstNode) {
        const edge = (graphSim.adj.get(srcUri) || []).find((x) => x.other === dstNode)?.edge || null;
        if (edge) edge.energy = Math.max(edge.energy, 1.0);
        graphSim.bolts.push({
          from: srcNode,
          to: dstNode,
          edge,
          t: 0.0,
          speed: 0.028 + (i % 3) * 0.004,
          colorKind: item.isAmber ? "amber" : (item.kind === "hebbian" || item.kind === "explicit" ? "violet" : "blue"),
          hop: 1,
          allowCascade: false
        });
      }
      setTimeout(() => {
        if (resolved) fireNodeDischarge(resolved, { hop: 1, cascade: false });
      }, 260 + i * 90);
    });
    ensureAnimationLoop();
  }
