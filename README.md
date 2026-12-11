# SE-Agents · 软件开发技术设计工作台

## 目录结构

```text
SE-Agents/
├── docs/           公共文档（设计报告、作业对应说明）
├── assignment-1/   作业一 · 需求生成（想法 → 多体讨论 → 建设方案 → 需求规格）
├── assignment-2/   作业二 · 需求解析（规格 → 任务分解 → 编排器，独立原型）
├── assignment-3/   作业三 · 项目实现（确认方案 → 生成项目代码与验收）
├── integration/    整体整合（LangGraph 工作流、服务、界面与共享模块）
├── tests/          测试
├── examples/       演示输入
├── data/           本地数据库（忽略版本控制）
├── README.md       项目说明
└── .gitignore      Git 忽略规则
```

各作业职责与代码对应见 [docs/README.md](docs/README.md)。

## LangGraph 软件工程工作流

网页新建任务统一进入「用户想法 → 项目方案 → 技术编排 → 项目构建」。聊天框支持直接发送想法，也可以附上已有设计规格（Markdown、TXT 或 JSON）。历史任务可以继续从原有阶段打开。

- 完整流程由 Agent 完成独立发散、交叉评价和价值取舍。编排器根据评分、支持度和待核查事项推荐一个方案，交给各角色复核。用户可采纳推荐方案或提交意见退回论证。采纳后整理需求规格，人工确认需求基线，再生成设计与任务编排。事实证据不足会保留为待核查条件。
- 用户已有的设计规格参与方案论证及后续设计。整理模块、需求与接口并经人工确认后，由 PM Agent 分解任务。程序检查必需需求的任务与测试覆盖、模块引用、依赖完整性和循环，质疑者独立评审语义。
- 确认任务计划前，可以在「编辑依赖与排期」调整前置任务、预计工时和并行上限。保存后，依赖图、甘特图和导出文件同步更新。任务内容有改动时，确认前由质疑者复核。
- 「执行批次与时间」按前置依赖、预计工时和并行上限计算起止时间。计划工时与实际完成状态分别记录。
- 「执行看板」可派发可启动的非人工任务。执行 Agent 提交文件并经独立静态审查后进入待验收。用户实际运行或检查后提交验收证据，签收才能解锁下游。人工任务使用手动开始、提交与验收。
- 阻塞只冻结相关依赖链。任务最多派发给 Agent 三次，之后可人工交付。任务卡、交付物、变更事件、确认版本和追溯关系可导出并从 SQLite 恢复。

在聊天框上传 `examples/design-notes.md` 或 `examples/design-chat.md` 可演示带设计规格的任务。
页面中的「设计规格」「开发任务与执行编排」会在相应阶段完成后出现。
确认按钮绑定当前文档的内容指纹，退回修改后必须重新确认。

```bash
se-agents start examples/design-notes.md --workflow planning --max-parallel 2
se-agents start examples/campus-study.md --workflow full
```

运行模型会消耗配置服务商的额度。任务执行页的 Agent 证据和静态审查不代替真实测试，
人工签收时应提交可核查的运行或走查结果。确认任务编排后，可在「确认方案并构建项目」生成完整项目并选择本机验收。

输入一个软件想法，工作台由模型规划需求、架构和实施，并输出可下载的中文技术报告。产品经理、技术架构师、测试与交付视角、质疑者分阶段工作。LangGraph 管理流程与暂停，SQLite 保存任务、问答、已校验的阶段结果和用量。

## 配置模型

正式任务需要真实模型接口。将 `.env.example` 复制为项目内的 `.env`，在本机填写 `DEEPSEEK_API_KEY`。已有深度求索配置可直接使用。可通过 `DEEPSEEK_MODEL` 指定模型。

使用其他支持 OpenAI 兼容聊天接口及 JSON 对象输出的服务时，同时设置 `MODEL_BASE_URL`、`MODEL_API_KEY` 和 `MODEL_NAME`。三项配置优先于深度求索配置。接口地址通常包含服务商指定的版本路径。修改配置后重启工作台。模型请求会产生服务商用量。

[深度求索接口说明](https://api-docs.deepseek.com/) · [结构化输出说明](https://api-docs.deepseek.com/guides/json_mode/)

## 启动与使用

小型网页和 API 项目默认使用 Python 标准库及 SQLite。构建时可启用本机验收，工作台复用现有 Python 运行项目测试和 HTTP 业务检查。用户明确指定的技术栈仍按需求实现。

纯静态网页项目启用本机验收后，会使用 Node.js 22.18+ 执行交付的 `node:test` 测试，不会额外创建后端服务。测试失败会依据真实日志进行有限次数的修复；浏览器布局和实体打印仍需手动检查。JavaScript 测试先执行公共准备自检，再按小组生成并单独保存，继续构建可复用已完成的分组。源码修订采用带行号的局部补丁，写入前检查 JavaScript 及 HTML 内联脚本语法。

Windows、macOS 和 Linux 的完整安装和 API 配置步骤见 [使用说明](使用说明.md)。每台电脑在项目目录执行 `uv sync --locked --no-dev` 安装自己的运行环境。

Windows PowerShell 从项目目录运行：

```powershell
.\.venv\Scripts\python.exe -m streamlit run integration/app.py --server.address 127.0.0.1 --server.port 8501
```

macOS / Linux 从项目目录运行：

```bash
./.venv/bin/streamlit run integration/app.py --server.address 127.0.0.1 --server.port 8501
```

首次安装依赖时可使用 `uv sync --locked`。

1. 打开本地工作台，在聊天框发送软件想法。点击左侧「＋」可以附上设计规格，也可以单独发送规格文件。任务名称可选。
2. 回答助手提出的关键问题，并确认推荐方案和需求基线。工作台会生成技术报告与设计规格供你审阅。
3. 确认设计规格后，查看开发任务、依赖图和甘特图。可调整排期或提交意见，再确认任务计划。
4. 使用右上角「构建进度」查看实际进行过的方案设计、技术编排与项目构建步骤。
5. 确认任务计划后，展开「确认方案并构建项目」。填写项目目录，例如 `~/Downloads/我的软件项目`，确认这版方案并开始构建。目录不存在时会自动创建。若生成文件与已有文件同名，工作台会提示冲突路径。
6. 构建任务会生成源码、依赖与配置、测试、README，并保留已确认方案与审查记录。按新项目的 README 启动和运行测试。

旧记录仍可查看。点击「用原始想法生成技术报告」会以原始描述新建真实模型任务。

## 命令行

```bash
./.venv/bin/se-agents start examples/campus-study.md
./.venv/bin/se-agents show <任务编号>
./.venv/bin/se-agents reply <任务编号> 你决定
./.venv/bin/se-agents export <任务编号> --format markdown
```

## 开发与验证

- 初版论证流程与课程设计基线见 [v2.0 设计报告](docs/design-v2.md)。新版将候选方向比较扩展为面向开发的需求、架构、实施和审查流程。
- 需求编号和验收用例引用由程序校验，实际系统的实现与测试应按报告执行。
- 数据默认保存在 `data/`，密钥保存在本地 `.env`。二者均被忽略。可通过 `SE_AGENTS_DATA_DIR` 或 CLI `--data-dir` 指定数据目录。
- 从历史任务点击「继续任务」或执行 `resume` 可从检查点恢复，已经通过校验的阶段结果会复用。

```bash
./.venv/bin/pytest -q
./.venv/bin/ruff check integration assignment-1 assignment-3 tests conftest.py
```
