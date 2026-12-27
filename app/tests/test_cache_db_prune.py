"""Юнит-тест prune mining-таблиц при записи нового охвата (F-MI-5, этап 06B).

Проверяется контракт cache_db.MINING_SCANS_KEEP_PER_ANCHOR = 3: на якорную
систему остаётся N=3 ПОСЛЕДНИХ сканов (по fetched_at), а из mining_rings
удаляются только кольца, которые покрывал вычищенный охват и не покрыт ни
одним оставшимся охватом. Кольца без покрытия сканами (прямая запись
объектов) и охваты/кольца других якорей не трогаются.

Без сети; БД — временный файл (tmp). Запуск из корня проекта:
    python app/tests/test_cache_db_prune.py
"""
from __future__ import annotations

import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    checks = 0

    def ok(cond, msg):
        nonlocal checks
        assert cond, "FAIL: %s" % msg
        checks += 1

    from app import cache_db

    def _ring(sys_name, sid, rname, x):
        return {"system_name": sys_name, "system_id64": sid,
                "planet_name": "P", "ring_name": rname, "ring_type": "Icy",
                "reserve_level": "Pristine", "x": x, "y": 0.0, "z": 0.0,
                "signals": [{"name": "Gold", "count": 1}]}

    with tempfile.TemporaryDirectory() as td:
        dbp = Path(td) / "local_cache.db"
        # 4 кольца: покрыто только СТАРЫМ охватом / текущими охватами /
        # вообще без покрытия (сирота) / другим якорем
        cache_db.upsert_mining_objects(dbp, [
            _ring("OldSys", 1, "Old Ring", 35.0),      # только охват r=40
            _ring("KeepSys", 2, "Keep Ring", 5.0),     # охваты r=10/12/14
            _ring("OrphanSys", 3, "Orphan Ring", 500.0),  # без сканов
            _ring("SysB", 4, "B Ring", 205.0),         # охват SysB r=10/12
        ], "2026-12-20T00:00:00Z")
        ok(cache_db.count_mining_rings(dbp) == 4, "исходно 4 кольца в БД")

        # 4 последовательных охвата якоря SysA (центр 0,0,0): r=40/10/12/14.
        # На 4-й записи срабатывает prune: старый охват r=40 (единственный,
        # кто покрывает Old Ring на 35 ly) вычищается; оставшиеся r<=14 его
        # уже не покрывают.
        times = ["2026-12-20T00:00:00Z", "2026-12-21T00:00:00Z",
                 "2026-12-22T00:00:00Z", "2026-12-23T00:00:00Z"]
        for i, (rad, ts) in enumerate(zip((40.0, 10.0, 12.0, 14.0), times)):
            cache_db.upsert_mining_scan(dbp, "SysA", {"x": 0, "y": 0, "z": 0},
                                        rad, False, None, None, None, ts)
            con = sqlite3.connect(str(dbp))
            try:
                n = con.execute("SELECT COUNT(*) FROM mining_area_scans "
                                "WHERE lower(anchor_name)='sysa'").fetchone()[0]
            finally:
                con.close()
            expected = min(i + 1, cache_db.MINING_SCANS_KEEP_PER_ANCHOR)
            ok(n == expected,
               "после %d-й записи охвата на якорь SysA сканов = %d (N=%d)"
               % (i + 1, expected, cache_db.MINING_SCANS_KEEP_PER_ANCHOR))

        # 2 охвата другого якоря SysB — не затрагиваются prune'ом SysA
        cache_db.upsert_mining_scan(dbp, "SysB", {"x": 200, "y": 0, "z": 0},
                                    10.0, False, None, None, None,
                                    "2026-12-24T00:00:00Z")
        cache_db.upsert_mining_scan(dbp, "SysB", {"x": 200, "y": 0, "z": 0},
                                    12.0, False, None, None, None,
                                    "2026-12-25T00:00:00Z")

        con = sqlite3.connect(str(dbp))
        try:
            scans_a = sorted(r[0] for r in con.execute(
                "SELECT radius_ly FROM mining_area_scans "
                "WHERE lower(anchor_name)='sysa'"))
            scans_b = con.execute(
                "SELECT COUNT(*) FROM mining_area_scans "
                "WHERE lower(anchor_name)='sysb'").fetchone()[0]
            rings_left = sorted(r[0] for r in con.execute(
                "SELECT ring_name FROM mining_rings"))
        finally:
            con.close()
        ok(scans_a == [10.0, 12.0, 14.0],
           "остались N=3 последних скана SysA (r=10/12/14), старый r=40 вычищен")
        ok(scans_b == 2, "сканы другого якоря SysB не тронуты (2 шт.)")
        ok(rings_left == ["B Ring", "Keep Ring", "Orphan Ring"],
           "из mining_rings удалено только кольцо, покрытое вычищенным охватом "
           "(Old Ring); сирота и кольца других охватов остались: %s" % rings_left)

        # чтение после prune работает: свежий охват находится, кольца видны
        fresh = cache_db.find_fresh_mining_scan(
            dbp, "SysA", 8.0, False, None, None, None,
            ttl_s=10 * 365 * 24 * 3600.0)
        ok(fresh is not None and fresh["radius_ly"] == 14.0,
           "find_fresh_mining_scan после prune отдаёт последний охват r=14")
        q = cache_db.query_mining_rings(dbp, "SysA", 0.0, 0.0, 0.0, 14.0)
        ok([s["ring_name"] for s in q] == ["Keep Ring"],
           "query_mining_rings после prune видит только Keep Ring в сфере r=14")

    print("OK test_cache_db_prune: %d checks" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())