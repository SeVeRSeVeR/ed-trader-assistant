"""DEF-017 (P1, волна W1-E, план D1 §2.4): fallback чтения region-кэша —
импортированный рынок виден поиску; стык с движком после W1-A (DEF-001).

Четыре утверждения (D1 §2.4, изолированный tmp-каталог, подпроцессы НЕ
запускаются — ветка cache_hit без сети):
  У1 — импорт -> region_<slug>_anchor.json создан (регресс стороны импорта
       [З], контракт market_import_anchor_key_only);
  У2 — load_region_cache_any(anchor, 10, only_anchor=False) — ДО фикса None
       («красный»); ПОСЛЕ — кэш со станцией Kamara + маркер источника
       meta["fallback_source"]="anchor_import" (единая точка чтения,
       вердикт 04 §5.6);
  У3 — fetch_region_data(anchor, 10, only_anchor=False) при наличии только
       anchor-кэша — ДО фикса уход в подпроцесс (красный через spy на
       _run_tracked); ПОСЛЕ — status=cache_hit, cache не None, detail
       упоминает импорт из игры (импорт НЕ подаётся как «синхронизация
       Spansh» — D3);
  У4 — интеграция с движком после W1-A: find_area_offers на импортированном
       кэше с home_station_id станции Kamara — buys только с Kamara (У4a —
       кэш с файла, стык DEF-001; У4b — тот же суженный результат через
       кэш-ИСТОЧНИК fallback; при anchor-only кэше межзвёздные пары не
       строятся — охват system, Ж-11).

Изоляция: ED_TRADER_USER_DATA -> временный каталог (паттерн
test_market_and_i18n.py); knowledge/ed.db не читается (синтетика).
Запуск: из корня `python app/tests/test_region_cache_import_fallback.py`
или run_all.py.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ANCHOR = "Kamara"
STATION = "Kamara Academy"     # станция, которую заполняет Market.json
HUB = "Kamara Hub"             # вторая станция (ловушка закупки + продажа)
ACADEMY_ID = 500001
HUB_ID = 500002
GOLD_ID = 128049154            # Gold — FDEV id (как test_market_and_i18n)
BENITOITE_ID = 128924329       # мёртвая позиция (Stock=0, Demand=0)


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _market():
    return {
        "timestamp": _now_iso(), "MarketID": ACADEMY_ID,
        "StationName": STATION, "StationType": "Orbis Starport",
        "StarSystem": ANCHOR,
        "Items": [
            {"id": GOLD_ID, "Name": "$gold_name;", "BuyPrice": 900,
             "SellPrice": 950, "Stock": 500, "Demand": 0},
            {"id": BENITOITE_ID, "Name": "$benitoite_name;",
             "BuyPrice": 34153, "SellPrice": 34151, "Stock": 0, "Demand": 0},
        ],
    }


def _scenario(fn):
    """Прогон fn(td, market_import, sync_service) в изолированном временном
    профиле (ED_TRADER_USER_DATA -> td; паттерн test_market_and_i18n.py)."""
    with tempfile.TemporaryDirectory(prefix="w1e_rcif_") as td:
        prev = os.environ.get("ED_TRADER_USER_DATA")
        os.environ["ED_TRADER_USER_DATA"] = td
        try:
            from app import i18n, market_import, sync_service
            i18n._CACHE = None
            return fn(Path(td), market_import, sync_service)
        finally:
            if prev is None:
                os.environ.pop("ED_TRADER_USER_DATA", None)
            else:
                os.environ["ED_TRADER_USER_DATA"] = prev


def _s1_import_creates_anchor_file(td, mi, ss):
    fails = []
    res = mi.import_into_user_cache(_market())
    f = td / "data" / "economy" / "region_kamara_anchor.json"
    if not f.is_file():
        fails.append("У1: region_kamara_anchor.json не создан импортом "
                     "(res=%s)" % res)
        return fails
    saved = json.loads(f.read_text(encoding="utf-8"))
    meta = saved.get("meta") or {}
    if not (meta.get("anchor") == ANCHOR and meta.get("only_anchor") is True):
        fails.append("У1: meta anchor-кэша неверна: %s" % meta)
    if (td / "data" / "economy" / "region_kamara_10.json").exists():
        fails.append("У1: r-ключ создан импортом — контракт "
                     "market_import_anchor_key_only нарушен")
    st = (saved.get("systems") or [{}])[0].get("stations") or []
    if not st or st[0].get("name") != STATION \
            or st[0].get("source") != "game_Market.json":
        fails.append("У1: станция %s с source=game_Market.json не записана: "
                     "%s" % (STATION, st))
    if res.get("n_commodities") != 1:
        fails.append("У1: в кэш попала не только активная позиция Gold: %s"
                     % res)
    return fails


def _s2_load_any_fallback(td, mi, ss):
    fails = []
    mi.import_into_user_cache(_market())
    cache = ss.load_region_cache_any(ANCHOR, 10, only_anchor=False)
    if cache is None:
        fails.append("У2: load_region_cache_any('Kamara', 10, "
                     "only_anchor=False) -> None — anchor-кэш невидим поиску "
                     "(красный ДО фикса)")
        return fails
    meta = cache.get("meta") or {}
    if meta.get("fallback_source") != "anchor_import":
        fails.append("У2: маркер источника meta['fallback_source'] != "
                     "'anchor_import': %r" % meta.get("fallback_source"))
    stations = [st for s in cache.get("systems") or []
                for st in s.get("stations") or []]
    if STATION not in {st.get("name") for st in stations}:
        fails.append("У2: станция %r отсутствует в кэше fallback: %s"
                     % (STATION, [st.get("name") for st in stations]))
    # кэш НЕ подаётся как радиус-кэш (разделение ключей честное: маркер +
    # radius_ly=1 импорта видны читателю)
    if meta.get("only_anchor") is not True or float(meta.get("radius_ly", -1)) != 1.0:
        fails.append("У2: meta anchor-кэша потерялась при fallback: %s" % meta)
    return fails


def _s3_fetch_region_cache_hit(td, mi, ss):
    fails = []
    mi.import_into_user_cache(_market())
    spawned = []
    orig = ss._run_tracked

    class _FakeProc:
        returncode = 1
        stdout = ""
        stderr = "fake-подпроцесс (spy)"

    def fake_run(cmd, timeout_s):
        spawned.append(list(cmd))
        return _FakeProc()

    ss._run_tracked = fake_run
    try:
        r = ss.fetch_region_data(ANCHOR, 10)
    finally:
        ss._run_tracked = orig
    detail = str(r.get("detail") or "")
    if spawned:
        fails.append("У3: fetch_region_data ушёл в подпроцесс (spy вызван: "
                     "%s) вместо cache_hit из anchor-fallback" % spawned)
    if r.get("status") != "cache_hit":
        fails.append("У3: status != 'cache_hit': %r (detail=%r)"
                     % (r.get("status"), detail))
    if r.get("cache") is None:
        fails.append("У3: cache=None при cache_hit")
    if "импорт" not in detail or "из игры" not in detail:
        fails.append("У3: detail не упоминает импорт из игры: %r" % detail)
    low = detail.lower()
    if "spansh" in low or "синхрониза" in low:
        fails.append("У3: импорт подан как синхронизация/Spansh (D3): %r"
                     % detail)
    return fails


def _two_station_anchor_doc():
    now_iso = _now_iso()
    return {
        "meta": {"anchor": ANCHOR, "radius_ly": 1, "only_anchor": True,
                 "source": "game", "ttl_h": 6.0, "generated_at": now_iso},
        "anchor": {"name": ANCHOR, "coords": None, "distance_ly": 0.0},
        "systems": [{
            "name": ANCHOR, "id64": None, "coords": None,
            "distance_ly": 0.0, "fetched_at": now_iso,
            "stations": [
                {"id": ACADEMY_ID, "name": STATION,
                 "type": "Orbis Starport", "commodities": []},
                {"id": HUB_ID, "name": HUB, "type": "Orbis Starport",
                 "data_date": now_iso, "market_update_time": now_iso,
                 "commodities": [
                     {"symbol": "Gold", "name": "Gold", "category": "Metals",
                      "buy_price": 800, "sell_price": 1500,
                      "supply": 50, "demand": 200}]},
            ]}],
    }


def _s4_engine_integration(td, mi, ss):
    fails = []
    from app.trade_engine import TradeConfig, find_area_offers
    edir = td / "data" / "economy"
    edir.mkdir(parents=True, exist_ok=True)
    anchor_file = edir / "region_kamara_anchor.json"
    anchor_file.write_text(json.dumps(_two_station_anchor_doc(),
                                      ensure_ascii=False), encoding="utf-8")
    mi.import_into_user_cache(_market())   # обновляет Academy, хранит Hub
    file_cache = json.loads(anchor_file.read_text(encoding="utf-8"))
    now_dt = datetime.now(timezone.utc)
    cfg = TradeConfig(ship_name="Hauler", cargo_max_t=10, pad_size="S",
                      capital_cr=100_000, jump_range_ly=15.0,
                      max_price_age_h=None, strict_stock=True,
                      strict_demand=False, horizon_radius_ly=50.0)

    # У4a — движок на импортированном кэше с файла (стык с W1-A/DEF-001):
    off = find_area_offers(file_cache, replace(cfg, home_station_id=ACADEMY_ID),
                           area_mode="system", now=now_dt)
    if not off:
        fails.append("У4a: find_area_offers на импортированном кэше вернул "
                     "пусто — стык с W1-A не работает")
    bad = sorted({o.buy_station_id for o in off
                  if o.buy_station_id != ACADEMY_ID})
    if bad:
        fails.append("У4a: сужение не применено: закупки с %s при "
                     "home_station_id=%d" % (bad, ACADEMY_ID))
    off_none = find_area_offers(file_cache, cfg, area_mode="system",
                                now=now_dt)
    if not any(o.buy_station_id == HUB_ID for o in off_none):
        fails.append("У4a: без сужения закупка с %s(id=%d) отсутствует — "
                     "кейс неинформативен (ловушка неактивна)"
                     % (HUB, HUB_ID))

    # У4b — интеграция через кэш-ИСТОЧНИК fallback (тот же суженный результат)
    cache = ss.load_region_cache_any(ANCHOR, 10, only_anchor=False)
    if cache is None:
        fails.append("У4b: кэша из fallback нет (load_region_cache_any -> "
                     "None) — интеграция движка с источником fallback "
                     "невозможна (зависит от У2)")
    else:
        off2 = find_area_offers(cache,
                                replace(cfg, home_station_id=ACADEMY_ID),
                                area_mode="system", now=now_dt)
        bad2 = sorted({o.buy_station_id for o in off2
                       if o.buy_station_id != ACADEMY_ID})
        if not off2 or bad2:
            fails.append("У4b: сужение на кэше-источнике fallback нарушено: "
                         "off=%d, чужие закупки=%s" % (len(off2), bad2))
    return fails


def main() -> int:
    failures: list[str] = []
    for fn in (_s1_import_creates_anchor_file, _s2_load_any_fallback,
               _s3_fetch_region_cache_hit, _s4_engine_integration):
        failures.extend(_scenario(fn))
    if failures:
        raise AssertionError("\n".join(failures))
    print("OK test_region_cache_import_fallback: У1-У4 (импорт создаёт "
          "anchor-файл; fallback load_region_cache_any с маркером; "
          "fetch_region_data=cache_hit; движок сужает buys до Kamara)")
    return 0


if __name__ == "__main__":
    sys.exit(main())