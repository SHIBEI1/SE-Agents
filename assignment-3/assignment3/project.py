from __future__ import annotations

import ast
import ctypes
import errno
import hashlib
import http.client
import json
import keyword
import os
import re
import shutil
import socket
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
from typing import Literal
from urllib.parse import quote

from pydantic import ConfigDict, Field, JsonValue, field_validator, model_validator

from assignment3.acceptance import (
    STARTUP_MARKER,
    RuntimeAcceptance,
    run_single_python_test,
    validate_runtime_plan,
    verify_project,
)
from assignment3.contracts_check import build_interface_index, check_cross_file_contracts
from integration import prompts
from integration.context_budget import ContextBudgetExceeded, estimate_tokens
from integration.models import (
    BuildModelTimeout,
    ModelError,
    ModelInvalidOutput,
    ModelOutputTruncated,
    ModelRunner,
)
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
from integration.windows_io import (
    ProcessTreeGuard,
    is_reparse_point,
    publish_windows_directory,
)

MARKER = ".se-agents-build.json"
DESIGN = "docs/approved-design.md"
DESIGN_SYSTEM = "docs/DESIGN.md"
CHECKS = "docs/build-checks.md"
CONTRACTS = "docs/project-contract.json"
RESERVED = {MARKER, DESIGN, DESIGN_SYSTEM, CHECKS, CONTRACTS}
FILE_LIMIT = 40_000
PROJECT_LIMIT = 600_000
MARKER_LIMIT = 120_000
COMPONENT = re.compile(r"[A-Za-z0-9_.@+()\[\]-]+")


class PlannedFile(Record):
    model_config = ConfigDict(extra="ignore")

    path: Text
    purpose: Text
    dependencies: list[str] = Field(max_length=16)


def _toposort_files(entries: list[dict]) -> list[dict]:
    """对路径唯一、依赖均存在且无环的 file 条目做保序拓扑重排；异常情况交由后续校验报错。"""
    if not all(
        isinstance(entry, dict)
        and isinstance(entry.get("path"), str)
        and isinstance(entry.get("dependencies"), list)
        and all(isinstance(ref, str) for ref in entry["dependencies"])
        for entry in entries
    ):
        return entries
    paths = [entry["path"] for entry in entries]
    if len(set(paths)) != len(paths):
        return entries
    remaining = {entry["path"]: entry for entry in entries}
    known = set(remaining)
    if any(set(entry["dependencies"]) - known for entry in entries):
        raise ValueError("files 的 dependencies 引用了文件清单中不存在的路径。")
    ordered = []
    while remaining:
        ready = next(
            (
                entry for entry in remaining.values()
                if not set(entry["dependencies"]) & remaining.keys()
            ),
            None,
        )
        if ready is None:
            raise ValueError("files 的 dependencies 存在循环依赖。")
        ordered.append(ready)
        del remaining[ready["path"]]
    return ordered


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
            value = entries
        if not isinstance(value, list):
            raise ValueError("files 必须是 JSON 数组，每项包含 path、purpose、dependencies。")
        return _toposort_files(value)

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
    severity: Literal["blocking", "minor"] = "blocking"


class Review(Record):
    findings: list[Finding] = Field(max_length=5)

    @model_validator(mode="before")
    @classmethod
    def ignore_null_choice_when_disallowed(cls, value):
        if cls is Review and isinstance(value, dict) and value.get("choice") is None:
            return {k: v for k, v in value.items() if k != "choice"}
        return value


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
        raise ValueError(f"不允许的项目文件路径：{raw}（仅允许 ASCII 字母、数字、下划线、短横线与点，禁止中文或空格）")


def validate_plan(plan: Plan) -> None:
    errors: list[str] = []
    seen: set[str] = set()
    previous_paths: set[str] = set()
    for entry in plan.files:
        path = entry.path
        try:
            check_path(path)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        if path.endswith(".py"):
            parts = PurePosixPath(path).with_suffix("").parts
            bad_kw = [part for part in parts if keyword.iskeyword(part)]
            if bad_kw:
                errors.append(
                    f"{path} 的 Python 模块/包名使用了保留关键字（{'、'.join(bad_kw)}），"
                    "无法通过 import 导入，请改名（例如用 importer/imports 替代 import）。"
                )
        normalized = path.casefold()
        if (
            normalized in RESERVED
            or normalized in seen
            or any(
                previous.startswith(normalized + "/") or normalized.startswith(previous + "/")
                for previous in seen | RESERVED
            )
        ):
            errors.append(f"文件路径重复、冲突或为保留路径：{path}")
        if not set(entry.dependencies).issubset(previous_paths):
            errors.append(f"{path} 的依赖须引用已经列出的文件。")
        seen.add(normalized)
        previous_paths.add(path)
    if "README.md" not in previous_paths:
        errors.append("文件计划缺少 README.md。")
    # 若顶层 <name>.py 与同名目录 <name>/ 同时存在且缺少 <name>/__init__.py，
    # Python 导入 <name>.* 时会被 <name>.py 遮蔽，必报 "'<name>' is not a package"。
    top_py_stems = {
        path[:-3] for path in previous_paths
        if "/" not in path and path.endswith(".py")
    }
    for stem in sorted(top_py_stems):
        if any(p.startswith(stem + "/") for p in previous_paths) and f"{stem}/__init__.py" not in previous_paths:
            errors.append(
                f"文件计划同时包含 {stem}.py 与目录 {stem}/，但缺少 {stem}/__init__.py，"
                f"会导致导入 {stem}.* 时报错 '{stem}' is not a package。"
                f"请将入口改名为 main.py/server.py，或将包目录改名为 {stem}_pkg/ 并补齐 __init__.py。"
            )
    if plan.acceptance:
        if plan.acceptance.runtime == "node" and plan.acceptance.surface != "static" and "package.json" not in previous_paths:
            errors.append("Node.js 验收需要 package.json。")
        try:
            validate_runtime_plan(plan.acceptance, previous_paths)
        except ValueError as exc:
            errors.append(str(exc))
    if not any(
        (
            path.startswith(("tests/", "test/"))
            or any(part in {"tests", "test", "__tests__", "spec"} for part in path.split("/")[:-1])
            or re.search(r"(^|[/_.-])tests?([/_.-]|$)|tests?\.[a-z]+$", path)
        )
        and PurePosixPath(path).suffix not in {"", ".md", ".txt", ".json", ".toml", ".yaml", ".yml"}
        for path in seen
    ):
        errors.append("文件计划须包含可执行的自动化测试源文件。")
    if errors:
        raise ValueError("；".join(dict.fromkeys(errors)))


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
        if not re.search(r"<\w+", content):
            raise ValueError(
                f"{path} 只有占位符或纯文本，没有任何 HTML 元素。"
                "请生成包含标题、表单、列表或按钮等真实元素的完整页面，不要只输出 __CONTENT__ 占位符。"
            )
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
                "约束", "目标、角色与版本范围", "数据模型与状态流转", "接口契约", "首版范围与人工决策",
                "前端页面与交互契约")
    selected = [part for part in sections if part.split("\n", 1)[0].removeprefix("## ").strip() in headings]
    if not all(any(s.startswith("## " + key + "\n") for s in selected) for key in headings[:3]):
        return report
    return "\n".join(selected)


class CombinedReview(InitialReview):
    findings: list[Finding]


def _is_frontend_path(path: str) -> bool:
    p = PurePosixPath(path.lower())
    return p.suffix in {".html", ".htm", ".css", ".js", ".mjs", ".cjs"} or bool(
        set(p.parts) & {"static", "templates", "public", "frontend"}
    )


def _is_test_path(path: str, acceptance: RuntimeAcceptance | None = None) -> bool:
    if acceptance and path in acceptance.tests:
        return True
    p = PurePosixPath(path.lower())
    return bool(
        set(p.parts[:-1]) & {"tests", "test", "__tests__", "spec"}
        or ".test." in p.name
        or p.name.startswith("test_")
    )


def _review_source_subset(
    file_map: dict[str, str],
    acceptance: RuntimeAcceptance | None,
    *,
    exclude_tests: bool,
) -> dict[str, str]:
    """裁剪大体积测试样板与纯样式正文，避免静态审查被测试代码撑爆上下文。"""
    if not exclude_tests:
        return file_map
    subset = {}
    for path, content in file_map.items():
        if _is_test_path(path, acceptance):
            continue
        if path.lower().endswith(".css") and len(content) > 2000:
            continue
        subset[path] = content
    return subset or file_map


def _split_review_groups(names: list[str]) -> tuple[list[str], list[str]]:
    """优先按后端逻辑与前端页面语义分层切分，避免把前后端接口按列表下标生硬截断。"""
    frontend = [name for name in names if _is_frontend_path(name)]
    backend = [name for name in names if not _is_frontend_path(name)]
    if frontend and backend:
        return backend, frontend
    middle = len(names) // 2
    return names[:middle], names[middle:]


_UNPROVIDED_BATCH_RE = re.compile(r"本批未提供|未提供(?:该文件)?(?:正文|源码)|不在本批|其他批次未提供")


def review_sources(model, payload, schema, validate):
    """Keep whole files intact. Split only when the local context guard rejects input."""
    try:
        return model.run("project_review", "devil", payload, schema, validate)
    except ContextBudgetExceeded:
        files = payload["源码"]
        report = file_context(payload["已确认报告"])
        if report != payload["已确认报告"]:
            return review_sources(model, {**payload, "已确认报告": report}, schema, validate)
        if len(files) < 2:
            raise
    names = list(files)
    index = payload.get("项目接口索引") or build_interface_index(files)
    findings = []
    choice = None
    for group in _split_review_groups(names):
        batch_paths = set(group)
        part = {**payload, "源码": {path: files[path] for path in group},
                "完整文件清单": payload.get("完整文件清单", names),
                "项目接口索引": index,
                "分批审查": "仅报告本批源码中可证实的问题，可结合项目接口索引核对跨批接口，不得因其他批次未提供而判定文件缺失。"}
        if choice:
            part["允许提出用户取舍"] = False
        result = review_sources(model, part, Review if choice else schema, validate)
        findings.extend(
            item for item in result.findings
            if item.path in batch_paths and not _UNPROVIDED_BATCH_RE.search(item.issue)
        )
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


def _smoke_probe_paths(
    plan: RuntimeAcceptance | object, *, include_pages: bool = False,
) -> list[tuple[str, int]]:
    checks = getattr(plan, "checks", None) or ()
    candidates: list[tuple[str, int]] = []
    for step in checks:
        if getattr(step, "method", "GET") != "GET":
            continue
        path = getattr(step, "path", "") or ""
        expected = int(getattr(step, "status", 200))
        if not path.startswith("/") or "{{" in path:
            continue
        # 跳过带数字主键段的详情路径（如 /api/buildings/1），空库烟测时返回业务 404 属于正常行为。
        if re.search(r"/\d+(?:/|$|\?)", path):
            continue
        if include_pages:
            if getattr(step, "html", None) or path == "/":
                candidates.append((path, expected))
        else:
            if path.startswith("/api/") and expected < 500:
                candidates.append((path, expected))
    # 优先探测健康检查与非 404/405 的核心接口，提前拦截静默未注册路由。
    candidates.sort(key=lambda item: (
        0 if "health" in item[0].lower() else (1 if item[1] not in {404, 405} else 2),
        len(item[0]),
    ))
    deduped: list[tuple[str, int]] = []
    seen_paths: set[str] = set()
    for path, expected in candidates:
        if path in seen_paths:
            continue
        seen_paths.add(path)
        deduped.append((path, expected))
        if len(deduped) >= 3:
            break
    if include_pages and not deduped and getattr(plan, "surface", None) == "web":
        return [("/", 200)]
    return deduped


def _http_probe_once(port: int, path: str) -> tuple[int | None, str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("GET", quote(path, safe="/?=&%:+,;@!$()*~"))
        resp = conn.getresponse()
        body = resp.read(2048).decode("utf-8", errors="replace")
        return resp.status, body
    except (OSError, http.client.HTTPException) as exc:
        return None, f"GET {path} 失败：{type(exc).__name__}: {exc}"
    finally:
        conn.close()


def _startup_probe(
    root: Path,
    entry_path: str,
    entry_body: str,
    env: dict[str, str],
    *,
    probe_paths: Sequence[tuple[str, int]] = (),
) -> str:
    """尝试用动态空闲端口短暂拉起 Python 服务，并发送轻量 GET 烟测提前暴露建表/路由/解包/未注册异常。"""
    if not re.search(r'\b(?:HTTPServer|ThreadingHTTPServer|serve_forever)\b|__name__\s*==\s*["\']__main__["\']', entry_body):
        return ""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    run_env = {**env, "PORT": str(port), "HOST": "127.0.0.1"}
    exc_log = root.parent / f"se-smoke-exc-{uuid.uuid4().hex[:10]}.log"
    # 捕获被顶层 except Exception 静默吞掉转成 500 的项目内异常，定位真实故障文件与行号。
    probe_runner = (
        "import pathlib,runpy,sys,threading\n"
        f"root=pathlib.Path({str(root)!r}).resolve()\n"
        f"exc_path=pathlib.Path({str(exc_log)!r})\n"
        "seen=[]\n"
        "def _t(frame,event,arg):\n"
        "    if event=='exception' and isinstance(arg[1],Exception) and len(seen)<24:\n"
        "        p=pathlib.Path(frame.f_code.co_filename).resolve()\n"
        "        if p.is_relative_to(root):\n"
        "            rel=str(p.relative_to(root)).replace(chr(92),'/')\n"
        "            line=f'  File \"<tmp>/{rel}\", line {frame.f_lineno}, in {frame.f_code.co_name}\\n    {type(arg[1]).__name__}: {str(arg[1])[:240]}\\n'\n"
        "            if not seen or seen[-1]!=line:\n"
        "                seen.append(line)\n"
        "                exc_path.write_text(''.join(seen[-12:]),encoding='utf-8')\n"
        "    return _t\n"
        "def _start(frame,event,arg):\n"
        "    if frame.f_code.co_filename.startswith(str(root)):\n"
        "        frame.f_trace_lines=False\n"
        "        return _t\n"
        "sys.settrace(_start)\n"
        "threading.settrace(_start)\n"
        f"sys.path.insert(0,'.')\n"
        f"runpy.run_path({entry_path!r},run_name='__main__')\n"
    )
    command = [sys.executable, "-I", "-S", "-X", "utf8", "-c", probe_runner]
    with (
        tempfile.TemporaryFile(dir=root.parent) as log_file,
        ProcessTreeGuard() as tree,
    ):
        proc = subprocess.Popen(
            command, cwd=root, env=run_env, stdin=subprocess.DEVNULL,
            stdout=log_file, stderr=subprocess.STDOUT,
        )
        tree.attach(proc)
        deadline = time.monotonic() + 5.0

        def _read_log() -> str:
            log_file.seek(0)
            return log_file.read().decode("utf-8", errors="replace")[-2000:]

        def _read_exc() -> str:
            try:
                return exc_log.read_text(encoding="utf-8", errors="replace")[-1600:].strip()
            except OSError:
                return ""

        try:
            ready = False
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    server_log = _read_log()
                    exc_trace = _read_exc()
                    base = server_log or f"入口启动后立即退出（exit {proc.returncode}）"
                    if exc_trace and "Traceback (most recent call last):" not in server_log:
                        return f"{base}\n捕获到的项目内异常：\n{exc_trace}"
                    return base
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                        ready = True
                        break
                except OSError:
                    time.sleep(0.15)
            if not ready:
                return ""
            for path, expected_status in probe_paths:
                with suppress(OSError):
                    exc_log.unlink()
                status, detail = _http_probe_once(port, path)
                time.sleep(0.05)
                server_log = _read_log()
                if "Traceback (most recent call last):" in server_log:
                    return f"烟测请求 GET {path} 触发服务端异常：\n{server_log}"
                if status is None:
                    exc_trace = _read_exc()
                    return (
                        f"烟测请求 {detail}"
                        + (f"\n捕获到的项目内异常：\n{exc_trace}" if exc_trace else "")
                        + (f"\n服务端日志：\n{server_log}" if server_log else "")
                    )
                if status >= 500:
                    snippet = " ".join(detail.split())[:300]
                    exc_trace = _read_exc()
                    return (
                        f"烟测请求 GET {path} 返回 HTTP {status}（{snippet}）"
                        + (f"\n捕获到的项目内异常（可能被顶层 except 静默吞掉）：\n{exc_trace}" if exc_trace else "")
                        + (f"\n服务端日志：\n{server_log}" if server_log else "")
                    )
                # 区分 404（路由未注册/查询串失配）与 405（方法不匹配或被前序通配路由抢先拦截）。
                if expected_status not in {404, 405} and status == 404:
                    snippet = " ".join(detail.split())[:240]
                    return (
                        f"烟测请求 GET {path} 期望 HTTP {expected_status}，实际返回 HTTP {status}"
                        f"（路由未注册或查询串匹配失败；响应：{snippet}）。"
                        "请核对路由汇总模块的显式导入与注册函数名，严禁用 getattr 静默跳过未注册模块。"
                    )
                if expected_status not in {404, 405} and status == 405:
                    snippet = " ".join(detail.split())[:240]
                    return (
                        f"烟测请求 GET {path} 期望 HTTP {expected_status}，实际返回 HTTP 405"
                        f"（请求方法不匹配，或该路径被前序通配/动态参数路由如 /{{id}} 抢先拦截并返回 405；响应：{snippet}）。"
                        "请核对子路由模块与路由汇总模块中的匹配顺序、方法分支及动态参数校验"
                        "（仅匹配合法参数格式如数字 ID，不得在未命中静态子路径或其他模块方法时返回 405 吞掉后续路由）。"
                    )
            return ""
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            tree.terminate()
            with suppress(OSError):
                exc_log.unlink()


def backend_smoke(files: dict[str, str], plan: RuntimeAcceptance, *, include_pages: bool = False) -> str:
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
        def _redact_tmp(text: str) -> str:
            text = text.replace(str(root), "<tmp>").replace(str(root).replace("\\", "/"), "<tmp>")
            return text[-2000:]

        if result.returncode:
            return _redact_tmp(result.stderr) or "入口导入失败"
        surface = getattr(plan, "surface", None)
        if plan.runtime == "python" and surface and surface != "static":
            probe_paths = _smoke_probe_paths(plan, include_pages=include_pages)
            failure = _startup_probe(root, plan.entry, files.get(plan.entry, ""), env, probe_paths=probe_paths)
            return _redact_tmp(failure) if failure else ""
        return ""


def select_repair_files(
    file_map: dict[str, str],
    acceptance_output: str,
    runtime_plan: RuntimeAcceptance | None,
    entries: dict[str, PlannedFile] | None = None,
) -> dict[str, str]:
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
        if getattr(runtime_plan, "surface", None) != "static":
            paths.extend(_route_hub_candidates(file_map)[:2])
    # 401/403 鉴权失败与 404/405 路由失败通常不带 Python 堆栈，需主动把两跳之外的鉴权/路由/HTTP 辅助模块纳入修复上下文。
    upper_log = log.upper()
    http_hint_tokens: tuple[str, ...] = ()
    if re.search(r"\b(?:401|403)\b|UNAUTHENTICATED|UNAUTHORIZED|FORBIDDEN|SET-COOKIE|COOKIE", upper_log):
        http_hint_tokens += ("auth", "session", "security", "validation", "pages", "route", "http", "config")
    if re.search(r"\b(?:404|405)\b|NOT_FOUND|METHOD_NOT_ALLOWED", upper_log):
        http_hint_tokens += ("route", "router", "http", "pages")
    if re.search(r"TIMEOUTERROR|TIMED OUT", upper_log):
        http_hint_tokens += ("http", "server", "pages", "route")
    if re.search(
        r"CONCURRENT|DEADLOCK|BUSY_TIMEOUT|DATABASE IS LOCKED|\b503\b|SERVICE_BUSY|CONFLICT_COUNT|未在超时前结束",
        upper_log,
    ):
        http_hint_tokens += ("db", "database", "store", "sqlite", "transaction")
    if http_hint_tokens:
        hinted = [
            path for path in file_map
            if not _is_test_path(path, runtime_plan)
            and path.endswith((".py", ".js", ".mjs", ".cjs"))
            and any(token in path.lower() for token in http_hint_tokens)
        ]
        # 把关键后端鉴权/路由文件排在前面，避免超大项目裁剪时被后面的长测试文件挤掉。
        paths = [*hinted, *paths]
    if entries:
        # 补充命中文件的直接依赖，避免日志只指向入口或测试时遗漏根因实现文件。
        for path in list(paths):
            if entry := entries.get(path):
                paths.extend(dep for dep in entry.dependencies if dep in file_map)
    return {path: file_map[path] for path in dict.fromkeys(paths) if path in file_map}


def guard_test_counts(outcome: ProjectAcceptance, best_passed_tests: int) -> ProjectAcceptance:
    metrics = outcome.test_metrics
    if outcome.status == "passed" and (metrics.get("passed", 0) < best_passed_tests or metrics.get("skipped", 0)):
        reason = (f"修复通过删减/跳过测试绕过失败。请恢复被删测试与断言，取消跳过，"
                  f"至少通过 {best_passed_tests} 项测试。")
        return outcome.model_copy(update={"status": "failed", "summary": reason,
                                          "output": outcome.output + "\n" + reason})
    return outcome


def _local_python_modules(paths: Set[str]) -> set[str]:
    """收集文件清单内可见的本地 Python 模块名，兼容顶层及 src/ 目录布局。"""
    modules: set[str] = set()
    for path in paths:
        if not path.endswith(".py"):
            continue
        parts = PurePosixPath(path).parts
        modules.add(parts[0].removesuffix(".py"))
        if len(parts) >= 2 and parts[0] in {"src", "app", "lib"}:
            modules.add(parts[1].removesuffix(".py"))
        if parts[-1] != "__init__.py":
            modules.add(PurePosixPath(path).stem)
    return modules


_FRONTEND_SUFFIXES = (".css", ".html", ".htm", ".js", ".mjs")
_PAGE_MODULE_KEYWORDS = ("page", "template", "view", "ui", "html", "web")


def _is_frontend_entry(entry_path: str) -> bool:
    lower = entry_path.lower()
    if lower.endswith(_FRONTEND_SUFFIXES):
        return True
    if lower.endswith(".py") and not any(seg.startswith("test") for seg in PurePosixPath(lower).parts):
        stem = PurePosixPath(lower).stem
        return any(kw in stem for kw in _PAGE_MODULE_KEYWORDS)
    return False


def _file_engineering_context(entry_path: str, engineering_context: dict | None) -> dict | None:
    if not engineering_context:
        return None
    tasks = [
        task for task in engineering_context.get("tasks", [])
        if entry_path in task.get("deliverables", [])
    ]
    req_ids = {rid for task in tasks for rid in task.get("requirement_ids", [])}
    mod_ids = {mid for task in tasks for mid in task.get("module_ids", [])}
    modules = [
        m for m in engineering_context.get("modules", [])
        if not mod_ids or m.get("id") in mod_ids or req_ids.intersection(m.get("requirement_ids", []))
    ]
    matched_mod_ids = {m.get("id") for m in modules}
    interfaces = [
        i for i in engineering_context.get("interfaces", [])
        if not matched_mod_ids or i.get("source_module") in matched_mod_ids or i.get("target_module") in matched_mod_ids
    ]
    entities = [
        e for e in engineering_context.get("entities", [])
        if not matched_mod_ids or e.get("module_id") in matched_mod_ids
    ]
    pages = [
        p for p in engineering_context.get("pages", [])
        if not matched_mod_ids or p.get("module_id") in matched_mod_ids
    ]
    result = {
        "关联任务与完成标准": tasks[:6],
        "模块": modules[:8],
        "接口": interfaces[:12],
        "实体": entities[:8],
    }
    if pages:
        result["页面与交互"] = pages[:8]
    visual_system = engineering_context.get("visual_system")
    if visual_system and _is_frontend_entry(entry_path):
        result["视觉设计规范（VisLexicon）"] = visual_system
    return result


_ROUTE_HUB_SUFFIXES = (
    "routes/__init__.py",
    "routes/router.py",
    "router.py",
    "routes.py",
)


def _extract_smoke_route_path(failure: str) -> str | None:
    match = re.search(r"烟测请求\s+[A-Z]+\s+(/[^\s（(]+)", failure)
    if not match:
        return None
    raw = match.group(1).split("?", 1)[0].rstrip("。，；,;")
    return raw if raw.startswith("/") else None


def _is_route_hub(path: str) -> bool:
    return path.replace("\\", "/").endswith(_ROUTE_HUB_SUFFIXES)


def _route_hub_candidates(file_map: dict[str, str]) -> list[str]:
    ranked: list[tuple[int, str]] = []
    for candidate in file_map:
        norm = candidate.replace("\\", "/")
        if not norm.endswith(_ROUTE_HUB_SUFFIXES):
            continue
        source = file_map[candidate]
        score = 2 if re.search(r"\bdef\s+(?:handle|dispatch|register_all_routes)\b", source) else 1
        ranked.append((score, candidate))
    ranked.sort(key=lambda item: (-item[0], len(item[1]), item[1]))
    return [path for _, path in ranked]


def _route_prefix_candidates(req_path: str) -> tuple[list[str], str | None]:
    parts = [seg for seg in req_path.split("/") if seg]
    prefixes: list[str] = []
    if len(parts) >= 2:
        parent = "/" + "/".join(parts[:-1])
        prefixes.extend([parent + "/", parent])
    resource = parts[-2] if len(parts) >= 2 else (parts[0] if parts else None)
    if resource and resource.lower() in {"api", "v1", "v2"} and len(parts) >= 2:
        resource = parts[-1]
    return prefixes, resource


def _route_conflict_modules(file_map: dict[str, str], failure: str, *, require_405: bool = False) -> list[str]:
    req_path = _extract_smoke_route_path(failure)
    if not req_path:
        return []
    prefixes, resource = _route_prefix_candidates(req_path)
    ranked: list[tuple[int, str]] = []
    for path, source in file_map.items():
        norm = path.replace("\\", "/")
        if not norm.endswith(".py") or _is_route_hub(norm):
            continue
        if "/tests/" in f"/{norm}" or norm.startswith("tests/"):
            continue
        has_405 = "405" in source or "METHOD_NOT_ALLOWED" in source
        if require_405 and not has_405:
            continue
        score = 0
        if req_path in source:
            score += 4
        if any(prefix in source for prefix in prefixes):
            score += 3
        if resource and PurePosixPath(norm).stem.lower() == resource.lower():
            score += 3
        if has_405:
            score += 2
        if score >= (5 if require_405 else 3):
            # 对返回 405 且含宽泛路径前缀但不校验具体静态末段的文件略微加权，优先命中抢占模块。
            if require_405 and req_path not in source and any(prefix in source for prefix in prefixes):
                score += 2
            ranked.append((score, path))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return [path for _, path in ranked]


_DB_MODULE_NAMES = ("db.py", "database.py", "store.py", "storage.py")
_DB_FAILURE_PATTERN = re.compile(
    r"cannot\s+(?:commit|rollback)|no\s+transaction\s+is\s+active|数据库初始化失败"
    r"|database\s+is\s+locked|sqlite3\.",
    re.IGNORECASE,
)


def _db_module_candidates(file_map: dict[str, str]) -> list[str]:
    ranked: list[tuple[int, str]] = []
    for path in file_map:
        norm = path.replace("\\", "/")
        if not norm.endswith(".py") or "/tests/" in f"/{norm}" or norm.startswith("tests/"):
            continue
        name = PurePosixPath(norm).name.lower()
        if name in _DB_MODULE_NAMES:
            ranked.append((0 if name == "db.py" else 1, path))
    ranked.sort(key=lambda item: (item[0], len(item[1]), item[1]))
    return [path for _, path in ranked]


def _blame_smoke_failure(file_map: dict[str, str], default_entry: str, failure: str) -> str:
    """从启动烟测 traceback、405 抢占、404 未注册路由或数据库初始化错误中定位最深层故障文件，避免错修入口文件。"""
    normalized = failure.replace("\\", "/")
    hits = re.findall(r'File "([^"]+\.py)", line \d+', normalized)
    for hit in reversed(hits):
        for candidate in sorted(file_map, key=len, reverse=True):
            if hit == candidate or hit.endswith("/" + candidate):
                return candidate
    if _DB_FAILURE_PATTERN.search(failure):
        if dbs := _db_module_candidates(file_map):
            return dbs[0]
    if "HTTP 405" in failure or "抢先拦截" in failure or "请求方法不匹配" in failure:
        if conflict_405 := _route_conflict_modules(file_map, failure, require_405=True):
            return conflict_405[0]
        if hubs := _route_hub_candidates(file_map):
            return hubs[0]
    if "路由未注册" in failure:
        if hubs := _route_hub_candidates(file_map):
            return hubs[0]
    return default_entry
def _missing_admin_password_bootstrap(
    file_map: dict[str, str],
    runtime: RuntimeAcceptance | None,
) -> bool:
    """检查验收约定引用了 {{ADMIN_PASSWORD}} 时，后端业务代码是否实际读取该环境变量。"""
    if runtime is None or runtime.runtime != "python" or runtime.surface == "static":
        return False
    checks_json = json.dumps([c.model_dump() for c in runtime.checks])
    if "{{ADMIN_PASSWORD}}" not in checks_json:
        return False
    for path, src in file_map.items():
        norm = path.replace("\\", "/").lower()
        if not norm.endswith(".py"):
            continue
        if norm.startswith(("tests/", "test/", "scripts/")) or PurePosixPath(norm).name.startswith("test_"):
            continue
        if "ADMIN_PASSWORD" in src:
            return False
    return True


def _attach_same_round_dep_notice(
    entry: PlannedFile,
    problems: list[str],
    updated_this_round: set[str],
) -> list[str]:
    touched = [dep for dep in entry.dependencies if dep in updated_this_round]
    if not touched:
        return problems
    notice = (
        "【同轮已更新上游依赖】本轮已先修改依赖文件 "
        + "、".join(touched)
        + "；请务必以当前『依赖源码』中的最新函数签名与返回字典键名为准，"
        "若下方修复意见与最新依赖源码中的字段名冲突，一律服从最新依赖源码并保持一致，禁止互相改反。"
    )
    return [notice, *problems]


def _format_review_note(item: Finding) -> str:
    prefix = "[建议] " if item.severity == "minor" else ""
    return f"{prefix}{item.path}：{item.issue}"


def generate_files(
    model: ModelRunner,
    idea: str,
    report: str,
    *,
    verify_locally: bool,
    decisions: Sequence[str] = (),
    decide: Callable[[DesignQuestion], str] | None = None,
    engineering_context: dict | None = None,
) -> tuple[dict[str, str], list[str], str, ProjectAcceptance]:
    def stage(phase: str) -> None:
        model.store.check_cancel(model.run_id)
        model.store.set_stage(model.run_id, phase)

    choices = list(decisions)
    plan_input = {
        "原始想法": idea, "已确认报告": report,
        "用户确认的构建取舍": list(choices), "已启用本机验收": verify_locally,
    }
    if engineering_context and engineering_context.get("visual_system"):
        plan_input["视觉设计规范（VisLexicon）"] = engineering_context["visual_system"]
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
    local_modules = _local_python_modules(set(entries))
    file_map: dict[str, str] = {}

    def generate(entry: PlannedFile, problems: list[str], *, layer_patch=False) -> None:
        action = "修复" if problems else "生成"
        kind = "file_repair" if problems else "file"
        dependency_code = {path: file_map[path] for path in entry.dependencies}
        existing = file_map.get(entry.path)
        # 修复模式下自动带入直接下游调用方，避免修改路由/工具函数时看不到调用方的解包与参数约定。
        caller_paths = (
            {
                item.path for item in plan.files
                if entry.path in item.dependencies and item.path in file_map
            }
            if problems
            else set()
        )
        def _mentioned(path: str) -> bool:
            dotted = PurePosixPath(path).with_suffix("").as_posix().replace("/", ".")
            return any(path in issue or (dotted and dotted in issue) for issue in problems)

        route_related: set[str] = set()
        if problems:
            for issue in problems:
                if any(marker in issue for marker in ("路由未注册", "抢先拦截", "请求方法不匹配")):
                    route_related.update(_route_hub_candidates(file_map))
                    route_related.update(_route_conflict_modules(file_map, issue, require_405=False)[:4])
                if _DB_FAILURE_PATTERN.search(issue):
                    route_related.update(_db_module_candidates(file_map)[:2])

        related_code = {
            path: source for path, source in file_map.items()
            if problems and path != entry.path and path not in dependency_code
            and (path in caller_paths or path in route_related or _mentioned(path))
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
        if eng_ctx := _file_engineering_context(entry.path, engineering_context):
            payload["关联设计与任务验收"] = eng_ctx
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
            if stdlib_only and entry.path.endswith((".html", ".htm")) and re.search(r"\{%[\s\S]*?%\}", output.content):
                raise ValueError(
                    f"{entry.path} 包含 Jinja2 模板控制语法（{{% ... %}}），但 Python 标准库环境未安装 Jinja2。"
                    "请改用静态 HTML 骨架配合原生 JS fetch('/api/...') 渲染，或仅用纯文本占位符。"
                )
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

                try:
                    patch = model.run("project_patch", "tech", patch_payload, SourcePatch, check_patch)
                    result = apply_source_patch(existing, patch)
                    check(result)
                except BuildModelTimeout:
                    raise
                except (ModelInvalidOutput, ValueError) as exc:
                    # 仅在局部补丁校验失败（空补丁、重叠、行号越界、语法错误等）时回退整文件重写；
                    # 连接错误/限流等瞬时故障不盲目重跑整文件，避免扩大改动与浪费额度。
                    model.store.activity(
                        model.run_id,
                        f"{entry.path} 的局部补丁未通过校验，改用整文件重写：{str(exc)[:160]}",
                        kind=kind, state="running", subject=entry.path,
                    )
                    result = None
            else:
                result = None
            try:
                if result is None:
                    attempt_payload = payload
                    if existing is None and entry.path.endswith((".py", ".html", ".htm", ".js", ".mjs")) and any(
                        call["task"].startswith(f"project_file:tech:{digest(payload)[:20]}:")
                        and call["diagnostic"] == "请求超时"
                        for call in model.store.call_log(model.run_id)
                    ):
                        attempt_payload = dict(payload)
                        attempt_payload.pop("已确认报告", None)
                        attempt_payload["输出要求"] = (
                            "上次生成当前文件超时。按共享契约、当前文件职责和独立验收约定紧凑实现，"
                            "目标 5000 字符以内。将其他已规划模块的职责交给对应模块，"
                            "通过文件清单和共享契约约定接口，不把模板、CSS 或其他模块实现复制到本文件。"
                            "HTML/JS 优先使用原生浏览器能力，不内嵌大型库。"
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

    def review(round_number: int, *, acceptance_summary: str | None = None) -> Review:
        can_ask = round_number == 1 and decide is not None
        schema = InitialReview if can_ask else Review
        exclude_tests = verify_locally or sum(map(len, file_map.values())) > 45_000
        review_map = _review_source_subset(file_map, plan.acceptance, exclude_tests=exclude_tests)
        payload = {
            "用户想法": idea,
            "已确认报告": file_context(report),
            "用户确认的构建取舍": list(choices),
            "允许提出用户取舍": can_ask,
            "共享契约": plan.contracts,
            "独立验收约定": plan.acceptance.model_dump() if plan.acceptance else None,
            "完整文件清单": list(file_map),
            "项目接口索引": build_interface_index(file_map),
            "源码": review_map,
            "审查轮次": round_number,
        }
        if exclude_tests and len(review_map) < len(file_map):
            payload["审查说明"] = (
                "自动化测试文件将在随后独立执行验收，大体积纯样式表亦已省略正文；"
                "请聚焦业务前后端源码、路由与独立验收契约的一致性。"
            )
        if acceptance_summary:
            payload["已完成运行验收"] = acceptance_summary
        key = prefix + f"review:{digest([payload, prompts.TASKS['project_review']])}"
        if saved := model.store.cached(model.run_id, key):
            return CombinedReview.model_validate_json(saved)
        stage("project_review")
        started = time.monotonic()
        result = review_sources(model, payload, schema, validate_review)
        model.store.activity(
            model.run_id, f"源码审查发现 {len(result.findings)} 项问题", time.monotonic() - started,
            kind="review", state="needs_review" if result.findings else "passed",
            subject=f"第 {round_number} 轮",
            checkpoint=(key, result.model_dump_json()),
        )
        return result

    layers = partition_plan_layers(plan.files, plan.acceptance)
    for layer, group in layers:
        for entry in group:
            generate(entry, [])
            # 测试层在启用本机验收时对每个新生成的 Python 测试文件做即时单文件冒烟，
            # 提前在小上下文里修掉单测/接口错位，避免全部测试积压到最后一起触发上下文爆炸。
            runtime = plan.acceptance
            if (
                verify_locally
                and layer == LAYERS[3]
                and runtime
                and runtime.runtime == "python"
                and entry.path in runtime.tests
            ):
                failure = run_single_python_test(file_map, entry.path)
                model.store.activity(
                    model.run_id,
                    f"{entry.path} 单文件测试{'通过' if not failure else '未通过，尝试即时局部修复'}",
                    kind="test_smoke", subject=entry.path,
                    state="passed" if not failure else "needs_review",
                )
                if failure:
                    culprit = _blame_smoke_failure(file_map, entry.path, failure)
                    is_prod_culprit = not _is_test_path(culprit, runtime)
                    is_test_code_error = culprit == entry.path and any(
                        token in failure
                        for token in (
                            "AttributeError:", "NameError:", "ImportError:",
                            "ModuleNotFoundError:", "SyntaxError:", "TypeError:",
                        )
                    )
                    # 仅当堆栈明确指向业务代码或当前测试自身语法/导入/属性错误时才即时局部修补；
                    # HTTP 业务断言失败（如 401 != 200）留给全局 project_runtime_repair 结合服务端源码一次根治，
                    # 避免盲目反复修改 tests/support.py。
                    if is_prod_culprit or is_test_code_error:
                        target = entries.get(culprit, entry)
                        generate(target, [f"单文件测试 {entry.path} 运行失败：\n{failure}"], layer_patch=True)
        for cycle in range(5):
            problems = {}
            for issue in check_cross_file_contracts(file_map, known_paths=set(entries)):
                path = issue["path"]
                if issue["severity"] == "warning":
                    if issue["code"] == "missing_static_asset":
                        # 前端层就绪后，仅当存在唯一同名静态资源时提示修正路径，其余不阻断构建。
                        if layer == LAYERS[2] and cycle == 0:
                            missing_name = PurePosixPath(issue["issue"].rsplit(" ", 1)[-1]).name
                            matches = [p for p in entries if PurePosixPath(p).name == missing_name]
                            if len(matches) == 1:
                                problems.setdefault(path, []).append(
                                    f"{issue['issue']}，文件清单中实际路径为 {matches[0]}，请改为正确引用。"
                                )
                        continue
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
            if verify_locally and runtime and runtime.surface != "static" and not problems:
                if layer == LAYERS[1]:
                    if _missing_admin_password_bootstrap(file_map, runtime):
                        problems.setdefault(runtime.entry, []).append(
                            "独立验收约定使用 {{ADMIN_PASSWORD}} 登录内置 admin 账号，但后端业务源码中均未读取环境变量 "
                            "ADMIN_PASSWORD 来初始化管理员账号；请在入口启动初始化阶段（init_db 后）检测 "
                            "os.environ.get('ADMIN_PASSWORD') 非空时幂等创建或同步内置 admin 账号（使用项目统一的密码哈希函数），"
                            "禁止仅在 scripts/seed_demo.py 中创建，且不要写入其他虚构业务数据。"
                        )
                    elif failure := backend_smoke(file_map, runtime, include_pages=False):
                        culprit = _blame_smoke_failure(file_map, runtime.entry, failure)
                        problems[culprit] = [failure]
                elif layer == LAYERS[2] and runtime.surface == "web":
                    if failure := backend_smoke(file_map, runtime, include_pages=True):
                        culprit = _blame_smoke_failure(file_map, runtime.entry, failure)
                        problems[culprit] = [failure]
            model.store.activity(model.run_id, f"{layer} 第 {cycle + 1} 次自检，涉及 {len(problems)} 个文件",
                                 kind="layer_check", subject=layer, state="needs_review" if problems else "passed")
            if not problems:
                break
            if cycle == 4:
                raise ProjectRepairError(f"{layer} 四轮局部修复后仍存在问题：{problems}")
            for entry in plan.files:
                if entry.path in problems:
                    generate(entry, problems[entry.path], layer_patch=True)
    notes = []
    try:
        initial = review(1)
        by_path: dict[str, list[str]] = {}
        minor_notes: list[str] = []
        for issue in initial.findings:
            if issue.severity == "minor":
                minor_notes.append(_format_review_note(issue))
            else:
                by_path.setdefault(issue.path, []).append(issue.issue)
        if decide and isinstance(initial, InitialReview) and (choice := initial.choice):
            question = DesignQuestion.model_validate(choice.model_dump(exclude={"paths"}))
            reply = decide(question)
            choices.append(reply)
            for path in choice.paths:
                by_path.setdefault(path, []).append(f"按本次用户确认调整。{reply}")
        if by_path:
            notes = [
                f"{path}（待复查）：{issue}"
                for path, issues in by_path.items() for issue in issues
            ] + minor_notes
            before = file_map.copy()
            updated_this_round: set[str] = set()
            for entry in plan.files:
                if entry.path in by_path:
                    prev_body = file_map.get(entry.path)
                    generate(entry, _attach_same_round_dep_notice(entry, by_path[entry.path], updated_this_round))
                    if file_map.get(entry.path) != prev_body:
                        updated_this_round.add(entry.path)
            if file_map != before:
                notes = [_format_review_note(item) for item in review(2).findings]
        elif minor_notes:
            notes = minor_notes
    except (BuildModelTimeout, ProjectRepairError):
        raise
    except (ModelError, ValueError) as exc:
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
    seen = {digest(file_map)}
    max_repair_attempts = 8

    def progress(outcome):
        metrics = outcome.test_metrics or {}
        has_metrics = int(bool(metrics))
        passed = metrics.get("passed", 0) - metrics.get("skipped", 0)
        failed = metrics.get("failed", 0)
        checks = min(len(runtime_plan.checks), outcome.output.count("通过：")) if runtime_plan else 0
        persistence_ok = int((outcome.persistence_check or {}).get("status") == "passed")
        browser_ok = int((outcome.browser_smoke or {}).get("status") == "passed")
        return has_metrics, passed, -failed, checks, persistence_ok, browser_ok

    while acceptance.status == "failed" and attempt < max_repair_attempts:
        attempt += 1
        metrics = acceptance.test_metrics
        minimum_tests = max(minimum_tests, sum(metrics.get(k, 0) for k in ("passed", "failed", "skipped")))
        if not acceptance.cold_start and "冷启动" in acceptance.summary:
            notes.append("请修复本机临时目录配置后重新验收，未请求模型修改项目。")
            break
        try:
            repair_input = {
                "共享契约": plan.contracts,
                "用户确认的构建取舍": list(choices),
                "验收约定": runtime_plan.model_dump(),
                "文件清单": list(file_map),
                "源码": select_repair_files(file_map, acceptance.output, runtime_plan, entries),
                "项目接口索引": build_interface_index(file_map),
                "验收日志": acceptance.output,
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
            key = prefix + f"runtime_repair:{digest([repair_input, prompts.TASKS['project_runtime_repair']])}"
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
                        f"运行日志指向此测试。保留业务断言并修复可复现失败。\n{acceptance.output}"
                    )
            before = file_map.copy()
            updated_this_round: set[str] = set()
            for entry in plan.files:
                if entry.path in by_path:
                    prev_body = file_map.get(entry.path)
                    generate(entry, _attach_same_round_dep_notice(entry, by_path[entry.path], updated_this_round))
                    if file_map.get(entry.path) != prev_body:
                        updated_this_round.add(entry.path)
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
                    if progress(acceptance) > progress(best_acceptance):
                        best_files, best_acceptance = verified_files, acceptance
                        stalled = 0
                    else:
                        stalled += 1
                        if stalled >= 2:
                            notes.append("连续两轮没有增加已通过的测试或 HTTP 检查，停止修复。")
                            break
                if acceptance.status != "failed":
                    notes = [
                        _format_review_note(item)
                        for item in review(3, acceptance_summary=acceptance.summary).findings
                    ]
            else:
                notes.append("本轮运行修复未改变源码，保留最近一次验收结果。")
                break
        except BuildModelTimeout:
            raise
        except (ModelError, ValueError) as exc:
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
    design_md: str | None = None,
) -> ProjectBuildResult:
    destination = project_destination(build.directory)
    payload = {**files, DESIGN: redact_secrets(report), CHECKS: redact_secrets(project_checks(notes, acceptance))}
    if design_md is not None:
        payload[DESIGN_SYSTEM] = redact_secrets(design_md)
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
