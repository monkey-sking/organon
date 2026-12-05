# Organon (`orgn`)

[English](./README.md) | 简体中文

**Organ (Brain & Immune) · Organism (Reflex & Sleep) · Organization (Roles & Separation of Powers)**  
面向所有 AI Agent（Antigravity、Claude Code、Codex、Cursor、OpenCode）与 Headless Runner 的零依赖本地上下文操作系统。

> **词源三关**：**Organ**（器官：大脑皮层与免疫系统）· **Organism**（生命体：脊髓反射与睡眠修剪）· **Organization**（社会组织：岗位分工与三权分立），同时致敬亚里士多德方法论总集 *Organon*（工具论）。

---

## 为什么需要 Organon？

把 200 个工具、80 个技能、300 篇文档和 60 KB 历史记忆全塞进系统提示词，等于让大脑 **100% 神经元同时放电**——注意力腐化、规则截断、Token 暴涨、重复踩坑。

而单纯的按需懒加载（`mcp-meta`、`skill-meta`、`docs-meta`）虽然省下了约 90% 的空闲 Token，却会制造**知识孤岛**：Agent 读完某一节规范，并不会自动想起还有哪个门禁脚本在卡这条规则，也不会想起上周刚在同一块代码踩过什么坑。

Organon 把生物**大脑、人体、社会组织**的演化智慧压缩进一个纯 Python 零依赖底座，并自带 **`orgn slim` 一键瘦身与无损回滚**，直接替重度老用户卸下历史上下文包袱：

1. **Organ · 大脑与免疫**：树形稀疏激活（`L0 → L1 → L2`）+ 叶子间先天引用/赫布共激活突触（`⚡`）+ 自动从复盘/事故报告（`retro*.md` / `postmortem*.md` / `incident*.md`）生长免疫抗体（`🛡️`）。
2. **Organism · 身体本能**：0-Token 脊髓反射门禁自动探测（`gate.sh` / `Makefile` / `package.json` / `pyproject.toml` / `Cargo.toml` / `go.mod`）+ `orgn prune` 夜间睡眠修剪过期弱突触（免疫抗体永不遗忘）+ `orgn slim` 自动诊断并收拢臃肿旧配置。
3. **Organization · 社会制度**：内置跨语言通用岗位 `builder` / `verifier` / `auditor` / `investigator`，支持任意仓库用 `.agents/roles.json` 扩展领域岗位，在契约层强制「建造者 ≠ 验收者」的三权分立与无人值守睡眠策略。

---

## 一、三层整体架构图

```mermaid
flowchart TB
    Host["Agent / Headless Runner (Antigravity · Claude · Codex · Cursor · CI)"]

    subgraph Organization["Organization (社会组织层：岗位与三权分立)"]
        Role["orgn role / organon_role"]
        Contract["Separation of Powers (Builder != Verifier != Auditor)"]
    end

    subgraph Brain["Organ · Brain (大脑皮层：L0/L1/L2 稀疏树 + 横向突触)"]
        Trunk["L0 Tree Trunk (organon_tree)"]
        B1["skill:// (SKILL.md + scripts)"]
        B2["doc:// (docs/specs/rfcs/adr, 屏蔽归档)"]
        B3["rule:// (AGENTS.md / CLAUDE.md / .agents/rules)"]
        B4["mcp:// (单入口代理 mcp_tools + mcp_call)"]
        B5["memory:// (BOOTSTRAP & 当前仓库优先隔离)"]
        Synapse["⚡ Lateral Synapses (Innate + Hebbian 14d Decay)"]
    end

    subgraph Organism["Organism & Immune (人体生理层：本能与免疫)"]
        Reflex["⚡ Spinal Reflex (0-Token Hooks / Test & Lint Gates)"]
        Immune["🛡️ Immune Antibodies (retro/postmortem/incident + SQLite)"]
        Prune["🌙 Sleep Consolidation (orgn prune & orgn slim)"]
    end

    Host --> Role
    Role --> Contract
    Role --> Trunk
    Host --> Trunk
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
```

---

## 二、核心工作流：`L0 → L1 → L2` 与突触/免疫联想

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent / Headless
    participant T as OrganonTree (L0/L1/L2)
    participant S as SynapseGraph (SQLite)
    participant I as Immune Scanner (retro/postmortem)

    A->>T: L0 organon_tree(root)
    T-->>A: 5 个分枝计数 + 已持久化突触数
    A->>T: L1 organon_search(query="auth token")
    T-->>A: 仅返回命中叶子的 URI + 1 行摘要
    A->>T: L2 organon_activate(uri, session_id, offset=1)
    T->>S: record_activation(session_id, uri) 强化近期共激活赫布边
    T->>S: spread(uri, content) 计算先天引用 + 赫布衰减权重
    T->>I: scan_retro_antibodies(root, content) 提取历史事故免疫抗体
    T-->>A: 返回单叶分页正文 (<=200行) + [⚡关联突触] + [🛡️免疫抗体]
```

### 四种叶子突触机制

| 类型 | 标识 | 生成方式 | 生命周期 |
| --- | --- | --- | --- |
| **先天结构突触** | `innate` | 自动扫描正文中的 `skill://` / `doc://` / `rule://` URI、文件路径、技能名与领域概念共现 | 实时计算，随源码/文档更新 |
| **赫布共激活突触** | `hebbian` | 同一 `session_id` 在 30 分钟窗口内先后激活两个叶子，自动双向强化权重 | 14 天半衰期衰减，弱边由 `orgn prune` 清理 |
| **显式业务突触** | `explicit` | 通过 `orgn synapses A --connect B` 手动焊接 | 持久保留，可通过 `--disconnect` 退役 |
| **免疫抗体突触** | `antibody` | 自动扫描 `retro*` / `postmortem*` / `incident*` / `.agents/antibodies.json` 或 `orgn antibody` 注册 | 永久免疫记忆，睡眠修剪不删（复盘归档或 `--disconnect` 可退役） |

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

内置 4 个跨语言通用岗位（零语言绑定，自动探测仓库的 `pyproject.toml` / `package.json` / `Cargo.toml` / `go.mod` / `Makefile` / `gate.sh`）：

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
| `skill://` | `<repo>/.{agents,claude,cursor,codex,gemini}/skills`、`~/.config/organon/skills`、`~/.config/magpie/library/skills`、`~/.agents/skills`、`~/.gemini/config/{skills,plugins/*/skills}`、`~/.claude/{skills,plugins/*/skills}`、`~/.codex/skills`、`~/.cursor/skills`、`~/.codebuddy/skills`、`~/.workbuddy/skills`、`~/.config/opencode/skills`、`~/.dsh/skills`（激活时自动列出附属 `scripts/`/`references/`） | `skill://code-review` |
| `doc://` | `<repo>/{docs,Docs,doc,documentation,specs,rfcs,adr,adrs,wiki,design}/`、Monorepo `packages/*/docs/` 及顶层 `README*.md`/`ARCHITECTURE.md`/`DESIGN.md`（自动跳过 `archive`/`deprecated`/`legacy`，支持 `--offset` 分页） | `doc://docs/architecture.md#Auth` |
| `rule://` | `<repo>/{AGENTS,CLAUDE,GEMINI,CODEBUDDY,CURSOR}.md`（唯一归属 `rule://` 不与 `doc://` 重复，支持 `#heading` 切片与 200 行封顶）、`.cursorrules`、`.windsurfrules`、`.clinerules`、`.github/copilot-instructions.md`、`<repo>/.{agents,claude,cursor,windsurf,roo}/rules/*.{md,mdc}` 及各宿主全局规则文件 | `rule://CLAUDE.md#Security` |
| `mcp://` | `<repo>/.mcp.json`、`~/.config/magpie/library.json`、`~/.config/mcp-meta/servers.json`，以及 Antigravity、Cursor、Claude、CodeBuddy、WorkBuddy、OpenCode 独立 MCP 配置（自动脱敏 `env`/密钥） | `mcp://github` |
| `memory://` | `~/.ai-memory/BOOTSTRAP.md`、`ai-memory-hub search`（`memory://search/<q>`）、`ai-memory-hub capture recall`（`memory://recall/<q>`），以及各宿主原生记忆文件（`~/.claude/projects/*/memory/*.md` 自动按当前 `--root` 仓库加权防串台） | `memory://recall/auth` |

---

## 五、真实大项目盲测数据

在包含 **313 个上下文叶子**（`104` 个技能、`173` 篇文档、`7` 份规则、`20` 个 MCP 服务、`9` 个记忆主题，原始文本约 **561 KB**）的真实生产工作区中，使用零背景提示的 `codex exec` 盲测：

- **全链路检索耗时（`role` + `search` + `activate`）**：**`569 ms`**
- **实际读取正文**：总计约 **80 行**（目标规范正文仅读 `10` 行，告别整库硬吞数百 KB）
- **零提示安全召回**：自动带出 `builder != verifier` 分权铁律、4 个仓库脊髓反射门禁脚本与 6 条历史 `retro-*.md` 免疫抗体
- **向上蒸馏审计（`orgn distill`）**：自动识别出 **58** 篇已配自动化门禁的复盘与 **49** 篇待升级为门禁脚本的历史事故报告

---

## 六、安装、一键瘦身与使用

### 1. 安装与存量环境一键瘦身（`orgn slim`）

安装后同时提供 `organon`、`orgn` 以及完整兼容的 `mcp-meta`、`skill-meta`、`docs-meta` 入口：

```bash
git clone https://github.com/monkey-sking/organon.git
cd organon

python3 -m unittest discover -s tests -v
pip install -e .

# 1) 只读体检：扫描本机宿主 + 当前仓库五分支开机上下文臃肿度，估算可省 Token
orgn slim --root /path/to/repo

# 2) 安全瘦身（自动创建 manifest 快照）：将直连 MCP 迁入懒加载池并改为 organon 单入口，切换 BOOTSTRAP.md
orgn slim --apply --root /path/to/repo

# 3) 全量五分支瘦身（同时将全局暴露技能收拢进 ~/.config/organon/skills，并将超 150 行巨型入口规则拆入 .agents/rules/）
orgn slim --apply --all --root /path/to/repo

# 4) 随时一键无损回滚至瘦身前原貌
orgn slim --restore

# 5) 零拷贝直挂外部私有知识库（Obsidian、Mnemon、DSH 规则、全局复盘目录，在任意业务 --root 下自动在线）
orgn mount add doc vault ~/Obsidian/Vault
orgn mount add memory mnemon ~/mnemon/hot
orgn mount add rule dsh ~/.dsh/rules
orgn mount add retro retros ~/retros/candidates
orgn mount list
```

### 2. CLI 常用命令（`organon` / 短别名 `orgn`）

```bash
# L0：查看任意仓库的树干规模、挂载源与突触数量（/tmp 探针目录自动隔离数据库）
orgn tree --root /path/to/repo

# L1：跨五分支稀疏搜索（支持中英文，同时召回当前仓库与全局 mount 挂载源）
orgn search "auth token" --root /path/to/repo
orgn search "architecture" --branch doc --root /path/to/repo

# L2：激活叶子正文（支持外部挂载 doc://mount/...、合法软链及 --offset 分页）+ 触发免疫抗体
orgn activate "doc://docs/architecture.md#Auth" --root /path/to/repo --session auth-fix
orgn activate "doc://mount/vault/architecture.md#Sync" --root /path/to/repo

# 显式建立、查看或解绑业务突触与免疫抗体
orgn synapses "doc://docs/api.md" --connect "rule://AGENTS.md" --reason "API contract rule"
orgn antibody "rule://AGENTS.md" --target "doc://docs/postmortem-auth.md" --hazard "Token leak in logs" --guard "npm test"
orgn synapses "doc://docs/api.md" --disconnect "rule://AGENTS.md"

# 社会岗位上岗简报（含五层权限边界 + 无人值守睡眠契约，喂给子 Agent / Headless Runner）
orgn role --root /path/to/repo
orgn role builder --root /path/to/repo

# 知识向上蒸馏审计（只读体检：识别待升级为门禁的复盘 + 高频共激活突触）
orgn distill --root /path/to/repo

# 启动本地零依赖可视化控制台（实时回路 Live Flow · 知识地图 Knowledge Map · 向上蒸馏 Distill，支持中/英与浅色/深色自适应）
orgn ui --root /path/to/repo
orgn ui --root /path/to/repo --port 8765 --no-open

# 人体夜间睡眠修剪（清理过期赫布边、按会话清理探针残留、回收已删死边，永久保留抗体）
orgn prune --min-weight 0.15 --max-age-days 14
orgn prune --session probe- --prune-orphans --root /path/to/repo
```

### 3. 单入口接入任意 MCP 宿主（`organon serve`）

```bash
organon serve --with-proxy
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

- 当存在 `~/.config/mcp-meta/servers.json`（或传入 `--with-proxy`）时，单进程同时暴露 7 个上下文元工具（`organon_tree`、`organon_search`、`organon_activate`、`organon_synapses`、`organon_role`、`organon_prune`、`organon_distill`）以及 2 个上游 MCP 懒加载转发工具（`mcp_tools`、`mcp_call`）。
- 若宿主已挂载独立 Magpie Hub，默认 `organon serve`（或显式 `--no-proxy`）仅暴露 7 个上下文工具，避免工具重名。

### 4. 自定义项目岗位（`<repo>/.agents/roles.json`）

```json
{
  "backend-api": {
    "title": "Backend API Engineer",
    "authority": "builder",
    "separation_of_powers": "Builder writes contract tests; verifier validates schema diff.",
    "seed_uris": ["rule://AGENTS.md", "doc://docs/api.md"],
    "reflex_gates": ["pytest", "ruff check ."],
    "domain_keywords": "API schema auth rate-limit"
  }
}
```

### 5. 环境变量

- `ORGANON_DB`：自定义突触 SQLite 数据库路径（默认 `~/.config/organon/synapses.db`，只读沙箱下自动回退至临时目录）。
- `MCP_META_CONFIG`：自定义上游 MCP 代理池配置文件路径（默认 `~/.config/mcp-meta/servers.json`）。

---

## License

MIT
