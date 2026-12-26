  /* ==================== MAP HUD & INSPECTOR INTERACTIONS ==================== */
  function syncSidebarActiveRow() {
    const body = $("mapSidebarBody");
    if (!body) return;
    body.querySelectorAll(".dir-item[data-dir-uri]").forEach((el) => {
      el.classList.toggle("active", el.dataset.dirUri === state.selectedMapUri);
    });
  }

  function syncStarInspectorCard() {
    syncSidebarActiveRow();
    const card = $("starCard");
    const node = state.selectedMapUri ? graphSim.nodeByUri.get(state.selectedMapUri) : null;
    if (!node) {
      card.classList.remove("open");
      return;
    }
    const tr = t();
    const iconName = node.group === "shields" ? "shield" : (node.group === "rules" ? "rule" : (node.group === "skills" ? "bolt" : "doc"));
    const actCnt = Number(node.activation_count || 0);
    const actBadge = actCnt > 0
      ? `<span class="star-act-pill" title="${esc(state.lang === "en" ? "Cumulative activations" : "累计激活次数")}">${uiIcon("bolt", 10.5)}${actCnt}×</span>`
      : "";
    $("starCardTitle").innerHTML = `${uiIcon(iconName, 14)}<span>${esc(node.short_name)}</span>${actBadge}`;
    $("starCardUri").textContent = `${node.uri} · ${tr.linksCount(node.degree, node.coactivations, actCnt)}`;
    const decayNote = node.status === "fading" && node.days_left != null ? ` (${tr.fadingLeft(node.days_left)})` : "";
    $("starCardSub").textContent = (node.subtitle || node.title || "") + decayNote;

    const linksEl = $("starCardLinks");
    const nbrs = (graphSim.adj.get(node.uri) || []).slice(0, 4);
    if (linksEl) {
      if (nbrs.length === 0) {
        linksEl.style.display = "none";
        linksEl.innerHTML = "";
      } else {
        const palette = isDarkTheme() ? GROUP_COLORS.dark : GROUP_COLORS.light;
        linksEl.style.display = "flex";
        linksEl.innerHTML = nbrs.map((nb) => {
          const e = nb.edge;
          const pct = Math.max(12, Math.round((e.closeness || 0.2) * 100));
          const barCol = e.kind === "antibody"
            ? (isDarkTheme() ? "#fbbf24" : "#d97706")
            : (e.kind === "explicit" || e.kind === "hebbian"
              ? (isDarkTheme() ? "#a78bfa" : "#7c3aed")
              : (isDarkTheme() ? "#60a5fa" : "#2563eb"));
          const dotCol = palette[nb.other.group] || palette.docs;
          const tag = e.kind === "explicit"
            ? (e.coactivations > 0 ? `${tr.edgeKindExplicit} ×${e.coactivations}` : tr.edgeKindExplicit)
            : (e.kind === "hebbian"
              ? `×${Math.max(1, e.coactivations)}`
              : (e.kind === "antibody" ? tr.edgeKindAntibody : `${tr.edgeKindInnate} ${e.weight.toFixed(1)}`));
          return `
            <button class="star-link-row" data-jump-uri="${esc(nb.other.uri)}" title="${esc(nb.other.uri)} (weight=${e.weight})">
              <span class="g-dot" style="background:${dotCol}"></span>
              <span class="star-link-name">${esc(nb.other.short_name)}</span>
              <span class="star-link-bar"><span class="star-link-bar-fill" style="width:${pct}%;background:${barCol};"></span></span>
              <span class="star-link-meta">${esc(tag)}</span>
            </button>
          `;
        }).join("");
        linksEl.querySelectorAll(".star-link-row").forEach((btn) => {
          btn.addEventListener("click", () => {
            const targetUri = btn.dataset.jumpUri;
            if (state.pathSourceUri && runPathfindingTo(targetUri)) return;
            const targetNode = graphSim.nodeByUri.get(targetUri);
            if (!targetNode) return;
            state.selectedMapUri = targetUri;
            centerCameraOnNode(targetNode);
            fireNodeDischarge(targetUri, { cascade: true });
            syncStarInspectorCard();
          });
        });
      }
    }

    const e1 = $("ego1Btn");
    const e2 = $("ego2Btn");
    if (e1) {
      e1.classList.toggle("active", state.egoHop === 1);
      e1.setAttribute("aria-pressed", state.egoHop === 1 ? "true" : "false");
    }
    if (e2) {
      e2.classList.toggle("active", state.egoHop === 2);
      e2.setAttribute("aria-pressed", state.egoHop === 2 ? "true" : "false");
    }
    const pBtn = $("starPathBtn");
    if (pBtn) {
      const armed = state.pathSourceUri === node.uri;
      setIconBtn(pBtn, "link", armed ? tr.pathBtnArmed : tr.pathBtnIdle, 12.5);
      pBtn.classList.toggle("armed", armed);
      pBtn.setAttribute("aria-pressed", armed ? "true" : "false");
    }
    const pBox = $("starPathBox");
    if (pBox) {
      if (state.pathChain && state.pathChain.length >= 2) {
        pBox.style.display = "flex";
        const hops = state.pathChain.length - 1;
        pBox.innerHTML = `
          <div class="star-path-head">
            <span>${esc(tr.pathChainLabel(hops))}</span>
            <button type="button" class="star-path-clear" id="starPathClearBtn">${esc(tr.pathBtnClear)}</button>
          </div>
          <div class="star-path-chain">
            ${state.pathChain.map((step, idx) => `
              ${idx > 0 ? '<span class="star-path-arrow" aria-hidden="true">→</span>' : ""}
              <button type="button" class="star-path-hop" data-hop-uri="${esc(step.uri)}" title="${esc(step.uri)}">${esc(step.short_name)}</button>
            `).join("")}
          </div>
        `;
        const clr = $("starPathClearBtn");
        if (clr) {
          clr.addEventListener("click", () => {
            clearPathHighlight(true);
            syncStarInspectorCard();
          });
        }
        pBox.querySelectorAll(".star-path-hop").forEach((hb) => {
          hb.addEventListener("click", () => {
            const hu = hb.dataset.hopUri;
            const hNode = graphSim.nodeByUri.get(hu);
            if (!hNode) return;
            state.selectedMapUri = hu;
            centerCameraOnNode(hNode);
            fireNodeDischarge(hu, { cascade: false });
            syncStarInspectorCard();
          });
        });
      } else {
        pBox.style.display = "none";
        pBox.innerHTML = "";
      }
    }
    card.classList.add("open");
  }

  function bindCosmosInteractions() {
    // HUD Controls
    $("dirToggleBtn").addEventListener("click", () => {
      state.sidebarUserPinned = !state.sidebarOpen;
      syncSidebarVisibility();
    });
    $("sidebarCloseBtn").addEventListener("click", () => {
      state.sidebarUserPinned = false;
      syncSidebarVisibility();
    });
    const sbBackdrop = $("sidebarBackdrop");
    if (sbBackdrop) {
      sbBackdrop.addEventListener("click", () => {
        state.sidebarUserPinned = false;
        syncSidebarVisibility();
      });
    }
    $("repoFocusBtn").addEventListener("click", () => {
      state.repoFocus = !state.repoFocus;
      updateCosmosButtonsText();
      rebuildGraphFromSnapshot(false, { userFilter: true });
    });
    $("timelapseBtn").addEventListener("click", startOrStopTimelapse);
    $("replayBtn").addEventListener("click", toggleReplayDock);
    $("replaySessionSelect").addEventListener("change", (ev) => {
      graphSim.replay.sessionFilter = ev.target.value || "";
      loadReplayWindow(graphSim.replay.windowMinutes, true);
    });
    $("replayCloseBtn").addEventListener("click", () => {
      graphSim.replay.open = false;
      graphSim.replay.playing = false;
      clearReplayRefreshTimer();
      renderReplayDock();
    });
    $("replayPlayBtn").addEventListener("click", () => {
      const rp = graphSim.replay;
      if (rp.events.length === 0) {
        loadReplayWindow(rp.windowMinutes, true);
        return;
      }
      if (rp.playing) {
        rp.playing = false;
      } else {
        if (rp.cursor < 0 || rp.cursor >= rp.events.length - 1) {
          rp.cursor = 0;
          fireReplayEvent(rp.events[0]);
        }
        rp.playing = rp.events.length > 1;
        if (rp.playing) {
          rp.nextFireAt = performance.now() + computeReplayDelayMs(rp.events[rp.cursor], rp.events[rp.cursor + 1], rp.speed);
          ensureAnimationLoop();
        }
      }
      renderReplayDock();
    });
    $("replayRestartBtn").addEventListener("click", () => {
      const rp = graphSim.replay;
      if (rp.events.length === 0) {
        loadReplayWindow(rp.windowMinutes, true);
        return;
      }
      rp.cursor = 0;
      fireReplayEvent(rp.events[0]);
      rp.playing = rp.events.length > 1;
      if (rp.playing) {
        rp.nextFireAt = performance.now() + computeReplayDelayMs(rp.events[0], rp.events[1], rp.speed);
        ensureAnimationLoop();
      }
      renderReplayDock();
    });
    $("replaySpeedBtn").addEventListener("click", () => {
      const speeds = [1, 2, 4];
      const rp = graphSim.replay;
      rp.speed = speeds[(speeds.indexOf(rp.speed) + 1) % speeds.length];
      renderReplayDock();
    });
    document.querySelectorAll(".replay-win-chip").forEach((chip) => {
      chip.addEventListener("click", () => loadReplayWindow(Number(chip.dataset.rmin), true));
    });
    $("replaySlider").addEventListener("pointerdown", () => {
      graphSim.replay.scrubbing = true;
    });
    const endReplayScrub = () => {
      const rp = graphSim.replay;
      if (!rp.scrubbing) return;
      rp.scrubbing = false;
      if (rp.pendingRefresh && rp.open && !document.hidden) {
        rp.pendingRefresh = false;
        scheduleReplayRefresh(250);
      }
    };
    $("replaySlider").addEventListener("pointerup", endReplayScrub);
    $("replaySlider").addEventListener("pointercancel", endReplayScrub);
    $("replaySlider").addEventListener("change", endReplayScrub);
    $("replaySlider").addEventListener("input", (ev) => {
      scrubReplayTo(Number(ev.target.value));
    });
    $("replaySlider").addEventListener("focus", () => {
      $("replayTrackWrap").classList.add("slider-focused");
    });
    $("replaySlider").addEventListener("blur", () => {
      $("replayTrackWrap").classList.remove("slider-focused");
    });
    $("pinLayoutBtn").addEventListener("click", () => {
      state.layoutPinned = !state.layoutPinned;
      localStorage.setItem("orgn_layout_pinned", state.layoutPinned ? "1" : "0");
      if (state.layoutPinned) {
        graphSim.alpha = 0;
      } else {
        graphSim.alpha = Math.max(graphSim.alpha, 0.25);
      }
      updateCosmosButtonsText();
      showToast(state.layoutPinned ? t().pinLayoutToastOn : t().pinLayoutToastOff);
      ensureAnimationLoop();
    });
    $("fitBtn").addEventListener("click", () => {
      fitGraphCamera(graphSim.nodes.length, true);
      if (!state.layoutPinned) {
        graphSim.alpha = Math.max(graphSim.alpha, 0.38);
      }
    });
    $("strataToggleBtn").addEventListener("click", () => {
      state.map3dLayout = state.map3dLayout === "strata" ? "galaxy" : "strata";
      localStorage.setItem("orgn_map_3d_layout", state.map3dLayout);
      graphSim.alpha = Math.max(graphSim.alpha, 0.78);
      if (cosmos3D.ready) cosmos3D.fitCamera(graphSim.nodes.length, true);
      updateCosmosButtonsText();
      ensureAnimationLoop();
    });
    $("autoRotateToggle").addEventListener("click", () => {
      state.autoRotate3d = !state.autoRotate3d;
      localStorage.setItem("orgn_map_3d_rotate", state.autoRotate3d ? "1" : "0");
      cosmos3D.setAutoRotate(state.autoRotate3d);
      updateCosmosButtonsText();
    });
    $("forcesBtn").addEventListener("click", () => {
      $("forcesPopover").classList.toggle("open");
    });

    $("sldCenter").addEventListener("input", (ev) => {
      graphSim.centerForce = Number(ev.target.value) / 1000;
      $("valCenterForce").textContent = graphSim.centerForce.toFixed(3);
      graphSim.alpha = Math.max(graphSim.alpha, 0.45);
    });
    $("sldRepel").addEventListener("input", (ev) => {
      graphSim.repelForce = Number(ev.target.value);
      $("valRepelForce").textContent = String(graphSim.repelForce);
      graphSim.alpha = Math.max(graphSim.alpha, 0.45);
    });
    $("sldDist").addEventListener("input", (ev) => {
      graphSim.linkDist = Number(ev.target.value);
      $("valLinkDist").textContent = String(graphSim.linkDist);
      graphSim.alpha = Math.max(graphSim.alpha, 0.45);
    });

    $("starCardClose").addEventListener("click", () => {
      state.selectedMapUri = "";
      state.egoHop = 0;
      syncStarInspectorCard();
    });
    $("ego1Btn").addEventListener("click", () => {
      if (!state.selectedMapUri) return;
      state.egoHop = state.egoHop === 1 ? 0 : 1;
      syncStarInspectorCard();
    });
    $("ego2Btn").addEventListener("click", () => {
      if (!state.selectedMapUri) return;
      state.egoHop = state.egoHop === 2 ? 0 : 2;
      syncStarInspectorCard();
    });
    $("starPathBtn").addEventListener("click", () => {
      if (!state.selectedMapUri) return;
      if (state.pathSourceUri === state.selectedMapUri) {
        state.pathSourceUri = "";
      } else {
        clearPathHighlight(false);
        state.pathSourceUri = state.selectedMapUri;
      }
      syncStarInspectorCard();
    });
    $("starReadBtn").addEventListener("click", () => openDrawer(state.selectedMapUri));
    $("starFlowBtn").addEventListener("click", () => jumpUriToLiveFlow(state.selectedMapUri));
    $("starFireBtn").addEventListener("click", () => {
      if (state.selectedMapUri) fireNodeDischarge(state.selectedMapUri, { cascade: true });
    });

    document.querySelectorAll(".group-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        state.branchGroup = chip.dataset.bgroup;
        state.sidebarUserPinned = null;
        document.querySelectorAll(".group-chip").forEach((c) => c.classList.toggle("active", c === chip));
        rebuildGraphFromSnapshot(false, { userFilter: true });
      });
    });

    document.querySelectorAll(".filter-chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.mapFilter = btn.dataset.filter;
        document.querySelectorAll(".filter-chip").forEach((b) => b.classList.toggle("active", b === btn));
        rebuildGraphFromSnapshot(false, { userFilter: true });
      });
    });

    $("mapSearch").addEventListener("input", (ev) => {
      state.mapQuery = ev.target.value || "";
      state.sidebarUserPinned = null;
      rebuildGraphFromSnapshot(false, { userFilter: true });
    });

    $("pruneBtn").addEventListener("click", () => {
      const btn = $("pruneBtn");
      armInlineConfirm(btn, {
        confirmLabel: t().confirmPrune,
        cancelLabel: t().cancelBtn,
        onConfirm: async () => {
          await runGuardedMutation(btn, async () => {
            const data = await apiRequest("/api/prune", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ prune_orphans: true, root: state.currentRoot || undefined })
            });
            if (data && data.stats) {
              showToast(t().prunedToast(data.stats.pruned_synapses, data.stats.pruned_orphans, data.stats.auto_promoted || 0));
              await loadSnapshot(false);
            }
          });
        }
      });
    });
  }
