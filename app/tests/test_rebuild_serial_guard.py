"""N1 (вечерний batch 2026-12-29, QA-1B §7.2 / QA-1A §5 п.5): сериализация
пересборок ed.db в sync_service.rebuild_db + честная обработка занятого
лока build_db (DbLockBusyError).

Проверки:
  1) два параллельных rebuild_db в одном процессе СЕРИАЛИЗУЮТСЯ: второй
     стартует только после завершения первого (порядок марок/запусков —
     строго по завершению; busy-подпроцесс не пишет «error» поверх «ok»);
  2) busy-вывод подпроцесса (маркер «уже выполняется другим процессом»)
     при rc!=0 -> причина «Пересборка отложена» ПЕРВАЯ в detail;
     сервис НЕ дублирует mark в sync_state (mark за итог пишет
     владеющая лок пересборка);
  3) маркер при rc==0 игнорируется (успешная пересборка — detail без
     «отложена»);
  4) после исключения (таймаут build_callable) гейт ОСВОБОЖДЁН: следующий
     rebuild_db не висит и работает штатно.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_rebuild_serial_guard.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_rebuild_serial_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)
_JD = os.path.join(_UD, "empty_journal")
os.makedirs(_JD, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JD)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


# Маркер busy-сообщения build_db — дословно из tools/knowledge/build_db.py
# (_busy_message): «Пересборка knowledge/ed.db уже выполняется другим
# процессом (PID=..., старт ...); ожидание ... с истекло — ...»
_BUSY_OUT = ("2026-12-29T10:00:00Z [ed_db] [ed_db] FAILED: Пересборка "
             "knowledge/ed.db уже выполняется другим процессом "
             "(PID=4242, старт 2026-12-29T09:59:00+00:00); ожидание 10 с "
             "истекло — повторите после завершения текущей пересборки.\n")


def test_constants_present():
    """Гейт-константы объявлены в sync_service (имена — контракт теста)."""
    import app.sync_service as ss
    check(hasattr(ss, "_REBUILD_SERIAL"), "_REBUILD_SERIAL объявлен")
    check(isinstance(ss._REBUILD_SERIAL, type(threading.Lock())),
          "_REBUILD_SERIAL — threading.Lock")
    check(float(ss.REBUILD_SERIAL_WAIT_S) > 0,
          "REBUILD_SERIAL_WAIT_S > 0: %s" % ss.REBUILD_SERIAL_WAIT_S)
    check("уже выполняется другим процессом" in ss._REBUILD_BUSY_MARKER,
          "маркер busy совпадает с сообщением build_db._busy_message")


def test_serialization_two_parallel_calls():
    """П.1: второй rebuild_db ждёт завершения первого (порядок запусков
    строго A_start, A_end, B_start, B_end) — гонка марок sync_state
    внутри процесса исключена."""
    import app.sync_service as ss
    order = []
    order_lock = threading.Lock()
    a_entered = threading.Event()
    a_release = threading.Event()

    def _build_a():
        with order_lock:
            order.append("A_start")
        a_entered.set()
        a_release.wait(timeout=20)
        with order_lock:
            order.append("A_end")
        return 0, "ok-a", ""

    def _build_b():
        with order_lock:
            order.append("B_start")
        time.sleep(0.05)
        with order_lock:
            order.append("B_end")
        return 0, "ok-b", ""

    res_a = {}
    thread_a = threading.Thread(
        target=lambda: res_a.update(
            r=ss.rebuild_db(timeout_s=30, build_callable=_build_a)))
    thread_a.start()
    check(a_entered.wait(timeout=10), "пересборка A вошла в build_callable")
    res_b = {}
    thread_b = threading.Thread(
        target=lambda: res_b.update(
            r=ss.rebuild_db(timeout_s=30, build_callable=_build_b)))
    thread_b.start()
    # B должен ждать: пока A не отпущен, B_start не появился
    time.sleep(0.4)
    with order_lock:
        snapshot = list(order)
    check("B_start" not in snapshot,
          "B ждёт завершения A (B_start преждевременен): %s" % snapshot)
    a_release.set()
    thread_a.join(timeout=30)
    thread_b.join(timeout=30)
    check(not thread_a.is_alive() and not thread_b.is_alive(),
          "оба потока завершились")
    with order_lock:
        check(order == ["A_start", "A_end", "B_start", "B_end"],
              "порядок строго по завершению: %s" % order)
    check(res_a.get("r") is not None and res_b.get("r") is not None,
          "SyncResult возвращены обоим вызовам")
    check(res_a["r"].status == "ok" and res_b["r"].status == "ok",
          "статусы обеих пересборок ok: %s / %s"
          % (res_a["r"].status, res_b["r"].status))


def test_busy_detail_honest_and_no_duplicate_mark():
    """П.2: rc!=0 + маркер busy -> «Пересборка отложена» причина первой;
    сервис НЕ пишет свой mark ed_db (mark за итог — у владеющей лок
    пересборки); статус — error по rc-полу (честно: эта пересборка не
    состоялась)."""
    import app.sync_service as ss
    with tempfile.TemporaryDirectory() as td:
        state_p = Path(td) / "sync_state.json"
        state_p.write_text(json.dumps({}), encoding="utf-8")
        orig = ss.STATE_FILE
        ss.STATE_FILE = state_p
        try:
            res = ss.rebuild_db(
                timeout_s=10,
                build_callable=lambda: (1, _BUSY_OUT, ""))
            check(res.rc == 1, "rc проброшен: %s" % res.rc)
            check(res.status == "error",
                  "status=error (rc=1, state без ok): %s" % res.status)
            check(res.detail.startswith("Пересборка отложена"),
                  "причина «Пересборка отложена» ПЕРВАЯ в detail: %r"
                  % res.detail[:120])
            check("лок занят" in res.detail,
                  "в причине — про занятый лок: %r" % res.detail[:160])
            st = json.loads(state_p.read_text(encoding="utf-8"))
            check("ed_db" not in st,
                  "сервис НЕ дублировал mark ed_db при busy: %r" % st)
        finally:
            ss.STATE_FILE = orig


def test_busy_marker_ignored_on_rc0():
    """П.3: маркер busy при rc==0 игнорируется — успешная пересборка не
    помечается «отложена»."""
    import app.sync_service as ss
    with tempfile.TemporaryDirectory() as td:
        state_p = Path(td) / "sync_state.json"
        state_p.write_text(json.dumps({}), encoding="utf-8")
        orig = ss.STATE_FILE
        ss.STATE_FILE = state_p
        try:
            res = ss.rebuild_db(
                timeout_s=10,
                build_callable=lambda: (0, _BUSY_OUT, ""))
            check(res.status == "ok", "rc=0 -> ok: %s" % res.status)
            check("Пересборка отложена" not in res.detail,
                  "rc=0: detail без «отложена»: %r" % res.detail[:120])
        finally:
            ss.STATE_FILE = orig


def test_guard_released_after_timeout_exception():
    """П.4: после TimeoutExpired в build_callable гейт освобождён —
    следующий rebuild_db работает штатно и быстро (без ожидания)."""
    import app.sync_service as ss
    with tempfile.TemporaryDirectory() as td:
        state_p = Path(td) / "sync_state.json"
        state_p.write_text(json.dumps({}), encoding="utf-8")
        orig = ss.STATE_FILE
        ss.STATE_FILE = state_p
        try:
            def _raise_timeout():
                raise subprocess.TimeoutExpired(cmd="mock", timeout=5)
            res1 = ss.rebuild_db(timeout_s=5, build_callable=_raise_timeout)
            check(res1.status == "error" and res1.rc == -1,
                  "таймаут -> error/rc=-1: %s/%s" % (res1.status, res1.rc))
            st = json.loads(state_p.read_text(encoding="utf-8"))
            check(st.get("ed_db", {}).get("status") == "error",
                  "таймаут: ed_db error записан сервисом: %r" % st.get("ed_db"))
            # гейт свободен: второй вызов не висит
            t0 = time.monotonic()
            res2 = ss.rebuild_db(timeout_s=10,
                                 build_callable=lambda: (0, "ok", ""))
            elapsed = time.monotonic() - t0
            check(res2.status == "ok", "второй вызов ok: %s" % res2.status)
            check(elapsed < 10.0,
                  "гейт освобождён после исключения (elapsed %.2f с)"
                  % elapsed)
            check(ss._REBUILD_SERIAL.acquire(blocking=False),
                  "гейт свободен после всех вызовов")
            ss._REBUILD_SERIAL.release()
        finally:
            ss.STATE_FILE = orig


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("PASS: %s" % t.__name__)
    print("OK: %s — %d проверок" % (Path(__file__).name, CHECKS))
    return 0


if __name__ == "__main__":
    sys.exit(main())