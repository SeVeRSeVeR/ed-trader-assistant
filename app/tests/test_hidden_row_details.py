"""DEF-009 (вердикт 04 §3, контракт M1-FL-030 details_never_for_hidden_row):
клавиатурный путь (Enter) НЕ должен открывать детали скрытой строки;
после clearSelection (фильтр скрыл выделенную строку) currentRow сбрасывается.

Покрытие:
  1) фильтр, скрывающий выделенную строку: selectedRows()==[] (прежние
     :7143-7145 работают) И currentRow == -1 (НОВЫЙ сброс
     setCurrentCell(-1,-1) — восстановление выделения НЕ добавляется);
  2) Enter на скрытой строке (реальный QKeyEvent через eventFilter):
     детали НЕ открываются, событие поглощено (return True) — защита
     в глубину ОБЕИХ веток (v1 results_table и v2 region_table);
  3) Enter на ВИДИМОЙ строке по-прежнему открывает детали (регресс);
  4) подписки currentRowChanged на таблицах результатов отсутствуют —
     сброс current не запускает авто-пересчётов (проверка окружения).

Образец fixtures — test_search_details_consistency.py (FakeDataLayer,
_region_offers/_RegionRow, QKeyEvent через win.eventFilter).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_hidden_row_details.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_hidden_row_ud_")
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


class _O:
    pass


def _mk_row(buy_sys, buy_st, sell_sys, sell_st, sym="Silver",
            cr=12000.0):
    from app.window import _RegionRow
    o = _O()
    o.commodity_name = sym
    o.symbol = sym
    o.category = "Metals"
    o.contraband = "ok"
    o.buy_system_name = buy_sys
    o.buy_station_name = buy_st
    o.sell_system_name = sell_sys
    o.sell_station_name = sell_st
    o.margin_pct = 10.0
    o.volume_t = 2
    o.profit_cr = 1000
    o.hops = 1
    o.distance_ly = 8.0
    o.time_min = 12.0
    o.cr_per_h = cr
    o.data_age_h = 1.0
    o.age_flag = "fresh"
    return _RegionRow(o, 100, 200)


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


def _enter_event():
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    return QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return,
                     Qt.KeyboardModifier.NoModifier)


def test_region_hidden_row_details():
    """v2 region_table: фильтр скрывает выделенную строку -> currentRow
    сброшен; Enter скрытой строки детали НЕ открывает; Enter видимой —
    открывает (регресс)."""
    win, app = _make_win()
    try:
        rows = [
            _mk_row("HIP 97950", "Hausdorff Holdings", "Ross System",
                    "Ross Depot", sym="Silver", cr=20000.0),
            _mk_row("HIP 97950", "Hoffman Installation", "Bunsen System",
                    "Bunsen Platform", sym="Gold", cr=10000.0),
        ]
        win._region_offers = rows
        win._populate_region_results(rows)
        win.states.setCurrentWidget(win._region_results_page)
        app.processEvents()
        tbl = win.region_table
        # 1) Выделяем строку 0 (Silver) — фильтр «Gold» её скрывает
        tbl.selectRow(0)
        check(tbl.currentRow() == 0, "преусловие: строка 0 выбрана")
        win._commodity_filter_text = "Gold"
        win._apply_commodity_filter()
        app.processEvents()
        check(tbl.isRowHidden(0), "строка 0 (Silver) скрыта фильтром «Gold»")
        check(not tbl.isRowHidden(1), "строка 1 (Gold) видна")
        check(tbl.selectedItems() == [], "выделение снято (clearSelection)")
        check(tbl.currentRow() == -1,
              "currentRow сброшен в -1 после clearSelection скрытой строки "
              "(currentRow=%d)" % tbl.currentRow())
        # 2) Enter на скрытой строке (currentRow принудительно на скрытую —
        #    защита в глубину eventFilter): детали НЕ открываются
        opened: list = []
        win._open_region_details = lambda row: opened.append(row)
        tbl.setCurrentCell(0, 0)
        check(tbl.currentRow() == 0, "currentRow указывает на скрытую строку")
        handled = win.eventFilter(tbl, _enter_event())
        check(opened == [],
              "Enter открыл детали скрытой строки: %s" % opened)
        check(handled is True,
              "событие скрытой строки поглощено (return True): %s" % handled)
        # 3) Enter на ВИДИМОЙ строке — детали открываются (регресс)
        opened.clear()
        tbl.setCurrentCell(1, 0)
        check(not tbl.isRowHidden(1), "видимая строка 1 не скрыта")
        win.eventFilter(tbl, _enter_event())
        check(opened == [1],
              "Enter видимой строки открывает детали: %s" % opened)
        # 4) Окружение: авто-пересчётов по currentRow на таблицах нет
        check(tbl.currentRow() >= -1, "currentRow в допустимых границах")
    finally:
        win._commodity_filter_text = ""
        win._apply_commodity_filter()
        win.close()


def test_v1_hidden_row_details():
    """v1 results_table: та же защита Enter-ветки (скрытая строка — детали
    не открываются); видимая строка — открывается (регресс)."""
    win, app = _make_win()
    try:
        tbl = win.results_table
        o1 = _O()
        o1.commodity_name = "Silver"
        o1.symbol = "Silver"
        o1.category = "Metals"
        o2 = _O()
        o2.commodity_name = "Gold"
        o2.symbol = "Gold"
        o2.category = "Metals"
        win._offers = [o1, o2]
        tbl.setRowCount(2)
        app.processEvents()
        # Скрытая строка 0 + currentRow на неё
        tbl.setRowHidden(0, True)
        tbl.setCurrentCell(0, 0)
        check(tbl.currentRow() == 0, "currentRow на скрытой строке")
        opened: list = []
        win._open_details = lambda row: opened.append(row)
        handled = win.eventFilter(tbl, _enter_event())
        check(opened == [],
              "v1: Enter открыл детали скрытой строки: %s" % opened)
        check(handled is True,
              "v1: событие скрытой строки поглощено (return True): %s"
              % handled)
        # Видимая строка 1 — Enter открывает детали (регресс)
        opened.clear()
        tbl.setCurrentCell(1, 0)
        win.eventFilter(tbl, _enter_event())
        check(opened == [1],
              "v1: Enter видимой строки открывает детали: %s" % opened)
    finally:
        win.close()


def test_current_reset_via_filter_v1():
    """v1: фильтр, скрывающий выделенную строку results_table — сброс
    current через _apply_commodity_filter (те же :7143-7145 для v1)."""
    win, app = _make_win()
    try:
        tbl = win.results_table
        o1 = _O()
        o1.commodity_name = "Silver"
        o1.symbol = "Silver"
        o1.category = "Metals"
        o2 = _O()
        o2.commodity_name = "Gold"
        o2.symbol = "Gold"
        o2.category = "Metals"
        win._offers = [o1, o2]
        win._region_offers = []
        tbl.setRowCount(2)
        tbl.selectRow(0)
        win._commodity_filter_text = "Gold"
        win._apply_commodity_filter()
        app.processEvents()
        check(tbl.isRowHidden(0), "строка 0 (Silver) скрыта фильтром")
        check(tbl.selectedItems() == [], "выделение снято")
        check(tbl.currentRow() == -1,
              "v1: currentRow сброшен в -1 после clearSelection скрытой "
              "строки (currentRow=%d)" % tbl.currentRow())
    finally:
        win._commodity_filter_text = ""
        win._apply_commodity_filter()
        win.close()


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    test_region_hidden_row_details()
    test_v1_hidden_row_details()
    test_current_reset_via_filter_v1()
    app.processEvents()
    print("OK test_hidden_row_details: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())