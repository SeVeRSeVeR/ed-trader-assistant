"""Регресс-тесты исправлений поиска 2026-12-28 (жалобы пользователя по HIP 97950).

Покрытие:
  1) обычный поиск v1 (find_trades) больше НЕ выбрасывает станции, у которых
     все pads_* = NULL (у них есть живой рынок, а палы источнику неизвестны):
     они допускаются с on_warning «допущена без проверки палы»; предикат
     can_land для NULL-пал по-прежнему возвращает False (контракт сохранён);
  2) связка «Охват = Покупка в системе-якоре (anchor)» + снятая галочка «Только
     система якоря» скрывает внутрисистемные пары (продажа на Ross Silo внутри
     самого якоря), а «любые станции» (area_mode='system') их показывает —
     _compute_region_offers считает точное число скрытых пар (intra_hidden);
  3) UI: смена охвата в area_mode_combo и клик по «Только система якоря» сразу
     пересчитывают показанную таблицу из локального кэша, подсказка охвата
     соответствует галочке, плашка search_notes_label честно объясняет скрытые
     пары, ограничение закупки станцией игрока и допущение станций без палав;
     автопересчёт фильтров использует текущий охват комбобокса, а не режим
     прошлого запуска; пустой офлайн-кэш очищает старые строки _region_offers.

Запуск из корня проекта:
    python app/tests/test_search_pads_scope_fix.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_pads_scope_ud_")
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


def _iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _station(station_id: int, name: str, pads):
    from app.data_layer import StationInfo
    return StationInfo(
        station_id=station_id, system_id64=999, station_name=name,
        station_type="Outpost" if pads is None else "Coriolis",
        pads_large=pads[0], pads_medium=pads[1], pads_small=pads[2],
        market_update_time=None, update_time_valid=False,
        data_date=_iso_now(), source="test", verified_at=_iso_now())


def _row(station_id: int, buy: int, sell: int, symbol="SurvivalEquipment"):
    from app.data_layer import MarketRow
    return MarketRow(
        system_id64=999, station_id=station_id, station_name="st%d" % station_id,
        symbol=symbol, commodity_name=symbol,
        category="Consumer Items", buy_price=buy, sell_price=sell,
        demand=(20 if sell > 0 else 0), supply=(30 if buy > 0 else 0),
        data_date=_iso_now(), source="test", verified_at=_iso_now())


def test_v1_null_pads_admitted():
    from app.trade_engine import find_trades, can_land, TradeConfig
    # Имитация HIP 97950: 2 станции с палами и 3 станции с pads=NULL,
    # лучшая закупка — на одной из станций с pads=NULL (Chamberlain).
    stations = [
        _station(1, "Hausdorff Holdings", (False, True, True)),
        _station(2, "Hoffman Installation", (False, True, True)),
        _station(84792, "Chamberlain's Rest", (None, None, None)),
        _station(87580, "Ross Silo", (None, None, None)),
        _station(43790, "Sellings Holdings", (None, None, None)),
    ]
    # Рынок: покупка по 564 только на Chamberlain (NULL-палы), сбыт 3731 на Ross Silo (NULL-палы).
    rows = [
        _row(1, 0, 528), _row(2, 0, 530), _row(43790, 700, 540),
        _row(84792, 564, 528), _row(87580, 0, 3731),
        _row(1, 1000, 0, symbol="Gold"),
        _row(84792, 0, 1200, symbol="Gold"),
        _row(87580, 0, 1500, symbol="Gold"),
    ]
    cfg = TradeConfig(ship_name="Sidewinder", cargo_max_t=2, pad_size="S",
                      capital_cr=390_801, max_price_age_h=None, mode="loops")
    warns: list[str] = []
    offers = find_trades(rows, cfg, stations, on_warning=warns.append)
    check(sum("допущена без проверки палы" in w for w in warns) == 3,
          "on_warning предупреждает о допуске ровно 3 NULL-пад станций: %s" % warns)
    check(not can_land("S", stations[2]),
          "can_land(pads=None) по контракту по-прежнему False")
    target = [o for o in offers if o.buy_station_name == "Chamberlain's Rest"
              and o.sell_station_name == "Ross Silo"
              and o.symbol == "SurvivalEquipment"]
    check(len(target) == 1 and target[0].volume_t == 2,
          "обычный поиск v1 находит маршрут между двумя NULL-пад станциями")
    check(len(offers) >= 4 and any(
        o.symbol == "Gold" and o.buy_station_id == 1
        and o.sell_station_id in (84792, 87580) for o in offers),
          "станции без палав участвуют в v1 и как сбыт от станций с палами (всего %d offers)"
          % len(offers))


def _com(symbol, buy=0, sell=0):
    return {"symbol": symbol, "name": symbol, "category": "Consumer Items",
            "buy_price": buy, "sell_price": sell,
            "supply": (50 if buy > 0 else 0),
            "demand": (50 if sell > 0 else 0)}


def _st_cache(sid, name, pads, coms):
    ts = _iso_now()
    return {"id": sid, "name": name, "type": "Outpost", "landing_pads": pads,
            "market_update_time": ts, "data_date": ts,
            "prohibited_commodities": [], "commodities": coms}


def _synth_region_cache():
    pads_m = {"large": False, "medium": True, "small": True}
    return {
        "meta": {"anchor": "HIP 97950", "radius_ly": 20.0,
                 "generated_at": _iso_now(), "only_anchor": True},
        "anchor": {"name": "HIP 97950", "coords": {"x": 0.0, "y": 0.0, "z": 0.0}},
        "systems": [{
            "name": "HIP 97950", "id64": 2557619442410,
            "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
            "stations": [
                _st_cache(3221821696, "Hausdorff Holdings", pads_m,
                          [_com("Silver", buy=1000)]),
                _st_cache(3221821952, "Hoffman Installation", pads_m,
                          [_com("Gold", buy=2000)]),
                _st_cache(43790, "Sellings Holdings", None,
                          [_com("Copper", buy=500)]),
                _st_cache(87580, "Ross Silo", None,
                          [_com("SurvivalEquipment", sell=3731),
                           _com("Silver", sell=1500)]),
                _st_cache(84792, "Chamberlain's Rest", None,
                          [_com("SurvivalEquipment", buy=564),
                           _com("Gold", sell=3500)]),
            ],
        }],
    }


def _has_cr(offers_or_rows):
    objs = [getattr(x, "offer", x) for x in offers_or_rows]
    return any(o.symbol == "SurvivalEquipment"
               and "Chamberlain" in o.buy_station_name
               and "Ross" in o.sell_station_name for o in objs)


def _cfg(home_id=84792):
    from app.trade_engine import TradeConfig
    return TradeConfig(ship_name="Sidewinder", cargo_max_t=2, pad_size="S",
                       capital_cr=390_801, max_price_age_h=None,
                       home_station_id=home_id)


def test_region_scope_asymmetry_and_hidden_count():
    from app.window import _compute_region_offers
    cache = _synth_region_cache()
    cfg = _cfg(84792)
    off_no, hid_no = _compute_region_offers(
        cache, cfg, area_mode="anchor", only_anchor=False)
    check(hid_no > 0 and not _has_cr(off_no),
          "anchor без only_anchor скрывает C->R и считает intra_hidden=%d" % hid_no)
    off_yes, hid_yes = _compute_region_offers(
        cache, cfg, area_mode="anchor", only_anchor=True)
    check(hid_yes == 0 and _has_cr(off_yes),
          "anchor + only_anchor включает C->R и intra_hidden=0")
    off_sys, hid_sys = _compute_region_offers(
        cache, cfg, area_mode="system", only_anchor=False)
    check(hid_sys == 0 and _has_cr(off_sys),
          "area_mode='system' показывает C->R даже при only_anchor=False")


def test_ui_area_combo_toggle_and_stale_cache():
    from PySide6.QtWidgets import QApplication
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    app = QApplication.instance() or QApplication([])
    s = default_settings()
    s.player_station_id = 84792
    s.player_system = "HIP 97950"
    s.cargo_capacity_t = 2
    s.capital_cr = 390_801
    s.close_to_tray = False
    win = MainWindow(FakeDataLayer(), s, None)
    try:
        win.show()
        import time as _t
        t0 = _t.time()
        while (win._search_running or win._region_running or win._mining_running) \
                and _t.time() - t0 < 10:
            app.processEvents()
            _t.sleep(0.05)
        win.tabs.setCurrentWidget(win.search_tab)
        win.search_cargo_spin.setValue(2)
        win.capital_edit.setText("390801")
        win.region_anchor_combo.setCurrentText("HIP 97950")
        cache = _synth_region_cache()
        win._last_region = {"anchor": "HIP 97950", "radius": 20.0, "cache": cache}
        win._region_area_mode = "system"
        win.states.setCurrentWidget(win._region_results_page)

        # Старт: показываем system-режим с C->R, затем переключаем комбобокс в anchor
        win.area_mode_combo.setCurrentIndex(win.area_mode_combo.findData("system"))
        win.region_only_anchor_chk.setChecked(False)
        win._recalc_region_view(amode="system")
        check(_has_cr(win._region_offers),
              "стартовая выдача system содержит C->R")

        win.area_mode_combo.setCurrentIndex(win.area_mode_combo.findData("anchor"))
        check(win._region_area_mode == "anchor",
              "смена комбобокса сразу пересчитала _region_area_mode в anchor")
        check(not _has_cr(win._region_offers),
              "после переключения на anchor без only_anchor строка C->R убрана из таблицы")
        check("ТОЛЬКО в соседние системы" in win.area_hint_label.text(),
              "подсказка охвата честно предупреждает о продаже только в соседние системы")
        note = win.search_notes_label.text()
        check(win.search_notes_label.isVisible()
              and "Скрыто этим охватом внутрисистемных маршрутов" in note
              and "Chamberlain's Rest" in note,
              "плашка объясняет скрытые пары и ограничение станцией игрока: %s" % note)

        # Клик галочки «Только система якоря» -> мгновенный пересчёт видимой таблицы
        # (даже если перед этим охват увёл окно на пустую страницу _empty_page)
        win.region_only_anchor_chk.setChecked(True)
        check(win.states.currentWidget() is win._region_results_page,
              "после включения «Только система якоря» окно вернулось со страницы пусто на таблицу")
        check(_has_cr(win._region_offers),
              "включение «Только система якоря» сразу вернуло C->R в таблицу")
        check("ЭТОЙ ЖЕ системы" in win.area_hint_label.text(),
              "подсказка при only_anchor описывает сделки внутри этой же системы")
        check("Охват: сделки между разными станциями" in win.search_notes_label.text(),
              "плашка обновлена под охват «только система якоря»")

        # Автопересчёт берёт текущий комбобокс, а не _region_area_mode прошлого
        win.area_mode_combo.setCurrentIndex(win.area_mode_combo.findData("system"))
        check(win._region_area_mode == "system", "переключились на system")
        # Вручную имитируем рассинхрон: _region_area_mode старое значение anchor
        win._region_area_mode = "anchor"
        win._auto_rerun_filtered()
        check(win._region_area_mode == "system"
              and _has_cr(win._region_offers),
              "автопересчёт фильтров использует текущий комбобокс (system), не старый _region_area_mode")

        # Пустой офлайн-кэш очищает прежние строки из памяти и таблицы
        win._region_offers = [1, 2, 3]
        win.region_table.setRowCount(3)
        win._offline_read_ctx = {"anchor": "HIP 97950", "radius": 99.0,
                                 "only_anchor": False, "cfg": _cfg()}
        win._on_offline_cache_read({"seq": win._quick_seq, "cache": None})
        check(win._region_offers == [] and win.region_table.rowCount() == 0
              and win.states.currentWidget() is win._empty_page,
              "при отсутствии офлайн-кэша старые строки очищены и показана честная пустая страница")

        # v1: плашка о допущенных станциях без палав видна и на пустом списке
        win._v1_unknown_pad_names = ["Ross Silo", "Chamberlain's Rest"]
        win._on_search_finished([], "", 0)
        check(win.search_notes_label.isVisible()
              and "без данных о посадочных палах" in win.search_notes_label.text()
              and "Chamberlain's Rest" in win.search_notes_label.text(),
              "v1 _on_search_finished показывает плашку о NULL-пад станциях")
    finally:
        try:
            win.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            win._data.close()
        except Exception:  # noqa: BLE001
            pass
    app.processEvents()


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])  # noqa: F841
    test_v1_null_pads_admitted()
    test_region_scope_asymmetry_and_hidden_count()
    test_ui_area_combo_toggle_and_stale_cache()
    print("OK test_search_pads_scope_fix: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
