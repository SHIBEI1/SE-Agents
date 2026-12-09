"""让 pytest 能从源代码运行工作台和三个作业。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for directory in (ROOT, ROOT / "assignment-1", ROOT / "assignment-2" / "src", ROOT / "assignment-3"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
