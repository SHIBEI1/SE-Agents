"""让 pytest 能找到 assignment1 / assignment3 / integration 三个包。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for directory in (str(ROOT), str(ROOT / "assignment-1"), str(ROOT / "assignment-3")):
    if directory not in sys.path:
        sys.path.insert(0, directory)
