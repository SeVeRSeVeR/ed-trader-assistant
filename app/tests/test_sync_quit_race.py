"""Тесты правок ревью этапа 05 по вердикту 05-review-verdicts.md (исполнитель E5):

R3-1 (P1) — frozen-режим без python в PATH:
  - paths.python_executable() в frozen без python/python3 в PATH возвращает None
    (frozen-fallback литералом "python" УБРАН — иначе FileNotFoundError из недр
    Popen без атрибуции);
  - sync_service: SyncInterpreterMissing/FileNotFoundError/OSError от спавна
    атрибутируются в detail («Python не найден в PATH — ...») в run_sync и в
    воркере fetch_economy_fast (rc=-1, status='error');
  - _run_tracked/_run_subprocess исключения НЕ глотают.

R1-P2-2 (P2) — гонка aboutToQuit × QThreadPool:
  - КОНТРАКТ: sync_service.mark_app_quitting() — без аргументов, идемпотентна,
    НЕ бросает исключений (UI/E3 вызывает в aboutToQuit ПЕРЕД terminate_active);
  - после флага _run_tracked НЕ спавнит: возвращает «прерванный»
    CompletedProcess (rc=-1, пустой stdout, stderr = QUIT_INTERRUPTED_DETAIL);
  - флаг НЕ мешает terminate_active завершать уже существующие процессы.

Follow-up (этап 05, наблюдение R3-1 подтверждено ГЧ кодом): ВСЕ остальные
воркеры, спавнящие sync-подпроцессы (rebuild_db, fetch_mining_data,
fetch_equipment_data, fetch_region_data), атрибутируют
SyncInterpreterMissing/FileNotFoundError/OSError — результат-ошибка с
«Python не найден» / «ошибка запуска» в detail, исключение НЕ пробрасывается;
rebuild_db при атрибутированной ошибке (rc=-1 + QUIT/PYTHON detail)
sync_state.json НЕ доверяет (устаревшее состояние не даёт 'ok').

Все подпроцессы — фейки/моки: реальные процессы и сеть не запускаются.
Запуск из корня проекта: python app/tests/test_sync_quit_race.py
"""
import shutil
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import paths as app_paths  # noqa: E402
from app import sync_service as ss  # noqa: E402

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _reset_registry():
    with ss._PROC_REGISTRY_LOCK:
        ss._ACTIVE_PROCS.clear()


def _clear_quitting():
    ss._APP_QUITTING = False


class FakePopen:
    """Минимальный фейк живого процесса для terminate_active (как в
    test_sync_terminate.py, без отказов)."""
    _counter = [0]

    def __init__(self):
        FakePopen._counter[0] += 1
        self.pid = 80000 + FakePopen._counter[0]
        self.alive = True
        self.terminated = False

    def poll(self):
        return None if self.alive else 0

    def terminate(self):
        self.terminated = True
        self.alive = False

    def kill(self):
        self.alive = False

    def wait(self, timeout=None):
        return 0


def _fake_popen_module(popen_impl):
    """Фейк-модуль subprocess для _run_tracked: Popen-путь форсируется
    (run — ОРИГИНАЛ), остальные атрибуты — реальные."""
    import subprocess as real
    return types.SimpleNamespace(
        run=real.run, Popen=popen_impl, PIPE=real.PIPE,
        TimeoutExpired=real.TimeoutExpired,
        CompletedProcess=real.CompletedProcess)


# ------------------------------------------------- R1-P2-2: mark_app_quitting


def test_mark_app_quitting_contract():
    """Контракт E3: без аргументов, идемпотентен, НЕ бросает исключений
    (даже при сломанном логгере)."""
    _clear_quitting()
    try:
        ss.mark_app_quitting()
        check(ss._APP_QUITTING is True, "флаг установлен")
        ss.mark_app_quitting()
        ss.mark_app_quitting()
        check(ss._APP_QUITTING is True, "идемпотентность: повторные вызовы без исключений")
        orig_logger = ss._logger

        def broken_logger(name=None):
            raise RuntimeError("логгер сломан (мок)")

        ss._logger = broken_logger
        try:
            ss.mark_app_quitting()  # не должен бросить даже тут
            check(True, "сломанный логгер не нарушает контракт «не бросает»")
        finally:
            ss._logger = orig_logger
    finally:
        _clear_quitting()


def test_run_tracked_no_spawn_after_quit():
    """После флага новый запуск через _run_tracked НЕ спавнит: Popen-мок
    фиксирует 0 вызовов; возврат — «прерванный» CompletedProcess."""
    _reset_registry()
    _clear_quitting()
    calls = []

    def popen_spy(*a, **kw):
        calls.append((a, kw))
        raise AssertionError("Popen не должен вызываться после mark_app_quitting")

    orig = ss.subprocess
    ss.subprocess = _fake_popen_module(popen_spy)
    try:
        ss.mark_app_quitting()
        proc = ss._run_tracked([sys.executable, "-c", "pass"], 5)
        check(len(calls) == 0, "Popen вызовов нет: %d" % len(calls))
        check(proc.returncode == -1 and (proc.stdout or "") == ""
              and proc.stderr == ss.QUIT_INTERRUPTED_DETAIL,
              "возврат: rc=-1, stdout пустой, stderr = QUIT_INTERRUPTED_DETAIL")
        check(ss.live_proc_count() == 0, "реестр не пополнен (спавна не было)")
    finally:
        ss.subprocess = orig
        _clear_quitting()


def test_terminate_active_not_affected_by_flag():
    """Флаг НЕ мешает terminate_active завершать УЖЕ существующие процессы
    (гонка: процесс стартовал до сигнала о закрытии)."""
    _reset_registry()
    _clear_quitting()
    try:
        p = FakePopen()
        ss._track_proc(p)
        ss.mark_app_quitting()
        n = ss.terminate_active()
        check(n == 1, "существующий процесс завершён при поднятом флаге: %d" % n)
        check(p.terminated, "terminate() вызван")
        check(ss.live_proc_count() == 0, "реестр очищен")
    finally:
        _clear_quitting()


def test_run_sync_quit_returns_error_result():
    """run_sync после mark_app_quitting: rc=-1, status='error',
    detail = QUIT_INTERRUPTED_DETAIL (устаревшему sync_state.json не доверяем)."""
    _reset_registry()
    _clear_quitting()
    try:
        ss.mark_app_quitting()
        res = ss.run_sync("ships")
        check(res.rc == -1 and res.status == "error",
              "run_sync при закрывающемся приложении: rc=-1 status=error (получено rc=%s status=%s)"
              % (res.rc, res.status))
        check(res.detail == ss.QUIT_INTERRUPTED_DETAIL,
              "detail = QUIT_INTERRUPTED_DETAIL: %r" % res.detail[:80])
    finally:
        _clear_quitting()


# --------------------------------------------- R3-1: интерпретатор не найден


def test_paths_frozen_without_python_returns_none():
    """paths.python_executable() в frozen без python/python3 в PATH -> None
    (явно), литерал "python" как fallback УБРАН."""
    saved = (getattr(sys, "frozen", None), sys.executable)
    saved_which = app_paths.shutil.which
    try:
        sys.frozen = True
        app_paths.shutil.which = lambda name: None
        check(app_paths.python_executable() is None,
              "frozen + пустой PATH -> None (явно, не литерал)")
        app_paths.shutil.which = lambda name: ("C:/py/python.EXE"
                                               if name == "python" else None)
        check(app_paths.python_executable() == "C:/py/python.EXE",
              "frozen + python в PATH -> найденный путь")
        app_paths.shutil.which = lambda name: ("C:/py3/python3.EXE"
                                               if name == "python3" else None)
        check(app_paths.python_executable() == "C:/py3/python3.EXE",
              "frozen + только python3 в PATH -> путь python3")
    finally:
        app_paths.shutil.which = saved_which
        if saved[0] is None:
            if hasattr(sys, "frozen"):
                del sys.frozen
        else:
            sys.frozen = saved[0]
        sys.executable = saved[1]


def test_run_tracked_missing_interpreter_raises():
    """cmd[0] None/пустой (python_executable() -> None в frozen) — _run_tracked
    поднимает SyncInterpreterMissing ЯВНО (исключение не глотается)."""
    _reset_registry()
    _clear_quitting()
    for bad in (None, ""):
        try:
            ss._run_tracked([bad, "script.py"], 5)
            check(False, "cmd[0]=%r должен бросить SyncInterpreterMissing" % bad)
        except ss.SyncInterpreterMissing:
            check(True, "cmd[0]=%r -> SyncInterpreterMissing" % bad)
        except Exception as exc:  # noqa: BLE001
            check(False, "cmd[0]=%r -> не то исключение: %r" % (bad, exc))


def test_run_sync_python_not_found_detail():
    """run_sync: python_executable() -> None (frozen без PATH) и
    FileNotFoundError от Popen — оба случая атрибутированы в detail
    «Python не найден в PATH — ...», rc=-1, status='error'."""
    _reset_registry()
    _clear_quitting()
    orig_exe = ss.python_executable
    try:
        ss.python_executable = lambda: None
        res = ss.run_sync("ships")
        check(res.rc == -1 and res.status == "error"
              and res.detail == ss.PYTHON_NOT_FOUND_DETAIL,
              "run_sync + None-интерпретатор: detail = PYTHON_NOT_FOUND_DETAIL (получено rc=%s detail=%r)"
              % (res.rc, res.detail[:80]))
    finally:
        ss.python_executable = orig_exe
        _clear_quitting()
    # FileNotFoundError от самого Popen (exe пропал между поиском и спавном)
    _reset_registry()

    def popen_fne(*a, **kw):
        raise FileNotFoundError("системе не удается найти указанный файл")

    orig = ss.subprocess
    ss.subprocess = _fake_popen_module(popen_fne)
    try:
        res = ss.run_sync("ships")
        check(res.rc == -1 and res.status == "error"
              and res.detail == ss.PYTHON_NOT_FOUND_DETAIL,
              "run_sync + FileNotFoundError Popen: та же атрибуция detail")
    finally:
        ss.subprocess = orig
        _reset_registry()
        _clear_quitting()


def test_fetch_economy_fast_python_not_found():
    """Воркер fetch_economy_fast: интерпретатор не найден — status='error',
    detail с «Python не найден» (подпроцесс не спавнился)."""
    _reset_registry()
    _clear_quitting()
    orig_exe = ss.python_executable
    try:
        ss.python_executable = lambda: None
        res = ss.fetch_economy_fast(123456)
        check(res["status"] == "error" and "Python не найден" in (res["detail"] or ""),
              "fetch_economy_fast: status=error, detail про Python не найден (получено %r)"
              % (res.get("detail"),))
    finally:
        ss.python_executable = orig_exe
        _reset_registry()
        _clear_quitting()


# --------------------------------- Follow-up R3-1: остальные sync-воркеры
# (наблюдение из отчёта 05-review-fixes-E5 подтверждено ГЧ: rebuild_db,
# fetch_mining_data, fetch_equipment_data, fetch_region_data НЕ атрибутировали
# SyncInterpreterMissing/FileNotFoundError/OSError — в frozen-режиме без
# python в PATH исключение уходило наружу воркера Qt-слоя)


def _followup_workers():
    """Четыре воркера follow-up: refresh=True (кэш-ветки пропускаются),
    подпроцесс не спавнится — _run_tracked замокан вызывающим тестом."""
    return [
        ("rebuild_db", lambda: ss.rebuild_db(timeout_s=5)),
        ("fetch_mining_data",
         lambda: ss.fetch_mining_data("TestAnchor", radius_ly=10.0,
                                      refresh=True, timeout_s=5)),
        ("fetch_equipment_data",
         lambda: ss.fetch_equipment_data("TestAnchor", radius_ly=10.0,
                                         refresh=True, timeout_s=5)),
        ("fetch_region_data",
         lambda: ss.fetch_region_data("TestAnchor", 10.0, refresh=True,
                                      timeout_s=5)),
    ]


def _result_status_detail(res):
    """Единый доступ к статусу/detail: SyncResult (rebuild_db) и dict
    (fetch_mining/equipment/region) — разные форматы результатов воркеров."""
    if isinstance(res, dict):
        return res.get("status"), res.get("detail")
    return res.status, res.detail


def test_followup_workers_python_not_found_attributed():
    """Каждый воркер follow-up при мок-_run_tracked, бросющем
    SyncInterpreterMissing: результат-ошибка с «Python не найден» в detail
    (статус 'error'), исключение НЕ пробрасывается; общий OSError
    (не про интерпретатор) атрибутируется форматом воркера («ошибка
    запуска ...»). Штатный путь не затронут (исключительная ветка)."""
    tmp = Path(tempfile.mkdtemp(prefix="ed_sync_followup_"))
    orig_tracked = ss._run_tracked
    orig_dir = ss.region_cache_dir
    try:
        # region_cache_dir замокан — path-хелперы воркеров (local_cache_db_path,
        # mining_cache_dir, equip out_path) работают во временном каталоге
        ss.region_cache_dir = lambda: tmp / "data" / "economy"
        workers = _followup_workers()

        def raise_missing(*a, **kw):
            raise ss.SyncInterpreterMissing(ss.PYTHON_NOT_FOUND_DETAIL)

        ss._run_tracked = raise_missing
        for name, call in workers:
            try:
                res = call()
            except Exception as exc:  # noqa: BLE001
                check(False, "%s: SyncInterpreterMissing пробросился наружу: %r"
                      % (name, exc))
                continue
            status, detail = _result_status_detail(res)
            check(status == "error",
                  "%s: статус 'error' (получено %r)" % (name, status))
            check("Python не найден" in (detail or ""),
                  "%s: detail содержит «Python не найден» (получено %r)"
                  % (name, (detail or "")[:100]))

        def raise_oserror(*a, **kw):
            raise PermissionError("доступ запрещён (мок)")

        ss._run_tracked = raise_oserror
        for name, call in workers:
            try:
                res = call()
            except Exception as exc:  # noqa: BLE001
                check(False, "%s: OSError пробросился наружу: %r" % (name, exc))
                continue
            status, detail = _result_status_detail(res)
            check(status == "error",
                  "%s (общий OSError): статус 'error' (получено %r)"
                  % (name, status))
            check("ошибка запуска" in (detail or ""),
                  "%s (общий OSError): detail атрибутирует сбой запуска "
                  "(получено %r)" % (name, (detail or "")[:100]))
    finally:
        ss._run_tracked = orig_tracked
        ss.region_cache_dir = orig_dir
        shutil.rmtree(tmp, ignore_errors=True)
        _reset_registry()
        _clear_quitting()


def test_rebuild_db_quit_guard_no_stale_state():
    """Follow-up к R1-P2-2 для rebuild_db: при закрывающемся приложении
    _run_tracked возвращает rc=-1 + QUIT_INTERRUPTED_DETAIL (без исключения) —
    статус 'error' без доверия sync_state.json (устаревшее состояние
    могло бы дать 'ok'; тот же guard, что в run_sync)."""
    orig_tracked = ss._run_tracked
    try:
        class _QuitProc:
            returncode = -1
            stdout = ""
            stderr = ss.QUIT_INTERRUPTED_DETAIL

        ss._run_tracked = lambda cmd, timeout_s: _QuitProc()
        res = ss.rebuild_db(timeout_s=5)
        check(res.status == "error" and res.rc == -1,
              "rebuild_db при quit: rc=-1, статус 'error' "
              "(получено rc=%s статус=%s)" % (res.rc, res.status))
        check(ss.QUIT_INTERRUPTED_DETAIL in (res.detail or ""),
              "rebuild_db при quit: detail = QUIT_INTERRUPTED_DETAIL "
              "(получено %r)" % (res.detail or "")[:100])
    finally:
        ss._run_tracked = orig_tracked
        _reset_registry()
        _clear_quitting()


def test_quit_flag_does_not_break_normal_spawn_path():
    """Без флага _run_tracked работает как прежде (мок Popen: спавн состоялся,
    возврат CompletedProcess) — правки не сломают штатный путь."""
    _reset_registry()
    _clear_quitting()

    class FakeProc:
        pid = 1
        returncode = 0

        def communicate(self, timeout=None):
            return "out", "err"

    popen_calls = []

    def popen_ok(*a, **kw):
        popen_calls.append((a, kw))
        return FakeProc()

    orig = ss.subprocess
    ss.subprocess = _fake_popen_module(popen_ok)
    try:
        proc = ss._run_tracked([sys.executable, "-c", "pass"], 5)
        check(len(popen_calls) == 1, "штатный путь: Popen вызван 1 раз")
        check(proc.returncode == 0 and proc.stdout == "out" and proc.stderr == "err",
              "штатный путь: CompletedProcess как раньше")
    finally:
        ss.subprocess = orig
        _reset_registry()
        _clear_quitting()


# ------------------------------------------------------------------ запуск


def main() -> int:
    tests = [test_mark_app_quitting_contract,
             test_run_tracked_no_spawn_after_quit,
             test_terminate_active_not_affected_by_flag,
             test_run_sync_quit_returns_error_result,
             test_paths_frozen_without_python_returns_none,
             test_run_tracked_missing_interpreter_raises,
             test_run_sync_python_not_found_detail,
             test_fetch_economy_fast_python_not_found,
             test_followup_workers_python_not_found_attributed,
             test_rebuild_db_quit_guard_no_stale_state,
             test_quit_flag_does_not_break_normal_spawn_path]
    try:
        for fn in tests:
            fn()
            print("PASS %s" % fn.__name__)
    finally:
        _clear_quitting()
        _reset_registry()
    print("test_sync_quit_race: %d checks OK" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())