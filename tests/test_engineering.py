import copy

import pytest
from assignment3.flow_graph import workflow_graph

from integration.mock import mock_reply
from integration.planning import (
    DesignSpecification,
    DevelopmentPlan,
    fingerprint,
    schedule,
    validate_plan,
    validate_spec,
)
from integration.reporting import export_design_spec, export_technical_report
from integration.schemas import DesignReference, RunConfig
from integration.service import Service
from integration.task_execution import execute_task, update_task


def design(title="笔记社区"):
    return {
        "title": title, "overview": "基于已提供的设计实现首版核心操作。",
        "requirements": [
            {"id": "R01", "description": "用户可以登录", "priority": "Must",
             "acceptance": "正确凭据能登录，错误凭据返回401"},
            {"id": "R02", "description": "用户可以查询内容", "priority": "Must",
             "acceptance": "查询返回与保存内容一致的列表"},
        ],
        "modules": [
            {"id": "MOD01", "name": "账号", "responsibility": "验证身份",
             "requirement_ids": ["R01"]},
            {"id": "MOD02", "name": "内容", "responsibility": "提供内容列表",
             "requirement_ids": ["R02"]},
        ],
        "interfaces": [{"id": "IF01", "name": "查询", "source_module": "MOD01",
                        "target_module": "MOD02", "contract": "GET /items 返回JSON"}],
        "constraints": ["使用SQLite持久化"], "assumptions": [],
    }


def plan():
    def task(key, requirement, module, dependencies, kind="code"):
        return {
            "id": key, "title": f"实现 {requirement}", "kind": kind, "owner": "开发Agent",
            "requirement_ids": [requirement], "module_ids": [module],
            "depends_on": dependencies, "deliverables": [f"{key}.py"],
            "done_criteria": ["运行对应功能的验收用例，输出与接口约定一致"],
            "estimate_hours": 2, "priority": "Must",
        }
    tasks = [task("T001", "R01", "MOD01", []), task("T002", "R02", "MOD02", [])]
    testing = task("T003", "R01", "MOD01", ["T001", "T002"], "test")
    testing["requirement_ids"] = ["R01", "R02"]
    testing["module_ids"] = ["MOD01", "MOD02"]
    tasks.append(testing)
    return {"tasks": tasks, "rationale": "两个模块可独立实现，再合并验收。"}


@pytest.fixture
def engineering_replies(monkeypatch):
    calls = []

    def reply(phase, role, payload):
        calls.append((phase, role))
        if phase in {"engineering_design", "requirements_spec"}:
            title = "即时聊天" if "聊天" in str(payload) else "笔记社区"
            return design(title)
        if phase == "task_decompose":
            return plan()
        if phase in {"plan_review", "task_review", "report_review"}:
            return {"findings": []}
        if phase == "task_execute":
            return {
                "summary": "已提交源码，测试等待实际执行",
                "files": [{"path": p, "content": "print('generated')\n"}
                          for p in payload["任务"]["deliverables"]],
                "evidence": ["源码已提供，测试尚未运行"],
            }
        prose = "用户发起操作后检查身份并读取已保存内容，失败时返回明确错误。" * 10
        if phase == "report_scope":
            return {
                "sections": dict.fromkeys(payload["目录"], prose),
                "assumptions": [{"topic": "部署", "recommendation": "本地",
                                 "rationale": "先验证", "verify": "运行用例",
                                 "alternative": "部署服务器"}],
                "requirements": [{"id": r["id"], "priority": "必须", "actor": "用户",
                                  "behavior": r["description"], "acceptance": r["acceptance"]}
                                 for r in design()["requirements"]],
            }
        if phase == "report_architecture":
            return {"content": prose}
        if phase == "report_delivery":
            return {"sections": dict.fromkeys(payload["目录"], prose)}
        if phase == "report_tests":
            return {"tests": [{"requirements": ["R01", "R02"], "scenario": "核心操作",
                               "action": "登录后查询", "expected": "内容一致"}] * 5}
        return mock_reply(phase, role, payload)

    monkeypatch.setattr("integration.models.mock_reply", reply)
    return calls


def answer(service, run, **value):
    request = service.request(run)
    return service.execute(run, {
        "request_id": request["id"], "value": value, "reason": "依据当前文档确认",
    })


def approve(service, run):
    request = service.request(run)
    return answer(service, run, approve=True, snapshot=request["payload"]["snapshot"])


def planned(service):
    run = service.create("笔记社区设计规格", RunConfig(workflow_mode="planning"))
    assert service.execute(run)["status"] == "waiting_input"
    assert service.request(run)["kind"] == "design_confirm"
    assert approve(service, run)["status"] == "waiting_input"
    assert service.request(run)["kind"] == "plan_confirm"
    assert approve(service, run)["status"] == "completed"
    return run


def test_spec_to_planning_persists_and_uses_pm(tmp_path, engineering_replies):
    service = Service(tmp_path)
    run = planned(service)
    engineering = Service(tmp_path).store.board(run).engineering
    assert engineering.design_approval == fingerprint(engineering.design)
    assert engineering.plan_approval == fingerprint(engineering.plan)
    assert {k: p.status for k, p in engineering.tasks.items()} == {
        "T001": "ready", "T002": "ready", "T003": "pending",
    }
    assert ("task_decompose", "pm") in engineering_replies
    assert ("plan_review", "devil") in engineering_replies
    serial = schedule(engineering.plan, 1)
    parallel = schedule(engineering.plan, 2)
    assert len({r["batch"] for r in serial}) == 3
    assert len({r["batch"] for r in parallel}) == 2


def test_live_plan_edit_preserves_revision_and_recalculates_schedule(tmp_path, engineering_replies):
    service = Service(tmp_path)
    run = service.create("笔记社区设计规格", RunConfig(workflow_mode="planning"))
    service.execute(run)
    approve(service, run)
    before = service.store.run(run)["revision"]
    request = service.request(run)
    edit = {"task_id": "T001", "depends_on": ["T003"], "estimate_hours": 3, "max_parallel": 1}
    value = {"action": "edit_plan", "snapshot": request["payload"]["snapshot"], "edit": edit}
    with pytest.raises(ValueError, match="依赖存在循环"):
        answer(service, run, **value)
    assert service.store.run(run)["revision"] == before
    assert service.request(run)["id"] == request["id"]

    edit.update(task_id="T002", depends_on=["T001"], done_criteria=["查询结果与已保存内容一致"])
    assert answer(service, run, **value)["status"] == "waiting_input"
    reopened = Service(tmp_path)
    updated = reopened.store.board(run).engineering
    assert updated.plan.tasks[1].depends_on == ["T001"]
    assert updated.plan.tasks[1].done_criteria == ["查询结果与已保存内容一致"]
    assert updated.max_parallel == 1
    assert updated.plan_approval is None and updated.plan_review is None
    assert {row.task_id: row.planned_start for row in updated.schedule_rows} == {
        "T001": 0, "T002": 2, "T003": 5,
    }
    assert reopened.store.board(run, before).engineering.plan.tasks[1].depends_on == []
    assert engineering_replies.count(("plan_review", "devil")) == 1
    with pytest.raises(ValueError, match="当前请求"):
        reopened.execute(run, {"request_id": request["id"], "value": value, "reason": "旧请求"})

    assert reopened.request(run)["payload"]["review_required"]
    assert approve(reopened, run)["status"] == "completed"
    ready = reopened.store.board(run).engineering
    assert ready.tasks["T001"].status == "ready"
    assert ready.tasks["T002"].status == "pending"
    assert engineering_replies.count(("plan_review", "devil")) == 2
    assert engineering_replies.count(("task_decompose", "pm")) == 1


def test_schedule_starts_waiting_tasks_when_a_slot_frees_up():
    raw = plan()
    raw["tasks"][0]["estimate_hours"] = 1
    raw["tasks"][1]["estimate_hours"] = 4
    raw["tasks"][2]["depends_on"] = ["T001"]
    row = next(r for r in schedule(DevelopmentPlan.model_validate(raw), 2) if r["task_id"] == "T003")
    assert row["planned_start"] == 1
    raw["tasks"][2]["depends_on"] = []
    row = next(r for r in schedule(DevelopmentPlan.model_validate(raw), 2) if r["task_id"] == "T003")
    assert row["earliest_start"] == 0
    assert row["planned_start"] == 1


@pytest.mark.parametrize("entry", ["idea", "idea-and-spec", "spec"])
def test_full_flow_reaches_requirements_design_and_plan(
    tmp_path, engineering_replies, monkeypatch, entry,
):
    from integration import models
    from integration import service as service_module

    idea = "校园工具\n目标用户：学生\n目标：便于查询\n限制：四周完成"
    draft = DesignReference(name="campus.md", text="设计规格草稿：首版使用 SQLite。")
    reference = None if entry == "idea" else draft
    previous = models.mock_reply
    received_reference = set()

    def reply_with_reference(phase, role, payload):
        if phase in {"problem_explore", "problem_definition"}:
            found = payload["sources"].get("USER-DESIGN-SPEC")
            assert found == (reference.text if reference else None)
            received_reference.add(phase)
        elif phase in {"requirements_spec", "report_scope", "engineering_design"}:
            source = payload["输入"] if phase == "report_scope" else payload
            assert source.get("已有设计规格（供参考）") == (
                reference.model_dump() if reference else None
            )
            received_reference.add(phase)
        return previous(phase, role, payload)

    monkeypatch.setattr(models, "mock_reply", reply_with_reference)
    service = Service(tmp_path)
    run = service.create(
        "" if entry == "spec" else idea,
        RunConfig(workflow_mode="full", technical_mode=True, chat_mode=True,
                  autonomous_intake=True, max_calls=100, max_tokens=800_000),
        design_reference=reference,
    )
    initial = service.store.board(run)
    assert initial.idea == ("根据《campus.md》设计项目" if entry == "spec" else idea)
    assert initial.design_reference == reference
    assert initial.engineering.source_text == ""
    service.execute(run)
    pending = service.store.run(run)
    config = service.config(run)
    graph = workflow_graph(service.store, pending, service.store.board(run), config)
    assert [group["title"] for group in graph["groups"]] == ["方案设计"]
    with pytest.raises(ValueError, match="请先"):
        service.create_build(run, pending["revision"], str(tmp_path / "too-early"))
    kinds = []
    for _ in range(12):
        request = service.request(run)
        if request is None:
            break
        kind = request["kind"]
        kinds.append(kind)
        approve(service, run)
    assert service.store.run(run)["status"] == "completed"
    assert kinds == ["proposal_confirm", "requirements_confirm", "design_confirm", "plan_confirm"]
    board = service.store.board(run)
    assert board.scores and board.objections and board.proposal
    assert any(item.status == "deferred" and item.blocking_level == "P2" for item in board.objections)
    assert board.engineering.requirements.decision_context.option_id == board.proposal.option_id
    assert any(item.kind == "select" and item.actor == "orchestrator" for item in board.decisions)
    assert board.engineering.requirements_approval
    assert board.technical_report and board.engineering.plan_approval
    assert received_reference == {
        "problem_explore", "problem_definition", "requirements_spec", "report_scope",
        "engineering_design",
    }
    spec = export_design_spec(board.engineering.design, confirmed=True)
    assert all(value in spec for value in ("已确认", "R01", "MOD02", "IF01", "使用SQLite持久化"))
    report = export_technical_report(board, service.store.run(run)["name"])
    assert all(title in report for title in board.technical_report.sections)
    assert any(phase == "diverge" for phase, _ in engineering_replies)

    monkeypatch.setattr(service_module, "configured_model", lambda: RunConfig(technical_mode=True))
    attempts = []
    repair_attempts = []
    files = {
        "app.py": (
            "import os\nfrom http.server import BaseHTTPRequestHandler, HTTPServer\n"
            "class Handler(BaseHTTPRequestHandler):\n"
            "    def do_GET(self):\n"
            "        self.send_response(200)\n"
            "        self.end_headers()\n"
            "        self.wfile.write(b'{\"total\": 48}')\n"
            "if __name__ == '__main__':\n"
            "    HTTPServer((os.environ['HOST'], int(os.environ['PORT'])), Handler).serve_forever()\n"
        ),
        "tests/test_app.py": (
            "import unittest\nfrom app import Handler\nclass Smoke(unittest.TestCase):\n"
            "    def test_handler_exists(self): self.assertTrue(callable(Handler.do_GET))\n"
        ),
        "README.md": "# 校园工具\n\n<!-- project-startup -->\n",
    }

    def reply(phase, role, payload):
        if phase == "project_probe":
            return {"questions": []}
        if phase == "project_plan":
            assert board.engineering.design.title in payload["已确认报告"]
            assert "T001" in payload["已确认报告"]
            assert "| 交付物 | 完成标准 |" in payload["已确认报告"]
            assert "| T001.py |" in payload["已确认报告"]
            return {
                "contracts": "查询账单",
                "files": [
                    {"path": path, "purpose": path, "dependencies": ["app.py"] if path.startswith("tests/") else []}
                    for path in files
                ],
                "acceptance": {
                    "runtime": "python", "surface": "api", "entry": "app.py",
                    "tests": ["tests/test_app.py"],
                    "checks": [
                        {"label": "账单", "path": "/total", "fields": {"total": 48}},
                        {"label": "健康检查", "path": "/health"},
                    ],
                },
            }
        if phase == "project_file":
            path = payload["当前文件"]["path"]
            attempts.append(path)
            if path == "app.py" and attempts.count(path) == 1:
                return {"content": "from flask import Flask\n"}
            if path == "app.py" and not payload["修复意见"]:
                return {"content": files[path].replace('"total": 48', '"total": 12')}
            if path == "app.py" and len(repair_attempts) == 2:
                return {"content": files[path].replace('"total": 48', '"total": 24')}
            return {"content": files[path]}
        if phase == "project_runtime_repair":
            repair_attempts.append(payload["文件清单"])
            path = "missing/app.py" if len(repair_attempts) == 1 else "app.py"
            return {"findings": [{"path": path, "issue": "返回正确的账单总额。"}]}
        if phase == "project_review":
            return {"findings": []}
        return previous(phase, role, payload)

    monkeypatch.setattr(models, "mock_reply", reply)
    target = tmp_path / "校园工具"
    build = service.create_build(run, service.store.run(run)["revision"], str(target), verify_locally=True)
    completed = service.execute(build)
    assert completed["status"] == "completed", completed["error"]
    built_board = service.store.board(build)
    assert built_board.design_reference == reference
    graph = workflow_graph(service.store, completed, built_board, service.config(build))
    assert [group["title"] for group in graph["groups"]] == ["方案设计", "技术编排", "项目构建"]
    groups = {step["id"]: group["title"] for group in graph["groups"] for step in group["nodes"]}
    assert {
        (groups[edge["source"]], groups[edge["target"]])
        for edge in graph["edges"] if groups[edge["source"]] != groups[edge["target"]]
    } == {("方案设计", "技术编排"), ("技术编排", "项目构建")}
    assert any(edge["kind"] == "dependency" for edge in graph["edges"])
    result = built_board.project_result
    assert result.acceptance.status == "passed", result.acceptance.output
    assert attempts == ["app.py", "app.py", "tests/test_app.py", "README.md", "app.py", "app.py"]
    assert repair_attempts == [list(files)] * 3
    assert [(row["subject"], row["state"]) for row in service.store.activities(build)
            if row["kind"] == "acceptance"] == [
        ("首次验收", "failed"), ("修复后复验", "failed"), ("第 2 次修复后复验", "passed"),
    ]
    assert (target / "app.py").read_text(encoding="utf-8") == files["app.py"]


def test_assignment1_confirmed_requirements_cannot_be_rewritten(tmp_path, engineering_replies, monkeypatch):
    from integration import models

    previous = models.mock_reply

    def reply(stage, role, payload):
        result = previous(stage, role, payload)
        if stage == "engineering_design":
            result["requirements"][0]["acceptance"] = "改变已确认的验收标准"
        return result

    monkeypatch.setattr(models, "mock_reply", reply)
    service = Service(tmp_path)
    run = service.create(
        "目标用户：学生\n目标：便于查询\n限制：四周完成",
        RunConfig(workflow_mode="full", chat_mode=True),
    )
    assert service.execute(run)["status"] == "waiting_input"
    assert approve(service, run)["status"] == "waiting_input"
    approved_baseline = service.store.board(run).engineering.requirements
    row = approve(service, run)
    assert row["status"] == "failed" and "不能改写需求基线" in row["error"]
    board = service.store.board(run)
    assert board.engineering.requirements == approved_baseline
    assert board.engineering.requirements_approval and board.deliberation.trace
    assert board.engineering.design is None and board.engineering.plan is None


def test_returned_proposal_reruns_with_feedback_and_fresh_confirmation(
    tmp_path, engineering_replies, monkeypatch,
):
    from integration import models

    previous = models.mock_reply
    feedback_seen = []

    def reply(phase, role, payload):
        if phase == "diverge" and payload.get("feedback"):
            feedback_seen.append((role, payload["feedback"]))
        return previous(phase, role, payload)

    monkeypatch.setattr(models, "mock_reply", reply)
    service = Service(tmp_path)
    run = service.create(
        "校园工具\n目标用户：学生\n目标：便于查询\n限制：四周完成",
        RunConfig(workflow_mode="full", chat_mode=True, deliberation_mode="negotiation"),
    )
    assert service.execute(run)["status"] == "waiting_input"
    first = service.request(run)
    assert first["kind"] == "proposal_confirm"
    assert answer(service, run, approve=False, snapshot=first["payload"]["snapshot"],
                  feedback="请优先减少数据维护工作。")["status"] == "waiting_input"
    second = service.request(run)
    assert second["kind"] == "proposal_confirm" and first["id"] != second["id"]
    assert {role for role, _ in feedback_seen} == {"pm", "user", "tech", "devil"}
    assert service.store.board(run).engineering.requirements is None
    assert approve(service, run)["status"] == "waiting_input"
    assert service.request(run)["kind"] == "requirements_confirm"


def test_all_blocked_recommendation_preserves_unverified_facts(
    tmp_path, engineering_replies, monkeypatch,
):
    from integration import models

    previous = models.mock_reply

    def reply(phase, role, payload):
        result = previous(phase, role, payload)
        if phase == "diverge":
            result = copy.deepcopy(result)
            for option in result["options"]:
                option["assumptions"] = [
                    {"statement": "尚未取得外部接口授权。", "critical": True,
                     "verification_plan": "向接口维护方核查。"}
                ]
                option["title"] += f" {role}"
        return result

    monkeypatch.setattr(models, "mock_reply", reply)
    service = Service(tmp_path)
    run = service.create(
        "校园工具\n目标用户：学生\n目标：便于查询\n限制：四周完成",
        RunConfig(workflow_mode="full", chat_mode=True),
    )
    assert service.execute(run)["status"] == "waiting_input"
    request = service.request(run)
    assert request["kind"] == "proposal_confirm"
    assert request["payload"]["needs_risk_ack"]
    board = service.store.board(run)
    assert len(board.shortlist) == 3
    assert {len(score.assessments) for score in board.scores.values()} == {3}
    assert sum(option.status == "merged" for option in board.options) == 1
    assert board.proposal and board.proposal_review_issues
    assert not board.evidence
    assert all(a.status == "unverified" for option in board.options for a in option.assumptions)
    with pytest.raises(ValueError, match="遗留风险"):
        approve(service, run)
    assert answer(service, run, approve=True, snapshot=request["payload"]["snapshot"],
                  risk_ack=True)["status"] == "waiting_input"
    assert service.request(run)["kind"] == "requirements_confirm"


def test_stale_confirmation_cannot_advance(tmp_path, engineering_replies):
    service = Service(tmp_path)
    run = service.create("设计规格", RunConfig(workflow_mode="planning"))
    service.execute(run)
    before = service.store.run(run)["revision"]
    with pytest.raises(ValueError, match="版本"):
        answer(service, run, approve=True, snapshot="stale")
    assert service.store.run(run)["revision"] == before
    assert service.request(run)["kind"] == "design_confirm"


def test_agent_submission_requires_independent_acceptance(tmp_path, engineering_replies):
    service = Service(tmp_path)
    run = planned(service)
    revision = service.store.run(run)["revision"]
    execute_task(service, run, revision, "T001")
    engineering = service.store.board(run).engineering
    assert engineering.tasks["T001"].status == "review"
    assert engineering.tasks["T003"].status == "pending"
    with pytest.raises(ValueError, match="状态"):
        update_task(service, run, service.store.run(run)["revision"], "T003", "start", "提前执行")
    update_task(service, run, service.store.run(run)["revision"],
                "T001", "accept", "人工运行账号用例，正确和错误凭据均符合预期")
    assert service.store.board(run).engineering.tasks["T003"].status == "pending"
    execute_task(service, run, service.store.run(run)["revision"], "T002")
    update_task(service, run, service.store.run(run)["revision"],
                "T002", "accept", "人工核对列表用例输出")
    assert service.store.board(run).engineering.tasks["T003"].status == "ready"
    events = service.store.board(run).engineering.events
    assert any(e.task_id == "T002" and e.actor == "human" for e in events)
    assert events[-1].task_id == "T003" and events[-1].to_status == "ready"


def test_blocking_and_stale_board_actions(tmp_path, engineering_replies):
    service = Service(tmp_path)
    run = planned(service)
    revision = service.store.run(run)["revision"]
    update_task(service, run, revision, "T001", "block", "等待接口确认")
    assert service.store.board(run).engineering.tasks["T002"].status == "ready"
    assert service.store.board(run).engineering.tasks["T003"].status == "pending"
    with pytest.raises(ValueError, match="版本"):
        update_task(service, run, revision, "T001", "unblock", "已有接口")
    update_task(service, run, service.store.run(run)["revision"],
                "T001", "unblock", "已获得接口文档")
    assert service.store.board(run).engineering.tasks["T001"].status == "ready"


@pytest.mark.parametrize("defect", ["cycle", "missing_dependency", "missing_requirement", "no_test"])
def test_gate_rejects_invalid_task_graph(defect):
    spec = DesignSpecification.model_validate(design())
    value = plan()
    if defect == "cycle":
        value["tasks"][0]["depends_on"] = ["T003"]
    elif defect == "missing_dependency":
        value["tasks"][0]["depends_on"] = ["MISSING"]
    elif defect == "missing_requirement":
        value["tasks"][1]["requirement_ids"] = ["UNKNOWN"]
    else:
        value["tasks"][2]["kind"] = "doc"
    with pytest.raises(ValueError):
        validate_plan(DevelopmentPlan.model_validate(value), spec)


def test_gate_rejects_orphan_interface_and_uncovered_requirement():
    value = design()
    value["interfaces"][0]["target_module"] = "MISSING"
    with pytest.raises(ValueError, match="端点"):
        validate_spec(DesignSpecification.model_validate(value))
    value = copy.deepcopy(design())
    value["modules"] = value["modules"][:1]
    with pytest.raises(ValueError, match="承接"):
        validate_spec(DesignSpecification.model_validate(value))


def test_major_plan_findings_cannot_be_approved(tmp_path, engineering_replies, monkeypatch):
    from integration import models

    previous = models.mock_reply
    repair = False

    def reply(phase, role, payload):
        if phase == "plan_review" and not repair:
            return {"findings": [{"task_id": "T001", "severity": "major",
                                  "issue": "实现任务缺少必要业务步骤"}]}
        if phase == "task_decompose" and repair:
            assert payload["修改意见"] == ["在任务里补充账号校验步骤。"]
            assert payload["上一版评审意见"]["findings"][0]["severity"] == "major"
            result = previous(phase, role, payload)
            result["tasks"][0]["title"] += "并补充账号校验"
            return result
        return previous(phase, role, payload)

    monkeypatch.setattr(models, "mock_reply", reply)
    service = Service(tmp_path)
    run = service.create("设计规格", RunConfig(workflow_mode="planning"))
    service.execute(run)
    assert approve(service, run)["status"] == "waiting_input"
    board = service.store.board(run)
    assert board.engineering.plan_revisions == 1
    assert "未改变任务内容" in board.stop_reason
    assert len([row for row in service.store.revisions(run) if row["stage"] == "task_decompose"]) == 2
    assert board.engineering.plan_approval is None
    request = service.request(run)
    assert request["kind"] == "plan_confirm" and request["payload"]["approval_blocked"]
    with pytest.raises(ValueError, match="重大评审"):
        approve(service, run)
    repair = True
    assert answer(service, run, approve=False, snapshot=request["payload"]["snapshot"],
                  feedback="在任务里补充账号校验步骤。")["status"] == "waiting_input"
    assert not service.request(run)["payload"]["approval_blocked"]
    assert approve(service, run)["status"] == "completed"


def test_failed_plan_rewrite_resumes_and_keeps_all_valid_criteria(
    tmp_path, engineering_replies, monkeypatch,
):
    from integration import models

    previous = models.mock_reply
    fail_rewrite = True

    def reply(phase, role, payload):
        result = previous(phase, role, payload)
        if phase == "plan_review" and len(payload["任务计划"]["tasks"][0]["done_criteria"]) == 1:
            return {"findings": [{"task_id": "T001", "severity": "major",
                                  "issue": "请覆盖额外的登录边界场景。"}]}
        if phase == "task_decompose" and payload["上一版完整任务计划"]:
            assert payload["需求到模块的映射"]["R01"] == ["MOD01"]
            assert payload["上一版完整任务计划"]["tasks"][0]["done_criteria"] == plan()["tasks"][0]["done_criteria"]
            result["tasks"][0]["done_criteria"] = [
                f"核对登录场景 {i} 的结果" for i in range(17 if fail_rewrite else 8)
            ]
        return result

    monkeypatch.setattr(models, "mock_reply", reply)
    service = Service(tmp_path)
    run = service.create("设计规格", RunConfig(workflow_mode="planning"))
    service.execute(run)
    failed = approve(service, run)
    assert failed["status"] == "failed" and failed["stage"] == "task_decompose"
    assert "done_criteria" in failed["error"] and "最多 16 条" in failed["error"]
    saved = service.store.board(run).engineering
    assert saved.design_approval and not saved.plan_approval
    assert len(saved.plan.tasks[0].done_criteria) == 1
    fail_rewrite = False
    assert service.execute(run)["status"] == "waiting_input"
    assert not service.request(run)["payload"]["approval_blocked"]
    assert len(service.store.board(run).engineering.plan.tasks[0].done_criteria) == 8


def test_recheck_blocked_plan_keeps_plan_and_requires_separate_approval(
    tmp_path, engineering_replies, monkeypatch,
):
    from integration import models

    previous = models.mock_reply
    reviews = []
    blocking = {"task_id": "T001", "severity": "major", "issue": "计划没有要求检查凭据"}

    def reply(phase, role, payload):
        if phase == "plan_review":
            assert role == ("tech" if "复核请求" in payload else "devil")
            reviews.append(payload)
            if len(reviews) <= 2:
                return {"findings": [blocking]}
            return {"findings": []}
        return previous(phase, role, payload)

    monkeypatch.setattr(models, "mock_reply", reply)
    service = Service(tmp_path)
    run = service.create("设计规格", RunConfig(workflow_mode="planning"))
    service.execute(run)
    assert approve(service, run)["status"] == "waiting_input"
    original = service.store.board(run).engineering.plan
    snapshot = service.request(run)["payload"]["snapshot"]
    with pytest.raises(ValueError, match="任务计划已更新"):
        answer(service, run, action="recheck_plan", snapshot="stale")
    for blocked in (True, False):
        assert answer(service, run, action="recheck_plan", snapshot=snapshot)["status"] == "waiting_input"
        engineering = service.store.board(run).engineering
        assert engineering.plan == original and engineering.plan_approval is None
        assert service.request(run)["payload"]["approval_blocked"] == blocked
        if blocked:
            with pytest.raises(ValueError, match="重大评审"):
                approve(service, run)
    assert len(reviews) == 3
    assert reviews[1]["复核请求"]["上一轮意见"]["findings"] == [blocking]
    assert reviews[1]["复核请求"]["编号"] != reviews[2]["复核请求"]["编号"]
    assert approve(service, run)["status"] == "completed"


def test_upstream_conflict_is_repaired_and_reconfirmed(tmp_path, engineering_replies, monkeypatch):
    from integration import models

    previous = models.mock_reply
    impossible = "停止服务后，GET /items 返回 HTTP 200"
    corrected = "服务运行时模拟读取异常，GET /items 返回 HTTP 200 和空列表"
    reviews = []
    repairs = []

    def reply(phase, role, payload):
        result = previous(phase, role, payload) if phase != "plan_repair" else None
        if phase in {"requirements_spec", "engineering_design"}:
            result["requirements"][1]["acceptance"] = impossible
        elif phase == "task_decompose":
            result["tasks"][2]["done_criteria"] = [impossible]
        elif phase == "plan_review":
            reviews.append(role)
            if "自动修复说明" not in payload:
                return {"findings": [{"task_id": "T003", "severity": "major",
                                      "issue": f"R02 的验收条件无法执行。{impossible}",
                                      "upstream_conflict": True}]}
            assert "相关评审意见" in payload and payload["实际修改任务"]
            assert payload["设计规格"]["requirements"][1]["acceptance"] == corrected
            assert payload["任务计划"]["tasks"][2]["done_criteria"] == [corrected]
            assert impossible not in str(payload["已同步的技术报告"])
            if len(reviews) == 2:
                return {"findings": [{"task_id": "T002", "severity": "major",
                                      "issue": "T002 仍未覆盖读取异常。"}]}
        elif phase == "plan_repair":
            assert payload["用户补充说明"] == ""
            repairs.append(payload["重大评审问题"])
            if len(repairs) == 2:
                return {"summary": "补齐读取异常的后端任务。",
                        "tasks": [{"id": "T002", "done_criteria": [corrected]}]}
            return {
                "summary": "在服务运行时验证数据库异常兜底。",
                "requirements": [{"id": "R02", "quote": impossible, "acceptance": corrected}],
                "tasks": [{"id": "T003", "done_criteria": [corrected]}],
                "report_edits": [{
                    "section": "详细需求与验收标准",
                    "before": impossible, "after": corrected,
                }],
            }
        elif phase == "report_scope":
            result["requirements"][1]["acceptance"] = impossible
        return result

    monkeypatch.setattr(models, "mock_reply", reply)
    service = Service(tmp_path)
    run = service.create("校园查询工具", RunConfig(workflow_mode="full"))
    assert service.execute(run)["status"] == "waiting_input"
    for kind in ("proposal_confirm", "requirements_confirm", "design_confirm"):
        assert service.request(run)["kind"] == kind
        assert approve(service, run)["status"] == "waiting_input"

    assert service.request(run)["kind"] == "requirements_confirm"
    board = service.store.board(run)
    assert board.engineering.requirements_approval is None
    assert board.engineering.design_approval is None
    assert board.engineering.plan_approval is None
    assert board.engineering.requirements.requirements == board.engineering.design.requirements
    assert board.engineering.requirements.requirements[1].acceptance == corrected
    assert board.deliberation.trace.spec_hash == fingerprint(board.engineering.requirements)
    assert any(item.kind == "plan_repair" and item.actor == "agent" for item in board.decisions)
    assert reviews == ["devil", "devil", "devil"]
    assert [issues[0]["task_id"] for issues in repairs] == ["T003", "T002"]
    assert engineering_replies.count(("task_decompose", "pm")) == 1

    for kind in ("requirements_confirm", "design_confirm", "plan_confirm"):
        assert service.request(run)["kind"] == kind
        result = approve(service, run)
    assert result["status"] == "completed"
    assert Service.can_build(result, service.store.board(run))


def test_unchanged_repair_stops_until_given_new_information(tmp_path, engineering_replies, monkeypatch):
    from integration import models

    previous = models.mock_reply
    repairs = 0

    def reply(phase, role, payload):
        nonlocal repairs
        if phase == "plan_repair":
            repairs += 1
            if repairs == 1:
                return {"summary": "没有可验证的更正。"}
            return {"summary": "补齐凭据校验。",
                    "tasks": [{"id": "T001", "done_criteria": ["校验凭据并拒绝无效登录"]}]}
        if phase == "plan_review" and "自动修复说明" not in payload:
            return {"findings": [{"task_id": "T001", "severity": "major", "issue": "缺少凭据校验"}]}
        return previous(phase, role, payload)

    monkeypatch.setattr(models, "mock_reply", reply)
    service = Service(tmp_path)
    run = service.create("笔记社区", RunConfig(workflow_mode="planning"))
    service.execute(run)
    assert approve(service, run)["status"] == "waiting_input"
    request = service.request(run)
    assert request["payload"]["approval_blocked"]
    assert not request["payload"]["repair_available"]
    with pytest.raises(ValueError, match="没有待自动修复"):
        answer(service, run, action="repair_plan", snapshot=request["payload"]["snapshot"])

    assert answer(
        service, run, action="repair_plan", snapshot=request["payload"]["snapshot"],
        feedback="登录时，输错密码就提示重新输入。",
    )["status"] == "waiting_input"
    assert repairs == 2
    assert not service.request(run)["payload"]["approval_blocked"]
    assert service.store.board(run).engineering.design_approval
    assert approve(service, run)["status"] == "completed"


def test_static_findings_cannot_unlock_downstream(tmp_path, engineering_replies, monkeypatch):
    from integration import models

    previous = models.mock_reply

    def reply(phase, role, payload):
        if phase == "task_review":
            return {"findings": ["缺少接口实现"]}
        return previous(phase, role, payload)

    monkeypatch.setattr(models, "mock_reply", reply)
    service = Service(tmp_path)
    run = planned(service)
    execute_task(service, run, service.store.run(run)["revision"], "T001")
    with pytest.raises(ValueError, match="独立审查"):
        update_task(service, run, service.store.run(run)["revision"],
                    "T001", "accept", "仍尝试签收")
    assert service.store.board(run).engineering.tasks["T003"].status == "pending"


def test_human_task_never_dispatched(tmp_path, engineering_replies):
    service = Service(tmp_path)
    run = planned(service)
    board = service.store.board(run)
    board.engineering.plan.tasks[0].kind = "human"
    board.engineering.plan_approval = fingerprint(board.engineering.plan)
    service.store.publish(run, service.store.run(run)["revision"], "test-human", board)
    with pytest.raises(ValueError, match="人工"):
        execute_task(service, run, service.store.run(run)["revision"], "T001")


def test_different_design_input_is_preserved(tmp_path, engineering_replies):
    service = Service(tmp_path)
    run = service.create("即时聊天设计规格", RunConfig(workflow_mode="planning"))
    service.execute(run)
    assert service.store.board(run).engineering.design.title == "即时聊天"


def test_front_page_and_planning_dashboard(tmp_path, engineering_replies, monkeypatch):
    from pathlib import Path

    from streamlit.testing.v1 import AppTest

    from integration import models

    monkeypatch.setenv("SE_AGENTS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(models, "configured_model", lambda: RunConfig())
    service = Service(tmp_path)
    run = planned(service)
    app_file = str(Path(__file__).resolve().parents[1] / "integration" / "app.py")
    app = AppTest.from_file(app_file, default_timeout=30).run()
    assert not app.exception
    assert not any(item.label == "选择起点" for item in app.selectbox)
    assert set(app.chat_input(key="new_idea").proto.file_type) == {".txt", ".md", ".json"}
    next(button for button in app.button if button.key == f"select-{run}").click().run()
    assert not app.exception
    assert {tab.label for tab in app.tabs} >= {
        "任务依赖图", "执行批次与时间", "执行看板", "追溯与导出",
    }
    assert any(button.label == "执行此任务" for button in app.button)
    assert len(app.dataframe) >= 4
    assert not any(expander.label == "候选与评分" for expander in app.expander)
    assert "下载设计规格" in {el.proto.label for el in app.get("download_button")}


def test_upload_design_and_edit_gantt_in_workbench(tmp_path, engineering_replies, monkeypatch):
    from io import BytesIO
    from pathlib import Path

    import streamlit as st
    from streamlit.testing.v1 import AppTest

    from integration import models

    monkeypatch.setenv("SE_AGENTS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(models, "configured_model", lambda: RunConfig(mode="deepseek"))
    real_init = models.ModelRunner.__init__

    def mock_init(self, store, run_id, config, **kwargs):
        real_init(self, store, run_id, config.model_copy(update={"mode": "mock"}), **kwargs)

    monkeypatch.setattr(models.ModelRunner, "__init__", mock_init)
    root = Path(__file__).resolve().parents[1]
    service = Service(tmp_path)
    app = AppTest.from_file(str(root / "integration" / "app.py"), default_timeout=30).run()
    data = (
        "# 笔记社区设计规格\n\n"
        "用户登录后可以发布和查询笔记。POST /sessions 验证账号。首版使用 SQLite。\n"
    ).encode()
    upload = BytesIO(data)
    upload.name = "design-notes.md"
    upload.size = len(data)
    chat_input = st.chat_input

    def submit_with_file(*args, **kwargs):
        value = chat_input(*args, **kwargs)
        if value is not None and kwargs.get("key") == "new_idea":
            value.files.append(upload)
        return value

    def finish_turn():
        if "work" in app.session_state:
            app.session_state["work"].result(timeout=15)
            app.run()
        assert not app.exception

    def click(label):
        risk = next((box for box in app.checkbox if box.label == "我已查看遗留问题与风险"), None)
        if risk:
            risk.check()
        next(button for button in app.button if button.label == label).click().run()
        finish_turn()

    monkeypatch.setattr(st, "chat_input", submit_with_file)
    idea = "我想开发笔记社区，让用户查询和分享笔记"
    app.chat_input(key="new_idea").set_value(idea).run()
    assert "work" not in app.session_state
    next(b for b in app.button if b.label == "确认用量并启动").click().run()
    finish_turn()
    run = service.store.list_runs()[0]["id"]
    board = service.store.board(run)
    assert board.idea == idea
    assert board.design_reference.name == upload.name
    assert "POST /sessions" in board.design_reference.text
    assert not board.engineering.source_text
    click("确认产品方向")
    click("确认当前版本并继续")
    click("确认设计规格并拆任务")
    assert any("预计总工期 4 小时" in field.value for field in app.markdown)
    app.selectbox(key=f"edit-task-{run}").set_value("T002").run()
    app.multiselect[0].set_value(["T001"])
    next(field for field in app.text_area if field.label == "完成标准（每行一项）").set_value(
        "查询内容列表\n只返回已保存的内容"
    )
    click("保存并重排")
    assert any("预计总工期 6 小时" in field.value for field in app.markdown)
    assert app.multiselect[0].value == ["T001"]
    assert service.store.board(run).engineering.plan.tasks[1].done_criteria == [
        "查询内容列表", "只返回已保存的内容",
    ]
    assert any("甘特图已更新" in field.value for field in app.success)
    click("复核并确认任务计划")
    assert service.store.run(run)["status"] == "completed"
    assert any(button.label == "开始构建项目" for button in app.button)
    assert not any(button.label == "保存并重排" for button in app.button)


def test_web_shows_single_recommendation_for_final_decision(
    tmp_path, engineering_replies, monkeypatch,
):
    from pathlib import Path

    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("SE_AGENTS_DATA_DIR", str(tmp_path))
    service = Service(tmp_path)
    run = service.create(
        "校园工具\n目标用户：学生\n目标：便于查询\n限制：四周完成",
        RunConfig(workflow_mode="full", chat_mode=True),
    )
    service.execute(run)
    original_config = Service.config

    def config(self, run_id):
        return original_config(self, run_id).model_copy(update={"mode": "deepseek"})

    monkeypatch.setattr(Service, "config", config)
    app_file = str(Path(__file__).resolve().parents[1] / "integration" / "app.py")
    app = AppTest.from_file(app_file, default_timeout=30).run()
    next(button for button in app.button if button.key == f"select-{run}").click().run()
    assert not app.exception
    assert [heading.value for heading in app.subheader].count("推荐建设方案") == 1
    labels = {button.label for button in app.button}
    assert {"确认产品方向", "调整方向或补充需求"} <= labels
    assert not app.chat_input


def test_twelve_candidates_score_in_batches_and_resume_after_invalid_reference(
    tmp_path, engineering_replies, monkeypatch,
):
    from integration import models

    previous = models.mock_reply
    fail_score = True
    batches = []

    def reply(phase, role, payload):
        result = previous(phase, role, payload)
        if phase == "diverge":
            source = result["options"][0]
            result["options"] = [
                dict(source, title=f"{role} 候选 {i}", assumptions=[]) for i in range(3)
            ]
        if phase == "score":
            ids = [item["id"] for item in payload["options"]]
            batches.append((role, ids))
            assert 1 <= len(ids) <= 3 and list(payload["allowed_conditions"]) == ids
            first = result["assessments"][0]
            first["scores"]["fit_note"] = "应该只保留数值"
            first["reasons_extra"] = "冗余说明"
            if fail_score and role == "pm" and ids[0] == "OPT-004":
                first["stance"] = "conditional"
                first["condition_ids"] = ["UNKNOWN"]
        return result

    monkeypatch.setattr(models, "mock_reply", reply)
    service = Service(tmp_path)
    run = service.create(
        "校园工具\n目标用户：学生\n目标：便于查询\n限制：四周完成",
        RunConfig(workflow_mode="full", chat_mode=True, max_tokens=800_000,
                  deliberation_mode="negotiation"),
    )
    row = service.execute(run)
    assert row["status"] == "failed" and row["stage"] == "score"
    assert "OPT-004" in row["error"] and "condition_ids" in row["error"]
    board = service.store.board(run)
    assert len(board.shortlist) == 12 and not board.scores
    assert batches.count(("pm", ["OPT-001", "OPT-002", "OPT-003"])) == 1
    assert batches.count(("pm", ["OPT-004", "OPT-005", "OPT-006"])) == 3
    fail_score = False
    assert service.execute(run)["status"] == "waiting_input"
    assert service.request(run)["kind"] == "proposal_confirm"
    board = service.store.board(run)
    assert {len(card.assessments) for card in board.scores.values()} == {12}
    assert batches.count(("pm", ["OPT-001", "OPT-002", "OPT-003"])) == 1
    assert batches.count(("pm", ["OPT-004", "OPT-005", "OPT-006"])) == 4


def test_review_batches_resume_and_allow_omitted_empty_assumption_checks(
    tmp_path, engineering_replies, monkeypatch,
):
    from integration import models

    previous = models.mock_reply
    over_limit = True
    batches = []

    def reply(phase, role, payload):
        result = previous(phase, role, payload)
        if phase == "diverge":
            source = result["options"][0]
            result["options"] = [
                dict(source, title=f"{role} 候选 {i}", assumptions=[]) for i in range(3)
            ]
        if phase == "critique":
            ids = [option["id"] for option in payload["options"]]
            assert len(ids) <= 3
            batches.append((role, ids))
            if role != "devil":
                result.pop("checked_assumptions")
            if role == "user":
                count = 17 if over_limit and ids[0] == "OPT-004" else 9
                result["objections"] = [
                    {"option_id": ids[index % len(ids)], "kind": "factual", "severity": "minor",
                     "reason": f"场景 {index} 待验证。", "action": "保留验证项。"}
                    for index in range(count)
                ]
        return result

    monkeypatch.setattr(models, "mock_reply", reply)
    service = Service(tmp_path)
    run = service.create(
        "校园工具\n目标用户：学生\n目标：便于查询\n限制：四周完成",
        RunConfig(workflow_mode="full", chat_mode=True, max_tokens=800_000,
                  deliberation_mode="negotiation"),
    )
    failed = service.execute(run)
    assert failed["status"] == "failed" and failed["stage"] == "critique"
    assert "objections" in failed["error"] and "最多 16 条" in failed["error"]
    over_limit = False
    assert service.execute(run)["status"] == "waiting_input"
    assert service.request(run)["kind"] == "proposal_confirm"
    initial = ["OPT-001", "OPT-002", "OPT-003"]
    assert batches.count(("user", initial)) == 1
    board = service.store.board(run)
    assert len(board.critiques["user"].objections) == 36
    assert board.critiques["user"].checked_assumptions == []


def test_critic_cannot_omit_a_required_assumption():
    from assignment1.deliberation import validate_critique

    from integration.schemas import CritiqueBatch

    reply = CritiqueBatch.model_validate({"reviews": [], "objections": []})
    payload = {"claims": [], "options": [], "critical_ids": ["ASM-001-1"]}
    with pytest.raises(ValueError, match="ASM-001-1"):
        validate_critique("devil", payload, reply)
    reply.checked_assumptions = ["ASM-002-1"]
    with pytest.raises(ValueError, match="ASM-002-1"):
        validate_critique("devil", payload, reply, allow_missing_checks=True)


def test_missing_critic_checks_are_reviewed_individually_and_resume(tmp_path, monkeypatch):
    from integration import models

    checked_ids = ["ASM-010-1", "ASM-011-1", "ASM-011-2", "ASM-012-1", "ASM-012-2"]
    fail_targeted_review = True
    targeted_calls = []
    batch_calls = []

    def reply(phase, role, payload):
        result = mock_reply(phase, role, payload)
        if phase == "diverge":
            source = result["options"][0]
            assumption = {
                "statement": "目标用户已有可导入的资料。",
                "critical": True,
                "verification_plan": "抽查五组用户资料，验证能否直接导入。",
            }
            result["options"] = [
                dict(source, title=f"{role} 候选 {index}",
                     assumptions=[assumption] * (1 if role == "devil" and index == 0 else 2))
                for index in range(3)
            ]
        if phase == "critique":
            first_id = payload["options"][0]["id"]
            batch_calls.append((role, first_id))
            if role == "devil" and first_id == "OPT-010":
                result.pop("checked_assumptions")
                result["objections"].append({
                    "option_id": "OPT-010", "kind": "tradeoff", "severity": "minor",
                    "reason": "首期支持的导入格式太多。", "action": "先支持一种格式。",
                })
        if phase == "critique_assumption":
            assumption_id = payload["assumption"]["id"]
            targeted_calls.append(assumption_id)
            if fail_targeted_review and assumption_id == "ASM-011-1":
                result.pop("action")
        return result

    monkeypatch.setattr(models, "mock_reply", reply)
    service = Service(tmp_path)
    run = service.create(
        "校园工具\n目标用户：学生\n目标：便于查询\n限制：四周完成",
        RunConfig(workflow_mode="full", chat_mode=True, max_calls=100, max_tokens=800_000,
                  deliberation_mode="negotiation"),
    )
    first = service.execute(run)
    assert first["status"] == "failed" and "补查关键假设" in first["error"]
    fail_targeted_review = False
    assert service.execute(run)["status"] == "waiting_input"
    assert service.request(run)["kind"] == "proposal_confirm"
    assert batch_calls.count(("devil", "OPT-010")) == 1
    assert set(targeted_calls) == set(checked_ids)
    assert targeted_calls.count("ASM-010-1") == 1
    assert targeted_calls.count("ASM-011-1") == 4

    board = service.store.board(run)
    critic = board.critiques["devil"]
    assert set(checked_ids) <= set(critic.checked_assumptions)
    assert any(issue.kind == "tradeoff" for issue in critic.objections)
    for assumption_id in checked_ids:
        issue = next(item for item in board.objections if item.assumption_id == assumption_id)
        assert issue.author == "devil" and issue.status == "awaiting_evidence"
        assert issue.transitions[-1].to_status == "awaiting_evidence"
        assert "抽查五组" in issue.action


@pytest.mark.parametrize("target", ["T001.py", "evidence.json"])
def test_accept_requires_intact_files(tmp_path, engineering_replies, target):
    from integration.task_execution import artifact_dir

    service = Service(tmp_path)
    run = planned(service)
    execute_task(service, run, service.store.run(run)["revision"], "T001")
    progress = service.store.board(run).engineering.tasks["T001"]
    assert len(progress.sha256["T001.py"]) == 64
    file = artifact_dir(service, run, "T001", progress) / target
    if target == "evidence.json":
        file.unlink()
    else:
        file.write_bytes(b"bad")
    with pytest.raises(ValueError, match="证据|已变更"):
        update_task(service, run, service.store.run(run)["revision"], "T001", "accept", "checked")
    assert service.store.board(run).engineering.tasks["T001"].status == "review"


def test_quality_threshold():
    from orchestrator.quality import DIMENSIONS

    from integration.planning import PlanReview

    review = PlanReview(score=80, dimensions={k: dict(score=80, issues=[]) for k in DIMENSIONS})
    review.check_quality({})
    assert review.findings[0].severity == "major"


def test_plan_repair_updates_cases_without_dropping_siblings():
    from integration.planning import TaskRepair, VerificationCase

    task = DevelopmentPlan.model_validate(plan()).tasks[-1]
    original = VerificationCase(id="C1", acceptance_id="AC-R01", given="有账户", when="密码错误", then="返回401")
    other = original.model_copy(update={"id": "C2"})
    task.test_cases = [original, other]
    changed = original.model_copy(update={"then": "返回401且不设置会话"})
    extra = original.model_copy(update={"id": "C3", "when": "账号停用"})
    patch = TaskRepair(id=task.id, done_criteria=task.done_criteria, test_cases=[changed, extra])
    result = patch.apply_to(task)
    assert result.test_cases == [changed, other, extra]
    assert task.test_cases == [original, other]
    assert patch.apply_to(result) == result
    patch.test_cases = [changed.model_copy(update={"acceptance_id": "AC-R02"})]
    with pytest.raises(ValueError, match="不可改绑"):
        patch.apply_to(task)


def test_review_dimensions_alias_never_bypasses_validation():
    from orchestrator.quality_checks import DIMENSIONS

    from integration.planning import PlanReview

    dimensions = {k: {"score": 84, "issues": []} for k in DIMENSIONS}
    review = PlanReview.model_validate({"score": 84, "score_dimensions": dimensions})
    review.check_quality({})
    assert review.findings[0].severity == "major"
    with pytest.raises(ValueError):
        PlanReview.model_validate({"score": 84, "score_dimensions": dimensions, "dimensions": dimensions})


def test_local_repair_review_keeps_previous_findings(tmp_path, engineering_replies, monkeypatch):
    from orchestrator.quality_checks import DIMENSIONS

    from integration import models

    previous = models.mock_reply
    observed = []

    def reply(phase, role, payload):
        if phase == "plan_review":
            fixed = "自动修复说明" in payload
            score = 91 if fixed else 84
            if fixed:
                assert payload["实际修改任务"] == ["T003"]
                assert payload["相关评审意见"]["findings"][0]["task_id"] == "T003"
            return {"findings": [] if fixed else [
                {"task_id": "T003", "severity": "minor", "issue": "密码错误的返回码不明确"}],
                "score": score, "dimensions": {k: dict(score=score, issues=[]) for k in DIMENSIONS}}
        if phase == "plan_repair":
            observed.append(payload["允许修复的任务"])
            return {"summary": "补齐错误响应", "tasks": [{"id": "T003", "done_criteria": ["错误密码返回401"]}]}
        return previous(phase, role, payload)

    monkeypatch.setattr(models, "mock_reply", reply)
    service = Service(tmp_path)
    run = service.create("设计规格", RunConfig(workflow_mode="planning"))
    service.execute(run)
    row = approve(service, run)
    assert observed == [["T003"]], row
    assert not service.request(run)["payload"]["approval_blocked"]
