"""让 pytest 能从源代码运行工作台和三个核心模块。"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIRECTORIES = (ROOT, ROOT / "assignment-1", ROOT / "assignment-2" / "src", ROOT / "assignment-3")
for directory in DIRECTORIES:
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
# 子进程用例（如 Windows 文件锁）不会继承 pytest 的 sys.path，需要显式下发源码路径。
existing = [item for item in os.environ.get("PYTHONPATH", "").split(os.pathsep) if item]
os.environ["PYTHONPATH"] = os.pathsep.join(
    dict.fromkeys([*(str(directory) for directory in DIRECTORIES), *existing])
)
