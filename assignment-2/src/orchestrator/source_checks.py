"""Validate complete task outputs in memory before publishing any file."""
import ast
import json
import os
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import PurePosixPath

from .plan import PlanError


def apply_patches(previous, patches):
    if not previous or not isinstance(patches, list) or not patches:
        raise PlanError("局部补丁需要上轮产物和非空 patches")
    files = previous.copy()
    for patch in patches:
        if (not isinstance(patch, dict) or set(patch) != {"path", "find", "replace"}
                or not all(isinstance(v, str) for v in patch.values())):
            raise PlanError("补丁应包含 path、find、replace 文本")
        path, find = patch["path"], patch["find"]
        if path not in files or not find or files[path].count(find) != 1:
            raise PlanError(f"{path} 补丁未找到唯一匹配")
        files[path] = files[path].replace(find, patch["replace"], 1)
    return files


class Scripts(HTMLParser):
    active = False

    def handle_starttag(self, tag, attrs):
        props = dict(attrs)
        self.active = (tag == "script" and "src" not in props and
                       (props.get("type") or "").strip().lower() in
                       {"", "module", "text/javascript", "application/javascript"})

    def handle_data(self, data):
        if self.active:
            check_js(self.path, data)

    def handle_endtag(self, tag):
        self.active = False


def check_js(path, text):
    if node := shutil.which("node"):
        try:
            result = subprocess.run(
                [node, "--input-type=module", "--check"], input=text.encode(),
                env={k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ},
                capture_output=True, timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PlanError(f"{path} 无法完成 JavaScript 检查") from exc
        if result.returncode:
            raise PlanError(f"{path} JavaScript 语法错误：{result.stderr[:800].decode(errors='replace')}")


def validate_syntax(path, text):
    suffix = PurePosixPath(path).suffix.lower()
    try:
        if suffix == ".py":
            ast.parse(text, filename=path)
        elif suffix == ".json":
            json.loads(text)
        elif suffix in {".js", ".mjs"}:
            check_js(path, text)
        elif suffix in {".html", ".htm"}:
            parser = Scripts()
            parser.path = path
            parser.feed(text)
            parser.close()
    except (SyntaxError, json.JSONDecodeError) as exc:
        raise PlanError(f"{path} 语法错误：{exc}") from exc
