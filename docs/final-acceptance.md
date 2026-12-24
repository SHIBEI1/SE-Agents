# SE-Agents 验收复现

验收分支为 `release/final-acceptance`，集成起点为 `1b70560c747ca0128f9f33c84f776d7bf8cdcfdf`。本次修改位于本地工作树。保持 `.env`、会话数据库和生成目录在 Git 之外。

## Windows 环境

使用 Python 3.11、uv、Node.js 22.18 或更新版以及 Edge。中文路径下 Python 3.11 可能使用 GBK 解码可编辑安装的 .pth 文件。下面将依赖安装在独立路径，命令从项目根目录执行。

```powershell
$env:PYTHONUTF8="1"
$env:UV_NO_EDITABLE="1"
$env:UV_PROJECT_ENVIRONMENT="$env:TEMP\se-acceptance"
uv sync --locked
uv pip install --python "$env:UV_PROJECT_ENVIRONMENT/Scripts/python.exe" playwright==1.66.1
npm install --prefix data/browser --ignore-scripts --no-fund --no-audit playwright@1.66.1
$env:PYTHONPATH="$PWD;$PWD/assignment-1;$PWD/assignment-2/src;$PWD/assignment-3"
uv run --no-sync ruff check integration assignment-1 assignment-2/src assignment-3 tests conftest.py scripts/run_full_e2e.py
uv run --no-sync pytest -q -rs
uv run --no-sync python scripts/run_benchmark_suite.py --mock --check
uv run --no-sync python scripts/run_full_e2e.py --mock --case A --output-dir data/team-A
uv run --no-sync python scripts/run_full_e2e.py --mock --case B --output-dir data/team-B
```

`--no-sync` 保留独立环境中的可选浏览器依赖。首次执行使用空目录，续跑在原命令后追加 `--resume`。Mock 使用固定模型响应和模拟决定，运行检查使用真实子进程、临时数据库和浏览器。Mock Token 是估算值。

## 真实运行

仅在隔离环境执行生成代码。本机配置 `DEEPSEEK_API_KEY` 和 `DEEPSEEK_MODEL`，不要将密钥复制进终端参数、日志或提交。运行前确认所有角色的模型和服务地址。以下命令以 100 次为整条链路最高请求数，失败请求也计入，续跑沿用原限额。

```powershell
uv run --no-sync python scripts/run_full_e2e.py --real --case A --max-calls 100 --output-dir data/team-real
```

核对配置和风险后输入 RUN。每个待确认节点要求输入该请求的 value JSON 和决定理由。必须由人给出决定，审批需绑定当前 snapshot，风险确认和条件书面证明需另行核实。未批准时可中断并从原目录续跑。失败查看 report.json 的 stage、error 以及对应 Trace，不能将 partial、未测试或浏览器跳过算作最终通过。

## 交付与追溯

- 直接打开 A 的 `project/index.html`。在 project 内运行 `node --test`。验收脚本用 Edge 检查两种宽度，并以独立计算核验八题、错误输入、计分、锁题和重开。
- B 在 project 内运行 `python app.py`，浏览器访问 [本机自习空间](http://127.0.0.1:8080/)。运行 `python -m unittest discover -s tests`。样例数据不代表真实开放状态。
- 在独立终端将 `SE_AGENTS_DATA_DIR` 设为对应输出目录下 session 的绝对路径，再运行 `uv run --no-sync python -m streamlit run integration/app.py --server.address 127.0.0.1`。避免与正在写入的 CLI 同时操作。
- `handoff.zip` 保留原交接契约。`standalone.json` 是经独立编排器验证的计划输入。`matrix.json` 显示需求覆盖和任务证据，`delivery.json` 关联来源版本、任务、文件哈希和项目运行结果。源码验收不产生任务人工签收。
- 两份 Trace 记录模型调用、耗时、用量、阶段、决定、修复与错误。运行模式以 report.json 和 Trace 为准。历史演示应从单独数据目录查看。
- 独立试跑的自动修复会修改试跑副本，当前主流程仅复用其浏览器探针和契约校验，保留现有检查点与修复引擎。无法确认的文件映射需人工核对。
