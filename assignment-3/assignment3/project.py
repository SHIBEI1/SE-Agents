from __future__ import annotations

import ast
import ctypes
import errno
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import tomllib
import uuid
from collections.abc import Callable, Sequence, Set
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, suppress
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath, PureWindowsPath

from pydantic import ConfigDict, Field, JsonValue, field_validator

from assignment3.acceptance import (
    STARTUP_MARKER,
    RuntimeAcceptance,
    validate_runtime_plan,
    verify_project,
)
from assignment3.contracts_check import build_interface_index, check_cross_file_contracts
from integration import prompts
from integration.context_budget import ContextBudgetExceeded, estimate_tokens
from integration.models import BuildModelTimeout, ModelError, ModelOutputTruncated, ModelRunner
from integration.schemas import (
    DesignQuestion,
    ProjectAcceptance,
    ProjectBuild,
    ProjectBuildResult,
    Record,
    Text,
    canonical,
    digest,
)
from integration.secret_guard import redact_secrets
from integration.storage import BudgetLimit
from integration.windows_io import is_reparse_point, publish_windows_directory

MARKER = ".se-agents-build.json"
DESIGN = "docs/approved-design.md"
CHECKS = "docs/build-checks.md"
CONTRACTS = "docs/project-contract.json"
RESERVED = {MARKER, DESIGN, CHECKS, CONTRACTS}
FILE_LIMIT = 40_000
PROJECT_LIMIT = 600_000
MARKER_LIMIT = 120_000
COMPONENT = re.compile(r"[A-Za-z0-9_.@+()\[\]-]+")


class PlannedFile(Record):
    model_config = ConfigDict(extra="ignore")

    path: Text
    purpose: Text
    dependencies: list[str] = Field(max_length=8)


class Plan(Record):
    model_config = ConfigDict(extra="ignore")

    contracts: str | list[JsonValue] | dict[str, JsonValue]
    files: list[PlannedFile] = Field(min_length=3, max_length=48)
    acceptance: RuntimeAcceptance | None = None

    @field_validator("files", mode="before")
    @classmethod
    def normalize_file_manifest(cls, value):
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                raise ValueError("files 必须是文件对象的 JSON 数组，不能是目录树、Markdown 或说明文本。") from None
        if isinstance(value, dict):
            entries = []
            for path, metadata in value.items():
                if not isinstance(metadata, dict):
                    raise ValueError("files 路径映射的值必须包含 purpose 和 dependencies，不能只有文件名或用途文本。")
                if "path" in metadata and metadata["path"] != path:
                    raise ValueError("files 映射键与条目的 path 不一致。")
                entries.append({**metadata, "path": path})
            # A JSON object's key order is not a dependency order (canonical
            # serialization sorts keys). Order complete mappings by their graph.
            if all(isinstance(entry.get("dependencies"), list)
                   and all(isinstance(ref, str) for ref in entry["dependencies"]) for entry in entries):
                remaining = {entry["path"]: entry for entry in entries}
                ordered = []
                known = set(remaining)
                if any(set(entry["dependencies"]) - known for entry in entries):
                    raise ValueError("files 的 dependencies 引用了文件清单中不存在的路径。")
                while remaining:
                    ready = [entry for entry in remaining.values()
                             if not set(entry["dependencies"]) & remaining.keys()]
                    if not ready:
                        raise ValueError("files 的 dependencies 存在循环依赖。")
                    for entry in ready:
                        ordered.append(entry)
                        del remaining[entry["path"]]
                entries = ordered
            value = entries
        if not isinstance(value, list):
            raise ValueError("files 必须是 JSON 数组，每项包含 path、purpose、dependencies。")
        return value

    @field_validator("contracts")
    @classmethod
    def validate_contracts(cls, value: str | list | dict) -> str | list | dict:
        if isinstance(value, str):
            value = value.strip()
        if not value:
            raise ValueError("共享契约不能为空。")
        if len(canonical(value)) > 12_000:
            raise ValueError("共享契约过长，请精简到 12,000 字符以内。")
        return value


class SourceFile(Record):
    model_config = ConfigDict(extra="ignore")

    content: str = Field(min_length=1, max_length=FILE_LIMIT)


class TestCasePlan(Record):
    name: str = Field(min_length=1, max_length=120)
    goal: Text


class TestFilePlan(Record):
    setup: str = Field(max_length=8000)
    cases: list[TestCasePlan] = Field(min_length=1, max_length=8)

    @field_validator("cases")
    @classmethod
    def unique_cases(cls, value):
        if len({item.name for item in value}) != len(value):
            raise ValueError("测试分组名称不能重复。")
        return value


class TestSourcePart(Record):
    content: str = Field(min_length=1, max_length=6000)


def check_javascript(path: str, content: str) -> None:
    if node := shutil.which("node"):
        result = subprocess.run(
            [node, "--input-type=module", "--check"], input=content,
            capture_output=True, encoding="utf-8", errors="replace", timeout=10,
        )
        if result.returncode:
            raise ValueError(f"{path} JavaScript 语法错误：{result.stderr[:1200]}")


def check_test_setup(entry: PlannedFile, setup: str, dependencies: dict[str, str]) -> None:
    """Load test helpers before spending model calls on dependent test groups."""
    node = shutil.which("node")
    if not node:
        return
    version = subprocess.check_output([node, "--version"], timeout=5).decode().strip()
    if tuple(map(int, version.removeprefix("v").split(".")[:2])) < (22, 18):
        return
    with tempfile.TemporaryDirectory(prefix="se-agents-test-setup-") as directory:
        root = Path(directory).resolve()
        for name, content in {**dependencies, entry.path: setup}.items():
            check_path(name)
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        wrapper = (
            f"const helpers = await import({json.dumps((root / entry.path).as_uri())});\n"
            "for (const [name, value] of Object.entries(helpers)) {\n"
            " if (value === undefined) throw new Error(`测试准备导出 ${name} 为 undefined；"
            "vm 顶层 const/let 必须在同一上下文执行访问表达式取引用，不能通过 context 属性读取。`);\n}"
        )
        env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR") if key in os.environ}
        env.update({key: str(root) for key in ("HOME", "USERPROFILE", "TMP", "TEMP", "TMPDIR")})
        try:
            result = subprocess.run(
                [node, "--permission", f"--allow-fs-read={root}", f"--allow-fs-write={root}",
                 "--input-type=module", "-e", wrapper],
                cwd=root, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=10,
            )
        except subprocess.TimeoutExpired:
            raise ValueError("测试公共准备执行超过 10 秒；移除持续计时器，确保初始化能够结束。") from None
        if result.returncode:
            raise ValueError(f"测试公共准备实际执行失败，请一次补齐 DOM 模拟及 vm 引用：{result.stderr[-2000:]}")


def generate_test_parts(
    model: ModelRunner, entry: PlannedFile, dependencies: dict, contracts, choices,
    *, repair_context: dict | None = None, verify_locally: bool = False,
) -> SourceFile:
    compact = {
        path: re.sub(r"<style\b[^>]*>.*?</style\s*>", "<!-- 样式省略，交互逻辑保留 -->", source,
                     flags=re.IGNORECASE | re.DOTALL) if path.endswith((".html", ".htm")) else source
        for path, source in dependencies.items()
    }
    context = {"当前文件": entry.model_dump(), "共享契约": contracts, "依赖源码": compact,
               "用户确认的构建取舍": choices}
    outline_context = context.copy()
    if repair_context:
        outline_context["上次测试及失败原因"] = repair_context

    def check_outline(value):
        check_javascript(entry.path, value.setup)
        if verify_locally:
            model.store.check_cancel(model.run_id)
            check_test_setup(entry, value.setup, dependencies)

    outline = model.run("project_test_outline", "tech", outline_context, TestFilePlan, check_outline)

    def generate(case):
        def check(part):
            if not re.search(r"\b(?:test|it|describe)\s*\(", part.content):
                raise ValueError("每组必须包含实际注册的 test()/it()/describe() 测试，不能仅返回辅助函数或说明。")
            check_javascript(entry.path, outline.setup + "\n{\n" + part.content + "\n}\n")
        part = model.run("project_test_case", "tech", {
            **context, "公共准备代码": outline.setup, "本组测试": case.model_dump(),
        }, TestSourcePart, check)
        model.store.activity(model.run_id, f"已生成测试分组：{case.name}",
                             kind="test_part", state="completed", subject=entry.path)
        return "{\n" + part.content + "\n}"

    with ThreadPoolExecutor(max_workers=model.config.concurrency) as pool:
        parts = list(pool.map(generate, outline.cases))
    combined = outline.setup + "\n" + "\n".join(parts) + "\n"
    check_javascript(entry.path, combined)
    return SourceFile(content=combined)


class HtmlTail(Record):
    tail: str = Field(min_length=1, max_length=10000)


def incomplete_html_prefix(path: str, content: str) -> str | None:
    if PurePosixPath(path).suffix.lower() not in {".html", ".htm"} or "</html>" in content.casefold():
        return None
    scripts = list(re.finditer(r"<script\b[^>]*>", content, re.IGNORECASE))
    if not scripts or "<body" not in content[:scripts[-1].start()].casefold():
        return None
    prefix = content[:scripts[-1].start()]
    try:
        validate_source(path, SourceFile(content=prefix + "</body></html>"))
    except ValueError:
        return None
    return prefix


class ProjectRepairError(ModelError):
    pass


class SourceEdit(Record):
    start_line: int = Field(ge=1, strict=True)
    end_line: int = Field(ge=1, strict=True)
    new: str = Field(max_length=8000)


class SourcePatch(Record):
    edits: list[SourceEdit] = Field(min_length=1, max_length=8)


def apply_source_patch(original: str, patch: SourcePatch) -> SourceFile:
    lines = original.splitlines(keepends=True)
    spans = []
    for index, edit in enumerate(patch.edits):
        if not 1 <= edit.start_line <= edit.end_line <= len(lines):
            raise ValueError(
                f"edits[{index}] 行号无效：须满足 1 <= start_line <= end_line <= {len(lines)}。"
            )
        start = sum(map(len, lines[:edit.start_line - 1]))
        end = sum(map(len, lines[:edit.end_line]))
        replacement = edit.new
        if replacement and lines[edit.end_line - 1].endswith("\n") and not replacement.endswith("\n"):
            replacement += "\r\n" if lines[edit.end_line - 1].endswith("\r\n") else "\n"
        spans.append((start, end, replacement))
    spans.sort()
    if any(left[1] > right[0] for left, right in zip(spans, spans[1:])):
        raise ValueError("补丁的修改范围相互重叠，请合并这些修改。")
    updated = original
    for start, end, replacement in reversed(spans):
        updated = updated[:start] + replacement + updated[end:]
    if updated == original:
        raise ValueError("补丁未改变文件，请修复所列问题。")
    return SourceFile(content=updated)


class Finding(Record):
    path: Text
    issue: Text


class Review(Record):
    findings: list[Finding] = Field(max_length=5)


class ReviewChoice(DesignQuestion):
    paths: list[Text] = Field(min_length=1, max_length=8)


class InitialReview(Review):
    choice: ReviewChoice | None = None


def project_destination(raw: str) -> Path:
    path = Path(raw.strip()).expanduser()
    if not path.is_absolute() or not path.name or path.name == "..":
        raise ValueError("请填写项目的完整目录路径。")
    path = path.parent.resolve() / path.name
    if path.is_symlink() or is_reparse_point(path) or (path.exists() and not path.is_dir()):
        raise ValueError("目标路径必须是可用的目录。")
    for parent in path.parents:
        if parent.exists():
            if not parent.is_dir():
                raise ValueError(f"项目路径经过了非目录文件：{parent}")
            break
    return path


def check_path(raw: str) -> None:
    parts = raw.split("/")
    if len(raw) > 220 or any(
        not COMPONENT.fullmatch(part)
        or PureWindowsPath(part).is_reserved()
        or part.endswith(".")
        or part in {".", "..", ".git", ".venv", "node_modules", "__pycache__"}
        or (part.startswith(".env") and part != ".env.example")
        for part in parts
    ):
        raise ValueError(f"不允许的项目文件路径：{raw}")


def validate_plan(plan: Plan) -> None:
    seen: set[str] = set()
    previous_paths: set[str] = set()
    for entry in plan.files:
        path = entry.path
        check_path(path)
        normalized = path.casefold()
        if (
            normalized in RESERVED
            or normalized in seen
            or any(
                previous.startswith(normalized + "/") or normalized.startswith(previous + "/")
                for previous in seen | RESERVED
            )
        ):
            raise ValueError(f"文件路径重复、冲突或为保留路径：{path}")
        if not set(entry.dependencies).issubset(previous_paths):
            raise ValueError(f"{path} 的依赖须引用已经列出的文件。")
        seen.add(normalized)
        previous_paths.add(path)
    if "README.md" not in previous_paths:
        raise ValueError("文件计划缺少 README.md。")
    if plan.acceptance:
        if plan.acceptance.runtime == "node" and plan.acceptance.surface != "static" and "package.json" not in previous_paths:
            raise ValueError("Node.js 验收需要 package.json。")
        validate_runtime_plan(plan.acceptance, previous_paths)
    if not any(
        (
            path.startswith(("tests/", "test/"))
            or any(part in {"tests", "test", "__tests__", "spec"} for part in path.split("/")[:-1])
            or re.search(r"(^|[/_.-])tests?([/_.-]|$)|tests?\.[a-z]+$", path)
        )
        and PurePosixPath(path).suffix not in {"", ".md", ".txt", ".json", ".toml", ".yaml", ".yml"}
        for path in seen
    ):
        raise ValueError("文件计划须包含可执行的自动化测试源文件。")


def validate_source(path: str, source: SourceFile) -> None:
    content = source.content
    if not content.strip() or "\x00" in content or len(content.encode("utf-8")) > FILE_LIMIT:
        raise ValueError(f"{path} 为空或超过单文件大小限制，请拆分实现。")
    extension = PurePosixPath(path).suffix.lower()
    if extension in {".html", ".htm"}:
        class DocumentCheck(HTMLParser):
            def __init__(self):
                super().__init__()
                self.opened = set()
                self.closed = set()
                self.scripts = 0
                self.inline = []
                self.current_script = None

            def handle_starttag(self, tag, attrs):
                self.opened.add(tag)
                if tag == "script":
                    self.scripts += 1
                    attrs = dict(attrs)
                    if not attrs.get("src") and attrs.get("type", "").lower() in {
                        "", "module", "text/javascript", "application/javascript",
                    }:
                        self.current_script = []

            def handle_data(self, data):
                if self.current_script is not None:
                    self.current_script.append(data)

            def handle_endtag(self, tag):
                self.closed.add(tag)
                if tag == "script":
                    self.scripts -= 1
                    if self.current_script is not None:
                        self.inline.append("".join(self.current_script))
                        self.current_script = None

        document = DocumentCheck()
        document.feed(content)
        if "html" in document.opened and not {"body", "html"} <= document.closed:
            raise ValueError(f"{path} HTML 文档不完整，缺少 </body> 或 </html>。请输出完整紧凑页面，"
                             "删除大型内嵌第三方库，使用浏览器原生能力；不能交付截断源码。")
        if document.scripts:
            raise ValueError(f"{path} 的 script 标签未闭合。请补全脚本，勿内嵌大型第三方库。")
        for index, script in enumerate(document.inline, 1):
            check_javascript(f"{path} 内联脚本 {index}", script)
    if extension in {".js", ".mjs", ".cjs"}:
        check_javascript(path, content)
    try:
        if extension == ".py":
            compile(content, path, "exec", dont_inherit=True)
        elif extension == ".json":
            json.loads(content)
        elif extension == ".toml":
            tomllib.loads(content)
    except SyntaxError as exc:
        location = f"第 {exc.lineno} 行" if exc.lineno else "位置未知"
        if exc.text:
            location += f"（源码 {exc.text.strip()[:200]!r}）"
        raise ValueError(f"{path} 语法错误：{location} {exc.msg}。") from exc
    except ValueError as exc:
        raise ValueError(f"{path} 语法错误：{exc}") from exc


def validate_python_imports(path: str, content: str, local_modules: Set[str]) -> None:
    imported = set()
    for statement in ast.walk(ast.parse(content, filename=path)):
        if isinstance(statement, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in statement.names)
        elif isinstance(statement, ast.ImportFrom) and statement.level == 0 and statement.module:
            imported.add(statement.module.split(".")[0])
    if unavailable := imported - sys.stdlib_module_names - local_modules:
        raise ValueError(
            f"{path} 导入了本机验收无法加载的模块：{'、'.join(sorted(unavailable))}。"
            "请使用 Python 标准库或文件计划内的模块；测试请使用 unittest。"
        )


def file_context(report: str) -> str:
    """Keep the binding requirements and contracts when generating individual files."""
    if len(report) < 20_000:
        return report
    sections = re.split(r"(?m)(?=^## )", report)
    headings = ("详细需求与验收标准", "接口与集成契约", "安全、并发与故障处理", "设计修订与复核",
                "约束", "目标、角色与版本范围", "数据模型与状态流转", "接口契约", "首版范围与人工决策")
    selected = [part for part in sections if part.split("\n", 1)[0].removeprefix("## ").strip() in headings]
    if not all(any(s.startswith("## " + key + "\n") for s in selected) for key in headings[:3]):
        return report
    return "\n".join(selected)


class CombinedReview(InitialReview):
    findings: list[Finding]


def review_batches(files, tests, limit):
    """Keep each file whole. Tests and documentation have separate review contracts."""
    groups = {"代码规范与接口": [], "测试覆盖与断言": [], "说明文档与启动命令": []}
    for path in files:
        name = PurePosixPath(path.lower())
        if name.suffix in {".md", ".txt", ".rst"}:
            group = "说明文档与启动命令"
        elif (path in tests or name.name.startswith("test_") or ".test." in name.name
              or set(name.parts) & {"tests", "test", "__tests__"}):
            group = "测试覆盖与断言"
        else:
            group = "代码规范与接口"
        groups[group].append(path)
    for group, paths in groups.items():
        batch, size = [], 0
        for path in paths:
            cost = estimate_tokens({path: files[path]})
            if batch and (size + cost > limit or len(batch) >= 4):
                yield group, batch
                batch, size = [], 0
            batch.append(path)
            size += cost
        if batch:
            yield group, batch


def check_review_scope(result, files):
    paths = {item.path for item in result.findings}
    if getattr(result, "choice", None):
        paths.update(result.choice.paths)
    if paths - set(files):
        raise ValueError("本批只能报告当前源码中的文件，不得指定其他批次的文件。")
    if any(len(item.issue) > 600 for item in result.findings):
        raise ValueError("每项问题限 600 字，请只保留触发条件、定位和实际影响。")


def review_sources(model, payload, schema, validate):
    """Keep whole files intact. Split only when the local context guard rejects input."""
    try:
        def scoped(result):
            check_review_scope(result, payload["源码"])
            if validate:
                validate(result)

        result = model.run("project_review", "devil", payload, schema, scoped)
        scoped(result)
        return result
    except ContextBudgetExceeded:
        files = payload["源码"]
        report = file_context(payload["已确认报告"])
        if report != payload["已确认报告"]:
            return review_sources(model, {**payload, "已确认报告": report}, schema, validate)
        if len(files) < 2:
            raise
    names = list(files)
    middle = len(names) // 2
    findings = []
    choice = None
    for group in (names[:middle], names[middle:]):
        part = {**payload, "源码": {path: files[path] for path in group},
                "完整文件清单": payload.get("完整文件清单", names),
                "分批审查": "仅报告本批源码中可证实的问题，不得因其他批次未提供而判定文件缺失。"}
        if choice:
            part["允许提出用户取舍"] = False
        result = review_sources(model, part, Review if choice else schema, validate)
        findings.extend(result.findings)
        choice = choice or getattr(result, "choice", None)
    return CombinedReview(findings=findings, choice=choice)


LAYERS = ("layer_0_core", "layer_1_backend", "layer_2_frontend", "layer_3_tests_and_docs")


def partition_plan_layers(files: list[PlannedFile], acceptance: RuntimeAcceptance | None) -> list[tuple[str, list[PlannedFile]]]:
    def rank(entry):
        path = PurePosixPath(entry.path.lower())
        if (acceptance and entry.path in acceptance.tests or path.suffix == ".md"
                or set(path.parts) & {"tests", "test", "__tests__", "spec"}
                or ".test." in path.name or path.name.startswith("test_")):
            return 3
        if acceptance and entry.path == acceptance.entry and acceptance.surface != "static":
            return 1
        if path.suffix in {".html", ".htm", ".css"} or set(path.parts) & {"static", "templates", "public", "frontend"}:
            return 2
        if path.suffix in {".sql", ".toml", ".json"} or path.stem in {"db", "database", "models", "storage", "config", "schema"}:
            return 0
        if path.suffix in {".js", ".mjs", ".cjs"} and acceptance and acceptance.surface == "static":
            return 2
        return 1

    # validate_plan guarantees a topological input. Promote prerequisites transitively.
    ranks = {entry.path: rank(entry) for entry in files}
    for entry in reversed(files):
        for dependency in entry.dependencies:
            ranks[dependency] = min(ranks[dependency], ranks[entry.path])
    return [(name, group) for n, name in enumerate(LAYERS)
            if (group := [entry for entry in files if ranks[entry.path] == n])]


def backend_smoke(files: dict[str, str], plan: RuntimeAcceptance) -> str:
    with tempfile.TemporaryDirectory(prefix="se-backend-") as directory:
        root = Path(directory).resolve()
        for path, content in files.items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf8")
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
        env.update(HOME=str(root), USERPROFILE=str(root), TEMP=str(root), TMP=str(root),
                   DB_PATH=str(root / "acceptance.sqlite"), PORT="0", HOST="127.0.0.1",
                   JWT_SECRET="local-acceptance-secret", ADMIN_PASSWORD="local-acceptance-password")
        if plan.runtime == "python":
            module = ".".join(PurePosixPath(plan.entry).with_suffix("").parts)
            probe = f"import importlib;importlib.import_module({module!r})"
            if "/" not in plan.entry and f"{module}/__init__.py" in files:
                # Importing the package would skip the actual launch script.
                probe = f"import runpy;runpy.run_path({plan.entry!r})"
            command = [sys.executable, "-I", "-S", "-X", "utf8", "-c",
                       f"import sys;sys.path.insert(0,'.');{probe}"]
        elif node := shutil.which("node"):
            command = [node, "--check", "./" + plan.entry]
        else:
            return ""
        try:
            result = subprocess.run(command, cwd=root, env=env, capture_output=True, stdin=subprocess.DEVNULL,
                                    timeout=10, encoding="utf8", errors="replace")
        except subprocess.TimeoutExpired:
            return "入口导入超时，请避免在模块导入时直接启动服务。"
        return result.stderr[-2000:] or "入口导入失败" if result.returncode else ""


def select_repair_files(file_map: dict[str, str], acceptance_output: str,
                        runtime_plan: RuntimeAcceptance | None) -> dict[str, str]:
    if sum(map(len, file_map.values())) <= 60_000:
        return file_map.copy()
    log = acceptance_output.replace("\\", "/")
    if "SQLite objects created in a thread" in log:
        # A query traceback alone omits the connection owner. Include lifecycle
        # excerpts even when the entire application exceeds the context budget.
        markers = ("connection", "connect(", "ThreadingHTTP", "handle_request", "create_app", "init_db(")
        snippets = {}
        for path, body in file_map.items():
            if not path.endswith(".py") or path.startswith("tests/"):
                continue
            if path in log or any(token in body for token in markers):
                snippets[path] = "# 仅摘录连接与请求生命周期相关行\n" + "\n".join(
                    line for line in body.splitlines() if "def " in line or any(k in line for k in markers)
                )
        if snippets:
            return snippets
    paths = [path for path in file_map if path in log]
    if runtime_plan:
        paths.extend(test for test in runtime_plan.tests if PurePosixPath(test).name in log)
        paths.append(runtime_plan.entry)
    return {path: file_map[path] for path in paths if path in file_map}


def guard_test_counts(outcome: ProjectAcceptance, best_passed_tests: int) -> ProjectAcceptance:
    metrics = outcome.test_metrics
    if outcome.status == "passed" and (metrics.get("passed", 0) < best_passed_tests or metrics.get("skipped", 0)):
        reason = (f"修复通过删减/跳过测试绕过失败。请恢复被删测试与断言，取消跳过，"
                  f"至少通过 {best_passed_tests} 项测试。")
        return outcome.model_copy(update={"status": "failed", "summary": reason,
                                          "output": outcome.output + "\n" + reason})
    return outcome


def generate_files(
    model: ModelRunner,
    idea: str,
    report: str,
    *,
    verify_locally: bool,
    decisions: Sequence[str] = (),
    decide: Callable[[DesignQuestion], str] | None = None,
) -> tuple[dict[str, str], list[str], str, ProjectAcceptance]:
    def stage(phase: str) -> None:
        model.store.check_cancel(model.run_id)
        model.store.set_stage(model.run_id, phase)

    choices = list(decisions)
    plan_input = {
        "原始想法": idea, "已确认报告": report,
        "用户确认的构建取舍": list(choices), "已启用本机验收": verify_locally,
    }
    prefix = f"build_progress:{digest(plan_input)}:"
    plan_key = prefix + "plan"
    plan = None
    if saved := model.store.cached(model.run_id, plan_key):
        try:
            candidate = Plan.model_validate_json(saved)
            validate_plan(candidate)
            plan = candidate
        except ValueError:
            # Checkpoints can predate stricter validation of the generated contract.
            pass
    if plan is None:
        stage("project_plan")
        plan = model.run("project_plan", "tech", plan_input, Plan, validate_plan)
        model.store.activity(
            model.run_id, f"已确定 {len(plan.files)} 个交付文件",
            kind="plan", state="completed", checkpoint=(plan_key, plan.model_dump_json()),
        )
        for entry in plan.files:
            model.store.activity(
                model.run_id, entry.purpose, kind="file_plan", state="queued", subject=entry.path,
            )
    entries = {entry.path: entry for entry in plan.files}
    startup_command = (plan.acceptance.startup_command()
                       if plan.acceptance and plan.acceptance.surface != "static" else None)
    stdlib_only = verify_locally and plan.acceptance is not None and plan.acceptance.runtime == "python"
    local_modules = {
        PurePosixPath(path).parts[0].removesuffix(".py")
        for path in entries if path.endswith(".py")
    }
    file_map: dict[str, str] = {}

    def generate(entry: PlannedFile, problems: list[str], *, layer_patch=False) -> None:
        action = "修复" if problems else "生成"
        kind = "file_repair" if problems else "file"
        dependency_code = {path: file_map[path] for path in entry.dependencies}
        existing = file_map.get(entry.path)
        related_code = {
            path: source for path, source in file_map.items()
            if problems and path != entry.path and path not in dependency_code
            and any(path in issue for issue in problems)
        }
        payload = {
            "用户想法": idea,
            "已确认报告": report,
            "用户确认的构建取舍": choices,
            "共享契约": plan.contracts,
            "独立验收约定": plan.acceptance.model_dump() if plan.acceptance else None,
            "README 启动命令": startup_command,
            "文件清单": {path: item.purpose for path, item in entries.items()},
            "当前文件": entry.model_dump(),
            "依赖源码": dependency_code,
            "原文件": existing,
            "修复意见": problems,
        }
        if related_code:
            payload["项目内相关源码"] = related_code
        js_test = (entry.path.endswith((".js", ".mjs", ".cjs"))
                   and (set(PurePosixPath(entry.path).parts[:-1]) & {"test", "tests", "__tests__"}
                        or ".test." in entry.path))
        if js_test:
            payload["测试生成策略"] = digest([
                prompts.TASKS["project_test_outline"], prompts.TASKS["project_test_case"],
                "runtime-setup-v1" if verify_locally else "syntax-setup-v1",
            ])
        legacy_key = prefix + f"file:{digest(payload)}"
        payload["项目接口索引"] = build_interface_index(file_map)
        key = prefix + f"file:{digest(payload)}"
        html_prefix = None
        if saved := model.store.cached(model.run_id, key) or model.store.cached(model.run_id, legacy_key):
            cached_content = None
            try:
                cached_content = json.loads(saved)
                validate_source(entry.path, SourceFile(content=cached_content))
            except ValueError:
                if isinstance(cached_content, str):
                    html_prefix = incomplete_html_prefix(entry.path, cached_content)
                model.store.activity(model.run_id, f"{entry.path} 的旧缓存未通过当前校验，重新生成当前文件。")
            else:
                file_map[entry.path] = cached_content
                return
        # The checkpoint above binds the complete report, including omitted sections.
        payload["已确认报告"] = file_context(report)
        limit = getattr(getattr(model, "config", None), "max_context_tokens", 64000)
        for sources in (related_code, dependency_code):
            for path in sorted(sources, key=lambda k: (k.endswith((".css", ".html")), len(sources[k])), reverse=True):
                if sum(map(len, sources.values())) <= 24000 and estimate_tokens(payload) < limit * 0.8:
                    break
                del sources[path]
        stage("project_file")
        span_id = uuid.uuid4().hex
        started = time.monotonic()
        model.store.activity(
            model.run_id, f"{action} {entry.path}", kind=kind, state="running", subject=entry.path, span_id=span_id,
            metadata={"reason": problems} if problems else {},
        )
        other_size = sum(
            len(body.encode("utf-8")) for path, body in file_map.items() if path != entry.path
        )

        def check(output: SourceFile) -> None:
            validate_source(entry.path, output)
            issues = check_cross_file_contracts({**file_map, entry.path: output.content}, known_paths=set(entries))
            for issue in issues:
                if issue["path"] == entry.path and issue["severity"] == "error":
                    raise ValueError(issue["issue"])
            if stdlib_only and entry.path.endswith(".py"):
                validate_python_imports(entry.path, output.content, local_modules)
            if other_size + len(output.content.encode("utf-8")) > PROJECT_LIMIT:
                raise ValueError("项目源码超过大小上限。请精简当前文件，同时保持完整功能。")
            if entry.path == "README.md" and startup_command:
                if output.content.splitlines().count(STARTUP_MARKER) != 1:
                    raise ValueError(f"README 启动处必须有一行 {STARTUP_MARKER}。")

        try:
            if js_test and model.config.mode != "mock":
                repair_context = {"原测试": existing, "修复意见": problems} if existing is not None else None
                result = generate_test_parts(model, entry, dependency_code, plan.contracts, choices,
                                             repair_context=repair_context, verify_locally=verify_locally)
            elif html_prefix is not None and model.config.mode != "mock":
                tail_payload = {
                    "已保留的完整界面": html_prefix, "当前文件": entry.model_dump(),
                    "共享契约": plan.contracts, "用户想法": idea, "文件清单": list(entries),
                }

                def check_tail(part: HtmlTail) -> None:
                    check(SourceFile(content=html_prefix + part.tail))

                part = model.run("project_html_tail", "tech", tail_payload, HtmlTail, check_tail)
                result = SourceFile(content=html_prefix + part.tail)
            elif existing is not None and (layer_patch or model.config.mode != "mock"):
                patch_payload = {
                    "用户想法": idea, "用户确认的构建取舍": choices,
                    "当前文件": entry.model_dump(),
                    "原文件": "\n".join(f"{index}: {line}" for index, line in enumerate(existing.splitlines(), 1)),
                    "修复意见": problems,
                    "共享契约": plan.contracts, "依赖源码": dependency_code,
                    "项目内相关源码": related_code, "项目接口索引": payload["项目接口索引"],
                }

                def check_patch(patch: SourcePatch) -> None:
                    check(apply_source_patch(existing, patch))

                patch = model.run("project_patch", "tech", patch_payload, SourcePatch, check_patch)
                result = apply_source_patch(existing, patch)
                check(result)
            else:
                result = None
            try:
                if result is None:
                    attempt_payload = payload
                    if existing is None and entry.path.endswith(".py") and any(
                        call["task"].startswith(f"project_file:tech:{digest(payload)[:20]}:")
                        and call["diagnostic"] == "请求超时"
                        for call in model.store.call_log(model.run_id)
                    ):
                        attempt_payload = dict(payload)
                        attempt_payload.pop("已确认报告")
                        attempt_payload["输出要求"] = (
                            "上次生成当前文件超时。按共享契约、当前文件职责和独立验收约定紧凑实现，"
                            "目标 5000 字符以内。将其他已规划模块的职责交给对应模块，"
                            "通过文件清单和共享契约约定接口，不把模板、CSS 或其他模块实现复制到本文件。"
                            "保留必要授权和输入校验，管理操作必须验证管理员身份。返回完整 JSON 源码。"
                        )
                        model.store.activity(model.run_id, f"{entry.path} 上次生成超时，改用精简上下文和模块分工。")
                    result = model.run("project_file", "tech", attempt_payload, SourceFile, check)
            except ModelOutputTruncated:
                payload = payload.copy()
                if plan.acceptance and entry.path in plan.acceptance.tests:
                    # The fixed HTTP contract and interface index remain authoritative.
                    payload.pop("已确认报告", None)
                    payload["测试组织"] = (
                        "将重复的启动、请求、清理操作提取为公共辅助方法，使用参数化子测试压缩重复代码。"
                        "保留全部业务场景、并发条件和断言，禁止删减或跳过测试。"
                    )
                payload["输出要求"] = (
                    "上次响应超出了输出长度。用紧凑实现完整交付当前文件，目标 4500 字符以内。"
                    "合并重复逻辑，精简注释、示例和空行。保留约定接口、核心功能和异常处理。"
                    "返回完整 JSON 和完整文件。"
                )
                result = model.run("project_file", "tech", payload, SourceFile, check)
            # Older cache entries may have passed the syntax-only validator.
            check(result)
        except (ModelError, BudgetLimit, ValueError) as exc:
            model.store.activity(
                model.run_id, str(exc), time.monotonic() - started,
                kind=kind, state="failed", subject=entry.path, span_id=span_id,
            )
            if isinstance(exc, BudgetLimit):
                raise
            error_type = (BuildModelTimeout if isinstance(exc, BuildModelTimeout)
                          else ProjectRepairError if problems else ModelError)
            raise error_type(f"{action} {entry.path} 失败。{exc}") from exc
        content = result.content
        if entry.path == "README.md" and startup_command:
            command = startup_command
            windows = (
                "\n\nWindows 下可将 `python3` 换成 `python`，请使用 Python 3.11 或更高版本。"
                if plan.acceptance.runtime == "python"
                else ""
            )
            content = re.sub(
                rf"(?m)^{re.escape(STARTUP_MARKER)}(?=\r?$)",
                lambda _: f"在项目根目录执行以下命令。\n\n```bash\n{command}\n```{windows}",
                content,
                count=1,
            )
        if other_size + len(content.encode("utf-8")) > PROJECT_LIMIT:
            raise ValueError("项目超过本轮构建的源码大小上限。")
        file_map[entry.path] = content
        model.store.activity(
            model.run_id, f"已{action} {entry.path}", time.monotonic() - started,
            kind=kind, state="completed", subject=entry.path, span_id=span_id,
            checkpoint=(key, json.dumps(content, ensure_ascii=False)),
        )

    def validate_review(result: Review) -> None:
        invalid = {item.path for item in result.findings if item.path not in file_map}
        if isinstance(result, InitialReview) and result.choice:
            invalid.update(set(result.choice.paths) - file_map.keys())
        if invalid:
            raise ValueError(
                f"路径 {'、'.join(sorted(invalid))} 不在项目中。"
                f"请从文件清单选择完整相对路径：{'、'.join(file_map)}。"
            )

    segmented = os.getenv("SE_AGENTS_SEGMENTED_REVIEW") == "1"
    scope_paths = None
    scope_title = ""
    asked = False

    def review(round_number: int) -> Review:
        can_ask = round_number == 1 and decide is not None and not asked
        schema = InitialReview if can_ask else Review
        payload = {
            "用户想法": idea,
            "已确认报告": report,
            "用户确认的构建取舍": list(choices),
            "允许提出用户取舍": can_ask,
            "共享契约": plan.contracts,
            "源码": file_map,
            "审查轮次": round_number,
        }
        if scope_paths:
            payload.update({
                "源码": {path: file_map[path] for path in scope_paths},
                "完整文件清单": list(file_map),
                "项目接口索引": build_interface_index(file_map),
                "已确认报告": file_context(report),
                "分批审查": f"只检查{scope_title}。仅报告本批文件中可证实的问题，每项最多600字。"
                            "其他文件只作接口参考。不要推断未展示的内容缺失，不代替运行验证。",
            })
        key = prefix + f"review:{digest([payload, prompts.TASKS['project_review']])}"
        if saved := model.store.cached(model.run_id, key):
            return CombinedReview.model_validate_json(saved)
        stage("project_review")
        started = time.monotonic()
        result = review_sources(model, payload, schema, validate_review)
        model.store.activity(
            model.run_id, f"源码审查发现 {len(result.findings)} 项问题", time.monotonic() - started,
            kind="review", state="needs_review" if result.findings else "passed",
            subject=f"{scope_title} 第 {round_number} 轮".strip(),
            checkpoint=(key, result.model_dump_json()),
        )
        return result

    layers = partition_plan_layers(plan.files, plan.acceptance)
    for layer, group in layers:
        for entry in group:
            generate(entry, [])
        for cycle in range(3):
            problems = {}
            for issue in check_cross_file_contracts(file_map, known_paths=set(entries)):
                path = issue["path"]
                if issue["severity"] == "warning":
                    if layer < LAYERS[2] and any(name == LAYERS[2] for name, _ in layers):
                        continue
                    if layer == LAYERS[3] or (issue["code"] == "missing_dom_id" and not any(
                        name.endswith((".html", ".htm")) for name in file_map
                    )):
                        continue
                    if issue["code"] == "unmatched_api_route" and (
                        plan.acceptance and plan.acceptance.surface == "static" or layer == LAYERS[0]
                    ):
                        continue
                problems.setdefault(path, []).append(issue["issue"])
            runtime = plan.acceptance
            if verify_locally and layer == LAYERS[1] and runtime and runtime.surface != "static" and not problems:
                if failure := backend_smoke(file_map, runtime):
                    problems[runtime.entry] = [failure]
            model.store.activity(model.run_id, f"{layer} 第 {cycle + 1} 次自检，涉及 {len(problems)} 个文件",
                                 kind="layer_check", subject=layer, state="needs_review" if problems else "passed")
            if not problems:
                break
            if cycle == 2:
                first = next(iter(problems))
                raise ProjectRepairError(f"{layer} 两轮修复后仍有 {len(problems)} 个文件待处理。"
                                         f"{first}：{problems[first][0][:400]}")
            for entry in plan.files:
                if entry.path in problems:
                    generate(entry, problems[entry.path], layer_patch=True)

    def run_reviews(*, after_runtime=False):
        nonlocal scope_paths, scope_title, asked
        batches = [(None, None)]
        if segmented:
            tests = plan.acceptance.tests if plan.acceptance else ()
            budget = min(12000, getattr(model.config, "max_context_tokens", 48000) // 3)
            batches = list(review_batches(file_map, tests, budget))
        pending = []
        for index, (group, paths) in enumerate(batches, 1):
            scope_paths = paths
            scope_title = f"{index}/{len(batches)} {group}" if paths else ""
            if paths:
                model.store.activity(model.run_id, f"检查 {scope_title} · {'、'.join(paths)}",
                                     kind="review", state="running", subject=scope_title)
            result = review(3 if after_runtime else 1)
            by_path = {}
            for issue in result.findings:
                by_path.setdefault(issue.path, []).append(issue.issue)
            if not after_runtime and decide and not asked and (choice := getattr(result, "choice", None)):
                asked = True
                reply = decide(DesignQuestion.model_validate(choice.model_dump(exclude={"paths"})))
                choices.append(reply)
                for path in choice.paths:
                    by_path.setdefault(path, []).append(f"按本次用户确认调整。{reply}")
            pending = [f"{path}（待复查）：{issue}" for path, issues in by_path.items() for issue in issues]
            if by_path and not after_runtime:
                before = file_map.copy()
                for entry in plan.files:
                    if entry.path in by_path:
                        generate(entry, list(dict.fromkeys(by_path[entry.path])))
                if file_map != before:
                    result = review(2)
                    pending = [f"{item.path}：{item.issue}" for item in result.findings]
                if pending and segmented and getattr(model, "resuming", False):
                    # One targeted follow-up on explicit resume. Never send earlier batches' findings.
                    for entry in plan.files:
                        remaining = [f.issue for f in result.findings if f.path == entry.path]
                        if remaining:
                            generate(entry, ["复查仍未解决，请局部修复。", *remaining], layer_patch=True)
                    pending = [f"{item.path}：{item.issue}" for item in review(4).findings]
            if pending and segmented:
                model.store.activity(model.run_id, f"{scope_title} 有 {len(pending)} 项待修复",
                                     kind="review", subject=scope_title, state="failed",
                                     metadata={"findings": pending})
                raise ProjectRepairError(f"{scope_title} 未通过，后续已暂停。{pending[0][:400]}")
            if paths:
                model.store.activity(model.run_id, f"{scope_title} 通过", kind="review",
                                     subject=scope_title, state="passed")
        return pending

    notes = []
    try:
        notes = run_reviews()
    except (BuildModelTimeout, ProjectRepairError):
        raise
    except (ModelError, ValueError) as exc:
        if segmented:
            raise ProjectRepairError(f"{scope_title} 未完成，后续已暂停。{str(exc)[:400]}") from exc
        notes.insert(0, f"审查或修复未完成。{exc}")
        model.store.activity(model.run_id, notes[0], kind="review", state="failed")

    runtime_plan = plan.acceptance
    # Old static-page plans have no HTTP contract. Still run their delivered tests
    # when local verification was requested, without inventing a server or API.
    if runtime_plan is None:
        pages = [path for path in file_map if path.endswith((".html", ".htm"))]
        tests = [path for path in file_map
                 if re.search(r"(?:\.test\.(?:js|cjs|mjs)$|(?:^|/)test_[^/]+\.(?:js|cjs|mjs)$)", path)]
        if pages and tests:
            runtime_plan = RuntimeAcceptance(runtime="node", surface="static", entry=pages[0], tests=tests)

    contract = json.dumps(
        {
            "contracts": plan.contracts,
            "acceptance": runtime_plan.model_dump() if runtime_plan else None,
            "startup_command": (runtime_plan.startup_command()
                                if runtime_plan and runtime_plan.surface != "static" else None),
            "user_decisions": choices,
        },
        ensure_ascii=False,
        indent=2,
    )

    minimum_tests = 0

    def verify(label: str) -> ProjectAcceptance:
        key = prefix + f"cold-verify-v4:{digest([minimum_tests, label, file_map, contract, verify_locally, runtime_plan.model_dump() if runtime_plan else None])}"
        if saved := model.store.cached(model.run_id, key):
            return ProjectAcceptance.model_validate_json(saved)
        stage("project_verify")
        outcome = verify_project(model, {**file_map, CONTRACTS: contract}, runtime_plan, verify_locally)
        outcome = guard_test_counts(outcome, minimum_tests)
        model.store.activity(
            model.run_id, outcome.summary, outcome.elapsed, kind="acceptance",
            state=outcome.status, subject=label,
            checkpoint=(key, outcome.model_dump_json()),
        )
        return outcome

    acceptance = verify("首次验收")
    verified_files = file_map.copy()
    best_files, best_acceptance = verified_files, acceptance
    attempt = stalled = 0
    baseline = sum(acceptance.test_metrics.values())
    seen = {digest(file_map)}

    def progress(outcome):
        # Extra tests and changing error messages must not buy unlimited retries.
        passed = min(baseline, outcome.test_metrics.get("passed", 0))
        checks = min(len(runtime_plan.checks), outcome.output.count("通过：")) if runtime_plan else 0
        return passed, checks

    while acceptance.status == "failed":
        attempt += 1
        metrics = acceptance.test_metrics
        minimum_tests = max(minimum_tests, sum(metrics.get(k, 0) for k in ("passed", "failed", "skipped")))
        if not acceptance.cold_start and "冷启动" in acceptance.summary:
            notes.append("请修复本机临时目录配置后重新验收，未请求模型修改项目。")
            break
        try:
            diagnostic = acceptance.output
            if segmented and len(diagnostic) > 4000:
                lines = list(dict.fromkeys(diagnostic.splitlines()))
                diagnostic = "\n".join(lines)
                if len(diagnostic) > 4000:
                    diagnostic = diagnostic[:1800] + "\n…省略中间日志，原件见验收记录…\n" + diagnostic[-2000:]
            repair_input = {
                "共享契约": plan.contracts,
                "用户确认的构建取舍": list(choices),
                "验收约定": runtime_plan.model_dump(),
                "文件清单": list(file_map),
                "源码": select_repair_files(file_map, acceptance.output, runtime_plan),
                "项目接口索引": build_interface_index(file_map),
                "验收日志": diagnostic,
                "固定测试入口": runtime_plan.tests,
            }
            limit = getattr(model.config, "max_context_tokens", 48000)
            sources = repair_input["源码"]
            if estimate_tokens(repair_input) > limit * 0.85:
                repair_input["源码"] = {}
                for path, body in sources.items():
                    repair_input["源码"][path] = body
                    if estimate_tokens(repair_input) > limit * 0.85:
                        del repair_input["源码"][path]
            key = prefix + f"runtime_repair:{digest([acceptance.output, repair_input, prompts.TASKS['project_runtime_repair']])}"
            if saved := model.store.cached(model.run_id, key):
                repair = Review.model_validate_json(saved)
            else:
                stage("project_runtime_repair")
                repair = model.run("project_runtime_repair", "tech", repair_input, Review, validate_review)
                model.store.cache(model.run_id, key, repair.model_dump_json())
            by_path = {}
            for issue in repair.findings:
                by_path.setdefault(issue.path, []).append(issue.issue)
            # A traceback through a test is not evidence that its assertions are wrong.
            for path in runtime_plan.tests:
                if f"{path} 没有实际运行的测试用例" in acceptance.output:
                    by_path.setdefault(path, []).append(
                        f"运行日志指向此测试。保留业务断言并修复可复现失败。\n{diagnostic}"
                    )
            before = file_map.copy()
            for entry in plan.files:
                if entry.path in by_path:
                    generate(entry, by_path[entry.path])
            if file_map != before:
                fingerprint = digest(file_map)
                if fingerprint in seen:
                    notes.append("修复返回重复源码，已停止循环并保留最近验收结果。")
                    break
                seen.add(fingerprint)
                label = "修复后复验" if attempt == 1 else f"第 {attempt} 次修复后复验"
                acceptance = verify(label)
                verified_files = file_map.copy()
                if acceptance.status == "failed":
                    baseline = baseline or sum(acceptance.test_metrics.values())
                    if progress(acceptance) > progress(best_acceptance):
                        best_files, best_acceptance = verified_files, acceptance
                        stalled = 0
                    else:
                        stalled += 1
                        if stalled >= 2:
                            notes.append("连续两轮没有增加已通过的测试或 HTTP 检查，停止修复。")
                            break
                if acceptance.status != "failed":
                    notes = run_reviews(after_runtime=True)
            else:
                notes.append("本轮运行修复未改变源码，保留最近一次验收结果。")
                break
        except BuildModelTimeout:
            raise
        except (ModelError, ValueError) as exc:
            if segmented and acceptance.status != "failed":
                raise ProjectRepairError(f"运行后复查未通过。{str(exc)[:400]}") from exc
            notes.append(f"运行验收后的修复或复查未完成。{exc}")
            model.store.activity(model.run_id, notes[-1], kind="review", state="failed")
            break
    if acceptance.status == "failed" and (
        progress(acceptance) < progress(best_acceptance)
    ):
        notes.append("最后一次修复使通过数下降，已保留通过数较高的已验收版本，仍未通过。")
        return best_files, notes, contract, best_acceptance.model_copy(update={
            "output": best_acceptance.output + "\n已回退的修复结果：" + acceptance.summary,
        })
    return verified_files, notes, contract, acceptance


def rename_exclusive(source: Path, destination: Path) -> None:
    # Publish the whole directory in one operation and refuse any existing destination.
    if sys.platform == "win32":
        os.rename(source, destination)
        return
    libc = ctypes.CDLL(None, use_errno=True)
    src, dst = os.fsencode(source), os.fsencode(destination)
    if sys.platform == "darwin":
        status = libc.renamex_np(ctypes.c_char_p(src), ctypes.c_char_p(dst), ctypes.c_uint(4))
    elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        status = libc.renameat2(
            -100, ctypes.c_char_p(src), -100, ctypes.c_char_p(dst), ctypes.c_uint(1)
        )
    else:
        raise OSError("此系统不支持安全发布新项目目录。")
    if status != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), destination)


def project_checks(notes: list[str], acceptance: ProjectAcceptance | None = None) -> str:
    issues = "\n".join(f"- {note}" for note in notes) or "本轮源码审查未留下待修复项。"
    report = (
        "# 构建检查\n\n已检查文件清单和路径，并校验 Python、JSON 和 TOML 文件的语法。"
        "源码的模型审查结果见下方。\n\n"
        "运行验收请按 README 安装依赖、启动服务并运行项目自带测试。\n\n"
        f"## 审查结果\n\n{issues}\n"
    )
    if acceptance:
        report += f"\n## 运行验收\n\n{acceptance.summary} 用时 {acceptance.elapsed:.1f} 秒。\n"
        report += "\n### 冷启动与浏览器验收\n\n```json\n" + json.dumps(
            {"cold_start": acceptance.cold_start, "browser_smoke": acceptance.browser_smoke,
             "persistence_check": acceptance.persistence_check, "test_metrics": acceptance.test_metrics},
            ensure_ascii=False, indent=2,
        ) + "\n```\n"
        if acceptance.output:
            report += (
                "\n" + "\n".join(f"    {line}" for line in acceptance.output.splitlines()) + "\n"
            )
    return report


def publish_into_directory(staged: Path, destination: Path, paths: list[str]) -> None:
    if sys.platform == "win32":
        publish_windows_directory(staged, destination, paths)
        return
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    created_dirs: list[tuple[int, str]] = []
    published: list[tuple[int, str, Path]] = []
    with ExitStack() as handles:
        root = os.open(destination, flags)
        handles.callback(os.close, root)
        directories = {(): root}
        targets = []
        try:
            for path in paths:
                parts = PurePosixPath(path).parts
                for index, part in enumerate(parts[:-1]):
                    prefix = parts[: index + 1]
                    if prefix in directories:
                        continue
                    parent = directories[prefix[:-1]]
                    try:
                        os.mkdir(part, dir_fd=parent)
                    except FileExistsError:
                        pass
                    else:
                        created_dirs.append((parent, part))
                    try:
                        folder = os.open(part, flags, dir_fd=parent)
                    except OSError as exc:
                        if exc.errno not in {errno.ENOTDIR, errno.ENOENT, errno.ELOOP}:
                            raise
                        raise ValueError(f"项目路径冲突：{'/'.join(prefix)}") from exc
                    handles.callback(os.close, folder)
                    directories[prefix] = folder
                folder = directories[parts[:-1]]
                name = parts[-1]
                try:
                    os.stat(name, dir_fd=folder, follow_symlinks=False)
                except FileNotFoundError:
                    targets.append((folder, name, path))
                else:
                    raise ValueError(f"项目文件已存在：{path}")

            # Link only staged, complete files. link() fails if another writer wins the name.
            for folder, name, path in targets:
                source = staged / path
                try:
                    os.link(source, name, dst_dir_fd=folder, follow_symlinks=False)
                except FileExistsError as exc:
                    raise ValueError(f"项目文件已存在：{path}") from exc
                published.append((folder, name, source))
        except BaseException:
            for folder, name, source in reversed(published):
                with suppress(FileNotFoundError):
                    current = os.stat(name, dir_fd=folder, follow_symlinks=False)
                    if os.path.samestat(source.stat(), current):
                        os.unlink(name, dir_fd=folder)
            for folder, name in reversed(created_dirs):
                with suppress(OSError):
                    os.rmdir(name, dir_fd=folder)
            raise


def write_project(
    build: ProjectBuild,
    run_id: str,
    files: dict[str, str],
    notes: list[str],
    report: str,
    *,
    contract: str | None = None,
    acceptance: ProjectAcceptance | None = None,
) -> ProjectBuildResult:
    destination = project_destination(build.directory)
    payload = {**files, DESIGN: redact_secrets(report), CHECKS: redact_secrets(project_checks(notes, acceptance))}
    if contract is not None:
        payload[CONTRACTS] = redact_secrets(contract)
    result = ProjectBuildResult(
        files={
            path: hashlib.sha256(body.encode("utf-8")).hexdigest() for path, body in payload.items()
        },
        review_notes=notes,
        acceptance=acceptance,
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging_parent = destination if destination.is_dir() else destination.parent
    with tempfile.TemporaryDirectory(prefix=".se-agents-", dir=staging_parent) as folder:
        staged = Path(folder) / "project"
        staged.mkdir()
        for path, body in payload.items():
            check_path(path)
            target = staged / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body.encode("utf-8"))
        (staged / MARKER).write_text(
            canonical(
                {"run_id": run_id, "report_hash": build.report_hash, "result": result.model_dump()}
            ),
            encoding="utf-8",
        )
        if staging_parent == destination:
            publish_into_directory(staged, destination, [*payload, MARKER])
        else:
            try:
                rename_exclusive(staged, destination)
            except FileExistsError:
                publish_into_directory(staged, destination, [*payload, MARKER])
    return result


def recover_project(build: ProjectBuild, run_id: str) -> ProjectBuildResult | None:
    destination = project_destination(build.directory)
    marker = destination / MARKER
    try:
        marker_info = marker.lstat()
    except FileNotFoundError:
        return None
    try:
        if (
            destination.is_symlink()
            or is_reparse_point(destination)
            or not stat.S_ISREG(marker_info.st_mode)
            or marker_info.st_size > MARKER_LIMIT
        ):
            raise ValueError
        data = json.loads(marker.read_text(encoding="utf-8"))
        if data["run_id"] != run_id or data["report_hash"] != build.report_hash:
            raise ValueError
        result = ProjectBuildResult.model_validate(data["result"])
        if len(result.files) > 55 or not {DESIGN, CHECKS, "README.md"} <= result.files.keys():
            raise ValueError
        for path, checksum in result.files.items():
            check_path(path)
            item = destination / path
            info = item.lstat()
            if (
                item.resolve(strict=True) != item
                or not stat.S_ISREG(info.st_mode)
                or info.st_size > PROJECT_LIMIT
            ):
                raise ValueError
            if hashlib.sha256(item.read_bytes()).hexdigest() != checksum:
                raise ValueError
        return result
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError(
            f"目录中的 {MARKER} 无法确认属于本次构建，或之前生成的文件已被修改。"
        ) from None
