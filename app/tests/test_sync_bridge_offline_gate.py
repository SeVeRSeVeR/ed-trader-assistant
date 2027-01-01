"""Предложение 8 отчёта 06 (`06-final-report.md`): offline-гейт режима
экономики — defense-in-depth В САМОМ `SyncBridge.sync` (`app/main.py`).

До правки обещание «offline = 0 сети ВСЕГДА» держалось только на двух
вызывающих путях: UI (`MainWindow._start_sync`) и трей
(`TrayController._offline_gate`, волна W6-A T-3). Любой новый вызывающий
`bridge.sync(...)` (фоновый таймер экономики, будущая кнопка) мог запустить
сетевой подпроцесс `tools/sync` при выключенном режиме.

Что проверяется (реальный SyncBridge, `_SyncWorker` подменён записывающим
фейком — сетевых вызовов и подпроцессов 0):
1. offline + провайдер режима -> False, воркер НЕ создан, `_busy` не взведён.
2. offline + фоновый вызов (background=True) -> тоже False (тот же инвариант).
3. Сбой провайдера (исключение) -> трактуется как offline (fail-safe), False.
4. hybrid + провайдер -> True, воркер создан ровно один раз (поведение не
   сломано).
5. Без провайдера (standalone/тесты) -> гейт не срабатывает, True.
6. Занятость по-прежнему имеет приоритет над гейтом (False, воркер не создан).
7. Проврезка: в теле `SyncBridge.sync` гейт стоит ДО создания воркера.

Красный до: до правки проверки 1, 2 и 3 падали (offline пропускался в
воркеры), 7 тоже.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_sync_bridge_offline_gate.py
"""
import inspect
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("ED_TRADER_USER_DATA", tempfile.mkdtemp(prefix="ed_gate_"))
os.environ.setdefault("ED_JOURNAL_DIR", tempfile.mkdtemp(prefix="ed_gate_j_"))

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    assert cond, msg


class _FakeSignal:
    """Замена Signal: connect()/emit() ничего не делают."""

    def connect(self, *a, **k):
        pass

    def emit(self, *a, **k):
        pass


class _FakeWorker:
    """Записывающая замена _SyncWorker: 0 сети, 0 подпроцессов."""
    created = 0

    def __init__(self, module, data_layer=None):
        _FakeWorker.created += 1
        self.module = module
        self.finished = _FakeSignal()

    def start(self):
        pass


class _FakePool:
    """Замена QThreadPool: ничего не выполняет, только считает запуски."""
    started = 0

    @staticmethod
    def globalInstance():
        return _FakePool()

    def start(self, runnable, priority=None):
        _FakePool.started += 1


def main():
    from PySide6.QtWidgets import QApplication
    import app.main as m

    app = QApplication.instance() or QApplication([])
    orig_worker = m._SyncWorker
    orig_pool = m.QThreadPool
    m._SyncWorker = _FakeWorker
    m.QThreadPool = _FakePool
    _FakeWorker.created = 0
    _FakePool.started = 0
    try:
        # 1. offline + провайдер -> запрещены, воркер не создан.
        b = m.SyncBridge()
        b.set_economy_mode_provider(lambda: "offline")
        check(b.sync("economy") is False,
              "offline: sync() должен вернуть False (0 сети)")
        check(_FakeWorker.created == 0,
              "offline: воркер создан (%d) — сеть всё же запустилась"
              % _FakeWorker.created)
        check(b.is_busy is False,
              "offline: `_busy` не должен взводиться при запрете")

        # 2. offline + фоновый вызов.
        check(b.sync("economy", background=True) is False,
              "offline (background=True): sync() должен вернуть False")
        check(_FakeWorker.created == 0,
              "offline (background=True): воркер создан")

        # 3. Сбой провайдера -> fail-safe как offline.
        def _boom():
            raise RuntimeError("провайдер упал")

        b2 = m.SyncBridge()
        b2.set_economy_mode_provider(_boom)
        check(b2.sync("economy") is False,
              "сбой провайдера должен трактоваться как offline (fail-safe)")
        check(_FakeWorker.created == 0, "сбой провайдера: воркер создан")

        # 4. hybrid -> поведение прежнее: разрешено, воркер один.
        b3 = m.SyncBridge()
        b3.set_economy_mode_provider(lambda: "hybrid")
        check(b3.sync("economy") is True,
              "hybrid: sync() должен разрешить запуск")
        check(_FakeWorker.created == 1,
              "hybrid: ожидался РОВНО один воркер, получено %d"
              % _FakeWorker.created)
        check(b3.is_busy is True, "hybrid: `_busy` должен взвестись")
        b3._busy = False  # сброс занятости для чистоты следующих кейсов

        # 5. Без провайдера (standalone/тесты) -> гейт не срабатывает.
        b4 = m.SyncBridge()
        check(b4.sync("economy") is True,
              "без провайдера режима гейт не должен срабатывать")
        check(_FakeWorker.created == 2,
              "без провайдера: ожидался второй воркер, получено %d"
              % _FakeWorker.created)
        b4._busy = False

        # 6. Занятость приоритетнее гейта.
        b5 = m.SyncBridge()
        b5.set_economy_mode_provider(lambda: "hybrid")
        b5._busy = True
        check(b5.sync("economy") is False,
              "занятый мост должен отказывать")
        check(_FakeWorker.created == 2,
              "занятый мост: воркер не должен создаваться")

        # 7. Проврезка: гейт ДО создания воркера.
        src = inspect.getsource(m.SyncBridge.sync)
        gate_at = src.find("_economy_offline()")
        worker_at = src.find("_SyncWorker(")
        check(gate_at != -1, "в `SyncBridge.sync` нет вызова `_economy_offline`")
        check(worker_at != -1, "в `SyncBridge.sync` нет создания воркера")
        check(0 < gate_at < worker_at,
              "гейт должен стоять ДО создания воркера "
              "(gate=%d, worker=%d)" % (gate_at, worker_at))
    finally:
        m._SyncWorker = orig_worker
        m.QThreadPool = orig_pool

    print("OK test_sync_bridge_offline_gate: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())