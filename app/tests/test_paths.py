"""Тесты app/paths.py: корень проекта в исходном и packaged-режиме (сборка exe)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def main():
    # исходный режим: корень = каталог проекта, интерпретатор = sys.executable
    check(not paths.is_frozen(), "исходный режим не frozen")
    check(paths.project_root() == ROOT,
          "project_root в исходном режиме == каталог проекта: %s"
          % paths.project_root())
    check(paths.python_executable() == sys.executable,
          "python_executable в исходном режиме == sys.executable")

    # packaged-режим: корень = каталог exe; python из PATH (или "python")
    saved = (getattr(sys, "frozen", None), sys.executable)
    try:
        sys.frozen = True
        sys.executable = str(ROOT / "dist" / "EDTraderAssistant"
                             / "EDTraderAssistant.exe")
        check(paths.is_frozen(), "frozen определяется по sys.frozen")
        check(paths.project_root() == ROOT / "dist" / "EDTraderAssistant",
              "project_root в frozen == каталог exe: %s" % paths.project_root())
        exe = paths.python_executable()
        check(bool(exe), "python_executable в frozen непустой: %r" % exe)
    finally:
        if saved[0] is None:
            del sys.frozen
        else:
            sys.frozen = saved[0]
        sys.executable = saved[1]

    print("OK test_paths: %d checks" % CHECKS)


if __name__ == "__main__":
    main()