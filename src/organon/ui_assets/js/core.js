  const I18N = {
    zh: {
      tabFlow: "实时回路",
      tabMap: "知识地图",
      tabDistill: "向上蒸馏",
      savingsFmt: (actKB, totKB, pct) => `加载 ${actKB} KB / 全库 ${totKB} KB（省流 ${pct}%）`,
      recentTurns: "最近激活：",
      previewBadge: "当前仓库示例预览",
      step1: "1. AI 当前读取",
      step2: "2. Organon 自动联想唤醒",
      step3: "3. 强制零 Token 门禁",
      linesRead: (n) => `读取 ${n} 行`,
      coUsed: (n) => n > 1 ? `共用 ${n} 次` : "赫布共激活",
      explicitTag: "显式强绑定",
      innateTag: "结构引用",
      pitfallMatch: "命中历史坑",
      shieldPrefix: "免疫护盾：",
      noRecalled: "暂无横向关联叶子（随着共同激活会自动生长）",
      noGates: "未探测到仓库静态门禁脚本",
      gatePassed: "强制执行 · 建造者 != 验收者",
      searchPh: "搜索星图节点...",
      cosmosHint: "拖拽星体牵引弹簧星簇 · 滚轮缩放 · 单击放电聚焦 · 双击阅读切片",
      cosmosHint3d: "左键旋转 · 右键平移 · 滚轮缩放 · 单击放电",
      layoutGalaxy: "🌌 星云",
      layoutStrata: "🧬 皮层",
      strataTop: "规则与免疫层 · Rules & Shields",
      strataMid: "知识与技能层 · Docs & Skills",
      strataBase: "记忆与工具层 · Memory & MCP",
      lblAutoRotate: "3D 自动缓旋",
      webglFallback: "当前浏览器未开启 WebGL，无法渲染 3D 知识地图；你仍可通过左侧目录或 ⌘K 浏览节点。",
      grpAll: "全部星系",
      colDocs: "文档",
      colRules: "规则",
      colSkills: "技能",
      colShields: "免疫护盾",
      colMem: "记忆与MCP",
      timelapseIdle: "🪄 延时生长",
      timelapseRun: (pct) => `🪄 生长中 ${pct}%`,
      repoFocusOn: "🎯 当前项目",
      repoFocusOff: "🌌 全部星域",
      replayAllSess: "全部 Agent",
      bindAntibodyBtn: "🛡️ 固化抗体",
      copyFixBtn: "📋 复制提示",
      antibodyToast: "已将该复盘固化为永久免疫抗体",
      copiedFixToast: "已复制门禁加固提示词，可直接粘贴给 Agent",
      replayIdle: "⚡ 回放放电",
      replayActive: (cur, tot) => tot > 0 ? `⚡ 回放 ${cur}/${tot}` : "⚡ 回放放电",
      replayWinAll: "全部",
      replayPlay: "▶ 播放",
      replayPause: "⏸ 暂停",
      replayLoading: "正在加载真实激活轨迹...",
      replayEmpty: (m) => m > 0 ? `最近 ${m >= 60 ? (m / 60) + " 小时" : m + " 分钟"} 暂无真实激活记录` : "暂无已记录的真实激活事件（Agent 调用 organon_activate 后自动记录）",
      replaySwitchAll: (n) => `查看全部历史 (${n})`,
      replayRecalled: (r, s) => s > 0 ? `+${r} 突触 · 🛡️${s}` : `+${r} 突触`,
      replayDone: "回放完毕",
      lblCenter: "中心引力",
      lblRepel: "星体斥力",
      lblDist: "突触距离",
      readSlice: "📖 阅读切片",
      fadingLeft: (d) => `剩 ${d} 天遗忘`,
      linksCount: (d, co, act = 0) => [act > 0 ? `累计使用 ${act} 次` : "", `${d} 条突触`, co > 0 ? `共激活 ${co} 次` : ""].filter(Boolean).join(" · "),
      fltAll: (n) => `全部 (${n})`,
      fltActive: (n) => `活跃星团 (${n})`,
      fltFading: (n) => `即将衰减 (${n})`,
      fltOrphan: (n) => `外围孤星 (${n})`,
      sleepPrune: "睡眠清理",
      prunedToast: (s, o, ap = 0) => ap > 0
        ? `睡眠巩固完成：自动固化 ${ap} 对高频突触，清理 ${s} 条过期/孤立突触（死链接 ${o} 条）`
        : `睡眠清理完成：移除 ${s} 条过期/孤立突触（其中死链接 ${o} 条）`,
      ladderTitle: "五阶向上蒸馏阶梯",
      l5Title: "5. 跨层逻辑推理能力",
      l5Sub: (r) => `${r} 个分权岗位协同`,
      l4Title: "4. 思维模式与免疫",
      l4Sub: (rl, sh) => `${rl} 份规则 · ${sh} 道免疫护盾`,
      l3Title: "3. 技能与自动化门禁",
      l3Sub: (sk, gd) => `${sk} 个技能 · ${gd} 篇已配门禁`,
      l2Title: "2. 沉淀知识文档",
      l2Sub: (dc) => `${dc} 篇活跃文档与复盘`,
      l1Title: "1. 原始对话与纠错流 (AMH Stream)",
      promoHeader: "高频赫布共激活晋升候选",
      promoRuleHint: (co, s) => `满 ${co} 次且跨 ${s} 会话自动固化`,
      promoEmpty: "暂无待晋升的赫布突触对（日常共同激活 ≥ 2 次后自动浮现）",
      promoProgress: (co, minCo, s, minS) => `共激活 ${co}/${minCo} 次 · ${s}/${minS} 会话`,
      promoHubOnly: "全局入口 · 仅手动固化",
      autoPromotedHeader: (n) => `✨ 已自动固化 · ${n}`,
      sessionsCount: (n) => `${n} 会话`,
      undoPromoteBtn: "撤销",
      undonePromoteToast: "已撤销固化并解绑该突触",
      coFired: (n) => `共激活 ${n} 次`,
      promoteBtn: "晋升固化",
      promotedToast: "已晋升固化为永久显式突触",
      edgeKindExplicit: "永久",
      edgeKindHebbian: "共激活",
      edgeKindAntibody: "护盾",
      edgeKindInnate: "引用",
      retroTitle: (n) => `裸奔复盘预警 · ${n}`,
      retroBar: (g, u) => `${g} 篇已配门禁 / ${u} 篇缺少门禁脚本`,
      missingGate: "缺少自动化门禁脚本",
      allGuarded: "所有复盘均已绑定自动化检查脚本！",
      sopTitle: "社会分权与门禁契约 (builder != verifier)",
      sopBuilderSub: "L4-L5 编码",
      sopGateTitle: "零 Token 门禁",
      sopVerifierSub: "独立验收",
      sopAuditorSub: "发布把关",
      sleepCaption: "无人值守契约：遇 L1-L3 战略与架构歧义立即停机上报人类拍板",
      openInFlow: "放入实时回路",
      themeLabels: { auto: "◐ 自动", light: "☀️ 浅色", dark: "🌙 深色" },
      dirBtn: "☰ 目录",
      dirTitle: "目录索引",
      scopeRepo: "本仓",
      scopeGlobal: "全局常驻",
      scopeMount: "外部挂载",
      scopeShield: "护盾",
      scopeRepoGrp: (n) => `本仓 (${n})`,
      scopeGlobalGrp: (n) => `全局常驻 (${n})`,
      scopeMountGrp: (n) => `外部挂载 (${n})`,
      abGroupTitle: (n) => `现役免疫抗体 (${n})`,
      retroShieldsGrp: (n) => `复盘护盾 (${n})`,
      dirEmpty: "当前筛选下暂无条目",
      flowTimelineTitle: "实时事件流",
      flowAllSessions: "全部会话",
      flowAllKinds: "全部类型",
      flowLocateMap: "⌖ 在星图定位",
      flowOpenFull: "📖 展开全文",
      flowSliceTitle: "3. 内容切片预览与仓库门禁",
      flowSliceLoading: "正在读取内容切片预览...",
      flowSliceUnavailable: "该文档当前不在本地工作区路径中（可能来自临时工作树或已归档），当前仅保留事件遥测摘要。",
      flowNoEvents: "暂无匹配的实时事件",
      retroHealthyBadge: "✓ 状态健康",
      retroWarnBadge: (n) => `! ${n} 篇待加固`,
      retroNoneHealthy: "当前视图无未守护复盘 · 状态健康",
      antibodiesTitle: (n) => `🛡️ 现役免疫护盾清单 · ${n}`,
      antibodiesViewMap: "星图查看护盾",
      antibodiesEmpty: "暂无已固化的免疫抗体",
      inspectBtn: "查看",
      unbindBtn: "解绑",
      unboundToast: "已解绑该免疫抗体",
      amhTitle: (n) => `🔄 AMH 跨 AI 纠错流 · ${n}`,
      amhOnline: "桥接在线",
      amhOffline: "未连接",
      amhEmpty: "暂无待蒸馏的 AMH 纠错记录",
      skipToMain: "跳转到主内容",
      navMain: "主导航",
      ariaWsSelect: "切换工作区",
      ariaLangBtn: "切换语言",
      ariaThemeBtn: "切换主题",
      ariaFlowAside: "实时事件流",
      ariaFlowSess: "按会话筛选",
      ariaFlowKind: "按事件类型筛选",
      ariaSidebar: "目录索引",
      ariaSidebarClose: "收起目录",
      ariaDirToggle: "展开或收起目录",
      ariaMapSearch: "搜索星图节点",
      ariaFitBtn: "重置视角",
      ariaForcesBtn: "物理参数设置",
      ariaStarClose: "关闭节点详情",
      ariaStarFire: "触发节点脉冲放电",
      ariaReplayPlay: "播放回放",
      ariaReplayPause: "暂停回放",
      ariaReplaySlider: "回放时间轴",
      ariaReplayClose: "关闭回放",
      ariaReplaySess: "按会话筛选回放",
      ariaReplaySpeed: "切换回放倍速",
      ariaReplayRestart: "重新开始回放",
      ariaDrawerClose: "关闭文档抽屉",
      ariaDismissBanner: "关闭提示",
      sseLive: "实时",
      sseOffline: "离线",
      sseLiveTitle: "实时事件流已连接",
      sseOfflineTitle: "实时事件流已断开，点击重连",
      sseReconnect: "重连",
      sseLiveAnnounce: "实时连接已恢复",
      sseOfflineAnnounce: "实时连接已断开",
      loadingSnapshot: "正在加载快照...",
      snapshotErr: (msg) => `加载工作区快照失败：${msg}`,
      retryBtn: "重试",
      replayErr: (msg) => `加载回放失败：${msg}`,
      jumpFlowErr: (msg) => `跳转实时回路失败：${msg}`,
      mutationErr: (msg) => `操作失败：${msg}`,
      clipboardErr: "无法写入剪贴板，请检查浏览器权限",
      resetFiltersBtn: "重置筛选",
      confirmBtn: "确认",
      cancelBtn: "取消",
      confirmPrune: "确认清理",
      confirmUnbind: "确认解绑",
      confirmUndo: "确认撤销",
      pinLayoutOff: "📌 固定",
      pinLayoutOn: "📌 已固定",
      ariaPinLayout: "固定或解锁节点布局",
      pinLayoutToastOn: "布局已固定，新事件脉冲将在静止星图上播放",
      pinLayoutToastOff: "布局已解锁",
      pathBtnIdle: "🔗 寻路",
      pathBtnArmed: "🔗 点击目标星体…",
      pathBtnClear: "清除路径",
      pathNotFound: "两个节点之间暂无连通突触路径",
      pathFoundToast: (hops) => `已找到 ${hops} 跳最短突触路径`,
      pathChainLabel: (hops) => `最短路径 · ${hops} 跳`,
      ariaEgoToggle: "孤立显示邻域子图",
      ariaPathBtn: "查找两节点间最短突触路径",
      retroFixPrompt: (uri) => `请阅读复盘 ${uri}，为其中根因补充一个自动化 0-Token 门禁检查或单元测试，并在复盘文档中标注 Guard 字段。`
    },
    en: {
      tabFlow: "Live Flow",
      tabMap: "Knowledge Map",
      tabDistill: "Distill",
      savingsFmt: (actKB, totKB, pct) => `Loaded ${actKB} KB of ${totKB} KB (-${pct}% Context Saved)`,
      recentTurns: "Recent:",
      previewBadge: "Repo Preview",
      step1: "1. Agent Reading Now",
      step2: "2. Auto-Recalled by Organon",
      step3: "3. Mandatory 0-Token Gate",
      linesRead: (n) => `${n} lines read`,
      coUsed: (n) => n > 1 ? `Co-used ${n}x` : "Hebbian",
      explicitTag: "Explicit Link",
      innateTag: "Innate Ref",
      pitfallMatch: "Pitfall Match",
      shieldPrefix: "Immune Shield: ",
      noRecalled: "No lateral synapses yet (links grow automatically as leaves co-activate)",
      noGates: "No static gate scripts detected in repo",
      gatePassed: "Mandatory Check · builder != verifier",
      searchPh: "Search star nodes...",
      cosmosHint: "Drag stars to stretch clusters · Scroll to zoom · Click to discharge · Double-click to read",
      cosmosHint3d: "Orbit · Right-drag pan · Scroll zoom · Click discharge",
      layoutGalaxy: "🌌 Galaxy",
      layoutStrata: "🧬 Strata",
      strataTop: "Rules & Immune Shields",
      strataMid: "Docs & Skills Cortex",
      strataBase: "Memory & MCP Substrate",
      lblAutoRotate: "3D Auto-Orbit",
      webglFallback: "WebGL is unavailable in this browser; 3D Knowledge Map cannot render. You can still browse nodes via the directory or ⌘K.",
      grpAll: "All Stars",
      colDocs: "Docs",
      colRules: "Rules",
      colSkills: "Skills",
      colShields: "Shields",
      colMem: "Memory & MCP",
      timelapseIdle: "🪄 Timelapse",
      timelapseRun: (pct) => `🪄 Growing ${pct}%`,
      repoFocusOn: "🎯 Repo Focus",
      repoFocusOff: "🌌 Full Vault",
      replayAllSess: "All Agents",
      bindAntibodyBtn: "🛡️ Bind Antibody",
      copyFixBtn: "📋 Copy Prompt",
      antibodyToast: "Registered as a persistent immune antibody",
      copiedFixToast: "Copied gate-hardening prompt to clipboard",
      replayIdle: "⚡ Replay Firing",
      replayActive: (cur, tot) => tot > 0 ? `⚡ Replay ${cur}/${tot}` : "⚡ Replay Firing",
      replayWinAll: "All",
      replayPlay: "▶ Play",
      replayPause: "⏸ Pause",
      replayLoading: "Loading real activation timeline...",
      replayEmpty: (m) => m > 0 ? `No real activations recorded in the last ${m >= 60 ? (m / 60) + "h" : m + "m"}` : "No recorded activations yet (captured automatically when agents call organon_activate)",
      replaySwitchAll: (n) => `Show all history (${n})`,
      replayRecalled: (r, s) => s > 0 ? `+${r} recalled · 🛡️${s}` : `+${r} recalled`,
      replayDone: "Replay finished",
      lblCenter: "Center Gravity",
      lblRepel: "Repel Force",
      lblDist: "Synapse Dist",
      readSlice: "📖 Read Slice",
      fadingLeft: (d) => `Fading: ${d}d left`,
      linksCount: (d, co, act = 0) => [act > 0 ? `${act}x activated` : "", `${d} synapses`, co > 0 ? `${co}x co-fired` : ""].filter(Boolean).join(" · "),
      fltAll: (n) => `All (${n})`,
      fltActive: (n) => `Active (${n})`,
      fltFading: (n) => `Fading Soon (${n})`,
      fltOrphan: (n) => `Orphans (${n})`,
      sleepPrune: "Sleep Prune",
      prunedToast: (s, o, ap = 0) => ap > 0
        ? `Sleep consolidation: auto-promoted ${ap} pair(s), pruned ${s} stale/orphan edge(s) (${o} orphans)`
        : `Sleep prune complete: removed ${s} stale/orphan edge(s) (${o} orphans)`,
      ladderTitle: "Upward Distillation Ladder",
      l5Title: "5. Cross-Layer Reasoning",
      l5Sub: (r) => `${r} specialized roles`,
      l4Title: "4. Mental Models",
      l4Sub: (rl, sh) => `${rl} rules · ${sh} shields`,
      l3Title: "3. Skills & Gates",
      l3Sub: (sk, gd) => `${sk} skills · ${gd} guarded`,
      l2Title: "2. Knowledge",
      l2Sub: (dc) => `${dc} active docs & retros`,
      l1Title: "1. Raw Turns (AMH Stream)",
      promoHeader: "Hebbian Promotion Candidates",
      promoRuleHint: (co, s) => `Auto-promotes at ${co}x across ${s} sessions`,
      promoEmpty: "No recurring Hebbian pairs awaiting promotion yet",
      promoProgress: (co, minCo, s, minS) => `${co}/${minCo}x · ${s}/${minS} sessions`,
      promoHubOnly: "Global hub · manual only",
      autoPromotedHeader: (n) => `✨ Auto-Promoted · ${n}`,
      sessionsCount: (n) => `${n} sessions`,
      undoPromoteBtn: "Undo",
      undonePromoteToast: "Undid promotion and unbound synapse",
      coFired: (n) => `${n}x co-fired`,
      promoteBtn: "Promote",
      promotedToast: "Promoted to permanent explicit synapse",
      edgeKindExplicit: "Pinned",
      edgeKindHebbian: "Hebbian",
      edgeKindAntibody: "Shield",
      edgeKindInnate: "Ref",
      retroTitle: (n) => `Unguarded Retros · ${n}`,
      retroBar: (g, u) => `${g} Guarded / ${u} Exposed`,
      missingGate: "Missing gate script",
      allGuarded: "All discovered retros have automated guard scripts!",
      sopTitle: "Separation of Powers (builder != verifier)",
      sopBuilderSub: "L4-L5 Build",
      sopGateTitle: "0-Token Gate",
      sopVerifierSub: "Independent",
      sopAuditorSub: "Sign-off",
      sleepCaption: "Sleep Policy: Halt on L1-L3 strategic ambiguity",
      openInFlow: "Open in Live Flow",
      themeLabels: { auto: "◐ Auto", light: "☀️ Light", dark: "🌙 Dark" },
      dirBtn: "☰ Index",
      dirTitle: "Directory",
      scopeRepo: "Repo",
      scopeGlobal: "Global",
      scopeMount: "Mount",
      scopeShield: "Shield",
      scopeRepoGrp: (n) => `Repo Local (${n})`,
      scopeGlobalGrp: (n) => `Global Always-On (${n})`,
      scopeMountGrp: (n) => `External Mounts (${n})`,
      abGroupTitle: (n) => `Active Immune Antibodies (${n})`,
      retroShieldsGrp: (n) => `Retro Shields (${n})`,
      dirEmpty: "No matching items in current filter",
      flowTimelineTitle: "Live Trace Stream",
      flowAllSessions: "All Sessions",
      flowAllKinds: "All Kinds",
      flowLocateMap: "⌖ Locate in Map",
      flowOpenFull: "📖 Open Full Drawer",
      flowSliceTitle: "3. Slice Preview & Repo Gates",
      flowSliceLoading: "Loading content slice preview...",
      flowSliceUnavailable: "Document not found under current workspace path (may belong to an archived/cleaned worktree); telemetry summary preserved.",
      flowNoEvents: "No matching live trace events",
      retroHealthyBadge: "✓ Healthy",
      retroWarnBadge: (n) => `! ${n} Exposed`,
      retroNoneHealthy: "No unguarded retros in current view · Healthy",
      antibodiesTitle: (n) => `🛡️ Active Immune Antibodies · ${n}`,
      antibodiesViewMap: "View in Map",
      antibodiesEmpty: "No persisted immune antibodies yet",
      inspectBtn: "Inspect",
      unbindBtn: "Unbind",
      unboundToast: "Unbound immune antibody",
      amhTitle: (n) => `🔄 AMH Corrections Stream · ${n}`,
      amhOnline: "Bridge Online",
      amhOffline: "Offline",
      amhEmpty: "No AMH corrections waiting for distillation",
      skipToMain: "Skip to main content",
      navMain: "Primary navigation",
      ariaWsSelect: "Switch workspace",
      ariaLangBtn: "Switch language",
      ariaThemeBtn: "Switch theme",
      ariaFlowAside: "Live trace stream",
      ariaFlowSess: "Filter by session",
      ariaFlowKind: "Filter by event kind",
      ariaSidebar: "Directory index",
      ariaSidebarClose: "Collapse directory",
      ariaDirToggle: "Toggle directory",
      ariaMapSearch: "Search knowledge map nodes",
      ariaFitBtn: "Reset camera",
      ariaForcesBtn: "Physics force settings",
      ariaStarClose: "Close node details",
      ariaStarFire: "Trigger node discharge pulse",
      ariaReplayPlay: "Play telemetry replay",
      ariaReplayPause: "Pause telemetry replay",
      ariaReplaySlider: "Replay timeline scrubber",
      ariaReplayClose: "Close replay",
      ariaReplaySess: "Filter replay by session",
      ariaReplaySpeed: "Change replay speed",
      ariaReplayRestart: "Restart replay",
      ariaDrawerClose: "Close document drawer",
      ariaDismissBanner: "Dismiss alert",
      sseLive: "Live",
      sseOffline: "Offline",
      sseLiveTitle: "Live event stream connected",
      sseOfflineTitle: "Live event stream disconnected; click Reconnect",
      sseReconnect: "Reconnect",
      sseLiveAnnounce: "Live connection restored",
      sseOfflineAnnounce: "Live connection disconnected",
      loadingSnapshot: "Loading snapshot...",
      snapshotErr: (msg) => `Failed to load workspace snapshot: ${msg}`,
      retryBtn: "Retry",
      replayErr: (msg) => `Failed to load replay: ${msg}`,
      jumpFlowErr: (msg) => `Failed to open in Live Flow: ${msg}`,
      mutationErr: (msg) => `Action failed: ${msg}`,
      clipboardErr: "Could not copy to clipboard; check browser permissions",
      resetFiltersBtn: "Reset filters",
      confirmBtn: "Confirm",
      cancelBtn: "Cancel",
      confirmPrune: "Confirm Prune",
      confirmUnbind: "Confirm Unbind",
      confirmUndo: "Confirm Undo",
      pinLayoutOff: "📌 Pin",
      pinLayoutOn: "📌 Pinned",
      ariaPinLayout: "Pin or unpin node layout",
      pinLayoutToastOn: "Layout pinned; live pulses play over a stationary map",
      pinLayoutToastOff: "Layout unpinned",
      pathBtnIdle: "🔗 Path",
      pathBtnArmed: "🔗 Click target…",
      pathBtnClear: "Clear path",
      pathNotFound: "No connected synapse path between these nodes",
      pathFoundToast: (hops) => `Found ${hops}-hop shortest synapse path`,
      pathChainLabel: (hops) => `Shortest path · ${hops} hops`,
      ariaEgoToggle: "Isolate ego neighborhood subgraph",
      ariaPathBtn: "Find shortest synapse path",
      retroFixPrompt: (uri) => `Please read retrospective ${uri}, add an automated 0-token gate check or unit test for its root cause, and record the Guard field in the retro document.`
    }
  };

  let state = {
    lang: localStorage.getItem("orgn_lang") || "zh",
    themePref: localStorage.getItem("orgn_theme") || "auto",
    activeTab: "map",
    map3dLayout: localStorage.getItem("orgn_map_3d_layout") || "galaxy",
    autoRotate3d: localStorage.getItem("orgn_map_3d_rotate") === "1",
    layoutPinned: localStorage.getItem("orgn_layout_pinned") === "1",
    webglAvailable: true,
    snapshot: null,
    activeFlow: null,
    selectedMapUri: "",
    hoveredMapUri: "",
    egoHop: 0,
    pathSourceUri: "",
    pathHighlightUris: new Set(),
    pathHighlightEdges: new Set(),
    pathChain: [],
    mapFilter: "all",
    branchGroup: "all",
    mapQuery: "",
    drawerUri: "",
    currentRoot: new URLSearchParams(window.location.search).get("root") || "",
    repoFocus: true,
    sidebarOpen: false,
    sidebarUserPinned: null,
    flowSessionFilter: "",
    flowKindFilter: "",
    distillLadderTier: 0,
    drawerRawText: "",
    slicePreviewCache: {},
    lastLiveTs: 0
  };

  const $ = (id) => document.getElementById(id);
  const t = () => I18N[state.lang] || I18N.zh;

  function esc(str) {
    return (str == null ? "" : String(str))
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(msg, kind = "info") {
    const el = $("toast");
    el.textContent = msg;
    el.classList.toggle("toast-error", kind === "error");
    el.classList.add("show");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => el.classList.remove("show"), 3200);
  }

  async function apiRequest(url, options = {}) {
    let res;
    try {
      res = await fetch(url, options);
    } catch (netErr) {
      const err = new Error(netErr && netErr.message ? netErr.message : "Network error");
      err.status = 0;
      throw err;
    }
    const ct = (res.headers && res.headers.get("content-type")) || "";
    let data = null;
    try {
      if (ct.includes("application/json")) {
        data = await res.json();
      } else {
        const txt = await res.text();
        try { data = JSON.parse(txt); } catch (_) { data = { raw: txt }; }
      }
    } catch (_) {
      data = null;
    }
    if (!res.ok) {
      const detail = (data && (data.error || data.detail || data.message)) || `HTTP ${res.status}`;
      const err = new Error(String(detail));
      err.status = res.status;
      err.payload = data;
      throw err;
    }
    return data;
  }

  let _bannerRetryHandler = null;
  function showStatusBanner(msg, { isError = true, onRetry = null } = {}) {
    const banner = $("statusBanner");
    if (!banner) return;
    $("statusBannerMsg").textContent = msg;
    banner.classList.toggle("error", isError);
    banner.classList.add("open");
    _bannerRetryHandler = onRetry;
    const retryBtn = $("statusBannerRetryBtn");
    if (retryBtn) {
      retryBtn.textContent = t().retryBtn;
      retryBtn.style.display = onRetry ? "" : "none";
    }
  }
  function hideStatusBanner() {
    const banner = $("statusBanner");
    if (banner) banner.classList.remove("open");
    _bannerRetryHandler = null;
  }
  $("statusBannerRetryBtn").addEventListener("click", () => {
    if (typeof _bannerRetryHandler === "function") _bannerRetryHandler();
  });
  $("statusBannerDismissBtn").addEventListener("click", hideStatusBanner);

  let _sseOnline = true;
  function setSseStatus(online, announce = true) {
    const prev = _sseOnline;
    _sseOnline = Boolean(online);
    const tr = t();
    const dot = $("sseDot");
    const badge = $("sseBadge");
    const lbl = $("sseBadgeLabel");
    const recBtn = $("sseReconnectBtn");
    if (dot) dot.classList.toggle("offline", !_sseOnline);
    if (badge) {
      badge.classList.toggle("offline", !_sseOnline);
      badge.title = _sseOnline ? tr.sseLiveTitle : tr.sseOfflineTitle;
    }
    if (lbl) lbl.textContent = _sseOnline ? tr.sseLive : tr.sseOffline;
    if (recBtn) {
      recBtn.textContent = tr.sseReconnect;
      recBtn.hidden = _sseOnline;
    }
    if (announce && prev !== _sseOnline) {
      const liveEl = $("sseLiveRegion");
      if (liveEl) liveEl.textContent = _sseOnline ? tr.sseLiveAnnounce : tr.sseOfflineAnnounce;
    }
  }

  async function runGuardedMutation(btn, fn) {
    if (!btn || btn.dataset.busy === "1") return;
    btn.dataset.busy = "1";
    btn.disabled = true;
    btn.setAttribute("aria-busy", "true");
    btn.classList.add("is-busy");
    try {
      await fn();
    } catch (err) {
      showToast(t().mutationErr(err && err.message ? err.message : String(err)), "error");
    } finally {
      btn.dataset.busy = "0";
      btn.disabled = false;
      btn.removeAttribute("aria-busy");
      btn.classList.remove("is-busy");
    }
  }

  let _activeConfirmCleanup = null;
  function armInlineConfirm(btn, { confirmLabel, cancelLabel, onConfirm }) {
    if (!btn || btn.dataset.busy === "1") return;
    if (typeof _activeConfirmCleanup === "function") _activeConfirmCleanup();

    const tr = t();
    const group = document.createElement("span");
    group.className = "inline-confirm-group";
    const yesBtn = document.createElement("button");
    yesBtn.type = "button";
    yesBtn.className = "inline-confirm-yes";
    yesBtn.textContent = confirmLabel || tr.confirmBtn;
    const noBtn = document.createElement("button");
    noBtn.type = "button";
    noBtn.className = "inline-confirm-no";
    noBtn.textContent = cancelLabel || tr.cancelBtn;
    group.appendChild(yesBtn);
    group.appendChild(noBtn);

    const prevDisplay = btn.style.display;
    btn.style.display = "none";
    btn.insertAdjacentElement("afterend", group);

    let timer = null;
    const cleanup = (restoreFocus = false) => {
      clearTimeout(timer);
      document.removeEventListener("keydown", onEsc);
      if (group.isConnected) group.remove();
      btn.style.display = prevDisplay;
      if (_activeConfirmCleanup === cleanup) _activeConfirmCleanup = null;
      if (restoreFocus && btn.isConnected) btn.focus();
    };
    const onEsc = (ev) => {
      if (ev.key === "Escape") {
        ev.preventDefault();
        cleanup(true);
      }
    };
    _activeConfirmCleanup = cleanup;
    document.addEventListener("keydown", onEsc);
    timer = setTimeout(() => cleanup(false), 6000);

    noBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      cleanup(true);
    });
    yesBtn.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      clearTimeout(timer);
      document.removeEventListener("keydown", onEsc);
      yesBtn.disabled = true;
      noBtn.disabled = true;
      yesBtn.setAttribute("aria-busy", "true");
      yesBtn.classList.add("is-busy");
      try {
        await onConfirm();
      } catch (err) {
        showToast(t().mutationErr(err && err.message ? err.message : String(err)), "error");
      } finally {
        cleanup(false);
      }
    });
    yesBtn.focus();
  }

  function syncHtmlLang() {
    document.documentElement.lang = state.lang === "en" ? "en" : "zh-CN";
  }

  function isDarkTheme() {
    return document.documentElement.getAttribute("data-theme") === "dark";
  }

  /* Theme & Language */
  function applyTheme() {
    const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    const effective = state.themePref === "auto" ? (prefersDark ? "dark" : "light") : state.themePref;
    document.documentElement.setAttribute("data-theme", effective);
    const themeIco = state.themePref === "dark" ? "moon" : (state.themePref === "light" ? "sun" : "contrast");
    setIconBtn($("themeBtn"), themeIco, t().themeLabels[state.themePref], 13.5);
    if (typeof cosmos3D !== "undefined" && cosmos3D.ready) {
      cosmos3D.syncTheme();
    }
  }
  if (window.matchMedia) {
    window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
      if (state.themePref === "auto") applyTheme();
    });
  }

  $("themeBtn").addEventListener("click", () => {
    const order = ["auto", "light", "dark"];
    state.themePref = order[(order.indexOf(state.themePref) + 1) % order.length];
    localStorage.setItem("orgn_theme", state.themePref);
    applyTheme();
    requestAnimationFrame(redrawActiveConnectors);
  });

  $("langBtn").addEventListener("click", () => {
    state.lang = state.lang === "zh" ? "en" : "zh";
    localStorage.setItem("orgn_lang", state.lang);
    syncHtmlLang();
    renderAll();
  });

  /* Tab Switching */
  function setActiveTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll(".seg-btn").forEach((b) => {
      const isAct = b.dataset.tab === tabName;
      b.classList.toggle("active", isAct);
      b.setAttribute("aria-selected", isAct ? "true" : "false");
      b.setAttribute("tabindex", isAct ? "0" : "-1");
    });
    $("panelFlow").classList.toggle("active", tabName === "flow");
    $("panelMap").classList.toggle("active", tabName === "map");
    $("panelDistill").classList.toggle("active", tabName === "distill");
    $("mainWrap").classList.toggle("map-mode", tabName === "map");
    document.body.classList.toggle("map-viewport-lock", tabName === "map");
    if (tabName === "map") {
      resizeCosmosCanvas();
      graphSim.alpha = Math.max(graphSim.alpha, 0.22);
      ensureAnimationLoop();
    } else {
      requestAnimationFrame(redrawActiveConnectors);
    }
  }

  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => setActiveTab(btn.dataset.tab));
  });
  const mainTablist = $("mainTablist");
  if (mainTablist) {
    mainTablist.addEventListener("keydown", (ev) => {
      const tabs = Array.from(mainTablist.querySelectorAll('[role="tab"]'));
      const curIdx = tabs.indexOf(document.activeElement);
      if (curIdx < 0) return;
      let nextIdx = -1;
      if (ev.key === "ArrowRight") nextIdx = (curIdx + 1) % tabs.length;
      else if (ev.key === "ArrowLeft") nextIdx = (curIdx - 1 + tabs.length) % tabs.length;
      else if (ev.key === "Home") nextIdx = 0;
      else if (ev.key === "End") nextIdx = tabs.length - 1;
      if (nextIdx >= 0) {
        ev.preventDefault();
        const target = tabs[nextIdx];
        setActiveTab(target.dataset.tab);
        target.focus();
      }
    });
  }

  /* Drawer */
  let _drawerOpener = null;
  function getDrawerFocusable() {
    const drawer = $("drawer");
    if (!drawer) return [];
    return Array.from(drawer.querySelectorAll(
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
    )).filter((el) => el.offsetParent !== null);
  }
  function onDrawerKeydown(ev) {
    const drawer = $("drawer");
    if (!drawer || !drawer.classList.contains("open")) return;
    if (ev.key === "Escape") {
      ev.preventDefault();
      closeDrawer();
      return;
    }
    if (ev.key === "Tab") {
      const focusable = getDrawerFocusable();
      if (focusable.length === 0) {
        ev.preventDefault();
        drawer.focus();
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (ev.shiftKey) {
        if (document.activeElement === first || !drawer.contains(document.activeElement)) {
          ev.preventDefault();
          last.focus();
        }
      } else {
        if (document.activeElement === last || !drawer.contains(document.activeElement)) {
          ev.preventDefault();
          first.focus();
        }
      }
    }
  }
  async function openDrawer(uri, rootOverride = "") {
    if (!uri) return;
    _drawerOpener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    state.drawerUri = uri;
    state.drawerRawText = "";
    $("drawerUri").textContent = uri;
    const dBody = $("drawerBody");
    dBody.classList.remove("rich-md");
    dBody.textContent = "Loading...";
    $("drawerBackdrop").classList.add("open");
    $("drawer").classList.add("open");
    document.addEventListener("keydown", onDrawerKeydown);
    requestAnimationFrame(() => {
      const closeBtn = $("drawerCloseBtn");
      if (closeBtn) closeBtn.focus();
      else $("drawer").focus();
    });
    try {
      const rootsToTry = [];
      if (rootOverride) rootsToTry.push(rootOverride);
      if (state.currentRoot && !rootsToTry.includes(state.currentRoot)) rootsToTry.push(state.currentRoot);
      rootsToTry.push("");
      let data = null;
      let lastErr = null;
      for (let i = 0; i < rootsToTry.length; i++) {
        const tryRoot = rootsToTry[i];
        const qRoot = tryRoot ? `&root=${encodeURIComponent(tryRoot)}` : "";
        try {
          const cand = await apiRequest(`/api/inspect?uri=${encodeURIComponent(uri)}${qRoot}`);
          if (cand && cand.rendered) {
            data = cand;
            break;
          }
          data = cand;
        } catch (e) {
          lastErr = e;
        }
      }
      if (!data && lastErr) throw lastErr;
      const raw = (data && (data.rendered || data.error)) || "";
      state.drawerRawText = raw;
      if (raw && typeof renderRichMarkdown === "function") {
        dBody.classList.add("rich-md");
        dBody.innerHTML = renderRichMarkdown(raw);
      } else {
        dBody.textContent = raw;
      }
    } catch (err) {
      dBody.textContent = String(err && err.message ? err.message : err);
    }
  }
  function closeDrawer() {
    $("drawerBackdrop").classList.remove("open");
    $("drawer").classList.remove("open");
    document.removeEventListener("keydown", onDrawerKeydown);
    if (_drawerOpener && _drawerOpener.isConnected) {
      _drawerOpener.focus();
    }
    _drawerOpener = null;
  }
  $("drawerCloseBtn").addEventListener("click", closeDrawer);
  $("drawerBackdrop").addEventListener("click", closeDrawer);
  if ($("drawerCopyBtn")) {
    $("drawerCopyBtn").addEventListener("click", async () => {
      const txt = state.drawerRawText || $("drawerBody")?.textContent || "";
      if (!txt) return;
      try {
        await navigator.clipboard.writeText(txt);
        showToast(state.lang === "en" ? "Copied document content" : "已复制文档内容");
      } catch (_) {
        showToast(t().clipboardErr, "error");
      }
    });
  }

  async function jumpUriToLiveFlow(uri, rootOverride = "") {
    if (!uri) return;
    try {
      const effRoot = rootOverride || state.currentRoot;
      const qRoot = effRoot ? `&root=${encodeURIComponent(effRoot)}` : "";
      const data = await apiRequest(`/api/inspect?uri=${encodeURIComponent(uri)}${qRoot}`);
      if (data && data.flow) {
        state.activeFlow = data.flow;
        closeDrawer();
        setActiveTab("flow");
        renderHeader();
        renderFlow();
      } else {
        showToast(t().jumpFlowErr("No flow data available"), "error");
      }
    } catch (err) {
      showToast(t().jumpFlowErr(err && err.message ? err.message : String(err)), "error");
    }
  }
  $("drawerToFlowBtn").addEventListener("click", () => jumpUriToLiveFlow(state.drawerUri));

  /* Render Header */
  function renderHeader() {
    syncHtmlLang();
    const tr = t();
    $("skipLink").textContent = tr.skipToMain;
    $("mainTablist").setAttribute("aria-label", tr.navMain);
    $("wsSelect").setAttribute("aria-label", tr.ariaWsSelect);
    $("langBtn").setAttribute("aria-label", tr.ariaLangBtn);
    $("themeBtn").setAttribute("aria-label", tr.ariaThemeBtn);
    $("flowTimelineAside").setAttribute("aria-label", tr.ariaFlowAside);
    $("flowSessionFilter").setAttribute("aria-label", tr.ariaFlowSess);
    $("flowKindFilter").setAttribute("aria-label", tr.ariaFlowKind);
    $("mapSidebar").setAttribute("aria-label", tr.ariaSidebar);
    $("sidebarCloseBtn").setAttribute("aria-label", tr.ariaSidebarClose);
    $("dirToggleBtn").setAttribute("aria-label", tr.ariaDirToggle);
    $("mapSearch").setAttribute("aria-label", tr.ariaMapSearch);
    $("fitBtn").setAttribute("aria-label", tr.ariaFitBtn);
    $("pinLayoutBtn").setAttribute("aria-label", tr.ariaPinLayout);
    $("forcesBtn").setAttribute("aria-label", tr.ariaForcesBtn);
    $("ego1Btn").setAttribute("title", tr.ariaEgoToggle);
    $("ego2Btn").setAttribute("title", tr.ariaEgoToggle);
    $("starPathBtn").setAttribute("title", tr.ariaPathBtn);
    $("starCardClose").setAttribute("aria-label", tr.ariaStarClose);
    $("starFireBtn").setAttribute("aria-label", tr.ariaStarFire);
    $("replaySlider").setAttribute("aria-label", tr.ariaReplaySlider);
    $("replayCloseBtn").setAttribute("aria-label", tr.ariaReplayClose);
    $("replaySessionSelect").setAttribute("aria-label", tr.ariaReplaySess);
    $("replaySpeedBtn").setAttribute("aria-label", tr.ariaReplaySpeed);
    $("replayRestartBtn").setAttribute("aria-label", tr.ariaReplayRestart);
    $("drawerCloseBtn").setAttribute("aria-label", tr.ariaDrawerClose);
    $("statusBannerRetryBtn").textContent = tr.retryBtn;
    $("statusBannerDismissBtn").setAttribute("aria-label", tr.ariaDismissBanner);
    setSseStatus(_sseOnline, false);

    $("tabBtnFlow").textContent = tr.tabFlow;
    $("tabBtnMap").textContent = tr.tabMap;
    $("tabBtnDistill").textContent = tr.tabDistill;
    $("drawerToFlowBtn").textContent = tr.openInFlow;
    $("mapSearch").placeholder = tr.searchPh;
    $("cosmosHint").textContent = tr.cosmosHint3d;
    const wf = $("webglFallback");
    if (wf && !wf.hidden) wf.textContent = tr.webglFallback;
    $("lblAutoRotate").textContent = tr.lblAutoRotate;
    $("grpAll").textContent = tr.grpAll;
    $("grpDocs").textContent = tr.colDocs;
    $("grpRules").textContent = tr.colRules;
    $("grpSkills").textContent = tr.colSkills;
    $("grpShields").textContent = tr.colShields;
    $("grpMem").textContent = tr.colMem;
    setIconBtn($("dirToggleBtn"), "menu", tr.dirBtn, 13.5);
    $("dirToggleBtn").classList.toggle("active", state.sidebarOpen);
    setIconBtn($("fitBtn"), "crosshair", "", 14);
    setIconBtn($("forcesBtn"), "sliders", "", 14);
    if ($("lblViewControls")) $("lblViewControls").textContent = state.lang === "en" ? "View & Layout" : "视图与排布";
    if ($("drawerCopyBtn")) setIconBtn($("drawerCopyBtn"), "copy", state.lang === "en" ? "Copy" : "复制", 12.5);
    if ($("cmdkBtn")) $("cmdkBtn").innerHTML = `${uiIcon("search", 13)}<span class="cmdk-kbd">⌘K</span>`;
    $("lblCenterForce").textContent = tr.lblCenter;
    $("lblRepelForce").textContent = tr.lblRepel;
    $("lblLinkDist").textContent = tr.lblDist;
    setIconBtn($("starReadBtn"), "book", tr.readSlice, 13);
    $("starFlowBtn").textContent = tr.openInFlow;
    setIconBtn($("starFireBtn"), "bolt", "", 13);
    updateCosmosButtonsText();
    applyTheme();

    if (!state.snapshot) return;
    const meta = state.snapshot.meta;
    const km = state.snapshot.knowledge_map;
    const cols = km.columns || {};
    const shieldsCnt = Number(km.shields_total != null ? km.shields_total : (cols.shields || []).length);
    $("cntAll").textContent = String(km.counts?.total || 0);
    $("cntDocs").textContent = String((cols.docs || []).length);
    $("cntRules").textContent = String((cols.rules || []).length);
    $("cntSkills").textContent = String((cols.skills || []).length);
    $("cntShields").textContent = String(shieldsCnt);
    $("cntMem").textContent = String((cols.mem_mcp || []).length);

    const mountNote = meta.mounts > 0 ? ` + ${meta.mounts} mounts` : "";
    $("repoBadge").textContent = `${meta.repo_name}${mountNote} · ${meta.total_leaves} leaves`;

    const flow = state.activeFlow || state.snapshot.live_flow.active;
    if (flow && flow.metrics) {
      const actKB = (flow.metrics.active_bytes / 1024).toFixed(1);
      const totKB = (flow.metrics.total_bytes / 1024).toFixed(0);
      $("savingsText").textContent = tr.savingsFmt(actKB, totKB, flow.metrics.saved_pct);
    } else {
      $("savingsText").textContent = `${(meta.total_vault_bytes / 1024).toFixed(0)} KB`;
    }
  }
