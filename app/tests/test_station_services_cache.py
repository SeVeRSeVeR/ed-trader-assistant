"""Тесты кэша услуг станций (W3-J3): нормализация services в
extract_stations (fetch_equipment.py), идемпотентная миграция services_json в
cache_db, сохранение/чтение услуг, ЗАЩИТА закэшированных модулей станции при
обновлении только услуг. Офлайн: временная папка БД, фикстуры, моки.
Запуск: python app/tests/test_station_services_cache.py"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "sync"))

_TMP = tempfile.TemporaryDirectory(prefix="ed_svc_cache_test_")
os.environ["ED_TRADER_USER_DATA"] = _TMP.name
os.environ["ED_JOURNAL_DIR"] = str(Path(_TMP.name) / "journal_empty")
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

from app import cache_db, material_trader as mt  # noqa: E402
import fetch_equipment as fx  # noqa: E402

FAILURES = []


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


# Колонки equip_stations БЕЗ services_json (схема до миграции W3-J3)
_OLD_SCHEMA = """CREATE TABLE equip_stations (
    market_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    system_name TEXT NOT NULL,
    system_id64 INTEGER,
    x REAL, y REAL, z REAL,
    distance_ls REAL,
    body_name TEXT,
    station_type TEXT,
    is_planetary INTEGER,
    large_pads INTEGER, medium_pads INTEGER, small_pads INTEGER,
    has_outfitting INTEGER, has_shipyard INTEGER,
    economy TEXT,
    outfitting_updated_at TEXT,
    shipyard_updated_at TEXT,
    source TEXT NOT NULL DEFAULT 'spansh',
    source_synced_at TEXT NOT NULL
)"""


def run():
    db = Path(_TMP.name) / "local_cache.db"

    # 1. extract_stations: нормализация services из фикстур Spansh
    raw_rows = [
        {"market_id": 11, "name": "Station A", "system_name": "HIP 97950",
         "has_outfitting": True, "has_shipyard": False,
         "services": ["Material Trader", "Refuel"],
         "modules": [{"ed_symbol": "Int_A", "name": "A", "class": 1, "rating": "A"}],
         "ships": []},
        {"market_id": 12, "name": "Station No Services Key", "system_name": "HIP 97950",
         "has_outfitting": True, "modules": [], "ships": []},
        {"market_id": 13, "name": "Station Dict Services", "system_name": "HIP 97950",
         "has_outfitting": True,
         "services": [{"name": "Repair"}, {"service": "Rearm"}, 42, "  ", None],
         "modules": [], "ships": []},
        {"market_id": 14, "name": "Empty Outpost", "system_name": "HIP 97950",
         "has_outfitting": False, "has_shipyard": False,
         "modules": [], "ships": [], "services": ["Refuel"]},
    ]
    ext = fx.extract_stations(raw_rows)
    by_mid = {s['market_id']: s for s in ext}
    ok(len(ext) == 3 and 14 not in by_mid,
       "фильтр пустых станций сохранён (has_outfitting/has_shipyard без списков — отброшена)")
    ok(by_mid.get(11, {}).get('services') == ['Material Trader', 'Refuel'],
       "services: список строк -> строки")
    ok(by_mid.get(12, {}).get('services') == [],
       "запись без поля services -> []")
    ok(by_mid.get(13, {}).get('services') == ['Repair', 'Rearm'],
       "services: список словарей -> ключ name/service; мусор отброшен")
    ok(by_mid.get(11, {}).get('modules') and by_mid[11]['modules'][0]['symbol'] == 'Int_A'
       and by_mid[11]['replace_modules'] is True and by_mid[11]['replace_ships'] is True
       and by_mid[11]['has_outfitting'] == 1 and by_mid[11]['has_shipyard'] == 0,
       "все прежние ключи станции (модули, replace_*, пады/флаги) сохранены")

    # 2. Миграция старой схемы: колонка появляется один раз, данные не теряются
    old_db = Path(_TMP.name) / "old_schema.db"
    con = sqlite3.connect(str(old_db))
    con.execute(_OLD_SCHEMA)
    con.execute("INSERT INTO equip_stations (market_id, name, system_name, economy, "
                "source_synced_at) VALUES (101, 'Old Station', 'Old Sys', 'Refinery', "
                "'2026-12-01T00:00:00Z')")
    con.commit()
    con.close()
    cache_db.equip_stats(old_db)   # первое открытие -> миграция
    cache_db.equip_stats(old_db)   # повторное открытие -> идемпотентно
    con = sqlite3.connect(str(old_db))
    cols = [r[1] for r in con.execute("PRAGMA table_info(equip_stations)")]
    row = con.execute("SELECT name, economy FROM equip_stations WHERE market_id=101").fetchone()
    con.close()
    ok(cols.count('services_json') == 1 and 'services_json' in cols,
       "миграция services_json идемпотентна: колонка добавлена ровно один раз")
    ok(row == ('Old Station', 'Refinery'),
       "данные станции старой схемы НЕ потеряны миграцией")
    st_list = cache_db.equip_stations_list(old_db)
    ok(len(st_list) == 1 and st_list[0]['services'] == [],
       "чтение старой станции: services=[] (NULL в БД), запись цела")

    # 3. Сохранение станции с услугами и чтение обратно
    st = [{"market_id": 201, "name": "Trader Hub", "system_name": "Sys X",
           "x": 0, "y": 0, "z": 0, "economy": "Refinery",
           "has_outfitting": 1, "has_shipyard": 1,
           "services": ["Material Trader", "Refuel"],
           "replace_modules": False, "replace_ships": False,
           "modules": [], "ships": []}]
    cache_db.upsert_equipment_stations(db, st, "2027-01-02T00:00:00Z")
    got = {s['market_id']: s for s in cache_db.equip_stations_list(db)}
    ok(got[201]['services'] == ['Material Trader', 'Refuel'],
       "сохранение/чтение: список услуг возвращается идентичным")
    # Обновление БЕЗ ключа services — старые услуги сохраняются (COALESCE)
    cache_db.upsert_equipment_stations(
        db, [{"market_id": 201, "name": "Trader Hub", "system_name": "Sys X",
              "economy": "Refinery", "replace_modules": False,
              "replace_ships": False}], "2027-01-02T01:00:00Z")
    got = {s['market_id']: s for s in cache_db.equip_stations_list(db)}
    ok(got[201]['services'] == ['Material Trader', 'Refuel'],
       "обновление без ключа services: ранее сохранённые услуги НЕ затёрты")
    # Обновление с ПУСТЫМ списком услуг — тоже не затирает (старый снимок)
    cache_db.upsert_equipment_stations(
        db, [{"market_id": 201, "name": "Trader Hub", "system_name": "Sys X",
              "economy": "Refinery", "services": [], "replace_modules": False,
              "replace_ships": False}], "2027-01-02T02:00:00Z")
    got = {s['market_id']: s for s in cache_db.equip_stations_list(db)}
    ok(got[201]['services'] == ['Material Trader', 'Refuel'],
       "обновление с пустым services: непустые услуги НЕ обнулены")

    # 4. ЗАЩИТА модулей станции при обновлении только услуг
    st2 = [{"market_id": 202, "name": "Module Hub", "system_name": "Sys Y",
            "economy": "Extraction", "has_outfitting": 1,
            "modules": [{"symbol": "Int_M1", "name": "M1", "cls": 1, "rating": "A", "price": 10},
                        {"symbol": "Int_M2", "name": "M2", "cls": 2, "rating": "B", "price": 20}],
            "ships": [{"name": "Hauler", "price": 50000}]}]
    cache_db.upsert_equipment_stations(db, st2, "2027-01-02T03:00:00Z")
    # Онлайн-синк только услуг: replace_modules=False / replace_ships=False
    cache_db.upsert_equipment_stations(
        db, [{"market_id": 202, "name": "Module Hub", "system_name": "Sys Y",
              "economy": "Extraction", "services": ["Material Trader"],
              "replace_modules": False, "replace_ships": False,
              "modules": [], "ships": []}], "2027-01-02T04:00:00Z")
    mods = [m for m in cache_db.equip_fetch_joined(db, 'module')
            if m['market_id'] == 202]
    ships = [s for s in cache_db.equip_fetch_joined(db, 'ship')
             if s['market_id'] == 202]
    ok(sorted(m['item_symbol'] for m in mods) == ['Int_M1', 'Int_M2'],
       "защита кэша: после обновления только services оба модуля станции на месте")
    ok(len(ships) == 1 and ships[0]['item_ship_name'] == 'Hauler',
       "корабли станции тоже не затёрты (replace_ships=False)")
    got = {s['market_id']: s for s in cache_db.equip_stations_list(db)}
    ok(got[202]['services'] == ['Material Trader'],
       "услуги станции 202 обновлены новым снимком")

    # 5. Офлайн-поиск Material Trader через кэш (0 сетевых вызовов)
    calls = []
    real_urlopen = urllib.request.urlopen

    def counting_urlopen(*a, **kw):
        calls.append(a)
        raise AssertionError("сеть в офлайн-проверке не нужна")

    urllib.request.urlopen = counting_urlopen
    try:
        res = mt.search_cached_material_trader_stations(db, 'Raw',
                                                        anchor_xyz=(0, 0, 0))
    finally:
        urllib.request.urlopen = real_urlopen
    names = [s['name'] for s in res['stations']]
    ok(not calls, "офлайн-поиск из кэша: 0 сетевых вызовов")
    ok('Trader Hub' in names and 'Module Hub' in names,
       "офлайн-поиск Raw: обе станции (подтверждённая + кандидат по экономике) выданы")
    conf = next(s for s in res['stations'] if s['name'] == 'Trader Hub')
    ok(conf['is_confirmed_service'] is True,
       "станция с services=['Material Trader',...] — is_confirmed_service=True")


if __name__ == "__main__":
    try:
        run()
    finally:
        _TMP.cleanup()
    print("RESULT: %s (%d проверок провалено)"
          % ("OK — все тесты зелёные" if not FAILURES else "FAIL", len(FAILURES)))
    sys.exit(1 if FAILURES else 0)