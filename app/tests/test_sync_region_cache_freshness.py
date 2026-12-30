"""DEF-025-B (волна WM2-C): приоритет более свежего игрового рынка в ЕДИНОЙ
точке чтения region-кэша — `app/sync_service.py` `load_region_cache_any`.

Контракт (`instructions/2026-12-30/reports/04-fix-consensus-addendum.md` §3,
строки 136-142): если импорт рынка из игры (`app/market_import.py`, ключ
region_<slug>_anchor.json) СВЕЖЕЕ рынка станции в r-кэше региона — расчёт
покупки идёт по свежему снимку. Сопоставление станций — строго по паре
«имя системы + имя станции»: у импортированной записи MarketID отсутствует
(`app/market_import.py:125-126` даёт id=0), по MarketID сравнивать нельзя.
Палы и identity-поля станции из r-кэша СОХРАНЯЮТСЯ — импорт рынка их не
затирает.

Кейсы:
  Т1 — игровой рынок свежее r-кэша -> данные рынка станции (commodities,
       data_date, market_update_time, source) берутся из импорта, а
       landing_pads/id/type/distance_to_arrival_ls/body_name — из r-кэша;
  Т2 — игровой рынок старее -> побеждает r-кэш (данные рынка нетронуты);
  Т3 — станция с ТЕМ ЖЕ именем в ДРУГОЙ системе не смешивается с якорной;
  Т4 — MarketID=0 у импортированной станции не ломает сопоставление (id
       станции в r-кэше сохраняется);
  Т5 — регресс: игрового импорта нет -> r-кэш возвращается без изменений
       (маркер fallback_source не появляется, состав систем и цен тот же).

Изоляция: ED_TRADER_USER_DATA/ED_JOURNAL_DIR -> временные каталоги (паттерн
test_region_cache_import_fallback.py); сеть и подпроцессы не запускаются;
knowledge/ed.db не читается (синтетика).
Запуск: из корня `python app/tests/test_sync_region_cache_freshness.py`,
`python -m pytest app/tests/test_sync_region_cache_freshness.py -q` или run_all.py.
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ANCHOR = "Kamara"
RADIUS = 10
ACADEMY = "Kamara Academy"
DEEP = "Kamara Deep"
OTHER_SYS = "Beta Hyades"
ACADEMY_ID = 500001
DEEP_ID = 500003
OTHER_ID = 600001
GOLD_ID = 128049154            # Gold — FDEV id (как в соседних тестах)
PADS = {"large": True, "medium": True, "small": True}
# игровой снимок: другие цены — по ним видно, какой источник победил
GAME_BUY, GAME_SELL = 1000, 1100
R_BUY, R_SELL = 800, 900

_NOW = datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


OLD = _iso(_NOW - timedelta(hours=24))     # рынок станции в r-кэше
FRESH = _iso(_NOW)                         # игровой рынок свежее
STALE = _iso(_NOW - timedelta(hours=48))   # игровой рынок старее


def _r_station(sid: int, name: str, system: str, ts: str) -> dict:
    return {"id": sid, "name": name, "type": "Orbis Starport",
            "landing_pads": dict(PADS), "market_update_time": ts,
            "data_date": ts, "distance_to_arrival_ls": 1234.0,
            "body_name": "%s 1" % system, "prohibited_commodities": None,
            "source": "spansh",
            "commodities": [{"symbol": "Gold", "name": "Gold",
                             "category": "Metals", "buy_price": R_BUY,
                             "sell_price": R_SELL, "supply": 50,
                             "demand": 200}]}


def _r_cache(academy_ts: str) -> dict:
    """r-кэш региона: якорная система (2 станции) + ДРУГАЯ система со
    станцией с ТЕМ ЖЕ именем, что якорная (ловушка Т3)."""
    return {
        "meta": {"anchor": ANCHOR, "radius_ly": RADIUS, "generated_at": FRESH,
                 "source": "spansh", "ttl_h": 6.0, "systems_total": 2},
        "anchor": {"name": ANCHOR,
                   "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                   "distance_ly": 0.0},
        "systems": [
            {"name": ANCHOR, "id64": None,
             "coords": {"x": 0.0, "y": 0.0, "z": 0.0}, "distance_ly": 0.0,
             "fetched_at": FRESH,
             "stations": [_r_station(ACADEMY_ID, ACADEMY, ANCHOR, academy_ts),
                          _r_station(DEEP_ID, DEEP, ANCHOR, academy_ts)]},
            {"name": OTHER_SYS, "id64": None,
             "coords": {"x": 12.0, "y": 0.0, "z": 0.0}, "distance_ly": 12.0,
             "fetched_at": FRESH,
             "stations": [_r_station(OTHER_ID, ACADEMY, OTHER_SYS,
                                     academy_ts)]},
        ],
    }


def _market(ts: str, with_market_id: bool = True) -> dict:
    """Market.json для «Рынка из игры»: станция якорной системы. Без
    MarketID (Т4) — как в реальном импорте из игры."""
    m = {"timestamp": ts, "StationName": ACADEMY,
         "StationType": "Orbis Starport", "StarSystem": ANCHOR,
         "Items": [{"id": GOLD_ID, "Name": "$gold_name;",
                    "BuyPrice": GAME_BUY, "SellPrice": GAME_SELL,
                    "Stock": 500, "Demand": 0}]}
    if with_market_id:
        m["MarketID"] = ACADEMY_ID
    return m


@contextlib.contextmanager
def _scenario():
    """Изолированный профиль: ED_TRADER_USER_DATA/ED_JOURNAL_DIR -> tmp."""
    with tempfile.TemporaryDirectory(prefix="wm2c_rcf_") as td, \
            tempfile.TemporaryDirectory(prefix="wm2c_jr_") as jdir:
        keys = ("ED_TRADER_USER_DATA", "ED_JOURNAL_DIR")
        prev = {k: os.environ.get(k) for k in keys}
        os.environ["ED_TRADER_USER_DATA"] = td
        os.environ["ED_JOURNAL_DIR"] = jdir
        try:
            from app import market_import, sync_service
            yield Path(td), market_import, sync_service
        finally:
            for k, v in prev.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def _write_r_cache(td: Path, doc: dict) -> None:
    d = td / "data" / "economy"
    d.mkdir(parents=True, exist_ok=True)
    (d / ("region_kamara_%s.json" % RADIUS)).write_text(
        json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def _station(cache: dict | None, system: str, name: str) -> dict | None:
    if not isinstance(cache, dict):
        return None
    for s in cache.get("systems") or []:
        if str(s.get("name") or "") != system:
            continue
        for st in s.get("stations") or []:
            if str(st.get("name") or "") == name:
                return st
    return None


def _prices(st: dict | None) -> tuple:
    if not st:
        return ()
    coms = st.get("commodities") or []
    return tuple(sorted((c.get("buy_price"), c.get("sell_price"))
                        for c in coms))


def _chk_game_market_fresher_wins_and_pads_preserved():
    fails = []
    with _scenario() as (td, mi, ss):
        _write_r_cache(td, _r_cache(OLD))
        mi.import_into_user_cache(_market(FRESH))
        cache = ss.load_region_cache_any(ANCHOR, RADIUS, only_anchor=False)
        if cache is None:
            return ["Т1: load_region_cache_any -> None при существующем "
                          "r-ключе и импорте рынка"]
        st = _station(cache, ANCHOR, ACADEMY)
        if st is None:
            return ["Т1: станция %r пропала из кэша" % ACADEMY]
        if _prices(st) != ((GAME_BUY, GAME_SELL),):
            fails.append("Т1: свежий игровой рынок не победил: цены %s "
                         "(ожидались %s)" % (_prices(st),
                                             ((GAME_BUY, GAME_SELL),)))
        if st.get("source") != "game_Market.json":
            fails.append("Т1: источник станции != game_Market.json: %r"
                         % st.get("source"))
        if st.get("data_date") != FRESH:
            fails.append("Т1: data_date != метке игрового рынка: %r != %r"
                         % (st.get("data_date"), FRESH))
        if st.get("landing_pads") != PADS:
            fails.append("Т1: палы r-кэша затёрты импортом: %r"
                         % st.get("landing_pads"))
        if st.get("id") != ACADEMY_ID:
            fails.append("Т1: id станции r-кэша потерян: %r" % st.get("id"))
        if st.get("type") != "Orbis Starport" \
                or st.get("distance_to_arrival_ls") != 1234.0 \
                or st.get("body_name") != "%s 1" % ANCHOR:
            fails.append("Т1: identity-поля r-кэша затёрты: %s"
                         % {k: st.get(k) for k in ("type",
                                                   "distance_to_arrival_ls",
                                                   "body_name")})
        deep = _station(cache, ANCHOR, DEEP)
        if _prices(deep) != ((R_BUY, R_SELL),) \
                or (deep or {}).get("source") != "spansh":
            fails.append("Т1: станция вне импорта тронута: %s" % deep)
        meta = cache.get("meta") or {}
        if meta.get("fallback_source") is not None:
            fails.append("Т1: r-ключ помечен как fallback_source=%r — при "
                         "существующем r-ключе источник остаётся r-кэшем"
                         % meta.get("fallback_source"))
        if len(cache.get("systems") or []) != 2:
            fails.append("Т1: состав систем изменён: %s"
                         % [s.get("name") for s in cache.get("systems") or []])
    return fails


def _chk_r_cache_fresher_wins():
    fails = []
    with _scenario() as (td, mi, ss):
        _write_r_cache(td, _r_cache(FRESH))
        mi.import_into_user_cache(_market(STALE))
        cache = ss.load_region_cache_any(ANCHOR, RADIUS, only_anchor=False)
        st = _station(cache, ANCHOR, ACADEMY)
        if cache is None or st is None:
            return ["Т2: кэш/станция отсутствует: %s" % (cache is None,)]
        if _prices(st) != ((R_BUY, R_SELL),):
            fails.append("Т2: старее r-кэша — но цены взяты из импорта: %s"
                         % _prices(st))
        if st.get("source") != "spansh" or st.get("data_date") != FRESH:
            fails.append("Т2: источник/дата r-кэша подменены: source=%r "
                         "data_date=%r" % (st.get("source"),
                                           st.get("data_date")))
    return fails


def _chk_same_name_in_other_system_not_merged():
    fails = []
    with _scenario() as (td, mi, ss):
        _write_r_cache(td, _r_cache(OLD))
        mi.import_into_user_cache(_market(FRESH))
        cache = ss.load_region_cache_any(ANCHOR, RADIUS, only_anchor=False)
        anchor_st = _station(cache, ANCHOR, ACADEMY)
        other_st = _station(cache, OTHER_SYS, ACADEMY)
        if _prices(anchor_st) != ((GAME_BUY, GAME_SELL),):
            fails.append("Т3: якорная станция не обновлена: %s"
                         % _prices(anchor_st))
        if other_st is None:
            return ["Т3: станция другой системы потеряна из кэша"]
        if _prices(other_st) != ((R_BUY, R_SELL),) \
                or other_st.get("source") != "spansh" \
                or other_st.get("id") != OTHER_ID:
            fails.append("Т3: станция с тем же именем в другой системе "
                         "смешана с якорной: %s" % other_st)
    return fails


def _chk_market_id_zero_does_not_break_matching():
    fails = []
    with _scenario() as (td, mi, ss):
        _write_r_cache(td, _r_cache(OLD))
        res = mi.import_into_user_cache(_market(FRESH, with_market_id=False))
        anchor_file = td / "data" / "economy" / "region_kamara_anchor.json"
        saved = json.loads(anchor_file.read_text(encoding="utf-8"))
        imp_st = ((saved.get("systems") or [{}])[0].get("stations") or [{}])[0]
        if imp_st.get("id") != 0:
            fails.append("Т4: кейс неинформативен — у импортированной "
                         "станции id != 0: %r" % imp_st.get("id"))
        cache = ss.load_region_cache_any(ANCHOR, RADIUS, only_anchor=False)
        st = _station(cache, ANCHOR, ACADEMY)
        if st is None:
            return ["Т4: станция пропала при MarketID=0 у импорта"]
        if _prices(st) != ((GAME_BUY, GAME_SELL),):
            fails.append("Т4: сопоставление по MarketID=0 не сработало — "
                         "цены %s (ожидались %s)"
                         % (_prices(st), ((GAME_BUY, GAME_SELL),)))
        if st.get("id") != ACADEMY_ID:
            fails.append("Т4: id станции r-кэша подменён нулём импорта: %r"
                         % st.get("id"))
        if res.get("station") != ACADEMY:
            fails.append("Т4: импорт не обновил станцию %r: %s"
                         % (ACADEMY, res))
    return fails


def _chk_no_game_import_leaves_cache_untouched():
    fails = []
    with _scenario() as (td, mi, ss):
        _write_r_cache(td, _r_cache(OLD))
        cache = ss.load_region_cache_any(ANCHOR, RADIUS, only_anchor=False)
        if cache is None:
            return ["Т5: r-кэш отвергнут при отсутствии импорта рынка"]
        meta = cache.get("meta") or {}
        if meta.get("fallback_source") is not None:
            fails.append("Т5: маркер fallback_source появился без импорта: %r"
                         % meta.get("fallback_source"))
        if len(cache.get("systems") or []) != 2:
            fails.append("Т5: состав систем изменён: %s"
                         % [s.get("name") for s in cache.get("systems") or []])
        st = _station(cache, ANCHOR, ACADEMY)
        if _prices(st) != ((R_BUY, R_SELL),) or st.get("source") != "spansh":
            fails.append("Т5: данные r-кэша изменены без импорта: %s" % st)
        if ss.load_region_cache_any(ANCHOR, RADIUS,
                                    only_anchor=True) is not None:
            fails.append("Т5: only_anchor-кэш принят без файла импорта")
    return fails


def _raise(fails):
    if fails:
        raise AssertionError(chr(10).join(fails))


def test_game_market_fresher_wins_and_pads_preserved():
    _raise(_chk_game_market_fresher_wins_and_pads_preserved())


def test_r_cache_fresher_wins():
    _raise(_chk_r_cache_fresher_wins())


def test_same_name_in_other_system_not_merged():
    _raise(_chk_same_name_in_other_system_not_merged())


def test_market_id_zero_does_not_break_matching():
    _raise(_chk_market_id_zero_does_not_break_matching())


def test_no_game_import_leaves_cache_untouched():
    _raise(_chk_no_game_import_leaves_cache_untouched())


_TESTS = (
    _chk_game_market_fresher_wins_and_pads_preserved,
    _chk_r_cache_fresher_wins,
    _chk_same_name_in_other_system_not_merged,
    _chk_market_id_zero_does_not_break_matching,
    _chk_no_game_import_leaves_cache_untouched,
)


def main() -> int:
    failures: list[str] = []
    for fn in _TESTS:
        failures.extend(fn())
    if failures:
        raise AssertionError("\n".join(failures))
    print("OK test_sync_region_cache_freshness: Т1-Т5 (свежий игровой рынок "
          "побеждает в единой точке чтения; палы r-кэша сохранены; станции "
          "разных систем не смешиваются; MarketID=0 не ломает сопоставление)")
    return 0


if __name__ == "__main__":
    sys.exit(main())