import base64
import re
from xml.etree import ElementTree

import streamlit as st
from assignment3.observability.charts import debate_chart, render_chart, score_chart, task_dag

from integration.planning import Engineering, timeline_svg
from integration.schemas import DIMENSIONS, Blackboard, Deliberation, DiscussionEvent, Scorecard


def test_empty_charts():
    board = Blackboard(idea="test")
    assert "暂无" in score_chart(board) and "暂无" in debate_chart(board)
    assert "尚未" in task_dag(Engineering()) and timeline_svg(Engineering()) == ""


def test_single_option_max_disagreement_and_version_links():
    board = Blackboard(idea="test", deliberation=Deliberation())
    for role, rating in [("pm", 5), ("tech", 1)]:
        board.scores[role] = Scorecard(
            assessments=[
                dict(
                    option_id="O1",
                    option_version=2,
                    scores={**dict.fromkeys(DIMENSIONS, 3), "risk": rating},
                    reasons=dict.fromkeys(DIMENSIONS, "依据"),
                    stance="support",
                    rationale="评估",
                )
            ]
        )
    chart = score_chart(board)
    assert "风险可控性，相差 4 分" in chart and "产品经理 5" in chart and "--se-" in chart
    board.deliberation.events.append(
        DiscussionEvent(
            id="E1",
            author="pm",
            round_id=1,
            type="REVISE",
            relation="revises",
            target_ids=["O1@v1"],
            option_id="O1",
            option_version=2,
            content="<script>bad()</script>",
            rationale="更正",
            created_at=1,
        )
    )
    html = debate_chart(board)
    assert "O1@v1" in html and "O1@v2" in html and "修订" in html
    assert "<script>" not in html and "&lt;script&gt;" in html


def test_task_graph_and_timeline_escape_and_status(monkeypatch):
    def task(key, deps):
        return dict(
            id=key,
            title='<img src=x onerror="bad()">',
            kind="code",
            owner="开发组",
            requirement_ids=["R1"],
            module_ids=["M1"],
            depends_on=deps,
            deliverables=["a.py"],
            done_criteria=["输出 A & B"],
            estimate_hours=2,
            priority="Must",
        )

    eng = Engineering(
        plan=dict(tasks=[task("A", []), task("B", ["A"])], rationale="先后执行"),
        tasks={"A": {"status": "blocked"}, "B": {"status": "pending"}},
    )
    before = eng.model_dump()
    html = task_dag(eng)
    assert 'data-from="A" data-to="B"' in html and 'data-critical="1"' in html
    assert 'data-mode="blocked"' in html and "textContent" in html and "https://" not in html
    svg = timeline_svg(eng)
    ElementTree.fromstring(svg)
    assert 'data-state="blocked"' in svg and "依赖　A" in svg and "开发组" in svg
    for text in (html, svg):
        assert "<img" not in text and "A &amp; B" in text and "阻塞" in text and "--se-" in text
    assert eng.model_dump() == before

    eng.plan.tasks.pop()
    assert task_dag(eng).count("data-task=") == 1
    rendered = []
    monkeypatch.setattr(st, "html", lambda markup, **kwargs: rendered.append(markup))
    for status in ("running", "review", "failed", "blocked", "done"):
        eng.tasks["A"].status = status
        render_chart(timeline_svg(eng))
        encoded = re.search(r'data-se-svg="([^"]+)"', rendered[-1])[1]
        chart = ElementTree.fromstring(base64.b64decode(encoded))
        assert chart.find(f".//*[@data-state='{status}']") is not None
        assert "<img" not in rendered[-1]
