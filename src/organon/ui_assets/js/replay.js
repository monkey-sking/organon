  /* ==================== REAL TELEMETRY REPLAY ENGINE ==================== */
  function fmtReplayClock(ts) {
    if (!ts) return "--:--:--";
    const d = new Date(ts * 1000);
    const now = new Date();
    const pad = (v) => String(v).padStart(2, "0");
    const clock = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
    const sameDay = d.getFullYear() === now.getFullYear()
      && d.getMonth() === now.getMonth()
      && d.getDate() === now.getDate();
    return sameDay ? clock : `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${clock}`;
  }

  function replayEventKey(ev) {
    if (!ev) return "";
    return `${ev.id || 0}|${ev.ts || 0}|${ev.uri || ""}|${ev.session_id || ""}`;
  }

  function clearReplayRefreshTimer() {
    const rp = graphSim.replay;
    if (rp.refreshTimer) {
      clearTimeout(rp.refreshTimer);
      rp.refreshTimer = null;
    }
    rp.pendingRefresh = false;
  }

  function scheduleReplayRefresh(delayMs = 400) {
    const rp = graphSim.replay;
    if (!rp.open) return;
    if (document.hidden || rp.loading || rp.inFlight || rp.scrubbing) {
      rp.pendingRefresh = true;
      return;
    }
    clearTimeout(rp.refreshTimer);
    rp.refreshTimer = setTimeout(() => {
      rp.refreshTimer = null;
      if (!rp.open || document.hidden) {
        if (rp.open) rp.pendingRefresh = true;
        return;
      }
      loadReplayWindow(rp.windowMinutes, false, { silent: true });
    }, delayMs);
  }

  function computeReplayDelayMs(prevEv, nextEv, speed) {
    if (!prevEv || !nextEv) return Math.round(900 / speed);
    const realDeltaMs = Math.max(0, (nextEv.ts - prevEv.ts) * 1000);
    // Compress real wall-clock intervals into readable visual rhythm (360ms..2200ms at 1x)
    let baseMs;
    if (realDeltaMs < 2000) {
      baseMs = 420;
    } else if (realDeltaMs < 60000) {
      baseMs = 420 + ((realDeltaMs - 2000) / 58000) * 880;
    } else {
      baseMs = 1300 + Math.min(900, Math.log10(1 + realDeltaMs / 60000) * 600);
    }
    return Math.max(180, Math.round(baseMs / Math.max(0.5, speed)));
  }

  function fireReplayEvent(ev) {
    if (!ev) return;
    graphSim.replay.activeUri = resolveGraphUri(ev.uri, true);
    fireLiveFlowCircuit({
      source: { uri: ev.uri },
      recalled: ev.recalled || [],
      shields: ev.shields || []
    });
  }

  function renderReplayDock() {
    const tr = t();
    const rp = graphSim.replay;
    const dock = $("replayDock");
    if (!dock) return;
    dock.classList.toggle("open", rp.open);
    const mapDock = $("mapDock");
    if (mapDock) mapDock.classList.toggle("hidden-for-replay", rp.open);
    if (!rp.open) rp.activeUri = "";

    $("replayWinAll").textContent = tr.replayWinAll;
    $("replaySpeedBtn").textContent = `${rp.speed}x`;
    $("replayPlayBtn").innerHTML = uiIcon(rp.playing ? "pause" : "play", 13);
    $("replayPlayBtn").setAttribute("aria-label", rp.playing ? tr.ariaReplayPause : tr.ariaReplayPlay);

    const sessSel = $("replaySessionSelect");
    if (sessSel) {
      const opts = [`<option value="">${esc(tr.replayAllSess)}</option>`].concat(
        (rp.sessions || []).map((s) => `<option value="${esc(s)}"${s === rp.sessionFilter ? " selected" : ""}>${esc(s)}</option>`)
      );
      sessSel.innerHTML = opts.join("");
    }

    document.querySelectorAll(".replay-win-chip").forEach((chip) => {
      chip.classList.toggle("active", Number(chip.dataset.rmin) === rp.windowMinutes);
    });

    const total = rp.events.length;
    const slider = $("replaySlider");
    const trackWrap = $("replayTrackWrap");
    const subRight = $("replaySubRight");
    const metaRow = $("replayMetaRow");

    if (rp.loading) {
      trackWrap.style.opacity = "0.35";
      subRight.style.display = "none";
      metaRow.innerHTML = `<span style="color:var(--ink-ter)">${esc(tr.replayLoading)}</span>`;
      updateCosmosButtonsText();
      return;
    }

    if (rp.error) {
      trackWrap.style.opacity = "0.28";
      $("replayTrackFill").style.width = "0%";
      $("replayThumb").style.left = "0%";
      $("replayTicks").innerHTML = "";
      subRight.style.display = "none";
      metaRow.innerHTML = `
        <span style="color:var(--red);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(tr.replayErr(rp.error))}</span>
        <button type="button" class="replay-pill-link" id="replayRetryBtn">${esc(tr.retryBtn)}</button>
      `;
      const retryBtn = $("replayRetryBtn");
      if (retryBtn) retryBtn.addEventListener("click", () => loadReplayWindow(rp.windowMinutes, true));
      updateCosmosButtonsText();
      return;
    }

    if (total === 0) {
      trackWrap.style.opacity = "0.28";
      $("replayTrackFill").style.width = "0%";
      $("replayThumb").style.left = "0%";
      $("replayTicks").innerHTML = "";
      subRight.style.display = "none";
      const switchBtn = (rp.windowMinutes > 0 && rp.totalRecorded > 0)
        ? `<button class="replay-pill-link" id="replaySwitchAllBtn">${esc(tr.replaySwitchAll(rp.totalRecorded))}</button>`
        : "";
      metaRow.innerHTML = `<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(tr.replayEmpty(rp.windowMinutes))}</span>${switchBtn}`;
      const btn = $("replaySwitchAllBtn");
      if (btn) btn.addEventListener("click", () => loadReplayWindow(0, true));
      updateCosmosButtonsText();
      return;
    }

    trackWrap.style.opacity = "1";
    subRight.style.display = "inline-flex";
    const curIdx = Math.max(0, Math.min(total - 1, rp.cursor < 0 ? 0 : rp.cursor));
    slider.min = "0";
    slider.max = String(Math.max(0, total - 1));
    slider.value = String(curIdx);
    const pct = total > 1 ? (curIdx / (total - 1)) * 100 : 100;
    $("replayTrackFill").style.width = `${pct.toFixed(1)}%`;
    $("replayThumb").style.left = `${pct.toFixed(1)}%`;
    const displayStep = rp.cursor >= 0 ? Math.min(total, rp.cursor + 1) : 0;
    $("replayCounter").textContent = `${displayStep}/${total}`;

    // Render real spike density ticks along the track
    const t0 = rp.events[0].ts;
    const tSpan = Math.max(1, rp.events[total - 1].ts - t0);
    const tickStride = Math.max(1, Math.ceil(total / 48));
    let ticksHtml = "";
    for (let i = 0; i < total; i += tickStride) {
      const e = rp.events[i];
      const leftPct = total > 1 ? ((e.ts - t0) / tSpan) * 100 : 50;
      const cls = "replay-tick" + (i <= curIdx ? " passed" : "") + ((e.shields || []).length > 0 ? " shield" : "");
      ticksHtml += `<span class="${cls}" style="left:${leftPct.toFixed(1)}%"></span>`;
    }
    $("replayTicks").innerHTML = ticksHtml;

    const ev = rp.events[curIdx];
    const recCnt = (ev.recalled || []).length;
    const shCnt = (ev.shields || []).length;
    const synNote = (recCnt > 0 || shCnt > 0) ? ` · ${tr.replayRecalled(recCnt, shCnt)}` : "";
    const doneTag = (!rp.playing && rp.cursor >= total - 1) ? ` · ${tr.replayDone}` : "";
    metaRow.innerHTML = `
      <button type="button" class="replay-ev-readout" id="replayEvReadout" title="${esc(ev.uri)}">
        <span class="replay-live-dot" aria-hidden="true"></span>
        <span class="replay-ev-time">${esc(fmtReplayClock(ev.ts))}</span>
        <span class="replay-ev-name">${esc(ev.short_name || ev.uri)}</span>
        <span class="replay-ev-badge">${esc(ev.session_id)}${esc(synNote)}${esc(doneTag)}</span>
      </button>
    `;
    const readout = $("replayEvReadout");
    if (readout) {
      readout.addEventListener("click", () => {
        const resolved = resolveGraphUri(ev.uri, true);
        if (resolved) {
          state.selectedMapUri = resolved;
          syncStarInspectorCard();
        }
        fireReplayEvent(ev);
      });
    }
    updateCosmosButtonsText();
  }

  async function loadReplayWindow(minutes, autoPlay = true, options = {}) {
    const rp = graphSim.replay;
    const silent = Boolean(options && options.silent);
    const reqMinutes = Number(minutes);
    const reqRoot = state.currentRoot;
    const reqSess = rp.sessionFilter;
    const seq = ++rp.reqSeq;

    clearTimeout(rp.refreshTimer);
    rp.refreshTimer = null;

    if (!silent) {
      rp.windowMinutes = reqMinutes;
      rp.loading = true;
      rp.error = "";
      rp.playing = false;
      rp.events = [];
      rp.cursor = -1;
      rp.pendingRefresh = false;
      renderReplayDock();
    }
    rp.inFlight = true;

    try {
      const qRoot = reqRoot ? `&root=${encodeURIComponent(reqRoot)}` : "";
      const qSess = reqSess ? `&session=${encodeURIComponent(reqSess)}` : "";
      const data = await apiRequest(`/api/replay?minutes=${encodeURIComponent(reqMinutes)}&limit=300${qRoot}${qSess}`);
      if (seq !== rp.reqSeq) return;
      if (silent && (!rp.open || reqMinutes !== rp.windowMinutes || reqRoot !== state.currentRoot || reqSess !== rp.sessionFilter)) {
        return;
      }

      const nextEvents = Array.isArray(data.events) ? data.events : [];
      const nextSessions = Array.isArray(data.sessions) ? data.sessions : [];
      const nextTotalRecorded = Number(data.total_recorded || nextEvents.length);
      rp.lastFetchedAt = Date.now();

      if (silent) {
        const prevEvents = rp.events;
        const prevCur = rp.cursor;
        const prevEv = (prevCur >= 0 && prevCur < prevEvents.length) ? prevEvents[prevCur] : null;
        const prevKey = replayEventKey(prevEv);
        const wasPlaying = rp.playing;
        const wasAtTail = prevEvents.length === 0 || prevCur >= prevEvents.length - 1;
        const sameTimeline = prevEvents.length === nextEvents.length
          && (prevEvents.length === 0 || (
            replayEventKey(prevEvents[0]) === replayEventKey(nextEvents[0])
            && replayEventKey(prevEvents[prevEvents.length - 1]) === replayEventKey(nextEvents[nextEvents.length - 1])
          ));
        const sameMeta = rp.totalRecorded === nextTotalRecorded
          && rp.sessions.length === nextSessions.length
          && rp.sessions.every((s, idx) => s === nextSessions[idx]);

        rp.sessions = nextSessions;
        rp.totalRecorded = nextTotalRecorded;
        rp.error = "";

        if (sameTimeline) {
          if (!sameMeta) renderReplayDock();
          return;
        }

        rp.events = nextEvents;
        if (nextEvents.length === 0) {
          rp.cursor = -1;
          rp.playing = false;
          rp.activeUri = "";
          renderReplayDock();
          return;
        }

        const preservedIdx = prevKey ? nextEvents.findIndex((ev) => replayEventKey(ev) === prevKey) : -1;
        if (preservedIdx >= 0) {
          if (wasAtTail && preservedIdx < nextEvents.length - 1) {
            if (wasPlaying) {
              rp.cursor = preservedIdx;
              rp.nextFireAt = performance.now() + computeReplayDelayMs(nextEvents[preservedIdx], nextEvents[preservedIdx + 1], rp.speed);
              ensureAnimationLoop();
            } else {
              rp.cursor = nextEvents.length - 1;
              rp.activeUri = resolveGraphUri(nextEvents[rp.cursor].uri, true);
            }
          } else {
            rp.cursor = preservedIdx;
          }
        } else if (wasPlaying) {
          rp.cursor = 0;
          rp.playing = nextEvents.length > 1;
          fireReplayEvent(nextEvents[0]);
          if (nextEvents.length > 1) {
            rp.nextFireAt = performance.now() + computeReplayDelayMs(nextEvents[0], nextEvents[1], rp.speed);
          }
          ensureAnimationLoop();
        } else {
          rp.cursor = nextEvents.length - 1;
          rp.activeUri = resolveGraphUri(nextEvents[rp.cursor].uri, true);
        }
        renderReplayDock();
        return;
      }

      rp.events = nextEvents;
      rp.sessions = nextSessions;
      rp.totalRecorded = nextTotalRecorded;
      rp.loading = false;
      if (rp.events.length > 0 && autoPlay) {
        if (graphSim.timelapse.active) {
          graphSim.timelapse.active = false;
          graphSim.timelapse.revealedSet.clear();
        }
        rp.cursor = 0;
        rp.playing = true;
        fireReplayEvent(rp.events[0]);
        if (rp.events.length > 1) {
          rp.nextFireAt = performance.now() + computeReplayDelayMs(rp.events[0], rp.events[1], rp.speed);
        } else {
          rp.playing = false;
        }
        ensureAnimationLoop();
      } else if (rp.events.length > 0) {
        rp.cursor = rp.events.length - 1;
        rp.activeUri = resolveGraphUri(rp.events[rp.cursor].uri, true);
      }
      renderReplayDock();
    } catch (err) {
      if (seq !== rp.reqSeq) return;
      if (!silent) {
        rp.loading = false;
        rp.error = err && err.message ? err.message : String(err);
        renderReplayDock();
      }
    } finally {
      if (seq === rp.reqSeq) {
        rp.inFlight = false;
        if (rp.pendingRefresh && rp.open && !document.hidden && !rp.scrubbing) {
          rp.pendingRefresh = false;
          scheduleReplayRefresh(250);
        }
      }
    }
  }

  function stepReplay(now) {
    const rp = graphSim.replay;
    if (!rp.open || !rp.playing || rp.events.length === 0) return;
    if (now < rp.nextFireAt) return;
    const nextIdx = rp.cursor + 1;
    if (nextIdx >= rp.events.length) {
      rp.playing = false;
      renderReplayDock();
      return;
    }
    rp.cursor = nextIdx;
    fireReplayEvent(rp.events[nextIdx]);
    if (nextIdx + 1 < rp.events.length) {
      rp.nextFireAt = now + computeReplayDelayMs(rp.events[nextIdx], rp.events[nextIdx + 1], rp.speed);
    } else {
      rp.playing = false;
    }
    renderReplayDock();
  }

  function scrubReplayTo(idx) {
    const rp = graphSim.replay;
    if (rp.events.length === 0) return;
    const clamped = Math.max(0, Math.min(rp.events.length - 1, Number(idx)));
    rp.cursor = clamped;
    fireReplayEvent(rp.events[clamped]);
    if (rp.playing && clamped + 1 < rp.events.length) {
      rp.nextFireAt = performance.now() + computeReplayDelayMs(rp.events[clamped], rp.events[clamped + 1], rp.speed);
    }
    renderReplayDock();
  }

  function toggleReplayDock() {
    const rp = graphSim.replay;
    if (rp.open) {
      rp.open = false;
      rp.playing = false;
      clearReplayRefreshTimer();
      renderReplayDock();
    } else {
      rp.open = true;
      loadReplayWindow(rp.windowMinutes, true);
    }
  }

  /* ==================== OBSIDIAN TIMELAPSE ENGINE ==================== */
  function startOrStopTimelapse() {
    const tl = graphSim.timelapse;
    if (tl.active) {
      tl.active = false;
      tl.revealedSet.clear();
      updateCosmosButtonsText();
      return;
    }
    if (graphSim.nodes.length === 0) return;

    // Sort chronologically (oldest mtime first, then hubs first for tie-break)
    const sorted = graphSim.nodes.slice().sort((a, b) => {
      const ma = a.mtime > 0 ? a.mtime : Number.MAX_SAFE_INTEGER;
      const mb = b.mtime > 0 ? b.mtime : Number.MAX_SAFE_INTEGER;
      if (ma !== mb) return ma - mb;
      return b.degree - a.degree;
    });

    sorted.forEach((n, idx) => {
      const ang = idx * 2.3999632;
      const rad = 16 + Math.sqrt(idx + 1) * 14;
      const phi = Math.acos(1 - 2 * ((idx + 0.5) / Math.max(1, sorted.length)));
      n.x = Math.cos(ang) * rad;
      n.y = state.map3dLayout === "strata"
        ? (STRATA_Y[n.group] || 0)
        : Math.sin(ang) * rad;
      n.z = state.map3dLayout === "strata" ? Math.sin(ang) * rad : Math.cos(phi) * rad;
      n.vx = 0;
      n.vy = 0;
      n.vz = 0;
      n.birthScale = 0.08;
      n.energy = 0;
    });

    if (graphSim.replay.open) {
      graphSim.replay.playing = false;
      renderReplayDock();
    }
    tl.orderedUris = sorted.map((n) => n.uri);
    tl.revealedSet = new Set();
    tl.cursor = 0;
    tl.lastSpawnAt = 0;
    tl.active = true;
    state.selectedMapUri = "";
    syncStarInspectorCard();
    fitGraphCamera(sorted.length);
    graphSim.alpha = 0.92;
    updateCosmosButtonsText();
    ensureAnimationLoop();
  }

  function stepTimelapse(now) {
    const tl = graphSim.timelapse;
    if (!tl.active) return;
    const total = tl.orderedUris.length;
    if (tl.cursor >= total) {
      tl.active = false;
      tl.revealedSet.clear();
      updateCosmosButtonsText();
      return;
    }

    // Target ~6.5 seconds total timelapse regardless of vault size
    const batchSize = Math.max(1, Math.ceil(total / 130));
    const intervalMs = total < 50 ? 95 : 46;
    if (now - tl.lastSpawnAt < intervalMs) return;
    tl.lastSpawnAt = now;

    for (let b = 0; b < batchSize && tl.cursor < total; b++) {
      const u = tl.orderedUris[tl.cursor++];
      tl.revealedSet.add(u);
      const node = graphSim.nodeByUri.get(u);
      if (node) {
        node.birthScale = 0.18;
        node.energy = 0.95;
        graphSim.ripples.push({
          node,
          r: node.r,
          maxR: node.r + 28,
          alpha: 0.75,
          kind: node.group === "shields" ? "amber" : "blue"
        });
        const nbrs = graphSim.adj.get(u) || [];
        for (let k = 0; k < nbrs.length && k < 4; k++) {
          const { other, edge } = nbrs[k];
          if (tl.revealedSet.has(other.uri)) {
            edge.energy = 0.95;
            graphSim.bolts.push({
              from: node,
              to: other,
              edge,
              t: 0,
              speed: 0.042,
              colorKind: edge.kind === "antibody" ? "amber" : "blue",
              hop: 1,
              allowCascade: false
            });
          }
        }
      }
    }
    graphSim.alpha = Math.max(graphSim.alpha, 0.58);
    updateCosmosButtonsText();
  }

  function updateCosmosButtonsText() {
    const tr = t();
    const tl = graphSim.timelapse;
    if (tl.active && tl.orderedUris.length > 0) {
      const pct = Math.min(100, Math.round((tl.cursor / tl.orderedUris.length) * 100));
      setIconBtn($("timelapseBtn"), "sparkles", tr.timelapseRun(pct), 13);
      $("timelapseBtn").classList.add("amber-active");
    } else {
      setIconBtn($("timelapseBtn"), "sparkles", tr.timelapseIdle, 13);
      $("timelapseBtn").classList.remove("amber-active");
    }
    const rp = graphSim.replay;
    const rpCur = rp.cursor >= 0 ? Math.min(rp.events.length, rp.cursor + 1) : 0;
    setIconBtn($("replayBtn"), "bolt", rp.open ? tr.replayActive(rpCur, rp.events.length) : tr.replayIdle, 13);
    $("replayBtn").classList.toggle("active", rp.open);
    const rfBtn = $("repoFocusBtn");
    if (rfBtn) {
      setIconBtn(rfBtn, state.repoFocus ? "target" : "orbit", state.repoFocus ? tr.repoFocusOn : tr.repoFocusOff, 13);
      rfBtn.classList.toggle("active", state.repoFocus);
    }
    const stBtn = $("strataToggleBtn");
    if (stBtn) {
      stBtn.style.display = "inline-flex";
      setIconBtn(stBtn, state.map3dLayout === "strata" ? "layers" : "orbit", state.map3dLayout === "strata" ? tr.layoutStrata : tr.layoutGalaxy, 13);
      stBtn.classList.toggle("active", state.map3dLayout === "strata");
    }
    const arRow = $("autoRotateRow");
    if (arRow) arRow.style.display = "flex";
    const arToggle = $("autoRotateToggle");
    if (arToggle) arToggle.setAttribute("aria-checked", state.autoRotate3d ? "true" : "false");
    const pinBtn = $("pinLayoutBtn");
    if (pinBtn) {
      setIconBtn(pinBtn, "pin", state.layoutPinned ? tr.pinLayoutOn : tr.pinLayoutOff, 13);
      pinBtn.classList.toggle("active", state.layoutPinned);
      pinBtn.setAttribute("aria-pressed", state.layoutPinned ? "true" : "false");
      pinBtn.title = tr.ariaPinLayout;
    }
    const hintEl = $("cosmosHint");
    if (hintEl) hintEl.textContent = tr.cosmosHint3d;
  }
