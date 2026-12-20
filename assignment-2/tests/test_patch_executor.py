import shutil
from pathlib import Path

import pytest
from orchestrator import agent_executor
from orchestrator.engine import Orchestrator
from orchestrator.plan import PlanError, load_plan
from orchestrator.source_checks import validate_syntax


@pytest.mark.parametrize("find", ["old", "x", "absent"])
def test_retry(tmp_path, monkeypatch, find):
    plan = load_plan(Path(__file__).parent / "fixtures/todo-plan.json")
    engine = Orchestrator(plan, tmp_path / "task.db")
    task = next(t for t in plan["tasks"] if t["id"] == "T-001")
    responses = iter([{"files": {"index.html": "xxold"}},
                      {"patches": [{"path": "index.html", "find": find, "replace": "new"}]}])
    monkeypatch.setattr(agent_executor, "request_json", lambda *a, **k: (next(responses), ""))
    first = agent_executor.execute_agent(engine, task, tmp_path)
    engine.reject(task["id"], "human", "修复")
    engine.retry(task["id"])
    if find == "old":
        second = agent_executor.execute_agent(engine, task, tmp_path)
        assert (second.parent / "index.html").read_bytes() == b"xxnew"
    else:
        with pytest.raises(PlanError, match="唯一匹配"):
            agent_executor.execute_agent(engine, task, tmp_path)
        assert not (first.parent.parent / "attempt-2/index.html").exists()
    assert (first.parent / "index.html").read_bytes() == b"xxold"


@pytest.mark.skipif(not shutil.which("node"), reason="缺少 Node.js")
@pytest.mark.parametrize("path", ["app.js", "app.mjs", "index.html"])
def test_js(path):
    with pytest.raises(PlanError, match="JavaScript"):
        validate_syntax(path, "<script>const =</script>" if path.endswith("html") else "const =")
