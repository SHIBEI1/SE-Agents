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
import uuid
from pathlib import Path, PurePosixPath
from typing import Literal
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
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
from integration.secret_guard import redact_secrets
from integration.windows_io import ProcessTreeGuard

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
    errors: list[str] = []
    python = plan.runtime == "python"
    suffixes = ((".html", ".htm") if plan.surface == "static"
                else (".py",) if python else (".js", ".cjs", ".mjs"))
    language = "Python" if python else "JavaScript"
    if plan.entry not in paths or not plan.entry.endswith(suffixes):
        candidates = "、".join(sorted(paths - set(plan.tests)))
        errors.append(
            f"acceptance.entry={plan.entry!r} 必须是 files 中的 {language} 启动文件路径。"
            f"请核对文件清单（{candidates}），填写相对路径。"
        )
    pattern = (r"(?:^|/)test_[^/]+\.py$" if python else
               r"(?:\.test\.(?:js|cjs|mjs)$|(?:^|/)test_[^/]+\.(?:js|cjs|mjs)$)")
    if any(path not in paths or not re.search(pattern, path) for path in plan.tests):
        naming = "test_*.py" if python else "*.test.js、*.test.cjs 或 *.test.mjs"
        errors.append(f"测试须引用文件清单中的 {naming}，且每个文件只列一次。")
    if len(set(plan.tests)) != len(plan.tests):
        errors.append("测试文件路径不得重复。")
    if plan.surface == "static":
        if errors:
            raise ValueError("；".join(dict.fromkeys(errors)))
        return
    if any(
        not step.path.startswith("/") or step.path.startswith(("//", "/\\")) for step in plan.checks
    ):
        errors.append("验收请求必须使用以 / 开头的本机应用路径。")
    available = {"ADMIN_PASSWORD"}
    logged_in_once = False
    registered_usernames: set[str] = set()
    for idx, step in enumerate(plan.checks):
        inputs = [step.path, step.body, step.form, step.headers, step.fields]
        refs = set(re.findall(r"\{\{([A-Za-z0-9_]+)\}\}", json.dumps(inputs)))
        if unknown := refs - available:
            hint = "（管理员密码变量须逐字大写为 {{ADMIN_PASSWORD}}）" if "admin_password" in unknown else ""
            errors.append(f"{step.label} 引用了尚未捕获的变量 {sorted(unknown)}{hint}，只能使用之前步骤保存的值。")
        available.update(step.capture)
        action = auth_action(step.path)
        payload = step.body if isinstance(step.body, dict) else (step.form if isinstance(step.form, dict) else None)
        if step.method == "POST" and action in {"register", "signup"} and 200 <= step.status < 300:
            if payload and isinstance(payload.get("username"), str):
                registered_usernames.add(payload["username"].strip().lower())
            if logged_in_once and idx + 1 < len(plan.checks):
                nxt = plan.checks[idx + 1]
                nxt_action = auth_action(nxt.path)
                nxt_is_auth_switch = nxt.method == "POST" and nxt_action in {
                    "login", "signin", "session", "sessions", "register", "signup", "logout", "signout"
                }
                nxt_clears_cookie = any(
                    k.lower() == "cookie" and not str(v).strip() for k, v in nxt.headers.items()
                )
                if not nxt_is_auth_switch and not nxt_clears_cookie:
                    errors.append(
                        f"{step.label} 在已有登录会话后注册了新账号，但下一步「{nxt.label}」未先执行新账号的登录（POST .../login）："
                        "HTTP 验收共用单个 CookieJar，仅注册不会覆盖旧登录 Cookie，请补充新账号登录步骤。"
                    )
        if step.method == "POST" and action in {"login", "signin", "session", "sessions"} and 200 <= step.status < 300:
            logged_in_once = True
            if payload:
                uname = str(payload.get("username") or "").strip().lower()
                pwd = payload.get("password")
                if (
                    uname == "admin"
                    and uname not in registered_usernames
                    and isinstance(pwd, str)
                    and "{{" not in pwd
                ):
                    errors.append(
                        f"{step.label} 登录内置管理员账号时硬编码了密码，请改用环境变量模板 {{{{ADMIN_PASSWORD}}}}（或先在前面步骤注册该账号）。"
                    )
        if step.capture and not 200 <= step.status < 300:
            errors.append(f"{step.label} 的 capture 需要成功的 JSON 响应；跳转不能用 capture 读取 Location。")
        if plan.surface == "web" and auth_action(step.path) in {"login", "signin", "session", "sessions"}:
            session_id_refs = [
                ref for ref in (*step.capture.values(), *step.fields.keys())
                if isinstance(ref, str) and ref.split(".")[-1].lower() == "session_id"
            ]
            if session_id_refs:
                errors.append(
                    f"{step.label} 不应在网页登录 JSON 中断言或 capture session_id："
                    "HTTP 验收器已自动保留 HttpOnly Set-Cookie 会话，无需在 JSON 响应体暴露 session_id。"
                )
        paths_to_check = [*step.fields, *step.capture.values()]
        invalid_paths = [
            field for field in paths_to_check
            if not re.fullmatch(r"[\w-]+(?:\.[\w-]+)*", field)
        ]
        if invalid_paths:
            shown = "、".join(repr(item) for item in invalid_paths[:3])
            errors.append(
                f"{step.label} 的 fields/capture 包含无效路径 {shown}："
                "只能使用 JSON 字段点路径（例如 items.0.name、status），"
                "禁止使用 $.、方括号或斜杠；网页内容请用 html 断言。"
            )
        if plan.surface == "web" and isinstance(step.body, str) and re.match(r"^[\w.-]+=", step.body):
            errors.append(f"{step.label} 的 HTML 表单需在 form 填写参数对象，body 仅用于 JSON。")
    submitted = False
    form_result = False
    for step in plan.checks:
        submitted |= step.method != "GET" and step.form is not None and 200 <= step.status < 400
        form_result |= submitted and bool(step.html) and 200 <= step.status < 300
    if not any(step.fields and 200 <= step.status < 300 for step in plan.checks) and not (
        plan.surface == "web" and form_result
    ):
        errors.append("请用响应字段，或用表单操作及 HTML 结果检查，断言实际业务数据。")
    if plan.surface == "web" and not any(
        step.html and step.method == "GET" and step.status == 200 for step in plan.checks
    ):
        errors.append("网页项目须包含页面访问和正文内容检查。")
    if errors:
        raise ValueError("；".join(dict.fromkeys(errors)))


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
# Keep the origin of thread-affinity violations and serious runtime errors even if
# a handler converts the exception into an opaque HTTP 500. Never log SQL, request data or locals.
import threading
import sqlite3
thread_errors = {}
hidden_errors = []
hidden_seen = set()
_HIDDEN_EXC_TYPES = (
    TypeError,
    AttributeError,
    NameError,
    UnboundLocalError,
    IndexError,
    ZeroDivisionError,
    ImportError,
    sqlite3.OperationalError,
    sqlite3.ProgrammingError,
)
def trace_sqlite(frame, event, arg):
    if event == "exception":
        exc = arg[1]
        if isinstance(exc, sqlite3.ProgrammingError) and "created in a thread" in str(exc):
            if len(thread_errors) < 8:
                path = pathlib.Path(frame.f_code.co_filename)
                if path.is_relative_to(root):
                    thread_errors.setdefault(str(path.relative_to(root)).replace(chr(92), "/"), frame.f_lineno)
        elif isinstance(exc, _HIDDEN_EXC_TYPES) and len(hidden_errors) < 8:
            path = pathlib.Path(frame.f_code.co_filename)
            if path.is_relative_to(root):
                rel = str(path.relative_to(root)).replace(chr(92), "/")
                if not rel.startswith("tests/") and not path.name.startswith("test_"):
                    entry = f'  File "<tmp>/{rel}", line {frame.f_lineno}, in {frame.f_code.co_name}: {type(exc).__name__}: {str(exc)[:180]}'
                    if entry not in hidden_seen:
                        hidden_seen.add(entry)
                        hidden_errors.append(entry)
    return trace_sqlite
def trace_request(frame, event, arg):
    if frame.f_code.co_filename.startswith(str(root)):
        frame.f_trace_lines = False
        return trace_sqlite
sys.settrace(trace_request)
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

result = unittest.TextTestRunner(verbosity=2, resultclass=CountingResult).run(suite)
sys.settrace(None)
threading.settrace(None)
if not result.wasSuccessful() and thread_errors:
    print("sqlite3.ProgrammingError: SQLite objects created in a thread can only be used in that same thread.",
          json.dumps(thread_errors, ensure_ascii=False), flush=True)
if not result.wasSuccessful() and hidden_errors:
    print("捕获到的项目内异常（可能被 500 兜底吞掉）：", flush=True)
    for line in hidden_errors:
        print(line, flush=True)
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


def _probe_form_validation_errors(page, origin: str, probe_state: dict) -> None:
    """对含密码框与提交按钮的表单做轻量非法短输入提交，校验 422 error.fields 是否渲染到页面。"""
    form_loc = page.locator("form")
    form_count = form_loc.count()
    if not isinstance(form_count, int) or form_count <= 0:
        return
    for idx in range(min(form_count, 4)):
        form = form_loc.nth(idx)
        try:
            if not form.is_visible():
                continue
            pwd_input = form.locator("input[type=password]")
            submit_btn = form.locator("button[type=submit],input[type=submit]")
            if pwd_input.count() == 0 or submit_btn.count() == 0:
                continue
        except Exception:
            continue
        # 跳过纯登录表单，优先探测含更多输入字段的注册/修改密码表单，若仅有密码框也仅做一次短输入探测。
        probe_state["active"] = True
        probe_state["field_errors"] = []
        try:
            text_inputs = form.locator("input[type=text],input[type=email]")
            text_count = text_inputs.count()
            if isinstance(text_count, int) and text_count > 0:
                text_inputs.first.fill("p")
            pwd_input.first.fill("1")
            submit_btn.first.click()
            page.wait_for_timeout(800)
        except Exception:
            continue
        finally:
            probe_state["active"] = False
        field_msgs = probe_state.get("field_errors") or []
        if field_msgs:
            visible_text = page.evaluate("() => document.body ? document.body.innerText : ''")
            if isinstance(visible_text, str) and not any(msg in visible_text for msg in field_msgs):
                raise ValueError(
                    "前端表单提交返回 422 字段校验错误，但页面未展示具体 error.fields 提示，请将字段明细渲染到界面。"
                )
            return


def browser_smoke(plan, root, port, routes):
    if plan.surface == "api":
        return {"status": "skipped", "reason": "纯 API 项目"}
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"status": "skipped", "reason": "未安装 Playwright"}
    errors, console, requests = [], [], []
    probe_state: dict = {"active": False, "field_errors": []}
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
                        req_path = urlsplit(response.url).path
                        if response.status == 404 and req_path == "/favicon.ico":
                            return
                        if probe_state["active"] and response.status == 422:
                            try:
                                payload = response.json()
                                fields = ((payload or {}).get("error") or {}).get("fields")
                                if isinstance(fields, dict):
                                    probe_state["field_errors"].extend(
                                        str(val).strip()
                                        for val in fields.values()
                                        if val is not None and str(val).strip()
                                    )
                            except Exception:
                                pass
                            return
                        # 未登录页面加载时常主动探测会话状态（如 GET /api/admin/session -> 401）以决定展示登录表单。
                        if (
                            response.status == 401
                            and response.request.method == "GET"
                            and auth_action(req_path) in {"session", "sessions", "me", "whoami", "status", "auth"}
                        ):
                            return
                        requests.append(dict(method=response.request.method, url=response.url, status=response.status))

                page.on("console", lambda msg: console.append(msg.text) if msg.type == "error" else None)
                page.on("response", response_error)
                allowed = root.as_uri() + "/" if plan.surface == "static" else origin + "/"
                page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(allowed)
                           else r.abort())
                urls = ([origin + route for route in dict.fromkeys(["/", *routes])]
                        if plan.surface == "web" else [(root / plan.entry).as_uri()])
                for url in urls:
                    response = page.goto(url)
                    if response and not response.ok:
                        raise ValueError(f"页面访问失败 HTTP {response.status}")
                    page.locator("main:visible,h1:visible,form:visible,button:visible,"
                                 "input:visible,[role=main]:visible,canvas:visible").first.wait_for()
                    if page.locator("form input[type=password]").count() and not page.locator(
                        "input:visible,button:visible,a[href]:visible,select:visible,[role=button]:visible"
                    ).count():
                        raise ValueError("页面含登录表单却没有可见交互入口，请检查父容器的 hidden 属性与 CSS。")
                    if page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth") is True:
                        raise ValueError(f"页面存在横向溢出：{url}")
                    if errors or console or requests:
                        raise ValueError((errors or console or requests)[0])
                    if plan.surface == "web":
                        _probe_form_validation_errors(page, origin, probe_state)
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


class ColdStartDirectory:
    """Windows 下避免 tempfile.mkdtemp 因 ACL PermissionError 陷入 2^31 死循环。"""

    def __init__(
        self,
        prefix: str = "se-agents-check-",
        dir: Path | str | None = None,
        *,
        ignore_lock_error: bool = False,
    ):
        parent = Path(dir or tempfile.gettempdir()).resolve()
        path = parent / f"{prefix}{uuid.uuid4().hex[:12]}"
        os.mkdir(path, 0o700)
        self.name = str(path)
        self.ignore_lock_error = ignore_lock_error
        self.cleanup_error: str | None = None

    def __enter__(self) -> str:
        return self.name

    def __exit__(self, exc_type, exc, tb) -> None:
        self.cleanup()

    def cleanup(self) -> None:
        for attempt in range(5):
            try:
                shutil.rmtree(self.name)
                return
            except FileNotFoundError:
                return
            except PermissionError as exc:
                if getattr(exc, "winerror", None) != 32 or attempt == 4:
                    if self.ignore_lock_error and getattr(exc, "winerror", None) == 32:
                        self.cleanup_error = str(exc)
                        return
                    raise
                time.sleep(0.05 * 2**attempt)


def cold_start_directory(*, ignore_lock_error: bool = False):
    """Python may silently fall back to cwd if the OS temp directory is unusable."""
    workspace = Path.cwd().resolve()
    raw_candidates: list[Path] = []
    if explicit := os.environ.get("SE_AGENTS_COLD_START_DIR", "").strip():
        raw_candidates.append(Path(explicit))
    raw_candidates.append(Path(tempfile.gettempdir()))
    if tempfile.tempdir is None:
        for env_name in ("TEMP", "TMP"):
            if value := os.environ.get(env_name, "").strip():
                raw_candidates.append(Path(value))
    raw_candidates.extend((Path.home(), workspace.parent))
    seen: set[Path] = set()
    for parent in raw_candidates:
        try:
            parent = parent.resolve()
            if parent in seen or parent.is_relative_to(workspace):
                continue
            seen.add(parent)
            return ColdStartDirectory(
                prefix="se-agents-check-", dir=parent, ignore_lock_error=ignore_lock_error,
            )
        except OSError:
            continue
    raise OSError("工作区外没有可写的冷启动临时目录，请检查 SE_AGENTS_COLD_START_DIR、TEMP 和 TMP。")


def run_single_python_test(
    files: dict[str, str], test_path: str, *, timeout: float = 35.0,
) -> str:
    """在隔离冷启动目录中单独运行一个 Python 测试文件，用于测试层即时自检与小上下文修复。"""
    if test_path not in files:
        return ""
    with cold_start_directory(ignore_lock_error=True) as directory:
        root = Path(directory).resolve()
        for name, content in files.items():
            target = (root / name).resolve()
            if not target.is_relative_to(root):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
        env.update(
            HOME=str(root),
            USERPROFILE=str(root),
            TMP=str(root),
            TEMP=str(root),
            TMPDIR=str(root),
            NO_COLOR="1",
            JWT_SECRET="local-acceptance-secret",
            ADMIN_PASSWORD="local-acceptance-password",
            PORT=str(port),
            HOST="127.0.0.1",
            DB_PATH=str(root / "single_test.sqlite"),
        )
        command = [sys.executable, "-X", "utf8", "-I", "-S", "-u", "-c", PYTHON_TESTS, test_path]
        with (
            tempfile.TemporaryFile(dir=root.parent) as output,
            ProcessTreeGuard() as tree,
            subprocess.Popen(
                command, cwd=root, env=env, stdin=subprocess.DEVNULL,
                stdout=output, stderr=subprocess.STDOUT,
            ) as proc,
        ):
            tree.attach(proc)
            started = time.monotonic()
            timed_out = False
            try:
                while proc.poll() is None:
                    if time.monotonic() - started > timeout or output.seek(0, os.SEEK_END) > MAX_LOG:
                        timed_out = True
                        break
                    time.sleep(0.15)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                tree.terminate()
                output.seek(0)
                raw = output.read().decode("utf-8", errors="replace").strip()
        metrics = parse_test_metrics(raw)
        if not timed_out and proc.returncode == 0 and metrics.get("passed") and not metrics.get("failed"):
            return ""
        text = raw.replace(str(root), "<tmp>").replace(str(root).replace("\\", "/"), "<tmp>")
        if len(text) > 4000:
            text = text[:1600] + "\n...\n" + text[-2400:]
        if timed_out:
            return f"{test_path} 单文件测试超过 {int(timeout)} 秒超时：\n{text}"
        return text or f"{test_path} 单文件测试失败（exit {proc.returncode}）。"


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
        with cold_start_directory(ignore_lock_error=True) as directory:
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
            test_timeout = max(90, min(150, 40 * len(plan.tests)))
            with (
                tempfile.TemporaryFile(dir=root.parent) as output,
                ProcessTreeGuard() as tree,
                launch(test_command, output) as proc,
            ):
                tree.attach(proc)
                try:
                    while proc.poll() is None:
                        model.store.check_cancel(model.run_id)
                        if time.monotonic() - tick > test_timeout or output.seek(0, os.SEEK_END) > MAX_LOG:
                            raise TimeoutError("自动化测试超过时间或日志大小限制。")
                        time.sleep(0.2)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
                    # 确保测试派生的孤儿服务子进程一并退出，避免 Windows 目录清理 WinError 32。
                    tree.terminate()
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
                    ProcessTreeGuard() as tree,
                    launch(entry_command, output, prefix=entry_prefix) as proc,
                ):
                    tree.attach(proc)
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
                        tree.terminate()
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

    def _resource_prefix(raw_path: str) -> str:
        clean = raw_path.partition("?")[0].rstrip("/")
        return clean.split("/", 2)[1] if clean.count("/") >= 1 and clean.startswith("/") else clean

    written_prefix = None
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

    def _preview(payload: bytes, limit: int = 240) -> str:
        text = " ".join(payload.decode("utf-8", errors="replace").split())
        return redact_secrets(text[:limit])

    def field(body, path, raw_body: bytes = b""):
        current = body
        for key in path.split("."):
            try:
                current = current[int(key)] if isinstance(current, list) else current[key]
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                snippet = _preview(raw_body)
                raise ValueError(
                    f"响应缺少字段 {path}" + (f"（实际响应：{snippet}）" if snippet else "")
                ) from exc
        return current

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
                prefix = _resource_prefix(step.path)
                # 仅当后续写入或删除命中同一资源前缀时，才使先前的重启复查读断言失效。
                if replay is not None and (written_prefix is None or prefix == written_prefix):
                    replay.clear()
                written_prefix = prefix
        elif (written_prefix is not None and replay is not None and step.method == "GET" and 200 <= step.status < 300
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
                    err_snippet = ""
                    try:
                        err_snippet = _preview(response.read(2048))
                    except OSError:
                        pass
                    raise ValueError(
                        f"期望 HTTP {step.status}，实际 {response.status}"
                        + (f"（响应：{err_snippet}）" if err_snippet else "")
                    )
                raw = bytearray()
                while chunk := response.read1(8192):
                    raw.extend(chunk)
                    if len(raw) > MAX_LOG:
                        raise ValueError("响应超过验收大小限制")
                    if time.monotonic() - tick > 5:
                        raise TimeoutError("响应超过验收时间限制")
                    model.store.check_cancel(model.run_id)
                raw_bytes = bytes(raw)
                if step.html:
                    ctype = response.headers.get_content_type()
                    if ctype != "text/html":
                        raise ValueError(f"HTML 页面 Content-Type 期望 text/html，实际 {ctype!r}")
                    decoded = raw_bytes.decode("utf-8", errors="replace")
                    if step.html not in decoded:
                        raise ValueError(
                            f"HTML 页面缺少预期内容 {step.html!r}（页面片段：{_preview(raw_bytes, 200)}）"
                        )
                if step.fields or step.capture:
                    content_type = response.headers.get_content_type()
                    if content_type == "text/html":
                        raise ValueError("此路由返回 HTML。fields 和 capture 需要 JSON 响应，请核对验收契约。")
                    data = json.loads(raw_bytes)
                    for key, expected in step.fields.items():
                        actual = field(data, key, raw_bytes)
                        expected_val = fill(expected)
                        if actual != expected_val:
                            raise ValueError(
                                f"响应字段 {key} 与预期不一致（期望 {expected_val!r}，实际 {actual!r}）"
                            )
                    saved.update({name: field(data, key, raw_bytes) for name, key in step.capture.items()})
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
