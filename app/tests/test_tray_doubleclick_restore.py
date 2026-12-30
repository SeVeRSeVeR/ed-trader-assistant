"""Тест DEF-014 (P2): tray._on_tray_activated — нормализация reason.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_tray_doubleclick_restore.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen и изолированные
ED_TRADER_USER_DATA/ED_JOURNAL_DIR до импорта PySide6/app — образец
test_overlay_tray_and_settings.py:36-46).

Покрытие (04-fix-consensus §3, карточка DEF-014):
  1. _on_tray_activated(QSystemTrayIcon.ActivationReason.DoubleClick)
     -> окно показано (show/raise_/activateWindow — путь _show_window);
  2. _on_tray_activated(2) (raw int — исторический путь доставки)
     -> окно показано (dc.value == 2);
  3. _on_tray_activated(None) -> без показа, без исключения;
  4. Trigger (одинарный клик) / Context (правый клик) -> окно НЕ
     возвращено, без исключения.

Паттерн — _make_tray из test_overlay_tray_and_settings.py:343-356
(TrayController + FakeWindow-счётчик show/raise_/activateWindow;
isSystemTrayAvailable замокана как в test_app_extras.py:143-146;
обработчик вызывается ПРЯМО, без реального трея и мыши).

Сеть не используется; реальные настройки/журналы игрока не трогаются.
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ROOT_TMP = tempfile.mkdtemp(prefix="ed_tray_dc_restore_")
os.environ.setdefault("ED_TRADER_USER_DATA",
                      str(Path(_ROOT_TMP) / "userdata"))
_JDIR = Path(_ROOT_TMP) / "journal_empty"
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))
_JDIR.mkdir(parents=True, exist_ok=True)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _fake_window_class():
    from PySide6.QtCore import QObject, Signal

    class FakeWindow(QObject):
        """Окно со счётчиками show/raise_/activateWindow — путь
        TrayController._show_window (tray.py) трогает ровно их."""
        new_offers_found = Signal(list)

        def __init__(self):
            super().__init__()
            self._overlay = None
            self.show_calls = 0
            self.raise_calls = 0
            self.activate_calls = 0

        def show(self):
            self.show_calls += 1

        def raise_(self):
            self.raise_calls += 1

        def activateWindow(self):
            self.activate_calls += 1

    return FakeWindow


def _make_tray(window):
    """TrayController на фейковом окне (образец _make_tray из
    test_overlay_tray_and_settings.py:343-356); isSystemTrayAvailable
    замокана как в test_app_extras.py:143-146."""
    from PySide6.QtWidgets import QApplication, QSystemTrayIcon
    from app.settings import default_settings
    from app.tray import TrayController

    app = QApplication.instance() or QApplication([])
    orig = QSystemTrayIcon.isSystemTrayAvailable
    QSystemTrayIcon.isSystemTrayAvailable = staticmethod(lambda: True)
    try:
        return TrayController(app, window, None, default_settings())
    finally:
        QSystemTrayIcon.isSystemTrayAvailable = orig


def _call_activated(tc, reason):
    """Прямой вызов обработчика; возвращает (shown, exc_text).
    Исключение из обработчика превращается в ТЕКСТ — красный прогон
    падает на УТВЕРЖДЕНИИ, а не крашем."""
    try:
        tc._on_tray_activated(reason)
    except Exception as exc:
        return False, "%s: %s" % (type(exc).__name__, exc)
    return tc._window.show_calls > 0, None


# ------------------------------------------- 1. enum DoubleClick -> показ


def test_doubleclick_enum_shows_window():
    from PySide6.QtWidgets import QSystemTrayIcon
    FakeWindow = _fake_window_class()
    win = FakeWindow()
    tc = _make_tray(win)
    reason = QSystemTrayIcon.ActivationReason.DoubleClick
    shown, exc = _call_activated(tc, reason)
    check(exc is None,
          "enum DoubleClick: обработчик без исключения (получено: %s)" % exc)
    check(shown, "окно не восстановлено: visible=False "
                 "(enum DoubleClick -> _show_window)")
    check(win.show_calls == 1 and win.raise_calls == 1
          and win.activate_calls == 1,
          "путь _show_window: show/raise_/activateWindow — по 1 вызову "
          "(%d/%d/%d)" % (win.show_calls, win.raise_calls,
                          win.activate_calls))


# ------------------------------- 2. raw int 2 -> показ (истор. путь V4)


def test_doubleclick_raw_int_shows_window():
    FakeWindow = _fake_window_class()
    win = FakeWindow()
    tc = _make_tray(win)
    shown, exc = _call_activated(tc, 2)
    check(exc is None,
          "raw int 2: обработчик без исключения (получено: %s)" % exc)
    check(shown, "окно не восстановлено: visible=False "
                 "(raw int 2 == ActivationReason.DoubleClick.value)")
    check(win.show_calls == 1 and win.raise_calls == 1
          and win.activate_calls == 1,
          "путь _show_window: show/raise_/activateWindow — по 1 вызову")


# ------------------------------------- 3. None -> без показа, без raise


def test_none_reason_no_show_no_raise():
    FakeWindow = _fake_window_class()
    win = FakeWindow()
    tc = _make_tray(win)
    shown, exc = _call_activated(tc, None)
    check(exc is None,
          "None: обработчик без исключения (получено: %s)" % exc)
    check(not shown, "None: окно НЕ показано")


# ------------------ 4. одинарный/правый клик — окно НЕ возвращено
# (в этой версии PySide6 ActivationReason: Unknown/Context/DoubleClick/
# Trigger/MiddleClick; Trigger — одинарный клик, Context — правый)


def test_single_and_right_click_not_restored():
    from PySide6.QtWidgets import QSystemTrayIcon
    FakeWindow = _fake_window_class()
    win = FakeWindow()
    tc = _make_tray(win)
    cases = [
        ("Trigger (одинарный клик)",
         QSystemTrayIcon.ActivationReason.Trigger),
        ("Context (правый клик)",
         QSystemTrayIcon.ActivationReason.Context),
    ]
    for name, reason in cases:
        win.show_calls = win.raise_calls = win.activate_calls = 0
        shown, exc = _call_activated(tc, reason)
        check(exc is None,
              "%s: обработчик без исключения (получено: %s)" % (name, exc))
        check(not shown, "%s: окно НЕ возвращено" % name)


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    for t in tests:
        t()
        print("OK: %s" % t.__name__)
    print("RESULT: PASS — %d проверок в %d тестах" % (CHECKS, len(tests)))
    return 0


if __name__ == "__main__":
    sys.exit(main())