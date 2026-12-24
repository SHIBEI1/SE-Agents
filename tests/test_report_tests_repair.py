"""回归：真实 API 运行暴露的两个代码缺陷。

1. repair 分支的自动补测只认空格分隔的英文 Given/When/Then，模型用中文逗号时补不上测试；
2. 缓存命中不做业务校验，不合格的 report_tests 结果被 --resume 反复复用，无法自愈。
"""

import json
from types import SimpleNamespace

from assignment3 import technical
from assignment3.technical import (
    Assumption,
    Chapter,
    Chapters,
    Delivery,
    Requirement,
    Review,
    Scope,
    split_acceptance,
)
from assignment3.technical import (
    TestCase as DeliveryCase,
)

from integration.models import ModelRunner
from integration.planning import SpecRequirement
from integration.schemas import RunConfig
from integration.service import Service


def test_split_acceptance_accepts_english_and_chinese_punctuation():
    assert split_acceptance("Given 已登录用户 When 提交订单 Then 订单状态变为已提交") == (
        "已登录用户", "提交订单", "订单状态变为已提交",
    )
    assert split_acceptance("Given 已登录用户，When 提交订单，Then 订单状态变为已提交") == (
        "已登录用户", "提交订单", "订单状态变为已提交",
    )
    assert split_acceptance("Given: 已登录用户; When: 提交订单; Then: 订单状态变为已提交。") == (
        "已登录用户", "提交订单", "订单状态变为已提交",
    )
    assert split_acceptance("给定 已登录用户；当 提交订单；则 订单状态变为已提交") == (
        "已登录用户", "提交订单", "订单状态变为已提交",
    )
    # 「当前」里的「当」不得被当成中文 When 标签，干扰英文关键字切分。
    assert split_acceptance("Given 当前题目已显示，When 用户提交答案，Then 系统显示判定反馈") == (
        "当前题目已显示", "用户提交答案", "系统显示判定反馈",
    )
    assert split_acceptance("Given 当 A，When B，Then C") == ("当 A", "B", "C")


def test_split_acceptance_never_infers_missing_outcomes():
    assert split_acceptance("操作完成后订单状态和账单保持一致。") is None
    assert split_acceptance("Given 已登录用户，When 提交订单") is None
    assert split_acceptance("Given A Then C When B") is None
    assert split_acceptance("前言 Given A When B Then C") is None
    assert split_acceptance("Given A，When B，Then C，Given D") is None
    assert split_acceptance("Given A，When B，Then") is None


class StubStore:
    def set_stage(self, *args, **kwargs):
        pass


class StubModel:
    def __init__(self, delivery, requirements):
        self.store = StubStore()
        self.config = SimpleNamespace(model="stub", max_scope_repairs=3)
        self.run_id = "stub-run"
        self.delivery = delivery
        self.requirements = requirements
        self.cache_validators = []

    def run(self, phase, role, payload, schema, validate=None, *, cache_validate=None, **kwargs):
        if cache_validate:
            self.cache_validators.append(phase)
        prose = "前台员工提交餐品，服务端校验库存并保存订单。失败时应允许重试并避免重复写入。" * 7
        if phase == "report_scope":
            return Scope(
                sections={key: prose for key in technical.SCOPE},
                assumptions=[Assumption(topic="支付", recommendation="人工确认收款",
                                        rationale="降低外部依赖", verify="确认收银流程",
                                        alternative="二期接入聚合支付")],
                requirements=self.requirements,
            )
        if phase == "report_architecture":
            return Chapter(content=prose)
        if phase == "report_delivery":
            return Chapters(sections={key: prose for key in technical.DELIVERY})
        if phase == "report_tests":
            return self.delivery
        if phase == "report_review":
            return Review(findings=[])
        raise AssertionError(f"unexpected phase {phase}")


def test_repair_restores_test_for_chinese_acceptance(monkeypatch):
    """复现真实运行：ID 少一位 + 中文逗号验收文本，repair 应自动补齐正确的需求 ID。"""
    acceptance = "Given 已登录用户，When 提交订单，Then 订单状态变为已提交"
    row = Requirement(id="Fca5491b54d", priority="必须", actor="前台员工",
                      behavior="提交订单后更新订单状态。", acceptance=acceptance)
    baseline = [SpecRequirement(id=row.id, priority="Must", description=row.behavior,
                                acceptance=row.acceptance)]
    # 模型把需求 ID 少写一位，这条测试引用会被 repair 清掉，再由验收文本补测。
    delivery = Delivery(tests=[DeliveryCase(requirements=["Fca5491b54"], scenario="错误引用",
                                       action="提交订单", expected="订单状态变为已提交")])
    board = SimpleNamespace(
        idea="校园快递取件助手",
        engineering=SimpleNamespace(requirements=SimpleNamespace(requirements=baseline)),
        deliberation=SimpleNamespace(selected_tier="deliberated", trace=SimpleNamespace(links=[])),
    )
    state = SimpleNamespace(repairs=[], baseline=SimpleNamespace(required_features=[]),
                            user_preferences=[])
    monkeypatch.setattr(technical, "context", lambda _: {"用户原始想法": board.idea})
    monkeypatch.setattr(technical, "approved_rulings", lambda _: {})
    monkeypatch.setattr(technical.funnel, "state", lambda _: state)
    monkeypatch.setattr(technical.funnel, "clean_text", lambda _, text: text)
    monkeypatch.setattr(technical.funnel, "restricted", lambda *args: False)
    monkeypatch.setattr(technical.scope_repair, "report_sections", lambda *args, **kwargs: None)
    model = StubModel(delivery, [row])
    report, _ = technical.build_report(model, board)

    assert {case.requirements[0] for case in delivery.tests} == {row.id}
    assert delivery.tests[0].scenario == "已登录用户"
    assert delivery.tests[0].action == "提交订单"
    assert delivery.tests[0].expected == "订单状态变为已提交"
    assert {"stage": "report_tests", "action": "restore_signed"} in state.repairs
    assert model.cache_validators == ["report_tests"]
    assert [case.acceptance_id for case in report.test_cases] == ["AC-" + row.id]


def test_cache_validate_invalidates_stale_result(tmp_path, monkeypatch):
    service = Service(tmp_path)
    config = RunConfig()
    run_id = service.create("缓存自愈验证", config)
    service.store.begin(run_id)
    payload = {"需求": ["R01"]}
    stale = {"tests": [{"requirements": ["R01"], "scenario": "旧场景",
                        "action": "旧操作", "expected": "旧预期"}]}
    fresh = {"tests": [{"requirements": ["R01"], "scenario": "新场景",
                        "action": "新操作", "expected": "新预期"}]}
    monkeypatch.setattr("integration.models.mock_reply", lambda *args: stale)
    ModelRunner(service.store, run_id, config).run("report_tests", "user", payload, Delivery)
    task = service.store.call_log(run_id)[0]["task"]
    assert json.loads(service.store.cached(run_id, task)) == stale

    seen = []

    def cache_validate(part):
        seen.append(part.tests[0].expected)
        if part.tests[0].expected == "旧预期":
            raise ValueError("以下必须需求缺少测试：Fca5491b54d")

    monkeypatch.setattr("integration.models.mock_reply", lambda *args: fresh)
    resumed = ModelRunner(service.store, run_id, config, resuming=True)
    result = resumed.run("report_tests", "user", payload, Delivery,
                         cache_validate=cache_validate)
    assert result.tests[0].expected == "新预期"
    assert seen == ["旧预期"]
    assert json.loads(service.store.cached(run_id, task)) == fresh
    kinds = [row["kind"] for row in service.store.activities(run_id)]
    assert "cache_invalidated" in kinds
    # 第三次命中合格缓存，不再消耗模型调用。
    calls = len(service.store.call_log(run_id))
    assert resumed.run("report_tests", "user", payload, Delivery,
                       cache_validate=cache_validate).tests[0].expected == "新预期"
    assert seen == ["旧预期", "新预期"]
    assert len(service.store.call_log(run_id)) == calls
