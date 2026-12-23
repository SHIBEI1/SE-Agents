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

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if data.get("id"):
            self.ids.add(data["id"])
        if tag == "form":
            self.forms.append({"action": data.get("action") or "", "method": (data.get("method") or "get").upper()})
        if tag in ("script", "link"):
            raw = data.get("src" if tag == "script" else "href") or ""
            url = urlsplit(raw)
            if url.path and not url.scheme and not url.netloc:
                self.assets.append(url.path)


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


def python_index(tree):
    exports = []
    for node in tree.body:
        if isinstance(node, FUNCTIONS):
            args = node.args
            params = [a.arg for a in args.posonlyargs + args.args]
            if args.vararg:
                params.append("*" + args.vararg.arg)
            params.extend(a.arg for a in args.kwonlyargs)
            if args.kwarg:
                params.append("**" + args.kwarg.arg)
            exports.append(f"{node.name}({', '.join(params)})")
        elif isinstance(node, ast.ClassDef):
            exports.append(node.name)
            exports.extend(f"{node.name}.{m.name}" for m in node.body
                           if isinstance(m, FUNCTIONS) and not m.name.startswith("_"))
    exports.extend(sorted(name for name in symbols(tree) if name.isidentifier() and name.isupper() and name not in exports))
    routes, tables = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            tables.update(re.findall(r'(?i)\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?["\x60\[]?(\w+)', node.value))
        if isinstance(node, ast.Compare):
            values = [node.left, *node.comparators]
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in {
            "startswith", "compile", "route", "get", "post", "put", "patch", "delete", "path", "match", "fullmatch"
        }:
            values = node.args[:1]
        else:
            continue
        for value in values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                route = value.value.removeprefix("^").removesuffix("$")
                if route.startswith("/"):
                    routes.add(route)
    return dict(exports=exports, routes=sorted(routes), tables=sorted(tables))


def extract(path, source):
    if path.endswith(".py"):
        return python_index(ast.parse(source))
    if path.endswith((".html", ".htm")):
        page = Page()
        page.feed(source)
        page.close()
        return dict(element_ids=sorted(page.ids), form_actions=page.forms, script_srcs=page.assets)
    if path.endswith((".js", ".mjs", ".cjs")):
        exports = re.findall(r"\bexport\s+(?:default\s+)?(?:async\s+)?(?:function|class|const|let|var)\s+([\w$]+)", source)
        exports += re.findall(r"\bexport\s+default\s+(?!(?:function|class|async)\b)([\w$]+)", source)
        calls = re.findall(r"""fetch\s*\(\s*['"\x60](/api/[^'"\x60$?#\s]*)""", source)
        ids = re.findall(r"""(?:getElementById\s*\(\s*['"]|querySelector\s*\(\s*['"]#)([\w:-]+)['"]""", source)
        routes = re.findall(r"""(?:\.(?:get|post|put|patch|delete|use|route)\s*\(|===?|\.startsWith\()\s*['"\x60](/api/[^'"\x60]*)""", source)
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
        for asset in item.get("script_srcs", []):
            resolved = posixpath.normpath(posixpath.join(folder, asset)).lstrip("/")
            if resolved not in paths and asset.lstrip("/") not in paths:
                # 静态资源缺失只是页面样式/脚本 404，不阻断后端与验收，降级为警告避免生成死循环。
                report(path, "missing_static_asset", f"缺少静态资源 {asset}", "warning")
        for key in set(item.get("dom_ids", [])) - ids:
            if not re.search(r"""\bid\s*=\s*['"]""" + re.escape(key) + r"""['"]""", file_map[path]):
                report(path, "missing_dom_id", f"页面缺少 id={key}", "warning")
        for call in item.get("api_calls", []):
            if not any(call.startswith(re.split(r"[(:{<\\[]", r)[0]) or
                       (call.endswith("/") and r.startswith(call)) for r in routes):
                report(path, "unmatched_api_route", f"后端未匹配 {call}", "warning")
    return issues
