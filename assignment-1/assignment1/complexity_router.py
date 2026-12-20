"""Conservative deterministic routing before the first model request."""
import re

from integration.planning import DesignSpecification, validate_spec


def classify_complexity(board):
    ref = board.design_reference
    text = board.idea + (" " + ref.text if ref else "")
    for frame in (board.frame, board.frame_hints):
        if frame:
            text += " " + " ".join(frame.model_dump(exclude_none=True).values())
    positive = re.sub(r"(?:无需|不接入|不需要|无)(?:任何)?(?:外部服务|外部接口|持久化|登录)", "", text)
    if re.search(r"并发|权限|授权|多角色|多用户|冲突|外部|第三方|支付|敏感|高风险|歧义|未确定|待定|不明确|API|OAuth|concurren|multi.user", positive, re.I):
        return "deliberate", "存在权限、外部依赖、风险或范围不确定性"
    if ref:
        try:
            validate_spec(DesignSpecification.model_validate_json(ref.text))
        except ValueError:
            return "deliberate", "附件未通过完整设计规格校验，需要核对范围"
        return "direct", "附件通过结构化设计规格校验"
    clauses = re.findall(r"必须|不得|禁止|只能|不允许|限制|不能|不可|不超过|至少", text)
    if len(clauses) > 2:
        return "deliberate", "需要核对多项约束"
    if re.search(r"持久化|本地存储|本地保存|保存到本地|数据库|多模块|状态机|SQLite|localStorage|离线保存", text, re.I):
        return "modular", "需要管理本地数据或多个模块的状态"
    if len(text) <= 180 and re.search(
        r"四则|计算器|待办|todo|计时器|单用户.{2,}|单位换算|字数统计|倒计时|个人记事", text, re.I
    ):
        return "direct", "目标明确、约束少的单用户工具"
    return "deliberate", "无法确定为低风险小型需求，保留完整研讨"


def route(board, requested):
    if requested != "auto":
        return requested, f"用户指定 {requested} 档位"
    return classify_complexity(board)
