"""F6 (пакет фич 2026-12-29, волна 2): offline-гейт фонового QTimer экономики.

Фоновый таймер (main.py: QTimer 60 с -> SyncBridge.check_background) в режиме
«только сохранённые данные» (settings.economy_mode == "offline") НЕ делает
сетевых обращений: гейт стоит ДО любых сетевых вызовов (и в эконом-ветке,
и в ветке авто-синка региона — у планировщика региона свой гейт в due()).

Проверки:
  1) матрица режимов: hybrid/sync_first — запуск фона состоялся (гейт не
     мешает), offline — check_background False и синк НЕ запускался;
  2) блокировка сокета/подпроцесса: в offline таймер не достигает ни сети,
     ни запуска sync-подпроцесса (сигнал sync_started не emit'ился);
     в online запуск состоялся (гейт не мешает) — подпроцесс с заблокированным
     Popen безопасно завершается ошибкой, UI-поток не блокируется;
  3) background_info(): в offline due=False (честный статус UI), в online —
     due=True;
  4) провайдер не задан — гейт не срабатывает (обратная совместимость).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_background_economy_offline_gate.py
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_bg_gate_ud_")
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


def _qapp():
    from PySide6.QtCore import QCoreApplication
    return QCoreApplication.instance() or QCoreApplication([])


def _bridge_with_due_bg():
    """SyncBridge + планировщик, который ВСЕГДА «due» (решение о запуске
    принимает check_background — гейт должен стоять выше due())."""
    from app.main import SyncBridge

    class _AlwaysDue:
        def __init__(self):
            self.launches = 0

        def due(self, state=None):
            return True

        def note_launch(self):
            self.launches += 1

    bridge = SyncBridge()
    bg = _AlwaysDue()
    bridge.attach_background(bg)
    calls = []
    bridge.sync = lambda module, background=False: (
        calls.append((module, background)), True)[1]
    return bridge, bg, calls


def test_gate_mode_matrix():
    """F6 п.1: hybrid/sync_first — запуск фона состоялся; offline — тишина."""
    bridge, bg, calls = _bridge_with_due_bg()
    mode = {"m": "hybrid"}
    bridge.set_economy_mode_provider(lambda: mode["m"])
    check(bridge.check_background() is True
          and calls == [("economy", True)],
          "online (hybrid): фоновый синк запущен: %s" % calls)
    calls.clear()
    mode["m"] = "sync_first"
    check(bridge.check_background() is True
          and calls == [("economy", True)],
          "sync_first: гейт не мешает: %s" % calls)
    calls.clear()
    mode["m"] = "offline"
    check(bridge.check_background() is False and calls == [],
          "offline: таймер НЕ запускает синк: %s" % calls)
    check(bridge.check_background() is False and calls == [],
          "offline: повторный тик — всё равно тишина")


def test_background_info_offline_honest():
    """F6 п.3: статус UI в offline — due False (запуск всё равно запрещён)."""
    bridge, bg, calls = _bridge_with_due_bg()
    mode = {"m": "hybrid"}
    bridge.set_economy_mode_provider(lambda: mode["m"])
    check(bridge.background_info() == {"due": True, "running": False},
          "online: due=True")
    mode["m"] = "offline"
    check(bridge.background_info() == {"due": False, "running": False},
          "offline: due=False (честный статус)")


def test_no_provider_gate_inactive():
    """F6 п.4: провайдер не задан — поведение как раньше (гейт не срабатывает)."""
    bridge, bg, calls = _bridge_with_due_bg()
    check(bridge.check_background() is True and calls == [("economy", True)],
          "без провайдера запуск состоялся")


def test_socket_blocked_offline_timer():
    """F6 п.2: блокировка сокета и запуска подпроцессов — offline таймер не
    трогает ни сеть, ни sync-путь; online запуск состоялся и воркер с
    заблокированным Popen безопасно завершился ошибкой (UI не блокировался)."""
    from PySide6.QtCore import QThreadPool
    import app.main as mmod
    import app.sync_service as ss
    from app.sync_service import BackgroundEconomySync

    qapp = _qapp()
    started = []

    def _boom_socket(*a, **k):
        raise AssertionError("сетевой вызов в офлайн-тесте недопустим")

    def _boom_popen(*a, **k):
        raise OSError("сеть/подпроцесс заблокированы тестом F6")

    # STATE_FILE — в=temp-каталог: ветка ошибки Popen пишет сбой состояния
    # в sync_state.json; реаль data/ теста не касается.
    tmp_state = Path(_UD) / "sync_state_test.json"
    orig = (socket.socket, socket.create_connection, socket.getaddrinfo,
            subprocess.Popen, ss.get_status, ss.STATE_FILE)
    socket.socket = _boom_socket
    socket.create_connection = _boom_socket
    socket.getaddrinfo = _boom_socket
    subprocess.Popen = _boom_popen
    ss.get_status = lambda: {"spansh_economy": {"last_sync": None}}
    ss.STATE_FILE = tmp_state
    try:
        bridge = mmod.SyncBridge()
        bridge.attach_background(BackgroundEconomySync(
            interval_hours=12.0, min_interval_hours=0))
        bridge.sync_started.connect(lambda m: started.append(m))
        mode = {"m": "offline"}
        bridge.set_economy_mode_provider(lambda: mode["m"])
        # планировщик реального типа: due() при offline всегда False
        check(bridge.background_due() is False,
              "offline: background_due False до обращения к кэшу")
        check(bridge.check_background() is False,
              "offline: check_background False")
        check(started == [], "offline: sync_started НЕ emit'ился: %s" % started)
        check(bridge.is_busy is False, "offline: пул не занят")
        # online: гейт не мешает — запуск состоялся (Popen заблокирован,
        # воркер вернёт error; важно, что запуск СОСТОЯЛСЯ)
        mode["m"] = "hybrid"
        check(bridge.check_background() is True,
              "online: check_background True")
        check(started == ["economy"],
              "online: sync_started emit'ился: %s" % started)
        deadline = time.time() + 20.0
        while bridge.is_busy and time.time() < deadline:
            QThreadPool.globalInstance().waitForDone(500)
            qapp.processEvents()
        check(not bridge.is_busy,
              "online: воркер с заблокированным Popen завершился (error), "
              "UI-поток не завис")
    finally:
        (socket.socket, socket.create_connection, socket.getaddrinfo,
         subprocess.Popen, ss.get_status, ss.STATE_FILE) = orig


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