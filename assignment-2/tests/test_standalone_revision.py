"""Exercise the standalone dashboard without sending any model requests."""
import hashlib
import json
import threading
import time
from http.server import ThreadingHTTPServer
from urllib.parse import urlencode
from urllib.request import urlopen

from orchestrator import agent_executor, dashboard, verification
from orchestrator.engine import Orchestrator, TaskStatus


def test_retest_preview_confirmation_and_trial(tmp_path, monkeypatch):
    monkeypatch.setattr(verification, "check", lambda *_: {"errors": []})
    plan = {
        "plan_id": "P", "confirmed_by": "test", "specification": "local demo",
        "requirement_ids": ["R-1"],
        "tasks": [{"id": "H", "name": "review", "type": "human", "depends_on": [],
                   "requirements": ["R-1"], "outputs": ["report.md"], "acceptance": ["check"]}],
    }
    source, db = tmp_path / "plan.json", tmp_path / "run.sqlite"
    source.write_text(json.dumps(plan), encoding="utf8")
    engine = Orchestrator(plan, db)
    engine.start("H")
    engine.submit_result("H", "fixture")
    engine.accept("H", "tester", "fixture review")
    task = {**plan["tasks"][0], "type": "code", "id": "C", "outputs": ["index.html"]}
    revised = {**plan, "tasks": [task, {**plan["tasks"][0], "depends_on": ["C"]}]}
    monkeypatch.setattr(dashboard, "request_json", lambda prompt: revised)
    calls = []

    def generate(prompt, *, capture):
        calls.append(json.loads(prompt.split("\n", 1)[1])["approved_change_request"])
        return {"files": {"index.html": "demo"}}, "{}"

    monkeypatch.setattr(agent_executor, "request_json", generate)
    with ThreadingHTTPServer(("127.0.0.1", 0), None) as server:
        port = server.server_port
        url = f"http://127.0.0.1:{port}/"

        def bind(address, handler):
            server.RequestHandlerClass = handler
            return server

        monkeypatch.setattr(dashboard, "ThreadingHTTPServer", bind)
        worker = threading.Thread(target=dashboard.serve, args=(source, db, port), daemon=True)
        worker.start()

        def page(**fields):
            data = urlencode(fields).encode() if fields else None
            with urlopen(url, data, timeout=5) as response:
                return response.read().decode()

        def wait_for(label):
            for _ in range(80):
                text = page()
                if label in text:
                    return
                time.sleep(0.05)
            raise AssertionError(text[:2000])

        try:
            assert "操作已保存" in page(action="retest", task="H", verdict="untested")
            page(action="generate-revision", task="H", note="new page")
            wait_for("新版计划草案已生成")
            draft = next(tmp_path.glob("run-revision-*.json"))
            digest = hashlib.sha256(draft.read_bytes()).hexdigest()
            assert "重新预览" in page(action="confirm-revision", revision=draft.name, digest="bad")
            assert "新版计划已确认" in page(action="confirm-revision", revision=draft.name, digest=digest)
            for _ in range(2):
                page(action="trial-revision", revision=draft.name, digest=digest)
                wait_for("试跑结束")
            assert calls == ["new page"]
            assert next(tmp_path.glob("*.artifacts/preview/index.html")).read_text() == "demo"
            assert engine.records["H"].status == TaskStatus.DONE
            draft.write_bytes(draft.read_bytes() + b" ")
            assert "请先预览" in page(action="trial-revision", revision=draft.name, digest=digest)
        finally:
            server.shutdown()
            worker.join(timeout=3)
