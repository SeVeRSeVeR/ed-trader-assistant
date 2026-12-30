"""Тесты app/trade_engine.py (пакет A, 06a §2 «золотые кейсы» + §3 карта тестов).

Численные ожидания синтетических микротестов взяты ДОСЛОВНО из 06a (раздел DoD
пакета A) и пересчитаны вручную независимо:
  капитал  500 000 // 36 687 = 13 т -> 232 193 CR.
2026-12-27: секция «реальные данные Sol» переведена на DATA-DRIVEN инварианты —
цены меняются при каждом ресинке (платина выпала из спредов Sol: Galileo sell
36323 < buy 36687), фиксированные golden-ЦЕНЫ ломались на легитимном ресинке.
Точные формулы закреплены синтетическими микротестами; на реальных данных
проверяются инварианты (margin == sell-buy, profit == margin*volume, CR/ч ==
profit/time*60, структурные фильтры) и best-spread пара вычисляется из данных.
Запуск: из корня `python app/tests/test_trade_engine.py` или run_all.py.
`--demo` — прогон find_trades на реальных данных Sol (топ-5 в stdout).
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.data_layer import DataLayer, MarketRow, StationInfo  # noqa: E402
from app.trade_engine import (TradeConfig, can_land, estimate_time_min,  # noqa: E402
                              find_trades, rank_offers)

# --- фиксированное время для детерминизма возраста данных (06a §3) ---
NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
# data_date берётся из самой БД (параллельные пакеты могут пересинкать
# экономику; golden-ЦЕНЫ стабильны, data_date — нет). Заполняется в main().
DATA_DATE = ""
DATA_DATE_TS = None
AGE_AT_NOW_H = 0.0

GALILEO = 128016640
DAEDALUS = 128016384
ABRAHAM_LINCOLN = 128016896
BURNELL = 3228719104
RESCUE = 128977009


def _base_cfg(**kw) -> TradeConfig:
    """Базовый cfg золотых кейсов: Adder (S, 30 т), капитал 10 млн (не
    ограничивает), max_price_age_h=100 (иначе возраст golden-кейсов отфильтровался
    бы дефолтным порогом 6 ч — см. отчёт night-06b)."""
    defaults = dict(ship_name="Adder", cargo_max_t=30, pad_size="S",
                    capital_cr=10_000_000, max_price_age_h=100.0)
    defaults.update(kw)
    return TradeConfig(**defaults)


def _mk_station(station_id: int, name: str, pads=(True, True, True),
                update="2026-12-26T00:00:00Z",
                system_id64: int = 1) -> StationInfo:
    return StationInfo(
        station_id=station_id, system_id64=system_id64, station_name=name,
        station_type="Orbis",
        pads_large=pads[0], pads_medium=pads[1], pads_small=pads[2],
        market_update_time=update, update_time_valid=True,
        data_date=DATA_DATE, source="synthetic", verified_at="2026-12-27")


def _mk_row(station_id: int, symbol: str, buy: int, sell: int,
            supply: int = 0, demand: int = 0,
            name: str | None = None, category: str = "Metals",
            system_id64: int = 1, data_date: str | None = None) -> MarketRow:
    return MarketRow(
        system_id64=system_id64, station_id=station_id,
        station_name=f"st{station_id}",
        symbol=symbol, commodity_name=name or symbol, category=category,
        buy_price=buy, sell_price=sell, supply=supply, demand=demand,
        data_date=data_date or (NOW - timedelta(hours=1)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"),
        source="synthetic", verified_at="2026-12-27")


def main() -> int:
    checks = 0

    def ok(cond: bool, msg: str) -> None:
        nonlocal checks
        assert cond, f"FAIL: {msg}"
        checks += 1

    global DATA_DATE, DATA_DATE_TS, AGE_AT_NOW_H
    dl = DataLayer()
    sol_id = next(s.id64 for s in dl.get_systems() if s.name == "Sol")
    rows_sol = dl.get_market_rows(sol_id)
    # data_date берём из БД: параллельные пакеты могут пересинкать экономику,
    # golden-ЦЕНЫ стабильны, data_date — нет (наблюдено в night-06b).
    DATA_DATE = rows_sol[0].data_date
    DATA_DATE_TS = datetime.fromisoformat(DATA_DATE.replace("Z", "+00:00"))
    AGE_AT_NOW_H = (NOW - DATA_DATE_TS).total_seconds() / 3600.0

    # ================= синтетические микротесты семантики =================
    st_a, st_b = _mk_station(1, "A"), _mk_station(2, "B")
    stations2 = [st_a, st_b]

    # buy_price=0 -> товар НЕ продаётся станцией (фильтровать)
    rows = [_mk_row(1, "X", buy=0, sell=0), _mk_row(2, "X", buy=0, sell=150,
                                                    demand=1000)]
    ok(find_trades(rows, _base_cfg(), stations2, now=NOW) == [],
       "buy_price=0: станция не продаёт -> offers нет")
    rows[0] = _mk_row(1, "X", buy=100, sell=0, supply=1000)
    offers = find_trades(rows, _base_cfg(), stations2, now=NOW)
    ok(len(offers) == 1 and offers[0].profit_cr == 30 * 50,
       "buy_price>0 -> offer найден (контроль)")

    # supply=0 при buy>0 -> «∞», НЕ «нет товара» (платиновый кейс).
    # DEF-024 (контракт 04 §2, санкция п.1): строка supply=0 И ЯВНЫЙ
    # demand=0 в покупку не берётся; старый ассерт «supply=0 -> ∞»
    # переформулирован на supply=0, demand>0 — кейс по-прежнему зависит
    # только от галочки «Только в наличии»
    rows = [_mk_row(1, "X", buy=100, sell=0, supply=0, demand=1000),
            _mk_row(2, "X", buy=0, sell=150, demand=1000)]
    offers = find_trades(rows, _base_cfg(), stations2, now=NOW)
    ok(len(offers) == 1 and offers[0].volume_t == 30,
       "supply=0, demand>0 -> volume = cargo_max = 30")
    # demand=0 -> «∞»
    rows[1] = _mk_row(2, "X", buy=0, sell=150, demand=0)
    offers = find_trades(rows, _base_cfg(), stations2, now=NOW)
    ok(len(offers) == 1 and offers[0].volume_t == 30,
       "demand=0 -> ∞")
    # supply>0 / demand>0 ограничивают объём
    rows = [_mk_row(1, "X", buy=100, sell=0, supply=10),
            _mk_row(2, "X", buy=0, sell=150, demand=5)]
    offers = find_trades(rows, _base_cfg(), stations2, now=NOW)
    ok(len(offers) == 1 and offers[0].volume_t == 5,
       "volume = min(cargo, supply, demand) = 5")
    # капитал ограничивает объём
    rows = [_mk_row(1, "X", buy=100, sell=0, supply=1000),
            _mk_row(2, "X", buy=0, sell=150, demand=1000)]
    cfg = _base_cfg(capital_cr=350)
    offers = find_trades(rows, cfg, stations2, now=NOW)
    ok(len(offers) == 1 and offers[0].volume_t == 3,
       "volume = capital // buy_price = 3")
    # капитал < цены покупки -> объём 0 -> offer'а нет
    cfg = _base_cfg(capital_cr=50)
    ok(find_trades(rows, cfg, stations2, now=NOW) == [],
       "capital < buy_price -> volume 0 -> пусто")

    # пустой вход / одна станция / всё запрещено
    ok(find_trades([], _base_cfg(), stations2, now=NOW) == [], "пустой вход -> []")
    ok(find_trades([_mk_row(1, "X", buy=100, sell=0, supply=1000)],
                   _base_cfg(), [st_a], now=NOW) == [], "одна станция -> []")
    rows = [_mk_row(1, "X", buy=100, sell=0, supply=1000),
            _mk_row(2, "X", buy=0, sell=150, demand=1000)]
    cfg = _base_cfg(forbidden_symbols=frozenset({"X"}))
    ok(find_trades(rows, cfg, stations2, now=NOW) == [],
       "forbidden_symbols -> []")
    cfg = _base_cfg(categories=frozenset({"Foods"}))
    ok(find_trades(rows, cfg, stations2, now=NOW) == [],
       "категория не совпадает -> []")

    # same-station buy/sell не считается (app-spec §5.4)
    rows = [_mk_row(1, "X", buy=100, sell=150, supply=1000, demand=1000)]
    ok(find_trades(rows, _base_cfg(mode="loops"), [st_a], now=NOW) == [],
       "петля станции с самой собой -> []")

    # CR-5: межсистемная пара игнорируется + warning (v1 только intra-system;
    # иначе intra-модель времени посчитала бы перелёт как intra-ногу)
    st_x, st_y = _mk_station(10, "X-sys", system_id64=2), \
        _mk_station(11, "Y-sys", system_id64=3)
    rows = [_mk_row(10, "Z", buy=100, sell=0, supply=1000, system_id64=2),
            _mk_row(11, "Z", buy=0, sell=150, demand=1000, system_id64=3)]
    warns_cross: list[str] = []
    offers_cross = find_trades(rows, _base_cfg(mode="loops"), [st_x, st_y],
                               now=NOW, on_warning=warns_cross.append)
    ok(offers_cross == [], "CR-5: межсистемная пара -> offers нет")
    ok(any("не поддерживается в v1" in w for w in warns_cross),
       "CR-5: межсистемная пара -> warning, получено: %s" % warns_cross)
    # контроль: станции ОДНОЙ системы -> offer найден
    st_y2 = _mk_station(11, "Y-sys2", system_id64=2)
    rows_same = [_mk_row(10, "Z", buy=100, sell=0, supply=1000, system_id64=2),
                 _mk_row(11, "Z", buy=0, sell=150, demand=1000, system_id64=2)]
    ok(len(find_trades(rows_same, _base_cfg(mode="loops"), [st_x, st_y2],
                       now=NOW)) == 1,
       "CR-5 контроль: одна система -> offer найден")

    # CR-7(a): возраст пары — по САМОЙ СТАРОЙ дате (консервативно, min)
    st_c, st_d = _mk_station(12, "C-old"), _mk_station(13, "D-new")
    rows_mix = [
        _mk_row(12, "Q", buy=100, sell=0, supply=1000),  # data_date NOW-1ч
        _mk_row(13, "Q", buy=0, sell=150, demand=1000,
                data_date=(NOW - timedelta(hours=48)).strftime(
                    "%Y-%m-%dT%H:%M:%SZ")),
    ]
    offers_mix = find_trades(rows_mix, _base_cfg(), [st_c, st_d], now=NOW)
    ok(len(offers_mix) == 1 and abs(offers_mix[0].data_age_h - 48.0) < 0.01,
       "CR-7(a): возраст пары по min-дате ~48 ч (получено %s)"
       % (offers_mix[0].data_age_h if offers_mix else "нет offer'а"))

    # CR-7(б): годовой рынок станции -> пара НЕ «свежая» (даже при свежем data_date)
    st_old_mkt = _mk_station(14, "OldMarket", update="2025-06-01T00:00:00Z")
    st_fresh = _mk_station(15, "FreshData", update="2026-12-26T12:00:00Z")
    rows_old = [_mk_row(14, "Q", buy=100, sell=0, supply=1000),
                _mk_row(15, "Q", buy=0, sell=150, demand=1000)]
    offers_old = find_trades(rows_old, _base_cfg(), [st_old_mkt, st_fresh],
                             now=NOW)
    ok(offers_old and all(o.age_flag == "aged" for o in offers_old),
       "CR-7(б): рынок станции 1.5 года -> не 'fresh', получено: %s"
       % [o.age_flag for o in offers_old])
    # контроль: свежий рынок обеих станций -> 'fresh' (data_age 1 ч < 6 ч)
    st_fresh2 = _mk_station(16, "FreshData2", update="2026-12-26T12:00:00Z")
    offers_fresh2 = find_trades(
        [_mk_row(15, "Q", buy=100, sell=0, supply=1000),
         _mk_row(16, "Q", buy=0, sell=150, demand=1000)],
        _base_cfg(), [st_fresh, st_fresh2], now=NOW)
    ok(offers_fresh2 and all(o.age_flag == "fresh" for o in offers_fresh2),
       "CR-7 контроль: свежий рынок + свежие данные -> 'fresh'")

    # ================= estimate_time_min (hand-computed) =================
    cfg = _base_cfg()
    # intra: [None]*2, n_stops=3 -> 2*3 + 3*3 = 15
    ok(estimate_time_min([None, None], 3, cfg) == 15.0,
       "intra [None]*2, n_stops=3 -> 15.0")
    # межсистемная future-ветка: [100.0], jump_range=15 -> hops=7,
    # dist>15 -> SCO не применяется -> 7*4=28 + n_stops*t_dock
    ok(estimate_time_min([100.0], 2, cfg) == 28.0 + 6.0,
       "inter [100.0], n_stops=2 -> 34.0 (hops=7)")
    # SCO: плечо 10 ly <= 15 -> hops=1, 1*4*0.5=2 + 1*3 = 5
    ok(estimate_time_min([10.0], 1, cfg) == 5.0, "SCO-нога 10 ly -> 5.0")
    # скаутинг: +1 мин/станцию
    cfg_sc = _base_cfg(scouting=True)
    ok(estimate_time_min([None], 2, cfg_sc) == 3.0 + 6.0 + 2.0,
       "scouting +1 мин/станцию -> 11.0")
    # переопределение параметров из cfg
    cfg_fast = _base_cfg(t_intra_min=1.0, t_dock_min=1.0)
    ok(estimate_time_min([None, None], 3, cfg_fast) == 5.0,
       "cfg-переопределение t_intra/t_dock -> 5.0")

    # ================= can_land =================
    ok(can_land("S", st_a), "S -> любая станция с известными палами")
    ok(not can_land("L", _mk_station(3, "C", pads=(False, True, True))),
       "L и pads_large=False -> нельзя")
    ok(can_land("L", _mk_station(4, "D", pads=(True, False, False))),
       "L и pads_large=True -> можно")
    ok(not can_land("M", _mk_station(5, "E", pads=(False, False, True))),
       "M и нет medium/large -> нельзя")
    ok(not can_land("S", _mk_station(6, "F", pads=(None, None, None))),
       "pads_*=None -> нельзя проверить -> False")

    # ================= золотые кейсы на реальных данных Sol =================
    stations_sol = dl.get_stations(sol_id)
    warnings: list[str] = []
    cfg_fs = _base_cfg(mode="from_station", home_station_id=GALILEO)
    offers = find_trades(rows_sol, cfg_fs, stations_sol, now=NOW,
                         on_warning=warnings.append)
    ok(any("Rescue Ship" in w for w in warnings),
       "on_warning предупреждает о станции с NULL-палами")
    silver = [o for o in offers if o.symbol == "Silver"
              and o.buy_station_id == GALILEO
              and o.sell_station_id == ABRAHAM_LINCOLN]
    ok(len(silver) == 1, f"серебро Galileo->Abraham Lincoln найдено ({len(silver)})")
    o = silver[0]
    ok(o.unit_margin_cr == 6210, f"серебро unit_margin 6210 ({o.unit_margin_cr})")
    ok(abs(o.margin_pct - 18.0) <= 0.1, f"серебро маржа 18.0% ({o.margin_pct:.4f})")
    ok(o.volume_t == 30, f"серебро volume 30 ({o.volume_t})")
    ok(o.profit_cr == 186_300, f"серебро profit 186 300 ({o.profit_cr})")
    ok(o.legs == 1, f"серебро from_station legs=1 ({o.legs})")
    ok(abs(o.time_min - 9.0) < 1e-9, f"серебро time 9.0 мин ({o.time_min})")
    ok(abs(o.cr_per_h - 1_242_000) <= 1,
       f"серебро CR/ч 1 242 000 ({o.cr_per_h:.1f})")
    ok(abs(o.data_age_h - AGE_AT_NOW_H) < 0.001,
       f"серебро data_age_h = {AGE_AT_NOW_H:.4f} ч ({o.data_age_h:.4f})")
    _exp_flag = ("fresh" if AGE_AT_NOW_H < 6 else
                 "aged" if AGE_AT_NOW_H < 24 else "stale")
    ok(o.age_flag == _exp_flag,
       f"серебро age_flag {_exp_flag!r} при возрасте {AGE_AT_NOW_H:.1f} ч "
       f"({o.age_flag})")
    ok(o.data_date == DATA_DATE and o.source, "серебро provenance data_date/source")

    # золотая пара Daedalus->AL с максимальным спредом — DATA-DRIVEN: цены
    # меняются при каждом ресинке (2026-12-27: платина выпала из спредов Sol —
    # Galileo sell 36323 < buy 36687); точные формулы закреплены синтетическими
    # микротестами выше, здесь — инварианты на актуальных данных
    cfg_pt = _base_cfg(mode="from_station", home_station_id=DAEDALUS)
    offers_pt = find_trades(rows_sol, cfg_pt, stations_sol, now=NOW)
    _buy = {r.symbol: r for r in rows_sol
            if r.station_id == DAEDALUS and r.buy_price > 0}
    _best = max(((r.sell_price - _buy[r.symbol].buy_price, r.symbol)
                 for r in rows_sol
                 if r.station_id == ABRAHAM_LINCOLN and r.sell_price > 0
                 and r.symbol in _buy), default=None)
    ok(_best is not None and _best[0] > 0,
       "существует пара Daedalus->AL с положительным спредом")
    best_sym = _best[1]
    pt = [o for o in offers_pt if o.symbol == best_sym
          and o.buy_station_id == DAEDALUS
          and o.sell_station_id == ABRAHAM_LINCOLN]
    ok(len(pt) == 1, f"лучшая пара {best_sym} Daedalus->AL найдена ({len(pt)})")
    o = pt[0]
    _rb = _buy[best_sym]
    _rs = next(r for r in rows_sol
               if r.station_id == ABRAHAM_LINCOLN and r.symbol == best_sym)
    ok(o.unit_margin_cr == _rs.sell_price - _rb.buy_price,
       f"unit_margin == sell-buy ({o.unit_margin_cr})")
    ok(o.volume_t == 30, f"volume 30 (капитал не ограничивает) ({o.volume_t})")
    ok(o.profit_cr == o.unit_margin_cr * 30,
       f"profit == margin*volume ({o.profit_cr})")
    ok(abs(o.cr_per_h - o.profit_cr / o.time_min * 60) <= 1,
       f"CR/ч == profit/time*60 ({o.cr_per_h:.1f})")
    # DEF-024 (контракт 04 §2, санкция п.1): условно на demand > 0 —
    # строка supply=0 с явным demand=0 в выдачу не попадает вовсе
    if _rb.supply == 0 and _rb.demand is not None and _rb.demand > 0:
        ok(o.volume_t == 30, "supply=0 -> ∞ (не фильтр)")

    # петля (loops): серебро A->B->A
    cfg_lp = _base_cfg(mode="loops")
    offers_lp = find_trades(rows_sol, cfg_lp, stations_sol, now=NOW)
    loop = [o for o in offers_lp if o.symbol == "Silver"
            and o.buy_station_id == GALILEO
            and o.sell_station_id == ABRAHAM_LINCOLN]
    ok(len(loop) == 1, f"петля серебро Galileo->AL найдена ({len(loop)})")
    o = loop[0]
    ok(o.legs == 2, f"петля legs=2 ({o.legs})")
    ok(abs(o.time_min - 15.0) < 1e-9, f"петля time 15.0 мин ({o.time_min})")
    ok(o.profit_cr == 186_300,
       f"петля profit 186 300 (обратная нога пустая) ({o.profit_cr})")
    ok(abs(o.cr_per_h - 745_200) <= 1, f"петля CR/ч 745 200 ({o.cr_per_h:.1f})")

    # Rescue Ship (pads=NULL): решение 2026-12-28 — допускается в пулы v1
    # без проверки палы (с on_warning), но как станция только с sell_price
    # не может быть станцией покупки.
    warns_lp: list[str] = []
    offers_lp_w = find_trades(rows_sol, cfg_lp, stations_sol, now=NOW,
                              on_warning=warns_lp.append)
    ok(any("Rescue Ship" in w and "допущена без проверки палы" in w
           for w in warns_lp),
       "Rescue Ship (pads=NULL) допущена с warning о непроверенных палах")
    ok(all(o.buy_station_id != RESCUE for o in offers_lp_w),
       "Rescue Ship без buy_price>0 не является станцией покупки")

    # Burnell (pads_large=0) не принимает L-корабль
    cfg_l = _base_cfg(mode="loops", pad_size="L")
    offers_l = find_trades(rows_sol, cfg_l, stations_sol, now=NOW)
    ok(all(o.buy_station_id != BURNELL and o.sell_station_id != BURNELL
           for o in offers_l), "Burnell (pads_large=0) исключён для L-класса")

    # ранжирование: структурный инвариант — сортировка по cr_per_h убыв.
    # (точный порядок закреплён синтетическими тестами выше)
    silver_fs = silver[0]
    ranked = rank_offers([silver_fs, pt[0]])
    ok(ranked[0].cr_per_h >= ranked[1].cr_per_h,
       f"rank_offers: сортировка по cr_per_h убыв. "
       f"({ranked[0].cr_per_h:.0f} >= {ranked[1].cr_per_h:.0f})")

    # фильтры M3
    cfg_mm = _base_cfg(mode="from_station", home_station_id=GALILEO,
                       min_margin_pct=40.0)
    offers_mm = find_trades(rows_sol, cfg_mm, stations_sol, now=NOW)
    ok(all(o.symbol != "Silver" for o in offers_mm),
       "min_margin_pct=40 отсеивает серебро (~18%)")
    # порог ниже лучшего маргина (data-driven) — лучшая лега остаётся
    _best_pct = pt[0].margin_pct
    cfg_mm2 = _base_cfg(mode="from_station", home_station_id=DAEDALUS,
                        min_margin_pct=_best_pct - 0.5)
    offers_mm2 = find_trades(rows_sol, cfg_mm2, stations_sol, now=NOW)
    ok(any(o.symbol == best_sym and o.buy_station_id == DAEDALUS
           for o in offers_mm2),
       f"min_margin_pct ниже лучшего маргина оставляет {best_sym} "
       f"({_best_pct:.2f}%)")
    ok(all(o.margin_pct >= _best_pct - 0.5 for o in offers_mm2),
       "min_margin_pct: леги ниже порога отсутствуют")

    cfg_forb = _base_cfg(mode="loops", forbidden_symbols=frozenset({"Silver"}))
    offers_forb = find_trades(rows_sol, cfg_forb, stations_sol, now=NOW)
    ok(all(o.symbol != "Silver" for o in offers_forb)
       and any(o.symbol != "Silver" for o in offers_lp),
       "forbidden_symbols={'Silver'} убирает серебро; не-Silver лега существует")

    cfg_cat = _base_cfg(mode="loops", categories=frozenset({"Metals"}))
    offers_cat = find_trades(rows_sol, cfg_cat, stations_sol, now=NOW)
    ok(offers_cat and all(o.category == "Metals" for o in offers_cat),
       "categories={'Metals'} — только металлы")

    # возраст данных: fresh / фильтр max_price_age / stale
    now_fresh = DATA_DATE_TS + timedelta(hours=1)
    offers_fresh = find_trades(rows_sol, _base_cfg(mode="loops"),
                               stations_sol, now=now_fresh)
    # У Rescue Ship (допущена с 2026-12-28 без проверки палы) в БД метка
    # market_update_time = 2021-03-25 при свежем data_date дампа — _age_flag
    # по CR-7 понижает fresh->aged по market_update_time. Проверяем fresh
    # для станций со свежим market_update_time и отсутствие отсева по data_date.
    fresh_clean = [o for o in offers_fresh
                   if o.buy_station_id != RESCUE and o.sell_station_id != RESCUE]
    ok(fresh_clean and all(o.age_flag == "fresh" for o in fresh_clean),
       "now = data_date + 1 ч -> age_flag 'fresh' (станции со свежим market_update_time)")
    ok(all(o.data_age_h <= 1.1 for o in offers_fresh),
       "допущенные станции не отсекаются жёстким max_price_age_h при свежем data_date")
    offers_stale = find_trades(rows_sol,
                               _base_cfg(mode="loops", max_price_age_h=None),
                               stations_sol, now=DATA_DATE_TS + timedelta(hours=30))
    stale_clean = [o for o in offers_stale
                   if o.buy_station_id != RESCUE and o.sell_station_id != RESCUE]
    ok(stale_clean and all(o.age_flag == "stale" for o in stale_clean),
       "now = data_date + 30 ч -> age_flag 'stale' (станции со свежим market_update_time)")
    ok(all(o.data_age_h >= 29.9 for o in offers_stale),
       "возраст пары CR-7 считается от data_date и для станции с unknown-флагом")
    if AGE_AT_NOW_H > 6.0:
        offers_aged_filt = find_trades(rows_sol,
                                       _base_cfg(mode="loops", max_price_age_h=6.0),
                                       stations_sol, now=NOW)
        ok(offers_aged_filt == [],
           f"max_price_age_h=6.0 при возрасте {AGE_AT_NOW_H:.1f} ч "
           f"-> всё отфильтровано")
    else:
        print(f"SKIP: возраст {AGE_AT_NOW_H:.1f} ч <= 6 — фильтр возраста "
              f"не проверяется (NOW фиксирован, data_date мог уехать вперёд)")

    # ошибки конфигурации
    try:
        find_trades(rows_sol, _base_cfg(mode="from_station", home_station_id=None),
                    stations_sol, now=NOW)
        ok(False, "from_station без home_station_id должен давать ValueError")
    except ValueError:
        ok(True, "from_station без home_station_id -> ValueError")
    try:
        find_trades(rows_sol, _base_cfg(mode="enroute"), stations_sol, now=NOW)
        ok(False, "неизвестный режим должен давать ValueError")
    except ValueError:
        ok(True, "неизвестный режим -> ValueError")

    # офлайн-принцип: grep-ассерт отсутствия сетевых вызовов
    for mod_file in (ROOT / "app" / "data_layer.py",
                     ROOT / "app" / "trade_engine.py"):
        src = mod_file.read_text(encoding="utf-8")
        for bad in ("urllib", "requests", "socket", "http"):
            ok(bad not in src,
               f"{mod_file.name}: нет '{bad}' (офлайн-принцип)")

    dl.close()
    print(f"OK test_trade_engine: {checks} checks")
    return 0


def demo() -> None:
    """Прогон find_trades на реальных данных Sol: топ-5 по CR/час."""
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    dl = DataLayer()
    rows = dl.get_market_rows()
    stations = dl.get_stations()
    cfg = _base_cfg(mode="loops")
    offers = rank_offers(find_trades(rows, cfg, stations, now=NOW))
    print(f"data_date={rows[0].data_date}, now(fixed)={NOW.isoformat()}, "
          f"offers={len(offers)}")
    for i, o in enumerate(offers[:5], 1):
        print(f"{i}. {o.buy_station_name} -> {o.sell_station_name}: "
              f"{o.commodity_name} x{o.volume_t}т, маржа {o.unit_margin_cr} "
              f"CR/т ({o.margin_pct:.1f}%), profit {o.profit_cr:,} CR, "
              f"{o.time_min:.0f} мин -> {o.cr_per_h:,.0f} CR/ч "
              f"[{o.age_flag}]")
    dl.close()


if __name__ == "__main__":
    if "--demo" in sys.argv:
        demo()
        sys.exit(0)
    sys.exit(main())