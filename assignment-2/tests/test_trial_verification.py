from types import SimpleNamespace

import pytest
from orchestrator import verification as v
from orchestrator.plan import PlanError


@pytest.mark.parametrize("passes", [True, False])
def test_repair_rechecks_without_overwriting_original(tmp_path, monkeypatch, passes):
    preview = tmp_path / "preview"
    preview.mkdir()
    (preview / "index.html").write_text("broken")
    (preview / "test.js").write_text("frozen")
    tasks = [{"type": "code", "outputs": ["index.html"]},
             {"type": "test", "outputs": ["test.js"]}]
    engine = SimpleNamespace(plan={"tasks": tasks}, specification="demo")
    calls = []

    def check(files, scenario):
        assert files["test.js"] == "frozen"
        calls.append(files["index.html"])
        return {"errors": [] if passes and len(calls) > 1 else ["broken"]}

    def repair(files, errors, specification):
        assert set(files) == {"index.html"}
        return {"index.html": "fixed"}

    monkeypatch.setattr(v, "assemble_trial", lambda *_: preview)
    monkeypatch.setattr(v, "check", check)
    monkeypatch.setattr(v, "repair", repair)
    if passes:
        assert "通过" in v.verify_trial(engine, tmp_path)
        assert calls == ["broken", "fixed"]
    else:
        with pytest.raises(PlanError, match="两轮"):
            v.verify_trial(engine, tmp_path)
        assert len(calls) == 3
    assert (preview / "index.html").read_text() == "broken"
