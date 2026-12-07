"""Local execution dashboard."""
import argparse
import html
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, urlencode

from .engine import Orchestrator, TaskStatus
from .executor import execute
from .agent_executor import execute_agent
from .plan import load_plan, PlanError


def serve(plan_path, db_path, port=8510):
    plan = load_plan(plan_path)
    db_path = Path(db_path).resolve()
    engine = Orchestrator(plan, db_path, recover_running=True)
    artifacts = db_path.parent / (db_path.name + ".artifacts")

    operation_lock = Lock()
    execution_lock = Lock()
    execution_notes: list[str] = []

    def background_run(runner, task):
        try:
            runner(engine, task, artifacts)
        except (PlanError, OSError) as exc:
            execution_notes.append(f"{task['id']}：{exc}")
        except Exception as exc:  # noqa: BLE001 - failure must be visible in the board
            execution_notes.append(f"{task['id']}：执行器异常 {type(exc).__name__}: {exc}")
            try:
                record = engine.records[task["id"]]
                if record.status == TaskStatus.RUNNING:
                    engine.fail(task["id"], f"执行器异常：{exc}")
            except Exception:
                pass
        finally:
            del execution_notes[:-5]
            execution_lock.release()
    class Handler(BaseHTTPRequestHandler):
        def page(self, message=""):
            rows = []
            statuses = {"ready": "可执行", "blocked": "等待依赖", "running": "执行中",
                        "awaiting_acceptance": "待验收", "done": "已完成",
                        "failed": "失败或退回", "paused": "已暂停"}
            labels = {"agent-run": "开始执行", "run": "运行示例", "accept": "验收通过",
                      "reject": "退回修改", "retry": "准备重试", "resume": "恢复任务",
                      "pause": "暂停", "start": "开始人工任务", "submit": "提交人工结果"}
            for task in plan["tasks"]:
                record = engine.records[task["id"]]
                acceptance = "<br><small>验收：" + html.escape(
                    "；".join(task.get("acceptance", []))
                ) + "</small>"
                fields = [task["id"], task["name"], ", ".join(task["depends_on"]),
                          statuses[record.status.value], str(record.attempts),
                          record.result or ""]
                cells = "".join("<td>" + html.escape(value) + "</td>" for value in fields)
                cells = cells.replace(
                    "<td>" + html.escape(task["name"]) + "</td>",
                    "<td>" + html.escape(task["name"]) + acceptance + "</td>",
                    1,
                )
                if task["type"] == "human" and record.status.value == "ready":
                    actions = ["start", "pause"]
                elif task["type"] == "human" and record.status.value == "running":
                    actions = ["submit", "pause"]
                else:
                    actions = {
                        "ready": ["agent-run"],
                        "running": ["pause"],
                        "awaiting_acceptance": ["accept", "reject"],
                        "failed": ["retry"],
                        "paused": ["resume"],
                    }.get(record.status.value, [])
                if record.status.value in {"ready", "blocked", "failed"} and "pause" not in actions:
                    actions.append("pause")
                buttons = "".join(f'<button name="action" value="{action}">{labels[action]}</button>'
                                  for action in actions)
                inputs = ""
                if any(action in {"accept", "reject", "resume"} for action in actions):
                    inputs += '<input name="reviewer" placeholder="你的姓名">'
                if any(action in {"accept", "reject", "submit", "pause"} for action in actions):
                    inputs += ('<details><summary>验收证据 / 操作原因</summary>'
                               '<textarea name="note" placeholder="验收说明、人工结果或暂停原因"></textarea></details>')
                form = f'<form method="post"><input type="hidden" name="task" value="{html.escape(task["id"], quote=True)}">{inputs}{buttons}</form>'
                if record.status.value == "blocked":
                    form = '<span class="muted">前置任务验收通过后自动解锁</span>'
                rows.append("<tr>" + cells + "<td>" + form + "</td></tr>")
            body = """<!doctype html><html lang="zh-CN" translate="no"><meta charset="utf-8"><meta name="google" content="notranslate"><meta name="viewport" content="width=device-width,initial-scale=1"><title>作业二执行看板</title>
            <style>body{font:16px sans-serif;background:#f4f6fa;color:#182536;padding:32px}
            table{width:100%;border-collapse:collapse;background:white}td,th{padding:12px;border-bottom:1px solid #ddd;text-align:left}
            input{padding:8px;max-width:150px}button{padding:8px;margin:4px;cursor:pointer}
            td{overflow-wrap:break-word;vertical-align:top}h1{font-size:28px}
body{font-family:"Segoe UI","Microsoft YaHei",sans-serif;margin:0;padding:24px}
table{table-layout:fixed;border-radius:12px}th{font-size:13px;color:#59677a}
td:first-child,th:first-child{width:70px;white-space:nowrap}
td:nth-child(2),th:nth-child(2){width:25%}
td:nth-child(4),th:nth-child(4){width:95px;white-space:nowrap}
td:nth-child(5),th:nth-child(5){width:65px}
td:nth-child(6){font-size:12px;overflow-wrap:anywhere}
td:last-child,th:last-child{width:230px}
button{background:#255bd7;color:white;border:0;border-radius:6px}
input,textarea{box-sizing:border-box;border:1px solid #cbd3df;border-radius:6px;width:100%;max-width:none}
details{font-size:12px;margin:8px 0;color:#59677a}textarea{padding:8px;min-height:70px}
.muted{font-size:13px;color:#7b8797}</style><h1>任务执行看板</h1>
            <p>先执行可执行的任务，查看产物并验收。后续任务将在依赖通过后自动解锁。</p>"""
            body += "<p>" + html.escape(message) + "</p>"
            if execution_notes:
                body += "<p><strong>最近执行提示：</strong>" + html.escape(
                    "；".join(execution_notes)
                ) + "</p>"
            body += "<table><tr><th>任务</th><th>名称</th><th>依赖</th><th>状态</th><th>尝试次数</th><th>结果</th><th>操作</th></tr>"
            body += "".join(rows) + "</table>"
            if execution_lock.locked():
                body += """<script>setTimeout(function(){if(!document.querySelector('input:focus,textarea:focus'))location.replace('/');},5000)</script>"""
            encoded = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def do_GET(self):
            message = parse_qs(urlsplit(self.path).query).get("message", [""])[0]
            self.page(message)

        def redirect(self, message):
            self.send_response(303)
            self.send_header("Location", "/?" + urlencode({"message": message}))
            self.end_headers()

        def do_POST(self):
            if not operation_lock.acquire(blocking=False):
                self.redirect("正在保存其他操作，请稍后再试")
                return
            try:
                self.perform_action()
            finally:
                operation_lock.release()

        def perform_action(self):
            # Reject browser cross-origin form submissions to the local service.
            # Both 127.0.0.1 and localhost are accepted because either is normal
            # for a local demo; the port still has to match this server.
            allowed_hosts = {
                f"127.0.0.1:{port}",
                f"localhost:{port}",
                f"[::1]:{port}",
            }
            origin = self.headers.get("Origin")
            origin_ok = origin is None or any(
                origin == f"http://{host}" for host in allowed_hosts
            )
            if self.headers.get("Host") not in allowed_hosts or not origin_ok:
                self.send_error(403)
                return
            length = int(self.headers.get("Content-Length", "0"))
            if length > 16384:
                self.send_error(413)
                return
            values = parse_qs(self.rfile.read(length).decode("utf-8"))
            def value(name):
                return values.get(name, [""])[0]
            task_id, action = value("task"), value("action")
            try:
                if action in {"run", "agent-run"}:
                    task = next(item for item in plan["tasks"] if item["id"] == task_id)
                    if task["type"] == "human":
                        raise PlanError("人工任务应使用开始人工任务/提交人工结果")
                    runner = execute_agent if action == "agent-run" else execute
                    if not execution_lock.acquire(blocking=False):
                        self.redirect("已有任务正在执行，当前操作未提交")
                        return
                    try:
                        Thread(target=background_run, args=(runner, task), daemon=True).start()
                    except Exception:
                        execution_lock.release()
                        raise
                    self.redirect("任务已在后台启动，页面会自动更新")
                    return
                elif action == "start":
                    task = next(item for item in plan["tasks"] if item["id"] == task_id)
                    if task["type"] != "human":
                        raise PlanError("非人工任务请使用执行 Agent")
                    engine.start(task_id)
                elif action == "submit":
                    task = next(item for item in plan["tasks"] if item["id"] == task_id)
                    if task["type"] != "human":
                        raise PlanError("只有人工任务可以提交人工结果")
                    engine.submit_result(task_id, value("note"))
                elif action == "accept":
                    engine.accept(task_id, value("reviewer"), value("note"))
                elif action == "reject":
                    engine.reject(task_id, value("reviewer"), value("note"))
                elif action == "pause":
                    engine.pause(task_id, value("note"))
                elif action == "resume":
                    engine.resume(task_id, value("reviewer"))
                elif action == "retry":
                    engine.retry(task_id)
                else:
                    raise PlanError("未知操作")
                self.redirect("操作已保存")
            except (PlanError, OSError, StopIteration, sqlite3.Error) as exc:
                self.redirect(str(exc))

    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", default="task-plan-v0.1.yaml")
    parser.add_argument("--db", default="data/orchestration.sqlite3")
    parser.add_argument("--port", type=int, default=8510)
    args = parser.parse_args()
    serve(args.plan, args.db, args.port)





