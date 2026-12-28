# -*- coding: utf-8 -*-
"""Сборка установщика Windows (Inno Setup) поверх готовой папки dist.

Порядок: сначала tools/build/make_dist.py (переносная папка dist/EDTraderAssistant),
затем этот скрипт — он находит ISCC.exe и компилирует tools/build/installer/
EDTraderAssistant.iss. Результат: dist/installer/EDTraderAssistant-Setup-<версия>.exe.

Запуск из корня проекта:
    python tools/build/make_installer.py
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ISS = ROOT / "tools" / "build" / "installer" / "EDTraderAssistant.iss"
DIST_SRC = ROOT / "dist" / "EDTraderAssistant" / "EDTraderAssistant.exe"


def clean_dist_runtime(bundle: Path) -> list[str]:
    """Удалить рантайм-остатки из переносной папки перед упаковкой.

    .app.lock (singleton QLockFile) с ЧУЖОГО хоста молча завершает
    packaged-приложение с кодом 1 на чужом ПК (инцидент 28.12.2026),
    а logs/*.log — личный журнал тестового запуска. Возвращает список
    удалённых путей (для отчёта/теста).
    """
    removed = []
    lock = bundle / ".app.lock"
    if lock.exists():
        lock.unlink()
        removed.append(str(lock))
    logs_dir = bundle / "logs"
    if logs_dir.exists():
        for lg in sorted(logs_dir.glob("*.log")):
            lg.unlink()
            removed.append(str(lg))
    return removed


def find_iscc() -> str:
    exe = shutil.which("iscc") or shutil.which("ISCC")
    if exe:
        return exe
    candidates = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs"
        / "Inno Setup 6" / "ISCC.exe",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    raise SystemExit(
        "ISCC.exe не найден. Установите Inno Setup 6: "
        "winget install -e --id JRSoftware.InnoSetup"
    )


def main() -> int:
    if not ISS.exists():
        print(f"ОШИБКА: нет скрипта {ISS}")
        return 1
    if not DIST_SRC.exists():
        print(
            "ОШИБКА: нет переносной сборки dist\\EDTraderAssistant — "
            "сначала выполните: python tools/build/make_dist.py"
        )
        return 1
    iscc = find_iscc()
    removed = clean_dist_runtime(ROOT / "dist" / "EDTraderAssistant")
    for r in removed:
        print(f"очистка рантайм-остатка: {r}")
    print(f"ISCC: {iscc}")
    rc = subprocess.call([iscc, str(ISS)])
    if rc != 0:
        print(f"ОШИБКА: ISCC вернул код {rc}")
        return rc
    out_dir = ROOT / "dist" / "installer"
    for f in sorted(out_dir.glob("EDTraderAssistant-Setup-*.exe")):
        print(f"ГОТОВО: {f} ({f.stat().st_size:,} байт)")
    return 0


if __name__ == "__main__":
    sys.exit(main())