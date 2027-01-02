<p align="center">
  <img src="./docs/readme/se-agents-logo.png" width="112" height="112" alt="SE-Agents" />
</p>

<h1 align="center">
  SE-Agents
</h1>

<p align="center">
  <img src="https://img.shields.io/badge/Windows%20%7C%20macOS%20%7C%20Linux-4493F8?style=flat-square" alt="Supported platforms: Windows, macOS, and Linux" />
  <img src="https://img.shields.io/badge/Python-3.11-3776AB?style=flat-square" alt="Python 3.11" />
  <img src="https://img.shields.io/badge/Orchestration-LangGraph%201.x-0D9488?style=flat-square" alt="LangGraph 1.x" />
  <img src="https://img.shields.io/badge/Architecture-Local--First%20SQLite-111111?style=flat-square" alt="Local-First SQLite" />
</p>

<h2 align="center">多智能体协同软件工程技术设计工作台</h2>

<p align="center">
  从一句模糊想法出发，通过 Part-1 多角色对抗论证与三轮人工引导式倒三角收敛、Part-2 PM Agent 任务编排、Part-3 全流程可观测与隔离冷启动验收，将自然语言需求交付为带指纹的设计契约、可追踪的执行计划与可运行的工程项目。
</p>

<p align="center">
  <a href="#送审">送审</a> &middot;
  <a href="#产品演示">产品演示</a> &middot;
  <a href="#核心特性">核心特性</a> &middot;
  <a href="#实景画廊">实景画廊</a> &middot;
  <a href="#工作流入口与目录结构">工作流入口</a> &middot;
  <a href="#模型配置与技术栈">模型与技术栈</a> &middot;
  <a href="#快速开始">快速开始</a> &middot;
  <a href="#文档索引">文档索引</a>
</p>

---

## 送审

本章节汇总 **SE-Agents** 的预答辩汇报 PPT（备注栏已内嵌逐页讲稿）、1080p 产品演示视频、端到端代表案例与平台核心工程笔记，送审材料均位于本仓库 [`./送审/`](./送审/) 目录下。

### 1. 预答辩 PPT 与产品演示视频

- **项目整体汇报 PPT（13 页，备注栏已内嵌逐页讲稿）**：[`./送审/SE-Agents_项目整体汇报.pptx`](./送审/SE-Agents_项目整体汇报.pptx)
- **工作台全流程演示视频（04:07，1080p 内嵌中文字幕）**：[`./送审/01_SE-Agents_工作台流程演示.mp4`](./送审/01_SE-Agents_工作台流程演示.mp4)
- **校园社团 v14 生成应用三角色实操视频（00:55，1080p 内嵌中文字幕）**：[`./送审/02_校园社团项目演示.mp4`](./送审/02_校园社团项目演示.mp4)

### 2. 代表性端到端案例与仓库产物

- **《校园社团活动管理平台（v14）》（全链路端到端贯穿案例）**
  - **项目短介**：仅以一句话“开发一个校园社团活动管理平台，供大学生、社团负责人和学校管理员使用”为输入，经 Part-1 四角色独立发散 8 条候选路线、定向交叉评审与 `OBJ-005` 内部裁决（明确首版管理员只读）、五维量化选型（`OPT-005` 以 4.26 分领先 3.06 分）以及 H3 范围冻结（8 条 Must 需求与不可变 SHA-256 `scope_hash`），再由 Part-2 PM Agent 拆解为 10 项任务（预计总工期 41 小时），最终通过 Part-3 自动生成零第三方依赖的 Python 3.11 + SQLite 多角色 Web 应用（覆盖社团负责人发布/管理、学生报名防重、名单筛选与浏览器打印、管理员只读汇总与写路径 403 拦截），并完整留存设计方案、前端规范、接口契约与运行验收日志。
  - **案例产物链接**：[v14 完整交付目录](./integration/demo_data/campus-club-v14/) · [应用运行说明](./integration/demo_data/campus-club-v14/README.md) · [已确认技术方案](./integration/demo_data/campus-club-v14/docs/approved-design.md) · [前端设计规范](./integration/demo_data/campus-club-v14/docs/DESIGN.md) · [项目契约 JSON](./integration/demo_data/campus-club-v14/docs/project-contract.json) · [构建与验收记录](./integration/demo_data/campus-club-v14/docs/build-checks.md)

### 3. 辅助材料与平台核心工程笔记链接

- **送审目录导读**：[`./送审/README.md`](./送审/README.md)
- **平台核心工程笔记总览**：[`./送审/工程笔记/README.md`](./送审/工程笔记/README.md)
- **系统总体架构与三大阶段机制细则**：[`./送审/工程笔记/architecture/architecture.md`](./送审/工程笔记/architecture/architecture.md)（含架构全景图与 [Part-1 倒三角收敛](./送审/工程笔记/architecture/part-1-convergence.md)、[Part-2 任务编排](./送审/工程笔记/architecture/part-2-orchestration.md)、[Part-3 可观测与冷启动验收](./送审/工程笔记/architecture/part-3-observability-build.md)）
- **工程规程红线与量化验证复盘**：[`./送审/工程笔记/engineering-practices.md`](./送审/工程笔记/engineering-practices.md) · [`./送审/工程笔记/verification-and-evolution.md`](./送审/工程笔记/verification-and-evolution.md)
- **跨模块接口契约 v1.0（Part-1 → Part-2 → Part-3）**：[`./assignment-2/docs/接口契约-Part1到Part3-v1.0.md`](./assignment-2/docs/接口契约-Part1到Part3-v1.0.md)
- **公共文档与三档评测基线**：[`./docs/README.md`](./docs/README.md) · [`./docs/acceptance-matrix.md`](./docs/acceptance-matrix.md) · [`./docs/trace-example/`](./docs/trace-example/)

---

## 产品演示

<p align="center">
  <a href="./送审/01_SE-Agents_工作台流程演示.mp4">
    <img src="./docs/readme/showcase/demo-workbench-poster.jpg" width="960" alt="SE-Agents 工作台全流程演示视频 — 点击观看（04:07）" />
  </a>
</p>

<p align="center">
  点击封面观看完整 <strong>4 分 07 秒</strong> 工作台全流程演示（<a href="./送审/01_SE-Agents_工作台流程演示.mp4"><code>01_SE-Agents_工作台流程演示.mp4</code></a>）：全部画面取自 SE-Agents 1080p 真实运行界面并内嵌中文字幕，涵盖需求输入、三轮倒三角决策、多角色交叉评审、设计规格下载与导入、排期与任务依赖、Live Graph 运行观测与版本回放、构建产物与历史验收。
</p>

<p align="center">
  配套实操短片（<strong>0 分 55 秒</strong>）：<a href="./送审/02_校园社团项目演示.mp4"><code>02_校园社团项目演示.mp4</code></a>（基于校园社团 v14 独立副本与全新数据库实跑负责人发布、学生报名返回 201、名单筛选打印与管理员只读汇总）
</p>

<details>
<summary>展开查看：两段演示视频的章节时间轴与实操实景封面</summary>
<br />
<table>
<tr>
<td width="50%" valign="top">
  <strong>01 · 工作台全流程（04:07）</strong>
  <ul>
    <li><code>00:00</code> 需求输入与模型设置</li>
    <li><code>00:25</code> 历史会话与三轮决策</li>
    <li><code>01:00</code> 多角色论证与交叉评审</li>
    <li><code>01:28</code> 需求追踪与技术设计</li>
    <li><code>01:55</code> 下载并导入设计规格</li>
    <li><code>02:05</code> 排期与任务依赖</li>
    <li><code>02:40</code> 运行观测与版本回放</li>
    <li><code>03:20</code> 构建产物与历史验收</li>
    <li><code>03:54</code> 自动修复与交付</li>
  </ul>
</td>
<td width="50%" valign="top">
  <a href="./送审/02_校园社团项目演示.mp4">
    <img src="./docs/readme/showcase/demo-campus-poster.jpg" alt="校园社团 v14 三角色实操演示视频 — 点击观看（00:55）" />
  </a>
  <br />
  <strong>02 · 校园社团 v14 三角色实操（00:55）</strong>
  <ul>
    <li><code>00:00</code> 负责人创建与发布活动</li>
    <li><code>00:17</code> 学生报名与刷新确认（201）</li>
    <li><code>00:29</code> 名单筛选与浏览器打印</li>
    <li><code>00:45</code> 管理员只读核对汇总</li>
  </ul>
</td>
</tr>
</table>
</details>

---

## 核心特性

<table>
<tr>
<td width="50%" valign="top">

### 人工引导式倒三角收敛（Part-1）

产品经理、用户研究员、技术架构师与质疑者四角色隔离发散、交叉质疑并按 5 维加权评分。通过 H1 筛选路线、H2 拍板方案、H3 冻结首版必做/延期/排除清单并计算不可变 SHA-256 `scope_hash`，自动拦截需求漂移与越界加戏；P1 普通取舍由程序内部裁决并留痕，避免多智能体死循环。

[倒三角收敛机制 →](./docs/human-funnel.md)

</td>
<td width="50%" valign="top">

### 三档复杂度自动分流与预算护栏

依据需求体量与风险自动路由至 `direct`、`modular` 或 `deliberate` 档位：离线对照基准中，轻量场景调用次数下降 50%、估算总 Token 下降 46.6%，高风险并发场景完整保留深度论证。底层按事务预留末端评分与规格预算，支持累计 Token 与估算费用双上限，超限前保存检查点并优雅暂停。

[三档评测与基线 →](./docs/README.md)

</td>
</tr>
<tr>
<td width="50%" valign="top">

### PM Agent 任务拆解与排期编排（Part-2）

接收标准 `Design Spec v0.1` JSON 或带机器可读区块的 Markdown，由 PM Agent 拆解任务卡、前置依赖、预计工时与完成标准，质疑者独立评审语义。程序硬校验依赖图无环与 Must 需求的实现/测试双覆盖；确认前支持直接编辑依赖、工时与并行上限，依赖图与关键路径甘特图即时同步重算。

[Part-2 模块说明 →](./assignment-2/README.md)

</td>
<td width="50%" valign="top">

### 独立编排看板与单测+浏览器双验

提供独立规格审批页与可拖拽任务依赖图执行看板，支持 `.trial.sqlite3` 断点续跑隔离试跑。静态 Web 项目自动结合 Playwright 浏览器流程与单元测试执行双验，可通过 `SE_TRIAL_REPAIR_FILES` 限定可修改源码白名单进行定向返工；自动校验通过不代替人工签收。

[自动试跑与返工报告 →](./assignment-2/docs/auto-trial.md)

</td>
</tr>
<tr>
<td width="50%" valign="top">

### Live Graph 全流程可观测面板（Part-3）

贯穿三个入口的只读可观测视图，内置「流程图 / 运行观测 / 执行交互 / 追溯复盘 / 交付中心」五大标签页。通过 `run_id`、`span_id` 与文件 `subject` 五步精准归因每次模型调用与黑板版本，支持跨版本领域级 Diff，并通过 `secret_guard` 脱敏导出 `WorkflowTraceBundle`（JSON / Markdown）。

[可观测框架与演示 →](./docs/observability-framework.md)

</td>
<td width="50%" valign="top">

### 七步硬门槛构建与隔离冷启动验收

确认任务计划后可触发完整项目构建：先出全量文件清单与依赖拓扑，按分层顺序编码并逐层自检语法、导入与占位模板。本机验收将产物复制到工作区外独立临时目录、随机端口与独立 SQLite 中冷启动，依次实跑项目单测、带登录态业务 HTTP 校验及重启持久化检查，0 用例即判失败。

[Part-3 模块说明 →](./assignment-3/README.md)

</td>
</tr>
<tr>
<td width="50%" valign="top">

### 五条刚性修复刹车与诚实交付

本机验收失败时将真实日志交回模型执行带行号局部补丁修复，但只要触发**连续两轮无进展、空改/补丁重叠、源码哈希震荡、末轮退步或删测作弊**五条红线，立即刹车止损并保留进度最优的已验收版本；未通过的检查如实暴露响应报文，绝不用口头总结粉饰通过。

[项目使用说明 →](./使用说明.md)

</td>
<td width="50%" valign="top">

### 强类型共享黑板与双路径契约

基于 LangGraph 1.x 状态机与 Pydantic v2 强校验共享黑板，所有草案、异议、评分、确认按钮与签署均绑定内容指纹，退回修改后必须重新确认。业务交接采用 `Design Spec v0.1` 与 `Orchestration Handoff v0.1` 标准文件解耦，过程观测统一沉淀至本地 SQLite。

[跨模块接口契约 v1.0 →](./assignment-2/docs/接口契约-Part1到Part3-v1.0.md)

</td>
</tr>
</table>

**同样内置：**

- **开箱即用的离线样例回放**：新克隆仓库首次启动自动载入内置示例会话（含校园社团活动管理平台 v14 完整贯穿记录），无需配置 API Key 即可查看会话过程、Live Graph 与构建产物。
- **确定性程序守底线**：人只拍板方向、范围、计划批准与最终签收；所有硬约束校验、预算预留、防空跑与修复刹车全部由确定性程序强制执行。
- **检查点恢复与只读浏览**：所有阶段产出与问答持久化至 SQLite，支持随时「继续任务」复用已校验阶段结果；打开可观测面板、查版本差异或导出 Trace 均不会误触发模型重跑。
- **Web 工作台与 CLI 双入口**：支持通过 `se-agents` 命令行发起任务、交互回复、导出复盘包与核验标准交接包（`inspect-handoff`）。

---

## 实景画廊

以下全部实景画面均取自 **《校园社团活动管理平台（v14）》** 端到端贯穿运行的真实界面：

<table>
<tr>
<td width="50%" valign="top">
  <img src="./docs/readme/showcase/deliberation-scoring.png" alt="Part-1 多角色论证与五维量化选型评分视图" />
  <br />
  <strong>多角色论证与五维量化选型（Part-1）</strong> — 按用户价值、技术可行性、成本可承受性、差异化与风险可控性 5 维量化对比候选方案，高亮最大分歧维度与角色支持比例，支撑 H2 理性拍板。
</td>
<td width="50%" valign="top">
  <img src="./docs/readme/showcase/plan-gantt.png" alt="Part-2 PM Agent 任务拆解与关键路径甘特排期视图" />
  <br />
  <strong>PM Agent 甘特排期与关键路径（Part-2）</strong> — 将冻结需求拆解为 T001–T010 共 10 项带依赖与工时的任务卡，自动计算 41 小时关键路径与并行批次，支持在确认前动态编辑依赖与并行上限。
</td>
</tr>
<tr>
<td width="50%" valign="top">
  <img src="./docs/readme/showcase/observability-live-graph.png" alt="Part-3 Live Graph 全流程可观测面板分屏视图" />
  <br />
  <strong>Live Graph 全流程实时观测（Part-3）</strong> — 右侧滑出只读可观测画布，节点直接标注版本号、Token 消耗与耗时，支持一键定位返工与异常路径、对比历史版本差异并导出脱敏复盘。
</td>
<td width="50%" valign="top">
  <img src="./docs/readme/showcase/generated-app-roster.png" alt="校园社团活动管理平台 v14 报名名单筛选与打印界面" />
  <br />
  <strong>v14 生成应用实跑与冷启动验收（端到端交付）</strong> — 根据冻结契约自动构建的校园社团 Web 应用实跑画面（报名名单筛选与浏览器打印），严格兑现 H3 范围边界并通过独立冷启动验证。
</td>
</tr>
</table>

---

## 工作流入口与目录结构

### 三大工作流入口

新建任务时可按需选择「工作流入口」，[Part-3 可观测面板](./assignment-3/README.md)贯穿全部入口，历史任务仍可从原有阶段继续打开：

| 入口 | 操作与交付结果 |
| --- | --- |
| **完整流程** | 从自然语言想法开始（可附已有参考规格） → Part-1 多角色论证与三轮决策 → 设计确认 → Part-2 PM Agent 任务编排 → 可选触发 Part-3 七步硬门槛项目构建与本机冷启动验收。 |
| **仅 Part-1（产出设计规格）** | 想法 → 多体讨论 → 建设方案 → 多方评价 → 需求规格确认 → 设计规格。确认设计后结束，下载 `design-spec.json` 或含机器可读区块的 `design-spec.md`。 |
| **Part-2（导入 Design Spec 拆解编排）** | 上传文件或粘贴规格：标准 JSON 与工作台 Markdown 直接进入设计确认，普通文本先由模型整理；确认后由 PM Agent 分解，编排器生成任务 DAG、甘特排期与标准交接包。 |

### 仓库目录结构

```text
SE-Agents/
├── 送审/            送审材料（预答辩汇报 PPT、产品演示视频、模块化平台工程笔记与送审导读）
├── docs/           公共文档（架构设计、倒三角收敛、可观测框架、评测基线与 README 展示素材）
├── assignment-1/   Part-1 · 多智能体论证、三轮倒三角收敛与设计规格
├── assignment-2/   Part-2 · PM Agent 任务分解、编排、独立看板与双测返工
├── assignment-3/   Part-3 · 全流程可观测框架、Live Graph 原型与项目构建验收
├── integration/    集成层 · LangGraph 调度、ModelRunner、SQLite 持久化、工作台、CLI 与 demo_data/
├── scripts/        三档评测与自动化验收脚本
├── tests/          全仓自动化回归测试
├── data/           本地 SQLite 数据库与运行产出（忽略版本控制）
├── 使用说明.md      面向 Windows / macOS / Linux 的详尽安装与使用指南
└── README.md       项目总览说明
```

各模块职责、数据路径与代码对应详见 [`docs/README.md`](./docs/README.md)。

---

## 模型配置与技术栈

### 支持的模型接入

<p>
  <a href="https://api-docs.deepseek.com/"><kbd>DeepSeek API（原生支持）</kbd></a> &nbsp;
  <a href="https://api-docs.deepseek.com/guides/json_mode/"><kbd>OpenAI-Compatible Chat + JSON Mode</kbd></a> &nbsp;
  <kbd>Mock 离线回放与内置样例（免 Key）</kbd>
</p>

- **DeepSeek 配置**：将 `.env.example` 复制为项目根目录下的 `.env`，填写 `DEEPSEEK_API_KEY`，可选通过 `DEEPSEEK_MODEL` 指定模型。
- **其他 OpenAI 兼容服务**：支持任意提供 OpenAI 兼容聊天接口及 JSON 对象输出的服务商，在 `.env` 中同时设置 `MODEL_BASE_URL`、`MODEL_API_KEY` 和 `MODEL_NAME`（该组配置优先于 DeepSeek 配置，修改后重启工作台生效）。
- **默认生成技术栈**：小型网页和 API 项目默认采用 Python 3.11 标准库 + SQLite，本机验收直接复用当前 Python；纯静态网页项目启用本机验收时使用 Node.js 22.18+ 运行 `node:test`；用户明确指定的技术栈按需求实现。

### 核心技术栈

<p>
  <kbd>Python 3.11</kbd> &nbsp;
  <kbd>uv</kbd> &nbsp;
  <kbd>LangGraph 1.x</kbd> &nbsp;
  <kbd>Pydantic v2</kbd> &nbsp;
  <kbd>SQLite</kbd> &nbsp;
  <kbd>Streamlit</kbd> &nbsp;
  <kbd>OpenAI Python SDK 2.x</kbd> &nbsp;
  <kbd>JSON Schema</kbd> &nbsp;
  <kbd>Playwright / Node.js 22.18+</kbd> &nbsp;
  <kbd>pytest</kbd> &nbsp;
  <kbd>Ruff (C901 ≤ 15)</kbd>
</p>

<details>
<summary>展开查看：用量预留、预算上限与自动停止规则</summary>

- 新建规划和构建任务默认不限制累计 Token、阶段用量、总请求次数和总时长（真实模型持续调用会产生服务商费用，评测脚本保留独立实验预算）。
- 可在新建任务和构建确认区分别设置**累计 Token 上限**，或设置**每百万 Token 估算单价与费用上限**（填 `0` 表示关闭；两项同时启用时取较小值）。CLI 支持 `se-agents start idea.txt --max-tokens 500000`。
- 每次调用前系统会预留本次输入与最大输出用量，剩余预算不足时自动保存检查点并暂停；提高上限后可继续运行并累计既有消耗。
- 本机验收自动修复在通过的测试或 HTTP 检查持续增加时继续；连续两轮无进展、补丁未改变源码、源码哈希震荡或末轮退步时自动停止，保留进度最优的已验收版本并如实记录失败。
- 任务执行页的 Agent 证据与静态审查不代替真实测试；每个非人工任务最多派发 Agent 三次，阻塞仅冻结相关依赖链，人工签收须提交可核查的运行或走查结果。

</details>

---

## 快速开始

### 1. 安装依赖

需要 **Python 3.11** 与 **[uv](https://docs.astral.sh/uv/getting-started/installation/)**（纯静态网页项目启用本机验收时需 **Node.js 22.18+**）。完整跨平台安装与 API 配置见 [`使用说明.md`](./使用说明.md)。

```bash
uv sync --locked --no-dev
# 如需运行测试与静态检查（含开发依赖）：
uv sync --locked
```

### 2. 配置模型密钥（仅发起新模型任务时需要）

```powershell
# Windows PowerShell
if (-not (Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
```

```bash
# macOS / Linux
test -f .env || cp .env.example .env
```

在 `.env` 中填写 `DEEPSEEK_API_KEY`（或 `MODEL_BASE_URL` / `MODEL_API_KEY` / `MODEL_NAME`）。如仅查看内置 v14 历史样例与可观测面板，可跳过此步直接启动。

### 3. 启动 Web 工作台

```powershell
# Windows PowerShell
.\.venv\Scripts\python.exe -m streamlit run integration/app.py --server.address 127.0.0.1 --server.port 8501
```

```bash
# macOS / Linux
./.venv/bin/streamlit run integration/app.py --server.address 127.0.0.1 --server.port 8501
```

打开浏览器访问 `http://127.0.0.1:8501`。常用完整流程步骤：

1. 选择「完整流程」，在聊天框输入软件想法（可上传 Markdown / TXT / JSON 参考规格）。
2. 回答关键澄清问题，依次完成推荐方案选型、需求基线冻结与设计规格审阅。
3. 确认设计规格后，审阅开发任务、依赖图与甘特图，可调整排期并确认任务计划。
4. 点击右上角「可观测面板」查看 Live Graph、调用耗费，或在「追溯复盘 / 交付中心」导出标准交接包与复盘。
5. 展开「确认方案并构建项目」，填写目标目录并按需勾选「运行本机验收」，自动生成源码、测试、契约文档与运行说明。

### 4. 命令行入口（CLI）

将软件想法写入 UTF-8 文件 `idea.md` 后可直接通过 CLI 驱动或离线复盘：

```bash
# 发起任务、查看进度、交互回复与导出报告
uv run se-agents start idea.md
uv run se-agents show <任务编号>
uv run se-agents reply <任务编号> 你决定
uv run se-agents export <任务编号> --format markdown

# 导出脱敏可观测复盘与核验交接包（将 RUN_ID / handoff 替换为实际编号或目录）
uv run se-agents trace RUN_ID --format json
uv run se-agents trace RUN_ID --format markdown
uv run se-agents inspect-handoff handoff
```

---

## 开发与验证

- 数据默认保存在 `data/`，密钥保存在本地 `.env`（均已加入 `.gitignore`），可通过 `SE_AGENTS_DATA_DIR` 或 CLI `--data-dir` 指定独立工作区。
- 从历史任务点击「继续任务」或执行 `resume` 可从 SQLite 检查点恢复，已通过校验的阶段结果自动复用。
- 全仓纳入 Ruff 静态检查与 `C901 ≤ 15` 圈复杂度门禁；运行以下校验命令即可完成本地回归与离线三档分流评测：

```bash
uv run ruff check integration assignment-1 assignment-2/src assignment-3 tests conftest.py
uv run ruff check scripts/run_benchmark_suite.py scripts/compare_deliberation_mock.py
uv run pytest -q
uv run python scripts/run_benchmark_suite.py --mock --check
```

---

## 文档索引

- **上手与送审**
  - [工作台全流程演示视频（04:07 MP4）](./送审/01_SE-Agents_工作台流程演示.mp4) · [校园社团 v14 实操视频（00:55 MP4）](./送审/02_校园社团项目演示.mp4)
  - [完整安装与使用说明](./使用说明.md)
  - [送审材料导读（预答辩 PPT、工程笔记与 v14 案例汇总）](./送审/README.md)
  - [平台核心工程笔记（架构全景、三阶段细则、规程与验证复盘）](./送审/工程笔记/README.md)
  - [公共文档与 CI / 三档评测说明](./docs/README.md)
- **三大核心模块**
  - [Part-1 · 多智能体论证与设计规格](./assignment-1/README.md)
  - [Part-2 · PM Agent 任务分解、独立看板与双测返工](./assignment-2/README.md)
  - [Part-3 · 全流程可观测框架与下游项目构建](./assignment-3/README.md)
- **核心架构与工程规范**
  - [人工引导式倒三角收敛机制](./docs/human-funnel.md) · [校园案例推演](./docs/human-funnel-campus.md) · [对照实证](./docs/human-funnel-validation.md)
  - [跨模块接口契约 v1.0（Part-1 → Part-2 → Part-3）](./assignment-2/docs/接口契约-Part1到Part3-v1.0.md)
  - [全流程可观测框架设计与原型实现](./docs/observability-framework.md)
  - [需求—设计—任务—测试验收矩阵](./docs/acceptance-matrix.md) · [追溯样例](./docs/trace-example/)
  - [团队技术规范](./docs/technical-standards.md) · [v2.0 总体设计报告](./docs/design-v2.md)
