from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path, PurePosixPath
from typing import Literal
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import (
    HTTPCookieProcessor,
    HTTPRedirectHandler,
    ProxyHandler,
    Request,
    build_opener,
)

from pydantic import Field, JsonValue, field_validator, model_validator

from integration.models import ModelRunner
from integration.schemas import ProjectAcceptance, Record, Text

MAX_LOG = 200_000
STARTUP_MARKER = "<!-- project-startup -->"


class HttpCheck(Record):
    label: Text
    method: Literal["GET", "POST", "PATCH", "PUT", "DELETE"] = "GET"
    path: Text
    status: int = Field(default=200, ge=100, le=599)
    body: JsonValue = None
    headers: dict[str, str] = Field(default_factory=dict)
    fields: dict[str, JsonValue] = Field(default_factory=dict)
    capture: dict[str, str] = Field(default_factory=dict)
    html: str | None = None
    form: dict[str, str] | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def one_body_format(self):
        if self.form is not None and self.body is not None:
            raise ValueError("同一个请求只能选择 JSON body 或 HTML form。")
        return self


class RuntimeAcceptance(Record):
    runtime: Literal["python", "node"] = "node"
    surface: Literal["web", "api", "static"]
    entry: Text
    tests: list[str] = Field(min_length=1, max_length=10)
    checks: list[HttpCheck] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def required_checks(self):
        if self.surface != "static" and len(self.checks) < 2:
            raise ValueError("HTTP 验收至少需要两个检查。")
        if self.surface == "static" and (self.runtime != "node" or self.checks):
            raise ValueError("静态网页验收仅运行 Node.js 测试，不使用 HTTP 检查。")
        return self

    def startup_args(self) -> list[str]:
        if self.surface == "static":
            raise ValueError("静态网页直接在浏览器打开，没有服务端启动命令。")
        path = PurePosixPath(self.entry)
        module = path.with_suffix("").parts
        if (
            self.runtime == "python"
            and len(module) > 1
            and all(part.isidentifier() for part in module)
        ):
            return ["-m", ".".join(module)]
        return [f"./{self.entry}"]

    def startup_command(self) -> str:
        executable = "python3" if self.runtime == "python" else "node"
        return shlex.join([executable, *self.startup_args()])

    @model_validator(mode="before")
    @classmethod
    def infer_runtime(cls, value):
        if isinstance(value, dict) and "runtime" not in value:
            entry = value.get("entry")
            if isinstance(entry, str) and entry.strip().endswith(".py"):
                return {**value, "runtime": "python"}
        return value

    @field_validator("entry")
    @classmethod
    def normalize_entry(cls, entry: str) -> str:
        # Accept an unambiguous invocation, but keep only its file path.
        command = re.fullmatch(r"(?:node|python3?)\s+([A-Za-z0-9_./\\-]+)", entry)
        if command:
            entry = command[1]
        return entry.replace("\\", "/").removeprefix("./")

    @field_validator("tests", mode="before")
    @classmethod
    def normalize_tests(cls, tests):
        if isinstance(tests, str):
            tests = [tests]
        if not isinstance(tests, list):
            return tests
        return [path.strip().replace("\\", "/").removeprefix("./")
                if isinstance(path, str) else path for path in tests]


def validate_runtime_plan(plan: RuntimeAcceptance, paths: set[str]) -> None:
    python = plan.runtime == "python"
    suffixes = ((".html", ".htm") if plan.surface == "static"
                else (".py",) if python else (".js", ".cjs", ".mjs"))
    language = "Python" if python else "JavaScript"
    if plan.entry not in paths or not plan.entry.endswith(suffixes):
        candidates = "、".join(sorted(paths - set(plan.tests)))
        raise ValueError(
            f"acceptance.entry={plan.entry!r} 必须是 files 中的 {language} 启动文件路径。"
            f"请核对文件清单（{candidates}），填写相对路径。"
        )
    pattern = (r"(?:^|/)test_[^/]+\.py$" if python else
               r"(?:\.test\.(?:js|cjs|mjs)$|(?:^|/)test_[^/]+\.(?:js|cjs|mjs)$)")
    if any(path not in paths or not re.search(pattern, path) for path in plan.tests):
        naming = "test_*.py" if python else "*.test.js、*.test.cjs 或 *.test.mjs"
        raise ValueError(f"测试须引用文件清单中的 {naming}，且每个文件只列一次。")
    if len(set(plan.tests)) != len(plan.tests):
        raise ValueError("测试文件路径不得重复。")
    if plan.surface == "static":
        return
    if any(
        not step.path.startswith("/") or step.path.startswith(("//", "/\\")) for step in plan.checks
    ):
        raise ValueError("验收请求必须使用以 / 开头的本机应用路径。")
    available = {"ADMIN_PASSWORD"}
    for step in plan.checks:
        inputs = [step.path, step.body, step.form, step.headers, step.fields]
        refs = set(re.findall(r"\{\{([A-Za-z0-9_]+)\}\}", json.dumps(inputs)))
        if unknown := refs - available:
            raise ValueError(f"{step.label} 引用了尚未捕获的变量 {sorted(unknown)}，只能使用之前步骤保存的值。")
        available.update(step.capture)
        if step.capture and not 200 <= step.status < 300:
            raise ValueError(f"{step.label} 的 capture 需要成功的 JSON 响应；跳转不能用 capture 读取 Location。")
        paths_to_check = [*step.fields, *step.capture.values()]
        if any(
            not re.fullmatch(r"[\w-]+(?:\.[\w-]+)*", field)
            for field in paths_to_check
        ):
            raise ValueError(
                f"{step.label} 的 fields/capture 只能使用 JSON 字段点路径（例如 items.0.name），"
                "网页内容请用 html 断言。"
            )
        if plan.surface == "web" and isinstance(step.body, str) and re.match(r"^[\w.-]+=", step.body):
            raise ValueError(f"{step.label} 的 HTML 表单需在 form 填写参数对象，body 仅用于 JSON。")
    submitted = False
    form_result = False
    for step in plan.checks:
        submitted |= step.method != "GET" and step.form is not None and 200 <= step.status < 400
        form_result |= submitted and bool(step.html) and 200 <= step.status < 300
    if not any(step.fields and 200 <= step.status < 300 for step in plan.checks) and not (
        plan.surface == "web" and form_result
    ):
        raise ValueError("请用响应字段，或用表单操作及 HTML 结果检查，断言实际业务数据。")
    if plan.surface == "web" and not any(
        step.html and step.method == "GET" and step.status == 200 for step in plan.checks
    ):
        raise ValueError("网页项目须包含页面访问和正文内容检查。")


class SessionExpired(ValueError):
    """A protected read requires a new session after restarting the service."""


def auth_action(path: str) -> str:
    return path.partition("?")[0].rstrip("/").rsplit("/", 1)[-1].lower().replace("-", "").replace("_", "")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


PYTHON_TESTS = """
import json
import pathlib
import sys
import unittest

# Windows cannot unlink SQLite files while an unreachable connection cycle
# still holds a handle. Collect before unittest runs temporary-dir cleanups.
if sys.platform == "win32":
    import gc
    import tempfile
    import time

    # A child server can briefly retain its working directory after wait().
    # Retry only TemporaryDirectory cleanup, never the test or its assertions.
    original_cleanup = tempfile.TemporaryDirectory.cleanup
    def cleanup_after_exit(directory):
        for attempt in range(5):
            try:
                return original_cleanup(directory)
            except PermissionError as exc:
                if getattr(exc, "winerror", None) != 32 or attempt == 4:
                    raise
                time.sleep(0.05 * 2**attempt)
    tempfile.TemporaryDirectory.cleanup = cleanup_after_exit

    original_cleanups = unittest.TestCase.doCleanups
    def collect_then_cleanup(case):
        gc.collect()
        return original_cleanups(case)
    unittest.TestCase.doCleanups = collect_then_cleanup

root = pathlib.Path.cwd()
# Keep the origin of a thread-affinity violation even if a handler converts
# the exception into an opaque HTTP 500. Never log SQL, request data or locals.
import threading
import sqlite3
thread_errors = {}
def trace_sqlite(frame, event, arg):
    if event == "exception" and isinstance(arg[1], sqlite3.ProgrammingError):
        if "created in a thread" in str(arg[1]) and len(thread_errors) < 8:
            path = pathlib.Path(frame.f_code.co_filename)
            if path.is_relative_to(root):
                thread_errors.setdefault(str(path.relative_to(root)).replace(chr(92), "/"), frame.f_lineno)
    return trace_sqlite
def trace_request(frame, event, arg):
    if frame.f_code.co_filename.startswith(str(root)):
        frame.f_trace_lines = False
        return trace_sqlite
threading.settrace(trace_request)
sys.path.insert(0, str(root))
suite = unittest.TestSuite()
for name in sys.argv[1:]:
    path = root / name
    tests = unittest.TestLoader().discover(str(path.parent), pattern=path.name)
    if tests.countTestCases() == 0:
        sys.exit(f"{name} 没有实际运行的测试用例；请提供 unittest.TestCase 的 test_* 方法。")
    suite.addTests(tests)
class CountingResult(unittest.TextTestResult):
    passed = 0
    def addSuccess(self, test):
        self.passed += 1
        super().addSuccess(test)

result = unittest.TextTestRunner(verbosity=1, resultclass=CountingResult).run(suite)
if not result.wasSuccessful() and thread_errors:
    print("sqlite3.ProgrammingError: SQLite objects created in a thread can only be used in that same thread.",
          json.dumps(thread_errors, ensure_ascii=False), flush=True)
print("SE_AGENTS_TEST_SUMMARY", json.dumps({
    "passed": result.passed,
    "failed": len(result.failures) + len(result.errors) + len(result.unexpectedSuccesses),
    "skipped": len(result.skipped) + len(result.expectedFailures),
}), flush=True)
if result.testsRun <= len(result.skipped):
    sys.exit("没有实际运行的测试用例")
sys.exit(0 if result.wasSuccessful() else 1)
"""


def parse_test_metrics(output: str) -> dict[str, int]:
    summary = re.findall(r"^SE_AGENTS_TEST_SUMMARY (.+)$", output, re.M)
    if summary:
        try:
            counts = json.loads(summary[-1])
            return {key: int(counts[key]) for key in ("passed", "failed", "skipped")}
        except (ValueError, TypeError, KeyError):
            return {}
    counts = dict(re.findall(r"^# (pass|fail|skipped|todo) (\d+)\s*$", output, re.M))
    if "pass" not in counts:
        return {}
    return {"passed": int(counts["pass"]), "failed": int(counts.get("fail", 0)),
            "skipped": int(counts.get("skipped", 0)) + int(counts.get("todo", 0))}


def browser_smoke(plan, root, port, routes):
    if plan.surface == "api":
        return {"status": "skipped", "reason": "纯 API 项目"}
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"status": "skipped", "reason": "未安装 Playwright"}
    errors, console, requests = [], [], []
    try:
        with sync_playwright() as driver:
            for channel in (None, "msedge", "chrome"):
                if not channel and not Path(driver.chromium.executable_path).is_file():
                    continue
                try:
                    browser = driver.chromium.launch(headless=True, **({"channel": channel} if channel else {}))
                    break
                except Exception:
                    continue
            else:
                return {"status": "skipped", "reason": "Chromium、Edge 和 Chrome 均不可用"}
            try:
                page = browser.new_page(service_workers="block")
                page.set_default_timeout(5000)
                page.on("pageerror", lambda error: errors.append(str(error)))
                origin = f"http://127.0.0.1:{port}"

                def response_error(response):
                    if response.status >= 400 and response.url.startswith(origin + "/"):
                        requests.append(dict(method=response.request.method, url=response.url, status=response.status))

                page.on("console", lambda msg: console.append(msg.text) if msg.type == "error" else None)
                page.on("response", response_error)
                page.on("requestfailed", lambda req: requests.append(
                    {"url": req.url, "error": req.failure}) if req.resource_type in
                    {"script", "document", "stylesheet", "fetch", "xhr"} else None)
                allowed = root.as_uri() + "/" if plan.surface == "static" else origin + "/"
                page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(allowed)
                           else r.abort())
                urls = ([origin + route for route in dict.fromkeys(["/", *routes])]
                        if plan.surface == "web" else [(root / plan.entry).as_uri()])
                for url in urls:
                    response = page.goto(url)
                    if response and not response.ok:
                        raise ValueError(f"页面访问失败 HTTP {response.status}")
                    expected = [step.html for step in getattr(plan, 'checks', [])
                                if step.method == "GET" and step.html and origin + step.path == url]
                    if expected:
                        for fragment in expected:
                            if "<" not in fragment:
                                page.get_by_text(fragment, exact=False).first.wait_for()
                    if not expected or any("<" in fragment for fragment in expected):
                        page.locator("main:visible,h1:visible,form:visible,button:visible,"
                                     "input:visible,[role=main]:visible,canvas:visible").first.wait_for()
                    if page.locator("form input[type=password]").count() and not page.locator(
                        "input:visible,button:visible,a[href]:visible,select:visible,[role=button]:visible"
                    ).count():
                        raise ValueError("页面含登录表单却没有可见交互入口，请检查父容器的 hidden 属性与 CSS。")
                    if errors or console or requests:
                        raise ValueError((errors or console or requests)[0])
            finally:
                browser.close()
    except Exception as exc:
        return {"status": "failed", "reason": str(exc)[:500], "page_errors": errors[:20],
                "console_errors": console[:20], "failed_requests": requests[:20]}
    return {"status": "passed", "pages": urls}


def snapshot(root, files, plan):
    command = None if plan.surface == "static" else plan.startup_command()
    if "docs/project-contract.json" in files:
        contract = json.loads(files["docs/project-contract.json"])
        if (not isinstance(contract, dict) or contract.get("startup_command") != command
                or RuntimeAcceptance.model_validate(contract.get("acceptance")) != plan):
            raise ValueError("启动命令或验收计划与交付契约不一致")
    hashes = {}
    for name, content in files.items():
        path = (root / name).resolve()
        if not path.is_relative_to(root) or ":" in name or "\\" in name:
            raise ValueError("交付路径越界")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(content.encode())
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"directory": str(root), "startup_command": command, "tests": plan.tests,
            "sha256": hashes, "snapshot_sha256": hashlib.sha256(
                json.dumps(hashes, sort_keys=True).encode()).hexdigest()}


class ColdStartDirectory(tempfile.TemporaryDirectory):
    """Allow a Windows server to release its SQLite handle after process exit."""

    def cleanup(self):
        for attempt in range(5):
            try:
                return super().cleanup()
            except PermissionError as exc:
                if getattr(exc, "winerror", None) != 32 or attempt == 4:
                    raise
                time.sleep(0.05 * 2**attempt)


def cold_start_directory():
    """Python may silently fall back to cwd if the OS temp directory is unusable."""
    workspace = Path.cwd().resolve()
    for parent in (Path(tempfile.gettempdir()), Path.home(), workspace.parent):
        try:
            parent = parent.resolve()
            if parent.is_relative_to(workspace):
                continue
            return ColdStartDirectory(prefix="se-agents-check-", dir=parent)
        except OSError:
            continue
    raise OSError("工作区外没有可写的冷启动临时目录，请检查 TEMP 和 TMP。")


def verify_project(
    model: ModelRunner, files: dict[str, str], plan: RuntimeAcceptance | None, enabled: bool
) -> ProjectAcceptance:
    if not enabled:
        return ProjectAcceptance(status="not_run", summary="本次构建未启用本机运行验收。")
    if plan is None:
        return ProjectAcceptance(status="not_run", summary="该项目类型尚无自动运行验收。")
    python = plan.runtime == "python"
    if not python:
        node = shutil.which("node")
        if not node:
            return ProjectAcceptance(status="not_run", summary="未找到 Node.js 22.18 或更高版本。")
        try:
            version = subprocess.check_output([node, "--version"], timeout=5).decode().strip()
            major, minor, *_ = map(int, version.removeprefix("v").split("."))
        except (OSError, ValueError, subprocess.SubprocessError):
            return ProjectAcceptance(status="not_run", summary="无法识别本机 Node.js 版本。")
        if (major, minor) < (22, 18):
            return ProjectAcceptance(status="not_run", summary="需要 Node.js 22.18 或更高版本。")

    started = time.monotonic()
    logs = []
    evidence = {}
    status: Literal["passed", "failed"] = "failed"
    summary = "项目运行验收未通过。"
    model.store.set_stage(model.run_id, "project_verify")
    try:
        validate_runtime_plan(plan, set(files))
        if not python:
            package = json.loads(files.get("package.json", "{}") if plan.surface == "static" else files["package.json"])
            if not isinstance(package, dict) or any(
                package.get(key)
                for key in (
                    "dependencies",
                    "devDependencies",
                    "optionalDependencies",
                    "peerDependencies",
                )
            ):
                return ProjectAcceptance(
                    status="not_run", summary="本机自动验收支持仅使用 Node.js 内置模块的项目。"
                )
        with cold_start_directory() as directory:
            root = Path(directory).resolve()
            if root.is_relative_to(Path.cwd().resolve()):
                raise ValueError("冷启动目录必须位于工作区之外")
            evidence["cold_start"] = snapshot(root, files, plan)
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
            # Use a fresh environment so application code does not inherit model credentials.
            env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
            env.update(
                {
                    "HOME": str(root),
                    "USERPROFILE": str(root),
                    "TMP": str(root),
                    "TEMP": str(root),
                    "TMPDIR": str(root),
                    "NO_COLOR": "1",
                    "JWT_SECRET": "local-acceptance-secret",
                    "ADMIN_PASSWORD": "local-acceptance-password",
                    "NODE_ENV": "test",
                    "PORT": str(port),
                    "HOST": "127.0.0.1",
                    "DB_PATH": str(root / "acceptance.sqlite"),
                }
            )
            args = (
                [sys.executable, "-X", "utf8", "-I", "-S", "-u"]
                if python
                else [
                    node,
                    "--permission",
                    f"--allow-fs-read={root}",
                    f"--allow-fs-write={root}",
                ]
            )

            def launch(command, output, *, prefix=args):
                model.store.check_cancel(model.run_id)
                return subprocess.Popen(
                    [*prefix, *command],
                    cwd=root,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                )

            def tail(output):
                size = output.seek(0, os.SEEK_END)
                # Repeated setup failures often bury the first causal traceback.
                output.seek(0)
                head = output.read(3000) if size > 8000 else b""
                if head:
                    output.seek(size - 5000)
                    head += b"\n...\n"
                return (head + output.read()).decode("utf-8", errors="replace").strip()

            test_command = (
                ["-c", PYTHON_TESTS, *plan.tests]
                if python
                else [
                    "--test",
                    "--experimental-test-isolation=none",
                    "--test-reporter=tap",
                    *[f"./{path}" for path in plan.tests],
                ]
            )
            entry_prefix = [sys.executable, "-X", "utf8", "-S", "-u"] if python else args
            tick = time.monotonic()
            model.store.activity(
                model.run_id, "运行项目自动化测试", kind="check",
                state="running", subject="自动化测试",
            )
            with (
                tempfile.TemporaryFile(dir=root.parent) as output,
                launch(test_command, output) as proc,
            ):
                try:
                    while proc.poll() is None:
                        model.store.check_cancel(model.run_id)
                        if time.monotonic() - tick > 60 or output.seek(0, os.SEEK_END) > MAX_LOG:
                            raise TimeoutError("自动化测试超过时间或日志大小限制。")
                        time.sleep(0.2)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
                    result = tail(output)
                    logs.append(result)
                metrics = evidence["test_metrics"] = parse_test_metrics(result)
                if proc.returncode or not metrics.get("passed") or metrics["failed"]:
                    missing = re.findall(r"ModuleNotFoundError: No module named ['\"]([^'\"]+)['\"]", result)
                    if missing:
                        raise ValueError(f"自动化测试无法导入模块：{'、'.join(sorted(set(missing)))}。")
                    raise ValueError("项目测试未通过，或实际通过的测试数为零。")
            model.store.activity(
                model.run_id, "项目自动化测试通过", time.monotonic() - tick,
                kind="check", state="passed", subject="自动化测试",
            )
            if plan.surface == "static":
                smoke = browser_smoke(plan, root, port, [])
                evidence["browser_smoke"] = smoke
                if smoke["status"] == "failed":
                    raise ValueError(json.dumps(smoke, ensure_ascii=False))
                return ProjectAcceptance(
                    **evidence, status="passed",
                    summary="静态网页的 Node.js 自动化测试通过；浏览器交互与实际打印仍需人工验证。",
                    output="\n\n".join(logs)[-12000:], elapsed=time.monotonic() - started,
                )

            startup = f"按 README 启动：{plan.startup_command()}"
            entry_command = plan.startup_args()
            model.store.activity(model.run_id, startup, kind="check", state="running", subject="启动")
            logs.append(startup)
            logs.append("验收环境通过 HOST、PORT 和 DB_PATH 指定监听地址、端口和独立数据库。")
            session = build_opener(ProxyHandler({}), NoRedirect(), HTTPCookieProcessor())
            saved = {"ADMIN_PASSWORD": "local-acceptance-password"}
            replay = []

            def serve(checks, *, restart=False):
                with (
                    tempfile.TemporaryFile(dir=root.parent) as output,
                    launch(entry_command, output, prefix=entry_prefix) as proc,
                ):
                    try:
                        try:
                            routes = check_http(model, checks, port, proc, logs, output, session, saved,
                                                None if restart else replay)
                        except SessionExpired:
                            if not restart or not login:
                                raise
                            logs.append("旧会话已失效，重新登录后复查同一查询。")
                            auth, inputs = login
                            check_http(model, plan.model_copy(update={"checks": [auth]}), port, proc, logs,
                                       output, session, inputs, None)
                            saved.update({key: inputs[key] for key in auth.capture})
                            routes = check_http(model, checks, port, proc, logs, output, session, saved, None)
                            evidence["persistence_check"]["reauthenticated"] = True
                        if not restart:
                            smoke = evidence["browser_smoke"] = browser_smoke(plan, root, port, routes)
                            if smoke["status"] == "failed":
                                raise ValueError(json.dumps(smoke, ensure_ascii=False))
                        return routes
                    finally:
                        if proc.poll() is None:
                            proc.terminate()
                            try:
                                proc.wait(timeout=3)
                            except subprocess.TimeoutExpired:
                                proc.kill()
                                proc.wait()
                        if server_log := tail(output):
                            logs.append(server_log)

            serve(plan)
            if replay:
                step, saved, login = replay[-1]
                evidence["persistence_check"] = dict(status="failed", label=step.label)
                logs.append(f"服务重启后复查：{step.label}")
                try:
                    serve(plan.model_copy(update={"checks": [step]}), restart=True)
                except (OSError, ValueError) as exc:
                    reason = (f"服务重启后登录会话失效：{exc}" if isinstance(exc, SessionExpired)
                              else f"服务重启后数据未持久化到 SQLite 或复查失败：{exc}")
                    evidence["persistence_check"]["reason"] = reason
                    raise ValueError(reason) from exc
                evidence["persistence_check"]["status"] = "passed"
        status = "passed"
        summary = f"{'Python' if python else 'Node.js'} 项目测试和 {len(plan.checks)} 项 HTTP 验收均通过。"
    except (KeyError, OSError, ValueError) as exc:
        summary = str(exc) or summary
        logs.append(summary)
        model.store.activity(
            model.run_id, str(exc), time.monotonic() - started, kind="check", state="failed",
        )
    return ProjectAcceptance(
        **evidence, status=status,
        summary=summary,
        output="\n\n".join(logs)[-12000:],
        elapsed=time.monotonic() - started,
    )


def check_http(model, plan, port, proc, logs, output, opener, saved, replay):
    start = time.monotonic()
    while True:
        model.store.check_cancel(model.run_id)
        if proc.poll() is not None:
            raise ValueError("服务启动后退出。")
        if time.monotonic() - start > 15 or output.seek(0, os.SEEK_END) > MAX_LOG:
            raise TimeoutError("服务未能按时启动。")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                break
        except OSError:
            time.sleep(0.2)
    model.store.activity(
        model.run_id, "服务已启动", time.monotonic() - start,
        kind="check", state="passed", subject="启动",
    )

    written = False
    login = None
    routes = []

    def fill(value):
        if isinstance(value, str):
            if match := re.fullmatch(r"\{\{([A-Za-z0-9_]+)\}\}", value):
                return saved[match[1]]
            return re.sub(r"\{\{([A-Za-z0-9_]+)\}\}", lambda m: str(saved[m[1]]), value)
        if isinstance(value, list):
            return [fill(item) for item in value]
        if isinstance(value, dict):
            return {key: fill(item) for key, item in value.items()}
        return value

    def field(body, path):
        for key in path.split("."):
            body = body[int(key)] if isinstance(body, list) else body[key]
        return body

    for step in plan.checks:
        model.store.check_cancel(model.run_id)
        if output.seek(0, os.SEEK_END) > MAX_LOG:
            raise TimeoutError("服务日志超过大小限制。")
        if step.method != "GET" and 200 <= step.status < 400:
            action = auth_action(step.path)
            if step.method == "POST" and action in {"login", "signin", "session", "sessions"}:
                login = (step, saved.copy())
            elif action in {"logout", "signout"} or (
                action in {"session", "sessions"} and step.method == "DELETE"
            ):
                login = None
            else:
                written = True
                # A subsequent write invalidates assertions about the earlier state.
                if replay is not None:
                    replay.clear()
        elif (written and replay is not None and step.method == "GET" and 200 <= step.status < 300
              and (step.fields or step.html)):
            # A final page-shell smoke check must not displace the business data read.
            if step.fields or not replay or not replay[-1][0].fields:
                replay[:] = [(step, saved.copy(), login)]
        tick = time.monotonic()
        try:
            headers = {key: str(value) for key, value in fill(step.headers).items()}
            if step.form is not None:
                headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
                body = urlencode(fill(step.form)).encode()
            elif step.body is not None:
                headers.setdefault("Content-Type", "application/json")
                body = json.dumps(fill(step.body)).encode()
            else:
                body = None
            path = fill(step.path)
            if (
                not isinstance(path, str)
                or not path.startswith("/")
                or any(char in path for char in ("\r", "\n", "\\", "#"))
            ):
                raise ValueError("验收路径无效")
            request = Request(
                f"http://127.0.0.1:{port}" + quote(path, safe="/?=&%:+,;@!$()*~"),
                data=body,
                headers=headers,
                method=step.method,
            )
            try:
                response = opener.open(request, timeout=3)
            except HTTPError as exc:
                response = exc
            with response:
                if response.status != step.status:
                    if replay is None and step.method == "GET" and (
                        response.status in {401, 403} or (300 <= response.status < 400
                            and auth_action(response.headers.get("Location", "")) in {"login", "signin"})
                    ):
                        raise SessionExpired(f"{step.label} 返回 HTTP {response.status}")
                    raise ValueError(f"期望 HTTP {step.status}，实际 {response.status}")
                raw = bytearray()
                while chunk := response.read1(8192):
                    raw.extend(chunk)
                    if len(raw) > MAX_LOG:
                        raise ValueError("响应超过验收大小限制")
                    if time.monotonic() - tick > 5:
                        raise TimeoutError("响应超过验收时间限制")
                    model.store.check_cancel(model.run_id)
                if step.html and (
                    response.headers.get_content_type() != "text/html"
                    or step.html not in raw.decode("utf-8")
                ):
                    raise ValueError("HTML 页面缺少预期内容")
                if step.fields or step.capture:
                    content_type = response.headers.get_content_type()
                    if content_type == "text/html":
                        raise ValueError("此路由返回 HTML。fields 和 capture 需要 JSON 响应，请核对验收契约。")
                    data = json.loads(raw)
                    for key, expected in step.fields.items():
                        if field(data, key) != fill(expected):
                            raise ValueError(f"响应字段 {key} 与预期不一致")
                    saved.update({name: field(data, key) for name, key in step.capture.items()})
        except SessionExpired:
            raise
        except (ValueError, KeyError, TypeError, IndexError, OSError) as exc:
            model.store.activity(
                model.run_id, f"{step.label} · 失败", time.monotonic() - tick,
                kind="check", state="failed", subject=step.label,
            )
            raise ValueError(f"{step.label}：{exc}") from exc
        model.store.activity(
            model.run_id, f"{step.label} · 通过", time.monotonic() - tick,
            kind="check", state="passed", subject=step.label,
        )
        logs.append(f"通过：{step.label}")
        if step.html and step.method == "GET" and step.status == 200:
            routes.append(path)
    return routes
