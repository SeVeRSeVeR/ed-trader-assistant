"""Сборка Windows-дистрибутива «Помощник торговца — Elite Dangerous».

Запуск из корня проекта: `python tools/build/make_dist.py`.
Результат: `dist/EDTraderAssistant/EDTraderAssistant.exe` (onedir, без консоли)
+ данные проекта РЯДОМ с exe: knowledge/ (MD-источники + ed.db), data/ (снимки,
sync_state), tools/ (sync-скрипты для кнопок синхронизации), guide/ (меню
«Открыть гайд»), logs/ (создаётся). Приложение в packaged-режиме берёт корень
от каталога exe (app/paths.py), поэтому данные должны лежать рядом с exe.

Требует установленный PyInstaller (pip install pyinstaller; в app/requirements
НЕ включается — это инструмент сборки, не runtime-зависимость приложения).
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "dist"
NAME = "EDTraderAssistant"
# данные, копируемые рядом с exe (относительно корня проекта)
DATA_DIRS = ("knowledge", "data", "tools", "guide")


def main() -> int:
    bundle = DIST / NAME
    if bundle.exists():
        shutil.rmtree(bundle)
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--windowed", "--onedir",
        "--name", NAME,
        "--paths", str(ROOT),
        "--distpath", str(DIST),
        "--workpath", str(ROOT / "build"),
        "--specpath", str(ROOT / "build"),
        str(ROOT / "app" / "main.py"),
    ]
    print("=== PyInstaller ===")
    print(" ".join(cmd))
    rc = subprocess.run(cmd, cwd=str(ROOT)).returncode
    if rc != 0:
        print("FAIL: PyInstaller rc=%d" % rc)
        return rc
    exe = bundle / (NAME + ".exe")
    if not exe.exists():
        print("FAIL: exe не найден: %s" % exe)
        return 1
    for rel in DATA_DIRS:
        src = ROOT / rel
        if not src.exists():
            print("WARN: нет %s — пропускаю" % rel)
            continue
        dst = bundle / rel
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", "ed.db", "region_*.json"))
            # region_*.json — рантайм-кэш региона (TTL 6 ч, .gitignore): в дистрибутив
            # не включаем; регион синхронизируется при первом запуске (зонд покрытия)
        # ed.db копируется отдельно: он пересобирается build_db.py и может быть
        # заблокирован живым приложением
        db = src / "ed.db"
        if db.exists():
            shutil.copy2(db, dst / "ed.db")
        print("ok: скопирован %s/" % rel)
    (bundle / "logs").mkdir(exist_ok=True)
    print("=== дистрибутив готов ===")
    print(exe)
    print("Запуск: двойной клик по exe или %s" % exe)
    print("Данные рядом с exe: knowledge/ data/ tools/ guide/ logs/")
    return 0


if __name__ == "__main__":
    sys.exit(main())