"""Deterministic examples for exercising the workflow without network calls."""

import re

from integration.benchmark_fixtures import primary_option, spec_reply
from integration.schemas import WEIGHTS

OPTIONS = {
    "directory": {
        "title": "轻量信息目录",
        "approach": "以人工维护的信息目录作为可独立验证的课程原型。",
        "value": "先验证目标用户是否能更快找到需要的信息。",
        "features": ["浏览与筛选", "查看来源和更新时间", "提交纠错反馈"],
        "limitations": "仅模拟已授权或公开数据，不承诺实时同步。",
        "assumptions": [
            {
                "statement": "目标用户有重复查找信息的场景。",
                "critical": False,
                "verification_plan": "请三位目标用户完成同一信息查找任务，记录耗时与反馈。",
            }
        ],
    },
    "integration": {
        "title": "接入外部平台",
        "approach": "使用现有平台的数据接口，将查询和操作集中到一个入口。",
        "value": "可减少重复录入，但效果依赖数据接口。",
        "features": ["同步公开状态", "统一查询与操作入口"],
        "limitations": "需要取得真实接口文档与使用授权。",
        "assumptions": [
            {
                "statement": "外部平台提供可用且已授权的接口。",
                "critical": True,
                "verification_plan": "取得平台方提供的接口文档和授权说明。",
            }
        ],
    },
    "manual": {
        "title": "人工服务验证",
        "approach": "以表单和人工记录模拟服务，先检验需求再决定是否开发。",
        "value": "低成本发现高频问题和业务流程。",
        "features": ["收集请求", "人工响应", "记录需求与响应时间"],
        "limitations": "适合小样本，人工维护成本随规模增长。",
        "assumptions": [],
    },
}


def problem_observation(category, text, *, ref="USER-IDEA", origin="inference"):
    return {"category": category, "text": text, "source_ids": [ref], "origin": origin,
            "quote": text if origin == "user" else None}


def mock_problem_dimensions(idea: str) -> list[dict]:
    data = ("预约状态来源", "预约冲突处理") if "预约" in idea else ("状态信息来源", "信息交付方式")
    return [
        {
            "label": label, "reason": "不同的机制决定覆盖范围与维护负担。",
            "choices": [{"label": name, "mechanism": mechanism} for name, mechanism in choices],
        }
        for label, choices in zip(data, [
            [("自维护目录", "由管理员从授权来源更新记录。"),
             ("接口集成", "从已授权外部服务获取状态。"),
             ("人工登记", "由值班人员在请求发生后登记。")],
            [("自主使用", "使用者浏览结构化记录并筛选。"),
             ("统一入口", "软件编排多个操作步骤。"),
             ("协助处理", "登记请求并由人工处理例外。")],
        ], strict=True)
    ]


def mock_problem(task: str, role: str, payload: dict) -> dict:
    sources = payload["sources"]
    idea = sources["USER-IDEA"]
    ambiguous = len(idea) <= 3 and len(sources) == 1
    goal_ref = "USER-GOAL" if "USER-GOAL" in sources else next(
        (ref for ref in reversed(sources) if ref.startswith("DEC-")), "USER-IDEA",
    )
    if task == "problem_explore":
        category, note = {
            "pm": ("success_criteria", "记录示例任务是否完成及用时。"),
            "user": ("scenarios", "使用者在开始任务前确认当前可用信息。"),
            "tech": ("pain_points", "跨来源同步可能增加资料维护负担。"),
            "devil": ("assumptions", "验证当前流程中是否经常出现知识缺口。"),
        }[role]
        return {
            "observations": [problem_observation(
                category, note, origin="hypothesis" if role == "devil" else "inference",
            )],
            "ambiguity": "目标和对象缺少足以区分首版范围的描述。" if ambiguous else None,
        }
    observations = [
        problem_observation("statement", idea[:2400], origin="user"),
        *[view["observations"][0] for view in payload["role_views"].values()],
    ]
    if "大学生" in idea:
        observation = problem_observation("stakeholders", "大学生", origin="user")
        observations.append(observation)
    if not ambiguous:
        observations.append(problem_observation(
            "goals", sources[goal_ref][:2400], ref=goal_ref, origin="user",
        ))
    return {"observations": observations, "dimensions": mock_problem_dimensions(idea)}


def mock_semantic(payload: dict) -> dict:
    def key(text):
        return re.sub(r"[\W_]+", "", text.casefold())

    rows = []
    for left, right in payload["pairs"]:
        first, second = payload["options"][left], payload["options"][right]
        a, b = ([key(text) for text in item["features"]] for item in (first, second))
        choices_a = first.get("exploration_choices", {})
        choices_b = second.get("exploration_choices", {})
        duplicate = (
            len(set(a)) == len(a) and sorted(a) == sorted(b)
            and key(first["approach"]) == key(second["approach"])
            and all(choices_a[ref] == choices_b[ref] for ref in choices_a.keys() & choices_b.keys())
        )
        rows.append({
            "left_id": left, "right_id": right,
            "relationship": "DUPLICATE" if duplicate else "DISTINCT",
            "rationale": "归一化后的设计机制和功能等价。" if duplicate else "测试候选的设计机制或功能不同。",
            "feature_matches": [(i, b.index(v) + 1) for i, v in enumerate(a, 1)] if duplicate else [],
        })
    return {"relations": rows}


def example_acceptance(name):
    examples = {
        "提交纠错并重启查询": "Given 自习空间 A When 提交纠错 B 后重启 Then 可读到空间 A 的纠错 B",
        "四则出题": "Given 打开练习页 When 连续完成八题 Then 加减乘除按序各两题且除数非零",
        "检查答案并计分": "Given 新练习 When 答对一题再答错一题 Then 显示正确答案且计分为1/2",
        "查询可用时段并拒绝并发冲突": "Given 会议室九点可用 When 两人并发预约九点 Then 恰好一条预约成功，另一条返回冲突",
        "取消预约并保留操作记录": "Given 九点已预约 When 取消预约 Then 九点重新开放且保留预约与取消记录",
        "四则运算": "Given 输入 2 和 3 When 选择加法 Then 显示结果 5",
        "除零提示": "Given 输入 2 和 0 When 选择除法 Then 显示除数不能为零",
        "清空输入": "Given 已输入 2 When 点击清空 Then 输入框为空",
        "浏览与筛选": "Given 目录中有开放和关闭的空间 When 筛选开放 Then 列表只含开放空间",
        "查看来源和更新时间": "Given 记录来源为校方、更新时间为九点 When 查看记录 Then 显示校方和九点",
        "提交纠错反馈": "Given 已选空间 A When 提交纠错文字 B Then 反馈记录包含空间 A 和原文 B",
        "同步公开状态": "Given 公开来源中 A 为开放 When 同步 Then A 的本地状态为开放",
        "统一查询与操作入口": "Given 入口已打开 When 查询 A Then 可在该入口看到 A 的可用操作",
        "收集请求": "Given 请求正文为 A When 提交 Then 收件记录包含原文 A",
        "人工响应": "Given 已收到请求 A When 人工回复 B Then A 的回复内容为 B",
        "记录需求与响应时间": "Given 请求 A 在九点收到回复 When 查看 A Then 响应时间显示九点",
        "订阅条件": "Given 用户选择条目 A When 保存订阅 Then 订阅条件显示 A",
        "状态变更提醒": "Given 已订阅 A When A 由关闭变为开放 Then 提醒包含 A 和开放状态",
        "每日摘要": "Given 当日 A 变为开放 When 查看当日摘要 Then 摘要包含 A 的开放状态",
        "提交观察": "Given 观察内容为 A When 提交 Then 观察记录包含 A",
        "核对时间": "Given 观察记录时间为九点 When 核对记录 Then 显示九点",
        "纠错反馈": "Given 记录 A When 提交纠错 B Then 反馈中关联 A 和 B",
        "保存清单": "Given 清单含 A When 保存并重新打开 Then 清单仍包含 A",
        "离线筛选": "Given 已缓存开放和关闭记录 When 断网筛选开放 Then 只显示缓存中的开放记录",
        "导出记录": "Given 记录 A When 导出 Then 导出内容包含 A 的原始字段",
        "时段对比": "Given 两个时段分别有一条和两条记录 When 比较 Then 分别显示一条和两条",
        "标注样本量": "Given 数据含两条样本 When 查看统计 Then 标注样本量为二",
        "自定义图表": "Given 有两个时段 When 选择第一个时段 Then 图表只展示第一个时段的数据",
        "收藏": "Given 记录 A 未收藏 When 收藏 A Then 收藏列表包含 A",
    }
    return examples.get(name, f"验证缺口：{name} 的输入和预期状态尚待确认")


def scope_reply(task, payload):
    scope = payload["funnel"]
    if task == "scope_refine":
        item = payload["selected"]
        available = [x for x in item["features"] if x not in payload["excluded"]]
        count = 3 if "提交纠错并重启查询" in available else 2
        core, optional = available[:count], available[count:]
        return {
            "required": core, "flow": " → ".join(core),
            "data_sources": item["data_dependency"], "risks": item["limitations"],
            "tradeoffs": [{
                "decision_id": f"D{i}", "feature": name, "title": f"首版是否提供{name}？",
                "description": f"在{core[0]}之外增加{name}。",
                "options": [{"id": "A", "label": f"推迟{name}", "disposition": "deferred"},
                            {"id": "B", "label": f"首版提供{name}", "disposition": "required"}],
                "recommended_option": "A", "recommendation_reason": f"优先验证{core[0]}，减少额外操作。",
                "user_impact": f"首版用户暂不能使用{name}", "cost_impact": f"节省{name}的开发和测试",
                "risk_impact": item["limitations"],
            } for i, name in enumerate(optional, 1)],
        }
    if not scope.get("scope_frozen"):
        return None
    items = scope["requirements"]
    aliases = scope.get("aliases", {})

    def condition(ref, name):
        return example_acceptance(next(iter(aliases.get(ref, [])), name))
    prose = ("用户按首版需求发起操作，系统核对输入并返回带来源的结果。失败时给出错误原因，"
             "用户可以更正后重试。验收时核对返回内容和原始记录一致，异常输入不能修改原记录。") * 3
    if task == "requirements_spec":
        return {"title": payload["候选方案及版本"]["title"], "overview": payload["想法"],
                "requirements": [{"id": ref, "description": name, "priority": "Must",
                                  "acceptance": condition(ref, name),
                                  "verification_gaps": ["缺少开放状态字段时的筛选行为待确认"]
                                  if "浏览与筛选" in [name, *aliases.get(ref, [])] else []}
                                 for ref, name in items.items()],
                "modules": [{"id": "M1", "name": "首版服务", "responsibility": "处理已确认功能",
                             "requirement_ids": list(items)}]}
    if task == "engineering_design":
        design = payload["已确认需求"]
        browsers = [ref for ref, name in items.items()
                    if "浏览与筛选" in [name, *aliases.get(ref, [])]]
        if browsers:
            design["entities"] = [{"id": "E1", "name": "空间", "module_id": "M1",
                                   "fields": ["空间编号", "开放状态"]}]
            design["interfaces"] = [{"id": "IF1", "name": "筛选空间", "source_module": "M1",
                                     "contract": "输入开放状态，返回匹配的空间编号与状态"}]
            design["flows"] = [{"id": "FLOW1", "requirement_id": ref, "module_ids": ["M1"],
                                "entity_ids": ["E1"], "interface_ids": ["IF1"],
                                "steps": ["选择开放状态", "查询空间", "显示匹配记录"]}
                               for ref in browsers]
        return design
    if task == "plan_review" and "质量指标" in payload:
        from orchestrator.quality_checks import DIMENSIONS
        return {"findings": [], "score": 95,
                "dimensions": {key: {"score": 95, "issues": []} for key in sorted(DIMENSIONS)}}
    if task in {"report_review", "plan_review"}:
        return {"findings": []}
    if task == "report_scope":
        return {"sections": dict.fromkeys(payload["目录"], prose),
                "assumptions": [{"topic": "数据", "recommendation": "使用样例",
                                 "rationale": "验证", "verify": "核对记录", "alternative": "导入"}],
                "requirements": [{"id": ref, "priority": "必须", "actor": "用户",
                                  "behavior": name, "acceptance": condition(ref, name)}
                                 for ref, name in items.items()]}
    if task == "report_architecture":
        return {"content": prose}
    if task == "report_delivery" and "架构目录" in payload:
        return {"architecture": dict.fromkeys(payload["架构目录"], prose),
                "plan": {"sections": dict.fromkeys(payload["目录"], prose)},
                "delivery": scope_reply("report_tests", payload)}
    if task == "report_delivery":
        return {"sections": dict.fromkeys(payload["目录"], prose)}
    if task == "report_tests":
        return {"tests": [{"requirements": [ref], "scenario": m[1], "action": m[2], "expected": m[3]}
                          for ref, name in items.items()
                          if (m := re.fullmatch(r"Given (.+) When (.+) Then (.+)", condition(ref, name)))]}
    if task == "task_decompose":
        return _mock_plan(payload, items)
    return None


def _mock_plan(payload, items):
    cases = []
    for ref, check in payload["验收映射"].items():
        match = re.fullmatch(r"Given (.+) When (.+) Then (.+)", check["condition"])
        if match:
            cases.append(dict(id="TC-" + ref, acceptance_id=check["id"],
                              given=match[1], when=match[2], then=match[3]))
    practice = "四则出题" in items.values()
    campus = "提交纠错并重启查询" in items.values()
    paths = {"code": ["math.js", "index.html"], "test": ["tests/math.test.js"]}
    if campus:
        paths = {"code": ["app.py"], "test": ["tests/test_app.py"]}
    return {"tasks": [
        {"id": kind, "title": title, "kind": kind, "owner": "开发组", "requirement_ids": list(items),
         "module_ids": [m["id"] for m in payload["设计规格"]["modules"]],
         "depends_on": [] if kind == "code" else ["code"], "deliverables": paths[kind] if practice or campus else [kind + ".py"],
         "test_cases": cases if kind == "test" else [],
         "done_criteria": [v["condition"] for v in payload["验收映射"].values()][:16], "estimate_hours": 2, "priority": "Must"}
        for kind, title in (("code", "实现首版"), ("test", "验收首版"))
    ], "rationale": "按已确认的需求编号实现并验收。"}


def mock_reply(task: str, role: str, payload: dict) -> dict:
    if task == "scope_repair":
        if "chapter" in payload:
            return {"content": "。".join(
                f"{key} 的{name}沿用已确认的验收条件，输入无效时拒绝请求并返回错误原因。"
                "测试对照输入记录和返回字段，验证请求失败后原记录不变，重试不会重复写入。"
                for key, name in payload["features"].items()
            )}
        return {"modules": [
            {"id": "MOD-" + ref, "name": name, "responsibility": "校验输入并执行" + name,
             "requirement_ids": [ref]} for ref, name in payload.get("modules_needed", {}).items()
        ], "requirements": [
            {"id": ref, "description": name, "priority": "Must", "acceptance": example_acceptance(name)}
            for ref, name in payload.get("targets", {}).items()
        ]}
    if payload.get("funnel") and (answer := scope_reply(task, payload)) is not None:
        return answer
    if task == "task_decompose" and not payload.get("funnel"):
        return _mock_plan(payload, payload["验收映射"])
    if task == "plan_review" and not payload.get("funnel"):
        return {"findings": []}
    # 正常完整流程（无对照实验标志）走到任务一末端也会调用 requirements_spec。
    # 之前只有 benchmark 设置「对照实验」时才有兜底，导致无 key 演示在「确定方案 → 生成设计规格」
    # 这一步直接抛 Unknown mock task 而失败。这里对 requirements_spec 无条件复用同一套固定规格，
    # engineering_design（任务二）仍保持仅在对照实验下提供，避免改变任务二的既有语义。
    if (
        task in {"benchmark_direct_spec", "requirements_spec"}
        or (payload.get("对照实验") and task == "engineering_design")
    ):
        return spec_reply(task, payload)
    if task == "plan_repair":
        return {"summary": "模拟模式没有生成可验证的修复。"}
    if task == "feedback_impact":
        feedback = payload["feedback"]
        if any(word in feedback for word in ("措辞", "文案", "错别字", "润色")):
            return {"scope": "wording", "reason": "该反馈要求调整方案文档表达。"}
        if feedback.startswith("目标改为"):
            return {"scope": "goal", "replacement": feedback.removeprefix("目标改为").strip(),
                    "reason": "新的核心目标有明确原文。"}
        if feedback.startswith(("范围改为", "限制改为")):
            return {"scope": "scope", "replacement": feedback[4:].strip(),
                    "reason": "新的首版范围或限制有明确原文。"}
        return {"scope": "technical", "option_id": payload["selected_option"],
                "reason": "该反馈只调整当前方向的实现。"}
    if task == "revise_feedback_option":
        option = {
            key: value for key, value in payload["option"].items() if key in {
                "title", "approach", "value", "features", "limitations", "assumptions",
                "exploration_choices", "addressed_problem_ids", "benefits", "estimated_cost",
                "implementation_path", "validation_plan",
            }
        }
        option["assumptions"] = [
            {key: item[key] for key in ("statement", "critical", "verification_plan")}
            for item in option["assumptions"]
        ][:3]
        option["approach"] = f"{option['approach']}按批次受理变更，提交前生成差异清单和复核入口。"
        option["implementation_path"] = ["准备变更批次", "生成差异清单", "复核后发布变更"]
        return {"option": option, "reason": "将人工维护集中到具备差异确认的批次。"}
    if task == "revise_feedback_wording":
        key, text = next(iter(payload["sections"].items()))
        return {"sections": {key: f"{text}\n\n首版范围以已确认的核心问题为准。"}}
    if task in {"problem_explore", "problem_definition"}:
        return mock_problem(task, role, payload)
    if task == "semantic_cluster":
        return mock_semantic(payload)
    if task == "supplement_divergence":
        return {"fusions": []}
    if task == "score_feedback":
        return {"options": [
            {"assessment": item, "reason": "现有材料不足以改变该角色的判断。"}
            for item in payload["own_assessments"]
        ]}
    if task == "revise_option_design":
        return {"option": None, "rationale": "当前测试响应保留待处理的异议。"}
    if task == "synthesize":
        return {"fusions": []}
    if task == "feasibility_gate":
        return {"options": [
            {
                "option_id": option["id"], "option_version": option["version"],
                "checks": [
                    {
                        "constraint_id": key,
                        "result": "UNKNOWN" if text == "范围与限制待确定" else "PASS",
                        "basis": "unverified" if text == "范围与限制待确定" else "design",
                        "rationale": "固定测试场景中的设计分析，未执行实际验证。",
                    }
                    for key, text in payload["constraints"].items()
                ],
            } for option in payload["options"]
        ]}
    if task == "respond":
        return {"responses": [
            {
                "issue_id": issue["id"], "action": "accept", "content": "优先验证核心场景。",
                "rationale": "先比较核心功能覆盖及原型的维护成本。",
            } for issue in payload["issues"]
        ]}
    if task == "review_revision":
        known = {e["id"] for e in payload["evidence"] if e["judgment"] == "supported"}
        return {"findings": [
            {
                "issue_id": issue["id"],
                "verdict": "resolved" if issue["kind"] in {"tradeoff", "value"}
                or issue["evidence_id"] in known else "retained",
                "rationale": "按当前方案版本与提案者回应复核适用范围。",
                "evidence_ids": [issue["evidence_id"]] if issue["evidence_id"] in known else [],
            } for issue in payload["issues"]
        ]}
    if task == "requirement_trace":
        decisions = [item["id"] for item in payload["design_decisions"]]
        return {"links": [
            {
                "requirement_id": item["id"], "source_ids": decisions if i == 0 else ["USER-IDEA"],
                "rationale": "固定测试输入中的需求来源映射。",
            } for i, item in enumerate(payload["requirements"])
        ]}
    if task == "diverge":
        key = {"pm": "directory", "user": "directory", "tech": "integration", "devil": "manual"}[
            role
        ]
        note = {
            "pm": "先用最小功能验证价值，避免提前承担集成成本。",
            "user": "先确认信息查找的痛点与频率，需要实际用户任务验证。",
            "tech": "接口集成收益较大，需把依赖和验证条件写清。",
            "devil": "服务需求可能不值得开发，建议先用人工方式检验。",
        }[role]
        option = OPTIONS[key]
        if role == "pm":
            option = primary_option(payload.get("idea", ""), payload.get("lightweight", False), option)
        if "dimensions" in payload:
            index = ("directory", "integration", "manual").index(key)
            option = {
                **option,
                "exploration_choices": {
                    dim["id"]: dim["choices"][index % len(dim["choices"])]["id"]
                    for dim in payload["dimensions"]
                },
                "addressed_problem_ids": list(payload["problem_items"]),
                "benefits": [option["value"]], "estimated_cost": "课程原型以一人周估算，尚待验证",
                "implementation_path": [option["approach"]],
                "validation_plan": "用三条代表性记录跑一次首版工作流，核对响应状态。",
            }
        if payload.get("lightweight"):
            # Fixtures exercise distribution and semantic deduplication without a provider.
            title, approach, features, risk = {
                "pm": ("订阅通知", "关注指定条目的状态变化", ["订阅条件", "状态变更提醒", "每日摘要"], "需要持续更新"),
                "user": ("互助核验", "使用者提交现场信息互相核对", ["提交观察", "核对时间", "纠错反馈"], "小样本覆盖有限"),
                "tech": ("离线速查", "预先下载公开资料", ["保存清单", "离线筛选", "导出记录"], "离线信息可能过期"),
                "devil": ("历史趋势", "按历史记录比较时段", ["时段对比", "标注样本量", "自定义图表"], "历史不能代表当前状态"),
            }[role]
            option = {**option, "audience": "需要快速查找信息的使用者",
                      "scenario": "出发前确认状态", "data_dependency": option["limitations"]}
            alt = {**option, "title": title, "approach": approach, "features": features,
                   "assumptions": [], "limitations": risk, "value": approach, "benefits": [approach],
                   "data_dependency": risk, "estimated_cost": "两人周", "implementation_path": [approach]}
            return {"options": [option, alt][:payload["candidate_limit"]], "note": note}
        return {"options": [option], "note": note}

    if task == "critique":
        seen = set()
        reviews = []
        for claim in payload["claims"]:
            if claim["author"] != role and claim["author"] not in seen:
                reviews.append(
                    {
                        "claim_id": claim["id"],
                        "stance": "conditional",
                        "reason": "方向具有验证价值，应先核查其依赖与维护成本。",
                    }
                )
                seen.add(claim["author"])
        objections = []
        if role == "user":
            option = payload["options"][0]
            objections.append(
                {
                    "option_id": option["id"],
                    "kind": "value",
                    "severity": "minor",
                    "reason": "便利性与数据维护成本之间需要明确优先级。",
                    "action": "由用户明确本轮是优先快速验证，还是优先功能覆盖。",
                }
            )
        return {
            "reviews": reviews,
            "objections": objections,
            "checked_assumptions": payload["critical_ids"] if role == "devil" else [],
        }

    if task == "critique_assumption":
        return {
            "reason": f"尚缺少验证「{payload['assumption']['statement']}」的实测或用户反馈。",
            "action": payload["assumption"]["verification_plan"],
        }

    if task == "internal_resolution":
        return {"decisions": [
            {"issue_id": issue["id"], "choice": "优先验证核心场景",
             "rationale": "根据当前原型目标控制实施范围。"}
            for issue in payload["issues"]
        ]}

    if task == "score":
        assessments = []
        for option in payload["options"]:
            blocked = [
                item["id"]
                for item in option["assumptions"]
                if item["critical"] and item["status"] != "supported"
            ]
            grade = 4 if option["title"] == OPTIONS["directory"]["title"] else 3
            scores = dict.fromkeys(WEIGHTS, grade)
            if blocked:
                scores["feasibility"] = None
            assessments.append(
                {
                    "option_id": option["id"],
                    "scores": scores,
                    "reasons": {
                        name: "依据原型范围与当前依赖判断，实际效果待验证。" for name in WEIGHTS
                    },
                    "stance": "conditional" if blocked else "support",
                    "condition_ids": blocked,
                    "rationale": "按现有材料评价，可行性取决于已列出的前提。",
                }
            )
        return {"assessments": assessments}

    if task == "hard_block_review":
        return {"findings": [{"issue_id": item["id"], "verdict": "uncertain",
                              "rationale": "模拟模型无法独立核查此项报告。"}
                             for item in payload["issues"]]}

    if task == "signoff":
        blocking = payload["blocking_ids"]
        return {
            "verdict": "conditional" if blocking else "approve",
            "condition_ids": blocking,
            "reason": "关键前提尚待核实。" if blocking else "范围、验证计划及未决事项已经列明。",
        }

    if task == "revise":
        return {
            "changes": ["明确小样本验证的负责人、时间及成功条件。"],
            "rationale": "将验证计划写成可检查的交付项。",
        }

    raise ValueError(f"Unknown mock task: {task}")
