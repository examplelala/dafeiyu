#!/usr/bin/env python3
"""Run a single MCP HTTP call inside WSL.

When the workbench runs on Windows, WSL-bound ``127.0.0.1`` services are not
guaranteed to be reachable through localhost forwarding. This bridge is spawned
inside WSL and keeps the HTTP logic identical to the direct path.
"""
import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve()
for _root in (_HERE.parents[1], _HERE.parents[2]):
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))

from reminder_core.mcp_client import _call_direct  # noqa: E402


def main():
    request = json.load(sys.stdin)
    payload = _call_direct(
        request['endpoint'], request['name'], request.get('arguments') or {},
        float(request.get('timeout') or 25))
    json.dump(payload, sys.stdout, ensure_ascii=False)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
