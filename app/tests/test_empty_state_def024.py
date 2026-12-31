"""WM2-D (контракт 04 §2 «Пустое состояние» + абзац про тултип): строка
причины DEF-024 («рынок не торгует товаром») — только когда правило действительно
что-то отсеяло; существующие причины («Мин. маржа», «Строгий спрос») сохранены;
тултип «Только в наличии» дополнен фразой про всегда исключаемые позиции.

WM2-E: счётчик отсева def024_skipped_n добавлен в движки (out-параметр stats
у list-функций, ключ результата у normalize_loops) и проброшен в окно —
предикат _def024_filtered_something читает self._def024_last_n вместо
константного False. Новые кейсы: (в) корректность счётчика в движках на
фикстуре supply=0/demand=0 и на demand=None; (а)+(б) живой канал
«движок -> атрибут окна -> предикат -> плашка» для region- и v1-путей.
Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python -m pytest app/tests/test_empty_state_def024.py -q
или python app/tests/test_empty_state_def024.py"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

LAB_PROFILE = ROOT / "_scratch" / "night30-lab" / "profiles" / "wm-e"
(LAB_PROFILE / "user_data").mkdir(parents=True, exist_ok=True)
(LAB_PROFILE / "journal").mkdir(parents=True, exist_ok=True)
os.environ["ED_TRADER_USER_DATA"] = str(LAB_PROFILE / "user_data")
os.environ["ED_JOURNAL_DIR"] = str(LAB_PROFILE / "journal")
_f = LAB_PROFILE / "user_data" / "settings.json"
if _f.exists():
    try:
        _f.unlink()
    except OSError:
        pass

import app.window as wm  # noqa: E402
from app.settings import default_settings  # noqa: E402
from app.window import MainWindow  # noqa: E402
from test_def024_no_trade_market import (BUY_X, NOW, SELL_OK,  # noqa: E402
                                         SELL_X_SELF, _alpha_beta, _cfg,
                                         _com, _region, _row, _st, _station,
                                         _sys)
from test_ui_smoke import FakeDataLayer  # noqa: E402

CAUSE_LINE = ("Возможно, часть позиций отсеяна: станции, которыми рынок не "
              "торгует, в покупку не берутся. Обновите экономику онлайн.")


def _make_win():
    from PySide6.QtWidgets import QApplication
    qapp = QApplication.instance() or QApplication([])
    return qapp, MainWindow(FakeDataLayer(), default_settings(), None)


def test_cause_line_only_when_def024_filtered():
    """(а) При признаке отсева строка причины присутствует — дословно, одна
    строка, лимит 120 зн."""
    qapp, win = _make_win()
    orig_save = wm.save_settings
    wm.save_settings = lambda s, path=None: None
    try:
        assert hasattr(win, "_def024_filtered_something"), \
            "FAIL: WM2-D — предикат _def024_filtered_something не реализован"
        win._def024_filtered_something = lambda: True
        lines = win._empty_cause_lines()
        assert CAUSE_LINE in lines, \
            "FAIL: строка причины DEF-024 отсутствует: %s" % lines
        hit = [ln for ln in lines if ln == CAUSE_LINE][0]
        assert "\n" not in hit, "FAIL: причина должна быть ОДНОЙ строкой"
        assert len(hit) <= 120, "FAIL: лимит 120 зн., длина %d" % len(hit)
    finally:
        wm.save_settings = orig_save
        win.close()


def test_cause_line_hidden_without_filter_signal():
    """(б) Без признака отсева строка НЕ показывается (плашка не врёт)."""
    qapp, win = _make_win()
    orig_save = wm.save_settings
    wm.save_settings = lambda s, path=None: None
    try:
        lines = win._empty_cause_lines()
        assert not any("отсеяна" in ln for ln in lines), \
            "FAIL: причина DEF-024 показана без отсева: %s" % lines
        assert not any("не торгует" in ln for ln in lines), \
            "FAIL: причина DEF-024 показана без отсева: %s" % lines
    finally:
        wm.save_settings = orig_save
        win.close()


def test_existing_causes_preserved():
    """(в) Существующие причины «Мин. маржа» и «Строгий спрос» не пропали
    (требование test_region_empty_cause.py:143-145)."""
    qapp, win = _make_win()
    orig_save = wm.save_settings
    wm.save_settings = lambda s, path=None: None
    try:
        win.min_margin_edit.setValue(5.0)
        win.strict_demand_chk.setChecked(True)
        text = "\n".join(win._empty_cause_lines())
        assert "Мин. маржа" in text, "FAIL: причина «Мин. маржа» пропала"
        assert "Строгий спрос" in text, "FAIL: причина «Строгий спрос» пропала"
    finally:
        wm.save_settings = orig_save
        win.close()


def test_show_empty_state_with_and_without_signal():
    """(а)+(б) на уровне плашки: _show_empty_state показывает строку только
    при признаке отсева."""
    qapp, win = _make_win()
    orig_save = wm.save_settings
    wm.save_settings = lambda s, path=None: None
    try:
        assert hasattr(win, "_def024_filtered_something"), \
            "FAIL: WM2-D — предикат _def024_filtered_something не реализован"
        win._show_empty_state()
        assert "отсеяна" not in win._empty_label.text(), \
            "FAIL: строка показана без признака отсева"
        win._def024_filtered_something = lambda: True
        win._show_empty_state()
        assert CAUSE_LINE in win._empty_label.text(), \
            "FAIL: строка причины не попала в плашку: %s" % win._empty_label.text()
    finally:
        wm.save_settings = orig_save
        win.close()


def test_strict_stock_tooltip_always_excluded():
    """Тултип «Только в наличии» — фраза про всегда исключаемые позиции
    (нулевой остаток и нулевой спрос)."""
    qapp, win = _make_win()
    orig_save = wm.save_settings
    wm.save_settings = lambda s, path=None: None
    try:
        flat = win.strict_stock_chk.toolTip().replace("\n", "")
        assert "нулевой остаток и нулевой спрос" in flat, \
            "FAIL: тултип без фразы про нулевой остаток/спрос: %s" % flat
        assert "всегда исключаются из покупки" in flat
        assert "независимо от этой галочки" in flat
        assert len(flat) <= 450, "FAIL: тело тултипа > 450 зн."
    finally:
        wm.save_settings = orig_save
        win.close()


def _ft_rows(buy_supply, buy_demand):
    """Строки v1: покупка X на станции 1 (supply/demand — параметры),
    продажа X на станции 2 (спрос 1000, цена с маржой)."""
    return [_row(1, "X", buy=BUY_X, sell=SELL_X_SELF,
                 supply=buy_supply, demand=buy_demand),
            _row(2, "X", buy=0, sell=SELL_OK, demand=1000)]


def _area_cache(buy_supply, buy_demand):
    """Регион «система Alpha»: покупка X на A1 (параметры), продажа X на A2
    (спрос 1000, цена с маржой) — фикстура find_area_offers."""
    return _region([
        _sys("Alpha", {"x": 0.0, "y": 0.0, "z": 0.0}, 0.0,
             [_station(1, "A1", [_com("X", BUY_X, SELL_X_SELF,
                                      buy_supply, buy_demand)]),
              _station(2, "A2", [_com("X", 0, SELL_OK, 0, 1000)])]),
    ])


def test_engine_counter_def024_skipped_n():
    """(в) Счётчик def024_skipped_n в результатах движков: на фикстуре
    supply=0/demand=0 считает отсеянные позиции, на demand=None — 0
    (правило молчит); вызов БЕЗ stats не ломается (обратная совместимость).
    Все пять путей: find_trades, find_interstellar_offers, find_area_offers,
    build_chains, normalize_loops."""
    qapp, win = _make_win()  # QApplication нужен для QObject-воркеров ниже
    try:
        stations = [_st(1, "A"), _st(2, "B")]

        # 1) find_trades (v1, лег-петля) — out-параметр stats
        stats: dict = {}
        offers = wm.find_trades(_ft_rows(0, 0), _cfg(), stations, now=NOW,
                                stats=stats)
        assert offers == [], "FAIL: find_trades 0/0 не должна давать строку"
        assert stats.get("def024_skipped_n", 0) == 1, \
            "FAIL: find_trades счётчик: %s" % stats
        stats = {}
        offers = wm.find_trades(_ft_rows(0, None), _cfg(), stations,
                                now=NOW, stats=stats)
        assert len(offers) == 1, "FAIL: demand=None — предложение есть"
        assert stats.get("def024_skipped_n", 0) == 0, \
            "FAIL: demand=None — счётчик должен быть 0: %s" % stats
        wm.find_trades(_ft_rows(0, 0), _cfg(), stations, now=NOW)  # без stats

        # 2) find_interstellar_offers (region-поиск) — out-параметр stats
        stats = {}
        offers = wm.find_interstellar_offers(_alpha_beta(0, 0), _cfg(),
                                             now=NOW, stats=stats)
        assert offers == [], "FAIL: interstellar 0/0 не должна давать строку"
        assert stats.get("def024_skipped_n", 0) >= 1, \
            "FAIL: interstellar счётчик: %s" % stats
        stats = {}
        offers = wm.find_interstellar_offers(_alpha_beta(0, None), _cfg(),
                                             now=NOW, stats=stats)
        assert len(offers) == 1, "FAIL: interstellar demand=None — offer есть"
        assert stats.get("def024_skipped_n", 0) == 0, \
            "FAIL: interstellar demand=None — счётчик 0: %s" % stats

        # 3) find_area_offers (область) — out-параметр stats
        stats = {}
        offers = wm.find_area_offers(_area_cache(0, 0), _cfg(),
                                     area_mode="system", now=NOW, stats=stats)
        assert offers == [], "FAIL: area 0/0 не должна давать строку"
        assert stats.get("def024_skipped_n", 0) >= 1, \
            "FAIL: area счётчик: %s" % stats
        stats = {}
        offers = wm.find_area_offers(_area_cache(0, None), _cfg(),
                                     area_mode="system", now=NOW,
                                     stats=stats)
        assert len(offers) == 1, "FAIL: area demand=None — offer есть"
        assert stats.get("def024_skipped_n", 0) == 0, \
            "FAIL: area demand=None — счётчик 0: %s" % stats

        # 4) build_chains (цепочки) — out-параметр stats через _build_edges
        ch_cache = _region([
            _sys("Alpha", {"x": 0.0, "y": 0.0, "z": 0.0}, 0.0,
                 [_station(1, "A Port",
                           [_com("Gold", 100, 190, 0, 0)])]),
            _sys("Beta", {"x": 10.0, "y": 0.0, "z": 0.0}, 10.0,
                 [_station(2, "B Hub",
                           [_com("Gold", 50, 250, 0, 0)])]),
        ])
        ch_cache_none = _region([
            _sys("Alpha", {"x": 0.0, "y": 0.0, "z": 0.0}, 0.0,
                 [_station(1, "A Port",
                           [_com("Gold", 100, 190, 0, None)])]),
            _sys("Beta", {"x": 10.0, "y": 0.0, "z": 0.0}, 10.0,
                 [_station(2, "B Hub",
                           [_com("Gold", 50, 250, 0, None)])]),
        ])
        cfg_ch = wm.ChainConfig(anchor_station_id=1, n_legs=2, closed=True,
                                cargo_max_t=30.0, capital_cr=1_000_000)
        stats = {}
        chains = wm.build_chains(ch_cache, cfg_ch, NOW, stats=stats)
        assert chains == [], "FAIL: chain 0/0 не должен строить лег"
        assert stats.get("def024_skipped_n", 0) >= 1, \
            "FAIL: chain счётчик: %s" % stats
        stats = {}
        chains = wm.build_chains(ch_cache_none, cfg_ch, NOW, stats=stats)
        assert len(chains) == 1, "FAIL: chain demand=None — цепочка есть"
        assert stats.get("def024_skipped_n", 0) == 0, \
            "FAIL: chain demand=None — счётчик 0: %s" % stats

        # 5) normalize_loops (петли) — ключ ВСЕГДА в результате, 0 по умолчанию
        def _ln_loops(supply, demand):
            sc = {"name": "X", "buy_price": 5000, "sell_price": 6000,
                  "supply": supply, "demand": demand}
            dc = {"name": "X", "buy_price": 6000, "sell_price": 8000,
                  "supply": 50000, "demand": 5000}
            return [{"hops": [{"commodity": {"name": "X"},
                               "source": {"station": "A Port",
                                          "system": "Sys1",
                                          "x": 0.0, "y": 0.0, "z": 0.0,
                                          "source_commodity": sc},
                               "destination": {"station": "B Port",
                                               "system": "Sys2",
                                               "x": 10.0, "y": 0.0, "z": 0.0,
                                               "destination_commodity": dc},
                               "distance": 10.0}]}]

        out = wm.quick_check.normalize_loops(_ln_loops(0, 0), _cfg())
        assert out["rows"] == [], "FAIL: loops 0/0 не должен давать легу"
        assert out.get("def024_skipped_n", -1) == 1, \
            "FAIL: loops счётчик: %s" % out.get("def024_skipped_n")
        out = wm.quick_check.normalize_loops(_ln_loops(0, None), _cfg())
        assert len(out["rows"]) == 1, "FAIL: loops demand=None — лег есть"
        assert out.get("def024_skipped_n", -1) == 0, \
            "FAIL: loops demand=None — счётчик 0"
        out = wm.quick_check.normalize_loops(_ln_loops(1000, 0), _cfg())
        assert out.get("def024_skipped_n", -1) == 0, \
            "FAIL: loops без отсева — ключ присутствует и равен 0"
    finally:
        win.close()


def test_region_channel_plates_only_on_real_filter():
    """(а)+(б) Живой канал region-пути: движок считает отсева через stats ->
    обработчик пишет self._def024_last_n -> предикат -> плашка. Охват area:
    в _show_region_empty строки причин только при amode != "anchor"."""
    qapp, win = _make_win()
    orig_save = wm.save_settings
    wm.save_settings = lambda s, path=None: None
    try:
        # отсев: покупка 0/0 -> позиция отсеяна, выдача пуста
        # now=NOW во всех вызовах (как в test_engine_counter_*): фикстура
        # FRESH не должна стареть от реальных часов относительно порога
        # max_price_age_h=100 ч.
        stats: dict = {}
        offers, _hidden = wm._compute_region_offers(
            _area_cache(0, 0), _cfg(), area_mode="system", stats=stats,
            now=NOW)
        assert offers == [], "FAIL: 0/0 не должен давать offers"
        n_filtered = int(stats.get("def024_skipped_n") or 0)
        assert n_filtered >= 1, \
            "FAIL: движок не донёс счётчик: %s" % stats
        # контроль без отсева: supply>0 -> offer есть, счётчик 0
        stats2: dict = {}
        offers2, _h2 = wm._compute_region_offers(
            _area_cache(1000, 0), _cfg(), area_mode="system", stats=stats2,
            now=NOW)
        assert len(offers2) == 1, "FAIL: контроль без отсева — offer есть"
        assert int(stats2.get("def024_skipped_n") or 0) == 0, \
            "FAIL: контроль — счётчик 0: %s" % stats2

        region_res = {"anchor": "Alpha", "radius_ly": 0.0,
                      "only_anchor": False, "area_mode": "system",
                      "area_jumps": 3}
        # (а) реальная выдача с отсевом — плашка ЕСТЬ (значение атрибута —
        # то, что пишет _on_region_search_finished/_recalc_region_view)
        win._def024_last_n = n_filtered
        win._show_region_empty(dict(region_res))
        assert CAUSE_LINE in win._empty_label.text(), \
            "FAIL: плашка не появилась при реальном отсеве: %s" \
            % win._empty_label.text()
        # (б) выдача без отсева — плашки НЕТ
        win._def024_last_n = 0
        win._show_region_empty(dict(region_res))
        assert "отсеяна" not in win._empty_label.text(), \
            "FAIL: плашка без отсева: %s" % win._empty_label.text()
    finally:
        wm.save_settings = orig_save
        win.close()


def test_v1_worker_counter_and_plate():
    """(в)+(а) v1-путь: SearchWorker.def024_stats заполняется find_trades
    (out-параметр stats); атрибут окна (connect-лямбда перед
    _on_search_finished) ведёт значение в плашку _show_empty_state."""
    qapp, win = _make_win()
    orig_save = wm.save_settings
    wm.save_settings = lambda s, path=None: None
    try:
        stations = [_st(1, "A"), _st(2, "B")]
        w = wm.SearchWorker(_ft_rows(0, 0), _cfg(), stations, None)
        w.run()
        assert w.def024_stats.get("def024_skipped_n", 0) == 1, \
            "FAIL: v1-воркер 0/0 — счётчик 1: %s" % w.def024_stats
        w2 = wm.SearchWorker(_ft_rows(0, None), _cfg(), stations, None)
        w2.run()
        assert w2.def024_stats.get("def024_skipped_n", 0) == 0, \
            "FAIL: v1-воркер demand=None — счётчик 0: %s" % w2.def024_stats
        # плашка v1: возраст ВЫКЛ — _show_empty_state -> _empty_cause_lines
        win._last_age_filter = (False, 0.0)
        win._def024_last_n = 1
        win._show_empty_state()
        assert CAUSE_LINE in win._empty_label.text(), \
            "FAIL: v1-плашка не появилась при отсеве: %s" \
            % win._empty_label.text()
        win._def024_last_n = 0
        win._show_empty_state()
        assert "отсеяна" not in win._empty_label.text(), \
            "FAIL: v1-плашка без отсева: %s" % win._empty_label.text()
    finally:
        wm.save_settings = orig_save
        win.close()


def main() -> int:
    tests = [(k, v) for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("PASS %s" % name)
        except Exception as exc:  # WM2-E: любой сбой — FAIL-строка, не traceback
            failed += 1
            print("FAIL %s: %s: %s" % (name, type(exc).__name__, exc))
    print("%s test_empty_state_def024: %d/%d" %
          ("OK" if not failed else "FAILED", len(tests) - failed, len(tests)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())