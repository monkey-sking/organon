  /* ==================== 60FPS 3D FORCE-DIRECTED PHYSICS & NEURAL PULSE ENGINE ==================== */
  function stepGraphPhysics(now) {
    stepTimelapse(now);
    stepReplay(now);

    const activeNodes = graphSim.timelapse.active
      ? graphSim.nodes.filter((n) => graphSim.timelapse.revealedSet.has(n.uri))
      : graphSim.nodes;

    const N = activeNodes.length;
    const alpha = graphSim.alpha;

    if (N > 0 && alpha > 0.002) {
      const cStr = graphSim.centerForce;
      const repStr = graphSim.repelForce;
      const targetDist = graphSim.linkDist;
      const isStrata = state.map3dLayout === "strata";

      // 1. Center gravity + 3D spherical sector cohesion / cortical strata horizons
      for (let i = 0; i < N; i++) {
        const n = activeNodes[i];
        if (n.birthScale < 1.0) n.birthScale = Math.min(1.0, n.birthScale + 0.09);
        if (n.fx != null) {
          n.x = n.fx;
          n.y = n.fy;
          if (n.fz != null) n.z = n.fz;
          n.vx = 0;
          n.vy = 0;
          n.vz = 0;
          continue;
        }
        const grav = n.degree === 0 ? cStr * 1.15 : cStr * 0.78;
        n.vx -= n.x * grav * alpha;
        n.vz -= n.z * grav * alpha;
        if (isStrata) {
          const ty = STRATA_Y[n.group] || 0;
          n.vy += (ty - n.y) * 0.18 * alpha;
          const sec = SECTOR_ANGLE[n.group] || 0;
          const idealR = n.degree === 0 ? 215 : 88;
          n.vx += (Math.cos(sec) * idealR - n.x) * 0.004 * alpha;
          n.vz += (Math.sin(sec) * idealR - n.z) * 0.004 * alpha;
        } else {
          n.vy -= n.y * grav * alpha;
          const svec = SECTOR_VEC3[n.group] || [0, 0, 1];
          const idealR = n.degree === 0 ? 225 : 92;
          n.vx += (svec[0] * idealR - n.x) * 0.0042 * alpha;
          n.vy += (svec[1] * idealR - n.y) * 0.0042 * alpha;
          n.vz += (svec[2] * idealR - n.z) * 0.0042 * alpha;
        }
      }

      // 2. Pairwise 3D Coulomb repulsion + radius-aware hard-body collision separation
      const stride = N > 340 ? 2 : 1;
      for (let i = 0; i < N; i++) {
        const a = activeNodes[i];
        for (let j = i + 1; j < N; j += stride) {
          const b = activeNodes[j];
          let dx = b.x - a.x;
          let dy = b.y - a.y;
          let dz = b.z - a.z;
          let d2 = dx * dx + dy * dy + dz * dz;
          if (d2 > 195000) continue;
          if (d2 < 36) {
            dx = (Math.random() - 0.5) * 6 + dx;
            dy = (Math.random() - 0.5) * 6 + dy;
            dz = (Math.random() - 0.5) * 6 + dz;
            d2 = Math.max(36, dx * dx + dy * dy + dz * dz);
          }
          const dist = Math.sqrt(d2);
          const force = (repStr * 1.48 * stride * alpha) / Math.max(180, d2);
          let fx = dx * force;
          let fy = dy * force;
          let fz = dz * force;
          const minSep = a.r + b.r + 22;
          if (dist < minSep) {
            const push = ((minSep - dist) / dist) * 0.38 * Math.min(1, alpha * 4);
            fx += dx * push;
            fy += dy * push;
            fz += dz * push;
          }
          if (a.fx == null) { a.vx -= fx; a.vy -= fy; a.vz -= fz; }
          if (b.fx == null) { b.vx += fx; b.vy += fy; b.vz += fz; }
        }
      }

      // 3. 3D Hooke spring attraction along synapses (degree-normalized + sphere-clearance floor)
      const edges = graphSim.edges;
      for (let i = 0; i < edges.length; i++) {
        const e = edges[i];
        if (graphSim.timelapse.active) {
          if (!graphSim.timelapse.revealedSet.has(e.source.uri) || !graphSim.timelapse.revealedSet.has(e.target.uri)) {
            continue;
          }
        }
        const s = e.source;
        const d = e.target;
        const dx = d.x - s.x;
        const dy = d.y - s.y;
        const dz = d.z - s.z;
        const dist = Math.sqrt(dx * dx + dy * dy + dz * dz) || 1;
        const c = typeof e.closeness === "number" ? e.closeness : 0.25;
        const rest = Math.max(s.r + d.r + 26, targetDist * (1.32 - 0.68 * c));
        const degNorm = 1 / Math.sqrt(Math.max(1, Math.min(s.degree || 1, d.degree || 1)));
        const k = (0.048 + 0.14 * c * c) * degNorm;
        const pull = ((dist - rest) / dist) * k * alpha;
        const px = dx * pull;
        const py = dy * pull * (isStrata ? 0.22 : 1.0);
        const pz = dz * pull;
        if (s.fx == null) { s.vx += px; s.vy += py; s.vz += pz; }
        if (d.fx == null) { d.vx -= px; d.vy -= py; d.vz -= pz; }
      }

      // 4. Integrate velocities with silky damping
      for (let i = 0; i < N; i++) {
        const n = activeNodes[i];
        if (n.fx != null) continue;
        n.vx *= 0.77;
        n.vy *= 0.77;
        n.vz *= 0.77;
        const maxV = 18;
        if (n.vx > maxV) n.vx = maxV;
        if (n.vx < -maxV) n.vx = -maxV;
        if (n.vy > maxV) n.vy = maxV;
        if (n.vy < -maxV) n.vy = -maxV;
        if (n.vz > maxV) n.vz = maxV;
        if (n.vz < -maxV) n.vz = -maxV;
        n.x += n.vx;
        n.y += n.vy;
        n.z += n.vz;
      }

      const floorAlpha = graphSim.draggingNode ? 0.35 : 0.0;
      graphSim.alpha += (Math.max(graphSim.alphaTarget, floorAlpha) - graphSim.alpha) * 0.032;
      if (graphSim.alpha <= 0.002 && !graphSim.draggingNode) {
        graphSim.alpha = 0;
      }
    } else if (alpha <= 0.002 && !graphSim.draggingNode) {
      graphSim.alpha = 0;
    }

    // Step neural energy decay, shockwave ripples & traveling action-potential bolts
    for (let i = 0; i < graphSim.nodes.length; i++) {
      const n = graphSim.nodes[i];
      if (n.energy > 0.004) n.energy *= 0.955;
      else n.energy = 0;
    }
    for (let i = 0; i < graphSim.edges.length; i++) {
      const e = graphSim.edges[i];
      if (e.energy > 0.004) e.energy *= 0.945;
      else e.energy = 0;
    }

    for (let i = graphSim.ripples.length - 1; i >= 0; i--) {
      const rp = graphSim.ripples[i];
      rp.r += (rp.maxR - rp.r) * 0.11 + 0.55;
      rp.alpha *= 0.925;
      if (rp.alpha < 0.025 || rp.r >= rp.maxR) {
        graphSim.ripples.splice(i, 1);
      }
    }

    for (let i = graphSim.bolts.length - 1; i >= 0; i--) {
      const b = graphSim.bolts[i];
      b.t += b.speed;
      if (b.t >= 1.0) {
        b.to.energy = Math.max(b.to.energy, 0.86);
        graphSim.ripples.push({
          node: b.to,
          r: b.to.r,
          maxR: b.to.r + 22,
          alpha: 0.65,
          kind: b.colorKind
        });
        if (b.allowCascade && b.hop === 0) {
          fireNodeDischarge(b.to.uri, { hop: 1, cascade: false });
        }
        graphSim.bolts.splice(i, 1);
      }
    }
  }
