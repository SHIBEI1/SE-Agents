"""Evidence for the two separate execution paths. Never mutate task state."""
import re


def delivery_evidence(board):
    eng = board.engineering
    build = board.project_build
    result = board.project_result
    files = result.files if result else {}
    acceptance = result.acceptance if result else None
    links, gaps = {}, []
    if eng and eng.plan and eng.design:
        for task in eng.plan.tasks:
            paths = [p for p in task.deliverables if p in files]
            links[task.id] = dict(
                requirements=task.requirement_ids, modules=task.module_ids,
                dependencies=task.depends_on, expected=task.deliverables,
                generated={p: files[p] for p in paths},
                cases=[case.id for case in task.test_cases],
                task_output=bool(eng.tasks.get(task.id) and eng.tasks[task.id].output),
                status=eng.tasks[task.id].status if task.id in eng.tasks else "unstarted",
            )
            if result and task.kind in {"code", "test"}:
                for name in task.deliverables:
                    if re.fullmatch(r"[\w./-]+\.(?:[cm]?js|html?|py|css|tsx?|vue)", name) and name not in paths:
                        gaps.append(f"{task.id} 缺少计划文件 {name}")
        if result:
            mapped = {module for row in links.values() if row["generated"] for module in row["modules"]}
            for interface in eng.design.interfaces:
                endpoints = {interface.source_module, interface.target_module} - {None}
                if not endpoints <= mapped:
                    gaps.append(f"{interface.id} 接口所属模块缺少可追溯的交付文件")
    runtime = acceptance.status if acceptance else "not_run"
    if runtime == "passed":
        smoke = acceptance.browser_smoke
        if not acceptance.test_metrics.get("passed") or (
            smoke.get("status") != "passed" and smoke.get("reason") != "纯 API 项目"
        ):
            runtime = "unverified"
    return dict(origin=build.model_dump() if build else None,
                orchestrated=bool(eng and eng.plan_approval and eng.tasks),
                tasks=links, files_written=bool(files), deviations=gaps, runtime=runtime,
                delivery_checks_passed=bool(result and not result.review_notes and not gaps and runtime == "passed"),
                acceptance=acceptance.model_dump() if acceptance else None)
