"""История цен в складе рынков (фича F9, пакет 2026-12-29).

tools/sync/market_store.py: таблица price_history + append_history /
prune_history / load_history. ВСЕ записи — на ВРЕМЕННОЙ БД (tempfile):
живая knowledge/ed.db и пользовательский market_store.db НЕ трогаются,
сеть не используется.

Покрытие (план _expert_reports/feat-f9-analysis.md §7):
  1) append: дедуп одного снимка (тот же ts дважды -> 1 строка), разные
     ts -> разные строки, невалидные записи пропускаются;
  2) station_key: приоритет station.id, fallback — имя в нижнем регистре;
  3) prune: keep=K оставляет K последних снимков на ключ; отсечка по
     возрасту (max_age_days); несуществующая БД -> 0;
  4) load_history: порядок по возрастанию ts, limit = последние N,
     отсутствие БД/таблицы/битый файл -> [], поиск станции по имени;
  5) append не ломает существующий upsert_systems/load_fresh.

Запуск из корня проекта:
    python app/tests/test_price_history.py
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "sync"))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _count(db, table="price_history"):
    con = sqlite3.connect(str(db))
    try:
        return con.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
    except sqlite3.Error:
        return -1
    finally:
        con.close()


def _rec(ts, sys_name="HIP 97950", station_id=111, station_name="Test Station",
         symbol="Gold", buy=1000, sell=1200):
    station = {"name": station_name,
               "commodities": [{"symbol": symbol, "buy_price": buy,
                                "sell_price": sell, "demand": 10,
                                "supply": 5}]}
    if station_id is not None:
        station["id"] = station_id
    return {"name": sys_name, "fetched_at": ts, "stations": [station]}


def _day_ts(days_ago: int) -> str:
    dt = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_append_dedup_and_shapes():
    import market_store as mstore
    # ts фиксируются ОДИН раз: _day_ts посекунден, повторные вызовы через
    # границу секунды дали бы разные ts и ломали проверку дедупа PK
    ts1 = _day_ts(1)
    ts0 = _day_ts(0)
    with tempfile.TemporaryDirectory(prefix="ed_ph_") as td:
        db = Path(td) / "market_store.db"
        added = mstore.append_history(db, [_rec(ts1)])
        check(added == 1, "один снимок -> 1 строка: %s" % added)
        added2 = mstore.append_history(db, [_rec(ts1)])
        check(added2 == 0, "тот же ts повторно -> 0 новых (дедуп PK): %s"
              % added2)
        check(_count(db) == 1, "всего 1 строка: %d" % _count(db))
        mstore.append_history(db, [_rec(ts0)])
        check(_count(db) == 2, "новый ts -> 2 строки: %d" % _count(db))
        # невалидные записи — пропускаются, не роняют
        added3 = mstore.append_history(db, [
            {},                                        # нет name
            {"name": "X"},                             # нет fetched_at
            {"name": "X", "fetched_at": ts0, "stations": []},
            {"name": "X", "fetched_at": ts0,
             "stations": [{"commodities": [{"symbol": "G"}]}]},  # нет имени
            {"name": "X", "fetched_at": ts0,
             "stations": [{"name": "S",
                           "commodities": [{"buy_price": 5}]}]},  # нет symbol
        ])
        check(added3 == 0, "битые записи пропущены: %s" % added3)


def test_station_key_id_and_name():
    import market_store as mstore
    with tempfile.TemporaryDirectory(prefix="ed_ph_") as td:
        # ts фиксируются один раз: сравнение ниже должно видеть тот же ts
        ts2 = _day_ts(2)
        ts1 = _day_ts(1)
        db = Path(td) / "market_store.db"
        mstore.append_history(db, [_rec(ts2, station_id=777)])
        # станция БЕЗ id — ключ по имени (lower)
        mstore.append_history(db, [_rec(ts1, station_id=None,
                                        station_name="No ID Station")])
        rows_id = mstore.load_history(db, "hip 97950", "Test Station", "Gold")
        check(len(rows_id) == 1 and rows_id[0]["ts"] == ts2,
              "поиск станции с id: %s" % rows_id)
        rows_name = mstore.load_history(db, "HIP 97950", "No ID Station",
                                        "Gold")
        check(len(rows_name) == 1,
              "станция без id найдена по имени: %s" % rows_name)


def test_prune_keep_and_age():
    import market_store as mstore
    with tempfile.TemporaryDirectory(prefix="ed_ph_") as td:
        # ts каждого снимка фиксируется один раз: сравнения ниже видят те же
        # строки, что и append (повторный _day_ts через границу секунды флейкает)
        ts = {d: _day_ts(d) for d in (5, 4, 3, 2, 1, 60)}
        db = Path(td) / "market_store.db"
        for d in (5, 4, 3, 2, 1):
            mstore.append_history(db, [_rec(ts[d])])
        check(_count(db) == 5, "5 снимков накоплено")
        removed = mstore.prune_history(db, keep=2)
        check(removed == 3, "prune keep=2 удалил 3: %s" % removed)
        check(_count(db) == 2, "остались 2 последних: %d" % _count(db))
        rows = mstore.load_history(db, "HIP 97950", "Test Station", "Gold")
        check([r["ts"] for r in rows] == [ts[2], ts[1]],
              "остались СВЕЖИЕ снимки: %s" % [r["ts"] for r in rows])
        # отсечка по возрасту: старый снимок старше 30 дней
        mstore.append_history(db, [_rec(ts[60])])
        removed2 = mstore.prune_history(db, keep=14)
        check(removed2 >= 1, "prune по возрасту удалил старый: %s" % removed2)
        rows2 = mstore.load_history(db, "HIP 97950", "Test Station", "Gold")
        check(all(r["ts"] != ts[60] for r in rows2),
              "снимок старше 30 дней отсеян: %s" % [r["ts"] for r in rows2])
        # несуществующая БД — 0, без падения
        check(mstore.prune_history(Path(td) / "nope.db") == 0,
              "prune без БД -> 0")


def test_load_history_edges():
    import market_store as mstore
    with tempfile.TemporaryDirectory(prefix="ed_ph_") as td:
        db = Path(td) / "market_store.db"
        check(mstore.load_history(db, "X", "Y", "Z") == [],
              "БД нет -> []")
        # БД есть, но таблицы price_history нет
        ts = {d: _day_ts(d) for d in (4, 3, 2, 1, 0)}
        mstore.upsert_systems(db, [_rec(ts[0])])
        check(mstore.load_history(db, "HIP 97950", "Test Station",
                                  "Gold") == [],
              "таблицы нет -> [] (не исключение)")
        # битый файл -> [] (не DatabaseError наружу)
        bad = Path(td) / "bad.db"
        bad.write_bytes(b"not a sqlite file at all")
        check(mstore.load_history(bad, "X", "Y", "Z") == [],
              "битый файл -> []")
        # limit = последние N, порядок по возрастанию ts (ts — зафиксированы
        # выше один раз, сравнение с ts[1] детерминировано)
        for d in (4, 3, 2, 1):
            mstore.append_history(db, [_rec(ts[d])])
        rows = mstore.load_history(db, "HIP 97950", "Test Station", "Gold",
                                   limit=2)
        check(len(rows) == 2, "limit=2 -> 2 строки: %d" % len(rows))
        ts_list = [r["ts"] for r in rows]
        check(ts_list == sorted(ts_list), "порядок по возрастанию ts")
        check(ts_list[-1] == ts[1], "последний — самый свежий")
        # пустые аргументы — [] без запроса
        check(mstore.load_history(db, "", "Y", "Z") == [],
              "пустая система -> []")


def test_append_does_not_break_store():
    import market_store as mstore
    with tempfile.TemporaryDirectory(prefix="ed_ph_") as td:
        db = Path(td) / "market_store.db"
        rec = _rec(_day_ts(0))
        mstore.upsert_systems(db, [rec])
        mstore.append_history(db, [rec])
        mstore.prune_history(db)
        now = datetime.now(timezone.utc)
        fresh = mstore.load_fresh(db, ["HIP 97950"], now, 3600.0)
        check("hip 97950" in fresh and fresh["hip 97950"]["name"]
              == "HIP 97950",
              "upsert/load_fresh работают после append/prune: %s"
              % list(fresh))


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    test_append_dedup_and_shapes()
    test_station_key_id_and_name()
    test_prune_keep_and_age()
    test_load_history_edges()
    test_append_does_not_break_store()
    print("OK test_price_history: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())