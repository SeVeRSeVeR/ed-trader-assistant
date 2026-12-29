"""Возраст цен: age_hidden, stale_hint, age_flag="unknown"
(вердикт 03 §8.3, этап 04, EXEC-04-E).

Покрытие (§8.3 Г):
  1) фикстура «свежая + старая»: age_hidden равен разнице прогонов
     (движок с фильтром vs без) — счётчик ТОЧНЫЙ;
  2) снятие фильтра возраста возвращает скрытые строки (цель в духе
     «Ross Silo»: пара со СТАРЫМ рынком находится без фильтра);
  3) кейс unknown: update_time_valid=False -> age_flag="unknown" +
     тултип-объяснение (AGE_UNKNOWN_TIP) без внутренних кодов
     (CR-7/update_time_valid/730);
  4) регресс stale_hint: пустой экран при включённом фильтре возраста
     называет причину (сколько нашлось бы без фильтра);
  5) расчёт age_hidden — ТОЛЬКО в воркере (второй проход в SearchWorker/
     RegionWorker.run; UI-поток _recalc_region_view age_hidden НЕ показывает
     и второй проход не делает — сеть/подпроцессы 0).

Запуск из корня проекта:
    python app/tests/test_age_hidden_and_unknown.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_agehidden_ud_")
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


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _station(sid, name, data_dt, valid=True):
    from app.data_layer import StationInfo
    ts = _iso(data_dt)
    return StationInfo(
        station_id=sid, system_id64=999, station_name=name,
        station_type="Outpost" if not valid else "Coriolis",
        pads_large=False, pads_medium=True, pads_small=True,
        market_update_time=(ts if valid else None),
        update_time_valid=valid,
        data_date=ts, source="test", verified_at=ts)


def _row(sid, buy=0, sell=0, symbol="Silver", dt=None):
    from app.data_layer import MarketRow
    return MarketRow(
        system_id64=999, station_id=sid, station_name="st%d" % sid,
        symbol=symbol, commodity_name=symbol,
        category="Metals", buy_price=buy, sell_price=sell,
        demand=(50 if sell > 0 else 0), supply=(50 if buy > 0 else 0),
        data_date=_iso(dt or _now()), source="test",
        verified_at=_iso(_now()))


def _fixture():
    """Свежая+старая фикстура: станция 1 и 3 свежие, станция 2 (в духе
    «Ross Silo») — рынок 51 ч назад."""
    now = _now()
    old = now - timedelta(hours=51)
    stations = [
        _station(1, "Fresh Depot", now),
        _station(2, "Old Silo", old),
        _station(3, "Fresh Hub", now),
    ]
    rows = [
        _row(1, buy=1000, symbol="Silver"),
        _row(3, sell=3000, symbol="Silver"),
        _row(2, buy=500, symbol="Copper", dt=old),
        _row(3, sell=2000, symbol="Copper"),
    ]
    return stations, rows


def _cfg(age_h):
    from app.trade_engine import TradeConfig
    return TradeConfig(ship_name="Sidewinder", cargo_max_t=2, pad_size="S",
                       capital_cr=390_801, max_price_age_h=age_h,
                       mode="loops", min_profit_cr=0, min_margin_pct=0.0)


def test_worker_age_hidden_counts():
    """Пункт 1: age_hidden в SearchWorker равен разнице прогонов."""
    from app.window import SearchWorker
    stations, rows = _fixture()
    captured = {}

    worker = SearchWorker(rows, _cfg(24.0), stations, None)
    worker.finished.connect(
        lambda offers, err, hint, hidden: captured.update(
            offers=offers, err=err, hint=hint, hidden=hidden))
    worker.run()
    check(captured["err"] == "", "ошибок нет: %s" % captured["err"])
    check(len(captured["offers"]) == 1,
          "с фильтром 24 ч: 1 пара (свежая Silver): %d"
          % len(captured["offers"]))
    check(captured["offers"][0].symbol == "Silver",
          "видна свежая пара Silver")
    check(captured["hidden"] == 1,
          "age_hidden == 1 (скрыта пара Copper со СТАРЫМ рынком): %s"
          % captured["hidden"])
    # Пункт 2: без фильтра скрытая пара возвращается
    worker2 = SearchWorker(rows, _cfg(None), stations, None)
    captured2 = {}
    worker2.finished.connect(
        lambda offers, err, hint, hidden: captured2.update(
            offers=offers, hint=hint, hidden=hidden))
    worker2.run()
    syms = {o.symbol for o in captured2["offers"]}
    check("Copper" in syms and "Silver" in syms,
          "без фильтра возвращены обе пары: %s" % syms)
    old_pair = [o for o in captured2["offers"]
                if o.symbol == "Copper" and o.buy_station_id == 2]
    check(bool(old_pair), "скрытая пара Old Silo найдена без фильтра")
    check(captured2["hidden"] is None,
          "фильтр выключен — age_hidden None (строка не показывается)")


def test_worker_stale_hint_regression():
    """Пункт 4: пустой экран при фильтре возраста — stale_hint (регресс U8:
    подсказка пустого экрана НЕ сломана age_hidden-логикой)."""
    from app.window import SearchWorker
    stations, rows = _fixture()
    # Только СТАРЫЕ пары: фильтрация опустошает выдачу -> stale_hint
    old = _now() - timedelta(hours=51)
    rows_old = [_row(2, buy=500, symbol="Copper", dt=old),
                _row(3, sell=2000, symbol="Copper")]
    worker = SearchWorker(rows_old, _cfg(24.0), stations, None)
    captured = {}
    worker.finished.connect(
        lambda offers, err, hint, hidden: captured.update(
            offers=offers, err=err, hint=hint, hidden=hidden))
    worker.run()
    check(not captured["offers"], "с фильтром выдача пуста")
    check(captured["hint"] >= 1,
          "stale_hint >= 1 (без фильтра нашлось бы): %s" % captured["hint"])
    check(captured["hidden"] is None,
          "пустая выдача — age_hidden None (строка скрыта)")


def test_unknown_flag_tooltip():
    """Пункт 3: update_time_valid=False -> age_flag='unknown' + тултип
    AGE_UNKNOWN_TIP без внутренних кодов (region col 12 и v1 col 9)."""
    from PySide6.QtWidgets import QApplication
    from app.settings import default_settings
    from app.window import MainWindow, AGE_UNKNOWN_TIP
    from test_ui_smoke import FakeDataLayer
    from app.data_layer import StationInfo
    app = QApplication.instance() or QApplication([])
    s = default_settings()
    s.player_system = "HIP 97950"
    s.close_to_tray = False
    win = MainWindow(FakeDataLayer(), s, None)
    try:
        win.show()
        import time as _t
        t0 = _t.time()
        while (win._search_running or win._region_running
               or win._mining_running) and _t.time() - t0 < 10:
            app.processEvents()
            _t.sleep(0.05)
        # Станция с НЕвалидной меткой времени рынка -> пара 'unknown'
        st_bad = StationInfo(
            station_id=777, system_id64=999, station_name="Rescue Ship",
            station_type="Outpost", pads_large=False, pads_medium=True,
            pads_small=True, market_update_time=None,
            update_time_valid=False, data_date=_iso(_now()), source="test",
            verified_at=_iso(_now()))
        from app.trade_engine import find_trades, TradeConfig
        rows = [_row(777, buy=1000, symbol="Silver"),
                _row(1, sell=0, symbol="Silver"),
                _row(3, sell=4000, symbol="Silver")]
        offers = find_trades(rows, _cfg(None), [st_bad] + _fixture()[0],
                             on_warning=None)
        unk = [o for o in offers if o.age_flag == "unknown"]
        check(bool(unk), "есть пара с age_flag='unknown' (Rescue Ship)")
        # Region-таблица: тултип col 12 содержит AGE_UNKNOWN_TIP.
        # Строки region_table — InterstellarOffer-подобные объекты
        # (buy/sell_system_name); собираем фейк с нужными атрибутами.
        from app.window import _RegionRow

        class _FakeOffer:
            commodity_name = "Silver"
            symbol = "Silver"
            category = "Metals"
            contraband = "ok"
            buy_system_name = "HIP 97950"
            buy_station_name = "Rescue Ship"
            sell_system_name = "HIP 97950"
            sell_station_name = "Fresh Hub"
            margin_pct = 300.0
            unit_margin_cr = 3000.0
            volume_t = 2
            profit_cr = 6000
            hops = 0
            distance_ly = 0.0
            time_min = 5.0
            cr_per_h = 72000.0
            data_age_h = 1.0
            age_flag = "unknown"

        o = _FakeOffer()
        row = _RegionRow(o, 1000, 4000)
        win._region_offers = [row]
        win._populate_region_results([row])
        tip = win.region_table.item(0, 12).toolTip()
        # Этап 08 (вердикт 08 §3.3, плановая правка): AGE_UNKNOWN_TIP —
        # 248 симв. одной строкой; нормализатор расставляет переносы,
        # поэтому сравнение — после снятия нормализации (ZWSP/\n).
        tip_flat = tip.replace("\u200b", "").replace("\n", "")
        check(AGE_UNKNOWN_TIP in tip_flat,
              "тултип col 12 содержит объяснение unknown: %s" % tip[-120:])
        for code in ("CR-7", "update_time_valid", "730"):
            check(code not in tip, "тултип без внутреннего кода %r" % code)
        # v1-таблица: тултип col 9 аналогично
        win._offers = [o]
        win._populate_results([o])
        tip9 = win.results_table.item(0, 9).toolTip()
        check(AGE_UNKNOWN_TIP in tip9.replace("\u200b", "")
              .replace("\n", ""),
              "тултип v1 col 9 содержит объяснение unknown: %s" % tip9[-120:])
        # Пара с валидными метками — тултип БЕЗ AGE_UNKNOWN_TIP
        o_fresh = _FakeOffer()
        o_fresh.age_flag = "fresh"
        row2 = _RegionRow(o_fresh, 1000, 4000)
        win._region_offers = [row2]
        win._populate_region_results([row2])
        tip_ok = win.region_table.item(0, 12).toolTip()
        # Этап 08 (вердикт 08 §3.3): сравнение после снятия нормализации.
        check(AGE_UNKNOWN_TIP not in tip_ok.replace("\u200b", "")
              .replace("\n", ""),
              "валидная пара — тултип без unknown-пояснения")
    finally:
        win.close()


def test_recalc_does_not_show_age_hidden():
    """Пункт 5: UI-поток (_recalc_region_view) НЕ показывает age_hidden —
    значение является артефактом поиска (воркер); второй проход в UI-потоке
    не выполняется (сеть/подпроцессы 0)."""
    from PySide6.QtWidgets import QApplication
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    app = QApplication.instance() or QApplication([])
    s = default_settings()
    s.player_system = "HIP 97950"
    s.close_to_tray = False
    s.max_price_age_h = 24.0  # фильтр возраста ВКЛЮЧЁН
    win = MainWindow(FakeDataLayer(), s, None)
    try:
        win.show()
        import time as _t
        t0 = _t.time()
        while (win._search_running or win._region_running
               or win._mining_running) and _t.time() - t0 < 10:
            app.processEvents()
            _t.sleep(0.05)
        # Синтетический кэш с парой «свежая + старая» (как в фикстуре)
        cache = _synth_cache_with_old_station()
        win._last_region = {"anchor": "HIP 97950", "radius": 20.0,
                            "cache": cache}
        win.age_check.setChecked(True)
        win.age_edit.setValue(24)
        ok = win._recalc_region_view(amode="system")
        check(ok, "пересчёт по синтетике выполнен")
        notes = win.search_notes_label.text()
        check("Фильтром возраста" not in notes,
              "пересчёт НЕ показывает age_hidden (артефакт поиска): %s"
              % notes[:200])
    finally:
        win.close()


def _synth_cache_with_old_station():
    """Кэш HIP 97950: свежая станция + станция с рынком 51 ч назад."""
    now = _now()
    old = now - timedelta(hours=51)
    ts_now, ts_old = _iso(now), _iso(old)

    def _com(symbol, buy=0, sell=0, dt=None):
        return {"symbol": symbol, "name": symbol, "category": "Metals",
                "buy_price": buy, "sell_price": sell,
                "supply": (50 if buy > 0 else 0),
                "demand": (50 if sell > 0 else 0)}

    return {
        "meta": {"anchor": "HIP 97950", "radius_ly": 20.0,
                 "generated_at": ts_now, "only_anchor": True},
        "anchor": {"name": "HIP 97950", "coords": {"x": 0, "y": 0, "z": 0}},
        "systems": [{"name": "HIP 97950", "id64": 2557619442410,
                     "coords": {"x": 0, "y": 0, "z": 0},
                     "stations": [
                         {"id": 1, "name": "Fresh Depot", "type": "Outpost",
                          "landing_pads": None,
                          "market_update_time": ts_now, "data_date": ts_now,
                          "prohibited_commodities": [],
                          "commodities": [_com("Silver", buy=1000)]},
                         {"id": 2, "name": "Old Silo", "type": "Outpost",
                          "landing_pads": None,
                          "market_update_time": ts_old, "data_date": ts_old,
                          "prohibited_commodities": [],
                          "commodities": [
                              _com("Copper", buy=500, dt=None),
                              _com("Silver", sell=3000)]},
                     ]}],
    }


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    test_worker_age_hidden_counts()
    test_worker_stale_hint_regression()
    test_unknown_flag_tooltip()
    test_recalc_does_not_show_age_hidden()
    app.processEvents()
    print("OK test_age_hidden_and_unknown: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())