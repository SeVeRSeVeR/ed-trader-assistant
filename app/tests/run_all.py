"""Агрегатор тестов пакета app (владелец A, 06a §2; параллелизация 2027-01-02).

Discover'ит ВСЕ test_*.py в app/tests/ (файлы пакетов B/C/D добавляются без
правки этого файла) и запускает каждый подпроцессом — падение одного файла
не роняет остальные. Запуск из корня проекта: `python app/tests/run_all.py`.
Exit 0 — все зелёные; != 0 — есть падения (имена в выводе).

Параллелизация (решение 2027-01-02, отчёт final-tests-optimization.md §5.2 в
_expert_reports/20270102-fit-night/): пул воркеров ThreadPoolExecutor +
подпроцессы, N = min(8, CPU) или из переменной окружения RUN_ALL_JOBS. Условия:
  (а) у каждого запуска СВОЙ временный ED_TRADER_USER_DATA (не общий на прогон);
  (б) timing-чувствительные файлы (SEQUENTIAL) идут отдельной последовательной
      дорожкой до параллельной фазы — защита от флаки под нагрузкой;
  (в) параллельные чтения ed.db (read-only) безопасны.
Сокращать покрытие/ассерты ради скорости ЗАПРЕЩЕНО; быстрый gate для рабочих
сессий — smoke-набор tools/tests/run_target_tests.py (~6 с).
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

# Timing-чувствительные тесты: держат/проверяют реальные задержки и блокировки —
# под параллельной нагрузкой их метрики шумят. Только последовательная дорожка.
SEQUENTIAL = {
    "test_build_db_lock.py",
    "test_rebuild_serial_guard.py",
    "test_sync_terminate.py",
    "test_wm_d1_buy_point_plate.py",
    "test_wm_d2_intra_fallback_fast.py",
}

# Консоль Windows может быть cp1251 — переводим вывод в UTF-8 с заменой
# неэнкодируемых символов, чтобы traceback не ронял агрегатор.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

_print_lock = threading.Lock()


def _run_one(path: Path, base_env: dict) -> tuple[str, str, str, int]:
    """Один тест-файл в своём подпроцессе со СВОИМ временным профилем.

    Возвращает (имя, stdout, stderr, returncode).
    """
    with tempfile.TemporaryDirectory(prefix="ed_tests_userdata_") as ud:
        empty_jdir = Path(ud) / "empty_journal"
        empty_jdir.mkdir(parents=True, exist_ok=True)
        env = dict(base_env, ED_TRADER_USER_DATA=ud, ED_JOURNAL_DIR=str(empty_jdir))
        result = subprocess.run(
            [sys.executable, str(path)], cwd=str(ROOT), env=env,
            capture_output=True, text=True, encoding="utf-8", errors="replace")
    return path.name, result.stdout or "", result.stderr or "", result.returncode


def _report(name: str, stdout: str, stderr: str, rc: int) -> None:
    with _print_lock:
        print(f"=== {name} ===", flush=True)
        if stdout:
            print(stdout, end="", flush=True)
        if rc != 0 and stderr:
            print(stderr, end="", flush=True)
        if stdout or (rc != 0 and stderr):
            print(flush=True)
        print(f"--- {name}: {'FAIL' if rc != 0 else 'PASS'}", flush=True)


def main() -> int:
    files = sorted(HERE.glob("test_*.py"))
    if not files:
        print(f"FAIL: тесты не найдены в {HERE}")
        return 1
    # Изоляция пользовательских данных: тесты не пишут настройки/кэши в реальный
    # %LOCALAPPDATA% пользователя (настройки/кэши теперь живут там, а не в dist)
    base_env = dict(os.environ, PYTHONIOENCODING="utf-8")
    # QT_QPA_FONTDIR убирается из окружения подпроцессов: он нужен для
    # визуальных доказательств offscreen-прогонов (класс H), но меняет
    # метрики шрифтов относительно боевого Windows-платформенного плагина Qt
    # и роняет тесты, измеряющие текст (эллипс метки, перенос на 2 строки,
    # высота по sizeHint — test_overlay_window/next_goal/integration).
    # Юнит-агрегатор обязан соответствовать боевым метрикам.
    if base_env.pop("QT_QPA_FONTDIR", None) is not None:
        print("[run_all] QT_QPA_FONTDIR снят из окружения тестов "
              "(метрики шрифтов — боевой плагин Windows)")

    seq_files = [f for f in files if f.name in SEQUENTIAL]
    par_files = [f for f in files if f.name not in SEQUENTIAL]
    try:
        jobs = int(os.environ.get("RUN_ALL_JOBS", "0"))
    except ValueError:
        jobs = 0
    if jobs <= 0:
        jobs = max(1, min(8, os.cpu_count() or 4))
    print(f"[run_all] файлов: {len(files)}; последовательная дорожка: {len(seq_files)}; "
          f"параллельно воркеров: {jobs}")

    failed: list[str] = []

    def handle(name: str, out: str, err: str, rc: int) -> None:
        _report(name, out, err, rc)
        if rc != 0:
            with _print_lock:
                failed.append(name)

    # Фаза 1: timing-чувствительные — последовательно, без параллельной нагрузки.
    for path in seq_files:
        handle(*_run_one(path, base_env))

    # Фаза 2: остальные — пул воркеров; отчёт в порядке завершения под локом.
    if par_files:
        def task(path: Path) -> None:
            handle(*_run_one(path, base_env))

        with ThreadPoolExecutor(max_workers=jobs) as pool:
            list(pool.map(task, par_files))

    print()
    if failed:
        print(f"RESULT: FAIL — {len(failed)} из {len(files)}: " + ", ".join(failed))
        return 1
    print(f"RESULT: OK — все тесты зелёные ({len(files)} файлов)")
    return 0


if __name__ == "__main__":
    sys.exit(main())