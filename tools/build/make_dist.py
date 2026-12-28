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
    import json

    bundle = DIST / NAME
    # Защитный бэкап в памяти (сами настройки и кэши живут в %LOCALAPPDATA%, но
    # если рядом со старым exe остались legacy-файлы — перенесём их обратно).
    saved_settings: bytes | None = None
    saved_sync: dict = {}
    sp = bundle / "app" / "settings.json"
    if sp.exists():
        saved_settings = sp.read_bytes()
    jp = bundle / "data" / "sync_state.json"
    if jp.exists():
        try:
            saved_sync = json.loads(jp.read_text(encoding="utf-8"))
        except Exception:
            saved_sync = {}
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
    if saved_settings is not None:
        dst_s = bundle / "app" / "settings.json"
        dst_s.parent.mkdir(parents=True, exist_ok=True)
        dst_s.write_bytes(saved_settings)
    if saved_sync:
        dst_j = bundle / "data" / "sync_state.json"
        try:
            cur = json.loads(dst_j.read_text(encoding="utf-8")) if dst_j.exists() else {}
        except Exception:
            cur = {}
        for k, v in saved_sync.items():
            if k == "edsm_region" or k not in cur:
                cur[k] = v
        dst_j.write_text(json.dumps(cur, ensure_ascii=False, indent=2),
                         encoding="utf-8")
    # Рантайм-остатки тестовых запусков не должны попадать в дистрибутив:
    # .app.lock с чужого хоста молча завершает packaged-приложение с кодом 1
    # на ПК пользователя (инцидент 28.12.2026); логи — личный журнал запуска.
    stale_lock = bundle / ".app.lock"
    if stale_lock.exists():
        stale_lock.unlink()
        print("ok: удалён рантайм-лок .app.lock")
    for lg in (bundle / "logs").glob("*.log"):
        lg.unlink()
    (bundle / "logs").mkdir(exist_ok=True)
    print("=== дистрибутив готов ===")
    print(exe)
    print("Запуск: двойной клик по exe или %s" % exe)
    print("Данные рядом с exe: knowledge/ data/ tools/ guide/ logs/")
    return 0


if __name__ == "__main__":
    sys.exit(main())