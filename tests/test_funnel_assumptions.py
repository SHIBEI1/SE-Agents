from copy import deepcopy
from pathlib import Path

import pytest
from assignment1 import funnel, traceability
from assignment1.chat import chat_answer

from integration import models
from integration.mock import OPTIONS, mock_reply
from integration.planning import fingerprint
from integration.schemas import RunConfig
from integration.service import Service


def boot(path, monkeypatch, *, critical=False, legacy=False):
    def provider(task, role, payload):
        reply = deepcopy(mock_reply(task, role, payload))
        if critical and task == "diverge":
            for x in reply["options"]:
                x["assumptions"] = deepcopy(OPTIONS["integration"]["assumptions"])
        if task == "requirements_spec" and not critical:
            reply["assumptions"] = ["用户可以在浏览器内使用。", "默认列出十条结果。"]
            if legacy:
                reply["constraints"] = ["首版不新增在线预约、提交纠错反馈。"]
        return reply

    monkeypatch.setattr(models, "mock_reply", provider)
    s = Service(path)
    run = s.create(
        "查找校园开放自习空间，减少白跑",
        RunConfig(
            workflow_mode="full",
            human_funnel=True,
            max_calls=100,
            max_tokens=500000,
        ),
    )
    s.execute(run)
    respond(s, run, option_ids=["OPT-001"], excluded_features=["在线预约"])
    assert s.request(run)["kind"] == "funnel_tradeoff"
    respond(s, run, choice="accept")
    return s, run


def respond(s, run, **value):
    req = s.request(run)
    if "snapshot" in req["payload"]:
        value.setdefault("snapshot", req["payload"]["snapshot"])
    return s.execute(
        run, {"request_id": req["id"], "value": value, "reason": "测试用户核对当前版本"}
    )


def test_review_each_assumption_and_confirm_new_baseline(tmp_path, monkeypatch):
    s, run = boot(tmp_path, monkeypatch)
    original = s.request(run)
    assert original["kind"] == "requirements_confirm" and original["payload"]["review_count"] == 2
    prior = s.store.board(run)
    calls = s.store.call_log(run)
    respond(s, run, action="review_assumptions")
    first = s.request(run)
    assert first["payload"]["step"] == 1
    with pytest.raises(ValueError, match="更新"):
        respond(s, run, action="confirm", ref="SPEC-2")
    s.execute(run, chat=(first["id"], "确认"))
    s = Service(tmp_path)
    req = s.request(run)
    assert req["payload"]["step"] == 2 and req["payload"]["total"] == 2
    with pytest.raises(ValueError, match="不匹配"):
        s.execute(run, chat_answer(first, "确认", [], None))
    for text in ("首版提供在线预约", "不提供其他功能但新增在线预约", "启用提交纠错反馈"):
        with pytest.raises(ValueError, match="非首版"):
            respond(s, run, action="edit", ref="SPEC-2", statement=text)
    s.execute(run, chat=(req["id"], "修改为 默认列出二十条结果。"))
    req = s.request(run)
    assert req["kind"] == "requirements_confirm" and not req["payload"]["approval_blocked"]
    board = s.store.board(run)
    spec = board.engineering.requirements
    assert spec.assumptions == ["用户可以在浏览器内使用。", "默认列出二十条结果。"]
    assert s.store.call_log(run) == calls
    assert spec.requirements == prior.engineering.requirements.requirements
    assert funnel.features(funnel.state(board)) == funnel.features(funnel.state(prior))
    assert board.shortlist == prior.shortlist
    assert not board.engineering.requirements_approval
    traceability.verify_baseline_trace(board)
    reviewed = [d for d in board.decisions if d.kind == "funnel_assumption"]
    assert [d.value["action"] for d in reviewed] == ["confirm", "edit"]
    assert reviewed[1].value["original"] == "默认列出十条结果。"
    assert all(d.id in spec.decision_context.decision_ids for d in reviewed)
    with pytest.raises(ValueError, match="当前规格"):
        respond(s, run, approve=True, snapshot=original["payload"]["snapshot"])
    row = respond(s, run, approve=True)
    assert row["stage"] == "plan_confirm", row
    assert s.store.board(run).engineering.requirements_approval == fingerprint(spec)


def test_recover_saved_negated_list_without_new_generation(tmp_path, monkeypatch):
    real = funnel.validate_spec

    def legacy_bug(board, spec, **kwargs):
        if spec.constraints:
            raise ValueError("约束 引入非首版功能 在线预约")
        return real(board, spec, **kwargs)

    monkeypatch.setattr(funnel, "validate_spec", legacy_bug)
    s, run = boot(tmp_path, monkeypatch, legacy=True)
    assert s.can_recover_requirements(s.store.run(run), s.store.board(run))
    monkeypatch.setattr(funnel, "validate_spec", real)
    calls = s.store.call_log(run)
    s.execute(run)
    for i in (1, 2):
        assert s.request(run)["kind"] == "funnel_assumption"
        respond(s, run, action="confirm", ref=f"SPEC-{i}")
    assert s.request(run)["kind"] == "requirements_confirm"
    assert s.store.call_log(run) == calls
    assert respond(s, run, approve=True)["stage"] == "plan_confirm"


def test_critical_facts_review_only_selected_option(tmp_path, monkeypatch):
    s, run = boot(tmp_path, monkeypatch, critical=True)
    req = s.request(run)
    assert req["kind"] == "proposal_confirm" and req["payload"]["review_count"]
    respond(s, run, action="review_assumptions")
    current = s.request(run)
    assert current["payload"]["needs_evidence"]
    ref = current["payload"]["ref"]
    with pytest.raises(ValueError, match="来源"):
        respond(s, run, action="confirm", ref=ref)
    row = respond(
        s,
        run,
        action="edit",
        ref=ref,
        statement="平台允许读取公开的开放时间。",
        source="平台书面授权",
        excerpt="允许通过公开接口读取空间开放时间。",
    )
    assert s.request(run) and s.request(run)["kind"] == "requirements_confirm", row
    assert s.request(run)["payload"]["document"]["decision_context"]["execution_status"] == "ready"
    board = s.store.board(run)
    assert board.shortlist == ["OPT-001"] and board.deliberation.funnel_state.scope_frozen
    assert len([d for d in board.decisions if d.kind == "select"]) == 1
    assert len([d for d in board.decisions if d.kind == "funnel_tradeoff"]) == 1
    assert respond(s, run, approve=True)["stage"] == "plan_confirm"


def test_resume_conditional_for_evidence(tmp_path, monkeypatch):
    s, run = boot(tmp_path, monkeypatch, critical=True)
    respond(s, run, approve=True, risk_ack=True)
    assert s.request(run)["kind"] == "requirements_confirm"
    row = respond(s, run, approve=True)
    assert s.can_reopen_conditional(row, s.store.board(run))
    s = Service(tmp_path)
    calls = s.store.call_log(run)
    s.execute(run)
    req = s.request(run)
    assert req["kind"] == "funnel_assumption" and s.store.call_log(run) == calls
    s.execute(run, chat=(req["id"], "确认；接口授权书；允许公开读取空间开放时间。"))
    assert s.request(run)["kind"] == "requirements_confirm"
    assert not s.store.board(run).engineering.requirements_approval
    assert respond(s, run, approve=True)["stage"] == "plan_confirm"


def test_workbench_review_and_approve(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    s, run = boot(tmp_path, monkeypatch)
    monkeypatch.setenv("SE_AGENTS_DATA_DIR", str(tmp_path))
    app = AppTest.from_file(
        str(Path(__file__).parents[1] / "integration/app.py"), default_timeout=45
    )
    app.session_state["task_selection"] = run
    app.run()

    def click(label):
        assert not app.exception
        next(b for b in app.button if b.label == label).click().run()
        app.session_state["work"].result(timeout=45)
        app.run()
        assert not app.exception

    click("逐条核对待验证假设（2 项）")
    click("确认本条并继续")
    next(t for t in app.text_area if t.label == "当前假设，可直接修改").set_value(
        "默认列出五条结果。"
    )
    click("确认本条并继续")
    assert s.request(run)["kind"] == "requirements_confirm"
    assert s.store.board(run).engineering.requirements.assumptions[-1] == "默认列出五条结果。"
    click("确认需求规格并继续")
    assert s.request(run)["kind"] == "plan_confirm"
    assert s.store.board(run).engineering.design.assumptions[-1] == "默认列出五条结果。"
