  /* ==================== TAB 3: DISTILL ==================== */
  function jumpMapToBranch(branchGroup) {
    setActiveTab("map");
    state.branchGroup = branchGroup;
    state.sidebarUserPinned = null;
    document.querySelectorAll(".group-chip").forEach((c) => c.classList.toggle("active", c.dataset.bgroup === branchGroup));
    rebuildGraphFromSnapshot(false, { userFilter: true });
  }

  function renderLadderDrilldown() {
    const box = $("ladderDrilldown");
    if (!box || !state.snapshot) return;
    const tier = Number(state.distillLadderTier || 0);
    if (!tier) {
      box.innerHTML = "";
      return;
    }
    const tr = t();
    const en = state.lang === "en";
    const cols = (state.snapshot.knowledge_map && state.snapshot.knowledge_map.columns) || {};
    const dist = state.snapshot.distill || {};

    let title = "";
    let actionLabel = "";
    let onAction = null;
    let rows = [];

    if (tier === 5) {
      title = tr.l5Title;
      const roles = (dist.governance && dist.governance.roles) || ["builder", "verifier", "auditor", "architect"];
      rows = roles.map((r) => ({
        name: typeof r === "string" ? r : (r.name || r.id || "role"),
        meta: en ? "Role Gate" : "分权岗位",
        onClick: () => { $("sopCard")?.scrollIntoView({ behavior: "smooth", block: "center" }); }
      }));
    } else if (tier === 4) {
      title = tr.l4Title;
      actionLabel = en ? "Filter Rules in Map" : "星图看全部规则";
      onAction = () => jumpMapToBranch("rules");
      const fmtMeta = (c) => {
        const parts = [];
        if (Number(c.activation_count || 0) > 0) parts.push(`${c.activation_count}×`);
        parts.push(en ? `${c.degree || 0} links` : `${c.degree || 0} 突触`);
        return parts.join(" · ");
      };
      const items = (cols.rules || []).concat(cols.shields || [])
        .slice()
        .sort((a, b) => (Number(b.activation_count || 0) - Number(a.activation_count || 0)) || (Number(b.degree || 0) - Number(a.degree || 0)))
        .slice(0, 12);
      rows = items.map((c) => ({
        name: c.short_name || c.title || c.uri,
        meta: `${c.branch} · ${fmtMeta(c)}`,
        uri: c.uri,
        onClick: () => openDrawer(c.uri)
      }));
    } else if (tier === 3) {
      title = tr.l3Title;
      actionLabel = en ? "Filter Skills in Map" : "星图看全部技能";
      onAction = () => jumpMapToBranch("skills");
      const items = (cols.skills || [])
        .slice()
        .sort((a, b) => (Number(b.activation_count || 0) - Number(a.activation_count || 0)) || (Number(b.degree || 0) - Number(a.degree || 0)))
        .slice(0, 12);
      rows = items.map((c) => ({
        name: c.short_name || c.title || c.uri,
        meta: `${Number(c.activation_count || 0) > 0 ? `${c.activation_count}× · ` : ""}${en ? `${c.degree || 0} links` : `${c.degree || 0} 突触`}`,
        uri: c.uri,
        onClick: () => openDrawer(c.uri)
      }));
    } else if (tier === 2) {
      title = tr.l2Title;
      actionLabel = en ? "Filter Docs in Map" : "星图看全部文档";
      onAction = () => jumpMapToBranch("docs");
      const items = (cols.docs || [])
        .slice()
        .sort((a, b) => (Number(b.activation_count || 0) - Number(a.activation_count || 0)) || (Number(b.degree || 0) - Number(a.degree || 0)))
        .slice(0, 12);
      rows = items.map((c) => ({
        name: c.short_name || c.title || c.uri,
        meta: `${Number(c.activation_count || 0) > 0 ? `${c.activation_count}× · ` : ""}${en ? `${c.degree || 0} links` : `${c.degree || 0} 突触`}`,
        uri: c.uri,
        onClick: () => openDrawer(c.uri)
      }));
    } else if (tier === 1) {
      title = tr.l1Title;
      actionLabel = en ? "Open Live Flow" : "进入实时回路";
      onAction = () => setActiveTab("flow");
      const corr = (dist.amh_corrections || []).slice(0, 8);
      rows = corr.map((c) => ({
        name: String(c.text || c.summary || c.content || "").slice(0, 96),
        meta: c.project || c.kind || "amh",
        onClick: () => { $("amhCard")?.scrollIntoView({ behavior: "smooth", block: "center" }); }
      }));
    }

    box.innerHTML = `
      <div class="ladder-drilldown">
        <div class="ladder-dd-head">
          <span class="ladder-dd-title">${esc(title)}</span>
          <span style="display:inline-flex;gap:6px;align-items:center;">
            ${actionLabel ? `<button type="button" class="retro-mini-btn" id="ladderDdJumpBtn">${esc(actionLabel)}</button>` : ""}
            <button type="button" class="retro-mini-btn" id="ladderDdCloseBtn" aria-label="${esc(en ? "Close" : "收起")}">${uiIcon("x", 12)}</button>
          </span>
        </div>
        ${rows.length === 0
          ? `<div class="promo-meta">${esc(en ? "No items in this tier yet." : "当前层级暂无条目")}</div>`
          : `<div class="ladder-dd-list">${rows.map((r, idx) => `
              <button type="button" class="ladder-dd-item" data-ddidx="${idx}" title="${esc(r.uri || r.name)}">
                <span class="ladder-dd-name">${esc(r.name)}</span>
                <span class="ladder-dd-meta">${esc(r.meta || "")}</span>
              </button>
            `).join("")}</div>`
        }
      </div>
    `;
    const jmp = $("ladderDdJumpBtn");
    if (jmp && onAction) jmp.addEventListener("click", onAction);
    const cls = $("ladderDdCloseBtn");
    if (cls) {
      cls.addEventListener("click", () => {
        state.distillLadderTier = 0;
        renderDistill();
      });
    }
    box.querySelectorAll(".ladder-dd-item").forEach((btn) => {
      btn.addEventListener("click", () => {
        const r = rows[Number(btn.dataset.ddidx)];
        if (r && r.onClick) r.onClick();
      });
    });
  }

  function renderDistill() {
    const tr = t();
    if (!state.snapshot) return;
    const dist = state.snapshot.distill;
    const lad = dist.ladder;
    const prevAbScroll = $("antibodiesCard")?.querySelector(".inventory-scroll")?.scrollTop || 0;
    const prevAmhScroll = $("amhCard")?.querySelector(".inventory-scroll")?.scrollTop || 0;

    $("distillLadderTitle").textContent = tr.ladderTitle;
    const activeTier = Number(state.distillLadderTier || 0);
    $("ladderWrap").innerHTML = `
      <button type="button" class="ladder-step interactive w5 ${activeTier === 5 ? "active" : ""}" data-tier="5" aria-expanded="${activeTier === 5 ? "true" : "false"}">
        <div class="ladder-title">${esc(tr.l5Title)}</div>
        <div class="ladder-sub">${esc(tr.l5Sub(lad.roles_count))}</div>
      </button>
      <div class="ladder-arrow" aria-hidden="true">↑</div>
      <button type="button" class="ladder-step interactive w4 ${activeTier === 4 ? "active" : ""}" data-tier="4" aria-expanded="${activeTier === 4 ? "true" : "false"}">
        <div class="ladder-title">${esc(tr.l4Title)}</div>
        <div class="ladder-sub">${esc(tr.l4Sub(lad.rules_count, lad.shields_count))}</div>
      </button>
      <div class="ladder-arrow" aria-hidden="true">↑</div>
      <button type="button" class="ladder-step interactive w3 ${activeTier === 3 ? "active" : ""}" data-tier="3" aria-expanded="${activeTier === 3 ? "true" : "false"}">
        <div class="ladder-title">${esc(tr.l3Title)}</div>
        <div class="ladder-sub">${esc(tr.l3Sub(lad.skills_count, lad.guarded_retros_count))}</div>
      </button>
      <div class="ladder-arrow" aria-hidden="true">↑</div>
      <button type="button" class="ladder-step interactive w2 ${activeTier === 2 ? "active" : ""}" data-tier="2" aria-expanded="${activeTier === 2 ? "true" : "false"}">
        <div class="ladder-title">${esc(tr.l2Title)}</div>
        <div class="ladder-sub">${esc(tr.l2Sub(lad.docs_count))}</div>
      </button>
      <div class="ladder-arrow" aria-hidden="true">↑</div>
      <button type="button" class="ladder-step interactive w1 ${activeTier === 1 ? "active" : ""}" data-tier="1" aria-expanded="${activeTier === 1 ? "true" : "false"}">
        <div class="ladder-title">${esc(tr.l1Title)}</div>
      </button>
    `;
    $("ladderWrap").querySelectorAll(".ladder-step[data-tier]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextTier = Number(btn.dataset.tier);
        state.distillLadderTier = state.distillLadderTier === nextTier ? 0 : nextTier;
        renderDistill();
      });
    });
    renderLadderDrilldown();

    const promos = dist.promotions || [];
    const autoPromos = dist.auto_promoted || [];
    const policy = dist.auto_promote_policy || { min_coactivations: 5, min_sessions: 3 };
    let promoHtml = `
      <div class="promo-head-row">
        <div style="font-size:13px;font-weight:650;">${esc(tr.promoHeader)}</div>
        <span class="promo-rule-pill">${esc(tr.promoRuleHint(policy.min_coactivations || 5, policy.min_sessions || 3))}</span>
      </div>
    `;
    if (promos.length === 0) {
      promoHtml += `<div class="promo-meta">${esc(tr.promoEmpty)}</div>`;
    } else {
      promoHtml += promos.map((p, idx) => {
        const minCo = p.min_coactivations || policy.min_coactivations || 5;
        const minSess = p.min_sessions || policy.min_sessions || 3;
        const sess = Number(p.distinct_sessions || 0);
        const progressTxt = p.auto_eligible === false
          ? `${tr.coFired(p.coactivations)} · ${tr.promoHubOnly}`
          : tr.promoProgress(p.coactivations, minCo, sess, minSess);
        return `
          <div class="promo-row">
            <div style="min-width:0;flex:1;">
              <div class="promo-pair">${esc(p.source_short)} ↔ ${esc(p.target_short)}</div>
              <div class="promo-meta">${esc(progressTxt)} · w=${p.weight}</div>
            </div>
            <button class="promote-btn" data-pidx="${idx}">${esc(tr.promoteBtn)}</button>
          </div>
        `;
      }).join("");
    }
    if (autoPromos.length > 0) {
      promoHtml += `
        <div class="promo-sub-sep">
          <div style="font-size:12.5px;font-weight:640;margin-bottom:6px;color:var(--ink-sec);display:flex;align-items:center;gap:5px;">${uiIcon("sparkles", 13)}<span>${esc(stripLeadEmoji(tr.autoPromotedHeader(autoPromos.length)))}</span></div>
          ${autoPromos.slice(0, 6).map((ap, idx) => `
            <div class="promo-row">
              <div style="min-width:0;flex:1;">
                <div class="promo-pair">${esc(ap.source_short)} ↔ ${esc(ap.target_short)}</div>
                <div class="promo-meta">${esc(tr.coFired(ap.coactivations))} · ${esc(tr.sessionsCount(ap.distinct_sessions || 0))} · w=${ap.weight}</div>
              </div>
              <button class="retro-mini-btn danger undo-auto-btn" data-apidx="${idx}">${esc(tr.undoPromoteBtn)}</button>
            </div>
          `).join("")}
        </div>
      `;
    }
    $("promoBox").innerHTML = promoHtml;
    $("promoBox").querySelectorAll(".promote-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = promos[Number(btn.dataset.pidx)];
        if (!item) return;
        runGuardedMutation(btn, async () => {
          await apiRequest("/api/promote", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              root: state.currentRoot || undefined,
              source_uri: item.source_uri,
              target_uri: item.target_uri
            })
          });
          showToast(t().promotedToast);
          await loadSnapshot(false);
        });
      });
    });
    $("promoBox").querySelectorAll(".undo-auto-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = autoPromos[Number(btn.dataset.apidx)];
        if (!item) return;
        armInlineConfirm(btn, {
          confirmLabel: t().confirmUndo,
          cancelLabel: t().cancelBtn,
          onConfirm: async () => {
            await runGuardedMutation(btn, async () => {
              await apiRequest("/api/disconnect", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                  root: state.currentRoot || undefined,
                  source_uri: item.source_uri,
                  target_uri: item.target_uri,
                  kind: "explicit",
                  bidirectional: true,
                  reason: "Undid auto-promotion in Organon UI"
                })
              });
              showToast(t().undonePromoteToast);
              await loadSnapshot(false);
            });
          }
        });
      });
    });

    const gCnt = dist.retros.guarded_count;
    const uCnt = dist.retros.unguarded_count;
    const isHealthy = uCnt === 0;
    const gPct = isHealthy ? 100 : Math.round((gCnt / Math.max(1, gCnt + uCnt)) * 100);
    const uPct = isHealthy ? 0 : (100 - gPct);
    const unguardedList = dist.retros.unguarded || [];

    $("retroCard").innerHTML = `
      <div class="panel-h-row">
        <h3 class="panel-h">${esc(tr.retroTitle(uCnt))}</h3>
        <span class="${isHealthy ? "status-pill-ok" : "status-pill-warn"}">${esc(isHealthy ? tr.retroHealthyBadge : tr.retroWarnBadge(uCnt))}</span>
      </div>
      <div class="dual-bar">
        <div class="bar-guarded" style="width:${gPct}%"></div>
        <div class="bar-exposed" style="width:${uPct}%"></div>
      </div>
      <div class="bar-caption">
        ${isHealthy && gCnt === 0
          ? `<span style="color:var(--green);font-weight:600;">${esc(tr.retroNoneHealthy)}</span>`
          : `<span style="color:var(--green);font-weight:600;">${esc(tr.retroBar(gCnt, uCnt).split("/")[0])}</span> /
             <span style="color:${isHealthy ? "var(--ink-sec)" : "var(--amber)"};font-weight:600;">${esc(tr.retroBar(gCnt, uCnt).split("/")[1] || "")}</span>`
        }
      </div>
      ${unguardedList.length === 0
        ? (gCnt > 0 ? `<div class="promo-meta">${esc(tr.allGuarded)}</div>` : "")
        : unguardedList.slice(0, 6).map((item, idx) => `
            <div class="retro-alert-row">
              <button type="button" class="retro-row-trigger" data-ruri="${esc(item.uri)}">
                <span class="warn-dot" aria-hidden="true">!</span>
                <span style="overflow:hidden;text-overflow:ellipsis;"><strong>${esc(item.uri.replace(/^doc:\/\/(mount\/[^/]+\/|docs\/|Docs\/)?/, ""))}</strong> — ${esc(tr.missingGate)}</span>
              </button>
              <span class="retro-actions">
                <button type="button" class="retro-mini-btn retro-bind-btn" data-ridx="${idx}">${uiIcon("shield", 12)}<span>${esc(stripLeadEmoji(tr.bindAntibodyBtn))}</span></button>
                <button type="button" class="retro-mini-btn retro-copy-btn" data-ridx="${idx}">${uiIcon("copy", 12)}<span>${esc(stripLeadEmoji(tr.copyFixBtn))}</span></button>
              </span>
            </div>
          `).join("")
      }
    `;
    $("retroCard").querySelectorAll(".retro-row-trigger").forEach((trigger) => {
      trigger.addEventListener("click", () => {
        openDrawer(trigger.dataset.ruri);
      });
    });
    $("retroCard").querySelectorAll(".retro-bind-btn").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const item = unguardedList[Number(btn.dataset.ridx)];
        if (!item) return;
        const primaryRule = (state.snapshot?.knowledge_map?.columns?.rules?.[0]?.uri) || (state.snapshot?.knowledge_map?.columns?.docs?.[0]?.uri) || "rule://AGENTS.md";
        const primaryGate = (dist.governance.reflex_gates || [])[0] || "";
        runGuardedMutation(btn, async () => {
          await apiRequest("/api/antibody", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              root: state.currentRoot || undefined,
              source_uri: primaryRule,
              target_uri: item.uri,
              hazard: item.title || item.uri,
              guard: primaryGate
            })
          });
          showToast(t().antibodyToast);
          await loadSnapshot(false);
        });
      });
    });
    $("retroCard").querySelectorAll(".retro-copy-btn").forEach((btn) => {
      btn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        const item = unguardedList[Number(btn.dataset.ridx)];
        if (!item) return;
        const promptTxt = t().retroFixPrompt(item.uri);
        try {
          if (!navigator.clipboard || typeof navigator.clipboard.writeText !== "function") {
            throw new Error("Clipboard API unavailable");
          }
          await navigator.clipboard.writeText(promptTxt);
          showToast(t().copiedFixToast);
        } catch (_) {
          showToast(t().clipboardErr, "error");
        }
      });
    });

    const gates = dist.governance.reflex_gates || [];
    const primaryGate = gates[0] ? gates[0].split(" ").slice(0, 2).join(" ") : "test / lint";
    $("sopCard").innerHTML = `
      <h3 class="panel-h">${esc(tr.sopTitle)}</h3>
      <div class="sop-chain">
        <div class="sop-pill"><strong>builder</strong><span>${esc(tr.sopBuilderSub)}</span></div>
        <span class="sop-arrow">→</span>
        <div class="sop-pill"><strong>${esc(tr.sopGateTitle)}</strong><span>${esc(primaryGate)}</span></div>
        <span class="sop-arrow">→</span>
        <div class="sop-pill"><strong>verifier</strong><span>${esc(tr.sopVerifierSub)}</span></div>
        <span class="sop-arrow">→</span>
        <div class="sop-pill"><strong>auditor</strong><span>${esc(tr.sopAuditorSub)}</span></div>
      </div>
      <div class="sleep-note">${esc(tr.sleepCaption)}</div>
    `;

    // Active Immune Antibodies Inventory (all persisted source -> target pairs)
    const antibodies = dist.antibodies || [];
    $("antibodiesCard").innerHTML = `
      <div class="panel-h-row">
        <h3 class="panel-h" style="display:flex;align-items:center;gap:6px;"><span style="color:var(--amber);display:inline-flex;">${uiIcon("shield", 15)}</span><span>${esc(stripLeadEmoji(tr.antibodiesTitle(antibodies.length)))}</span></h3>
        <button class="retro-mini-btn" id="distillViewShieldsBtn">${esc(tr.antibodiesViewMap)}</button>
      </div>
      ${antibodies.length === 0
        ? `<div class="promo-meta">${esc(tr.antibodiesEmpty)}</div>`
        : `<div class="inventory-scroll">${antibodies.map((ab, idx) => `
            <div class="ab-row">
              <div class="ab-row-top">
                <div class="ab-pair" title="${esc(ab.source_uri)} → ${esc(ab.target_uri)}">${esc(ab.source_short)}<span class="ab-arrow">→</span>${esc(ab.target_short)}</div>
                <span class="retro-actions">
                  <button class="retro-mini-btn ab-inspect-btn" data-abidx="${idx}">${esc(tr.inspectBtn)}</button>
                  <button class="retro-mini-btn danger ab-unbind-btn" data-abidx="${idx}">${esc(tr.unbindBtn)}</button>
                </span>
              </div>
              <div class="ab-hazard">${esc(ab.hazard)}</div>
              ${(ab.guards || []).length > 0 ? `<div class="amh-meta" style="display:flex;align-items:center;gap:4px;">${uiIcon("bolt", 11)}<span>${esc(ab.guards.join(" · "))}</span></div>` : ""}
            </div>
          `).join("")}</div>`
      }
    `;
    const abScrollEl = $("antibodiesCard")?.querySelector(".inventory-scroll");
    if (abScrollEl && prevAbScroll > 0) abScrollEl.scrollTop = prevAbScroll;
    const viewShieldsBtn = $("distillViewShieldsBtn");
    if (viewShieldsBtn) {
      viewShieldsBtn.addEventListener("click", () => {
        setActiveTab("map");
        state.branchGroup = "shields";
        state.sidebarUserPinned = null;
        document.querySelectorAll(".group-chip").forEach((c) => c.classList.toggle("active", c.dataset.bgroup === "shields"));
        rebuildGraphFromSnapshot(false, { userFilter: true });
      });
    }
    $("antibodiesCard").querySelectorAll(".ab-inspect-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const ab = antibodies[Number(btn.dataset.abidx)];
        if (ab) openDrawer(ab.target_uri);
      });
    });
    $("antibodiesCard").querySelectorAll(".ab-unbind-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const ab = antibodies[Number(btn.dataset.abidx)];
        if (!ab) return;
        armInlineConfirm(btn, {
          confirmLabel: t().confirmUnbind,
          cancelLabel: t().cancelBtn,
          onConfirm: async () => {
            await runGuardedMutation(btn, async () => {
              await apiRequest("/api/disconnect", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                  root: state.currentRoot || undefined,
                  source_uri: ab.source_uri,
                  target_uri: ab.target_uri,
                  kind: "antibody"
                })
              });
              showToast(t().unboundToast);
              await loadSnapshot(false);
            });
          }
        });
      });
    });

    // AMH Cross-AI Corrections Stream
    const amhBridge = dist.amh_bridge || {};
    const amhCorr = dist.amh_corrections || [];
    const amhOk = Boolean(amhBridge.available || amhBridge.http_ok || amhCorr.length > 0);
    $("amhCard").innerHTML = `
      <div class="panel-h-row">
        <h3 class="panel-h" style="display:flex;align-items:center;gap:6px;">${uiIcon("refresh", 14)}<span>${esc(stripLeadEmoji(tr.amhTitle(amhCorr.length)))}</span></h3>
        <span class="${amhOk ? "status-pill-ok" : "flow-pane-count"}">${esc(amhOk ? tr.amhOnline : tr.amhOffline)}</span>
      </div>
      ${amhCorr.length === 0
        ? `<div class="promo-meta">${esc(tr.amhEmpty)}</div>`
        : `<div class="inventory-scroll">${amhCorr.slice(0, 8).map((c, idx) => `
            <div class="amh-row">
              <div style="min-width:0;flex:1;">
                <div class="amh-text">${esc(c.text || c.summary || c.content || "")}</div>
                <div class="amh-meta">${esc([c.project, c.kind, c.source].filter(Boolean).join(" · "))}</div>
              </div>
              <button class="retro-mini-btn amh-bind-btn" data-amhidx="${idx}">${uiIcon("shield", 12)}<span>${esc(stripLeadEmoji(tr.bindAntibodyBtn))}</span></button>
            </div>
          `).join("")}</div>`
      }
    `;
    const amhScrollEl = $("amhCard")?.querySelector(".inventory-scroll");
    if (amhScrollEl && prevAmhScroll > 0) amhScrollEl.scrollTop = prevAmhScroll;
    $("amhCard").querySelectorAll(".amh-bind-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = amhCorr[Number(btn.dataset.amhidx)];
        if (!item) return;
        const primaryRule = (state.snapshot?.knowledge_map?.columns?.rules?.[0]?.uri) || "rule://global/GEMINI.md";
        const rawIdx = btn.dataset.amhidx || "0";
        const targetUri = item.uri || `memory://amh/${item.id || rawIdx}`;
        const hazardTxt = String(item.text || item.summary || item.content || "AMH distilled correction").slice(0, 140);
        runGuardedMutation(btn, async () => {
          await apiRequest("/api/antibody", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              root: state.currentRoot || undefined,
              source_uri: primaryRule,
              target_uri: targetUri,
              hazard: hazardTxt
            })
          });
          showToast(t().antibodyToast);
          await loadSnapshot(false);
        });
      });
    });
  }

  function redrawActiveConnectors() {
    if (state.activeTab === "flow") drawFlowConnectors();
  }

  function renderAll(isFirstLoad = false) {
    renderHeader();
    renderFlow();
    rebuildGraphFromSnapshot(isFirstLoad);
    renderDistill();
    renderReplayDock();
  }

  async function loadWorkspaces() {
    try {
      const qRoot = state.currentRoot ? `?root=${encodeURIComponent(state.currentRoot)}` : "";
      const res = await fetch(`/api/workspaces${qRoot}`);
      const data = await res.json();
      const ws = Array.isArray(data.workspaces) ? data.workspaces.slice() : [];
      const cur = state.currentRoot || data.current_root || "";
      if (cur && !ws.some((w) => w.root === cur)) {
        const parts = cur.replace(/\/+$/, "").split("/");
        ws.unshift({ root: cur, name: parts[parts.length - 1] || cur });
      }
      const sel = $("wsSelect");
      if (sel && ws.length > 0) {
        sel.innerHTML = ws.map((w) => `<option value="${esc(w.root)}"${w.root === cur ? " selected" : ""}>${esc(w.name)}</option>`).join("");
      }
    } catch (_) {}
  }

  let _loadedOnce = false;
  let _snapshotInFlight = false;
  let _snapshotPending = false;
  let _snapshotPendingPreferLive = false;
  let _snapshotPendingForceFresh = false;
  let _sseDebounceTimer = null;
  let _uiBuildId = "";
  let _sseConnectedOnce = false;
  let _lastSseActivityAt = Date.now();
  let _lastSnapshotAt = 0;

  function checkUiBuildId(incomingId) {
    const id = typeof incomingId === "string" ? incomingId.trim() : "";
    if (!id) return false;
    if (!_uiBuildId) {
      _uiBuildId = id;
      return false;
    }
    if (_uiBuildId !== id) {
      window.location.reload();
      return true;
    }
    return false;
  }

  function scheduleSnapshotRefresh(preferLatestLive = true, delayMs = 350, forceFresh = false) {
    _snapshotPendingPreferLive = _snapshotPendingPreferLive || preferLatestLive;
    _snapshotPendingForceFresh = _snapshotPendingForceFresh || forceFresh;
    if (document.hidden) {
      _snapshotPending = true;
      return;
    }
    if (_snapshotInFlight) {
      _snapshotPending = true;
      return;
    }
    clearTimeout(_sseDebounceTimer);
    _sseDebounceTimer = setTimeout(() => {
      _sseDebounceTimer = null;
      const pref = _snapshotPendingPreferLive;
      const fresh = _snapshotPendingForceFresh;
      _snapshotPendingPreferLive = false;
      _snapshotPendingForceFresh = false;
      loadSnapshot(pref, fresh);
    }, delayMs);
  }

  async function loadSnapshot(preferLatestLive = false, forceFresh = false) {
    if (_snapshotInFlight) {
      _snapshotPending = true;
      _snapshotPendingPreferLive = _snapshotPendingPreferLive || preferLatestLive;
      _snapshotPendingForceFresh = _snapshotPendingForceFresh || forceFresh;
      return;
    }
    _snapshotInFlight = true;
    if (!_loadedOnce) {
      $("savingsText").textContent = t().loadingSnapshot;
    }
    const reqRoot = state.currentRoot;
    try {
      const qs = [];
      if (reqRoot) qs.push(`root=${encodeURIComponent(reqRoot)}`);
      if (forceFresh) qs.push("fresh=1");
      const qStr = qs.length > 0 ? `?${qs.join("&")}` : "";
      const snap = await apiRequest(`/api/snapshot${qStr}`);
      if (reqRoot !== state.currentRoot) {
        _snapshotPending = true;
        return;
      }
      if (snap && snap.meta && checkUiBuildId(snap.meta.ui_build_id)) {
        return;
      }
      _lastSnapshotAt = Date.now();
      hideStatusBanner();
      const isFirst = !_loadedOnce;
      _loadedOnce = true;
      state.snapshot = snap;
      if (!state.currentRoot && snap.meta && snap.meta.root) {
        state.currentRoot = snap.meta.root;
      }

      const latestActive = snap.live_flow && snap.live_flow.active;
      if (preferLatestLive && latestActive) {
        state.activeFlow = latestActive;
      } else if (!state.activeFlow && latestActive) {
        state.activeFlow = latestActive;
      }
      renderAll(isFirst);

      // Quiet idle baseline on initial open; only discharge automatically on real incoming live Agent activations
      if (isFirst) {
        state.lastLiveTs = (latestActive && latestActive.mode === "live") ? latestActive.ts : 0;
      } else {
        const prevTs = state.lastLiveTs;
        const newLiveEvents = ((snap.live_flow && snap.live_flow.recent) || [])
          .filter((ev) => ev && ev.mode === "live" && ev.ts > prevTs)
          .reverse();
        if (newLiveEvents.length > 0) {
          state.lastLiveTs = newLiveEvents[newLiveEvents.length - 1].ts;
          newLiveEvents.forEach((ev, idx) => {
            setTimeout(() => fireLiveFlowCircuit(ev), 30 + idx * 180);
          });
        }
      }
    } catch (err) {
      const msg = err && err.message ? err.message : String(err);
      if (!_loadedOnce) $("savingsText").textContent = "--";
      showStatusBanner(t().snapshotErr(msg), {
        isError: true,
        onRetry: () => loadSnapshot(true)
      });
    } finally {
      _snapshotInFlight = false;
      if (_snapshotPending && !document.hidden) {
        _snapshotPending = false;
        const pref = _snapshotPendingPreferLive;
        const fresh = _snapshotPendingForceFresh;
        _snapshotPendingPreferLive = false;
        _snapshotPendingForceFresh = false;
        scheduleSnapshotRefresh(pref, 200, fresh);
      }
    }
  }

  let _sseSource = null;
  function connectSSE() {
    if (_sseSource) {
      try { _sseSource.close(); } catch (_) {}
      _sseSource = null;
    }
    const es = new EventSource("/api/events");
    _sseSource = es;
    es.onopen = () => {
      _lastSseActivityAt = Date.now();
      setSseStatus(true, true);
    };
    es.onerror = () => setSseStatus(false, true);
    es.addEventListener("hello", (ev) => {
      _lastSseActivityAt = Date.now();
      setSseStatus(true, false);
      let data = null;
      try { data = JSON.parse(ev.data || "{}"); } catch (_) {}
      if (data && checkUiBuildId(data.build_id)) return;
      if (_sseConnectedOnce) {
        loadWorkspaces();
        scheduleSnapshotRefresh(true, 80, true);
        if (graphSim.replay.open) scheduleReplayRefresh(120);
      }
      _sseConnectedOnce = true;
    });
    es.addEventListener("ping", (ev) => {
      _lastSseActivityAt = Date.now();
      setSseStatus(true, false);
      let data = null;
      try { data = JSON.parse(ev.data || "{}"); } catch (_) {}
      if (data) checkUiBuildId(data.build_id);
    });
    es.addEventListener("update", (ev) => {
      _lastSseActivityAt = Date.now();
      let data = null;
      try { data = JSON.parse(ev.data || "{}"); } catch (_) {}
      const isFs = Boolean(data && data.kind === "fs_change");
      if (isFs) loadWorkspaces();
      scheduleSnapshotRefresh(true, isFs ? 150 : 300, isFs);
      if (!isFs && graphSim.replay.open) scheduleReplayRefresh(350);
    });
  }
  $("sseReconnectBtn").addEventListener("click", () => {
    connectSSE();
    loadSnapshot(true, true);
    if (graphSim.replay.open) scheduleReplayRefresh(80);
  });

  function onTabWake() {
    if (document.hidden) return;
    if (Date.now() - _lastSseActivityAt > 25000) {
      connectSSE();
    }
    if (_snapshotPending || Date.now() - _lastSnapshotAt > 4000) {
      const pref = _snapshotPendingPreferLive;
      const fresh = _snapshotPendingForceFresh;
      _snapshotPending = false;
      _snapshotPendingPreferLive = false;
      _snapshotPendingForceFresh = false;
      scheduleSnapshotRefresh(pref, 100, fresh);
    }
    if (graphSim.replay.open && (graphSim.replay.pendingRefresh || Date.now() - graphSim.replay.lastFetchedAt > 15000)) {
      graphSim.replay.pendingRefresh = false;
      scheduleReplayRefresh(120);
    }
  }
  document.addEventListener("visibilitychange", onTabWake);
  window.addEventListener("focus", onTabWake);

  setInterval(() => {
    if (document.hidden) return;
    if (Date.now() - _lastSseActivityAt > 36000) {
      setSseStatus(false, true);
      connectSSE();
      scheduleSnapshotRefresh(false, 150);
    }
    if (graphSim.replay.open && !graphSim.replay.loading && !graphSim.replay.inFlight && !graphSim.replay.scrubbing) {
      const maxAgeMs = graphSim.replay.windowMinutes > 0 ? 30000 : 60000;
      if (Date.now() - graphSim.replay.lastFetchedAt >= maxAgeMs) {
        scheduleReplayRefresh(100);
      }
    }
  }, 12000);

  window.addEventListener("resize", () => {
    resizeCosmosCanvas();
    requestAnimationFrame(redrawActiveConnectors);
  });

  $("wsSelect").addEventListener("change", (ev) => {
    state.currentRoot = ev.target.value || "";
    try {
      const nextUrl = new URL(window.location.href);
      if (state.currentRoot) {
        nextUrl.searchParams.set("root", state.currentRoot);
      } else {
        nextUrl.searchParams.delete("root");
      }
      window.history.replaceState(null, "", nextUrl.toString());
    } catch (_) {}
    state.activeFlow = null;
    state.selectedMapUri = "";
    state.egoHop = 0;
    clearPathHighlight(true);
    state.slicePreviewCache = {};
    _loadedOnce = false;
    loadSnapshot(true);
    if (graphSim.replay.open) loadReplayWindow(graphSim.replay.windowMinutes, false);
  });

  syncHtmlLang();
  applyTheme();
  renderHeader();
  resizeCosmosCanvas();
  initCosmos3D();
  bindCosmosInteractions();
  bindGlobalKeyboardAndCmdk();
  loadWorkspaces();
  loadSnapshot(true);
  connectSSE();