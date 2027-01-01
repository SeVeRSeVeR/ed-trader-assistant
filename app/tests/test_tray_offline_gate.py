"""T-3 (волна W6-A, P2-3 ревью R2): offline-гейт трей-пути синхронизации.

Что было (замер `_scratch/night30-lab/w6a_t3_offline_measure.py`, ДО
фика): UI-путь `MainWindow._start_sync` гейтнут offline (window.py:
11083-11091, «offline = 0 сети ВСЕГДА», вердикт 05 §4.3 п.2), а трей-
путь «Синхронизировать…» → `SyncDialog` → `_launch_modules` →
`bridge.sync` → `_SyncWorker`/`run_sync` (app/main.py:152-169 — у
`SyncBridge.sync` offline-гейта НЕТ, только проверка `_busy`) — не был:
клик в трее в режиме «Только сохранённые данные (без сети)» доводил
сеть (подпроцесс tools/sync). Замер показал: `bridge.sync` вызывается
в offline (путь B — ДЕФЕКТ ПОДТВЕРЖДЁН); трей-путь РЕГИОНА гейтнут
внутри `sync_region` (window.py:6851-6858, путь A — ОПРОВЕРГНУТО, 0
воркеров/спавнов).

Что проверяется:
  1. offline + `_open_sync_dialog` — диалог НЕ создаётся, честный
     баллун (называет режим и путь в настройки), 0 вызовов bridge.sync;
  2. offline + `_launch_modules` — 0 вызовов bridge.sync, честный
     баллун, 0 спавнов подпроцессов (tripwire sync_service._run_tracked);
  3. offline + повтор CR-8 (`_retried=True`) — тот же гейт;
  4. fail-safe: сбой провайдера режима → offline (0 запусков);
     провайдера нет (фейк-окно без `_economy_mode`) → гейт не срабатывает;
  5. КОНТРОЛЬ — трей-путь региона: гейт уже есть внутри `sync_region`
     (window.py:6851-6858): offline → 0 воркеров, 0 спавнов, честное
     сообщение окна region_tray_message;
  6. не-offline (hybrid) — запуск модуля идёт как прежде (bridge.sync
     вызван) — гейт не ломает нормальный путь.

Красный до (зонд `_scratch/night30-lab/w6a_t3_redprobe.py`): с
предфиксовым app/tray.py (HEAD) проверки 1-3 падают — bridge.sync
вызывается в offline.

Сеть не используется; профиль — временный; реальные настройки/журналы
игрока не трогаются.
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_TMP = tempfile.mkdtemp(prefix="ed_tray_offline_gate_")
os.environ.setdefault("ED_TRADER_USER_DATA", str(Path(_TMP) / "userdata"))
_JDIR = Path(_TMP) / "journal_empty"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = 0
OFFLINE_MARK = "Только сохранённые данные (без сети)"


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


class FakeWindow:
    """Фейк-окно трея: режим экономики + счётчик вызовов bridge.sync
    не нужен (счётчик живёт в FakeBridge)."""
    raise_mode = False

    def __init__(self):
        from PySide6.QtCore import QObject, Signal
        # Signal требует QObject-родителя — создаём его в __init__ класса
        self._sig_holder = _SigHolder()
        self.new_offers_found = self._sig_holder.new_offers_found
        self.mode = "hybrid"

    def _economy_mode(self):
        if FakeWindow.raise_mode:
            raise RuntimeError("сбой провайдера режима")
        return self.mode


class _SigHolder:
    def __init__(self):
        from PySide6.QtCore import QObject, Signal

        class _H(QObject):
            new_offers_found = Signal(list)

        self._h = _H()
        self.new_offers_found = self._h.new_offers_found


class PlainWindow:
    """Окно БЕЗ `_economy_mode` — провайдера режима нет."""

    def __init__(self):
        self._sig_holder = _SigHolder()
        self.new_offers_found = self._sig_holder.new_offers_found


class FakeBridge:
    def __init__(self):
        self.calls = []

    def sync(self, module, background=False):
        self.calls.append(module)
        return True


class TrayRecorder:
    def __init__(self):
        self.messages = []

    def showMessage(self, title, text, icon=None, ms=None):
        self.messages.append((title, text))


def _make_tray(window):
    """TrayController на фейковом окне (образец _make_tray из
    test_tray_doubleclick_restore.py); isSystemTrayAvailable замокан;
    tray подменён рекордером баллунов."""
    from PySide6.QtWidgets import QApplication, QSystemTrayIcon
    from app.settings import default_settings
    from app.tray import TrayController

    app = QApplication.instance() or QApplication([])
    orig = QSystemTrayIcon.isSystemTrayAvailable
    QSystemTrayIcon.isSystemTrayAvailable = staticmethod(lambda: True)
    try:
        tc = TrayController(app, window, None, default_settings())
    finally:
        QSystemTrayIcon.isSystemTrayAvailable = orig
    tc.tray = TrayRecorder()
    return tc


def _attach(tc, bridge):
    tc._bridge = bridge
    return bridge


def _last_text(tc):
    return tc.tray.messages[-1][1] if tc.tray.messages else ""


def main():
    from app import sync_service
    import app.tray as tray_mod

    # tripwire: любой спавн подпроцесса — провал проверки.
    spawned = []
    orig_run_tracked = sync_service._run_tracked

    def _tripwire(*a, **k):
        spawned.append(a)
        raise AssertionError("tripwire: спавн подпроцесса в offline!")

    sync_service._run_tracked = _tripwire

    # шпион SyncDialog: Construction = провал offline-гейта диалога.
    dialog_spawns = []

    class _DialogSpy:
        DialogCode = type("DC", (), {"Accepted": 1})

        def __init__(self, parent=None):
            dialog_spawns.append(parent)

        def exec(self):
            return 0  # != Accepted — до запуска не дойдёт даже без гейта

        def selected(self):
            return []

    orig_dialog = tray_mod.SyncDialog
    tray_mod.SyncDialog = _DialogSpy

    win = FakeWindow()
    win.mode = "offline"
    tc = _make_tray(win)
    try:
        # 1. offline: «Синхронизировать…» — диалог не создаётся, баллун.
        bridge = _attach(tc, FakeBridge())
        tc._open_sync_dialog()
        check(not dialog_spawns,
              "T-3: offline — SyncDialog всё равно создан (%d)"
              % len(dialog_spawns))
        check(bridge.calls == [],
              "T-3: offline — bridge.sync вызван: %r" % (bridge.calls,))
        check(OFFLINE_MARK in _last_text(tc) and "Настройки" in _last_text(tc),
              "T-3: offline — баллун нечестный/без пути в настройки: %r"
              % (tc.tray.messages,))

        # 2. offline: _launch_modules — 0 bridge.sync, 0 спавнов.
        bridge.calls = []
        tc.tray.messages = []
        tc._launch_modules(["spansh_economy"])
        check(bridge.calls == [],
              "T-3: offline — bridge.sync вызван из _launch_modules: %r"
              % (bridge.calls,))
        check(spawned == [],
              "T-3: offline — спавн подпроцесса: %r" % (spawned,))
        check(OFFLINE_MARK in _last_text(tc),
              "T-3: offline — нет честного баллуна: %r"
              % (tc.tray.messages,))

        # 3. offline: повтор CR-8 — тот же гейт.
        bridge.calls = []
        tc._launch_modules(["spansh_economy", "ed_db"], _retried=True)
        check(bridge.calls == [],
              "T-3: offline — повтор CR-8 пробил гейт: %r" % (bridge.calls,))

        # 4a. fail-safe: провайдер режима падает → offline.
        FakeWindow.raise_mode = True
        try:
            tc_boom = _make_tray(FakeWindow())
            b_boom = _attach(tc_boom, FakeBridge())
            tc_boom._launch_modules(["spansh_economy"])
            check(b_boom.calls == [] and OFFLINE_MARK in _last_text(tc_boom),
                  "T-3: сбой провайдера не трактуется как offline — запуск "
                  "состоялся: %r" % (b_boom.calls,))
        finally:
            FakeWindow.raise_mode = False

        # 4b. провайдера нет — гейт НЕ срабатывает (нормальный путь).
        tc_plain = _make_tray(PlainWindow())
        b_plain = _attach(tc_plain, FakeBridge())
        tc_plain._launch_modules(["spansh_economy"])
        check(b_plain.calls == ["spansh_economy"],
              "T-3: гейт сработал без провайдера режима — нормальный путь "
              "сломан: %r" % (b_plain.calls,))

        # 6. hybrid: запуск модуля идёт как прежде.
        win.mode = "hybrid"
        bridge.calls = []
        tc.tray.messages = []
        tc._launch_modules(["spansh_economy"])
        check(bridge.calls == ["spansh_economy"],
              "гейт сломал нормальный (hybrid) путь: %r" % (bridge.calls,))
    finally:
        tray_mod.SyncDialog = orig_dialog
        sync_service._run_tracked = orig_run_tracked

    # 5. КОНТРОЛЬ: трей-путь РЕГИОНА (гейт внутри sync_region, window.py:
    #    6851-6858) — offline → 0 воркеров/спавнов, честное сообщение.
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    settings = default_settings()
    settings.economy_mode = "offline"
    win2 = MainWindow(FakeDataLayer(), settings, None)
    worker_calls = []
    region_msgs = []
    try:
        orig_worker = win2._start_region_sync_worker
        win2._start_region_sync_worker = (
            lambda *a, **k: worker_calls.append(a) or True)
        win2.region_tray_message.connect(
            lambda title, text: region_msgs.append((title, text)))
        tc_region = _make_tray(win2)
        tc_region._sync_region()
        check(worker_calls == [],
              "трей-регион в offline запустил воркер: %r" % (worker_calls,))
        check(spawned == [],
              "трей-регион в offline спавнил подпроцесс: %r" % (spawned,))
        check(region_msgs and OFFLINE_MARK in region_msgs[-1][1],
              "трей-регион в offline не дал честного сообщения: %r"
              % (region_msgs,))
    finally:
        win2.close()

    print("OK test_tray_offline_gate: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())