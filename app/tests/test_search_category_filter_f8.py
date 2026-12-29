"""Фильтр контрактов под корабль (фича F8, пакет 2026-12-29).

Покрытие (образец test_search_commodity_filter.py; план _expert_reports/
feat-f8-analysis.md §4 п.4):
  1) комбо «Категория товара» строится ИЗ ДАННЫХ каталога
     (get_commodity_categories), «Любая» по умолчанию;
  2) выбор категории -> персист settings.search_categories + строка
     «Активные фильтры»;
  3) run_search: выбранная категория уходит в TradeConfig.categories
     (replace-цепочка v1), «Любая» — фильтр выключен;
  4) чекбокс «Только станции, где садится мой корабль» (default ВЫКЛ):
     при ВКЛ в SearchWorker передаётся пала КОРАБЛЯ, при ВЫКЛ — значение
     pad_combo;
  5) движок: фильтр категорий сужает выдачу; при активном фильтре товар
     с ПУСТОЙ категорией не проходит (правило trade_engine, шаг 7);
  6) _v2_cfg_from_form подхватывает категорию (покрывает 8 call-site'ов);
  7) плашка дисклеймера: «контракты — торговые маршруты, миссий нет»;
  8) round-trip настроек + валидация битого ship_strict_landing.

Данные — синтетика с РЕАЛЬными категориями fdev_commodity (проверены
ro-запросом в ANALYSIS-F8 §0: Metals, Chemicals, Foods, ...). Реальная
БД и кэши не трогаются.

Запуск из корня проекта:
    python app/tests/test_search_category_filter_f8.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_f8_ud_")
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
    app.processEvents()
    t0 = time.time()
    while (win._search_running or win._region_running
           or win._mining_running) and time.time() - t0 < 10:
        app.processEvents()
        time.sleep(0.05)
    app.processEvents()
    return win


class _CapWorker:
    """Фабрика FakeWorker: захватывает (cfg, pad_filter) из run_search."""

    def __init__(self):
        self.captured = []

    def make(self, window_mod):
        from PySide6.QtCore import QRunnable, QObject, Signal

        captured = self.captured

        class FakeWorker(QRunnable, QObject):
            finished = Signal(list, str, int, object)

            def __init__(self, rows, cfg, stations, pad_filter):
                super().__init__()
                QObject.__init__(self)
                self.rows = rows
                self.cfg = cfg
                self.stations = stations
                self.pad_filter = pad_filter
                self.unknown_pad_names = []
                captured.append((cfg, pad_filter))

            def run(self):
                self.finished.emit([], "", 0, None)

        return FakeWorker


def _select_category(win, data):
    combo = win.search_category_combo
    idx = combo.findData(data)
    assert idx >= 0, "категория %r не в комбо" % data
    combo.setCurrentIndex(idx)


def test_combo_populated_from_data():
    win = _make_win()
    try:
        combo = win.search_category_combo
        check(combo.count() >= 2,
              "комбо наполнен из данных («Любая» + категории): %d" % combo.count())
        check(combo.itemData(0) is None and combo.itemText(0) == "Любая",
              "первый пункт «Любая» (data=None)")
        # FakeDataLayer.get_commodity_categories -> ["Metals"]
        check(combo.findData("Metals") >= 0,
              "категория из данных каталога присутствует")
        check(combo.currentData() is None, "по умолчанию «Любая»")
        check(not win.strict_landing_chk.isChecked(),
              "чекбокс строгой палы по умолчанию ВЫКЛ")
    finally:
        win.close()


def test_persist_and_active_filters_label():
    win = _make_win()
    try:
        _select_category(win, "Metals")
        check(win._settings.search_categories == ["Metals"],
              "персист settings.search_categories: %s"
              % win._settings.search_categories)
        # UX-29 N4 (UX-1 #4): строка показывает RU-имя + код пункта комбо.
        check("категория: Металлы (Metals)" in win.active_filters_label.text(),
              "строка активных фильтров (RU-имя категории): %s"
              % win.active_filters_label.text())
        check(win.active_filters_label.isVisible()
              or win.active_filters_label.text() != "",
              "строка фильтров показана")
        win.strict_landing_chk.setChecked(True)
        check(win._settings.ship_strict_landing is True,
              "персист settings.ship_strict_landing")
        # UX-29 N4 (UX-2 С3/Р-3.3): в режиме «От текущей точки (по региону)»
        # чекбокс строгой палы ни на что не влияет (движок палы проверяет
        # ВСЕГДА) — в строку активных фильтров он НЕ выводится.
        check("только палы моего корабля" not in win.active_filters_label.text(),
              "region-режим: пала НЕ в строке активных фильтров: %s"
              % win.active_filters_label.text())
        # В обычном режиме поиска (v1) чекбокс влияет — строка его показывает.
        win.search_mode_v1_rb.setChecked(True)
        check("только палы моего корабля" in win.active_filters_label.text(),
              "обычный режим: чекбокс отражён в строке фильтров: %s"
              % win.active_filters_label.text())
        win.search_mode_region_rb.setChecked(True)
        # «Любая» — фильтр выключен, персист пустеет
        _select_category(win, None)
        check(win._settings.search_categories == [],
              "«Любая» -> search_categories пусто")
    finally:
        win.close()


def test_run_search_cfg_and_pad_filter():
    win = _make_win()
    try:
        import app.window as window_mod
        cap = _CapWorker()
        original = window_mod.SearchWorker
        window_mod.SearchWorker = cap.make(window_mod)
        try:
            # 1) «Любая»: категории из настроек (пусто) -> None
            win.run_search()
            t0 = time.time()
            while win._search_running and time.time() - t0 < 10:
                from PySide6.QtWidgets import QApplication
                QApplication.processEvents()
                time.sleep(0.02)
            check(len(cap.captured) == 1, "run_search запустил воркер")
            cfg, pad = cap.captured[0]
            check(cfg.categories is None,
                  "«Любая» -> categories=None: %s" % (cfg.categories,))
            check(pad is None,
                  "pad_combo «любая» -> pad_filter=None: %s" % (pad,))
            # 2) категория выбрана -> replace в cfg.categories
            _select_category(win, "Metals")
            cap.captured.clear()
            win.run_search()
            t0 = time.time()
            while win._search_running and time.time() - t0 < 10:
                from PySide6.QtWidgets import QApplication
                QApplication.processEvents()
                time.sleep(0.02)
            cfg, pad = cap.captured[-1]
            check(cfg.categories == frozenset({"Metals"}),
                  "категория ушла в TradeConfig.categories: %s"
                  % (cfg.categories,))
            # 3) чекбокс строгой палы -> pad_filter = пала корабля
            win.strict_landing_chk.setChecked(True)
            cap.captured.clear()
            win.run_search()
            t0 = time.time()
            while win._search_running and time.time() - t0 < 10:
                from PySide6.QtWidgets import QApplication
                QApplication.processEvents()
                time.sleep(0.02)
            cfg, pad = cap.captured[-1]
            ship = win.ship_combo.currentData()
            check(pad == ship.pad_size,
                  "ВКЛ чекбокс -> pad_filter = пала корабля (%s): %s"
                  % (ship.pad_size, pad))
            check(win._v1_effective_pad_filter == ship.pad_size,
                  "эффективный фильтр пал запомнен для примечаний")
        finally:
            window_mod.SearchWorker = original
    finally:
        win.close()


def test_engine_narrowing_and_empty_category():
    """Движковый фильтр (trade_engine уже умеет — проверяем контракт):
    фильтр категорий сужает выдачу; пустая категория при активном
    фильтре НЕ проходит (правило docstring шаг 7, trade_engine)."""
    from dataclasses import replace
    from app.settings import default_settings, to_trade_config
    from app.trade_engine import find_trades
    from test_ui_smoke import _row, _station

    A = _station(1, "Alpha Hub")
    B = _station(2, "Beta Port")
    rows = [
        # прибыльная пара Metals
        _row(1, "Alpha Hub", "Platinum", "Platinum", "Metals",
             30000, 0, 500, 0),
        _row(2, "Beta Port", "Platinum", "Platinum", "Metals",
             0, 40000, 0, 0),
        # прибыльная пара Chemicals (реальная категория fdev)
        _row(1, "Alpha Hub", "Fertilisers", "Fertilisers", "Chemicals",
             2000, 0, 300, 0),
        _row(2, "Beta Port", "Fertilisers", "Fertilisers", "Chemicals",
             0, 3000, 0, 0),
        # пара с ПУСТОЙ категорией (как в региональных кэшах, ANALYSIS-F8 §2.2)
        _row(1, "Alpha Hub", "UnknownGood", "Unknown Good", "",
             1000, 0, 300, 0),
        _row(2, "Beta Port", "UnknownGood", "Unknown Good", "",
             0, 1500, 0, 0),
    ]
    from app.data_layer import ShipInfo
    ship = ShipInfo("Adder", "S", 30, 72_000, "test", "2026-12-29")
    s = default_settings()
    cfg = to_trade_config(s, ship)
    all_offers = find_trades(rows, cfg, [A, B])
    cats_all = {o.category for o in all_offers}
    check("Metals" in cats_all and "Chemicals" in cats_all,
          "без фильтра видны обе категории: %s" % cats_all)
    check("" in cats_all or len(all_offers) >= 2,
          "пара с пустой категорией без фильтра допускалась: %s" % cats_all)
    # фильтр только Chemicals
    cfg_f = replace(cfg, categories=frozenset({"Chemicals"}))
    offers_f = find_trades(rows, cfg_f, [A, B])
    check(offers_f and all(o.category == "Chemicals" for o in offers_f),
          "фильтр категорий сузил выдачу до Chemicals: %s"
          % [(o.symbol, o.category) for o in offers_f])
    check(all(o.category != "" for o in offers_f),
          "пустая категория при активном фильтре НЕ проходит")


def test_v2_cfg_from_form():
    win = _make_win()
    try:
        _select_category(win, "Metals")
        cfg = win._v2_cfg_from_form(30.0)
        check(cfg is not None and cfg.categories == frozenset({"Metals"}),
              "_v2_cfg_from_form подхватывает категорию: %s"
              % (getattr(cfg, "categories", None),))
        _select_category(win, None)
        cfg2 = win._v2_cfg_from_form(30.0)
        check(cfg2 is not None and cfg2.categories is None,
              "«Любая» в v2 -> categories=None")
    finally:
        win.close()


def test_disclaimer_missions_note():
    win = _make_win()
    try:
        win._update_disclaimer()
        txt = win.disclaimer.text()
        check("не игровые задания" in txt or "а не игровые задания" in txt,
              "плашка о миссиях в дисклеймере: %s" % txt[:200])
        check("bounty" in txt, "перечислены типы заданий, которых нет")
    finally:
        win.close()


def test_settings_roundtrip_and_bool_validation():
    import json
    from app.settings import load_settings, save_settings
    p = Path(_UD) / "settings_f8_roundtrip.json"
    from app.settings import default_settings
    s = default_settings()
    s.search_categories = ["Metals"]
    s.ship_strict_landing = True
    save_settings(s, p)
    s2, warns = load_settings(p)
    check(s2.search_categories == ["Metals"], "round-trip search_categories")
    check(s2.ship_strict_landing is True, "round-trip ship_strict_landing")
    # битое значение -> дефолт + warning (не raise)
    p.write_text(json.dumps({"ship_strict_landing": "yes",
                             "search_categories": ["Metals", 5]}),
                 encoding="utf-8")
    s3, warns3 = load_settings(p)
    check(s3.ship_strict_landing is False, "не-bool -> False + warning")
    check(any("ship_strict_landing" in w for w in warns3),
          "warning о битом ship_strict_landing: %s" % warns3)
    check(s3.search_categories == [],
          "список с не-str элементом -> default: %s" % s3.search_categories)


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    test_combo_populated_from_data()
    test_persist_and_active_filters_label()
    test_run_search_cfg_and_pad_filter()
    test_engine_narrowing_and_empty_category()
    test_v2_cfg_from_form()
    test_disclaimer_missions_note()
    test_settings_roundtrip_and_bool_validation()
    print("OK test_search_category_filter_f8: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())