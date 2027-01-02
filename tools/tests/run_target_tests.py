"""Целевой запуск тестов и smoke-гейт проекта (постоянная версия night-fit-tools).

Использование (из корня проекта):
    python tools/tests/run_target_tests.py            # smoke-набор (17 файлов, ~6 с)
    python tools/tests/run_target_tests.py app/tests/test_x.py [...]  # только указанные

Каждый тест запускается отдельным подпроцессом [sys.executable, путь] с cwd=корень
репозитория, QT_QPA_PLATFORM=offscreen, PYTHONIOENCODING=utf-8, без QT_QPA_FONTDIR и
с временной ED_TRADER_USER_DATA и пустой ED_JOURNAL_DIR на один вызов раннера.

Smoke-набор подобран в _expert_reports/20270102-fit-night/final-tests-optimization.md §5.1:
покрывает контракты ядра (фит/экономика/трейд/данные), рендер и состояния UI,
изоляцию профиля/репозитория и консистентность версий; тяжёлые GUI-сценарии и
timing-тесты исключены. Быстрый gate для рабочих сессий; полный app/tests/run_all.py —
только на закрытие волны/пакета.
"""
from __future__ import annotations

import os
import subprocess
import sys

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SMOKE_FILES = [
    # Ядро: контракты фитинга/экономики/трейда/данных
    "test_fit_engine.py",
    "test_chain_engine.py",
    "test_trade_engine.py",
    "test_data_layer.py",
    "test_module_slot_fit.py",
    "test_combat_math.py",
    "test_jump_range.py",
    "test_fit_tiers.py",
    "test_economy_modes_offline.py",
    "test_settings.py",
    # UI: рендер, состояния, вкладки
    "test_ui_smoke.py",
    "test_ui_fit_tiers.py",
    "test_overlay_window.py",
    "test_ui_module_finder.py",
    # Изоляция и консистентность
    "test_isolation_state_no_repo_leak.py",
    "test_engineering_dist_exclusion.py",
    "test_version_sync.py",
]


def main(argv: list[str]) -> int:
    if argv:
        raws = argv
    else:
        raws = [f"app/tests/{name}" for name in SMOKE_FILES]
    paths: list[Path] = []
    for raw in raws:
        p = Path(raw)
        if not p.is_absolute():
            p = ROOT / p
        p = p.resolve()
        if not p.is_file() or not p.name.startswith("test_"):
            print(f"FAIL: не найден или не тестовый файл: {raw}")
            return 2
        paths.append(p)

    failed: list[str] = []
    with tempfile.TemporaryDirectory(prefix="ed_target_tests_") as ud:
        jdir = Path(ud) / "empty_journal"
        jdir.mkdir(parents=True, exist_ok=True)
        env = dict(
            os.environ,
            PYTHONIOENCODING="utf-8",
            QT_QPA_PLATFORM="offscreen",
            ED_TRADER_USER_DATA=ud,
            ED_JOURNAL_DIR=str(jdir),
        )
        env.pop("QT_QPA_FONTDIR", None)
        for p in paths:
            print(f"=== {p.name} ===", flush=True)
            r = subprocess.run(
                [sys.executable, str(p)],
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if r.stdout:
                print(r.stdout, end="")
            if r.returncode != 0:
                if r.stderr:
                    print(r.stderr, end="")
                failed.append(p.name)
            else:
                print(f"--- {p.name}: PASS", flush=True)
    if failed:
        print(f"RESULT: FAIL — {len(failed)} из {len(paths)}: " + ", ".join(failed))
        return 1
    print(f"RESULT: OK — целевые тесты зелёные ({len(paths)} файлов)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))