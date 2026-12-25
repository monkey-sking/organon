"""Bootstrap local `src/` on `sys.path` for zero-env `unittest discover` runs."""

import pathlib
import sys

_SRC = str(pathlib.Path(__file__).resolve().parents[1] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)
