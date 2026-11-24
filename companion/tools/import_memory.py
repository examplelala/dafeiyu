"""CLI wrapper: import local notes into the fish's long-term memory.

Run from the repository root:

    python -m companion.tools.import_memory --source <path> --dry-run
    python -m companion.tools.import_memory --source <path> --apply
"""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from companion.memory_import import main  # noqa: E402


if __name__ == '__main__':
    raise SystemExit(main())
