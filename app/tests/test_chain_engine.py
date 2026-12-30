"""Тесты app/chain_engine.py — chain-builder «Сложных маршрутов» (задача C).

Синтетические регионы (БЕЗ сети):
  golden — Alpha(0,0,0)/Beta(10,0,0)/Gamma(0,10,0), все пары <= 15 ly
    (jump_range 15): Gold 100@Alpha -> 150@Beta; Silver 200@Beta -> 260@Gamma;
    Gold 110@Gamma -> 140@Alpha (возврат). Петля N=3: A->B->G->A (2 торговые
    + лега возврата 3), прибыли 1500/1800/900, время каждой леги 5.0
    (SCO 2 + t_dock 3), итог 4200 CR / 15.0 мин / 16800 CR/ч. Петля N=2:
    A->B + порожний возврат B->A (в якоре нечего продавать).
  diverge — коридоры с РАЗНЫМ временем/прибылью (критерии) + Extreme
    (геометрический обрыв возврата).
  intra — две станции ОДНОЙ системы (intra-легa: t_intra + t_dock).

N5 (вечерний batch 2026-12-29, волна C): топливо лега (leg_fuel_t —
инверсия формулы дальности jump_range.py:296-297), ChainLeg.fuel_t /
ChainOffer.total_fuel_t, laden-guard гружёных лег, честный фолбэк при
недоступных данных корабля. Интеграционные проверки топлива используют
реальные data/coriolis (корабль Adder) — как test_jump_range.py.

Запуск: из корня `python app/tests/test_chain_engine.py` или run_all.py.
"""
from __future__ import annotations

import copy
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.chain_engine import (ChainConfig, build_chains)  # noqa: E402

NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
FRESH = (NOW - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
FRESH_UPD = (NOW - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
SQRT200 = math.sqrt(200.0)  # Beta(10,0,0) -> Gamma(0,10,0)


def _com(symbol, buy, sell, supply=0, demand=0):
    # DEF-024 (контракт 04 §2, санкция п.4): buy-строкам supply=1000;
    # кейсы «supply=5 -> объём 5» и «demand=10 -> объём 10» задают
    # значения явно и не трогаются
    return {"symbol": symbol, "name": symbol, "category": "Metals",
            "buy_price": buy, "sell_price": sell,
            "supply": (1000 if buy > 0 and not supply else supply),
            "demand": demand}


def _st(name, sid, coms, pads=None, data_date=FRESH, upd=FRESH_UPD):
    return {"id": sid, "name": name, "type": "Orbis Starport",
            "landing_pads": pads, "market_update_time": upd,
            "data_date": data_date, "commodities": coms}


def _sys(name, x, y, z, distance, stations):
    return {"name": name, "id64": None,
            "coords": {"x": float(x), "y": float(y), "z": float(z)},
            "distance_ly": distance, "stations": stations}


def golden_region():
    return {
        "meta": {"anchor": "Alpha", "radius_ly": 20.0, "source": "edsm",
                 "generated_at": FRESH, "ttl_h": 6.0,
                 "stats": {"systems_total": 3, "systems_ok": 3,
                           "systems_empty": 0, "errors": [], "requests": 9,
                           "elapsed_s": 1.0}},
        "anchor": {"name": "Alpha",
                   "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                   "distance_ly": 0.0},
        "systems": [
            _sys("Alpha", 0, 0, 0, 0.0,
                 [_st("Alpha Port", 1,
                      [_com("Gold", 100, 140), _com("Silver", 0, 0)])]),
            _sys("Beta", 10, 0, 0, 10.0,
                 [_st("Beta Hub", 2,
                      [_com("Gold", 0, 150), _com("Silver", 200, 0)])]),
            _sys("Gamma", 0, 10, 0, 10.0,
                 [_st("Gamma Mine", 3,
                      [_com("Silver", 0, 260), _com("Gold", 110, 0)])]),
        ],
    }


def diverge_region(with_extreme=False):
    """Коридоры с РАЗНЫМ временем/прибылью (критерии); jump_range=30 в cfg:
    Alpha(0,0,0) торгует Q@100 и S@100, покупает R@220.
    Near(7,0,0): продаёт Q@150, покупает R@200 (плечо <= 15 -> SCO, 5 мин).
    Far(28,0,0): продаёт S@120, покупает U@300 (A->F 28 ly: 1 hop, БЕЗ SCO,
      7 мин; F->B 18 ly: БЕЗ SCO, 7 мин).
    Beta(10,0,0): покупает U@360. Extreme(35,0,0): покупает U@400
      (E->A 35 ly > 30 -> геометрический обрыв возврата).
    Цепочки (open N=2): A->N->A (2100 CR / 10 мин / 12600 CR/ч) и
    A->F->B (2400 CR / 14 мин / ~10286 CR/ч) — критерии расходятся."""
    systems = [
        _sys("Alpha", 0, 0, 0, 0.0,
             [_st("Alpha Port", 1, [_com("Q", 100, 0), _com("S", 100, 0),
                                    _com("R", 0, 220)])]),
        _sys("Near", 7, 0, 0, 7.0,
             [_st("Near Depot", 2, [_com("Q", 0, 150), _com("R", 200, 0)])]),
        _sys("Far", 28, 0, 0, 28.0,
             [_st("Far Outpost", 3, [_com("S", 0, 120), _com("U", 300, 0)])]),
        _sys("Beta", 10, 0, 0, 10.0,
             [_st("Beta Hub", 4, [_com("U", 0, 360)])]),
    ]
    if with_extreme:
        systems.append(_sys("Extreme", 35, 0, 0, 35.0,
                            [_st("Extreme Hub", 5, [_com("U", 0, 400)])]))
    return {"meta": {"anchor": "Alpha", "source": "edsm"},
            "anchor": {"name": "Alpha",
                       "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                       "distance_ly": 0.0},
            "systems": systems}


def intra_region():
    """Одна система Alpha: Alpha Port (якорь, продаёт Gold@100, покупает
    T@260) и Alpha Dock (продаёт Gold@150, покупает T@200)."""
    return {"meta": {"anchor": "Alpha", "source": "edsm"},
            "anchor": {"name": "Alpha",
                       "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                       "distance_ly": 0.0},
            "systems": [
                _sys("Alpha", 0, 0, 0, 0.0,
                     [_st("Alpha Port", 1, [_com("Gold", 100, 0),
                                            _com("T", 0, 260)]),
                      _st("Alpha Dock", 2, [_com("Gold", 0, 150),
                                            _com("T", 200, 0)])]),
            ]}


def _cfg(**kw):
    defaults = dict(anchor_station_id=1)
    defaults.update(kw)
    return ChainConfig(**defaults)


def main() -> int:
    checks = 0

    def ok(cond: bool, msg: str) -> None:
        nonlocal checks
        assert cond, f"FAIL: {msg}"
        checks += 1

    # ================= 0) контракт интерфейса =================
    c0 = ChainConfig(anchor_station_id=1)
    ok(c0.n_legs == 2 and c0.closed is True and c0.criterion == "cr_per_h"
       and c0.cargo_max_t == 30.0 and c0.capital_cr == 10_000_000.0
       and c0.pad_size is None and c0.max_price_age_h is None
       and c0.continue_with_best is False and c0.min_profit_cr == 0.0
       and c0.jump_range_ly == 15.0 and c0.t_jump_min == 4.0
       and c0.t_intra_min == 3.0 and c0.t_dock_min == 3.0 and c0.top_n == 10,
       "дефолты ChainConfig = контракт задачи C")
    # N5: расширение контракта — поля со значением по умолчанию
    ok(c0.ship is None and c0.mass_empty_t is None,
       "N5: дефолты ship/mass_empty_t = None (существующие вызовы не меняются)")

    region = golden_region()

    # ========= 1) петля N=3 A->B->G->A (2 торговые + возврат) — числа =======
    offers = build_chains(region, _cfg(n_legs=3), NOW)
    ok(len(offers) == 1, "golden closed N=3: ровно 1 цепочка (%d)"
       % len(offers))
    o = offers[0]
    ok([l.step for l in o.legs] == [1, 2, 3],
       "n_legs=3 ВСЕГО: шаги [1,2,3] (2 торговые + лега возврата 3) (%s)"
       % [l.step for l in o.legs])
    l1, l2, l3 = o.legs
    ok((l1.system_name, l1.station_id, l1.station_name) == ("Beta", 2, "Beta Hub")
       and (l1.symbol, l1.commodity_name) == ("Gold", "Gold")
       and (l1.buy_price, l1.sell_price) == (100, 150)
       and l1.volume_t == 30.0 and l1.unit_margin_cr == 50
       and l1.profit_cr == 1500 and l1.hops == 1 and l1.distance_ly == 10.0,
       "лега 1: Gold 100->150, 30 т, +1500, dist 10 (%s)" % (l1,))
    ok(abs(l1.time_min - 5.0) < 1e-9,
       "лега 1 время 5.0 = SCO(1 hop x 4 x 0.5) + t_dock 3 (%s)" % l1.time_min)
    ok((l2.system_name, l2.station_id, l2.station_name)
       == ("Gamma", 3, "Gamma Mine") and l2.symbol == "Silver"
       and (l2.buy_price, l2.sell_price) == (200, 260)
       and l2.profit_cr == 1800 and l2.hops == 1
       and abs(l2.distance_ly - SQRT200) < 1e-9,
       "лега 2: Silver 200->260, +1800, dist sqrt(200)")
    ok(abs(l2.time_min - 5.0) < 1e-9, "лега 2 время 5.0 (SCO)")
    ok((l3.system_name, l3.station_id, l3.station_name)
       == ("Alpha", 1, "Alpha Port") and l3.symbol == "Gold"
       and (l3.buy_price, l3.sell_price) == (110, 140)
       and l3.volume_t == 30.0 and l3.unit_margin_cr == 30
       and l3.profit_cr == 900 and l3.hops == 1 and l3.distance_ly == 10.0,
       "лега 3 (возврат): Gold 110->140 в якорь, +900")
    ok(l1.data_date == FRESH and l1.source == "region:edsm"
       and l1.note is None and l2.note is None and l3.note is None,
       "поля source/data_date/note лег")
    ok(abs(l1.data_age_h - 1.0) < 1e-6 and l1.age_flag == "fresh",
       "возраст пары 1 ч -> fresh")
    ok(o.total_profit_cr == 4200 and abs(o.total_time_min - 15.0) < 1e-9
       and abs(o.cr_per_h - 16800.0) < 1e-6 and o.jumps_total == 3
       and o.systems_count == 3,
       "итог: 4200 CR / 15.0 мин / 16800 CR/ч / 3 прыжка / 3 системы (%s/%s)"
       % (o.total_profit_cr, o.cr_per_h))
    ok(abs(o.chain_age_h - 1.0) < 1e-6 and o.finished_at_anchor is True
       and o.truncated is False and o.truncation_note is None,
       "chain_age 1 ч, finished_at_anchor, не truncated")

    # ========= 1b) петля N=2 — ровно 2 лега: торговая A->B + возврат B->A =====
    offers = build_chains(region, _cfg(n_legs=2), NOW)
    ok(len(offers) == 1, "golden closed N=2: ровно 1 цепочка (%d)"
       % len(offers))
    o2 = offers[0]
    ok([l.step for l in o2.legs] == [1, 2],
       "N=2 ВСЕГО: ровно 2 лега, шаги [1,2] (%s)" % [l.step for l in o2.legs])
    ok((o2.legs[0].system_name, o2.legs[0].symbol) == ("Beta", "Gold")
       and o2.legs[0].profit_cr == 1500,
       "N=2 лега 1 (торговая): Gold 100->150 в Beta, +1500")
    ret2 = o2.legs[1]
    ok((ret2.system_name, ret2.station_id, ret2.station_name)
       == ("Alpha", 1, "Alpha Port") and ret2.symbol == ""
       and ret2.profit_cr == 0 and ret2.note == "порожний возврат"
       and ret2.hops == 1 and abs(ret2.distance_ly - 10.0) < 1e-9
       and abs(ret2.time_min - 5.0) < 1e-9,
       "N=2 лега 2 — ВОЗВРАТ B->A (в якоре нечего продавать -> порожний): "
       "0 CR, время тратится честно")
    ok(o2.total_profit_cr == 1500 and abs(o2.total_time_min - 10.0) < 1e-9
       and abs(o2.cr_per_h - 9000.0) < 1e-6 and o2.jumps_total == 2
       and o2.systems_count == 2 and o2.finished_at_anchor is True
       and o2.truncated is False,
       "N=2 итог: 1500 CR / 10.0 мин / 9000 CR/ч / 2 прыжка / 2 системы, "
       "петля замкнута")

    # ================= 2) открытая цепочка N=3 =================
    offers = build_chains(region, _cfg(n_legs=3, closed=False), NOW)
    ok(len(offers) == 2, "open N=3: 2 цепочки (G->B и G->A Gold) (%d)"
       % len(offers))
    ok(all(len(o.legs) == 3 and not o.truncated for o in offers),
       "open N=3: у всех по 3 леги, без truncated")
    ok(offers[0].total_profit_cr == 4500,
       "лучшая (cr_per_h, время равное): G->B Gold +1200 => 4500 (%d)"
       % offers[0].total_profit_cr)
    ok(offers[0].legs[-1].system_name == "Beta"
       and offers[0].legs[-1].unit_margin_cr == 40
       and offers[0].legs[-1].profit_cr == 1200,
       "лега 3 лучшей: Gold 110->150 в Beta, +1200")
    ok(offers[1].legs[-1].system_name == "Alpha"
       and offers[1].legs[-1].profit_cr == 900
       and offers[1].finished_at_anchor is True,
       "цепочка 2: финиш в якоре (open, честно посчитано)")
    ok(offers[0].finished_at_anchor is False,
       "цепочка 1 финиш в Beta -> finished_at_anchor False")

    # ================= 3) строгость closed: убыточное плечо + порожний возврат =
    r3a = golden_region()
    r3a["systems"][0]["stations"][0]["commodities"][0]["sell_price"] = 105
    offers = build_chains(r3a, _cfg(n_legs=3), NOW)
    ok(len(offers) == 1, "3a: 1 цепочка")
    o = offers[0]
    ok(len(o.legs) == 3 and o.legs[-1].unit_margin_cr == -5
       and o.legs[-1].profit_cr == -150,
       "3a: убыточная лега возврата видна: margin -5, profit -150 (%s)"
       % [(l.unit_margin_cr, l.profit_cr) for l in o.legs])
    ok(o.total_profit_cr == 3150 and o.finished_at_anchor is True
       and not o.truncated,
       "3a: убыток НЕ скрыт в итоге (1500+1800-150=3150), петля замкнута")
    r3b = golden_region()
    r3b["systems"][0]["stations"][0]["commodities"][0]["sell_price"] = 0
    offers = build_chains(r3b, _cfg(n_legs=3), NOW)
    o = offers[0]
    ret = o.legs[-1]
    ok(len(o.legs) == 3 and ret.symbol == "" and ret.volume_t == 0.0
       and ret.profit_cr == 0 and ret.age_flag == "unknown"
       and ret.note == "порожний возврат" and ret.hops == 1
       and abs(ret.distance_ly - 10.0) < 1e-9 and abs(ret.time_min - 5.0) < 1e-9,
       "3b: в якоре нечего продавать -> порожний возврат (0 CR, время есть)")
    ok(o.total_profit_cr == 3300 and abs(o.total_time_min - 15.0) < 1e-9
       and abs(o.cr_per_h - 13200.0) < 1e-6 and o.finished_at_anchor is True,
       "3b: итог 3300 CR / 15.0 мин (3 леги x 5.0) / 13200 CR/ч, петля замкнута")

    # ================= 4) капитал и объём =================
    offers = build_chains(region, _cfg(n_legs=3, capital_cr=2000.0), NOW)
    o = offers[0]
    ok([l.volume_t for l in o.legs] == [20.0, 15.0, 30.0],
       "4: капитал 2000 -> объёмы 20/15/30 (capital//buy) (%s)"
       % [l.volume_t for l in o.legs])
    ok([l.profit_cr for l in o.legs] == [1000, 900, 900]
       and o.total_profit_cr == 2800,
       "4: прибыли 1000/900/900, итог 2800 (капитал накапливается)")
    # без накопления лега 2 была бы min(30, 2000//200)=10 т — контрпроверка
    ok(o.legs[1].volume_t == 15.0,
       "4: capital_2 = capital_1 + profit_1 (15 т, а не 10 т)")
    r4s = golden_region()
    r4s["systems"][0]["stations"][0]["commodities"][0]["supply"] = 5
    offers = build_chains(r4s, _cfg(n_legs=3), NOW)
    ok(offers[0].legs[0].volume_t == 5.0
       and offers[0].legs[0].profit_cr == 250,
       "4: supply=5 на станции покупки -> объём 5 т")
    r4d = golden_region()
    r4d["systems"][1]["stations"][0]["commodities"][0]["demand"] = 10
    offers = build_chains(r4d, _cfg(n_legs=3), NOW)
    ok(offers[0].legs[0].volume_t == 10.0
       and offers[0].legs[0].profit_cr == 500,
       "4: demand=10 на станции продажи -> объём 10 т")

    # ================= 5) обрыв и continue_with_best =================
    r5 = golden_region()
    r5["systems"][2]["stations"][0]["commodities"] = [_com("Silver", 0, 260)]
    offers = build_chains(r5, _cfg(n_legs=4, closed=True), NOW)
    ok(len(offers) == 1 and offers[0].truncated is True
       and offers[0].truncation_note == "продолжений нет"
       and len(offers[0].legs) == 2
       and offers[0].finished_at_anchor is False,
       "5: тупик Gamma -> truncated 'продолжений нет', 2 леги из 3 лег "
       "(N=4 closed) (%s)"
       % [(o.truncated, o.truncation_note) for o in offers])
    r5z = copy.deepcopy(r5)
    r5z["systems"][2]["stations"][0]["commodities"].append(_com("Z", 300, 0))
    r5z["systems"][0]["stations"][0]["commodities"].append(_com("Z", 0, 300))
    offers = build_chains(r5z, _cfg(n_legs=4, closed=True,
                                    continue_with_best=True), NOW)
    ok(len(offers) == 1 and offers[0].truncated is False,
       "5: continue_with_best -> цепочка достроена, не truncated")
    o = offers[0]
    ok(len(o.legs) == 3 and o.legs[-1].note == "продолжено с лучшим доступным"
       and o.legs[-1].unit_margin_cr == 0 and o.legs[-1].profit_cr == 0
       and o.legs[-1].symbol == "Z",
       "5: лега-достройка Z margin 0 помечена note (%s)" % (o.legs[-1],))
    ok(o.truncation_note == "продолжено с лучшим доступным"
       and o.finished_at_anchor is True,
       "5: truncation_note 'продолжено с лучшим доступным', финиш в якоре")
    # якорь без единой леги -> пустой список (не truncated-пустышка)
    r5e = golden_region()
    r5e["systems"][0]["stations"][0]["commodities"][0]["buy_price"] = 0
    ok(build_chains(r5e, _cfg(n_legs=2), NOW) == [],
       "5: у якоря нет допустимой леги 1 -> []")
    # геометрический обрыв возврата (closed, якорь недостижим из финала)
    offers = build_chains(diverge_region(with_extreme=True),
                          _cfg(n_legs=3, closed=True, jump_range_ly=30.0),
                          NOW)
    ok(len(offers) == 3, "5гео: 3 цепочки closed N=3 (%d)" % len(offers))
    geo = {len(o.legs): o for o in offers if o.truncated}
    ok(len(geo) == 1 and geo[2].truncation_note == "возврат в якорь невозможен"
       and geo[2].finished_at_anchor is False,
       "5гео: A->F->Extreme (35 ly от якоря при jump 30) -> truncated "
       "'возврат в якорь невозможен' (2 леги)")
    er_geo = [o for o in offers if not o.truncated and len(o.legs) == 2]
    ok(len(er_geo) == 1 and er_geo[0].finished_at_anchor is True
       and er_geo[0].total_profit_cr == 2100,
       "5гео: A->N->A eReturn (лега 2 финишировала в якоре -> лега возврата "
       "НЕ добавлена, 2 леги, 2100 CR)")

    # eReturn: лега возврата НЕ добавляется, если торговая лега уже финишировала
    # в якоре (lega anchor->anchor недопустима), finished_at_anchor=True
    offers = build_chains(region, _cfg(n_legs=4), NOW)
    ok(len(offers) == 2, "5eReturn: golden closed N=4 -> 2 цепочки (%d)"
       % len(offers))
    er = offers[0]
    ok(len(er.legs) == 3 and er.legs[-1].system_name == "Alpha"
       and er.legs[-1].station_name == "Alpha Port"
       and er.legs[-1].symbol == "Gold" and er.legs[-1].profit_cr == 900
       and er.legs[-1].note is None and er.finished_at_anchor is True
       and er.truncated is False and er.total_profit_cr == 4200,
       "5eReturn: A->B->G->A — лега возврата НЕ добавлена (3 леги, 4200 CR, "
       "финиш в якоре)")
    ok(len(offers[1].legs) == 4 and offers[1].finished_at_anchor is True
       and offers[1].total_profit_cr == 4500,
       "5eReturn: вторая цепочка A->B->G->B + порожний возврат B->A "
       "(4 леги, 4500 CR, финиш в якоре)")

    # ================= 6) критерии cr_per_h / profit / time_budget =========
    div = diverge_region()
    jr = dict(jump_range_ly=30.0)
    ok(build_chains(div, _cfg(n_legs=2, closed=False, criterion="profit",
                              **jr), NOW)[0].total_profit_cr == 2400,
       "6: profit -> лучше A->F->B (2400 > 2100)")
    best = build_chains(div, _cfg(n_legs=2, closed=False,
                                  criterion="cr_per_h", **jr), NOW)[0]
    ok(best.total_profit_cr == 2100 and abs(best.cr_per_h - 12600.0) < 1e-6,
       "6: cr_per_h -> лучше A->N->A (12600 > ~10286 CR/ч)")
    tb12 = build_chains(div, _cfg(n_legs=2, closed=False,
                                  criterion="time_budget",
                                  time_budget_min=12.0, **jr), NOW)
    ok(len(tb12) == 1 and tb12[0].total_profit_cr == 2100,
       "6: time_budget=12 -> только быстрая цепочка (10 мин; 14 мин отсечена)")
    tb20 = build_chains(div, _cfg(n_legs=2, closed=False,
                                  criterion="time_budget",
                                  time_budget_min=20.0, **jr), NOW)
    ok(len(tb20) == 2 and tb20[0].total_profit_cr == 2400,
       "6: time_budget=20 -> обе, максимум прибыли 2400")
    # closed-дивергенция (N=3 = 2 торговые + возврат): eReturn (2 леги) +
    # порожний возврат (3 леги)
    offers = build_chains(div, _cfg(n_legs=3, closed=True, **jr), NOW)
    ok(len(offers) == 2, "6: closed N=3 diverge -> 2 цепочки (%d)"
       % len(offers))
    two = [o for o in offers if len(o.legs) == 2]
    three = [o for o in offers if len(o.legs) == 3]
    ok(len(two) == 1 and two[0].finished_at_anchor is True
       and two[0].total_profit_cr == 2100,
       "6: A->N->A eReturn (2 леги, финиш в якоре)")
    ok(len(three) == 1 and three[0].legs[-1].note == "порожний возврат"
       and three[0].total_profit_cr == 2400,
       "6: A->F->B + порожний возврат B->A (Beta нечего покупать в якоре)")

    # ================= 7) фильтры: forbidden / возраст / палы / min_profit =
    ok(build_chains(region, _cfg(n_legs=2,
                                 forbidden_symbols=frozenset({"Gold"})),
                    NOW) == [],
       "7: forbidden Gold -> лега 1 мертва -> []")
    offers = build_chains(region, _cfg(n_legs=3,
                                       forbidden_symbols=frozenset({"Silver"})),
                          NOW)
    ok(len(offers) == 1 and offers[0].truncated is True
       and len(offers[0].legs) == 1,
       "7: forbidden Silver -> обрыв после леги 1 (truncated)")
    r7 = golden_region()
    old_dd = (NOW - timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ")
    r7["systems"][1]["stations"][0]["data_date"] = old_dd
    ok(build_chains(r7, _cfg(n_legs=2, max_price_age_h=6.0), NOW) == [],
       "7: возраст пары 48 ч > 6 ч -> жёсткий фильтр -> []")
    offers = build_chains(r7, _cfg(n_legs=2, max_price_age_h=None), NOW)
    ok(len(offers) == 1 and abs(offers[0].legs[0].data_age_h - 48.0) < 1e-6
       and offers[0].legs[0].age_flag == "stale",
       "7: без жёсткого фильтра цепочка есть, флаг stale (48 ч)")
    ok(abs(offers[0].chain_age_h - 48.0) < 1e-6,
       "7: chain_age_h = худший (макс.) возраст лег")
    r7p = golden_region()
    r7p["systems"][1]["stations"][0]["landing_pads"] = \
        {"large": False, "medium": True, "small": True}
    ok(build_chains(r7p, _cfg(n_legs=2, pad_size="L"), NOW) == [],
       "7: L-корабль, у Beta pads_large=False -> Beta исключена -> []")
    r7p2 = copy.deepcopy(r7p)
    r7p2["systems"][1]["stations"][0]["landing_pads"]["large"] = True
    ok(len(build_chains(r7p2, _cfg(n_legs=2, pad_size="L"), NOW)) == 1,
       "7: pads_large=True -> цепочка есть")
    ok(len(build_chains(r7p, _cfg(n_legs=2, pad_size=None), NOW)) == 1,
       "7: pad_size=None -> палы не проверяются")
    ok(len(build_chains(golden_region(), _cfg(n_legs=2), NOW)) == 1,
       "7: landing_pads=None (данных нет) -> допуск (решение исполнителя A)")
    ok(build_chains(region, _cfg(n_legs=2, min_profit_cr=1600.0),
                    NOW) == [],
       "7: min_profit_cr=1600 > прибыли лег (1500) -> []")

    # ================= 8) пустой кэш / валидация / top_n / иммутабельность =
    ok(build_chains({}, _cfg(), NOW) == [], "8: пустой кэш -> []")
    ok(build_chains({"systems": []}, _cfg(), NOW) == [], "8: systems=[] -> []")
    ok(build_chains(region, _cfg(anchor_station_id=999), NOW) == [],
       "8: станция-якорь не найдена -> []")
    for bad in (0, 1, 11, -3):
        try:
            build_chains(region, _cfg(n_legs=bad), NOW)
            ok(False, "8: n_legs=%s -> ValueError" % bad)
        except ValueError:
            ok(True, "8: n_legs=%s -> ValueError" % bad)
    try:
        build_chains(region, _cfg(n_legs=1), NOW)  # дефолт closed=True
        ok(False, "8: closed n_legs=1 -> ValueError")
    except ValueError as exc:
        ok("минимум 2 лега: торговая + возврат" in str(exc),
           "8: closed n_legs=1 -> сообщение «для петли нужно минимум 2 лега: "
           "торговая + возврат» (%s)" % exc)
    try:
        build_chains(region, _cfg(criterion="nope"), NOW)
        ok(False, "8: criterion='nope' -> ValueError")
    except ValueError:
        ok(True, "8: criterion='nope' -> ValueError")
    for tb in (None, 0, -5.0):
        try:
            build_chains(region, _cfg(criterion="time_budget",
                                      time_budget_min=tb), NOW)
            ok(False, "8: time_budget_min=%r -> ValueError" % tb)
        except ValueError:
            ok(True, "8: time_budget_min=%r -> ValueError" % tb)
    for kw in (dict(jump_range_ly=0), dict(cargo_max_t=0), dict(top_n=0),
               dict(capital_cr=-1.0)):
        try:
            build_chains(region, _cfg(**kw), NOW)
            ok(False, "8: %s -> ValueError" % kw)
        except ValueError:
            ok(True, "8: %s -> ValueError" % kw)
    try:
        build_chains(["x"], _cfg(), NOW)
        ok(False, "8: region не-словарь -> ValueError")
    except ValueError:
        ok(True, "8: region не-словарь -> ValueError")
    ok(len(build_chains(region, _cfg(n_legs=3, closed=False, top_n=1),
                        NOW)) == 1,
       "8: top_n=1 -> одна лучшая")
    snapshot = json.dumps(region, sort_keys=True, ensure_ascii=False)
    build_chains(region, _cfg(n_legs=2), NOW)
    ok(json.dumps(region, sort_keys=True, ensure_ascii=False) == snapshot,
       "8: входной кэш не мутирован")
    ok(len(build_chains(region, _cfg(n_legs=2), None)) == 1,
       "8: now=None -> datetime.now(timezone.utc), не падает")

    # ================= 9) t_dock НА КАЖДОЙ леге + intra-арифметика ==========
    offers = build_chains(intra_region(), _cfg(n_legs=2), NOW)
    ok(len(offers) == 1, "9: intra -> 1 цепочка")
    o = offers[0]
    ok(len(o.legs) == 2 and all(l.hops == 0 and l.distance_ly is None
                                for l in o.legs),
       "9: intra-леги: hops 0, distance_ly None")
    ok(all(abs(l.time_min - 6.0) < 1e-9 for l in o.legs)
       and abs(o.total_time_min - 12.0) < 1e-9,
       "9: каждая лега 6.0 = t_intra 3 + t_dock 3; итог 12.0 "
       "(t_dock НА КАЖДОЙ леге)")
    ok(o.total_profit_cr == 3300 and abs(o.cr_per_h - 16500.0) < 1e-6
       and o.finished_at_anchor is True,
       "9: итог 3300 CR / 12.0 мин / 16500 CR/ч, финиш в якоре")
    offers = build_chains(intra_region(),
                          _cfg(n_legs=2, t_intra_min=2.0,
                               t_dock_min=1.0), NOW)
    ok(all(abs(l.time_min - 3.0) < 1e-9 for l in offers[0].legs)
       and abs(offers[0].total_time_min - 6.0) < 1e-9,
       "9: переопределение t_intra=2/t_dock=1 -> лега 3.0, итог 6.0")
    # межзвёздная лега: t_dock тоже на каждой (см. тест 1: 5.0 = 2 + 3)
    ok(all(abs(l.time_min - 5.0) < 1e-9 for l in
           build_chains(region, _cfg(n_legs=3), NOW)[0].legs),
       "9: межзвёздные леги golden (включая лега возврата): каждая 5.0 "
       "(SCO 2 + t_dock 3)")

    # ========= 10) N5: топливо лега,laden-guard, фолбэк =========
    from app.chain_engine import leg_fuel_t
    from app.jump_range import jump_range_from_fsd

    # 10a) дефолт без корабля: топливо не оценивается (честный «н/д»)
    ok(build_chains(region, _cfg(n_legs=3), NOW)[0].total_fuel_t is None,
       "10a: без ship total_fuel_t = None (не ноль)")

    # 10b) инверсия формулы: round-trip через СУЩЕСТВУЮЩУЮ дальность
    # (jump_range_from_fsd — синтетический FSD, data-файлы не нужны)
    fsd_syn = {"fuelmul": 0.02, "fuelpower": 2.0, "optmass": 100.0,
               "maxfuel": 1000.0}
    params_syn = {"fuelmul": 0.02, "fuelpower": 2.0, "optmass": 100.0}
    mass_syn = 120.0
    fuel_syn = 2.5
    r_syn = jump_range_from_fsd(fsd_syn, mass_syn, fuel_syn)
    back_syn = leg_fuel_t(r_syn, 1, mass_syn, params_syn)
    ok(back_syn is not None and abs(back_syn - fuel_syn) < 1e-9,
       "10b: инверсия формулы — round-trip range->fuel (%r != %r)"
       % (back_syn, fuel_syn))

    # 10c) multi-hop: лега из N прыжков равной длины = N * топливо прыжка
    one = leg_fuel_t(10.0, 1, mass_syn, params_syn)
    two = leg_fuel_t(20.0, 2, mass_syn, params_syn)
    ok(one is not None and two is not None
       and abs(two - 2.0 * one) < 1e-9,
       "10c: hops=2 (r=dist/2) = 2 * fuel(hops=1): %r vs %r" % (two, one))

    # 10d) граничные значения — честный None (не ноль, не исключение)
    ok(leg_fuel_t(None, 0, mass_syn, params_syn) is None,
       "10d: intra (dist=None, hops=0) -> None")
    ok(leg_fuel_t(10.0, 0, mass_syn, params_syn) is None,
       "10d: hops=0 -> None")
    ok(leg_fuel_t(0.0, 1, mass_syn, params_syn) is None
       and leg_fuel_t(-5.0, 1, mass_syn, params_syn) is None,
       "10d: dist <= 0 -> None")
    ok(leg_fuel_t(10.0, 1, 0.0, params_syn) is None
       and leg_fuel_t(10.0, 1, -3.0, params_syn) is None,
       "10d: масса <= 0 -> None")
    ok(leg_fuel_t(10.0, 1, mass_syn,
                  {"fuelmul": 0.0, "fuelpower": 2.0, "optmass": 100.0})
       is None
       and leg_fuel_t(10.0, 1, mass_syn,
                      {"fuelmul": 0.02, "fuelpower": 0.0,
                       "optmass": 100.0}) is None
       and leg_fuel_t(10.0, 1, mass_syn,
                      {"fuelmul": 0.02, "fuelpower": 2.0,
                       "optmass": 0.0}) is None,
       "10d: fuelmul/fuelpower/optmass <= 0 -> None")
    ok(leg_fuel_t(10.0, 1, mass_syn, {"fuelmul": 0.02}) is None,
       "10d: отсутствующие ключи fsd_params -> None")

    # 10e) интеграция с реальными данными корабля (Adder, data/coriolis):
    # цепочки ТЕ ЖЕ, топливо > 0, масса лега = пустая + объём
    offers_f = build_chains(region, _cfg(n_legs=3, ship="Adder",
                                         mass_empty_t=10.0), NOW)
    ok(len(offers_f) == 1, "10e: ship=Adder — цепочка та же (1)")
    o = offers_f[0]
    ok([l.profit_cr for l in o.legs] == [1500, 1800, 900],
       "10e: прибыли не изменились (топливо — метрика, не фильтр прибыли)")
    ok(all(l.fuel_t is not None and l.fuel_t > 0 for l in o.legs),
       "10e: fuel_t > 0 на всех межсистемных лега: %s"
       % [l.fuel_t for l in o.legs])
    ok(o.total_fuel_t is not None
       and abs(o.total_fuel_t - sum(l.fuel_t for l in o.legs)) < 1e-12,
       "10e: total_fuel_t = сумма fuel_t лег (%r)" % o.total_fuel_t)
    # гружёная лега (30 т) тяжелее порожнего возврата (N=2) -> топливо больше
    offers2f = build_chains(region, _cfg(n_legs=2, ship="Adder",
                                         mass_empty_t=10.0), NOW)
    o2 = offers2f[0]
    ok(o2.legs[1].volume_t == 0.0 and o2.legs[1].note == "порожний возврат",
       "10e: N=2 — порожний возврат (контекст)")
    ok(o2.legs[0].fuel_t > o2.legs[1].fuel_t > 0,
       "10e: масса лега = пустая + груз: гружёная 40 т > порожняя 10 т "
       "(%r > %r)" % (o2.legs[0].fuel_t, o2.legs[1].fuel_t))
    # меньший объём -> меньшая масса -> меньшее топливо той же леги
    offers5f = build_chains(region, _cfg(n_legs=3, ship="Adder",
                                         mass_empty_t=10.0,
                                         cargo_max_t=5.0), NOW)
    ok(offers5f and offers5f[0].legs[0].fuel_t is not None
       and o.legs[0].fuel_t > offers5f[0].legs[0].fuel_t > 0,
       "10e: объём 30 т > 5 т -> топливо леги 1 больше (%r > %r)"
       % (o.legs[0].fuel_t, offers5f[0].legs[0].fuel_t))

    # 10f) идемпотентность: повторный расчёт побитово равен
    again = build_chains(region, _cfg(n_legs=3, ship="Adder",
                                      mass_empty_t=10.0), NOW)
    ok(again == offers_f,
       "10f: повторный build_chains == первый (идемпотентность)")

    # 10g) laden-guard: гружёный лег с прыжком дальше laden-дальности
    # отсечён; лёгкий груз — достраивается. Adder (real data): пустая
    # оценка 58.8 т; здесь масса задана (10 т) — гружёная 40 т даёт
    # laden-дальность ~17.7 ly < 25 ly прыжка.
    far_region = {
        "meta": {"anchor": "Alpha", "source": "edsm"},
        "anchor": {"name": "Alpha",
                   "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                   "distance_ly": 0.0},
        "systems": [
            _sys("Alpha", 0, 0, 0, 0.0,
                 [_st("Alpha Port", 1, [_com("Gold", 100, 0)])]),
            _sys("Beta", 25, 0, 0, 25.0,
                 [_st("Beta Hub", 2, [_com("Gold", 0, 150)])]),
        ],
    }
    ok(len(build_chains(far_region,
                        _cfg(n_legs=2, jump_range_ly=30.0), NOW)) == 1,
       "10g: без корабля 25 ly достижимы (дальность 30)")
    ok(build_chains(far_region, _cfg(n_legs=2, jump_range_ly=30.0,
                                     ship="Adder",
                                     mass_empty_t=10.0), NOW) == [],
       "10g: laden-guard — гружёная лега (40 т, прыжок 25 ly > ~17.7 ly) "
       "-> цепочки нет")
    far_light = build_chains(far_region, _cfg(n_legs=2, jump_range_ly=30.0,
                                              ship="Adder",
                                              mass_empty_t=10.0,
                                              cargo_max_t=5.0), NOW)
    ok(len(far_light) == 1 and far_light[0].total_fuel_t is not None
       and far_light[0].total_fuel_t > 0,
       "10g: лёгкий груз (15 т, laden ~47 ly > 25) — цепочка есть, "
       "топливо > 0 (%r)" % (far_light[0].total_fuel_t,))

    # 10h) неизвестный корабль — честный фолбэк: топливо «н/д», цепочки
    # строятся как обычно (дальность — константа jump_range_ly)
    offers_unk = build_chains(region,
                              _cfg(n_legs=3, ship="Нет Такого Корабля"), NOW)
    ok(len(offers_unk) == 1 and offers_unk[0].total_fuel_t is None
       and all(l.fuel_t is None for l in offers_unk[0].legs),
       "10h: неизвестный ship -> fuel/total = None (фолбэк без падения)")
    ok(offers_unk[0].total_profit_cr == 4200,
       "10h: цепочки при фолбэке те же (4200 CR)")

    # 10i) intra-леги топлива не имеют даже при заданном корабле
    offers_intra = build_chains(intra_region(), _cfg(n_legs=2, ship="Adder",
                                                     mass_empty_t=10.0),
                                NOW)
    ok(len(offers_intra) == 1
       and all(l.fuel_t is None for l in offers_intra[0].legs)
       and offers_intra[0].total_fuel_t == 0.0,
       "10i: intra-леги — fuel_t None, total_fuel_t = 0 (прыжков нет)")

    print(f"OK test_chain_engine: {checks} checks")
    return 0


if __name__ == "__main__":
    sys.exit(main())