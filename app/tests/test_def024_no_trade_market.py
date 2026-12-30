"""app/tests/test_def024_no_trade_market.py — DEF-024 (контракт
instructions/2026-12-30/reports/04-fix-consensus-addendum.md §2,
CONSENSUS_REACHED): позиция, которой рынок НЕ торгует — supply == 0 И
demand == 0 явно — не попадает в покупку НИ при каком значении галочки
«Только в наличии». demand = None («неизвестно») НЕ ноль: правило срабатывает
только на явном demand == 0. Продажа и strict_demand не затрагиваются.

Красный→зелёный (§8 контракта): до правки движка волны WM2-B кейсы с
строкой 0/0 красные (предложение находится), после правки — зелёные.
Запуск из корня проекта: python app/tests/test_def024_no_trade_market.py
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import quick_check  # noqa: E402
from app.chain_engine import ChainConfig, build_chains  # noqa: E402
from app.data_layer import MarketRow, StationInfo  # noqa: E402
from app.trade_engine import (TradeConfig, find_area_offers,  # noqa: E402
                              find_interstellar_offers, find_trades)

NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
FRESH = "2026-12-27T11:00:00Z"

# запись из контракта §2: покупка 155996 / продажа 155988, supply=0, demand=0
BUY_X = 155996
SELL_X_SELF = 155988   # продажа на той же станции — пары не создаёт
SELL_OK = 160000       # соседний рынок с маржой

_PADS = {"large": True, "medium": True, "small": True}


def _cfg(strict_stock=False, **kw):
    d = dict(ship_name="Adder", cargo_max_t=30, pad_size="S",
             capital_cr=10_000_000, max_price_age_h=100.0,
             strict_stock=strict_stock)
    d.update(kw)
    return TradeConfig(**d)


def _st(sid, name, system_id64=1):
    return StationInfo(
        station_id=sid, system_id64=system_id64, station_name=name,
        station_type="Orbis", pads_large=True, pads_medium=True,
        pads_small=True, market_update_time=FRESH, update_time_valid=True,
        data_date=FRESH, source="test", verified_at=FRESH)


def _row(sid, symbol, buy=0, sell=0, supply=0, demand=0):
    """MarketRow; demand=None — «неизвестно» (явно, НЕ ноль)."""
    return MarketRow(
        system_id64=1, station_id=sid, station_name="st%d" % sid,
        symbol=symbol, commodity_name=symbol, category="Metals",
        buy_price=buy, sell_price=sell, supply=supply, demand=demand,
        data_date=FRESH, source="test", verified_at=FRESH)


def _com(symbol, buy, sell, supply, demand):
    return {"symbol": symbol, "name": symbol, "category": "Metals",
            "buy_price": buy, "sell_price": sell,
            "supply": supply, "demand": demand}


def _com_no_demand_key(symbol, buy, sell, supply):
    row = _com(symbol, buy, sell, supply, 0)
    del row["demand"]
    return row


def _station(sid, name, coms):
    return {"id": sid, "name": name, "type": "Orbis Starport",
            "landing_pads": dict(_PADS), "market_update_time": FRESH,
            "data_date": FRESH, "commodities": coms}


def _region(systems):
    return {
        "meta": {"anchor": "Alpha", "generated_at": FRESH, "source": "edsm"},
        "anchor": {"name": "Alpha", "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                   "distance_ly": 0.0},
        "systems": systems,
    }


def _sys(name, coords, distance_ly, stations):
    return {"name": name, "id64": None, "coords": coords,
            "distance_ly": distance_ly, "stations": stations}


def _alpha_beta(buy_supply, buy_demand, drop_key=False):
    """Alpha (покупка X на A1) + Beta (продажа X на B1, спрос 1000)."""
    if drop_key:
        buy_com = _com_no_demand_key("X", BUY_X, SELL_X_SELF, buy_supply)
    else:
        buy_com = _com("X", BUY_X, SELL_X_SELF, buy_supply, buy_demand)
    return _region([
        _sys("Alpha", {"x": 0.0, "y": 0.0, "z": 0.0}, 0.0,
             [_station(1, "A1", [buy_com])]),
        _sys("Beta", {"x": 10.0, "y": 0.0, "z": 0.0}, 10.0,
             [_station(2, "B1", [_com("X", 0, SELL_OK, 0, 1000)])]),
    ])


def main() -> int:
    checks = 0

    def ok(cond, msg):
        nonlocal checks
        if not cond:
            raise AssertionError("FAIL: %s" % msg)
        checks += 1

    stations = [_st(1, "A"), _st(2, "B")]

    # ============ 1. find_trades (buy-строка br, MarketRow) ============

    def ft(buy_supply, buy_demand, strict, **kw):
        rows = [_row(1, "X", buy=BUY_X, sell=SELL_X_SELF,
                     supply=buy_supply, demand=buy_demand),
                _row(2, "X", buy=0, sell=SELL_OK, demand=1000)]
        cfg = _cfg(strict_stock=strict, mode="from_station",
                   home_station_id=1, **kw)
        return find_trades(rows, cfg, stations, now=NOW)

    for strict in (False, True):
        ok(ft(0, 0, strict) == [],
           "find_trades: 0/0 -> нет строки покупки (strict_stock=%s)" % strict)
    ok(len(ft(0, 5000, False)) == 1,
       "find_trades: supply=0, demand>0 -> предложение при выкл. галочке")
    ok(ft(0, 5000, True) == [],
       "find_trades: supply=0, demand>0 -> галочка отсекает")
    ok(len(ft(0, None, False)) == 1,
       "find_trades: demand=None -> правило НЕ срабатывает (галочка выкл.)")
    ok(ft(0, None, True) == [],
       "find_trades: demand=None -> отсеивание только галочкой (семантика "
       "прежняя)")
    ok(len(ft(1000, 0, False)) == 1 and len(ft(1000, 0, True)) == 1,
       "find_trades: контроль supply>0/demand=0 -> предложение при любом "
       "значении")
    # продажа и strict_demand НЕ затрагиваются (контроль)
    rows_sd = [_row(1, "X", buy=BUY_X, sell=SELL_X_SELF, supply=1000),
               _row(2, "X", buy=0, sell=SELL_OK, demand=0)]
    ok(len(find_trades(rows_sd, _cfg(mode="from_station", home_station_id=1,
                                     strict_demand=False),
                       stations, now=NOW)) == 1,
       "strict_demand контроль: продажа demand=0, галочка выкл. -> offer есть")
    ok(find_trades(rows_sd, _cfg(mode="from_station", home_station_id=1,
                                 strict_demand=True),
                   stations, now=NOW) == [],
       "strict_demand контроль: продажа demand=0, галочка вкл. -> отсекается")

    # ============ 2. find_interstellar_offers (buy-строка bc, сырой dict) ============

    def ifo(strict, supply, demand, drop_key=False):
        cache = _alpha_beta(supply, demand, drop_key=drop_key)
        return find_interstellar_offers(cache, _cfg(strict_stock=strict),
                                        now=NOW)

    for strict in (False, True):
        ok(ifo(strict, 0, 0) == [],
           "interstellar: 0/0 -> нет строки покупки (strict_stock=%s)" % strict)
    ok(len(ifo(False, 0, 5000)) == 1,
       "interstellar: supply=0, demand>0 -> предложение при выкл. галочке")
    ok(ifo(True, 0, 5000) == [],
       "interstellar: supply=0, demand>0 -> галочка отсекает")
    ok(len(ifo(False, 0, None)) == 1,
       "interstellar: demand=None -> правило НЕ срабатывает")
    ok(ifo(True, 0, None) == [],
       "interstellar: demand=None -> отсеивание только галочкой")
    ok(len(ifo(False, 0, 0, drop_key=True)) == 1,
       "interstellar: ключ demand ОТСУТСТВУЕТ -> «неизвестно», правило молчит")
    ok(ifo(True, 0, 0, drop_key=True) == [],
       "interstellar: ключ demand отсутствует -> только галочка")
    ok(len(ifo(False, 1000, 0)) == 1 and len(ifo(True, 1000, 0)) == 1,
       "interstellar: контроль supply>0/demand=0 -> offer при любом значении")

    # ============ 3. find_area_offers (buy-строка bc, сырой dict) ============

    def fao(strict, supply, demand):
        cache = _region([
            _sys("Alpha", {"x": 0.0, "y": 0.0, "z": 0.0}, 0.0,
                 [_station(1, "A1", [_com("X", BUY_X, SELL_X_SELF,
                                          supply, demand)]),
                  _station(2, "A2", [_com("X", 0, SELL_OK, 0, 1000)])]),
        ])
        return find_area_offers(cache, _cfg(strict_stock=strict),
                                area_mode="system", now=NOW)

    for strict in (False, True):
        ok(fao(strict, 0, 0) == [],
           "area: 0/0 -> нет строки покупки (strict_stock=%s)" % strict)
    ok(len(fao(False, 0, 5000)) == 1,
       "area: supply=0, demand>0 -> предложение при выкл. галочке")
    ok(fao(True, 0, 5000) == [],
       "area: supply=0, demand>0 -> галочка отсекает")
    ok(len(fao(False, 0, None)) == 1,
       "area: demand=None -> правило НЕ срабатывает")
    ok(fao(True, 0, None) == [],
       "area: demand=None -> отсеивание только галочкой")
    ok(len(fao(False, 1000, 0)) == 1 and len(fao(True, 1000, 0)) == 1,
       "area: контроль supply>0/demand=0 -> offer при любом значении")

    # ============ 4. chain_engine._build_edges (флаг demand_strict_zero) ============

    def ch(supply, demand):
        cache = _region([
            _sys("Alpha", {"x": 0.0, "y": 0.0, "z": 0.0}, 0.0,
                 [_station(1, "A Port", [_com("Gold", 100, 190,
                                              supply, demand)])]),
            _sys("Beta", {"x": 10.0, "y": 0.0, "z": 0.0}, 10.0,
                 [_station(2, "B Hub", [_com("Gold", 50, 250,
                                             supply, demand)])]),
        ])
        cfg = ChainConfig(anchor_station_id=1, n_legs=2, closed=True,
                          cargo_max_t=30.0, capital_cr=1_000_000)
        return build_chains(cache, cfg, NOW)

    ok(ch(0, 0) == [],
       "chain: 0/0 -> лег невозможен (рынок не торгует товаром)")
    ok(len(ch(1000, 0)) == 1,
       "chain: контроль supply>0 -> цепочка строится")
    ok(len(ch(0, None)) == 1,
       "chain: demand=None -> demand_strict_zero=False, правило молчит")

    # ============ 5. quick_check.normalize_loops (sc — покупка, сырое) ============

    def ln(strict, supply, demand, drop_key=False):
        sc = {"name": "X", "buy_price": 5000, "sell_price": 6000,
              "supply": supply, "demand": demand}
        if drop_key:
            del sc["demand"]
        dc = {"name": "X", "buy_price": 6000, "sell_price": 8000,
              "supply": 50000, "demand": 5000}
        loops = [{"hops": [
            {"commodity": {"name": "X"},
             "source": {"station": "A Port", "system": "Sys1",
                        "x": 0.0, "y": 0.0, "z": 0.0,
                        "source_commodity": sc},
             "destination": {"station": "B Port", "system": "Sys2",
                             "x": 10.0, "y": 0.0, "z": 0.0,
                             "destination_commodity": dc},
             "distance": 10.0}]}]
        cfg = TradeConfig(ship_name="T", cargo_max_t=10, pad_size="M",
                          capital_cr=100_000, max_price_age_h=None,
                          strict_stock=strict)
        return quick_check.normalize_loops(loops, cfg)["rows"]

    for strict in (False, True):
        ok(len(ln(strict, 0, 0)) == 0,
           "normalize_loops: 0/0 -> лега нет (strict_stock=%s)" % strict)
    ok(len(ln(False, 0, 5000)) == 1,
       "normalize_loops: supply=0, demand>0 -> лега есть при выкл. галочке")
    ok(len(ln(True, 0, 5000)) == 0,
       "normalize_loops: supply=0, demand>0 -> галочка отсекает")
    ok(len(ln(False, 0, None)) == 1,
       "normalize_loops: demand=None -> правило НЕ срабатывает")
    ok(len(ln(True, 0, None)) == 0,
       "normalize_loops: demand=None -> только галочка")
    ok(len(ln(False, 0, 0, drop_key=True)) == 1,
       "normalize_loops: ключ demand отсутствует -> правило молчит")
    ok(len(ln(True, 0, 0, drop_key=True)) == 0,
       "normalize_loops: ключ demand отсутствует -> только галочка")

    print("OK test_def024_no_trade_market: %d checks" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())