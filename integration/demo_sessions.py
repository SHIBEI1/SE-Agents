from __future__ import annotations

import json
import lzma
from pathlib import Path

from integration.storage import Store

DEMO_DATA = Path(__file__).with_name("demo_data")
TABLES = ("runs", "revisions", "activities", "chat_messages", "calls", "task_results")


def load_demo_sessions(store: Store) -> None:
    """Copy the published examples into a local workspace on its first launch."""
    with store.connect(write=True) as db:
        db.execute("CREATE TABLE IF NOT EXISTS workspace_initialization (name TEXT PRIMARY KEY)")
        initialized = db.execute(
            "INSERT OR IGNORE INTO workspace_initialization VALUES ('demo_sessions')"
        ).rowcount
        if not initialized or db.execute("SELECT 1 FROM runs LIMIT 1").fetchone():
            return
        with lzma.open(DEMO_DATA / "sessions.json.xz", "rt", encoding="utf-8") as source:
            snapshot = json.load(source)
        for table in TABLES:
            for row in snapshot[table]:
                if table == "revisions":
                    build = row["board"].get("project_build")
                    if build:
                        build["directory"] = str(DEMO_DATA / build["directory"])
                    row["board"] = json.dumps(row["board"], ensure_ascii=False)
                columns = ", ".join(row)
                parameters = ", ".join(f":{column}" for column in row)
                db.execute(f"INSERT INTO {table} ({columns}) VALUES ({parameters})", row)
