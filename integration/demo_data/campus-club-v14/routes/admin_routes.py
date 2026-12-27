"""管理员只读路由：/api/admin/activities 与 /api/admin/activities/{id}。

职责边界：
- 仅提供 GET 只读查询，沿用 services/admin_service.py 的校验链与返回结构。
- 管理员调用任何写方法（POST/PUT/PATCH/DELETE）在本模块命中 admin 路径时统一返回 403，
  与 IF09 一致：管理员角色不得创建、编辑、发布、报名或修改名单数据；数据不变。
- 非管理员访问 admin 路径由服务层校验链返回 403，未登录返回 401。

分发约定（与 routes/__init__.py 一致）：
- handle(method, full_path, headers, raw_body) 在路径不属于本模块时返回 None，
  由 routes/__init__.py 继续分发；最终未命中由汇总模块返回 404/405。
- 返回 Response 三元组：(status:int, headers:list[tuple[str,str]], body:bytes)。
  headers 统一为二元组列表，Content-Length 由入口统一补写，这里仅声明 Content-Type。
- 动态段 {id} 严格校验为纯数字，避免与 /api/admin/activities 静态路径冲突。
"""

from __future__ import annotations

import re
from typing import Any, Optional

from services.admin_service import get_activity_detail, list_activity_summaries
from validation import (
    ApiError,
    ERROR_FORBIDDEN,
    error_response,
    json_response,
    ok_payload,
)

# 统一响应类型别名：与入口解包的三元组一致。
Response = tuple[int, list[tuple[str, str]], bytes]

_JSON_HEADERS: list[tuple[str, str]] = [("Content-Type", "application/json; charset=utf-8")]

# 精确匹配 /api/admin/activities（允许尾部斜杠）。
_COLLECTION_RE = re.compile(r"^/api/admin/activities/?$")

# 匹配 /api/admin/activities/{id}（id 仅数字）。
_DETAIL_RE = re.compile(r"^/api/admin/activities/(\d+)/?$")

# 管理员写请求统一 403 的提示文案。
_WRITE_FORBIDDEN_MESSAGE = "管理员仅支持只读查看，不能执行写入操作"


def _strip_query(path: str) -> str:
    """剥离 URL 查询串，仅用于路径匹配。"""
    return path.split("?", 1)[0]


def _write_forbidden() -> Response:
    """构造管理员写路径统一的 403 响应（数据不变）。"""
    err = ApiError(403, _WRITE_FORBIDDEN_MESSAGE, code=ERROR_FORBIDDEN)
    status, headers, body = error_response(err)
    return status, headers, body


def _json(payload: dict[str, Any], status: int = 200) -> Response:
    """构造 JSON 成功响应三元组，确保 Content-Type 与统一序列化。"""
    resp_status, resp_headers, resp_body = json_response(status, payload)
    if not any(name.lower() == "content-type" for name, _ in resp_headers):
        resp_headers = list(resp_headers) + list(_JSON_HEADERS)
    return resp_status, resp_headers, resp_body


def handle(
    method: str,
    full_path: str,
    headers: object,
    raw_body: bytes,
) -> Optional[Response]:
    """分发 /api/admin/activities 相关请求。

    - 路径不属于本模块返回 None（交由后续子路由或汇总模块处理）。
    - GET 仅接受只读查询；其余方法命中 admin 路径一律 403。
    - 管理员身份校验由服务层完成，未登录 401、非管理员 403。
    """
    pure_path = _strip_query(full_path)
    normalized_method = (method or "").upper()

    collection_match = _COLLECTION_RE.match(pure_path)
    detail_match = _DETAIL_RE.match(pure_path)

    if collection_match is None and detail_match is None:
        return None

    # 管理员写路径统一 403：任何非 GET 方法在 admin 路径命中即拒绝，不读写数据。
    if normalized_method != "GET":
        return _write_forbidden()

    if collection_match is not None:
        return _handle_list(headers)

    assert detail_match is not None  # 类型收窄，便于取 id
    activity_id_raw = detail_match.group(1)
    return _handle_detail(headers, activity_id_raw)


def _handle_list(headers: object) -> Response:
    """GET /api/admin/activities：只读汇总列表。"""
    try:
        summaries = list_activity_summaries(headers)
    except ApiError as err:
        return error_response(err)
    return _json(ok_payload(summaries))


def _handle_detail(headers: object, activity_id_raw: str) -> Response:
    """GET /api/admin/activities/{id}：只读活动详情与报名学生摘要。"""
    if not activity_id_raw.isdigit():
        # 路径参数格式非法：按 404 处理（活动不存在），避免误落到其他路由。
        err = ApiError(404, "活动不存在")
        return error_response(err)

    activity_id = int(activity_id_raw)
    try:
        detail = get_activity_detail(headers, activity_id)
    except ApiError as err:
        return error_response(err)
    return _json(ok_payload(detail))


def register_routes() -> list[str]:
    """返回本模块负责的路径模式，供 routes/__init__.py 汇总与路由自检。"""
    return ["/api/admin/activities", "/api/admin/activities/{id}"]
