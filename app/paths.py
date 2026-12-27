"""Корень проекта и интерпретатор для subprocess — исходный и упакованный режимы.

В исходном коде корень = parents[1] от app/ (каталог проекта). В packaged-режиме
(PyInstaller, sys.frozen) модули лежат внутри bundle, а данные проекта (knowledge/,
data/, tools/, guide/) кладутся РЯДОМ с exe — корень берём от sys.executable.
Интерпретатор для запуска tools/sync/*.py: в packaged-режиме sys.executable — это
наш GUI-exe (скрипты он не исполняет), поэтому ищем python в PATH.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def project_root() -> Path:
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def python_executable() -> str:
    """Интерпретатор для subprocess-скриптов (tools/sync, build_db)."""
    if is_frozen():
        return shutil.which("python") or shutil.which("python3") or "python"
    return sys.executable