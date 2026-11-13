"""The one place that knows how Windows reaches into WSL.

Distro and user come from REMINDER_WSL_DISTRO / REMINDER_WSL_USER so a rename
only needs an environment change. Off Windows the command runs as-is.
"""
from __future__ import annotations

import os
from pathlib import Path

DEFAULT_DISTRO = 'Ubuntu'
DEFAULT_USER = 'karl'


def distro() -> str:
    return os.environ.get('REMINDER_WSL_DISTRO') or DEFAULT_DISTRO


def user() -> str:
    return os.environ.get('REMINDER_WSL_USER') or DEFAULT_USER


def on_windows() -> bool:
    return os.name == 'nt'


def command(argv) -> list[str]:
    """Run argv inside WSL when on Windows, directly elsewhere."""
    argv = [str(part) for part in argv]
    if not on_windows():
        return argv
    return ['wsl.exe', '-d', distro(), '-u', user(), '--exec', *argv]


def shell(script: str) -> list[str]:
    """Run a bash login-shell script (PATH from ~/.profile) inside WSL."""
    return command(['bash', '-lc', script])


def home(override_env: str | None = None) -> Path:
    """The WSL user's home as seen from Windows (\\\\wsl.localhost\\...)."""
    if override_env and os.environ.get(override_env):
        return Path(os.environ[override_env])
    return Path(rf'\\wsl.localhost\{distro()}\home\{user()}')
