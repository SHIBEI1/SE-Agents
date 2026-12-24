"""Case-specific responses for repeatable local benchmark runs."""


def spec_reply(task: str, payload: dict) -> dict:
    if task == "engineering_design":
        return payload["已确认需求"]
    idea = payload.get("想法", payload.get("idea", ""))
    if "会议室" in idea:
        title = "会议室预约"
        rules = [
            ("查询可用时段", "已有预约的时段显示占用，可用列表仅显示剩余时段。"),
            ("预约并拒绝重复占用", "同一会议室同一时段并发提交两次，恰好一条预约成功，另一条返回冲突。"),
            ("取消预约并保留操作记录", "取消后时段重新开放，历史记录保留原预约与取消时间。"),
        ]
        limits = ["重复预约必须被拒绝，不依赖外部日历"]
    elif "盘点" in idea:
        title = "离线物资盘点"
        rules = [
            ("断网录入并本地保存盘点记录", "断网后新增一条盘点，重启仍能查询该记录。"),
            ("导入和导出批次", "导出本批数据，再在另一台设备导入，记录数量与字段相同。"),
            ("检测同一记录的导入冲突", "导入相同 ID 的不同数量时提示冲突，保留两个值待核对。"),
        ]
        limits = ["断网可用", "不依赖云服务", "设备内存 2 GB"]
    else:
        title = "校园自习空间查询"
        rules = [
            ("浏览和筛选开放自习空间", "按楼栋和开放状态筛选，只返回条件匹配的空间。"),
            ("显示信息来源和更新时间", "每条空间记录展示来源和更新时间，超期记录标为待核查。"),
            ("提交信息纠错", "提交带空间编号的纠错后生成可核对的待办条目。"),
        ]
        limits = ["只用公开或取得授权的数据", "首版不支持预约"]
    return {
        "title": title, "overview": "按照固定案例运行核心用户流程。",
        "requirements": [
            {"id": f"R{i:02}", "description": text, "priority": "Must", "acceptance": acceptance}
            for i, (text, acceptance) in enumerate(rules, 1)
        ],
        "modules": [
            {"id": f"M{i:02}", "name": text, "responsibility": text, "requirement_ids": [f"R{i:02}"]}
            for i, (text, _) in enumerate(rules, 1)
        ],
        "interfaces": [
            {"id": "I01", "name": "登记核对结果", "source_module": "M01",
             "target_module": "M03", "contract": "提交记录编号和核对内容，返回登记状态。"},
        ],
        "constraints": limits,
        "assumptions": ["模拟案例需在实际目标设备上验收。"],
    }


def primary_option(idea: str, lightweight: bool, default: dict) -> dict:
    """Match the PM recommendation to the scenario before narrowing the scope."""
    if "校园自习空间查询系统" in idea and "SQLite" in idea:
        return dict(default, features=["浏览与筛选", "查看来源和更新时间", "提交纠错并重启查询", "收藏"])
    if "四则运算练习" in idea:
        return dict(title="四则运算练习", approach="网页依次出题并核对答案", value="即时反馈",
                    features=["四则出题", "检查答案并计分", "历史记录"], limitations="仅本次练习",
                    assumptions=[])
    if "四则" in idea:
        return dict(title="四则计算器", approach="本机计算两个数的运算结果", value="即时得到结果",
                    features=["四则运算", "除零提示", "清空输入"], limitations="仅支持两个操作数",
                    assumptions=[])
    if lightweight and "会议室" in idea:
        return dict(title="会议室预约", approach="按会议室和时段登记预约，原子核对冲突",
                    value="避免时段重复占用", limitations="仅支持单一办公地点", assumptions=[],
                    features=["查询可用时段并拒绝并发冲突", "取消预约并保留操作记录", "预约提醒"])
    return default
