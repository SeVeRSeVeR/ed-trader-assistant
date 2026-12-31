"""Агрегатор тестов пакета app (владелец A, 06a §2).

Discover'ит ВСЕ test_*.py в app/tests/ (файлы пакетов B/C/D добавляются без
правки этого файла) и запускает каждый подпроцессом — падение одного файла
не роняет остальные. Запуск из корня проекта: `python app/tests/run_all.py`.
Exit 0 — все зелёные; != 0 — есть падения (имена в выводе).
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

# Консоль Windows может быть cp1251 — переводим вывод в UTF-8 с заменой
# неэнкодируемых символов, чтобы traceback не ронял агрегатор.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass


def main() -> int:
    files = sorted(HERE.glob("test_*.py"))
    if not files:
        print(f"FAIL: тесты не найдены в {HERE}")
        return 1
    failed: list[str] = []
    # Изоляция пользовательских данных: тесты не пишут настройки/кэши в реальный
    # %LOCALAPPDATA% пользователя (настройки/кэши теперь живут там, а не в dist)
    with tempfile.TemporaryDirectory(prefix="ed_tests_userdata_") as ud:
        empty_jdir = Path(ud) / "empty_journal"
        empty_jdir.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, PYTHONIOENCODING="utf-8", ED_TRADER_USER_DATA=ud,
                   ED_JOURNAL_DIR=str(empty_jdir))
        # QT_QPA_FONTDIR убирается из окружения подпроцессов: он нужен для
        # визуальных доказательств offscreen-прогонов (класс H), но меняет
        # метрики шрифтов относительно боевого Windows-платформенного плагина
        # и роняет тесты, измеряющие текст (эллипс метки, перенос на 2 строки,
        # высота по sizeHint — test_overlay_window/next_goal/integration).
        # Юнит-агрегатор обязан соответствовать боевым метрикам.
        if env.pop("QT_QPA_FONTDIR", None) is not None:
            print("[run_all] QT_QPA_FONTDIR снят из окружения тестов "
                  "(метрики шрифтов — боевой плагин Windows)")
        for path in files:
            print(f"=== {path.name} ===")
            result = subprocess.run(
                [sys.executable, str(path)], cwd=str(ROOT), env=env,
                capture_output=True, text=True, encoding="utf-8", errors="replace")
            if result.stdout:
                print(result.stdout, end="")
            if result.returncode != 0:
                if result.stderr:
                    print(result.stderr, end="")
                failed.append(path.name)
            else:
                print(f"--- {path.name}: PASS")
    print()
    if failed:
        print(f"RESULT: FAIL — {len(failed)} из {len(files)}: "
              + ", ".join(failed))
        return 1
    print(f"RESULT: OK — все тесты зелёные ({len(files)} файлов)")
    return 0


if __name__ == "__main__":
    sys.exit(main())