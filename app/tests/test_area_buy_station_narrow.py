"""DEF-001 (P0, волна W1-A): find_area_offers учитывает cfg.home_station_id.

Контракт §8.2 «Закупка только на …» — точка ЗАКУПКИ: при заданном
cfg.home_station_id сужается ТОЛЬКО сторона покупки (внешний цикл buys);
сторона продажи (sells_by_sym) строится по ПОЛНОМУ stations_area и НЕ
сужается. Промаш id (станция есть в кэше-резолве, но вне текущего охвата —
edge §8.4.4) — warning «не найдена» + покупка из ВСЕХ станций охвата
(консистентно с промах-контрактом find_interstellar_offers). Единый подход
покрывает все 3 вызовные точки (воркеры window.py и _recalc_region_view).

Утверждения (карточка DEF-001, план D1 §1.4):
  У1 — при home_station_id=<id станции якоря> во ВСЕХ трёх area_mode
       (system/radius/jumps) у ВСЕХ offers buy_station_id == home id;
  У2 — сторона продажи НЕ сужена (пул продажи равен пулу при home=None;
       продажи на другие станции охвата присутствуют);
  У3 — промах (home_station_id=999): offers из всех станций охвата +
       через on_warning приходит «не найдена»;
  У4 — регресс: home_station_id=None — поведение байт-в-байт как до фикса
       (точный ожидаемый набор offers).

Синтетический регион (без сети/БД): якорь Alpha — HomePort (id=84792,
закупка Gold 1000), AlphaMarket (id=11, Gold 900 — дешевле, ловушка без
сужения), AlphaSell (id=12, продажа Gold 1500); Beta (20 ly) — BetaSell
(id=22, Gold 1500). Запуск: из корня
`python app/tests/test_area_buy_station_narrow.py` или run_all.py.
"""
from __future__ import annotations

import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.trade_engine import TradeConfig, find_area_offers  # noqa: E402

NOW = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)
FRESH = (NOW - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

HOME_ID = 84792          # станция закупки в системе якоря (HomePort)
OTHER_BUY_ID = 11        # вторая станция закупки охвата (AlphaMarket)
SELL_INTRA_ID = 12       # продажа внутри системы якоря (AlphaSell)
SELL_FAR_ID = 22         # продажа в другой системе охвата (BetaSell)

# (area_mode, доп. kwargs find_area_offers) — все три режима
MODES = (("system", {}), ("radius", {}), ("jumps", {"area_jumps": 2}))


def _com(symbol, buy, sell, supply=100, demand=100):
    return {"symbol": symbol, "name": symbol, "category": "Metals",
            "buy_price": buy, "sell_price": sell, "supply": supply,
            "demand": demand}


def _st(sid, name, coms):
    return {"id": sid, "name": name, "type": "Orbis Starport",
            "landing_pads": {"large": True, "medium": True, "small": True},
            "commodities": coms, "data_date": FRESH,
            "market_update_time": FRESH}


def _region():
    return {
        "meta": {"anchor": "Alpha", "radius_ly": 50.0, "source": "cache",
                 "generated_at": FRESH},
        "anchor": {"name": "Alpha",
                   "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                   "distance_ly": 0.0},
        "systems": [
            {"name": "Alpha", "id64": 100,
             "coords": {"x": 0.0, "y": 0.0, "z": 0.0}, "distance_ly": 0.0,
             "stations": [
                 _st(HOME_ID, "HomePort", [_com("Gold", 1000, 0)]),
                 _st(OTHER_BUY_ID, "AlphaMarket", [_com("Gold", 900, 0)]),
                 _st(SELL_INTRA_ID, "AlphaSell", [_com("Gold", 0, 1500)]),
             ]},
            {"name": "Beta", "id64": 200,
             "coords": {"x": 20.0, "y": 0.0, "z": 0.0}, "distance_ly": 20.0,
             "stations": [_st(SELL_FAR_ID, "BetaSell",
                              [_com("Gold", 0, 1500)])]},
        ],
    }


BASE_CFG = TradeConfig(
    ship_name="Hauler", cargo_max_t=10, pad_size="S", capital_cr=100_000,
    jump_range_ly=15.0, max_price_age_h=None, strict_stock=True,
    strict_demand=False, horizon_radius_ly=50.0)


def _key(o):
    return (o.buy_station_id, o.buy_station_name, o.sell_station_id,
            o.sell_station_name, o.symbol, o.hops, o.volume_t,
            o.profit_cr, o.unit_margin_cr)


def main() -> int:
    cache = _region()
    failures: list[str] = []

    def check(cond, msg):
        if not cond:
            failures.append(msg)

    # === У1: сужение стороны покупки во всех трёх area_mode ===
    for mode, kw in MODES:
        off = find_area_offers(cache, replace(BASE_CFG, home_station_id=HOME_ID),
                               area_mode=mode, now=NOW, **kw)
        check(len(off) > 0,
              "У1/%s: суженная выдача пуста — кейс неинформативен" % mode)
        bad = sorted({"%s(id=%s)" % (o.buy_station_name, o.buy_station_id)
                      for o in off if o.buy_station_id != HOME_ID})
        check(not bad,
              "У1/%s: сужение не применено: закупки с %s при "
              "home_station_id=%d" % (mode, ", ".join(bad), HOME_ID))

    # === У2: сторона продажи НЕ сужена ===
    for mode, kw in MODES:
        off_narrow = find_area_offers(
            cache, replace(BASE_CFG, home_station_id=HOME_ID),
            area_mode=mode, now=NOW, **kw)
        off_none = find_area_offers(cache, BASE_CFG, area_mode=mode, now=NOW)
        sells_narrow = {o.sell_station_id for o in off_narrow}
        sells_none = {o.sell_station_id for o in off_none}
        check(sells_narrow == sells_none and sells_narrow,
              "У2/%s: сторона продажи изменилась сужением покупки: %s vs %s "
              "(пул продажи строится по ПОЛНОМУ охвату)"
              % (mode, sorted(sells_narrow), sorted(sells_none)))
        check(SELL_INTRA_ID in sells_narrow,
              "У2/%s: продажи на станции якоря (id=%d) не присутствует"
              % (mode, SELL_INTRA_ID))
        if mode in ("radius", "jumps"):
            check(SELL_FAR_ID in sells_narrow,
                  "У2/%s: продажи на другие станции охвата (id=%d) не "
                  "присутствуют" % (mode, SELL_FAR_ID))

    # === У3: промах id — warning + все станции охвата ===
    for mode, kw in MODES:
        warns: list[str] = []
        off = find_area_offers(cache, replace(BASE_CFG, home_station_id=999),
                               area_mode=mode, now=NOW,
                               on_warning=warns.append, **kw)
        check(any("не найдена" in w for w in warns),
              "У3/%s: промах home_station_id=999 не дал warning «не найдена» "
              "(warnings: %r)" % (mode, warns))
        if mode == "radius":
            buys = sorted({o.buy_station_id for o in off})
            check(buys == sorted([HOME_ID, OTHER_BUY_ID]),
                  "У3/radius: промах — покупка не из ВСЕХ станций охвата: %s"
                  % buys)

    # === У4: регресс — home_station_id=None байт-в-байт как до фикса ===
    expected_none = {
        "system": sorted([
            (HOME_ID, "HomePort", SELL_INTRA_ID, "AlphaSell", "Gold",
             0, 10, 5000, 500),
            (OTHER_BUY_ID, "AlphaMarket", SELL_INTRA_ID, "AlphaSell", "Gold",
             0, 10, 6000, 600),
        ]),
        "radius": sorted([
            (HOME_ID, "HomePort", SELL_INTRA_ID, "AlphaSell", "Gold",
             0, 10, 5000, 500),
            (HOME_ID, "HomePort", SELL_FAR_ID, "BetaSell", "Gold",
             2, 10, 5000, 500),
            (OTHER_BUY_ID, "AlphaMarket", SELL_INTRA_ID, "AlphaSell", "Gold",
             0, 10, 6000, 600),
            (OTHER_BUY_ID, "AlphaMarket", SELL_FAR_ID, "BetaSell", "Gold",
             2, 10, 6000, 600),
        ]),
        "jumps": sorted([
            (HOME_ID, "HomePort", SELL_INTRA_ID, "AlphaSell", "Gold",
             0, 10, 5000, 500),
            (HOME_ID, "HomePort", SELL_FAR_ID, "BetaSell", "Gold",
             2, 10, 5000, 500),
            (OTHER_BUY_ID, "AlphaMarket", SELL_INTRA_ID, "AlphaSell", "Gold",
             0, 10, 6000, 600),
            (OTHER_BUY_ID, "AlphaMarket", SELL_FAR_ID, "BetaSell", "Gold",
             2, 10, 6000, 600),
        ]),
    }
    for mode, kw in MODES:
        off = find_area_offers(cache, BASE_CFG, area_mode=mode, now=NOW)
        got = sorted(_key(o) for o in off)
        check(got == expected_none[mode],
              "У4/%s: home_station_id=None — поведение изменилось:\n"
              "  получено: %s\n  ожидалось: %s" % (mode, got,
                                                   expected_none[mode]))

    if failures:
        raise AssertionError("\n".join(failures))
    print("OK test_area_buy_station_narrow: У1-У4 во всех режимах "
          "system/radius/jumps")
    return 0


if __name__ == "__main__":
    sys.exit(main())