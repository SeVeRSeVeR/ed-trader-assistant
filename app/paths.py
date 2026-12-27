"""Корень проекта и интерпретатор для subprocess — исходный и упакованный режимы.

В исходном коде корень = parents[1] от app/ (каталог проекта). В packaged-режиме
(PyInstaller, sys.frozen) модули лежат внутри bundle, а данные проекта (knowledge/,
data/, tools/, guide/) кладутся РЯДОМ с exe — корень берём от sys.executable.
Интерпретатор для запуска tools/sync/*.py: в packaged-режиме sys.executable — это
наш GUI-exe (скрипты он не исполняет), поэтому ищем python в PATH.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def project_root() -> Path:
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def user_data_root() -> Path:
    """Пользовательские рантайм-данные (настройки, кэши регионов, склад рынков).

    По умолчанию %LOCALAPPDATA%\\EDTraderAssistant — переживают полную пересборку
    дистрибутива (rmtree папки dist). Для тестов/переопределения — переменная
    окружения ED_TRADER_USER_DATA (тот же расчёт в tools/sync/sync_common.py).
    """
    env = os.environ.get("ED_TRADER_USER_DATA")
    if env:
        return Path(env).expanduser()
    lad = os.environ.get("LOCALAPPDATA")
    base = Path(lad) if lad else (Path.home() / "AppData" / "Local")
    return base / "EDTraderAssistant"


def region_cache_dir() -> Path:
    """Каталог JSON-кэшей region_*.json и market_store.db пользователя."""
    return user_data_root() / "data" / "economy"


def python_executable() -> str | None:
    """Интерпретатор для subprocess-скриптов (tools/sync, build_db).

    Исходный режим: sys.executable (существует всегда). Packaged-режим
    (PyInstaller, sys.frozen): sys.executable — наш GUI-exe (скрипты он не
    исполняет), поэтому ищем python/python3 в PATH. Если не найден НИ ОДИН —
    возвращаем None ЯВНО: frozen-fallback литералом "python" УБРАН (ревью
    R3-1, вердикт этапа 05) — при пустом PATH Popen получил бы неатрибутированный
    FileNotFoundError вместо понятной ошибки. Вызывающий код обязан обработать
    None: app/sync_service.py поднимает SyncInterpreterMissing в _run_tracked
    и атрибутирует его в SyncResult.detail воркеров."""
    if is_frozen():
        return shutil.which("python") or shutil.which("python3") or None
    return sys.executable