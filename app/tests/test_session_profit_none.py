"""DEF-020 (вердикт 04 §3): _show_session_profit — ПОРЯДОК «формат до
None-проверки» исправлен: сначала None-проверка, потом формат.

game_session.compute_session_profit ГАРАНТИРОВАНно возвращает cr_per_h_* =
None при span_h < 0.05 или отсутствии продаж/сделок (game_session.py:203-204).
До фикса window.py:18513-18518 («{:,.0f}".format(st["cr_per_h_trade"])…»)
выполнялся ДО None-проверки -> TypeError: unsupported format string passed
to NoneType.__format__ (репро D4 def020_session_profit.json на пустом
журнале).

Кейсы: профиль с ПУСТЫМ журналом, вызов _show_session_profit ->
исключение НЕ TypeError; настройки НЕ меняются; честный текст
«не считается (мало времени охвата <3 мин или нет продаж)».

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_session_profit_none.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_session_profit_ud_")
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


def _make_win():
    from PySide6.QtWidgets import QApplication
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    app = QApplication.instance() or QApplication([])
    s = default_settings()
    s.player_system = "HIP 97950"
    s.close_to_tray = False
    win = MainWindow(FakeDataLayer(), s, None)
    win.tabs.setCurrentWidget(win.search_tab)
    win.show()
    app.processEvents()
    t0 = time.time()
    while (win._search_running or win._region_running
           or win._mining_running) and time.time() - t0 < 10:
        app.processEvents()
        time.sleep(0.05)
    app.processEvents()
    return win, app


def test_session_profit_empty_journal_no_typeerror():
    """Пустой журнал: _show_session_profit НЕ падает с TypeError; честный
    текст «не считается…»; настройки НЕ меняются."""
    import app.window as wm
    from app import game_session
    win, app = _make_win()
    captured: list = []
    orig_dialog = wm._show_text_dialog
    wm._show_text_dialog = lambda parent, title, text, **kw: captured.append(
        (title, text))
    try:
        # Пре-условие: журнал пуст -> cr_per_h_* гарантированно None
        data = game_session.read_session_events()
        st = game_session.compute_session_profit(
            data["events"], data.get("file"), data.get("truncated"))
        check(st["cr_per_h_trade"] is None and st["cr_per_h_total"] is None,
              "преусловие: пустой журнал -> cr_per_h_* = None "
              "(trade=%r, total=%r)" % (st["cr_per_h_trade"],
                                        st["cr_per_h_total"]))
        settings_before = dict(win._settings.__dict__)
        err = None
        try:
            win._show_session_profit()
        except TypeError as exc:
            err = exc
        app.processEvents()
        check(err is None,
              "TypeError: unsupported format string passed to "
              "NoneType.__format__ (порядок «формат до None-проверки»): %s"
              % err)
        check(len(captured) == 1, "диалог показан: %d" % len(captured))
        if captured:
            text = captured[0][1]
            check("не считается (мало времени охвата <3 мин или нет продаж)"
                  in text,
                  "честный текст cr_per_h_trade: %r" % text[:400])
            check("не считается" in text,
                  "честный текст cr_per_h_total: %r" % text[:400])
        settings_after = dict(win._settings.__dict__)
        check(settings_before == settings_after,
              "настройки НЕ изменились после вызова")
    finally:
        wm._show_text_dialog = orig_dialog
        win.close()


def test_session_profit_none_branches_present():
    """Статическая проверка порядка: в _show_session_profit ветки None-
    проверки ПРЕДСТОЯТ форматированию обеих пар (grep-ассерт по исходнику —
    карточка DEF-020: «сначала if st[...] is None, иначе формат»)."""
    src = (ROOT / "app" / "window.py").read_text(encoding="utf-8")
    start = src.find("def _show_session_profit(self):")
    check(start >= 0, "_show_session_profit найден")
    body = src[start:start + 4000]
    i_none_trade = body.find('if st["cr_per_h_trade"] is None:')
    i_fmt_trade = body.find('{:,.0f}".format(st["cr_per_h_trade"])')
    i_none_total = body.find('if st["cr_per_h_total"] is None:')
    i_fmt_total = body.find('{:,.0f}".format(st["cr_per_h_total"])')
    check(i_none_trade >= 0 and i_fmt_trade >= 0
          and i_none_trade < i_fmt_trade,
          "cr_per_h_trade: None-проверка (%d) ДО формата (%d)"
          % (i_none_trade, i_fmt_trade))
    check(i_none_total >= 0 and i_fmt_total >= 0
          and i_none_total < i_fmt_total,
          "cr_per_h_total: None-проверка (%d) ДО формата (%d)"
          % (i_none_total, i_fmt_total))


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    test_session_profit_empty_journal_no_typeerror()
    test_session_profit_none_branches_present()
    app.processEvents()
    print("OK test_session_profit_none: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())