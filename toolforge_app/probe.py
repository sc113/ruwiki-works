"""Локальная проверка непрерывного процесса без импорта приложения и подключения к ToolsDB."""

import sys
import time
from pathlib import Path
from tempfile import gettempdir

MAX_AGE = 300


def heartbeat_path(component):
    if component not in ("executor", "monitor"):
        raise ValueError("Unknown worker")
    return Path(gettempdir()) / ("ruwiki-works-" + component + ".heartbeat")


def alive(component):
    try:
        age = time.time() - heartbeat_path(component).stat().st_mtime
    except OSError:
        return False
    return 0 <= age < MAX_AGE


if __name__ == "__main__":
    raise SystemExit(0 if alive(sys.argv[1]) else 1)
