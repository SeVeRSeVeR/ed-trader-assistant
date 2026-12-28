# -*- coding: utf-8 -*-
"""Регресс-тест UTF-8 stdio sync-подпроцессов (инцидент 28.12.2026).

Симптом: packaged-приложение на ПК с кодировкой консоли cp1251 роняло
синхронизацию региона — подпроцесс tools/sync/fetch_region.py печатал
сообщение с «≥» через print(), падал с UnicodeEncodeError (rc=1), UI
показывал «Регион не загружен», а в logs/app.log оставался traceback.

sync_service запускает sync-скрипты подпроцессом с декодированием
stdout/stderr как UTF-8; если stdio ребёнка остаётся в консольной
кодировке Windows, сообщения со спецсимволами («≥», «→») ломаются.

Проверка: подпроцесс python с stdout=PIPE (как у sync_service) импортирует
sync_common / fetch_economy_fast и печатает сообщение со спецсимволами;
ожидаем rc=0 и валидный UTF-8 вывод со всеми символами (строгое декодирование).

Запуск: python app/tests/test_sync_stdio_utf8.py — exit 0 при зелёных
проверках.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parents[2]
SYNC = ROOT / "tools" / "sync"
CHECKS = 0
FAILED = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global CHECKS, FAILED
    CHECKS += 1
    if cond:
        print(f"  OK   {name}")
    else:
        FAILED += 1
        print(f"  FAIL {name} {detail}")


def run_child(code: str):
    return subprocess.run([sys.executable, "-c", code], cwd=str(ROOT),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def main() -> int:
    special = "тест ≥ → ✓ 123"

    # 1. sync_common.log печатает спецсимволы без падения.
    code = (
        "import sys; sys.path.insert(0, %r); import sync_common; "
        "sync_common.log('test', %r)" % (str(SYNC), special)
    )
    p = run_child(code)
    err = p.stderr.decode("utf-8", "replace")
    check("sync_common: rc=0 (нет UnicodeEncodeError)", p.returncode == 0,
          err[-200:])
    try:
        out = p.stdout.decode("utf-8", "strict")
        ok_utf8 = True
    except UnicodeDecodeError:
        out, ok_utf8 = "", False
    check("sync_common: вывод валидный UTF-8", ok_utf8)
    check("sync_common: спецсимволы дошли до stdout", special in out, out[-120:])

    # 2. fetch_economy_fast (самодостаточный модуль) — тот же guard.
    code2 = (
        "import sys; sys.path.insert(0, %r); import fetch_economy_fast; "
        "print(%r)" % (str(SYNC), special)
    )
    p2 = run_child(code2)
    err2 = p2.stderr.decode("utf-8", "replace")
    check("fetch_economy_fast: rc=0", p2.returncode == 0, err2[-200:])
    try:
        out2 = p2.stdout.decode("utf-8", "strict")
        ok2 = True
    except UnicodeDecodeError:
        out2, ok2 = "", False
    check("fetch_economy_fast: валидный UTF-8 + спецсимволы", ok2 and special in out2,
          out2[-120:])

    # 3. Guard присутствует в исходниках обоих модулей (защита от регресса).
    for mod in ("sync_common.py", "fetch_economy_fast.py"):
        src = (SYNC / mod).read_text(encoding="utf-8")
        check(f"{mod}: guard reconfigure utf-8 присутствует",
              'reconfigure(encoding="utf-8"' in src)

    print(f"Итого проверок: {CHECKS}, провалено: {FAILED}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())