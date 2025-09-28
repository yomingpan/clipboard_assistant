"""Entry point shim that loads the application from src/clipboard_assistant."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

try:
    import yaml  # noqa: F401
except ModuleNotFoundError as exc:
    print('PyYAML is required. Install dependencies with "pip install -r requirements.txt".')
    raise SystemExit(1) from exc

from clipboard_assistant import main

if __name__ == "__main__":
    main()
