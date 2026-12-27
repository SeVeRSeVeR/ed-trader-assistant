"""Тесты merge_region_caches в tools/knowledge/build_db.py (объединение JSON-кэшей
региона в econ_* без затирания дампов Spansh). Без сети и без реального ed.db.
Запуск: python app/tests/test_build_db_region_merge.py"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _load_build_db():
    spec = importlib.util.spec_from_file_location(
        "build_db_region_merge_test",
        ROOT / "tools" / "knowledge" / "build_db.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _base_rows():
    # кортежи строго по DDL: econ_systems 17, econ_markets 16, econ_commodities 13
    sys_row = (100, "Sol", None, None, None, None, None, None, None, None,
               None, None, None, None, "2026-12-27T00:00:00Z", "dump", "2026-12-27")
    mkt_row = (100, 10, "Galileo", "Orbis", None, None, None, None,
               1, 1, 1, None, "2026-12-27T00:00:00Z",
               "2026-12-27T00:00:00Z", "dump", "2026-12-27")
    com_row = (100, 10, "Gold", None, "Gold", "Metals", 100, 200, 0, 5,
               "2026-12-27T00:00:00Z", "dump", "2026-12-27")
    return [sys_row], [], [mkt_row], [com_row]


def _cache_sys(name, id64, stations, fetched="2026-12-27T08:00:00Z"):
    return {"name": name, "id64": id64, "coords": {"x": 1.0, "y": 2.0, "z": 3.0},
            "fetched_at": fetched, "stations": stations}


def _st(sid, name, sym="Silver", buy=10, sell=20):
    return {"id": sid, "name": name, "type": "Orbis", "source": "spansh",
            "market_update_time": "2026-12-27T08:00:00Z", "data_date": "2026-12-27",
            "landing_pads": {"large": True, "medium": False, "small": True},
            "commodities": [
                {"symbol": sym, "name": sym, "category": "Metals",
                 "buy_price": buy, "sell_price": sell, "demand": 0, "supply": 1},
                {"symbol": sym, "name": sym, "buy_price": 999},  # дубль symbol
                {"symbol": None},                                 # без symbol
            ]}


def main() -> int:
    mod = _load_build_db()
    mod.sc.log = lambda *a, **k: None  # тесты не пишут в проектный logs/sync.log
    checks = 0

    def ok(cond, msg):
        nonlocal checks
        assert cond, "FAIL: %s" % msg
        checks += 1

    base_s, _, base_m, base_c = _base_rows()
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "region_sol_30.json").write_text(json.dumps({
            "meta": {"anchor": "Sol", "radius_ly": 30},
            "systems": [
                _cache_sys("Sol", 100, [_st(10, "Galileo", buy=999),
                                        _st(11, "New Sol Port")]),
                _cache_sys("NewSys", 200, [_st(21, "Alpha Dock")]),
            ]}), encoding="utf-8")
        (d / "region_other_10.json").write_text(json.dumps({
            "meta": {"anchor": "Other", "radius_ly": 10},
            "systems": [
                _cache_sys("newsys", 0, [_st(22, "Beta Port", sym="")]),
            ]}), encoding="utf-8")
        (d / "region_broken_5.json").write_text("{broken", encoding="utf-8")

        s1, m1, c1 = mod.merge_region_caches(base_s, base_m, base_c, d)
        s2, m2, c2 = mod.merge_region_caches(base_s, base_m, base_c, d)

        ok(s1 == s2 and m1 == m2 and c1 == c2,
           "повторные вызовы детерминированы (id64, порядок, строки)")
        ok(all(len(r) == 17 for r in s1)
           and all(len(r) == 16 for r in m1)
           and all(len(r) == 13 for r in c1),
           "длины кортежей соответствуют DDL 17/16/13")

        sol_sys = next(r for r in s1 if r[1] == "Sol")
        gal = next(r for r in m1 if r[0] == sol_sys[0] and r[2] == "Galileo")
        gal_coms = [r for r in c1 if r[0] == sol_sys[0] and r[1] == 10]
        ok(gal == base_m[0] and gal_coms == base_c,
           "ADD-ONLY: базовая станция Sol (Galileo) и её цены не перезаписаны")

        names = sorted(r[1] for r in s1)
        ok(len(s1) == 2 and sum(1 for r in s1 if r[1].lower() == "newsys") == 1,
           "новая система добавлена ровно один раз (регистронезависимо): %s" % names)
        new_sys_id = next(r[0] for r in s1 if r[1].lower() == "newsys")
        ok(isinstance(new_sys_id, int), "id64 новой системы целочисленный: %s" % new_sys_id)
        new_ports = [r for r in m1 if r[2] == "Alpha Dock"]
        ok(len(new_ports) == 1 and new_ports[0][0] == new_sys_id,
           "станции системы из двух кэшей слились под одним id64")

        # система только из second кэша с id64=0 и без symbol
        (d / "region_other_10.json").write_text(json.dumps({
            "meta": {}, "systems": [_cache_sys("NoIdSys", 0, [_st(31, "NoIdPort")])]
        }), encoding="utf-8")
        s3, m3, c3 = mod.merge_region_caches(base_s, base_m, base_c, d)
        noid = next(r for r in s3 if r[1] == "NoIdSys")
        ok(isinstance(noid[0], int) and noid[0] < 0,
           "система без id64 получает стабильный отрицательный id64")

        ok(len({r[0] for r in s3}) == len(s3), "PK econ_systems уникален")
        ok(len({(r[0], r[1]) for r in m3}) == len(m3), "PK econ_markets уникален")
        ok(len({(r[0], r[1], r[2]) for r in c3}) == len(c3), "PK commodities уникален")
        mkeys = {(r[0], r[1]) for r in m3}
        ok(all((r[0], r[1]) in mkeys for r in c3),
           "FK commodities -> markets выполнен для всех добавленных строк")
        st31 = next(r for r in m3 if r[1] == 31)
        ok(st31[8] == 1 and st31[9] == 0 and st31[10] == 1,
           "landing_pads bool -> 1/0 маппятся в колонки pads_*")
        syms31 = [r[2] for r in c3 if r[1] == 31]
        ok(syms31 == ["Silver"], "дубли symbol и пустой symbol отсеяны: %s" % syms31)

    print("OK test_build_db_region_merge: %d checks" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
