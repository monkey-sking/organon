  /* ==================== THREE.JS 3D WEBGL CORTICAL CONSTELLATION ENGINE ==================== */
  const cosmos3D = {
    ready: false,
    failed: false,
    renderer: null,
    scene: null,
    camera: null,
    controls: null,
    hemiLight: null,
    keyLight: null,
    rimLight: null,
    ambLight: null,
    dustPoints: null,
    strataGroup: null,
    strataMats: [],
    nodeInst: null,
    nodeCap: 0,
    fadingInst: null,
    fadingCap: 0,
    edgeDim: null,
    edgeBase: null,
    edgeBaseCap: 0,
    edgeEmph: null,
    edgeEmphCap: 0,
    edgeTubeInst: null,
    edgeTubeCap: 0,
    edgeTubeAmbientInst: null,
    edgeTubeAmbientCap: 0,
    boltLines: null,
    boltHeadInst: null,
    boltCap: 256,
    haloTexture: null,
    haloPool: [],
    ripplePool: [],
    reticleGroup: null,
    reticleRingA: null,
    reticleRingB: null,
    camTarget: null,
    dragPlane: null,
    raycaster: null,
    tmpV: null,
    tmpV2: null,
    tmpDir: null,
    tmpMid: null,
    upVec: null,
    tmpMat: null,
    tmpQuat: null,
    tmpScale: null,
    tmpColor: null,
    tmpColor2: null,
    bgColor: null,
    whiteColor: null,
    interactionsBound: false,
    pointerDownX: 0,
    pointerDownY: 0,
    draggingNode: null,
    movedDuringDrag: false,

    createUnitCylinderGeometry(radialSegments = 7) {
      const T = window.ORGANON_THREE;
      const segs = Math.max(5, radialSegments | 0);
      const pos = new Float32Array((segs + 1) * 2 * 3);
      const norm = new Float32Array((segs + 1) * 2 * 3);
      const indices = [];
      for (let i = 0; i <= segs; i++) {
        const theta = (i / segs) * Math.PI * 2;
        const nx = Math.cos(theta);
        const nz = Math.sin(theta);
        const topIdx = i * 2;
        const botIdx = topIdx + 1;
        pos[topIdx * 3] = nx; pos[topIdx * 3 + 1] = 0.5; pos[topIdx * 3 + 2] = nz;
        norm[topIdx * 3] = nx; norm[topIdx * 3 + 1] = 0; norm[topIdx * 3 + 2] = nz;
        pos[botIdx * 3] = nx; pos[botIdx * 3 + 1] = -0.5; pos[botIdx * 3 + 2] = nz;
        norm[botIdx * 3] = nx; norm[botIdx * 3 + 1] = 0; norm[botIdx * 3 + 2] = nz;
        if (i < segs) {
          const nextTop = (i + 1) * 2;
          const nextBot = nextTop + 1;
          indices.push(topIdx, botIdx, nextTop, botIdx, nextBot, nextTop);
        }
      }
      const geom = new T.BufferGeometry();
      geom.setAttribute("position", new T.Float32BufferAttribute(pos, 3));
      geom.setAttribute("normal", new T.Float32BufferAttribute(norm, 3));
      geom.setIndex(indices);
      return geom;
    },

    createHaloTexture() {
      const c = document.createElement("canvas");
      c.width = 128;
      c.height = 128;
      const g = c.getContext("2d");
      const grad = g.createRadialGradient(64, 64, 4, 64, 64, 62);
      grad.addColorStop(0.0, "rgba(255,255,255,0.96)");
      grad.addColorStop(0.28, "rgba(255,255,255,0.52)");
      grad.addColorStop(0.62, "rgba(255,255,255,0.14)");
      grad.addColorStop(1.0, "rgba(255,255,255,0.0)");
      g.fillStyle = grad;
      g.fillRect(0, 0, 128, 128);
      const tex = new window.ORGANON_THREE.CanvasTexture(c);
      tex.needsUpdate = true;
      return tex;
    },

    init() {
      if (this.ready) return true;
      if (this.failed || typeof window.ORGANON_THREE === "undefined") return false;
      const canvas = $("cosmosCanvas3d");
      if (!canvas) return false;
      const T = window.ORGANON_THREE;
      try {
        const renderer = new T.WebGLRenderer({
          canvas,
          antialias: true,
          alpha: true,
          powerPreference: "high-performance"
        });
        renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
        renderer.setSize(Math.max(100, graphSim.width), Math.max(100, graphSim.height), false);
        renderer.setClearColor(0x000000, 0);
        renderer.outputColorSpace = T.SRGBColorSpace;
        renderer.toneMapping = T.ACESFilmicToneMapping;
        renderer.toneMappingExposure = 1.06;

        canvas.addEventListener("webglcontextlost", (ev) => {
          ev.preventDefault();
          this.failed = true;
          this.ready = false;
          state.webglAvailable = false;
          showWebglFallback();
          showToast(t().webglFallback, "error");
        });

        const scene = new T.Scene();
        const camera = new T.PerspectiveCamera(44, Math.max(1, graphSim.width) / Math.max(1, graphSim.height), 2, 4600);
        camera.position.set(0, 118, 490);

        const controls = new T.OrbitControls(camera, canvas);
        controls.enableDamping = true;
        controls.dampingFactor = 0.075;
        controls.rotateSpeed = 0.72;
        controls.zoomSpeed = 0.96;
        controls.panSpeed = 0.82;
        controls.minDistance = 68;
        controls.maxDistance = 1750;
        controls.autoRotate = Boolean(state.autoRotate3d);
        controls.autoRotateSpeed = 0.55;
        controls.addEventListener("start", () => {
          this.camTarget = null;
        });

        const ambLight = new T.AmbientLight(0x94a3b8, 0.45);
        const hemiLight = new T.HemisphereLight(0xdbeafe, 0x1e293b, 1.15);
        const keyLight = new T.DirectionalLight(0xffffff, 1.25);
        keyLight.position.set(280, 360, 340);
        const rimLight = new T.DirectionalLight(0x93c5fd, 0.65);
        rimLight.position.set(-280, -140, -280);
        scene.add(ambLight, hemiLight, keyLight, rimLight);

        // Subtle distant parallax dust (visible in dark theme only)
        const dustCount = 200;
        const dustPos = new Float32Array(dustCount * 3);
        for (let i = 0; i < dustCount; i++) {
          const u = (i * 0.6180339887) % 1;
          const v = ((i * 0.3819660113) + 0.17) % 1;
          const theta = u * Math.PI * 2;
          const phi = Math.acos(2 * v - 1);
          const rad = 760 + (i % 19) * 32;
          dustPos[i * 3] = rad * Math.sin(phi) * Math.cos(theta);
          dustPos[i * 3 + 1] = rad * Math.cos(phi);
          dustPos[i * 3 + 2] = rad * Math.sin(phi) * Math.sin(theta);
        }
        const dustGeom = new T.BufferGeometry();
        dustGeom.setAttribute("position", new T.Float32BufferAttribute(dustPos, 3));
        const haloTex = this.createHaloTexture();
        const dustMat = new T.PointsMaterial({
          color: 0x94a3b8,
          size: 5.5,
          map: haloTex,
          transparent: true,
          opacity: 0.30,
          depthWrite: false,
          blending: T.AdditiveBlending
        });
        const dustPoints = new T.Points(dustGeom, dustMat);
        scene.add(dustPoints);

        // Cortical 3-tier Strata guide rings (visible only in Strata layout)
        const strataGroup = new T.Group();
        const strataMats = [];
        const tierSpecs = [
          { y: 112, r: 248, colDark: 0xa78bfa, colLight: 0x7c3aed },
          { y: 0, r: 256, colDark: 0x60a5fa, colLight: 0x2563eb },
          { y: -112, r: 248, colDark: 0x34d399, colLight: 0x15803d }
        ];
        const segs = 96;
        tierSpecs.forEach((sp) => {
          [sp.r, sp.r * 0.54].forEach((ringR, rIdx) => {
            const pts = new Float32Array(segs * 3);
            for (let k = 0; k < segs; k++) {
              const a = (k / segs) * Math.PI * 2;
              pts[k * 3] = Math.cos(a) * ringR;
              pts[k * 3 + 1] = sp.y;
              pts[k * 3 + 2] = Math.sin(a) * ringR;
            }
            const rg = new T.BufferGeometry();
            rg.setAttribute("position", new T.Float32BufferAttribute(pts, 3));
            const rm = new T.LineBasicMaterial({
              color: sp.colDark,
              transparent: true,
              opacity: rIdx === 0 ? 0.28 : 0.13,
              depthWrite: false
            });
            rm.userData = { colDark: sp.colDark, colLight: sp.colLight, baseOp: rIdx === 0 ? 0.28 : 0.13 };
            strataMats.push(rm);
            strataGroup.add(new T.LineLoop(rg, rm));
          });
        });
        // 4 subtle vertical cortical pillars at compass cardinal points
        const pillarPos = new Float32Array(4 * 2 * 3);
        for (let k = 0; k < 4; k++) {
          const a = (k / 4) * Math.PI * 2;
          const px = Math.cos(a) * 248;
          const pz = Math.sin(a) * 248;
          pillarPos[k * 6] = px; pillarPos[k * 6 + 1] = -112; pillarPos[k * 6 + 2] = pz;
          pillarPos[k * 6 + 3] = px; pillarPos[k * 6 + 4] = 112; pillarPos[k * 6 + 5] = pz;
        }
        const pillarGeom = new T.BufferGeometry();
        pillarGeom.setAttribute("position", new T.Float32BufferAttribute(pillarPos, 3));
        const pillarMat = new T.LineBasicMaterial({
          color: 0x64748b,
          transparent: true,
          opacity: 0.14,
          depthWrite: false
        });
        pillarMat.userData = { colDark: 0x64748b, colLight: 0x94a3b8, baseOp: 0.14 };
        strataMats.push(pillarMat);
        strataGroup.add(new T.LineSegments(pillarGeom, pillarMat));
        strataGroup.visible = state.map3dLayout === "strata";
        scene.add(strataGroup);

        // Selected / Spotlight orbital reticle
        const reticleGroup = new T.Group();
        const retGeom = new T.TorusGeometry(1, 0.042, 8, 56);
        const retMatA = new T.MeshBasicMaterial({ color: 0x93c5fd, transparent: true, opacity: 0.88, depthWrite: false });
        const retMatB = new T.MeshBasicMaterial({ color: 0xa78bfa, transparent: true, opacity: 0.62, depthWrite: false });
        const retA = new T.Mesh(retGeom, retMatA);
        const retB = new T.Mesh(retGeom, retMatB);
        retA.rotation.x = Math.PI * 0.34;
        retB.rotation.set(-Math.PI * 0.28, Math.PI * 0.42, 0);
        reticleGroup.add(retA, retB);
        reticleGroup.visible = false;
        scene.add(reticleGroup);

        // Excitation halo sprite pool (48 max simultaneous glows)
        const haloPool = [];
        for (let i = 0; i < 48; i++) {
          const sm = new T.SpriteMaterial({
            map: haloTex,
            color: 0x60a5fa,
            transparent: true,
            opacity: 0,
            depthWrite: false,
            blending: T.AdditiveBlending
          });
          const sp = new T.Sprite(sm);
          sp.visible = false;
          scene.add(sp);
          haloPool.push(sp);
        }

        // Somatic shockwave ring pool (36 max simultaneous expanding rings)
        const ripplePool = [];
        const rippleGeom = new T.RingGeometry(0.86, 1.0, 40);
        for (let i = 0; i < 36; i++) {
          const rm = new T.MeshBasicMaterial({
            color: 0x60a5fa,
            transparent: true,
            opacity: 0,
            side: T.DoubleSide,
            depthWrite: false,
            blending: T.AdditiveBlending
          });
          const mesh = new T.Mesh(rippleGeom, rm);
          mesh.visible = false;
          scene.add(mesh);
          ripplePool.push(mesh);
        }

        // 3D Action-Potential Bolt Trails & Spark Heads
        const boltSegs = this.boltCap * 4;
        const boltPos = new Float32Array(boltSegs * 2 * 3);
        const boltCol = new Float32Array(boltSegs * 2 * 3);
        const boltGeom = new T.BufferGeometry();
        const bpAttr = new T.Float32BufferAttribute(boltPos, 3);
        const bcAttr = new T.Float32BufferAttribute(boltCol, 3);
        bpAttr.setUsage(T.DynamicDrawUsage);
        bcAttr.setUsage(T.DynamicDrawUsage);
        boltGeom.setAttribute("position", bpAttr);
        boltGeom.setAttribute("color", bcAttr);
        boltGeom.setDrawRange(0, 0);
        const boltMat = new T.LineBasicMaterial({
          vertexColors: true,
          transparent: true,
          opacity: 0.96,
          depthWrite: false,
          blending: T.AdditiveBlending
        });
        const boltLines = new T.LineSegments(boltGeom, boltMat);
        boltLines.frustumCulled = false;
        scene.add(boltLines);

        const boltHeadInst = new T.InstancedMesh(
          new T.SphereGeometry(1, 12, 10),
          new T.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.98 }),
          this.boltCap
        );
        boltHeadInst.count = 0;
        boltHeadInst.frustumCulled = false;
        scene.add(boltHeadInst);

        this.renderer = renderer;
        this.scene = scene;
        this.camera = camera;
        this.controls = controls;
        this.ambLight = ambLight;
        this.hemiLight = hemiLight;
        this.keyLight = keyLight;
        this.rimLight = rimLight;
        this.dustPoints = dustPoints;
        this.strataGroup = strataGroup;
        this.strataMats = strataMats;
        this.haloTexture = haloTex;
        this.haloPool = haloPool;
        this.ripplePool = ripplePool;
        this.reticleGroup = reticleGroup;
        this.reticleRingA = retA;
        this.reticleRingB = retB;
        this.boltLines = boltLines;
        this.boltHeadInst = boltHeadInst;
        this.dragPlane = new T.Plane();
        this.raycaster = new T.Raycaster();
        this.tmpV = new T.Vector3();
        this.tmpV2 = new T.Vector3();
        this.tmpDir = new T.Vector3();
        this.tmpMid = new T.Vector3();
        this.upVec = new T.Vector3(0, 1, 0);
        this.tmpMat = new T.Matrix4();
        this.tmpQuat = new T.Quaternion();
        this.tmpScale = new T.Vector3();
        this.tmpColor = new T.Color();
        this.tmpColor2 = new T.Color();
        this.bgColor = new T.Color();
        this.whiteColor = new T.Color(0xffffff);

        this.ensureNodeBuffers(256);
        this.ensureEdgeBuffers(1024);
        this.ensureEdgeTubeBuffers(512);
        this.ready = true;
        this.syncTheme();
        this.bindInteractions();
        return true;
      } catch (_) {
        this.failed = true;
        state.webglAvailable = false;
        return false;
      }
    },

    ensureNodeBuffers(needed) {
      if (needed <= this.nodeCap && this.nodeInst) return;
      const T = window.ORGANON_THREE;
      const cap = Math.max(128, Math.ceil(needed * 1.4));
      if (this.nodeInst) {
        this.scene.remove(this.nodeInst);
        this.nodeInst.geometry.dispose();
        this.nodeInst.material.dispose();
      }
      if (this.fadingInst) {
        this.scene.remove(this.fadingInst);
        this.fadingInst.geometry.dispose();
        this.fadingInst.material.dispose();
      }
      const sphereGeom = new T.SphereGeometry(1, 24, 16);
      const sphereMat = new T.MeshStandardMaterial({
        color: 0xffffff,
        roughness: 0.28,
        metalness: 0.14
      });
      const inst = new T.InstancedMesh(sphereGeom, sphereMat, cap);
      inst.count = 0;
      inst.frustumCulled = false;
      this.scene.add(inst);
      this.nodeInst = inst;
      this.nodeCap = cap;

      const fadeGeom = new T.TorusGeometry(1.48, 0.085, 8, 28);
      const fadeMat = new T.MeshBasicMaterial({
        color: 0xffffff,
        transparent: true,
        opacity: 0.72,
        depthWrite: false
      });
      const fInst = new T.InstancedMesh(fadeGeom, fadeMat, cap);
      fInst.count = 0;
      fInst.frustumCulled = false;
      this.scene.add(fInst);
      this.fadingInst = fInst;
      this.fadingCap = cap;
    },

    ensureEdgeBuffers(neededSegments) {
      if (neededSegments <= this.edgeBaseCap && this.edgeBase) return;
      const T = window.ORGANON_THREE;
      const cap = Math.max(512, Math.ceil(neededSegments * 1.5));
      const makePass = (prev, additive, opacity) => {
        if (prev) {
          this.scene.remove(prev);
          prev.geometry.dispose();
          prev.material.dispose();
        }
        const geom = new T.BufferGeometry();
        const pos = new T.Float32BufferAttribute(new Float32Array(cap * 2 * 3), 3);
        const col = new T.Float32BufferAttribute(new Float32Array(cap * 2 * 3), 3);
        pos.setUsage(T.DynamicDrawUsage);
        col.setUsage(T.DynamicDrawUsage);
        geom.setAttribute("position", pos);
        geom.setAttribute("color", col);
        geom.setDrawRange(0, 0);
        const mat = new T.LineBasicMaterial({
          vertexColors: true,
          transparent: true,
          opacity,
          depthWrite: false,
          blending: additive ? T.AdditiveBlending : T.NormalBlending
        });
        const ls = new T.LineSegments(geom, mat);
        ls.frustumCulled = false;
        this.scene.add(ls);
        return ls;
      };
      const dark = isDarkTheme();
      this.edgeDim = makePass(this.edgeDim, false, dark ? 0.045 : 0.065);
      this.edgeBase = makePass(this.edgeBase, false, dark ? 0.18 : 0.16);
      this.edgeEmph = makePass(this.edgeEmph, dark, dark ? 0.88 : 0.82);
      this.edgeBaseCap = cap;
      this.edgeEmphCap = cap;
    },

    ensureEdgeTubeBuffers(neededTubes) {
      if (neededTubes <= this.edgeTubeCap && this.edgeTubeInst && this.edgeTubeAmbientInst) return;
      const T = window.ORGANON_THREE;
      const cap = Math.max(256, Math.ceil(neededTubes * 1.45));
      if (this.edgeTubeInst) {
        this.scene.remove(this.edgeTubeInst);
        this.edgeTubeInst.geometry.dispose();
        this.edgeTubeInst.material.dispose();
      }
      if (this.edgeTubeAmbientInst) {
        this.scene.remove(this.edgeTubeAmbientInst);
        this.edgeTubeAmbientInst.geometry.dispose();
        this.edgeTubeAmbientInst.material.dispose();
      }
      const dark = isDarkTheme();
      const cylGeomFocus = this.createUnitCylinderGeometry(7);
      const cylMatFocus = new T.MeshBasicMaterial({
        color: 0xffffff,
        transparent: true,
        opacity: dark ? 0.88 : 0.84,
        depthWrite: false
      });
      const focusInst = new T.InstancedMesh(cylGeomFocus, cylMatFocus, cap);
      focusInst.count = 0;
      focusInst.frustumCulled = false;
      this.scene.add(focusInst);
      this.edgeTubeInst = focusInst;
      this.edgeTubeCap = cap;

      const cylGeomAmb = this.createUnitCylinderGeometry(6);
      const cylMatAmb = new T.MeshBasicMaterial({
        color: 0xffffff,
        transparent: true,
        opacity: dark ? 0.34 : 0.28,
        depthWrite: false
      });
      const ambInst = new T.InstancedMesh(cylGeomAmb, cylMatAmb, cap);
      ambInst.count = 0;
      ambInst.frustumCulled = false;
      this.scene.add(ambInst);
      this.edgeTubeAmbientInst = ambInst;
      this.edgeTubeAmbientCap = cap;
    },

    syncTheme() {
      if (!this.ready) return;
      const T = window.ORGANON_THREE;
      const dark = isDarkTheme();
      const fogHex = dark ? 0x0b0e15 : 0xf3f0e8;
      this.bgColor.setHex(fogHex);
      this.scene.fog = new T.FogExp2(fogHex, dark ? 0.00056 : 0.00044);

      if (dark) {
        this.ambLight.color.setHex(0x94a3b8);
        this.ambLight.intensity = 0.48;
        this.hemiLight.color.setHex(0xe0ecff);
        this.hemiLight.groundColor.setHex(0x162033);
        this.hemiLight.intensity = 1.15;
        this.keyLight.color.setHex(0xffffff);
        this.keyLight.intensity = 1.28;
        this.rimLight.color.setHex(0x93c5fd);
        this.rimLight.intensity = 0.72;
      } else {
        this.ambLight.color.setHex(0xf8fafc);
        this.ambLight.intensity = 0.62;
        this.hemiLight.color.setHex(0xffffff);
        this.hemiLight.groundColor.setHex(0xd6d1c4);
        this.hemiLight.intensity = 1.32;
        this.keyLight.color.setHex(0xfffaf0);
        this.keyLight.intensity = 1.25;
        this.rimLight.color.setHex(0x94a3b8);
        this.rimLight.intensity = 0.45;
      }

      if (this.dustPoints) this.dustPoints.visible = dark;
      if (this.edgeDim) {
        this.edgeDim.material.opacity = dark ? 0.045 : 0.065;
        this.edgeDim.material.needsUpdate = true;
      }
      if (this.edgeBase) {
        this.edgeBase.material.opacity = dark ? 0.14 : 0.12;
        this.edgeBase.material.needsUpdate = true;
      }
      if (this.edgeEmph) {
        this.edgeEmph.material.blending = dark ? T.AdditiveBlending : T.NormalBlending;
        this.edgeEmph.material.opacity = dark ? 0.88 : 0.82;
        this.edgeEmph.material.needsUpdate = true;
      }
      if (this.edgeTubeInst) {
        this.edgeTubeInst.material.opacity = dark ? 0.88 : 0.84;
        this.edgeTubeInst.material.needsUpdate = true;
      }
      if (this.edgeTubeAmbientInst) {
        this.edgeTubeAmbientInst.material.opacity = dark ? 0.34 : 0.28;
        this.edgeTubeAmbientInst.material.needsUpdate = true;
      }
      if (this.boltLines) {
        this.boltLines.material.blending = dark ? T.AdditiveBlending : T.NormalBlending;
        this.boltLines.material.needsUpdate = true;
      }
      this.haloPool.forEach((sp) => {
        sp.material.blending = dark ? T.AdditiveBlending : T.NormalBlending;
        sp.material.needsUpdate = true;
      });
      this.ripplePool.forEach((m) => {
        m.material.blending = dark ? T.AdditiveBlending : T.NormalBlending;
        m.material.needsUpdate = true;
      });
      this.strataMats.forEach((m) => {
        m.color.setHex(dark ? m.userData.colDark : m.userData.colLight);
        m.opacity = dark ? m.userData.baseOp : m.userData.baseOp * 0.85;
        m.needsUpdate = true;
      });
      if (this.reticleRingA) this.reticleRingA.material.color.setHex(dark ? 0x93c5fd : 0x2563eb);
      if (this.reticleRingB) this.reticleRingB.material.color.setHex(dark ? 0xa78bfa : 0x7c3aed);
    },

    resize(w, h, dpr) {
      if (!this.ready) return;
      this.renderer.setPixelRatio(dpr);
      this.renderer.setSize(Math.max(60, w), Math.max(60, h), false);
      this.camera.aspect = Math.max(1, w) / Math.max(1, h);
      this.camera.updateProjectionMatrix();
    },

    setAutoRotate(on) {
      if (this.controls) this.controls.autoRotate = Boolean(on);
    },

    fitCamera(nodeCount, animate = true) {
      if (!this.ready) return;
      const T = window.ORGANON_THREE;
      const count = nodeCount || graphSim.nodes.length || 20;
      const isStrata = state.map3dLayout === "strata";
      let dist = count > 220 ? 790 : (count > 120 ? 660 : (count > 50 ? 540 : (count <= 20 ? 390 : 470)));
      if (isStrata) dist = Math.max(dist, 620);
      const pos = isStrata
        ? new T.Vector3(dist * 0.24, dist * 0.30, dist * 0.96)
        : new T.Vector3(dist * 0.16, dist * 0.20, dist);
      const tgt = new T.Vector3(0, 0, 0);
      if (animate) {
        this.camTarget = { pos, target: tgt };
      } else {
        this.camTarget = null;
        this.camera.position.copy(pos);
        this.controls.target.copy(tgt);
        this.controls.update();
      }
    },

    centerOnNode(node) {
      if (!this.ready || !node) return;
      const T = window.ORGANON_THREE;
      const tgt = new T.Vector3(node.x, node.y, node.z || 0);
      const viewDir = this.camera.position.clone().sub(this.controls.target);
      let currentDist = viewDir.length();
      if (currentDist < 1) {
        viewDir.set(0, 0.3, 1);
        currentDist = 420;
      }
      viewDir.normalize();
      const desiredDist = Math.min(850, currentDist);
      const pos = tgt.clone().addScaledVector(viewDir, desiredDist);
      this.camTarget = { pos, target: tgt };
    },

    hitTest(sx, sy) {
      if (!this.ready) return null;
      const w = graphSim.width;
      const h = graphSim.height;
      const fovRad = (this.camera.fov * Math.PI) / 180;
      const focalPx = (h * 0.5) / Math.tan(fovRad * 0.5);
      const egoSet = (state.egoHop > 0 && state.selectedMapUri)
        ? computeEgoSubgraph(state.selectedMapUri, state.egoHop)
        : null;
      let best = null;
      let bestZ = Infinity;
      const nodes = graphSim.nodes;
      for (let i = 0; i < nodes.length; i++) {
        const n = nodes[i];
        if (graphSim.timelapse.active && !graphSim.timelapse.revealedSet.has(n.uri)) continue;
        if (egoSet && !egoSet.has(n.uri)) continue;
        this.tmpV.set(n.x, n.y, n.z || 0);
        const camDist = this.camera.position.distanceTo(this.tmpV);
        this.tmpV.project(this.camera);
        if (this.tmpV.z < -1 || this.tmpV.z > 1) continue;
        const px = (this.tmpV.x * 0.5 + 0.5) * w;
        const py = (-this.tmpV.y * 0.5 + 0.5) * h;
        const screenR = ((n.r * n.birthScale * 1.15) * focalPx) / Math.max(10, camDist);
        const hitR = Math.max(11, screenR + 7);
        const dx = sx - px;
        const dy = sy - py;
        if (dx * dx + dy * dy <= hitR * hitR && this.tmpV.z < bestZ) {
          bestZ = this.tmpV.z;
          best = n;
        }
      }
      return best;
    },

    bindInteractions() {
      if (this.interactionsBound) return;
      const canvas = $("cosmosCanvas3d");
      if (!canvas) return;
      this.interactionsBound = true;
      const T = window.ORGANON_THREE;

      canvas.addEventListener("pointerdown", (ev) => {
        const rect = canvas.getBoundingClientRect();
        const sx = ev.clientX - rect.left;
        const sy = ev.clientY - rect.top;
        this.pointerDownX = sx;
        this.pointerDownY = sy;
        this.movedDuringDrag = false;
        $("forcesPopover").classList.remove("open");

        if (ev.button === 0) {
          const hit = this.hitTest(sx, sy);
          if (hit) {
            this.draggingNode = hit;
            this.camTarget = null;
            this.controls.enabled = false;
            hit.fx = hit.x;
            hit.fy = hit.y;
            hit.fz = hit.z || 0;
            this.tmpV.set(0, 0, -1).applyQuaternion(this.camera.quaternion).normalize();
            this.tmpV2.set(hit.x, hit.y, hit.z || 0);
            this.dragPlane.setFromNormalAndCoplanarPoint(this.tmpV, this.tmpV2);
            graphSim.draggingNode = hit;
            canvas.classList.add("dragging");
            canvas.setPointerCapture(ev.pointerId);
            ev.stopImmediatePropagation();
          }
        }
      }, true);

      canvas.addEventListener("pointermove", (ev) => {
        const rect = canvas.getBoundingClientRect();
        const sx = ev.clientX - rect.left;
        const sy = ev.clientY - rect.top;

        if (this.draggingNode) {
          if (!this.movedDuringDrag && Math.hypot(sx - this.pointerDownX, sy - this.pointerDownY) > 3.5) {
            this.movedDuringDrag = true;
          }
          if (!this.movedDuringDrag) return;
          const ndc = new T.Vector2((sx / graphSim.width) * 2 - 1, -(sy / graphSim.height) * 2 + 1);
          this.raycaster.setFromCamera(ndc, this.camera);
          if (this.raycaster.ray.intersectPlane(this.dragPlane, this.tmpV)) {
            this.draggingNode.x = this.tmpV.x;
            this.draggingNode.y = this.tmpV.y;
            this.draggingNode.z = this.tmpV.z;
            this.draggingNode.fx = this.tmpV.x;
            this.draggingNode.fy = this.tmpV.y;
            this.draggingNode.fz = this.tmpV.z;
            if (!state.layoutPinned) {
              graphSim.alpha = Math.max(graphSim.alpha, 0.35);
            }
          }
          return;
        }

        if (ev.buttons > 0) {
          if (Math.hypot(sx - this.pointerDownX, sy - this.pointerDownY) > 4) {
            this.movedDuringDrag = true;
          }
          return;
        }

        const hit = this.hitTest(sx, sy);
        const nextHover = hit ? hit.uri : "";
        if (nextHover !== state.hoveredMapUri) {
          state.hoveredMapUri = nextHover;
          canvas.classList.toggle("pointer", Boolean(hit));
        }
      });

      const endPointer = (ev) => {
        const rect = canvas.getBoundingClientRect();
        const sx = ev.clientX - rect.left;
        const sy = ev.clientY - rect.top;
        if (this.draggingNode) {
          const clicked = this.draggingNode;
          clicked.fx = null;
          clicked.fy = null;
          clicked.fz = null;
          this.draggingNode = null;
          graphSim.draggingNode = null;
          this.controls.enabled = true;
          canvas.classList.remove("dragging");
          if (!this.movedDuringDrag) {
            if (state.pathSourceUri && runPathfindingTo(clicked.uri)) {
              return;
            }
            const nextSel = state.selectedMapUri === clicked.uri ? "" : clicked.uri;
            state.selectedMapUri = nextSel;
            if (!nextSel) state.egoHop = 0;
            syncStarInspectorCard();
            fireNodeDischarge(clicked.uri, { cascade: true });
          }
          return;
        }
        if (ev.button === 0 && !this.movedDuringDrag && Math.hypot(sx - this.pointerDownX, sy - this.pointerDownY) <= 4) {
          if (!this.hitTest(sx, sy)) {
            state.selectedMapUri = "";
            state.egoHop = 0;
            clearPathHighlight(true);
            syncStarInspectorCard();
          }
        }
      };

      canvas.addEventListener("pointerup", endPointer);
      canvas.addEventListener("pointercancel", endPointer);
      canvas.addEventListener("pointerleave", () => {
        if (!this.draggingNode) state.hoveredMapUri = "";
      });
      canvas.addEventListener("dblclick", (ev) => {
        const rect = canvas.getBoundingClientRect();
        const hit = this.hitTest(ev.clientX - rect.left, ev.clientY - rect.top);
        if (hit) openDrawer(hit.uri);
      });
    },

    render(now) {
      if (!this.ready) return;
      const dark = isDarkTheme();
      const palette = dark ? GROUP_COLORS.dark : GROUP_COLORS.light;

      // Smooth camera fly-to tween
      if (this.camTarget) {
        const ct = this.camTarget;
        this.camera.position.lerp(ct.pos, 0.12);
        this.controls.target.lerp(ct.target, 0.12);
        if (this.camera.position.distanceTo(ct.pos) < 0.8 && this.controls.target.distanceTo(ct.target) < 0.8) {
          this.camera.position.copy(ct.pos);
          this.controls.target.copy(ct.target);
          this.camTarget = null;
        }
      }
      this.controls.update();

      if (this.dustPoints && this.dustPoints.visible) {
        this.dustPoints.rotation.y = now * 0.000018;
      }
      if (this.strataGroup) {
        this.strataGroup.visible = state.map3dLayout === "strata";
      }

      const rawFocus = state.hoveredMapUri || state.selectedMapUri;
      const focusUri = (rawFocus && graphSim.nodeByUri.has(rawFocus)) ? rawFocus : "";
      const focusNeighbors = new Set();
      if (focusUri) {
        focusNeighbors.add(focusUri);
        const nbrs = graphSim.adj.get(focusUri) || [];
        for (let i = 0; i < nbrs.length; i++) focusNeighbors.add(nbrs[i].other.uri);
      }

      const nodes = graphSim.nodes;
      const edges = graphSim.edges;
      const replayDimActive = graphSim.replay.open && Boolean(graphSim.replay.activeUri);
      const egoSet = (state.egoHop > 0 && state.selectedMapUri)
        ? computeEgoSubgraph(state.selectedMapUri, state.egoHop)
        : null;
      const hasPath = state.pathHighlightUris.size > 0;
      const pathPulse = hasPath ? (0.5 + 0.5 * Math.sin((now || performance.now()) * 0.007)) : 0;

      // 1. Update Instanced Star Spheres, Fading Rings & Excitation Halos
      this.ensureNodeBuffers(Math.max(1, nodes.length));
      let nCount = 0;
      let fCount = 0;
      let haloIdx = 0;
      let reticleNode = null;
      const labelCandidates = [];
      const camPos = this.camera.position;
      const camDistOrigin = camPos.length();
      const zoomFactor = 480 / Math.max(80, camDistOrigin);

      for (let i = 0; i < nodes.length; i++) {
        const n = nodes[i];
        if (graphSim.timelapse.active && !graphSim.timelapse.revealedSet.has(n.uri)) continue;
        if (egoSet && !egoSet.has(n.uri)) continue;

        const isPathNode = hasPath && state.pathHighlightUris.has(n.uri);
        const inFocus = isPathNode || !focusUri || focusNeighbors.has(n.uri);
        const isSelected = n.uri === state.selectedMapUri;
        const isHovered = n.uri === state.hoveredMapUri;
        const isReplaySpotlight = graphSim.replay.open && graphSim.replay.activeUri === n.uri;
        const dimmed = (!inFocus && n.energy <= 0.12) || (hasPath && !isPathNode && !isSelected && !isHovered) || (replayDimActive && !isReplaySpotlight && !isSelected && !isHovered && n.energy <= 0.08);
        const rad = n.r * n.birthScale * (isSelected || isReplaySpotlight ? 1.04 : (isPathNode ? 1.0 + 0.14 * pathPulse : (isHovered ? 0.96 : (dimmed ? 0.62 : 0.82))));

        this.tmpV.set(n.x, n.y, n.z || 0);
        this.tmpQuat.identity();
        this.tmpScale.set(rad, rad, rad);
        this.tmpMat.compose(this.tmpV, this.tmpQuat, this.tmpScale);
        this.nodeInst.setMatrixAt(nCount, this.tmpMat);

        const hex = isPathNode ? (dark ? "#22d3ee" : "#0284c7") : (palette[n.group] || palette.docs);
        this.tmpColor.set(hex);
        if (dimmed) {
          this.tmpColor.lerp(this.bgColor, dark ? 0.78 : 0.72);
        } else if (n.energy > 0.12 || isPathNode) {
          this.tmpColor.lerp(this.whiteColor, Math.min(0.88, Math.max(n.energy, isPathNode ? 0.25 + 0.25 * pathPulse : 0) * (dark ? 0.85 : 0.45)));
        }
        this.nodeInst.setColorAt(nCount, this.tmpColor);
        nCount += 1;

        if (n.status === "fading" && !dimmed) {
          this.tmpScale.set(rad, rad, rad);
          this.tmpMat.compose(this.tmpV, this.camera.quaternion, this.tmpScale);
          this.fadingInst.setMatrixAt(fCount, this.tmpMat);
          this.tmpColor2.set(hex);
          this.fadingInst.setColorAt(fCount, this.tmpColor2);
          fCount += 1;
        }

        if (isSelected || isReplaySpotlight) {
          reticleNode = { n, rad };
        }

        const glowStrength = Math.max(
          isSelected || isHovered || isReplaySpotlight ? 0.72 : 0,
          isPathNode ? (0.62 + 0.32 * pathPulse) : 0,
          n.energy,
          (!dimmed && n.degree >= 7 && dark) ? 0.24 : 0
        );
        if (glowStrength > 0.06 && haloIdx < this.haloPool.length) {
          const sp = this.haloPool[haloIdx++];
          sp.visible = true;
          sp.position.set(n.x, n.y, n.z || 0);
          const hScale = rad * (3.6 + glowStrength * 3.4);
          sp.scale.set(hScale, hScale, 1);
          sp.material.color.set(hex);
          if (n.energy > 0.55 && dark) sp.material.color.lerp(this.whiteColor, 0.35);
          sp.material.opacity = Math.min(0.95, glowStrength * (dark ? 0.78 : 0.42));
        }

        const isKeyBranch = n.group === "rules" || n.group === "shields";
        const actCnt = Number(n.activation_count || 0);
        const wantsLabel =
          isSelected ||
          isHovered ||
          isReplaySpotlight ||
          isPathNode ||
          n.energy > 0.28 ||
          Boolean(egoSet) ||
          (focusUri && focusNeighbors.has(n.uri)) ||
          (!focusUri && !replayDimActive && !hasPath && (
            nodes.length <= 24 ||
            (zoomFactor < 1.15 && (actCnt >= 15 || n.degree >= 6 || isKeyBranch)) ||
            (zoomFactor >= 1.15 && zoomFactor < 1.75 && (actCnt >= 5 || n.degree >= 3 || isKeyBranch)) ||
            zoomFactor >= 1.75
          ));
        if (wantsLabel && inFocus) {
          const actScore = Math.log1p(actCnt) * 18;
          const prio = (isSelected || isHovered || isReplaySpotlight)
            ? 1000
            : (isPathNode ? 900 : (n.energy > 0.28 ? 500 + n.energy * 100 : (isKeyBranch ? 60 + n.degree + actScore : n.degree + actScore)));
          labelCandidates.push({ n, rad, isSelected, isHovered, isReplaySpotlight, prio });
        }
      }

      this.nodeInst.count = nCount;
      this.nodeInst.instanceMatrix.needsUpdate = true;
      if (this.nodeInst.instanceColor) this.nodeInst.instanceColor.needsUpdate = true;
      this.fadingInst.count = fCount;
      this.fadingInst.instanceMatrix.needsUpdate = true;
      if (this.fadingInst.instanceColor) this.fadingInst.instanceColor.needsUpdate = true;
      for (let i = haloIdx; i < this.haloPool.length; i++) this.haloPool[i].visible = false;

      // Reticle around selected / spotlighted star
      if (reticleNode) {
        this.reticleGroup.visible = true;
        this.reticleGroup.position.set(reticleNode.n.x, reticleNode.n.y, reticleNode.n.z || 0);
        const rs = reticleNode.rad * 1.95;
        this.reticleGroup.scale.set(rs, rs, rs);
        this.reticleRingA.rotation.z = now * 0.0009;
        this.reticleRingB.rotation.y = -now * 0.00075;
      } else {
        this.reticleGroup.visible = false;
      }

      // 2. Hybrid 3D Synapses: Volumetric InstancedMesh Cylinder Tubes (strong/active) + Gossamer 1px Hairlines (background)
      this.ensureEdgeBuffers(Math.max(128, edges.length * 3));
      this.ensureEdgeTubeBuffers(Math.max(128, edges.length));
      const dimPos = this.edgeDim.geometry.attributes.position.array;
      const dimCol = this.edgeDim.geometry.attributes.color.array;
      const basePos = this.edgeBase.geometry.attributes.position.array;
      const baseCol = this.edgeBase.geometry.attributes.color.array;
      const emphPos = this.edgeEmph.geometry.attributes.position.array;
      const emphCol = this.edgeEmph.geometry.attributes.color.array;
      let dimV = 0;
      let baseV = 0;
      let emphV = 0;
      let tubeCount = 0;
      let ambTubeCount = 0;
      const focusedEdgeBadges = [];

      const pushSeg = (tier, x0, y0, z0, x1, y1, z1, r, g, b) => {
        if (tier === 2) {
          const o = emphV * 3;
          emphPos[o] = x0; emphPos[o + 1] = y0; emphPos[o + 2] = z0;
          emphPos[o + 3] = x1; emphPos[o + 4] = y1; emphPos[o + 5] = z1;
          emphCol[o] = r; emphCol[o + 1] = g; emphCol[o + 2] = b;
          emphCol[o + 3] = r; emphCol[o + 4] = g; emphCol[o + 5] = b;
          emphV += 2;
        } else if (tier === 1) {
          const o = baseV * 3;
          basePos[o] = x0; basePos[o + 1] = y0; basePos[o + 2] = z0;
          basePos[o + 3] = x1; basePos[o + 4] = y1; basePos[o + 5] = z1;
          baseCol[o] = r; baseCol[o + 1] = g; baseCol[o + 2] = b;
          baseCol[o + 3] = r; baseCol[o + 4] = g; baseCol[o + 5] = b;
          baseV += 2;
        } else {
          const o = dimV * 3;
          dimPos[o] = x0; dimPos[o + 1] = y0; dimPos[o + 2] = z0;
          dimPos[o + 3] = x1; dimPos[o + 4] = y1; dimPos[o + 5] = z1;
          dimCol[o] = r; dimCol[o + 1] = g; dimCol[o + 2] = b;
          dimCol[o + 3] = r; dimCol[o + 4] = g; dimCol[o + 5] = b;
          dimV += 2;
        }
      };

      const pushTube = (isAmbient, x0, y0, z0, x1, y1, z1, radius, color) => {
        const inst = isAmbient ? this.edgeTubeAmbientInst : this.edgeTubeInst;
        const cap = isAmbient ? this.edgeTubeAmbientCap : this.edgeTubeCap;
        const idx = isAmbient ? ambTubeCount : tubeCount;
        if (!inst || idx >= cap) return;
        this.tmpDir.set(x1 - x0, y1 - y0, z1 - z0);
        const len = this.tmpDir.length();
        if (len < 0.001) return;
        this.tmpDir.divideScalar(len);
        this.tmpMid.set((x0 + x1) * 0.5, (y0 + y1) * 0.5, (z0 + z1) * 0.5);
        this.tmpQuat.setFromUnitVectors(this.upVec, this.tmpDir);
        this.tmpScale.set(radius, len, radius);
        this.tmpMat.compose(this.tmpMid, this.tmpQuat, this.tmpScale);
        inst.setMatrixAt(idx, this.tmpMat);
        inst.setColorAt(idx, color);
        if (isAmbient) ambTubeCount += 1;
        else tubeCount += 1;
      };

      for (let i = 0; i < edges.length; i++) {
        const e = edges[i];
        if (graphSim.timelapse.active) {
          if (!graphSim.timelapse.revealedSet.has(e.source.uri) || !graphSim.timelapse.revealedSet.has(e.target.uri)) {
            continue;
          }
        }
        if (egoSet && (!egoSet.has(e.source.uri) || !egoSet.has(e.target.uri))) {
          continue;
        }
        const isPathEdge = hasPath && state.pathHighlightEdges.has(edgePairKey(e.source.uri, e.target.uri));
        const isFocusedEdge = isPathEdge || (focusUri && (e.source.uri === focusUri || e.target.uri === focusUri));
        const isDimmed = ((focusUri || hasPath) && !isFocusedEdge && e.energy < 0.08) || (replayDimActive && e.energy < 0.08 && !isFocusedEdge);
        const c = typeof e.closeness === "number" ? e.closeness : 0.25;
        const co = Math.max(0, Number(e.coactivations || 0));
        const isAb = e.kind === "antibody";
        const isExp = e.kind === "explicit";
        const isHeb = e.kind === "hebbian";
        const isFadingHeb = isHeb && ((e.days_left != null && e.days_left <= 4.5) || e.weight < 0.45);

        if (isPathEdge) this.tmpColor.setHex(dark ? 0x22d3ee : 0x0284c7);
        else if (isAb) this.tmpColor.setHex(dark ? 0xfbbf24 : 0xd97706);
        else if (isExp) this.tmpColor.setHex(dark ? 0xa78bfa : 0x7c3aed);
        else if (isHeb && (e.energy > 0.12 || isFocusedEdge || co >= 2 || c >= 0.45)) this.tmpColor.setHex(dark ? 0x9376f8 : 0x7c3aed);
        else if (e.energy > 0.12 || isFocusedEdge) this.tmpColor.setHex(dark ? 0x60a5fa : 0x2563eb);
        else this.tmpColor.setHex(dark ? 0x64748b : 0x475569);

        const sx = e.source.x, sy = e.source.y, sz = e.source.z || 0;
        const tx = e.target.x, ty = e.target.y, tz = e.target.z || 0;

        const useFocusTube = !isDimmed && !isFadingHeb && (isPathEdge || isFocusedEdge || e.energy > 0.12);
        const useAmbientTube = !useFocusTube && !isDimmed && !isFadingHeb && (
          isAb ||
          (isExp && co >= 4) ||
          (isHeb && co >= 8)
        );

        if (useFocusTube) {
          const coScale = Math.min(1.30, Math.log1p(co) * 0.23);
          const cScale = Math.pow(c, 1.3) * 0.42;
          let tubeR = 0.36 + coScale + cScale;
          if (isExp) tubeR = Math.max(tubeR, 0.54 + coScale * 0.85);
          if (isAb) tubeR = Math.max(tubeR, 0.68 + coScale * 0.65);
          if (isPathEdge) tubeR = 1.25 + 0.45 * pathPulse;
          if (e.energy > 0.08) tubeR += e.energy * 0.65;
          tubeR = Math.min(2.05, tubeR);

          if (isPathEdge) {
            if (dark) this.tmpColor.lerp(this.whiteColor, 0.18 + 0.22 * pathPulse);
          } else if (dark) {
            this.tmpColor.lerp(this.whiteColor, Math.min(0.42, 0.10 + e.energy * 0.35));
          }
          pushTube(false, sx, sy, sz, tx, ty, tz, tubeR, this.tmpColor);
        } else if (useAmbientTube) {
          const coScale = Math.min(0.92, Math.log1p(co) * 0.16);
          const tubeR = Math.min(1.22, (isAb ? 0.56 : 0.26) + coScale + Math.pow(c, 1.4) * 0.22);
          pushTube(true, sx, sy, sz, tx, ty, tz, tubeR, this.tmpColor);
        } else {
          let tier = 0;
          if (!isDimmed && (isFocusedEdge || e.energy > 0.14)) {
            tier = 2;
          } else if (!isDimmed && (isExp || (isHeb && co >= 2) || c >= 0.48)) {
            tier = 1;
          } else {
            tier = 0;
          }

          if (isFadingHeb) {
            const dashes = [[0.0, 0.22], [0.39, 0.61], [0.78, 1.0]];
            for (let d = 0; d < dashes.length; d++) {
              const t0 = dashes[d][0], t1 = dashes[d][1];
              pushSeg(
                tier,
                sx + (tx - sx) * t0, sy + (ty - sy) * t0, sz + (tz - sz) * t0,
                sx + (tx - sx) * t1, sy + (ty - sy) * t1, sz + (tz - sz) * t1,
                this.tmpColor.r, this.tmpColor.g, this.tmpColor.b
              );
            }
          } else {
            pushSeg(tier, sx, sy, sz, tx, ty, tz, this.tmpColor.r, this.tmpColor.g, this.tmpColor.b);
          }
        }

        if (isFocusedEdge && zoomFactor >= 0.62 && (co >= 2 || isExp)) {
          focusedEdgeBadges.push(e);
        }
      }

      this.edgeDim.geometry.setDrawRange(0, dimV);
      this.edgeDim.geometry.attributes.position.needsUpdate = true;
      this.edgeDim.geometry.attributes.color.needsUpdate = true;
      this.edgeBase.geometry.setDrawRange(0, baseV);
      this.edgeBase.geometry.attributes.position.needsUpdate = true;
      this.edgeBase.geometry.attributes.color.needsUpdate = true;
      this.edgeEmph.geometry.setDrawRange(0, emphV);
      this.edgeEmph.geometry.attributes.position.needsUpdate = true;
      this.edgeEmph.geometry.attributes.color.needsUpdate = true;
      this.edgeTubeInst.count = tubeCount;
      this.edgeTubeInst.instanceMatrix.needsUpdate = true;
      if (this.edgeTubeInst.instanceColor) this.edgeTubeInst.instanceColor.needsUpdate = true;
      this.edgeTubeAmbientInst.count = ambTubeCount;
      this.edgeTubeAmbientInst.instanceMatrix.needsUpdate = true;
      if (this.edgeTubeAmbientInst.instanceColor) this.edgeTubeAmbientInst.instanceColor.needsUpdate = true;

      // 3. Update 3D Action-Potential Comet Bolts
      const bPos = this.boltLines.geometry.attributes.position.array;
      const bCol = this.boltLines.geometry.attributes.color.array;
      let bV = 0;
      let bH = 0;
      const bolts = graphSim.bolts;
      const tailSteps = 4;
      for (let i = 0; i < bolts.length && bH < this.boltCap; i++) {
        const b = bolts[i];
        const sx = b.from.x, sy = b.from.y, sz = b.from.z || 0;
        const dx = b.to.x - sx, dy = b.to.y - sy, dz = (b.to.z || 0) - sz;
        const colHex = b.colorKind === "amber" ? 0xfbbf24 : (b.colorKind === "violet" ? 0xa78bfa : 0x60a5fa);
        this.tmpColor.setHex(colHex);
        const tailLen = 0.22;
        const tStart = Math.max(0, b.t - tailLen);
        for (let k = 0; k < tailSteps; k++) {
          const f0 = k / tailSteps;
          const f1 = (k + 1) / tailSteps;
          const ta = tStart + (b.t - tStart) * f0;
          const tb = tStart + (b.t - tStart) * f1;
          const o = bV * 3;
          bPos[o] = sx + dx * ta; bPos[o + 1] = sy + dy * ta; bPos[o + 2] = sz + dz * ta;
          bPos[o + 3] = sx + dx * tb; bPos[o + 4] = sy + dy * tb; bPos[o + 5] = sz + dz * tb;
          if (dark) {
            bCol[o] = this.tmpColor.r * f0 * 0.9;
            bCol[o + 1] = this.tmpColor.g * f0 * 0.9;
            bCol[o + 2] = this.tmpColor.b * f0 * 0.9;
            const headMix = f1 > 0.8 ? 0.65 : 0.0;
            bCol[o + 3] = this.tmpColor.r * (1 - headMix) + headMix;
            bCol[o + 4] = this.tmpColor.g * (1 - headMix) + headMix;
            bCol[o + 5] = this.tmpColor.b * (1 - headMix) + headMix;
          } else {
            this.tmpColor2.copy(this.bgColor).lerp(this.tmpColor, f0);
            bCol[o] = this.tmpColor2.r; bCol[o + 1] = this.tmpColor2.g; bCol[o + 2] = this.tmpColor2.b;
            this.tmpColor2.copy(this.bgColor).lerp(this.tmpColor, f1);
            bCol[o + 3] = this.tmpColor2.r; bCol[o + 4] = this.tmpColor2.g; bCol[o + 5] = this.tmpColor2.b;
          }
          bV += 2;
        }
        const hx = sx + dx * b.t, hy = sy + dy * b.t, hz = sz + dz * b.t;
        this.tmpV.set(hx, hy, hz);
        this.tmpQuat.identity();
        this.tmpScale.set(2.8, 2.8, 2.8);
        this.tmpMat.compose(this.tmpV, this.tmpQuat, this.tmpScale);
        this.boltHeadInst.setMatrixAt(bH, this.tmpMat);
        this.boltHeadInst.setColorAt(bH, dark ? this.whiteColor : this.tmpColor);
        bH += 1;
      }
      this.boltLines.geometry.setDrawRange(0, bV);
      this.boltLines.geometry.attributes.position.needsUpdate = true;
      this.boltLines.geometry.attributes.color.needsUpdate = true;
      this.boltHeadInst.count = bH;
      this.boltHeadInst.instanceMatrix.needsUpdate = true;
      if (this.boltHeadInst.instanceColor) this.boltHeadInst.instanceColor.needsUpdate = true;

      // 4. Update 3D Expanding Somatic Shockwave Ripples
      const ripples = graphSim.ripples;
      let rIdx = 0;
      for (let i = 0; i < ripples.length && rIdx < this.ripplePool.length; i++) {
        const rp = ripples[i];
        const mesh = this.ripplePool[rIdx++];
        mesh.visible = true;
        mesh.position.set(rp.node.x, rp.node.y, rp.node.z || 0);
        mesh.quaternion.copy(this.camera.quaternion);
        const sc = Math.max(1, rp.r * 1.12);
        mesh.scale.set(sc, sc, 1);
        const colHex = rp.kind === "amber" ? 0xfbbf24 : (rp.kind === "violet" ? 0xa78bfa : 0x60a5fa);
        mesh.material.color.setHex(colHex);
        mesh.material.opacity = Math.max(0, rp.alpha * (dark ? 0.92 : 0.72));
      }
      for (let i = rIdx; i < this.ripplePool.length; i++) this.ripplePool[i].visible = false;

      // Render WebGL Scene
      this.renderer.render(this.scene, this.camera);

      // 5. Render Crisp Retina 2D HUD Labels + Edge Closeness Badges + Strata Captions
      this.drawLabelsOverlay(labelCandidates, focusedEdgeBadges, focusUri, zoomFactor, dark);
    },

    drawLabelsOverlay(labelCandidates, focusedEdgeBadges, focusUri, zoomFactor, dark) {
      const canvas = $("cosmosLabelCanvas");
      if (!canvas) return;
      const ctx = canvas.getContext("2d");
      const w = graphSim.width;
      const h = graphSim.height;
      const dpr = graphSim.dpr;
      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);

      const fovRad = (this.camera.fov * Math.PI) / 180;
      const focalPx = (h * 0.5) / Math.tan(fovRad * 0.5);

      // Draw subtle Strata cortical tier captions on the right rim of each orbital horizon
      if (state.map3dLayout === "strata") {
        const tr = t();
        const tiers = [
          { y: 112, label: tr.strataTop, col: dark ? "rgba(196, 181, 253, 0.78)" : "rgba(109, 40, 217, 0.76)" },
          { y: 0, label: tr.strataMid, col: dark ? "rgba(147, 197, 253, 0.78)" : "rgba(37, 99, 235, 0.76)" },
          { y: -112, label: tr.strataBase, col: dark ? "rgba(110, 231, 183, 0.78)" : "rgba(21, 128, 61, 0.76)" }
        ];
        // Compute camera right vector so captions sit cleanly on the right edge of each disc
        this.tmpV2.set(1, 0, 0).applyQuaternion(this.camera.quaternion);
        this.tmpV2.y = 0;
        if (this.tmpV2.lengthSq() < 0.001) this.tmpV2.set(1, 0, 0);
        this.tmpV2.normalize();

        ctx.font = '600 10.5px ui-monospace, SFMono-Regular, Menlo, monospace';
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        for (let i = 0; i < tiers.length; i++) {
          const ti = tiers[i];
          this.tmpV.set(this.tmpV2.x * 260, ti.y, this.tmpV2.z * 260).project(this.camera);
          if (this.tmpV.z < -1 || this.tmpV.z > 1) continue;
          const tw = ctx.measureText(ti.label).width;
          const rawX = (this.tmpV.x * 0.5 + 0.5) * w + 8;
          const sx = Math.max(18, Math.min(rawX, w - tw - 20));
          const sy = (-this.tmpV.y * 0.5 + 0.5) * h;
          if (sy < 68 || sy > h - 72) continue;
          ctx.fillStyle = dark ? "rgba(13, 15, 20, 0.74)" : "rgba(246, 244, 239, 0.84)";
          ctx.beginPath();
          ctx.roundRect(sx - 6, sy - 9, tw + 12, 18, 5);
          ctx.fill();
          ctx.fillStyle = ti.col;
          ctx.fillText(ti.label, sx, sy + 0.5);
        }
      }

      // Focused-edge midpoint closeness badges (✦ ×N)
      if (focusedEdgeBadges.length > 0) {
        focusedEdgeBadges.sort((a, b) => (b.closeness - a.closeness) || (b.coactivations - a.coactivations));
        ctx.font = "600 9.5px ui-monospace, SFMono-Regular, Menlo, monospace";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        const topBadges = focusedEdgeBadges.slice(0, 6);
        for (let i = 0; i < topBadges.length; i++) {
          const e = topBadges[i];
          this.tmpV.set(
            (e.source.x + e.target.x) * 0.5,
            (e.source.y + e.target.y) * 0.5,
            ((e.source.z || 0) + (e.target.z || 0)) * 0.5
          ).project(this.camera);
          if (this.tmpV.z < -1 || this.tmpV.z > 1) continue;
          const mx = (this.tmpV.x * 0.5 + 0.5) * w;
          const my = (-this.tmpV.y * 0.5 + 0.5) * h;
          if (mx < 30 || mx > w - 30 || my < 54 || my > h - 64) continue;
          const txt = e.kind === "explicit"
            ? (e.coactivations > 0 ? `✦ ×${e.coactivations}` : "✦")
            : `×${e.coactivations}`;
          const tw = ctx.measureText(txt).width;
          const pw = tw + 9;
          const ph = 15;
          ctx.fillStyle = dark ? "rgba(18, 22, 34, 0.9)" : "rgba(255, 255, 255, 0.92)";
          ctx.strokeStyle = e.kind === "explicit"
            ? (dark ? "rgba(167, 139, 250, 0.72)" : "rgba(124, 58, 237, 0.55)")
            : (dark ? "rgba(147, 118, 248, 0.52)" : "rgba(139, 92, 246, 0.42)");
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.roundRect(mx - pw * 0.5, my - ph * 0.5, pw, ph, 4);
          ctx.fill();
          ctx.stroke();
          ctx.fillStyle = e.kind === "explicit"
            ? (dark ? "#ddd6fe" : "#6d28d9")
            : (dark ? "#c4b5fd" : "#7c3aed");
          ctx.fillText(txt, mx, my + 0.5);
        }
      }

      // Projected Dynamic LOD + Collision-Free Node Labels
      const projected = [];
      for (let i = 0; i < labelCandidates.length; i++) {
        const item = labelCandidates[i];
        const n = item.n;
        this.tmpV.set(n.x, n.y, n.z || 0);
        const camDist = this.camera.position.distanceTo(this.tmpV);
        this.tmpV.project(this.camera);
        if (this.tmpV.z < -1 || this.tmpV.z > 1) continue;
        const sx = (this.tmpV.x * 0.5 + 0.5) * w;
        const sy = (-this.tmpV.y * 0.5 + 0.5) * h;
        if (sx < 24 || sx > w - 24 || sy < 56 || sy > h - 62) continue;
        const screenR = ((item.rad * 1.15) * focalPx) / Math.max(10, camDist);
        projected.push({ ...item, sx, sy, screenR, camDist });
      }

      projected.sort((a, b) => (b.prio - a.prio) || (a.camDist - b.camDist));
      const maxLabels = focusUri
        ? 20
        : (graphSim.nodes.length <= 24 ? 24 : (zoomFactor < 1.15 ? 14 : (zoomFactor < 1.75 ? 30 : 68)));
      const sphereBlockers = projected
        .filter((it) => it.screenR >= 4.5)
        .slice(0, 96);
      const placedBoxes = [];
      ctx.textAlign = "center";
      ctx.textBaseline = "top";

      for (let i = 0; i < projected.length && placedBoxes.length < maxLabels; i++) {
        const item = projected[i];
        const { n, sx, sy, screenR, camDist, isSelected, isHovered, isReplaySpotlight } = item;
        const emphasized = isSelected || isHovered || isReplaySpotlight;
        const depthFade = emphasized ? 1.0 : Math.max(0.45, Math.min(1.0, 1.24 - camDist / 1100));
        const fontPx = emphasized ? 12.2 : (camDist < 360 ? 11.2 : 10.4);
        ctx.font = `${emphasized ? 640 : 520} ${fontPx.toFixed(1)}px -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif`;
        const label = n.short_name.length > 26 ? n.short_name.slice(0, 24) + "…" : n.short_name;
        const ly = sy + Math.max(6, screenR) + 5;
        const textW = ctx.measureText(label).width;
        const padX = emphasized ? 8 : 16;
        const padY = emphasized ? 4 : 9;
        const box = {
          x0: sx - textW * 0.5 - padX,
          x1: sx + textW * 0.5 + padX,
          y0: ly - padY * 0.5,
          y1: ly + fontPx + padY
        };
        let overlaps = false;
        if (!emphasized) {
          for (let k = 0; k < placedBoxes.length; k++) {
            const b = placedBoxes[k];
            if (box.x0 < b.x1 && box.x1 > b.x0 && box.y0 < b.y1 && box.y1 > b.y0) {
              overlaps = true;
              break;
            }
          }
          if (!overlaps) {
            const pillX0 = sx - textW * 0.5 - 6;
            const pillX1 = sx + textW * 0.5 + 6;
            const pillY0 = ly - 2;
            const pillY1 = ly + fontPx + 3;
            for (let k = 0; k < sphereBlockers.length; k++) {
              const sb = sphereBlockers[k];
              if (sb.n === n) continue;
              const sr = sb.screenR + 2;
              if (sb.sx + sr > pillX0 && sb.sx - sr < pillX1 && sb.sy + sr > pillY0 && sb.sy - sr < pillY1) {
                overlaps = true;
                break;
              }
            }
          }
        }
        if (overlaps) continue;
        placedBoxes.push(box);

        const pillX = sx - textW * 0.5 - 6;
        const pillY = ly - 2;
        const pillW = textW + 12;
        const pillH = fontPx + 5;
        ctx.globalAlpha = (emphasized ? 0.94 : 0.82) * depthFade;
        ctx.fillStyle = dark ? "rgba(13, 15, 20, 0.88)" : "rgba(255, 255, 255, 0.90)";
        ctx.strokeStyle = emphasized
          ? (dark ? "rgba(96, 165, 250, 0.55)" : "rgba(37, 99, 235, 0.42)")
          : (dark ? "rgba(255, 255, 255, 0.09)" : "rgba(24, 25, 27, 0.10)");
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.roundRect(pillX, pillY, pillW, pillH, 5);
        ctx.fill();
        ctx.stroke();

        ctx.globalAlpha = (emphasized || n.energy > 0.2 ? 0.98 : 0.92) * depthFade;
        ctx.fillStyle = isReplaySpotlight
          ? (dark ? "#93c5fd" : "#0071e3")
          : (dark ? "rgba(236, 238, 243, 0.96)" : "rgba(24, 25, 27, 0.92)");
        ctx.fillText(label, sx, ly);
      }
      ctx.globalAlpha = 1.0;
      ctx.restore();
    }
  };

  function showWebglFallback() {
    const wf = $("webglFallback");
    if (wf) {
      wf.textContent = t().webglFallback;
      wf.hidden = false;
    }
    const c3d = $("cosmosCanvas3d");
    const cLbl = $("cosmosLabelCanvas");
    if (c3d) c3d.classList.remove("active");
    if (cLbl) cLbl.classList.remove("active");
  }

  function initCosmos3D() {
    const ok = cosmos3D.init();
    const stage = $("cosmosStage");
    const c3d = $("cosmosCanvas3d");
    const cLbl = $("cosmosLabelCanvas");
    const wf = $("webglFallback");
    if (stage) stage.classList.add("mode-3d");
    if (!ok) {
      state.webglAvailable = false;
      showWebglFallback();
      updateCosmosButtonsText();
      return;
    }
    state.webglAvailable = true;
    if (wf) wf.hidden = true;
    if (c3d) c3d.classList.add("active");
    if (cLbl) cLbl.classList.add("active");
    resizeCosmosCanvas();
    cosmos3D.syncTheme();
    if (_loadedOnce || graphSim.nodes.length > 0) {
      cosmos3D.fitCamera(graphSim.nodes.length, false);
      if (!state.layoutPinned) {
        graphSim.alpha = Math.max(graphSim.alpha, 0.58);
      }
    }
    updateCosmosButtonsText();
    ensureAnimationLoop();
  }

  function drawActiveMap(now) {
    const ts = now || performance.now();
    if (cosmos3D.ready) {
      cosmos3D.render(ts);
    }
  }

  function ensureAnimationLoop() {
    if (graphSim.rafId) return;
    const tick = (now) => {
      if (state.activeTab !== "map") {
        graphSim.rafId = 0;
        return;
      }
      stepGraphPhysics(now);
      drawActiveMap(now);
      graphSim.rafId = requestAnimationFrame(tick);
    };
    graphSim.rafId = requestAnimationFrame(tick);
  }
