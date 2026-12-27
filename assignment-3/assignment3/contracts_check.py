"""Static interfaces for generated projects. Never execute project code here."""
import ast
import posixpath
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.forms = []
        self.assets = []
        self.inline_scripts = []
        self._current_script = None

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if data.get("id"):
            self.ids.add(data["id"])
        if tag == "form":
            self.forms.append({"action": data.get("action") or "", "method": (data.get("method") or "get").upper()})
        if tag == "script":
            raw = data.get("src") or ""
            if raw:
                url = urlsplit(raw)
                if url.path and not url.scheme and not url.netloc:
                    self.assets.append(url.path)
            elif (data.get("type") or "").strip().lower() in {
                "", "module", "text/javascript", "application/javascript",
            }:
                self._current_script = []
        elif tag == "link":
            raw = data.get("href") or ""
            url = urlsplit(raw)
            if url.path and not url.scheme and not url.netloc:
                self.assets.append(url.path)

    def handle_data(self, data):
        if self._current_script is not None:
            self._current_script.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self._current_script is not None:
            self.inline_scripts.append("".join(self._current_script))
            self._current_script = None


FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def symbols(tree):
    names = set()
    for node in tree.body:
        if isinstance(node, (*FUNCTIONS, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                names.update(n.id for n in ast.walk(target) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
                if isinstance(target, ast.Name) and target.id == "__all__" and node.value:
                    names.update(n.value for n in ast.walk(node.value) if isinstance(n, ast.Constant)
                                 and isinstance(n.value, str))
    return names


def _dict_route_values(node: ast.Dict) -> list[ast.AST]:
    """提取字典路由表中的路径常量，如 {'/api/spaces': ...} 或 {('POST', '/api/login'): ...}。"""
    methods = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
    values: list[ast.AST] = []
    for key in node.keys:
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            values.append(key)
        elif (
            isinstance(key, ast.Tuple)
            and len(key.elts) == 2
            and isinstance(key.elts[0], ast.Constant)
            and isinstance(key.elts[0].value, str)
            and key.elts[0].value.upper() in methods
            and isinstance(key.elts[1], ast.Constant)
            and isinstance(key.elts[1].value, str)
        ):
            values.append(key.elts[1])
    return values


def _format_func_signature(node) -> str:
    args = node.args
    params = [a.arg for a in args.posonlyargs + args.args]
    if args.vararg:
        params.append("*" + args.vararg.arg)
    params.extend(a.arg for a in args.kwonlyargs)
    if args.kwarg:
        params.append("**" + args.kwarg.arg)
    signature = f"{node.name}({', '.join(params)})"
    if node.returns is not None:
        try:
            ret = " ".join(ast.unparse(node.returns).split())
            if len(ret) > 60:
                ret = ret[:57] + "..."
            if ret:
                signature = f"{signature} -> {ret}"
        except (ValueError, TypeError, RecursionError):
            pass
    return signature


def _extract_routes_and_tables(tree) -> tuple[list[str], list[str]]:
    routes, tables = set(), set()
    route_calls = {
        "startswith", "compile", "route", "get", "post", "put", "patch", "delete", "path", "match", "fullmatch"
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            tables.update(re.findall(r'(?i)\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?["\x60\[]?(\w+)', node.value))
        if isinstance(node, ast.Compare):
            values = [node.left, *node.comparators]
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in route_calls:
            values = node.args[:1]
        elif isinstance(node, ast.Dict):
            values = _dict_route_values(node)
        else:
            continue
        for value in values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                route = value.value.removeprefix("^").removesuffix("$")
                if route.startswith("/"):
                    routes.add(route)
    return sorted(routes), sorted(tables)


def python_index(tree):
    exports = []
    for node in tree.body:
        if isinstance(node, FUNCTIONS):
            exports.append(_format_func_signature(node))
        elif isinstance(node, ast.ClassDef):
            exports.append(node.name)
            exports.extend(f"{node.name}.{m.name}" for m in node.body
                           if isinstance(m, FUNCTIONS) and not m.name.startswith("_"))
    exports.extend(sorted(name for name in symbols(tree) if name.isidentifier() and name.isupper() and name not in exports))
    routes, tables = _extract_routes_and_tables(tree)
    return dict(exports=exports, routes=routes, tables=tables)


def _js_references(source: str):
    calls = re.findall(r"""fetch\s*\(\s*['"\x60](/api/[^'"\x60$?#\s]*)""", source)
    ids = re.findall(r"""(?:getElementById\s*\(\s*['"]|querySelector\s*\(\s*['"]#)([\w:-]+)['"]""", source)
    routes = re.findall(r"""(?:\.(?:get|post|put|patch|delete|use|route)\s*\(|===?|\.startsWith\()\s*['"\x60](/api/[^'"\x60]*)""", source)
    return calls, ids, routes


def extract(path, source):
    if path.endswith(".py"):
        return python_index(ast.parse(source))
    if path.endswith((".html", ".htm")):
        page = Page()
        page.feed(source)
        page.close()
        result = dict(element_ids=sorted(page.ids), form_actions=page.forms, script_srcs=page.assets)
        inline = "\n".join(page.inline_scripts)
        if inline:
            calls, ids, _ = _js_references(inline)
            if calls:
                result["api_calls"] = calls
            if ids:
                result["dom_ids"] = ids
        return result
    if path.endswith((".js", ".mjs", ".cjs")):
        exports = re.findall(r"\bexport\s+(?:default\s+)?(?:async\s+)?(?:function|class|const|let|var)\s+([\w$]+)", source)
        exports += re.findall(r"\bexport\s+default\s+(?!(?:function|class|async)\b)([\w$]+)", source)
        calls, ids, routes = _js_references(source)
        return dict(exports=exports, api_calls=calls, dom_ids=ids, routes=routes)
    return {}


def build_interface_index(file_map: dict[str, str]) -> dict[str, dict]:
    result = {}
    for path, source in file_map.items():
        try:
            result[path] = extract(path, source)
        except (SyntaxError, ValueError, RecursionError, TypeError, AssertionError):
            result[path] = {}
    return result


def check_imports(path, folder, modules, names, paths, report):
    if path in modules:
        for node in ast.walk(modules[path]):
            if not isinstance(node, ast.ImportFrom):
                continue
            module = (node.module or "").replace(".", "/")
            bases = [posixpath.join(folder, "../" * (node.level - 1))] if node.level else ["", folder]
            stem = [posixpath.normpath(posixpath.join(base, module)) for base in bases]
            target = next((m + suffix for m in stem for suffix in ("/__init__.py", ".py")
                           if m + suffix in names), None)
            if not target or "*" in names[target]:
                continue
            for alias in node.names:
                if alias.name == "*" or alias.name in names[target]:
                    continue
                if target.endswith("/__init__.py") and any(
                    f"{m}/{alias.name}{ext}" in paths for m in stem for ext in (".py", "/__init__.py")
                ):
                    continue
                report(path, "missing_local_symbol", f"{target} 未定义 {alias.name}，可用符号 {sorted(names[target])}")


def _asset_exists(folder: str, asset: str, paths: set[str]) -> bool:
    resolved = posixpath.normpath(posixpath.join(folder, asset)).lstrip("/")
    stripped = asset.lstrip("/")
    if resolved in paths or stripped in paths:
        return True
    # 兼容模板写 /static/foo.js 而文件实际位于 static/foo.js 或剥离首段前缀后的唯一匹配。
    if stripped.startswith("static/") and stripped[7:] in paths:
        return True
    basename = posixpath.basename(stripped)
    if basename and stripped.startswith(("static/", "assets/", "public/")):
        matches = [p for p in paths if p.endswith("/" + stripped) or p == stripped[len(stripped.split("/")[0]) + 1:]]
        if len(matches) == 1:
            return True
    return False


def _is_pipe_expr(expr: ast.AST) -> bool:
    return (
        (isinstance(expr, ast.Name) and expr.id == "PIPE")
        or (isinstance(expr, ast.Attribute) and expr.attr == "PIPE")
    )


def _is_popen_call(node: ast.Call) -> bool:
    func = node.func
    return (
        (isinstance(func, ast.Name) and func.id == "Popen")
        or (isinstance(func, ast.Attribute) and func.attr == "Popen")
    )


def check_test_popen_pipes(path: str, tree: ast.AST, report) -> None:
    """拦截测试中未消费的 Popen(stdout/stderr=PIPE)，避免 Windows 4KB 管道缓冲满导致服务端死锁。"""
    base = posixpath.basename(path)
    parts = set(path.split("/")[:-1])
    if not (base.startswith("test_") or parts & {"test", "tests", "__tests__"}):
        return
    scopes = [node for node in ast.walk(tree) if isinstance(node, (*FUNCTIONS, ast.Module))]
    checked_calls: set[int] = set()
    for scope in scopes:
        # 优先在函数作用域检查，最后再处理模块级代码。
        if isinstance(scope, ast.Module):
            nodes = [n for n in ast.walk(scope) if id(n) not in checked_calls]
        else:
            nodes = list(ast.walk(scope))
        has_communicate = any(
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == "communicate"
            for n in nodes
        )
        for node in nodes:
            if not isinstance(node, ast.Call) or id(node) in checked_calls:
                continue
            if not _is_popen_call(node):
                continue
            checked_calls.add(id(node))
            if has_communicate:
                continue
            bad_kw = [
                kw.arg for kw in node.keywords
                if kw.arg in {"stdout", "stderr"} and _is_pipe_expr(kw.value)
            ]
            if bad_kw:
                report(
                    path,
                    "popen_pipe_deadlock",
                    f"测试启动子进程时对 {'/'.join(bad_kw)} 使用了 subprocess.PIPE 且未调用 communicate()，"
                    "在 Windows 上输出超过 4KB 会阻塞死锁被测服务；请改用 subprocess.DEVNULL 或 tempfile.TemporaryFile()。",
                    "error",
                )
                return


def _is_bare_env_dict(node: ast.AST) -> bool:
    """判断节点是否为未继承 os.environ 且不含 SYSTEMROOT 的裸字典字面量。"""
    if not isinstance(node, ast.Dict):
        return False
    if any(k is None for k in node.keys):
        return False
    return not any(
        isinstance(k, ast.Constant) and isinstance(k.value, str) and k.value.lower() == "systemroot"
        for k in node.keys
    )


def _collect_bare_env_vars(nodes: list[ast.AST]) -> set[str]:
    bare_env_vars: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Assign) and _is_bare_env_dict(node.value):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    bare_env_vars.add(target.id)
    for node in nodes:
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "update"
            and isinstance(node.func.value, ast.Name)
        ):
            bare_env_vars.discard(node.func.value.id)
    return bare_env_vars


def _has_bare_env_popen(nodes: list[ast.AST], bare_env_vars: set[str], checked_calls: set[int]) -> bool:
    for node in nodes:
        if not isinstance(node, ast.Call) or id(node) in checked_calls:
            continue
        if not _is_popen_call(node):
            continue
        checked_calls.add(id(node))
        for kw in node.keywords:
            if kw.arg != "env":
                continue
            if _is_bare_env_dict(kw.value) or (isinstance(kw.value, ast.Name) and kw.value.id in bare_env_vars):
                return True
    return False


def check_test_popen_minimal_env(path: str, tree: ast.AST, report) -> None:
    """拦截测试中未继承 os.environ 的 subprocess.Popen(..., env={...})，避免 Windows 报 WinError 10106。"""
    base = posixpath.basename(path)
    parts = set(path.split("/")[:-1])
    if not (base.startswith("test_") or parts & {"test", "tests", "__tests__"}):
        return
    scopes = [node for node in ast.walk(tree) if isinstance(node, (*FUNCTIONS, ast.Module))]
    checked_calls: set[int] = set()
    for scope in scopes:
        if isinstance(scope, ast.Module):
            nodes = [n for n in ast.walk(scope) if id(n) not in checked_calls]
        else:
            nodes = list(ast.walk(scope))
        bare_env_vars = _collect_bare_env_vars(nodes)
        if _has_bare_env_popen(nodes, bare_env_vars, checked_calls):
            report(
                path,
                "popen_minimal_env",
                "测试中 subprocess.Popen(..., env=...) 未继承 os.environ.copy()（或 {**os.environ, ...}），"
                "Windows 下丢失 SYSTEMROOT 会直接报 WinError 10106；请改为 env = os.environ.copy() 再覆盖 HOST/PORT/DB_PATH。",
                "error",
            )
            return


_JS_TEST_DIRS = {"test", "tests", "__tests__"}


def _is_frontend_js(path: str) -> bool:
    norm = path.replace("\\", "/")
    if not norm.endswith((".js", ".mjs")):
        return False
    parts = set(norm.split("/")[:-1])
    if parts & _JS_TEST_DIRS:
        return False
    return ".test." not in posixpath.basename(norm)


def _extract_js_function_body(source: str, func_name: str) -> str | None:
    match = re.search(rf"\bfunction\s+{re.escape(func_name)}\s*\([^)]*\)\s*\{{", source)
    if not match:
        return None
    depth = 0
    for idx in range(match.end() - 1, len(source)):
        ch = source[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[match.end():idx]
    return None


def check_frontend_field_errors(file_map: dict[str, str], report) -> None:
    """检查前端脚本是否在收到 422 error.fields 时吞掉具体字段错误明细。"""
    js_files = {path: src for path, src in file_map.items() if _is_frontend_js(path)}
    if not js_files:
        return
    combined = "\n".join(js_files.values())
    if ".fields" not in combined:
        return
    # 是否在任意前端 JS 中实际调用了 renderFieldErrors(...)（排除函数定义本身）
    render_calls = sum(
        len(re.findall(r"\brenderFieldErrors\s*\(", src))
        - len(re.findall(r"\bfunction\s+renderFieldErrors\s*\(", src))
        for src in js_files.values()
    )
    has_render_call = render_calls > 0
    describe_handles_fields = False
    describe_locations: list[str] = []
    for path, src in js_files.items():
        body = _extract_js_function_body(src, "describeError")
        if body is None:
            continue
        describe_locations.append(path)
        if "fields" in body and re.search(
            r"Object\.(?:keys|values|entries)\s*\([^)]*fields|for\s*\([^)]*\bin\b[^)]*fields",
            body,
        ):
            describe_handles_fields = True
    # 检查是否有文件在非 describeError 位置直接遍历了 .fields
    inline_handles_fields = False
    for path, src in js_files.items():
        stripped = re.sub(
            r"\bfunction\s+renderFieldErrors\s*\([^)]*\)\s*\{[\s\S]*?\n\s*\}",
            "",
            src,
        )
        if re.search(
            r"Object\.(?:keys|values|entries)\s*\([^)]*\.fields|for\s*\([^)]*\bin\b[^)]*\.fields",
            stripped,
        ):
            inline_handles_fields = True
            break

    if describe_locations and not describe_handles_fields and not has_render_call and not inline_handles_fields:
        for path in describe_locations:
            report(
                path,
                "swallowed_field_errors",
                "describeError 忽略了 error.fields，前端收到 422 校验错误时只会显示笼统提示并吞掉具体字段错误；"
                "请在 describeError 中拼接 Object.values(err.fields) 或在表单 catch 分支调用字段错误渲染函数。",
                "warning",
            )

    for path, src in js_files.items():
        for match in re.finditer(r"if\s*\([^{;\n]*\.fields\b[^{;\n]*\)\s*\{([\s\S]{0,400}?)\}", src):
            branch = match.group(1)
            uses_generic = bool(re.search(r"\bdescribeError\s*\(|\.message\b", branch))
            consumes_fields = bool(
                re.search(
                    r"\brenderFieldErrors\s*\(|Object\.(?:keys|values|entries)\s*\([^)]*fields|for\s*\([^)]*\bin\b[^)]*fields",
                    branch,
                )
            )
            if uses_generic and not consumes_fields and not describe_handles_fields:
                report(
                    path,
                    "swallowed_field_errors",
                    "表单错误分支判断了 error.fields，但分支内仅显示笼统的 error.message/describeError，"
                    "吞掉了具体字段错误；请拼接 Object.values(err.fields) 或调用 renderFieldErrors(err.fields)。",
                    "warning",
                )
                break


def _strip_js_comments(source: str) -> str:
    return re.sub(r"/\*[\s\S]*?\*/|(?<!:)//[^\n]*", "", source)


class _ButtonParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.buttons: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "button":
            return
        data = {k.lower(): (v if v is not None else "") for k, v in attrs}
        btn_id = data.get("id", "").strip()
        btn_type = data.get("type", "").strip().lower()
        if not btn_id or btn_type != "button" or "data-action" in data or "onclick" in data:
            return
        if any(ch in btn_id for ch in "{}$ \t\r\n<>"):
            return
        self.buttons.append(btn_id)


def _extract_static_buttons(file_map: dict[str, str]) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for path, src in file_map.items():
        norm = path.replace("\\", "/")
        if "<button" not in src.lower():
            continue
        html_chunks: list[str] = []
        if norm.endswith((".html", ".htm")):
            html_chunks.append(src)
        elif norm.endswith(".py"):
            base = posixpath.basename(norm)
            parts = set(norm.split("/")[:-1])
            if base.startswith("test_") or (parts & _JS_TEST_DIRS):
                continue
            try:
                tree = ast.parse(src)
            except (SyntaxError, ValueError, RecursionError):
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and "<button" in node.value.lower():
                    html_chunks.append(node.value)
        if not html_chunks:
            continue
        parser = _ButtonParser()
        try:
            for chunk in html_chunks:
                parser.feed(chunk)
            parser.close()
        except Exception:
            continue
        for btn_id in parser.buttons:
            key = (path, btn_id)
            if key not in seen:
                seen.add(key)
                found.append(key)
    return found


def _collect_frontend_js_sources(file_map: dict[str, str]) -> dict[str, str]:
    js_sources: dict[str, str] = {}
    for path, src in file_map.items():
        if _is_frontend_js(path):
            js_sources[path] = _strip_js_comments(src)
        elif path.endswith((".html", ".htm")):
            page = Page()
            try:
                page.feed(src)
                page.close()
            except Exception:
                continue
            if page.inline_scripts:
                js_sources[path] = _strip_js_comments("\n".join(page.inline_scripts))
        elif path.endswith(".py") and "<script" in src.lower():
            page = Page()
            try:
                tree = ast.parse(src)
                for node in ast.walk(tree):
                    if isinstance(node, ast.Constant) and isinstance(node.value, str) and "<script" in node.value.lower():
                        page.feed(node.value)
                page.close()
            except Exception:
                continue
            if page.inline_scripts:
                js_sources[path] = _strip_js_comments("\n".join(page.inline_scripts))
    return js_sources


def _find_unbound_button_target(
    btn_id: str,
    referencing: list[str],
    js_sources: dict[str, str],
) -> tuple[str, str] | None:
    escaped_id = re.escape(btn_id)
    direct_pat = re.compile(
        rf"""(?:byId|getElementById|querySelector|\$)\s*\(\s*['"]#?{escaped_id}['"]\s*\)\s*\.\s*(?:addEventListener\s*\(\s*['"]click['"]|onclick\s*=)"""
    )
    delegate_pat = re.compile(
        rf"""(?:\.id\s*===?\s*['"]{escaped_id}['"]|(?:closest|matches)\s*\(\s*['"]#{escaped_id}['"]\s*\))"""
    )
    assign_pat = re.compile(
        rf"""([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)\s*=\s*(?:(?:global\.)?document\.)?(?:byId|getElementById|querySelector|\$)\s*\(\s*['"]#?{escaped_id}['"]\s*\)"""
    )
    unbound_target: tuple[str, str] | None = None
    for js_path in referencing:
        src = js_sources[js_path]
        if direct_pat.search(src) or delegate_pat.search(src):
            return None
        matches = assign_pat.findall(src)
        if not matches:
            # 例如通过数组/表驱动集中引用或传参绑定，不轻易误报。
            return None
        for var_expr in matches:
            ev = re.escape(var_expr)
            click_pat = re.compile(
                rf"""{ev}\s*\.\s*(?:addEventListener\s*\(\s*['"]click['"]|onclick\s*=)"""
            )
            helper_pat = re.compile(
                rf"""\b\w*(?:click|bind|listen|wire|attach|handle|on)\w*\s*\([^)]*\b{ev}\b""",
                re.IGNORECASE,
            )
            if click_pat.search(src) or helper_pat.search(src):
                return None
            if unbound_target is None:
                unbound_target = (js_path, var_expr)
    return unbound_target


def check_unbound_page_buttons(file_map: dict[str, str], report) -> None:
    """反向检查 HTML / 页面模块中显式 type='button' 且带 id 的按钮是否在前端 JS 中绑定了 click 事件。"""
    js_sources = _collect_frontend_js_sources(file_map)
    if not js_sources:
        return

    for page_path, btn_id in _extract_static_buttons(file_map):
        ref_pat = re.compile(rf"""['"#]{re.escape(btn_id)}['"]""")
        referencing = [js_path for js_path, src in js_sources.items() if ref_pat.search(src)]
        if not referencing:
            report(
                page_path,
                "unbound_button_action",
                f"页面按钮 #{btn_id} 未在任何前端脚本中被引用或绑定点击事件，点击将毫无反应；"
                "请核对 DOM ID 并绑定 click 事件，或移除多余按钮。",
                "warning",
            )
            continue

        unbound_target = _find_unbound_button_target(btn_id, referencing, js_sources)
        if unbound_target is not None:
            js_path, var_expr = unbound_target
            report(
                js_path,
                "unbound_button_action",
                f"按钮 #{btn_id}（{var_expr}）已获取 DOM 引用但未绑定 click 事件，点击将毫无反应；"
                f"请在初始化中补充 {var_expr}.addEventListener('click', ...)。",
                "warning",
            )


def check_vislexicon_css_tokens(file_map: dict[str, str], report) -> None:
    """检查真实前端主样式表是否满足 VisLexicon 关键无障碍与令牌基线。"""
    css_files = {
        path: src
        for path, src in file_map.items()
        if path.lower().endswith(".css")
        and "test" not in path.lower()
        and "print" not in path.lower()
    }
    if not css_files or sum(len(src.strip()) for src in css_files.values()) < 200:
        return
    has_frontend = any(
        path.lower().endswith((".html", ".htm", ".js", ".mjs"))
        or (
            path.lower().endswith(".py")
            and "test" not in path.lower()
            and re.search(r"<(?:html|body|form|main|div|button)\b", src, re.IGNORECASE)
        )
        for path, src in file_map.items()
    )
    if not has_frontend:
        return
    combined = "\n".join(css_files.values())
    missing: list[str] = []
    root_blocks = re.findall(r":root\s*\{([^}]*)\}", combined, re.IGNORECASE | re.DOTALL)
    custom_props = re.findall(r"--[A-Za-z0-9_-]+\s*:", "\n".join(root_blocks))
    if len(custom_props) < 3:
        missing.append(":root 语义 CSS 自定义属性（至少 3 个 --xxx 变量）")
    if ":focus-visible" not in combined.lower():
        missing.append(":focus-visible 键盘焦点环样式")
    if "prefers-reduced-motion" not in combined.lower():
        missing.append("@media (prefers-reduced-motion: reduce) 减弱动态回退")
    if not missing:
        return
    primary = (
        "static/style.css"
        if "static/style.css" in css_files
        else max(css_files, key=lambda p: len(css_files[p]))
    )
    report(
        primary,
        "vislexicon_css_compliance",
        "主样式表未满足 VisLexicon 视觉与无障碍基线，缺少："
        + "、".join(missing)
        + "；请在样式文件中补齐。",
        "warning",
    )


def _is_test_module_path(path: str) -> bool:
    norm = path.replace("\\", "/").lower()
    return "/tests/" in f"/{norm}" or norm.startswith("tests/") or posixpath.basename(norm).startswith("test_")


def _dict_literal_keys(node: ast.Dict) -> dict[str, ast.AST]:
    mapping: dict[str, ast.AST] = {}
    for key, value in zip(node.keys, node.values):
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            mapping[key.value] = value
    return mapping


def _is_to_payload_call(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "to_payload"
    )


def check_double_wrapped_error_payload(modules: dict[str, ast.AST], report) -> None:
    """当 to_payload() 已返回 {"ok": ..., "error": ...} 外层信封时，禁止再次包裹。"""
    envelope_defs = 0
    inner_defs = 0
    for path, tree in modules.items():
        if _is_test_module_path(path):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "to_payload":
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Return) and isinstance(sub.value, ast.Dict):
                        keys = _dict_literal_keys(sub.value)
                        if "ok" in keys and "error" in keys:
                            envelope_defs += 1
                        else:
                            inner_defs += 1
    if envelope_defs == 0 or inner_defs > 0:
        return
    for path, tree in modules.items():
        if _is_test_module_path(path):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                keys = _dict_literal_keys(node)
                ok_val = keys.get("ok")
                err_val = keys.get("error")
                if (
                    isinstance(ok_val, ast.Constant)
                    and ok_val.value is False
                    and err_val is not None
                    and _is_to_payload_call(err_val)
                ):
                    report(
                        path,
                        "double_wrapped_error_payload",
                        "检测到对 to_payload() 的双重错误信封包装：to_payload() 已包含外层 "
                        "{'ok': False, 'error': ...}，请直接序列化 err.to_payload()。",
                        "error",
                    )


def check_cross_file_contracts(file_map: dict[str, str], *, known_paths: set[str] | None = None) -> list[dict]:
    index = build_interface_index(file_map)
    paths = set(index) | (known_paths or set())
    ids = {i for item in index.values() for i in item.get("element_ids", [])}
    routes = {r for item in index.values() for r in item.get("routes", []) if r.startswith("/api/")}
    modules = {p: ast.parse(file_map[p]) for p in index if p.endswith(".py") and index[p]}
    names = {p: symbols(tree) for p, tree in modules.items()}
    issues = []

    def report(path, code, issue, severity="error"):
        issues.append(dict(path=path, code=code, severity=severity, issue=issue))

    for path, item in index.items():
        folder = posixpath.dirname(path)
        check_imports(path, folder, modules, names, paths, report)
        if path in modules:
            check_test_popen_pipes(path, modules[path], report)
            check_test_popen_minimal_env(path, modules[path], report)
        for asset in item.get("script_srcs", []):
            if not _asset_exists(folder, asset, paths):
                # 静态资源缺失只是页面样式/脚本 404，不阻断后端与验收，降级为警告避免生成死循环。
                report(path, "missing_static_asset", f"缺少静态资源 {asset}", "warning")
        for key in set(item.get("dom_ids", [])) - ids:
            if not re.search(r"""\bid\s*=\s*['"]""" + re.escape(key) + r"""['"]""", file_map[path]):
                report(path, "missing_dom_id", f"页面缺少 id={key}", "warning")
        for call in item.get("api_calls", []):
            if not any(call.startswith(re.split(r"[(:{<\\[]", r)[0]) or
                       (call.endswith("/") and r.startswith(call)) for r in routes):
                report(path, "unmatched_api_route", f"后端未匹配 {call}", "warning")
    check_frontend_field_errors(file_map, report)
    check_unbound_page_buttons(file_map, report)
    check_vislexicon_css_tokens(file_map, report)
    check_double_wrapped_error_payload(modules, report)
    return issues
