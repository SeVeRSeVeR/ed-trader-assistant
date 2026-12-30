"""Тесты контрабанды в движках (вердикт этапа 01 §1.6; FIX-3 QA-plan-02-r1).

Покрывает: app/trade_engine.py (find_interstellar_offers / find_area_offers)
и app/chain_engine.py (build_chains) — отсев запрещённых товаров СТАНЦИИ
ПРОДАЖИ при allow_prohibited=False (дефолт, выкл жёстко); «неизвестно»
(prohibited_commodities=None/нет — например EDSM-путь, fetch_region.py:541)
≠ «чисто»: пара НЕ отсеивается, а помечается (offer.contraband /
ChainLeg.contraband = 'unknown'); при allow_prohibited=True запрещённая пара
остаётся в выдаче с явной пометкой 'prohibited'.

Семантика matching — как в loops-пути (quick_check normalize /
_prohibited_set): список может содержать и символы, и имена товаров;
сравнение по symbol И имени, без учёта регистра.

Синтетический регион (как test_trade_engine_v2): якорь Alpha (0,0,0);
Beta (15,0,0). Запуск: из корня `python app/tests/test_engine_contraband.py`
или run_all.py.
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.chain_engine import ChainConfig, build_chains  # noqa: E402
from app.trade_engine import (CONTRABAND_OK, CONTRABAND_PROHIBITED,  # noqa: E402
                              CONTRABAND_UNKNOWN, TradeConfig,
                              contraband_status, find_area_offers,
                              find_interstellar_offers, _prohibited_set)

NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
FRESH = (NOW - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
FRESH_UPD = (NOW - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _com(symbol, buy, sell, supply=0, demand=0, name=None, cat="Metals"):
    # DEF-024 (контракт 04 §2, санкция п.5): тот же приём — buy-строкам
    # supply=1000 (volume не ограничен трюмом/капиталом)
    return {"symbol": symbol, "name": name or symbol, "category": cat,
            "buy_price": buy, "sell_price": sell,
            "supply": (1000 if buy > 0 and not supply else supply),
            "demand": demand}


def _st(name, sid, coms, pads=None, data_date=FRESH, upd=FRESH_UPD,
        prohibited=None):
    st = {"id": sid, "name": name, "type": "Orbis Starport",
          "landing_pads": pads, "market_update_time": upd,
          "data_date": data_date, "commodities": coms}
    if prohibited is not None:
        st["prohibited_commodities"] = prohibited
    return st


def _region(beta_prohibited="__absent__", alpha_prohibited="__absent__"):
    """Регион: Alpha (якорь, станция покупает Gold/Silver) + Beta (продаёт
    Gold/Silver). prohibited=None — ключ отсутствует ('неизвестно');
    список — явный список запрещёнок станции."""
    beta_st = _st("Beta Station 1", 11,
                  [_com("Gold", 0, 150), _com("Silver", 0, 260)])
    if beta_prohibited != "__absent__":
        beta_st["prohibited_commodities"] = beta_prohibited
    alpha_st = _st("Alpha Station 1", 1,
                   [_com("Gold", 100, 0), _com("Silver", 200, 0)])
    if alpha_prohibited != "__absent__":
        alpha_st["prohibited_commodities"] = alpha_prohibited
    return {
        "meta": {"anchor": "Alpha", "radius_ly": 40.0, "source": "edsm",
                 "generated_at": FRESH, "ttl_h": 6.0,
                 "stats": {"systems_total": 2, "systems_ok": 2,
                           "systems_empty": 0, "errors": [], "requests": 6,
                           "elapsed_s": 1.0}},
        "anchor": {"name": "Alpha", "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                   "distance_ly": 0.0},
        "systems": [
            {"name": "Alpha", "id64": None,
             "coords": {"x": 0.0, "y": 0.0, "z": 0.0}, "distance_ly": 0.0,
             "stations": [alpha_st]},
            {"name": "Beta", "id64": None,
             "coords": {"x": 15.0, "y": 0.0, "z": 0.0}, "distance_ly": 15.0,
             "stations": [beta_st]},
        ],
    }


def _cfg(**kw):
    defaults = dict(ship_name="Adder", cargo_max_t=30, pad_size="S",
                    capital_cr=10_000_000, max_price_age_h=100.0)
    defaults.update(kw)
    return TradeConfig(**defaults)


def _gold_to_beta(offers):
    return [o for o in offers if o.symbol == "Gold"
            and o.sell_system_name == "Beta"]


def main() -> int:
    checks = 0

    def ok(cond: bool, msg: str) -> None:
        nonlocal checks
        assert cond, "FAIL: %s" % msg
        checks += 1

    # ============ 0) дефолты и хелперы ============
    ok(_cfg().allow_prohibited is False,
       "TradeConfig.allow_prohibited по умолчанию ВЫКЛ (вердикт §1.6.1)")
    ok(ChainConfig(anchor_station_id=1).allow_prohibited is False,
       "ChainConfig.allow_prohibited по умолчанию ВЫКЛ")
    ok(_prohibited_set({"prohibited_commodities": ["Gold", " liquor "]})
       == {"gold", "liquor"},
       "_prohibited_set: lower/strip элементов списка")
    ok(_prohibited_set({}) is None
       and _prohibited_set({"prohibited_commodities": None}) is None
       and _prohibited_set({"prohibited_commodities": "Gold"}) is None,
       "_prohibited_set: отсутствие/None/мусор -> None ('неизвестно')")
    ok(_prohibited_set({"prohibited_commodities": []}) == frozenset(),
       "_prohibited_set: пустой список -> пустое множество ('чисто')")
    ok(contraband_status(None, "Gold", "Gold") == CONTRABAND_UNKNOWN,
       "contraband_status: None -> 'unknown' ('неизвестно' ≠ 'чисто')")
    ok(contraband_status(frozenset({"gold"}), "GOLD", "x")
       == CONTRABAND_PROHIBITED,
       "contraband_status: совпадение по symbol без учёта регистра")
    ok(contraband_status(frozenset({"liquor"}), "wine", "Liquor")
       == CONTRABAND_PROHIBITED,
       "contraband_status: совпадение по ИМЕНИ товара")
    ok(contraband_status(frozenset(), "Gold", "Gold") == CONTRABAND_OK,
       "contraband_status: пустой список -> 'ok'")

    # ============ 1) find_interstellar_offers: отсев при ВЫКЛ ============
    r = _region(beta_prohibited=["Gold"])
    offers = find_interstellar_offers(r, _cfg(), now=NOW)
    ok(not _gold_to_beta(offers),
       "выкл: Gold станции продажи с запрещёнкой ОТСЕЯН из выдачи")
    ok(any(o.symbol == "Silver" and o.sell_system_name == "Beta"
           for o in offers),
       "выкл: Silver (не в списке запрещёнок) остаётся")

    # matching по имени, когда symbol отличается
    r_name = _region(beta_prohibited=["Liquor"])
    r_name["systems"][1]["stations"][0]["commodities"].append(
        _com("wine_mat", 0, 300, name="Liquor"))
    offers = find_interstellar_offers(r_name, _cfg(), now=NOW)
    ok(not any(o.symbol == "wine_mat" for o in offers),
       "выкл: запрещёнка по ИМЕНИ ('Liquor') отсеяна, даже если symbol "
       "отличается ('wine_mat')")

    # ============ 2) 'неизвестно' — пометка, НЕ отсев ============
    r = _region()   # у станций НЕТ ключа prohibited_commodities
    offers = find_interstellar_offers(r, _cfg(), now=NOW)
    gold = _gold_to_beta(offers)
    ok(bool(gold),
       "выкл: 'неизвестно' (список станции отсутствует) — пара НЕ отсеяна")
    ok(all(o.contraband == CONTRABAND_UNKNOWN for o in gold),
       "выкл: 'неизвестно' -> явная пометка contraband='unknown'")

    # ============ 3) явный список без товара — 'ok' ============
    r = _region(beta_prohibited=["Narcotics"])
    offers = find_interstellar_offers(r, _cfg(), now=NOW)
    gold = _gold_to_beta(offers)
    ok(bool(gold) and all(o.contraband == CONTRABAND_OK for o in gold),
       "выкл: список есть, товара в нём нет -> пара 'ok' без пометок")

    # ============ 4) allow_prohibited=True — явная метка ============
    r = _region(beta_prohibited=["Gold"])
    offers = find_interstellar_offers(r, _cfg(allow_prohibited=True), now=NOW)
    gold = _gold_to_beta(offers)
    ok(bool(gold),
       "вкл: запрещённая пара НЕ отсеивается (allow_prohibited=True)")
    ok(all(o.contraband == CONTRABAND_PROHIBITED for o in gold),
       "вкл: явная метка contraband='prohibited'")

    # ============ 5) find_area_offers (area_mode='system') ============
    def _area(sell_prohibited):
        # сбыт в системном режиме — на ВТОРОЙ станции якоря (Alpha Station 2,
        # продаёт Gold); её и проверяем на запрещёнки
        r = _region()
        r["systems"][0]["stations"].append(
            _st("Alpha Station 2", 2, [_com("Gold", 0, 160)],
                prohibited=sell_prohibited))
        return r

    offers = find_area_offers(_area(["Gold"]), _cfg(), area_mode="system",
                              now=NOW)
    ok(not any(o.symbol == "Gold" for o in offers),
       "area/выкл: сбыт Gold на станции с запрещёнкой ОТСЕЯН")
    offers = find_area_offers(_area(None), _cfg(), area_mode="system",
                              now=NOW)
    ok(any(o.symbol == "Gold" and o.contraband == CONTRABAND_UNKNOWN
           for o in offers),
       "area/'неизвестно': пара с пометкой 'unknown' (отсева нет)")
    offers = find_area_offers(_area([]), _cfg(), area_mode="system", now=NOW)
    ok(any(o.symbol == "Gold" and o.contraband == CONTRABAND_OK
           for o in offers),
       "area/'чисто': пара без пометки")
    offers = find_area_offers(_area(["Gold"]), _cfg(allow_prohibited=True),
                              area_mode="system", now=NOW)
    ok(any(o.symbol == "Gold" and o.contraband == CONTRABAND_PROHIBITED
           for o in offers),
       "area/вкл: явная метка 'prohibited'")

    # ============ 6) chain_engine: лега отсеивается/помечается ============
    # Детерминированный сценарий: лега 1 якорь->Beta (покупка Gold 100 в
    # якоре, сбыт Gold 150 в Beta); лега возврата Beta->якорь (покупка
    # Silver 400 в Beta, сбыт Silver 600 в якоре — лега возврата сбытает
    # в якорь товар, КУПЛЕННЫЙ на последней станции). Иных рёбер нет:
    #   edge якорь->Beta: только Gold; edge Beta->якорь: только Silver.
    def _chain(beta_prohibited="__absent__", alpha_prohibited="__absent__",
               **cfg_kw):
        r = _region(beta_prohibited=beta_prohibited,
                    alpha_prohibited=alpha_prohibited)
        alpha_coms = {c["symbol"]: c
                      for c in r["systems"][0]["stations"][0]["commodities"]}
        alpha_coms["Silver"]["sell_price"] = 600   # сбыт легги возврата
        beta_coms = {c["symbol"]: c
                     for c in r["systems"][1]["stations"][0]["commodities"]}
        beta_coms["Silver"]["buy_price"] = 400     # покупка для легги возврата
        beta_coms["Silver"]["sell_price"] = 0      # Beta НЕ продаёт Silver —
        # иначе появилось бы второе лег-1 ребро якорь->Beta (Silver 200->260)
        # и сценарий перестал бы быть детерминированным
        return build_chains(
            r, ChainConfig(anchor_station_id=1, **cfg_kw), now=NOW)

    chains = _chain([], alpha_prohibited=[])
    ok(len(chains) == 1,
       "chain/чисто: ровно одна цепочка (рёбра детерминированы)")
    leg1, ret = chains[0].legs[0], chains[0].legs[-1]
    ok(leg1.symbol == "Gold" and leg1.system_name == "Beta"
       and leg1.contraband == CONTRABAND_OK,
       "chain/чисто: лега сбыта в Beta без пометки ('ok')")
    ok(ret.symbol == "Silver" and ret.contraband == CONTRABAND_OK,
       "chain/чисто: лега возврата (сбыт Silver в якоре) без пометки")

    chains = _chain(["Gold"])
    ok(not chains,
       "chain/выкл: сбыт Gold в Beta запрещён -> лега (и цепочка) отсеяна")

    chains = _chain(None)
    ok(bool(chains) and chains[0].legs[0].contraband == CONTRABAND_UNKNOWN,
       "chain/'неизвестно' (Beta): лега с пометкой 'unknown', не отсев")

    chains = _chain(["Gold"], allow_prohibited=True)
    ok(bool(chains)
       and chains[0].legs[0].contraband == CONTRABAND_PROHIBITED,
       "chain/вкл: лега сбыта в Beta с явной меткой 'prohibited'")

    # лега ВОЗВРАТА: сбыт в якоре — запрещёнка якоря отсеивает символ сбыта
    chains = _chain([], alpha_prohibited=["Silver"])
    ok(bool(chains),
       "chain/выкл: цепочка со сбытом Gold в Beta строится; лега возврата "
       "по Silver запрещена якорем")
    ret = chains[0].legs[-1]
    ok(ret.symbol == "",
       "chain/выкл: лега возврата НЕ сбытает запрещённый якорем товар "
       "(порожний возврат, symbol=%r)" % ret.symbol)

    chains = _chain([], alpha_prohibited=None)
    ret = chains[0].legs[-1]
    ok(ret.symbol == "Silver" and ret.contraband == CONTRABAND_UNKNOWN,
       "chain/'неизвестно' (якорь): лега возврата с пометкой 'unknown'")

    chains = _chain([], alpha_prohibited=["Silver"], allow_prohibited=True)
    ret = chains[0].legs[-1]
    ok(ret.symbol == "Silver" and ret.contraband == CONTRABAND_PROHIBITED,
       "chain/вкл: лега возврата сбытает Silver с меткой 'prohibited'")

    print("OK test_engine_contraband: %d checks" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())