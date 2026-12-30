"""Тесты app/trade_engine.py v2 — find_interstellar_offers / rank_interstellar_offers
(постановка night-12 A3; дизайн night-11 D3/D5).

Синтетический регион: якорь Alpha (0,0,0); Beta (15,0,0) dist=15; Gamma
(30,0,0) dist=30; jump_range=15 (defaults TradeConfig). Золотая арифметика
(вручную, как в test_trade_engine.py):
  Beta:  volume 30 т (supply/demand 0 = ∞, капитал не ограничен),
         маржа 150-100=50 т/шт, profit 1500 CR; dist 15 <= sco_threshold 15 ->
         SCO-множитель 0.5: нога = 1 hop x 4 мин x 0.5 = 2; петля [15,15] = 4;
         + 3 посадки x 3 = 9 -> time 13.0 мин; CR/ч = 1500/13x60 = 6923.08;
  Gamma: маржа 300, profit 9000; dist 30 > 15 (SCO нет): нога = 2 hops x 4 = 8;
         петля 16 + 9 = 25.0 мин; CR/ч = 9000/25x60 = 21600;
  ранжир R16: Gamma (дальняя, выгодная) ВЫШЕ Beta (близкая, дешёвая) —
          v1-ранжир 'distance first' поставил бы обратный порядок.
Регресс v1: find_trades/rank_offers не тронуты (существующий test_trade_engine.py).
Запуск: из корня `python app/tests/test_trade_engine_v2.py` или run_all.py.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.trade_engine import (TradeConfig, find_interstellar_offers,  # noqa: E402
                              find_trades, is_anomalous_margin,
                              rank_interstellar_offers, rank_offers)

NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
FRESH = (NOW - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
FRESH_UPD = (NOW - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _com(symbol, buy, sell, supply=0, demand=0, name=None, cat="Metals"):
    # DEF-024 (контракт 04 §2, санкция п.2): buy-строкам фикстуры поднимаем
    # supply до 1000 — при cargo_max=30 и капитале volume не меняется,
    # golden-константы сохраняются
    return {"symbol": symbol, "name": name or symbol, "category": cat,
            "buy_price": buy, "sell_price": sell,
            "supply": (1000 if buy > 0 and not supply else supply),
            "demand": demand}


def _st(name, sid, coms, pads=None, data_date=FRESH, upd=FRESH_UPD):
    return {"id": sid, "name": name, "type": "Orbis Starport",
            "landing_pads": pads, "market_update_time": upd,
            "data_date": data_date, "commodities": coms}


def _region():
    return {
        "meta": {"anchor": "Alpha", "radius_ly": 40.0, "source": "edsm",
                 "generated_at": FRESH, "ttl_h": 6.0,
                 "stats": {"systems_total": 3, "systems_ok": 3,
                           "systems_empty": 0, "errors": [], "requests": 9,
                           "elapsed_s": 1.0}},
        "anchor": {"name": "Alpha", "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                   "distance_ly": 0.0},
        "systems": [
            {"name": "Alpha", "id64": None,
             "coords": {"x": 0.0, "y": 0.0, "z": 0.0}, "distance_ly": 0.0,
             "stations": [
                 _st("Alpha Station 1", 1, [_com("Gold", 100, 0),
                                            _com("Silver", 200, 0)]),
                 _st("Alpha Station 2", 2, [_com("Gold", 100, 0)]),
             ]},
            {"name": "Beta", "id64": None,
             "coords": {"x": 15.0, "y": 0.0, "z": 0.0}, "distance_ly": 15.0,
             "stations": [_st("Beta Station 1", 11,
                              [_com("Gold", 0, 150), _com("Silver", 0, 260)])]},
            {"name": "Gamma", "id64": None,
             "coords": {"x": 30.0, "y": 0.0, "z": 0.0}, "distance_ly": 30.0,
             "stations": [_st("Gamma Station 1", 21,
                              [_com("Gold", 0, 400), _com("Silver", 0, 0)])]},
        ],
    }


def _cfg(**kw):
    defaults = dict(ship_name="Adder", cargo_max_t=30, pad_size="S",
                    capital_cr=10_000_000, max_price_age_h=100.0)
    defaults.update(kw)
    return TradeConfig(**defaults)


def main() -> int:
    checks = 0

    def ok(cond: bool, msg: str) -> None:
        nonlocal checks
        assert cond, f"FAIL: {msg}"
        checks += 1

    region = _region()

    # ================= золотые кейсы =================
    offers = find_interstellar_offers(region, _cfg(), now=NOW)
    # на якоре Gold продают обе станции (A1 и A2) — золотые цифры берём
    # для покупки с A1 (иначе словарь перетрётся записью от A2)
    gold = {o.sell_system_name: o for o in offers
            if o.symbol == "Gold" and o.buy_station_name == "Alpha Station 1"}
    ok(set(gold) == {"Beta", "Gamma"},
       "Gold: предложения в Beta и Gamma (%s)" % sorted(gold))
    b = gold["Beta"]
    ok(b.hops == 1 and b.distance_ly == 15.0, "Beta hops=1 dist=15")
    ok(b.volume_t == 30 and b.unit_margin_cr == 50 and b.profit_cr == 1500,
       "Beta volume/margin/profit (30т, 50, 1500)")
    ok(abs(b.time_min - 13.0) < 1e-9, "Beta time 13.0 мин (SCO+петля) (%s)"
       % b.time_min)
    ok(abs(b.cr_per_h - 6923.08) < 0.01, "Beta CR/ч 6923.08 (%.2f)" % b.cr_per_h)
    ok(b.legs == 2 and b.buy_system_name == "Alpha"
       and b.buy_station_name == "Alpha Station 1",
       "Beta поля системы/станции/legs")
    ok(b.age_flag == "fresh" and abs(b.data_age_h - 1.0) < 1e-6,
       "Beta возраст 1 ч -> fresh (%s, %.2f)" % (b.age_flag, b.data_age_h))
    ok(b.source == "region:edsm", "source = region:edsm (%s)" % b.source)
    g = gold["Gamma"]
    ok(g.hops == 2 and abs(g.time_min - 25.0) < 1e-9
       and abs(g.cr_per_h - 21600.0) < 0.01,
       "Gamma hops=2, time 25.0, CR/ч 21600 (%s/%s/%s)"
       % (g.hops, g.time_min, g.cr_per_h))
    # Silver в Gamma sell=0 -> не покупается; в Beta есть
    sil = {o.sell_system_name for o in offers if o.symbol == "Silver"}
    ok(sil == {"Beta"}, "Silver sell=0 в Gamma -> только Beta (%s)" % sorted(sil))

    # ================= ранжир R16 =================
    ranked = rank_interstellar_offers([b, g])
    ok(ranked[0].sell_system_name == "Gamma",
       "ранжир CR/ч: дальняя выгодная Gamma выше близкой Beta")
    # v1-ранжир (distance first) поставил бы Beta первой — контрпроверка
    ok(sorted([b, g], key=lambda o: (o.distance_ly, -o.cr_per_h))[0]
       .sell_system_name == "Beta", "контрпроверка: distance-first — Beta выше")

    # ================= граничные случаи (D3.4) =================
    # 1) пустой радиус/пустые системы
    ok(find_interstellar_offers({"anchor": {"name": "Alpha"}, "systems": []},
                                _cfg(), now=NOW) == [], "пустые systems -> []")
    ok(find_interstellar_offers({}, _cfg(), now=NOW) == [], "пустой кэш -> []")
    # 2) система без станций/рынков — пропуск без падений
    r2 = _region()
    r2["systems"].append({"name": "Void", "id64": None,
                          "coords": {"x": 5.0, "y": 0.0, "z": 0.0},
                          "distance_ly": 5.0, "stations": []})
    warns2: list[str] = []
    offers2 = find_interstellar_offers(r2, _cfg(), now=NOW,
                                       on_warning=warns2.append)
    ok(len(offers2) == len(offers), "система без станций не даёт offers и не ломает")
    # 3) нулевой спред / buy=0 / sell=0
    r3 = _region()
    r3["systems"][1]["stations"][0]["commodities"][0]["sell_price"] = 100  # == buy
    ok(all(o.sell_system_name != "Beta" or o.symbol != "Gold"
           for o in find_interstellar_offers(r3, _cfg(), now=NOW)),
       "spread=0 -> offer нет")
    r4 = _region()
    r4["systems"][0]["stations"][0]["commodities"][0]["buy_price"] = 0
    ok(all(o.symbol != "Gold" or o.buy_station_name != "Alpha Station 1"
           for o in find_interstellar_offers(r4, _cfg(), now=NOW)),
       "buy_price=0 на станции покупки -> товар не источник")
    # 4) истёкший возраст цен (фильтр + флаг)
    r5 = _region()
    old_dd = (NOW - timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ")
    old_upd = (NOW - timedelta(hours=49)).strftime("%Y-%m-%dT%H:%M:%SZ")
    r5["systems"][2]["stations"][0]["data_date"] = old_dd
    r5["systems"][2]["stations"][0]["market_update_time"] = old_upd
    # 48 ч < 100 ч порога — offer остаётся; проверяем флаг stale
    o_g5 = [o for o in find_interstellar_offers(r5, _cfg(), now=NOW)
            if o.sell_system_name == "Gamma" and o.symbol == "Gold"
            and o.buy_station_name == "Alpha Station 1"]
    ok(len(o_g5) == 1 and o_g5[0].age_flag == "stale"
       and abs(o_g5[0].data_age_h - 48.0) < 1e-6,
       "возраст 48 ч -> stale (%s)" % (o_g5[0].age_flag if o_g5 else "нет"))
    ok(all(o.sell_system_name != "Gamma" for o in find_interstellar_offers(
           r5, _cfg(max_price_age_h=6.0), now=NOW)),
       "max_price_age_h=6 -> Gamma отфильтрована")
    # возраст пары — по САМОЙ СТАРОЙ дате (CR-7): buy 1 ч, sell 48 ч -> 48 ч
    ok(abs(o_g5[0].data_age_h - 48.0) < 1e-6, "возраст пары = min-дата (48 ч)")
    # 5) координаты нет — пропуск с warning
    r6 = _region()
    r6["systems"][1]["coords"] = None
    r6["systems"][1]["distance_ly"] = None
    warns6: list[str] = []
    offers6 = find_interstellar_offers(r6, _cfg(), now=NOW,
                                       on_warning=warns6.append)
    ok(all(o.sell_system_name != "Beta" for o in offers6)
       and any("координаты" in w for w in warns6),
       "координат нет -> пропуск + warning (%s)" % warns6)
    # 6) jump_range <= 0 -> ValueError
    for jr in (0, -5.0):
        try:
            find_interstellar_offers(region, _cfg(jump_range_ly=jr), now=NOW)
            ok(False, "jump_range=%s -> ValueError" % jr)
        except ValueError:
            ok(True, "jump_range=%s -> ValueError" % jr)
    # 7) капитал не влезает
    ok(find_interstellar_offers(region, _cfg(capital_cr=50), now=NOW) == [],
       "capital < buy_price -> пусто")
    # 8) палы: данные есть -> can_land; данных нет -> допуск + warning
    r8 = _region()
    r8["systems"][1]["stations"][0]["landing_pads"] = \
        {"large": False, "medium": True, "small": True}
    r8["systems"][2]["stations"][0]["landing_pads"] = None
    warns8: list[str] = []
    offers8 = find_interstellar_offers(r8, _cfg(pad_size="L"), now=NOW,
                                       on_warning=warns8.append)
    ok(all(o.sell_system_name != "Beta" for o in offers8),
       "L-корабль и pads_large=False -> Beta исключена")
    ok(any(o.sell_system_name == "Gamma" for o in offers8),
       "палы Gamma неизвестны (None) -> допуск")
    ok(any("нет данных о палах" in w for w in warns8),
       "палы нет -> warning (%s)" % warns8[:2])
    # 9) иммутабельность входа
    before = json.dumps(region, sort_keys=True, ensure_ascii=False)
    find_interstellar_offers(region, _cfg(), now=NOW)
    ok(json.dumps(region, sort_keys=True, ensure_ascii=False) == before,
       "входной кэш не мутирован")
    # 10) home_station_id: совпадение сужает, промах — warning + все станции
    offers_home = find_interstellar_offers(region, _cfg(home_station_id=1),
                                           now=NOW)
    ok(all(o.buy_station_name == "Alpha Station 1" for o in offers_home)
       and len(offers_home) < len(offers),
       "home_station_id=1 -> только станция 1 (%d из %d)"
       % (len(offers_home), len(offers)))
    warns10: list[str] = []
    offers_home2 = find_interstellar_offers(region, _cfg(home_station_id=999),
                                            now=NOW, on_warning=warns10.append)
    ok(len(offers_home2) == len(offers)
       and any("не найдена" in w for w in warns10),
       "home_station_id промах -> warning + все станции якоря")
    # 11) радиус-фильтр
    offers_r = find_interstellar_offers(region, _cfg(horizon_radius_ly=20.0),
                                        now=NOW)
    ok(all(o.distance_ly <= 20.0 for o in offers_r)
       and any(o.sell_system_name == "Beta" for o in offers_r)
       and not any(o.sell_system_name == "Gamma" for o in offers_r),
       "horizon_radius_ly=20 -> Gamma (30 ly) отсечена")
    # 12) max_hops
    offers_h = find_interstellar_offers(region, _cfg(max_hops=1), now=NOW)
    ok(all(o.hops <= 1 for o in offers_h)
       and any(o.sell_system_name == "Beta" for o in offers_h)
       and not any(o.sell_system_name == "Gamma" for o in offers_h),
       "max_hops=1 -> Gamma (2 hops) отсечена")
    # 13) intra-пара якоря не считается (зона v1)
    r13 = _region()
    r13["systems"][0]["stations"][1]["commodities"] = [_com("Gold", 0, 999)]
    ok(all(o.buy_system_name != "Alpha" or o.sell_system_name != "Alpha"
           for o in find_interstellar_offers(r13, _cfg(), now=NOW)),
       "intra-пара внутри якоря -> не считается v2")
    # 14) фильтры forbidden/categories/min_profit
    ok(find_interstellar_offers(region,
                                _cfg(forbidden_symbols=frozenset({"Gold"})),
                                now=NOW) and all(
       o.symbol != "Gold"
       for o in find_interstellar_offers(region,
                                         _cfg(forbidden_symbols=frozenset({"Gold"})),
                                         now=NOW)),
       "forbidden_symbols убирает Gold")
    ok(all(o.category == "Metals" for o in find_interstellar_offers(
           region, _cfg(categories=frozenset({"Metals"})), now=NOW)),
       "categories={'Metals'} — только металлы")
    ok(find_interstellar_offers(region, _cfg(min_profit_cr=100_000),
                                now=NOW) == [],
       "min_profit_cr=100k -> пусто (максимум 9000)")
    # 15) якорь отсутствует в кэше
    r15 = _region()
    r15["anchor"]["name"] = "NoSuch"
    warns15: list[str] = []
    ok(find_interstellar_offers(r15, _cfg(), now=NOW,
                                on_warning=warns15.append) == []
       and any("якоря" in w for w in warns15),
       "якорь не найден -> [] + warning")
    # 16) не-словарь -> ValueError
    try:
        find_interstellar_offers(["x"], _cfg(), now=NOW)
        ok(False, "region_cache не-словарь -> ValueError")
    except ValueError:
        ok(True, "region_cache не-словарь -> ValueError")

    # ================= include_intra: «Только система якоря» =================
    r_intra = _region()
    r_intra["systems"][0]["stations"][1]["commodities"].append(
        _com("Gold", 100, 120))
    default_off = find_interstellar_offers(r_intra, _cfg(), now=NOW)
    ok(all(o.sell_system_name != "Alpha" for o in default_off),
       "по умолчанию include_intra=False: intra-пары якоря не возвращаются")
    intra = find_interstellar_offers(r_intra, _cfg(), now=NOW,
                                     include_intra=True)
    gold_a2 = [o for o in intra if o.symbol == "Gold"
               and o.buy_station_name == "Alpha Station 1"
               and o.sell_station_name == "Alpha Station 2"]
    ok(len(gold_a2) == 1, "include_intra: пара A1 -> A2 внутри якоря найдена")
    g0 = gold_a2[0]
    ok(g0.hops == 0 and g0.distance_ly == 0.0 and abs(g0.time_min - 15.0) < 1e-9
       and g0.unit_margin_cr == 20 and g0.profit_cr == 600,
       "intra: hops=0, dist=0, time=2*t_intra+3*t_dock=15 мин, маржа/профит верные "
       "(%s, time=%.2f)" % (g0.unit_margin_cr, g0.time_min))
    ok(not any(o.buy_system_name == o.sell_system_name
               and o.buy_station_name == o.sell_station_name for o in intra),
       "intra: сделок «купил и продал на той же станции» нет")

    # ================= strict_demand + возраст по market_update_time =================
    r_sd = _region()
    # цель в Beta продаёт Silver (продаётся игроком? здесь sell_price>0 — точка
    # сбыта): задам продажу станции явный demand=0, а у третьей станции demand=None
    r_sd["systems"][1]["stations"][0]["commodities"] = [
        _com("Gold", 0, 150, demand=0),
        dict(_com("Copper", 0, 250, demand=None), symbol="Copper", name="Copper"),
    ]
    r_sd["systems"][0]["stations"][0]["commodities"].append(
        _com("Copper", 50, 0))
    r_sd["systems"][0]["stations"][1]["commodities"] = []
    non_strict = find_interstellar_offers(r_sd, _cfg(), now=NOW)
    strict = find_interstellar_offers(r_sd, _cfg(strict_demand=True), now=NOW)
    ok(any(o.symbol == "Gold" for o in non_strict),
       "strict_demand=False (контракт): demand=0 как ∞ участвует")
    ok(not any(o.symbol == "Gold" for o in strict)
       and any(o.symbol == "Copper" for o in strict),
       "strict_demand=True: явный demand=0 отсечён, None (неизвестен) допущен")

    # data_date — каноническое поле возраста CR-7 (источники кладут туда время рынка)
    r_age = _region()
    r_age["systems"][1]["stations"][0]["data_date"] = (
        NOW - timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    aged_off = find_interstellar_offers(
        r_age, _cfg(max_price_age_h=6.0), now=NOW)
    ok(not any(o.sell_system_name == "Beta" and o.symbol == "Gold" for o in aged_off),
       "фильтр возраста CR-7 по data_date: рынок 30 ч не проходит лимит 6 ч")

    ok(not is_anomalous_margin(99.9) and is_anomalous_margin(100.0),
       "порог аномальной маржи: >=100 % -> True")

    # ================= регресс v1 (минимум; полное — test_trade_engine.py) ====
    ok(callable(find_trades) and callable(rank_offers),
       "v1 find_trades/rank_offers на месте (импорты целы)")

    print(f"OK test_trade_engine_v2: {checks} checks")
    return 0


if __name__ == "__main__":
    sys.exit(main())