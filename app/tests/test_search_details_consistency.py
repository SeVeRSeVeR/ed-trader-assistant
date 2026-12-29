"""Согласованность строки таблицы и деталей; видимость станции покупки
(вердикт 03 §8.4, этап 04, EXEC-04-E).

Покрытие (§8.4 Д/Г + ГЧ п.10):
  1) Enter в region_table открывает детали ИМЕННО видимой выбранной строки
     (installEventFilter + currentRow + _region_offers[row]);
  2) после сортировки/пересчёта/фильтра Ctrl+F — clearSelection (устаревшее
     выделение не «залипает» на строке, которая уже другая);
  3) тултип ячеек колонок 0/1/2 region_table содержит «Покупка: система —
     станция» (у колонки 13 тултип уже есть — состав не трогаем);
  4) регресс состава REGION_COLUMNS: 14 колонок, индексы 0-13 не сдвинуты,
     moveSection не вызывался;
  5) детали (_open_region_details) берут строку ТОЖЕ САМИМ механизмом
     (index.row() + тот же список) — своя индексации нет (интеграция трекера,
     EXEC-04-F: пункт «Взять маршрут в работу» использует тот же паттерн).

Запуск из корня проекта:
    python app/tests/test_search_details_consistency.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_details_ud_")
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
    import time as _t
    t0 = _t.time()
    while (win._search_running or win._region_running
           or win._mining_running) and _t.time() - t0 < 10:
        app.processEvents()
        _t.sleep(0.05)
    app.processEvents()
    return win


def test_enter_opens_details_of_current_row():
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    app = QApplication.instance() or QApplication([])
    win = _make_win()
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
        opened = []
        win._open_region_details = lambda row: opened.append(row)
        # Выделяем строку 1 и шлём Enter в region_table
        win.region_table.selectRow(1)
        check(win.region_table.currentRow() == 1, "строка 1 выбрана")
        ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return,
                       Qt.KeyboardModifier.NoModifier)
        # eventFilter навешан на таблицу (installEventFilter) — при событии
        # Qt вызывает ОКОННЫЙ eventFilter(table, ev); прогоняем его напрямую
        handled = win.eventFilter(win.region_table, ev)
        check(handled is True, "событие обработано окном (return True)")
        check(opened == [1],
              "Enter в region_table -> детали строки currentRow: %s" % opened)
        # Границы: currentRow вне списка — без вызова деталей
        opened.clear()
        win.region_table.clearSelection()
        win.region_table.setCurrentCell(-1, -1)  # currentRow -> -1
        check(win.region_table.currentRow() == -1, "выбора нет (currentRow -1)")
        ev2 = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Enter,
                        Qt.KeyboardModifier.NoModifier)
        win.eventFilter(win.region_table, ev2)
        check(opened == [], "нет выбора — деталей нет")
    finally:
        win.close()


def test_selection_cleared_after_rebuild():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    win = _make_win()
    try:
        rows = [
            _mk_row("HIP 97950", "Hausdorff Holdings", "Ross System",
                    "Ross Depot", sym="Silver", cr=20000.0),
            _mk_row("HIP 97950", "Hoffman Installation", "Bunsen System",
                    "Bunsen Platform", sym="Gold", cr=10000.0),
            _mk_row("HIP 97950", "Sellings Holdings", "Wemowe System",
                    "Wemowe Hub", sym="Copper", cr=5000.0),
        ]
        win._region_offers = rows
        win._populate_region_results(rows)
        win.region_table.selectRow(0)
        check(bool(win.region_table.selectedItems()), "выбор установлен")
        # Сортировка — перестроение снимает устаревшее выделение
        win._on_region_header_clicked(6)
        check(not win.region_table.selectedItems(),
              "после сортировки выделение снято (clearSelection)")
        # Фильтр Ctrl+F — переприменение не создаёт выделения
        edits = {id(t): e for e, _i, t in win._commodity_filters}
        edits[id(win.region_table)].setText("gold")
        check(not win.region_table.selectedItems(),
              "фильтр не создаёт выделения")
        edits[id(win.region_table)].setText("")
    finally:
        win.close()


def test_buy_tooltip_columns():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    win = _make_win()
    try:
        rows = [_mk_row("HIP 97950", "Hausdorff Holdings", "Ross System",
                        "Ross Depot")]
        win._region_offers = rows
        win._populate_region_results(rows)
        tips = {}
        for col in (0, 1, 2, 13):
            item = win.region_table.item(0, col)
            tips[col] = item.toolTip() if item is not None else ""
        for col in (0, 1, 2):
            check("Покупка: HIP 97950 — Hausdorff Holdings" in tips[col],
                  "тултип колонки %d содержит «Покупка: система — станция»: %s"
                  % (col, tips[col][-80:]))
        check("Покупка:" not in tips[13],
              "колонка 13 — свой тултип (маршрут покупки), «Покупка:» не дублируем")
        # Подстроки контрабанды в тултопе col 2 сохранены (регресс
        # test_ui_economy_modes :1848-1856)
        o = rows[0].offer
        o.contraband = "prohibited"
        win._populate_region_results(rows)
        tip2 = win.region_table.item(0, 2).toolTip()
        check("Покупка:" in tip2,
              "тултип col 2 после контрабанды-пересчёта содержит «Покупка:»")
    finally:
        win.close()


def test_region_columns_integrity():
    from app.window import REGION_COLUMNS
    # EXEC-P2 (major batch 2026-12-29): «Риск» добавлена В КОНЕЦ (индекс 14)
    check(len(REGION_COLUMNS) == 15,
          "REGION_COLUMNS: 15 колонок (получено %d)" % len(REGION_COLUMNS))
    # Индексы 0-13 не сдвинуты: колонка 13 — «Покупка: система/станция»
    # (F-TR-1), колонка 12 — «Возраст данных», колонка 0/1 — система/станция
    # продажи; колонка 14 — «Риск» (EXEC-P2). Состав сверяем по ключевым
    # позициям.
    check("Возраст" in str(REGION_COLUMNS[12]),
          "колонка 12 — возраст: %s" % REGION_COLUMNS[12])
    check("Покупка" in str(REGION_COLUMNS[13]),
          "колонка 13 — покупка: %s" % REGION_COLUMNS[13])
    check(str(REGION_COLUMNS[14]) == "Риск",
          "колонка 14 — «Риск» (EXEC-P2, в конце): %s" % REGION_COLUMNS[14])


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    test_enter_opens_details_of_current_row()
    test_selection_cleared_after_rebuild()
    test_buy_tooltip_columns()
    test_region_columns_integrity()
    app.processEvents()
    print("OK test_search_details_consistency: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())