"""Read and replace a local bookstore snapshot."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile


def load(path: Path) -> dict:
    if not path.exists():
        return {"books": {}, "orders": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, snapshot: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False, mode="w",
                                encoding="utf-8") as stream:
            temporary = Path(stream.name)
            json.dump(snapshot, stream, ensure_ascii=False, indent=2)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

