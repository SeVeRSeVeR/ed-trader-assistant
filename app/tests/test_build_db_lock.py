"""Тесты межпроцессного lockfile пересборки ed.db в tools/knowledge/build_db.py
(ED-33). Реальная пересборка и реальный knowledge/ed.db НЕ затрагиваются: все
операции — на lock-файлах в _scratch/feat-f5/. Параллельные сценарии — потоки и
подпроцессы (hold/wait/busy). Запуск: python app/tests/test_build_db_lock.py"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILD_DB_PY = ROOT / "tools" / "knowledge" / "build_db.py"
SCRATCH = ROOT / "_scratch" / "feat-f5"

#.worker-скрипт для подпроцессов: импортирует build_db и занимается локаком.
WORKER_SRC = '''\
import sys
import time

tk_dir, lock_path, mode = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, tk_dir)
import build_db

if mode == "hold":
    token = build_db.acquire_db_lock(lock_path, wait_s=10)
    time.sleep(3.0)
    build_db.release_db_lock(lock_path, token)
elif mode == "wait":
    t0 = time.time()
    token = build_db.acquire_db_lock(lock_path, wait_s=12, retry_s=0.2)
    held = time.time() - t0
    build_db.release_db_lock(lock_path, token)
    print("WAIT_OK %.2f" % held)
elif mode == "busy":
    try:
        build_db.acquire_db_lock(lock_path, wait_s=0.5, retry_s=0.1)
    except build_db.DbLockBusyError as exc:
        print("BUSY_MSG: %s" % exc)
        sys.exit(1)
    print("UNEXPECTED: лок не занят")
    sys.exit(2)
'''


def _load_build_db():
    spec = importlib.util.spec_from_file_location("build_db_lock_test", BUILD_DB_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    mod = _load_build_db()
    mod.sc.log = lambda *a, **k: None  # тесты не пишут в проектный logs/sync.log
    checks = 0

    def ok(cond, msg):
        nonlocal checks
        assert cond, "FAIL: %s" % msg
        checks += 1

    SCRATCH.mkdir(parents=True, exist_ok=True)
    td = tempfile.mkdtemp(prefix="lock_", dir=str(SCRATCH))
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    tk_dir = str(BUILD_DB_PY.parent)
    worker = Path(td) / "worker.py"
    worker.write_text(WORKER_SRC, encoding="utf-8")

    try:
        lock_path = Path(td) / "ed.db.lock"

        # 1. Базовый захват/освобождение + содержимое lock-файла
        token = mod.acquire_db_lock(lock_path, wait_s=1.0)
        ok(lock_path.exists(), "lock-файл создан при захвате")
        info = json.loads(lock_path.read_text(encoding="utf-8"))
        ok(info.get("pid") == os.getpid() and info.get("token") == token
           and info.get("started_at"),
           "в lock-файле PID/token/started_at: %s" % info)
        # 2. Освобождение чужим token лок НЕ удаляет
        mod.release_db_lock(lock_path, "чужой-token")
        ok(lock_path.exists(), "release с чужим token лок не удаляет")
        mod.release_db_lock(lock_path, token)
        ok(not lock_path.exists(), "release со своим token удаляет лок")

        # 3. Busy в том же процессе: ожидание -> DbLockBusyError с понятным текстом
        tok3 = mod.acquire_db_lock(lock_path, wait_s=1.0)
        t0 = time.monotonic()
        try:
            mod.acquire_db_lock(lock_path, wait_s=1.0, retry_s=0.1)
            ok(False, "занятый лок должен давать DbLockBusyError")
        except mod.DbLockBusyError as exc:
            elapsed = time.monotonic() - t0
            ok(0.8 <= elapsed <= 5.0,
               "ожидание до wait_s, затем ошибка (%.2f с)" % elapsed)
            ok("уже выполняется" in str(exc), "сообщение понятное: %s" % exc)
        mod.release_db_lock(lock_path, tok3)
        ok(not lock_path.exists(), "лок после busy-сценария освобождён")

        # 4. Два потока: holder держит 1.5 с, второй получает busy и ждёт
        lock_path.unlink(missing_ok=True)
        hold_done = threading.Event()

        def holder():
            with mod.db_lock(lock_path, wait_s=1.0):
                time.sleep(1.5)
                hold_done.set()

        th = threading.Thread(target=holder)
        th.start()
        time.sleep(0.3)
        try:
            mod.acquire_db_lock(lock_path, wait_s=0.5, retry_s=0.1)
            ok(False, "лок, занятый другим потоком, должен давать DbLockBusyError")
        except mod.DbLockBusyError:
            ok(True, "второй поток получает DbLockBusyError при занятом локе")
        th.join(timeout=10)
        ok(hold_done.is_set() and not lock_path.exists(),
           "контекстный менеджер db_lock освободил лок после holder")

        # 5. db_lock освобождает лок при исключении внутри блока
        try:
            with mod.db_lock(lock_path, wait_s=1.0):
                raise ValueError("boom")
        except ValueError:
            pass
        ok(not lock_path.exists(), "db_lock освобождает лок при исключении")

        # 6. Stale по мёртвому PID: лок завершившегося процесса вытесняется
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        dead_pid = proc.pid
        deadline = time.time() + 3
        while mod._pid_alive(dead_pid) and time.time() < deadline:
            time.sleep(0.1)
        ok(not mod._pid_alive(dead_pid),
           "PID завершившегося процесса (%d) определяется как мёртвый" % dead_pid)
        ok(mod._pid_alive(os.getpid()), "свой PID определяется как живой")
        lock_path.write_text(json.dumps(
            {"pid": dead_pid, "token": "dead", "started_at": "2026-12-29T00:00:00+00:00"}),
            encoding="utf-8")
        t0 = time.monotonic()
        tok = mod.acquire_db_lock(lock_path, wait_s=2.0, retry_s=0.1)
        ok(time.monotonic() - t0 < 1.0,
           "stale-лок с мёртвым PID вытесняется без ожидания")
        mod.release_db_lock(lock_path, tok)

        # 7. Stale по возрасту: живой PID, но лок старше LOCK_MAX_AGE_S
        lock_path.write_text(json.dumps(
            {"pid": os.getpid(), "token": "old", "started_at": "2026-12-29T00:00:00+00:00"}),
            encoding="utf-8")
        old = time.time() - (mod.LOCK_MAX_AGE_S + 120)
        os.utime(lock_path, (old, old))
        t0 = time.monotonic()
        tok = mod.acquire_db_lock(lock_path, wait_s=2.0, retry_s=0.1)
        ok(time.monotonic() - t0 < 1.0,
           "stale по возрасту (>%.0f с) вытесняется без ожидания" % mod.LOCK_MAX_AGE_S)
        mod.release_db_lock(lock_path, tok)
        lock_path.unlink(missing_ok=True)

        # 8. Два подпроцесса: hold (3 с) -> busy-процесс получает ошибку,
        #    wait-процесс дождавшись захватывает лок (передача без гонки)
        hold = subprocess.Popen(
            [sys.executable, str(worker), tk_dir, str(lock_path), "hold"],
            env=env, cwd=str(ROOT))
        time.sleep(0.5)
        busy = subprocess.run(
            [sys.executable, str(worker), tk_dir, str(lock_path), "busy"],
            env=env, cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=20)
        ok(busy.returncode == 1 and "BUSY_MSG" in busy.stdout
           and "уже выполняется" in busy.stdout,
           "busy-подпроцесс: rc=1 + понятное сообщение (rc=%d)" % busy.returncode)
        wait = subprocess.run(
            [sys.executable, str(worker), tk_dir, str(lock_path), "wait"],
            env=env, cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30)
        ok(hold.wait(timeout=20) == 0, "hold-подпроцесс завершился с rc=0")
        ok(wait.returncode == 0 and "WAIT_OK" in wait.stdout,
           "wait-подпроцесс дождал освобождения и захватил лок (rc=%d)" % wait.returncode)
        held = float(wait.stdout.split("WAIT_OK")[1].split()[0])
        ok(held >= 1.0, "wait действительно ждал, а не захватил сразу (%.2f с)" % held)
        ok(not lock_path.exists(), "после двух подпроцессов лок освобождён")

        # 9. Интеграция: build() обёрнут в лок, lock-файл — knowledge/ed.db.lock
        src = BUILD_DB_PY.read_text(encoding="utf-8")
        ok("with db_lock():" in src, "build() использует db_lock()")
        ok(src.index("with db_lock():") < src.index("os.replace(DB_TMP, DB)"),
           "os.replace внутри лок-области build()")
        ok("        os.replace(DB_TMP, DB)" in src,
           "тело build() (включая запись ed.db.tmp) в области лока")
        # Санкция ГЧ 2026-12-30 (волна W1-B, изоляция репозиторных путей):
        # при заданном ED_TRADER_USER_DATA лок — под профилем
        # (<user_data_root>/knowledge/ed.db.lock), иначе — репозиторный
        # канон. ED-33-гейты «лок обёрнут в build()» (:193-197) — дословно.
        _udd = os.environ.get("ED_TRADER_USER_DATA")
        if _udd:
            _expected_lock = Path(_udd) / "knowledge" / "ed.db.lock"
        else:
            _expected_lock = ROOT / "knowledge" / "ed.db.lock"
        ok(mod.LOCK_FILE == _expected_lock,
           "LOCK_FILE = %s: %s" % (_expected_lock, mod.LOCK_FILE))
        ok(mod.LOCK_WAIT_S <= 30, "LOCK_WAIT_S мал (%.0f с)" % mod.LOCK_WAIT_S)
    finally:
        shutil.rmtree(td, ignore_errors=True)

    print("OK test_build_db_lock: %d checks" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())