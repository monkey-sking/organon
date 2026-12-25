# Organon (`orgn`)

[English](./README.md) | 简体中文 | [更新日志](./CHANGELOG.md)

面向所有 AI Agent（Antigravity、Claude Code、Codex、Cursor、OpenCode）与 Headless Runner 的**零依赖本地上下文操作系统（`v0.6.0`）**。

把分散的 `mcp://`、`skill://`、`rule://`、`doc://`、`memory://` 收口为 **1 个懒加载 MCP 入口**——**0 第三方依赖、$0 Embedding/LLM 费用、自动关联历史踩坑（`retro*`）防复发、一键瘦身且支持字节级无损回滚**。

```bash
# 30 秒零风险体检（默认只读：修改 0 字节，直接算出你当前每轮浪费了多少 Token）
uv tool install git+https://github.com/monkey-sking/organon.git
orgn slim --root /path/to/your-repo
```

![Organon 知识地图本地控制台](./docs/assets/ui-knowledge-map.png)

---

## 为什么值得信？（竞品对比、适用边界与零风险自证）

往自己的 AI 开发流里插任何一层工具之前，最该问的两个问题是：**跟我现在裸跑或主流开源方案对比，差距到底在哪？** 以及 **凭什么相信它不会悄悄漏掉关键规则，或把我的本地配置改坏？**

### 1. 跟谁对比：赢在哪，以及什么情况**不要**用 Organon

| 对标方案 | 核心路线 | Organon 赢在哪 | 对方赢在哪（坦诚取舍） |
| --- | --- | --- | --- |
| **宿主原生裸跑**<br>*(Claude Code / Cursor / Codex + `CLAUDE.md` + `rg`)* | 原生规则文件 + `rg` + 原生 Tool Search | **跨宿主统一**（一套规则/MCP/记忆通吃 5+ 宿主）；读 spec 时自动浮出关联 `retro*` 历史事故和校验门禁，不用把每条踩坑塞进总规则；内置 `orgn slim` 无损瘦身 | **单宿主小仓库（`<20` 文档、1–2 个 MCP）别装 Organon**，原生文件 + `rg` 更轻更直接 |
| **OpenViking**<br>*(字节火山引擎，AGPL-3.0)* | 重型 Context DB（`viking://` + RAGFS + 向量检索 + LLM 摘要） | **零第三方依赖（`dependencies = []`）、零向量库、$0 Embedding/摘要费**、MIT 协议；原生集成 MCP 懒加载代理 + 角色分权 + `orgn slim` | **零词面重叠的模糊语义改写查询**，向量检索强于 FTS5；OpenViking 也支持 PDF/多模态与分布式存储 |
| **QMD**<br>*(`tobi/qmd`)* | 本地 Markdown 混合检索（SQLite FTS5 + 本地 GGUF Embedding + Rerank） | 统一寻址 **5 大分支**（`skill/rule/mcp/memory/doc`）+ 跨分支突触联想与历史踩坑抗体；无需下载 GGUF 本地模型、零冷启动内存负担 | **只搜个人 Markdown / Obsidian 笔记**时，QMD 的本地向量 + Rerank 语义精度更高 |
| **claude-mem / Mem0 / Letta** | 抓对话 → LLM 压缩记忆 → 向量召回 | **原文无损溯源**（永远返回原始 Markdown/规则的精确行段，不做 LLM 二次改写且 $0 后台压缩费）；被动 `orgn hook recall` 解决 Agent 忘调工具问题 | Organon 专注**读与注意力路由平面**，不从闲聊里自动提炼用户画像（写记忆请搭配 AMH 或直接用 Mem0 / claude-mem） |
| **lazy-mcp / MetaMCP** | 纯 MCP Tool Schema 懒加载代理 / 网关 | 打破**工具与知识孤岛**：单进程同时收口 MCP 代理 + 规则 + 技能 + 文档 + 历史事故，零 Docker/数据库运维 | **企业多租户云端 MCP 网关、团队集中 RBAC 鉴权**请选 MetaMCP |

### 2. 四条可代码验证的安全底线

1. **默认只读零写入**：不加 `--apply` 运行 `orgn slim --root .` 保证修改 **0 字节**（SHA-256 校验通过）。
2. **字节级一键回滚**：每次 `orgn slim --apply` 自动写入 manifest 备份；`orgn slim --restore` 将所有改动过的宿主与仓库配置 **100% SHA-256 字节级还原**。
3. **零依赖且自动脱敏**：纯 Python 3.10+ 标准库（`dependencies = []`），全本地运行、零云端上报，MCP 配置里的 Token 自动脱敏为 `***REDACTED***`。
4. **白盒可审计**：打开 `orgn ui` 的 **Live Flow**，亲眼核对每次对话到底注入了哪几行正文、哪条突触与哪个 `🛡️` 抗体，绝不黑盒改写上下文。

---

## 为什么需要 Organon？（架构设计理念）

> **词源三关**：**Organ**（器官：大脑皮层与免疫系统）· **Organism**（生命体：脊髓反射与睡眠修剪）· **Organization**（社会组织：岗位分工与三权分立），同时致敬亚里士多德方法论总集 *Organon*（工具论）。

把 200 个工具、80 个技能、300 篇文档和 60 KB 历史记忆全塞进系统提示词，等于让大脑 **100% 神经元同时放电**——注意力腐化、规则截断、Token 暴涨、重复踩坑。

而单纯的按需懒加载（`mcp-meta`、`skill-meta`、`docs-meta`）虽然省下了约 90% 的空闲 Token，却会制造**知识孤岛**：Agent 读完某一节规范，并不会自动想起还有哪个门禁脚本在卡这条规则，也不会想起上周刚在同一块代码踩过什么坑。

Organon 把生物**大脑、人体、社会组织**的演化智慧压缩进一个纯 Python 零依赖底座，并集成**无感生命周期 Hooks**、**本地 Web 控制台（`orgn ui`）**与 **`orgn slim` 一键瘦身与无损回滚**，直接替重度老用户卸下历史上下文包袱：

1. **Organ · 大脑与免疫**：树形稀疏激活（`L0 → L1 → L2`）+ **SQLite FTS5 BM25 中英混合检索** + 叶子间先天引用/赫布共激活突触（`⚡`，支持**双时态软退役**）+ 自动从复盘/事故报告（`retro*.md` / `postmortem*.md` / `incident*.md`）生长免疫抗体（`🛡️`）。
2. **Organism · 身体本能、无感 Hooks 与睡眠**：0-Token 脊髓反射门禁自动探测（`gate.sh` / `check-*.py` / `Makefile` / `package.json` / `pyproject.toml` / `Cargo.toml` / `go.mod`）+ **无感生命周期 Hooks**（`orgn tap` 与 `orgn hook recall`）+ `orgn prune` 夜间睡眠修剪过期弱突触（免疫抗体永不遗忘）+ `orgn slim` 自动诊断并收拢臃肿旧配置。
3. **Organization · 社会制度**：内置跨语言通用岗位 `builder` / `verifier` / `auditor` / `investigator`，支持任意仓库用 `.agents/roles.json` 扩展领域岗位，在契约层强制「建造者 ≠ 验收者」的三权分立、按岗位隔离 MCP 工具组与无人值守睡眠策略。

---

## 一、三层整体架构图

```mermaid
flowchart TB
    Host["Agent / Headless Runner (Antigravity · Claude · Codex · Cursor · CI)"]

    subgraph Organization["Organization (社会组织层：岗位与三权分立)"]
        Role["orgn role / organon_role"]
        Contract["Separation of Powers (Builder != Verifier != Auditor)"]
    end

    subgraph Brain["Organ · Brain (大脑皮层：L0/L1/L2 稀疏树 + FTS5 + 横向突触)"]
        Trunk["L0 Tree Trunk (organon_tree) + FTS5 BM25 (中/英)"]
        B1["skill:// (SKILL.md + scripts/references)"]
        B2["doc:// (docs/specs/rfcs/adr + 外部挂载, 屏蔽归档)"]
        B3["rule:// (AGENTS.md / CLAUDE.md / .agents/rules + 挂载)"]
        B4["mcp:// (单入口代理 mcp_tools + mcp_call)"]
        B5["memory:// (BOOTSTRAP、宿主记忆与外部挂载)"]
        Synapse["⚡ Bi-Temporal Synapses (Innate + Hebbian 14d Decay)"]
    end

    subgraph Organism["Organism & Immune (人体生理层：本能、无感采集、免疫与可视化)"]
        Reflex["⚡ Spinal Reflex (0-Token Hooks / Test & Lint Gates)"]
        Tap["🔌 Passive Hooks (orgn tap / orgn hook recall)"]
        Immune["🛡️ Immune Antibodies (retro/postmortem/incident + SQLite)"]
        Prune["🌙 Sleep Consolidation (orgn prune & orgn slim)"]
        UI["🖥️ Local Web UI (orgn ui · SSE 实时流 · 星图 · 真实回放)"]
    end

    Host --> Role
    Role --> Contract
    Role --> Trunk
    Host --> Trunk
    Host -.-> Tap
    Tap --> Synapse
    Trunk --> B1 & B2 & B3 & B4 & B5
    B1 <--> Synapse
    B2 <--> Synapse
    B3 <--> Synapse
    B4 <--> Synapse
    B5 <--> Synapse
    B2 -.-> Immune
    B3 -.-> Immune
    Role --> Reflex
    Synapse --> Prune
    Synapse -.-> UI
```

---

## 二、核心工作流：`L0 → L1 → L2` 与突触/免疫联想

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent / Headless
    participant T as OrganonTree (L0/L1/L2)
    participant S as SynapseGraph (SQLite + FTS5)
    participant I as Immune Scanner (retro/postmortem)

    A->>T: L0 organon_tree(root)
    T-->>A: 5 个分枝计数、挂载源与已持久化突触数
    A->>T: L1 organon_search(query="auth token")
    T->>S: FTS5 BM25 (中英双语) 混合排序
    T-->>A: 仅返回命中叶子的 URI + 1 行摘要
    A->>T: L2 organon_activate(uri, session_id, offset=1)
    T->>S: record_activation + telemetry_events (强化近期共激活赫布边)
    T->>S: spread(uri, content) 计算先天引用 + 赫布衰减权重
    T->>I: scan_retro_antibodies(root, content) 提取历史事故免疫抗体
    T-->>A: 返回单叶分页正文 (<=200行) + [⚡关联突触] + [🛡️免疫抗体]
```

### 四种叶子突触机制

| 类型 | 标识 | 生成方式 | 生命周期 |
| --- | --- | --- | --- |
| **先天结构突触** | `innate` | 自动扫描正文中的 `skill://` / `doc://` / `rule://` URI、文件路径、技能名与领域概念共现 | 实时计算，随源码/文档更新 |
| **赫布共激活突触** | `hebbian` | 同一 `session_id` 在 30 分钟窗口内先后激活两个叶子（通过 `orgn activate` 或无感 `orgn tap`），自动双向强化权重 | 14 天半衰期衰减，弱边由 `orgn prune` 清理 |
| **显式业务突触** | `explicit` | 通过 `orgn synapses A --connect B` 手动焊接或在 Web UI 中一键升格 | 持久保留；`--disconnect` 默认执行双时态软退役（保留 `invalid_at` / `invalid_reason` 审计记录） |
| **免疫抗体突触** | `antibody` | 自动扫描文档目录、顶层 `retro/`/`retros/`/`postmortems/`/`incidents/` 与 `retro` 挂载中的 `retro*` / `postmortem*` / `incident*` 文件，以及 `.agents/antibodies.json` 或 `orgn antibody` 注册 | 永久免疫记忆，睡眠修剪不删（复盘归档或 `--disconnect` 可退役） |

---

## 三、社会组织分工、五层问题边界与无人值守睡眠契约

### 1. 问题的五个层次（自上而下管边界）

- **L1 哲学层**：终极价值与存在判据（不可违背的北极星，永不衰减）
- **L2 思想层**：第一性原理与核心准则（`rule://` 核心宪法与三权分立）
- **L3 战略层**：架构边界、取舍与岗位分工（`role://`、`doc://` 架构规划）
- **L4 战术层**：场景打法、规范章节与防坑（`skill://`、`doc://#section`、`⚡` 突触、`🛡️` 免疫抗体）
- **L5 执行层**：具体工具调用、代码编辑与 0-Token 脊髓反射门禁（`mcp://`、Hooks、静态检查脚本）

> **核心铁律**：执行/战术层角色遇到**思想/战略层分歧时严禁瞎猜或私改**，必须在决策边界停下；**人醒着定方向（L1–L3），人睡着时 AI 在 L4–L5 按契约安全推进（拿不准挂起 `on_ambiguity` / 做错门禁自纠 `on_failure` / 卡住留干净断点 `on_blocked`）**。

### 2. 知识向上蒸馏五阶梯（`orgn distill` 自下而上进化）

```mermaid
flowchart LR
    I["1. 信息 (Raw Turns)"] --> K["2. 知识 (doc:// / retro*)"]
    K -->|"orgn distill 识别未配门禁的复盘"| S["3. 技能 (skill:// / Scripts)"]
    S -->|"高频赫布共激活沉淀"| M["4. 思维模式 (rule:// / 🛡️抗体)"]
    M --> R["5. 跨层逻辑推理能力"]
```

`orgn distill` 同时会扫描 AMH `BOOTSTRAP.md` 中的 `/correction` 纠错记录，提示可升格为持久规则或自动化门禁的候选条目。

### 3. 社会组织三权分立流程

```mermaid
flowchart LR
    U["Task / Issue"] --> B["builder (orgn role builder)"]
    B --> R["Spinal Reflex 0-Token (tests / lint / gate)"]
    R -- "Pass" --> V["verifier (orgn role verifier)"]
    R -- "Fail" --> B
    V --> G["Independent Assertions & Gate"]
    G -- "Pass" --> A["auditor (orgn role auditor)"]
    G -- "Rejected" --> D["investigator (orgn role investigator)"]
    D -. "retro / postmortem 反哺免疫层" .-> AB["🛡️ 新免疫抗体沉淀"]
    AB -.-> B
    A --> H["Human Approval / Release"]
```

内置 4 个跨语言通用岗位（零语言绑定，自动探测仓库的 `Scripts/` 与 `scripts/gate.sh`、`check-*.py`、`pyproject.toml`、`package.json`、`Cargo.toml`、`go.mod`、`Makefile`），并内置按岗位隔离的 MCP 工具组（`mcp_groups`）：

| 通用岗位 | 权力边界 | 说明 |
| --- | --- | --- |
| `builder` | `builder` | 在限定边界内编码；**禁止自签完成**，必须交由 `verifier` 独立验收 |
| `verifier` | `verifier` | 独立运行测试、行为断言与门禁脚本；绝不拿“能编译”当验证通过 |
| `auditor` | `auditor` | 客观审计安全、隐私、依赖、合规与发布就绪度；外部发布须人工拍板 |
| `investigator` | `investigator` | 排查根因、先写失败回归测试，并将结论沉淀为 `postmortem`/`retro` 免疫抗体 |

---

## 四、统一 URI 地址空间

| 分枝前缀 | 自动发现源（跨 AI 宿主通用兼容） | URI 示例 |
| --- | --- | --- |
| `skill://` | `<repo>/.{agents,claude,cursor,codex,gemini}/skills`、`skill` 挂载源、`~/.config/organon/skills`、`~/.config/magpie/library/skills`、`~/.agents/skills`、`~/.gemini/{config/skills,config/plugins/*/skills,antigravity/builtin/skills}`、`~/.claude/{skills,plugins/*/skills}`、`~/.codex/skills`、`~/.cursor/skills`、`~/.codebuddy/skills`、`~/.workbuddy/skills`、`~/.config/opencode/skills`、`~/.dsh/skills`（激活时自动列出附属 `scripts/`、`references/`、`assets/`、`templates/`，支持 250 行 `--offset` 分页） | `skill://code-review` |
| `doc://` | `<repo>/{docs,Docs,doc,documentation,specs,rfcs,adr,adrs,wiki,design}/`、Monorepo `{packages,apps,crates,services}/*/docs/`、顶层 `README*.md`/`ARCHITECTURE.md`/`DESIGN.md`/`CONTRIBUTING.md`/`CHANGELOG.md` 及 `doc`/`retro` 外部挂载（自动跳过 `archive`/`deprecated`/`legacy`，支持 200 行 `--offset` 分页） | `doc://docs/architecture.md#Auth`<br>`doc://mount/vault/arch.md` |
| `rule://` | `<repo>/{AGENTS,CLAUDE,GEMINI,CODEBUDDY,CURSOR}.md`（唯一归属 `rule://` 不与 `doc://` 重复，支持 `#heading` 切片与 200 行封顶）、`.cursorrules`、`.windsurfrules`、`.clinerules`（文件或目录）、`.github/copilot-instructions.md`、`<repo>/.{agents,claude,cursor,windsurf,roo}/rules/*.{md,mdc}`、各宿主全局规则文件与 `~/.{gemini/config,claude,cursor}/rules` 及 `rule` 外部挂载 | `rule://CLAUDE.md#Security`<br>`rule://mount/dsh/policy.md` |
| `mcp://` | `<repo>/.mcp.json`、`<repo>/.cursor/mcp.json`、`~/.config/magpie/library.json`、`~/.config/mcp-meta/servers.json`，以及 Antigravity、Cursor、Claude、CodeBuddy（`.codebuddy/mcp.json` 与 `.codebuddy/.mcp.json`）、WorkBuddy、OpenCode 独立 MCP 配置（自动脱敏 `env`/密钥） | `mcp://github` |
| `memory://` | `~/.ai-memory/BOOTSTRAP.md`（`memory://bootstrap[#L<n>]`）、AMH 跨 AI 纠错流（`memory://amh/corrections`、`memory://amh/correction/<id>`）与瞬时暂存收件箱（`memory://amh/fleeting`、`memory://amh/fleeting/<id>`）、`ai-memory-hub search`（`memory://search/<q>`）、`ai-memory-hub capture recall`（`memory://recall/<q>`）、各宿主原生记忆文件（`~/.claude/projects/*/memory/*.md` 自动按当前 `--root` 仓库加权防串台，以及 WorkBuddy、Cursor、CodeBuddy、Antigravity 的 `memory://host/<host>/...`）及 `memory` 外部挂载 | `memory://bootstrap`<br>`memory://amh/corrections`<br>`memory://amh/fleeting`<br>`memory://recall/auth`<br>`memory://mount/mnemon/hot.md` |

---

## 五、可复跑对照组评测与真实盲测数据

### 1. 同条件对照组评测（零联网、零 API Key，本机一键复跑）

```bash
python3 benchmarks/compare_baselines.py
```

在内置的确定性多宿主测试仓库（**94 个活跃叶子**：40 篇工程规范、8 篇 `retro-*.md` 历史事故、24 个技能、膨胀的 `AGENTS.md`、每宿主 12 个直连 MCP、28 KB `MEMORY.md` + **12 篇已废弃 `docs/archive/` 归档**）上，4 种策略同场实测：

| 策略 | 单会话启动 Token | 领域+中文 Top-3 召回 | 自动 `retro` 防坑召回（`🛡️`） | 废弃归档污染 | 无关闲聊 Hook 误触发 | 零词面重叠改写召回 | 额外 API 费用 |
| --- | ---: | :---: | :---: | :---: | :---: | :---: | ---: |
| **A. 全量直塞基线** *（12 MCP + 全量规则/技能/MEMORY）* | ~43,237 | N/A | 0/10 (0%) | 高 | N/A | N/A | $0 |
| **B. 手工精简 + `grep`** *（2 MCP + 原生关键词检索）* | ~3,047 | 10/10 (100%) | 0/10 (0%) | 1/10 | N/A | 1/3 | $0 |
| **C. 纯 MCP 懒加载代理** *（`mcp-meta` / `lazy-mcp` 路线）* | ~28,997 | N/A（仅管 MCP） | 0/10 (0%) | N/A | N/A | N/A | $0 |
| **D. Organon (`orgn`)** | **~994** (-97.7%) | **10/10 (100%)** | **10/10 (100%)** | **0/10** | **0/3 (0%)** | **0/3** *（FTS5 诚实边界）* | **$0** |

- **延迟与读取体积**：`search` + `L2 activate` + 被动 `hook recall` 中位耗时 **`27.8 ms`**（无关闲聊 Hook 判定 **`12.1 ms`**），单次 L2 激活中位仅读 **`16 行`**。
- **自动化信任校验（同步纳入 `tests/test_benchmark_harness.py`）**：只读 `orgn slim` 修改 0 字节 = **PASS** · `--apply` → `--restore` SHA-256 字节级还原 = **PASS** · MCP 密钥脱敏（`***REDACTED***`）= **PASS** · 0-Token `scripts/gate.sh` 反射门禁探测 = **PASS**。
- **明确公开的边界**：在**零词面重叠的纯语义改写**题上（例如文档写 `billing webhook idempotency ledger`，用户问 *"prevent customer overcharging when upstream network packets hiccup"*），纯 SQLite FTS5 得分为 **0/3**。如果模糊语义改写召回是你的第一需求，请选或搭配带向量检索的 OpenViking / QMD。

### 2. 真实大项目盲测数据（313 个上下文叶子）

在包含 **313 个上下文叶子**（`104` 个技能、`173` 篇文档、`7` 份规则、`20` 个 MCP 服务、`9` 个记忆主题，原始文本约 **561 KB**）的真实生产工作区中，使用零背景提示的 `codex exec` 盲测：

- **全链路检索耗时（`role` + `search` + `activate`）**：**`569 ms`**
- **实际读取正文**：总计约 **80 行**（目标规范正文仅读 `10` 行，告别整库硬吞数百 KB）
- **零提示安全召回**：自动带出 `builder != verifier` 分权铁律、4 个仓库脊髓反射门禁脚本与 6 条历史 `retro-*.md` 免疫抗体
- **向上蒸馏审计（`orgn distill`）**：自动识别出 **58** 篇已配自动化门禁的复盘与 **49** 篇待升级为门禁脚本的历史事故报告

---

## 六、安装、配置与使用

### 1. 安装、多宿主接入（`orgn hosts`）与一键瘦身（`orgn slim`）

安装后同时提供 `organon`、`orgn` 以及完整兼容的 `mcp-meta`、`skill-meta`、`docs-meta` 入口：

```bash
# 推荐：一行命令通过 uv 安装（仅需 Python 3.10+，零第三方依赖）
uv tool install git+https://github.com/monkey-sking/organon.git

# 或从源码可编辑安装
git clone https://github.com/monkey-sking/organon.git
cd organon
python3 -m unittest discover -s tests -v
pip install -e .

# 1) 检查或一键向本机多个 AI 宿主写入 Organon 指引、切换 BOOTSTRAP.md 并安装无感 Hooks
orgn hosts
orgn hosts --install

# 2) 只读体检：扫描本机宿主 + 当前仓库五分支开机上下文臃肿度，估算可省 Token
orgn slim --root /path/to/repo
orgn slim --root /path/to/repo --json

# 3) 安全瘦身（自动创建 manifest 快照）：将直连 MCP 迁入懒加载池并改为 organon 单入口，切换 BOOTSTRAP.md
orgn slim --apply --root /path/to/repo

# 4) 细粒度或全量五分支瘦身（--skills 收拢全局暴露技能；--split-rules 拆分超 150 行入口规则至 .agents/rules/）
orgn slim --apply --skills --split-rules --root /path/to/repo
orgn slim --apply --all --root /path/to/repo

# 5) 随时一键无损回滚至瘦身前原貌（默认最近一次，或指定 --backup-id）
orgn slim --restore
orgn slim --restore --backup-id <id>
```

### 2. 零拷贝外部知识库挂载（`orgn mount`）

无需复制文件，直接挂载外部 Obsidian Vault、团队规则、复盘目录、记忆库或技能库。默认写入全局 `~/.config/organon/mounts.json`（在任意业务 `--root` 下自动在线）；传 `--repo` 可仅对单个仓库写入 `<root>/.agents/mounts.json`。

```bash
orgn mount add doc vault ~/Obsidian/Vault --context "架构笔记与 ADR 决策"
orgn mount add memory mnemon ~/mnemon/hot
orgn mount add rule dsh ~/.dsh/rules
orgn mount add retro retros ~/retros/candidates
orgn mount add skill team-skills ~/team/skills
orgn mount add doc specs ~/shared-specs --repo --root /path/to/repo

orgn mount list --root /path/to/repo [--json]
orgn mount remove vault [--branch doc] [--repo --root /path/to/repo]
```

### 3. CLI 常用命令（`organon` / 短别名 `orgn`）

```bash
# 查看已安装的 CLI 版本
orgn --version

# L0：查看任意仓库的树干规模、挂载源与突触数量（/tmp 探针目录自动隔离数据库）
orgn tree --root /path/to/repo

# L1：跨五分支 FTS5 BM25 混合稀疏搜索（支持 -q/--query 多子查询 RRF 融合及 frontmatter aliases/keywords/tags 索引）
orgn search "auth token" -q "鉴权" --query "session" --root /path/to/repo --limit 8
orgn search "architecture" --branch doc --mode qa --tag auth --path-prefix docs/ --since-days 30 --root /path/to/repo

# L1.5 / L2：紧凑章节大纲（--outline）或分页激活叶子正文（404 模糊推荐、--offset 与 --no-record）
orgn activate "doc://docs/architecture.md" --outline --root /path/to/repo
orgn activate "doc://docs/architecture.md#Auth" --root /path/to/repo --session auth-fix --offset 1
orgn activate "doc://mount/vault/architecture.md#Sync" --root /path/to/repo --no-record

# 查看、显式建立或双时态软解绑业务突触与免疫抗体（支持暂存审核与 AMH 写回）
orgn synapses "doc://docs/api.md" --root /path/to/repo
orgn synapses "doc://docs/api.md" --connect "rule://AGENTS.md" --reason "API contract rule"
orgn antibody "rule://AGENTS.md" --target "doc://docs/postmortem-auth.md" --hazard "Token leak in logs" --guard "npm test" [--root /path/to/repo] [--sync-amh --project my-repo]
orgn antibody "rule://AGENTS.md" --target "doc://docs/postmortem-auth.md" --hazard "Candidate pitfall" --staging
orgn antibody --list-staged [--root /path/to/repo]
orgn antibody "rule://AGENTS.md" --target "doc://docs/postmortem-auth.md" --promote
orgn antibody "rule://AGENTS.md" --target "doc://docs/postmortem-auth.md" --discard
orgn synapses "doc://docs/api.md" --disconnect "rule://AGENTS.md" [--one-way]

# 社会岗位上岗简报（含五层权限边界、按岗位隔离的 MCP 工具组与无人值守睡眠契约）
orgn role --root /path/to/repo
orgn role builder --root /path/to/repo

# 知识向上蒸馏审计（识别待升级为门禁的复盘、AMH /correction 纠错升格候选与高频共激活突触）
orgn distill --root /path/to/repo [--json]

# 人体夜间睡眠修剪（清理过期赫布边、按会话清理探针残留、回收已删死边，永久保留抗体）
orgn prune --min-weight 0.15 --max-age-days 14
orgn prune --session probe- --prune-orphans --root /path/to/repo

# 内置 MCP 代理与向后兼容的独立 CLI
orgn mcp list                                    # 等价于 mcp-meta list|serve|call|import
mcp-meta import ~/.cursor/mcp.json --stdout      # 将宿主 MCP 配置导入懒加载池
skill-meta search "review"                       # skill-meta list|search|show|serve
docs-meta search "auth" --root /path/to/repo     # docs-meta list|search|section|serve
```

> 候选复盘抗体反事实探测门禁（隔离临时副本运行，绝不改动原仓）：`orgn probe --root <repo> --candidate <file> [--target-rel <path>] --target-query <q> [--noise-query <q>] [--json] [--require-promote]`（详见 `orgn probe --help`）。

### 4. 无感生命周期 Hooks（`orgn tap` 与 `orgn hook recall`）

执行 `orgn hosts --install` 时会自动为 **Antigravity**（`~/.gemini/config/plugins/organon-tap/{plugin.json,hooks.json}`）和 **Claude Code**（`~/.claude/settings.json`）幂等安装无感 Hooks：

- **`orgn tap --source <host> --event post-tool|pre-compact`**：在原生文件读取或 MCP 调用完成后从 stdin 读取 hook JSON，自动映射为标准 Organon URI 并写入 `SynapseGraph` 与 `telemetry_events`，**零额外工具调用**即可让赫布突触、Live Flow 和真实回放持续生长；在 `pre-compact` 时自动记录 `memory://pre-compact` 活跃上下文快照。
- **`orgn hook recall --source <host> [--root <repo>] [--tier frontier|standard] [--min-score <n>]`**：挂在 `UserPromptSubmit` 阶段，在 Agent 动笔前自动注入精简的 `[Organon Auto-Recall]` 提示（`🛡️` 命中抗体 + `⚡` 关联规则/文档/技能），支持按模型能力分档（`--tier`，环境变量 `ORGANON_RECALL_TIER`）与自定义最低分阈值（`--min-score`）。

### 5. 本地可视化控制台（`orgn ui`）

```bash
orgn ui --root /path/to/repo
orgn ui --root /path/to/repo --port 8765 --no-open [--no-reuse] [--strict-port] [--idle-timeout 300]
orgn ui service status   # 后台常驻服务管理：install|status|restart|uninstall
```

启动零依赖本地 Web 控制台（监听 `127.0.0.1`，支持中/英双语与浅色/深色/自动主题），包含三大核心面板：

- **Knowledge Map（知识地图 · 2D & Three.js 3D WebGL）**：支持 **`2D / 3D`** 无缝切换（内置摇树裁剪离线 Three.js r187，零外网 CDN，自动回退 2D），内置 **🌌 星云（Galaxy）**与 **🧬 皮层（Strata）**三层拓扑、3D 神经电火花与冲击波、亲密度编码边（`✦ ×N` 徽章）、**`📌` 节点钉选、`1-hop / 2-hop` 邻域聚焦与最短路径寻路**、可折叠目录栏、Retina 动态 LOD 标签、**真实放电回放条**、延时生长动画及侧滑**切片阅读抽屉**。
- **Live Flow（实时回路）**：基于 SQLite WAL SSE（`/api/events`）的主从双栏追踪台——左栏按会话/事件类型筛选合并后的 `activate` / `recall` / `checkpoint` 时间线，右栏 3 段式呈现触发源、自动联想与 `🛡️` 免疫护盾、以及实时内容切片预览与 0-Token 门禁。
- **Distill（向上蒸馏）**：五阶蒸馏阶梯 + **高频跨会话赫布突触自动固化**（满 `5` 次且跨 `3` 会话自动升格，支持一键撤销与手动晋升）+ 复盘门禁守护进度条 + **现役免疫护盾清单**（查看/一键解绑）+ **AMH 跨 AI 纠错流**与**睡眠修剪（Sleep Prune）**。

| 实时回路（主从时间线 + 联想护盾 + 切片预览） | 向上蒸馏（五阶阶梯 + 门禁预警 + 现役护盾清单） |
| --- | --- |
| ![Organon 实时回路控制台](./docs/assets/ui-live-flow.png) | ![Organon 向上蒸馏控制台](./docs/assets/ui-distill.png) |

### 6. 单入口接入任意 MCP 宿主（`organon serve`）

```bash
organon serve --with-proxy [--config /path/to/servers.json]
```

在宿主的 `mcp_config.json` 中**只需保留 `organon` 一个入口**：

```json
{
  "mcpServers": {
    "organon": {
      "command": "organon",
      "args": ["serve", "--with-proxy"]
    }
  }
}
```

- 当存在 `~/.config/mcp-meta/servers.json`（或传入 `--with-proxy`）时，单进程同时暴露 7 个上下文元工具以及 2 个上游 MCP 懒加载转发工具（`mcp_tools`、`mcp_call`）：
  - `organon_tree`（含挂载 `--context` 作用域说明）、`organon_search`（支持 `queries` 多子查询 RRF 融合）、`organon_activate`（支持 `offset` 分页与 `outline` 大纲）、`organon_synapses`（支持 `connect_to`、`kind="explicit"|"antibody"`、`disconnect`、`reason`、`guard`）、`organon_role`、`organon_prune`（支持 `min_weight`、`session`、`prune_orphans`）、`organon_distill`。
- 若宿主已挂载独立 Magpie Hub，默认 `organon serve`（或显式 `--no-proxy`）仅暴露 7 个上下文工具，避免工具重名。

### 7. 自定义项目岗位（`<repo>/.agents/roles.json`）

```json
{
  "backend-api": {
    "title": "Backend API Engineer",
    "authority": "builder",
    "separation_of_powers": "Builder writes contract tests; verifier validates schema diff.",
    "seed_uris": ["rule://AGENTS.md", "doc://docs/api.md"],
    "reflex_gates": ["pytest", "ruff check ."],
    "domain_keywords": "API schema auth rate-limit",
    "allowed_layers": ["L4", "L5"],
    "escalate_layers": ["L1", "L2", "L3"],
    "autonomy": {
      "on_ambiguity": "Pause and request human decision at L1-L3 boundary.",
      "on_failure": "Self-correct up to 3 attempts via reflex gates.",
      "on_blocked": "Leave a clean, rollback-safe checkpoint and report blocker."
    }
  }
}
```

### 8. 可选协同协议：Organon × AI Memory Hub (AMH)

Organon 可 100% 独立运行；若本机同时安装了 [AI Memory Hub (`amh`)](https://github.com/monkey-sking/ai-memory-hub)，两者按清晰平面分工通过本地协议零硬依赖联动：

- **Organon = 读侧 / 注意力平面**：`L0→L1→L2` 稀疏上下文路由、赫布突触、复盘免疫抗体、单入口 `mcp-meta` 代理。
- **AMH = 写侧 / 状态与协作平面**：跨 AI 持久记忆账本、对话捕获、Radio、任务、工作流、Dispatch 派单与主控制台。
- **毫秒级读通道与原生记忆去重**：`memory://search/<q>`、`memory://recall/<q>`、`memory://amh/corrections`、`memory://amh/fleeting` 与 `orgn distill` 优先走 AMH `GET /api/fts` → 只读 `search-index.db` → CLI 三级回退，并自动跳过已被 AMH 合并的宿主原生记忆文件。
- **合规写回闭环**：`orgn antibody ... --sync-amh` 与 `POST /api/amh/record` 通过 AMH 的 `POST /api/record`（或 `ai-memory-hub record && sync`）写回账本，绝不直接改写 `~/.ai-memory/` 下的底层文件。

### 9. 环境变量

- `ORGANON_DB`：自定义突触、FTS5、遥测与抗体 SQLite 数据库路径（默认 `~/.config/organon/synapses.db`，只读沙箱下自动回退至临时目录）。
- `ORGANON_MOUNTS`：自定义全局外部挂载注册表路径（默认 `~/.config/organon/mounts.json`）。
- `MCP_META_CONFIG`：自定义上游 MCP 代理池配置文件路径（默认 `~/.config/mcp-meta/servers.json`）。
- `ORGANON_AMH_URL`：可选 AMH 本地 HTTP 服务地址（默认 `http://127.0.0.1:38787`；设 `ORGANON_AMH_HTTP=0` 可关闭 HTTP 探测）。

---

## License

MIT
