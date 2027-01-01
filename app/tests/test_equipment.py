"""Тесты наличия кораблей/модулей и фитов: sync-скрипт (с моком сети), SQLite-БД,
движок фильтров/прыжков, пресеты/слоты, мультимножество Loadout и план закупки.
Запуск: python app/tests/test_equipment.py (сеть и реальные данные пользователя не используются)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "sync"))

_TMP = tempfile.TemporaryDirectory(prefix="ed_equip_test_")
os.environ["ED_TRADER_USER_DATA"] = _TMP.name
os.environ["ED_JOURNAL_DIR"] = str(Path(_TMP.name) / "journal_empty")
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

from app import cache_db, equipment_engine as ee, fit_engine as fe, sync_service  # noqa: E402
from app.data_layer import DataLayer  # noqa: E402
import fetch_equipment as fx  # noqa: E402

FAILURES = []


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def run():
    now_dt = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)

    # 1. Payload и нормализация fetch_equipment
    coords = {"name": "HIP 97950", "x": -91.3, "y": -32.6, "z": 99.8}
    p_sphere = fx.build_search_payload(coords, 25.0, size=500, page=0)
    ok(p_sphere["size"] == 200 and p_sphere["page"] == 0
       and p_sphere["filters"]["distance"]["max"] == 25.0
       and p_sphere["reference_coords"]["x"] == coords["x"],
       "сферный payload: size ограничен 200, page=0, distance.max=радиус")
    p_sys = fx.build_search_payload(coords, 25.0, page=0, only_system=True, anchor_name="HIP 97950")
    ok(p_sys["filters"].get("system_name") == {"value": "HIP 97950"}
       and "distance" not in p_sys["filters"],
       "only-system payload: серверный system_name {'value':...} без distance")
    raw_rows = [
        {"market_id": 11, "name": "Station A", "system_name": "HIP 97950",
         "has_outfitting": True, "has_shipyard": True, "large_pads": 2, "medium_pads": 3, "small_pads": 4,
         "outfitting_updated_at": "2026-12-27T10:00:00Z", "system_x": 0, "system_y": 0, "system_z": 0,
         "modules": [{"ed_symbol": "Hpt_MiningLaser_Fixed_Small", "name": "Mining Laser", "class": 1,
                      "rating": "D", "price": 6800},
                     {"ed_symbol": "BelugaLiner_Armour_Grade1", "name": "Lightweight Alloy", "class": 1,
                      "rating": "I", "ship": "Beluga Liner"}],
         "ships": [{"name": "Python MkII", "symbol": "PythonMkII", "price": 50000000}]},
        {"market_id": 12, "name": "Outpost No Services", "system_name": "HIP 97950",
         "has_outfitting": False, "has_shipyard": False, "modules": [], "ships": []},
        {"market_id": 13, "name": "Other System Stat", "system_name": "HIP 97951",
         "has_outfitting": True, "has_shipyard": False,
         "modules": [{"ed_symbol": "X", "name": "X", "class": 1, "rating": "A"}], "ships": []},
    ]
    ext = fx.extract_stations(raw_rows, only_system_name="HIP 97950")
    ok(len(ext) == 1 and ext[0]["market_id"] == 11
       and ext[0]["modules"][1]["ship_restriction"] == "Beluga Liner",
       "extract_stations: строго по системе, пустые станции отброшены, броня помечена ship_restriction")
    ok(ext[0]["replace_modules"] is True and ext[0]["replace_ships"] is True,
       "станция Spansh помечена как полный снимок replace_modules/replace_ships=True")

    # Мок пагинации и кэша скрипта (без сети и без sleep)
    calls = []
    phase2_calls = []
    def fake_http(url, payload=None):
        if "search/systems" in url:
            return {"results": [{"name": "Test Sys", "x": 1.0, "y": 2.0, "z": 3.0, "id64": 77}]}
        if (payload.get("filters") or {}).get("has_shipyard") is not None:
            phase2_calls.append(payload["page"])
            return {"count": 0, "results": []}
        calls.append(payload["page"])
        p = payload["page"]
        rows = []
        if p == 0:
            rows = [{"market_id": i, "name": "S%d" % i, "system_name": "Test Sys",
                     "has_outfitting": True, "modules": [], "ships": []} for i in (1, 2)]
        elif p == 1:
            rows = [{"market_id": 3, "name": "S3", "system_name": "Test Sys",
                     "has_outfitting": True, "modules": [], "ships": []}]
        return {"count": 3, "results": rows}

    marks = []
    cdir = Path(_TMP.name) / "script_cache"
    r1 = fx.fetch_equipment("Test Sys", radius_ly=30, size=2, max_pages=10, cache_dir=cdir,
                            http=fake_http, sleep=lambda s: None, log=lambda *a, **k: None,
                            mark=lambda *a, **k: marks.append((a, k)), now=now_dt)
    ok(calls == [0, 1] and phase2_calls == [0]
       and r1["data"]["meta"]["pages_fetched"] == 3 and len(r1["data"]["stations"]) == 3,
       "пагинация фазы 1 0-индексная [0,1] с остановкой по короткой странице; фаза 2 (shipyard без outfitting) отработала 1 пустой запрос")
    r2 = fx.fetch_equipment("Test Sys", radius_ly=30, size=2, max_pages=10, cache_dir=cdir,
                            http=fake_http, sleep=lambda s: None, log=lambda *a, **k: None,
                            mark=lambda *a, **k: None, now=now_dt)
    ok(r2["status"] == "cache_hit" and calls == [0, 1] and marks and marks[0][0][0] == "ok",
       "повторный запуск скрипта читает свежий файловый кэш без сети; sc.mark получает status='ok' (ключ equipment_spansh ставит обёртка)")

    # 2. SQLite upsert / COALESCE / replace / охваты TTL
    db = Path(_TMP.name) / "local_cache.db"
    st_full = [{"market_id": 1, "name": "Hub", "system_name": "Alpha", "x": 0, "y": 0, "z": 0,
                "distance_ls": 400, "large_pads": 2, "medium_pads": 2, "small_pads": 1,
                "has_outfitting": 1, "has_shipyard": 1, "outfitting_updated_at": "2026-12-20T00:00:00Z",
                "modules": [{"symbol": "Int_A", "name": "A", "cls": 1, "rating": "A", "price": 100}],
                "ships": [{"name": "Hauler", "price": 50000}]}]
    cache_db.upsert_equipment_stations(db, st_full, "2026-12-27T12:00:00Z", source="spansh")
    st_partial = [{"market_id": 1, "name": "Hub", "system_name": "Alpha", "x": None, "y": None, "z": None,
                   "distance_ls": None, "large_pads": None,
                   "outfitting_updated_at": "2026-12-27T12:05:00Z", "source": "game_files",
                   "replace_modules": True, "replace_ships": False,
                   "modules": [{"symbol": "Int_B", "name": "B", "cls": 1, "rating": "B", "price": 200}],
                   "ships": []}]
    cache_db.upsert_equipment_stations(db, st_partial, "2026-12-27T12:06:00Z")
    jrows = cache_db.equip_fetch_joined(db, "module")
    srows = cache_db.equip_fetch_joined(db, "ship")
    ok(len(jrows) == 1 and jrows[0]["item_symbol"] == "Int_B"
       and jrows[0]["distance_ls"] == 400 and jrows[0]["large_pads"] == 2
       and jrows[0]["outfitting_updated_at"] == "2026-12-27T12:05:00Z"
       and len(srows) == 1 and srows[0]["item_price"] == 50000,
       "upsert: модульный снимок заменён, корабли/пады/LS не затёрты, дата outfitting обновлена")
    stats_db = cache_db.equip_stats(db)
    ok(stats_db["stations"] == 1 and stats_db["module_rows"] == 1 and stats_db["ship_rows"] == 1,
       "equip_stats возвращает точные счётчики БД")

    # Относительные метки (инцидент 28.12.2026): жёстко зашитые даты устаревали
    # через ttl_s — проверка падала «по часам», а не по логике радиуса/TTL.
    # Сферный скан — свежий (30 мин); only_system-скан — старше малого TTL
    # (2 ч > 1 ч) но младше большого (2 ч < 24 ч): обе ветки TTL проверяются.
    _t_scan1 = (datetime.now(timezone.utc) - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    _t_scan2 = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cache_db.upsert_equipment_scan(db, "Alpha", {"x": 0, "y": 0, "z": 0}, 30.0, False, _t_scan1)
    cache_db.upsert_equipment_scan(db, "Alpha", {"x": 0, "y": 0, "z": 0}, 0.0, True, _t_scan2)
    ok(cache_db.find_fresh_equipment_scan(db, "alpha", 20.0, False, ttl_s=86400) is not None
       and cache_db.find_fresh_equipment_scan(db, "alpha", 40.0, False, ttl_s=86400) is None
       and cache_db.find_fresh_equipment_scan(db, "alpha", 20.0, True, ttl_s=86400) is not None
       and cache_db.find_fresh_equipment_scan(db, "Other", 20.0, True, ttl_s=86400) is None
       and cache_db.find_fresh_equipment_scan(db, "alpha", 20.0, True, ttl_s=3600) is None,
       "find_fresh_equipment_scan: учёт радиуса, флага only_system, имени якоря и TTL")

    # 3. Каталог DataLayer и пресеты фитов
    dl = DataLayer()
    cat = dl.get_equipment_catalog()
    ok(len(cat["ships"]) == 49 and len(cat["modules"]) > 400
       and all(m["cost"] > 0 for m in cat["modules"])
       and len({m["symbol"].lower() for m in cat["modules"]}) == len(cat["modules"]),
       "каталог: 49 кораблей, только платные покупные модули без дублей symbol")
    cr1 = [m for m in cat["modules"] if m["grp"] == "cr" and m["cls"] == 1][0]
    ok(cr1["cargo_t"] == 2, "Cargo Rack класса 1 несёт cargo_t=2 из extra_json")
    ships = {s["id"]: s for s in cat["ships"]}
    fit_hauler = fe.build_fit("laser_mining", ships["hauler"], cat["modules"])
    ml2 = next(p for p in fit_hauler["positions"] if p["key"] == "ml2")
    pc1 = next(p for p in fit_hauler["positions"] if p["key"] == "pc1")
    ok(not ml2["fitted"] and pc1["fitted"] and pc1["rating"] == "A" and pc1["cls"] == 1,
       "Hauler лазерный фит: 1A Prospector в маленьком слоте, 2-й лазер честно не влезает в единственный HP")
    fit_core_hauler = fe.build_fit("core_mining", ships["hauler"], cat["modules"])
    scl_h = next(p for p in fit_core_hauler["positions"] if p["key"] == "scl1")
    ok(not scl_h["fitted"] and "размера" in scl_h["reason"],
       "Hauler ядерный фит: Seismic Charge Launcher не влезает без слота >=2 с понятной причиной")

    for pk in fe.PRESETS:
        f = fe.build_fit(pk, ships["python"], cat["modules"])
        labels_used = [p["slot_label"] for p in f["positions"] if p["fitted"]]
        slot_ok = all(p["slot_size"] is not None and int(p["module"]["cls"]) <= p["slot_size"]
                      for p in f["positions"] if p["fitted"])
        ok(len(labels_used) == len(set(labels_used)) and slot_ok and f["unplaced_count"] == 0,
           "Python пресет %s: каждый слот занят максимум 1 раз и cls модуля <= размера слота" % pk)

    # Мультимножество уже стоящих трюмов (Counter, а не set)
    f_trade = fe.build_fit("trade", ships["python"], cat["modules"])
    cr_syms = Counter_like = {}
    for p in f_trade["positions"]:
        if p["fitted"] and p["grp"] == "cr":
            Counter_like[p["symbol"].lower()] = Counter_like.get(p["symbol"].lower(), 0) + 1
    dup_sym, dup_n = max(Counter_like.items(), key=lambda kv: kv[1])
    self_installed = [dup_sym, dup_sym]
    f_inst = fe.build_fit("trade", ships["python"], cat["modules"], installed_items=self_installed,
                          player_ship_id="python")
    with_sym = [p for p in f_inst["positions"] if (p["symbol"] or "").lower() == dup_sym and p["fitted"]]
    n_marked = sum(1 for p in with_sym if p["installed"] is True)
    f_wrong = fe.build_fit("trade", ships["hauler"], cat["modules"], installed_items=self_installed,
                           player_ship_id="python")
    ok(dup_n >= 2 and n_marked == 2 and f_inst["comparison_active"]
       and all(p["installed"] is None for p in f_wrong["positions"]) and not f_wrong["comparison_active"],
       "мультимножество Loadout: 2 физических модуля засчитаны за 2 позиции (не за все); чужой корабль не сверяется")

    # 3b. Энергоблок, мощность, масса и распределитель — факты из каталога modules
    pp2a = [m for m in cat["core_modules"] if m["grp"] == "pp" and m["cls"] == 2 and m["rating"] == "A"]
    ok(len(pp2a) == 1 and pp2a[0]["extra"]["pgen"] == 9.6 and "Guardian" not in pp2a[0]["name"],
       "стандартный PP 2A в каталоге ядра один и pgen=9.6 MW (Guardian Hybrid 12.7 отсечён)")
    f_py_pw = fe.build_fit("laser_mining", ships["python"], cat["modules"], pp_rating="A",
                           core_modules=cat["core_modules"], core_by_symbol=cat["core_by_symbol"])
    ps = f_py_pw["power_stats"]
    ok(ps is not None and ps["pp_gen_mw"] == 30.0 and ps["fit_draw_mw"] > 0 and ps["base_draw_mw"] > 0
       and ps["power_ok"] is True and ps["mass_total_t"] > ships["python"]["hull_mass_t"]
       and ps["pd_info"] and ps["pd_info"]["weprate"] is not None,
       "Python лазерный фит с PP 7A: выработка 30 MW, потребление фита/базы и масса посчитаны, распределитель SYS/WEP есть")

    # Синтетическая точная сходимость арифметики и выбор из Loadout базовых систем
    synth_core = []
    for r, pgen in (("E", 5.0), ("D", 6.5), ("C", 8.0), ("B", 9.0), ("A", 12.5)):
        synth_core.append({"grp": "pp", "name": "Power Plant", "symbol": "PP2" + r, "cls": 2, "rating": r,
                           "cost": 1000, "mass": 2.0, "power": 0.0, "extra": {"pgen": pgen}})
    for grp, nm, pw in (("t", "Thrusters", 2.0), ("fsd", "Frame Shift Drive", 0.5), ("ls", "Life Support", 0.2),
                        ("pd", "Power Distributor", 0.2), ("s", "Sensors", 0.1)):
        synth_core.append({"grp": grp, "name": nm, "symbol": "C" + grp, "cls": 2, "rating": "E",
                           "cost": 100, "mass": 3.0, "power": pw,
                           "extra": {"optmass": 100.0, "weprate": 3.0, "wepcap": 30.0}})
    exact_thr = {"grp": "t", "name": "Thrusters", "symbol": "int_engine_size2_class3", "cls": 2, "rating": "C",
                 "cost": 500, "mass": 3.0, "power": 4.0, "extra": {"optmass": 90.0}}
    synth_core.append(exact_thr)
    synth_map = {m["symbol"].lower(): m for m in synth_core}
    synth_ship = {"id": "testship", "name": "Test", "hull_mass_t": 50.0, "core_slots": [2, 2, 2, 2, 2, 2, 2]}
    synth_pos = [
        {"fitted": True, "label": "L1", "symbol": "M1", "cls": 1, "rating": "D", "mass": 1.0, "cost": 10,
         "module": {"name": "L1", "power": 4.0, "mass": 1.0}},
        {"fitted": True, "label": "L2", "symbol": "M2", "cls": 1, "rating": "D", "mass": 1.0, "cost": 10,
         "module": {"name": "L2", "power": 3.0, "mass": 1.0}},
    ]
    st_a = fe.compute_power_stats(synth_ship, synth_pos, synth_core, synth_map, pp_rating="A",
                                  installed_items=["int_engine_size2_class3"], comparison_active=True)
    # base draw exact = thr 4.0 + fsd .5 + ls .2 + pd .2 + s .1 = 5.0; fit draw = 7.0 -> total 12.0
    st_c = fe.compute_power_stats(synth_ship, synth_pos, synth_core, synth_map, pp_rating="C",
                                  installed_items=["int_engine_size2_class3"], comparison_active=True)
    st_fact = fe.compute_power_stats(synth_ship, synth_pos, synth_core, synth_map, pp_rating="A",
                                     comparison_active=False)
    ok(abs(st_a["base_draw_mw"] - 5.0) < 1e-6 and st_a["total_draw_mw"] == 12.0
       and st_a["power_ok"] is True and abs(st_a["balance_mw"] - 0.5) < 1e-6,
       "энергобаланс с точным Loadout: база 5.0 MW (твой двигатель 4 MW вместо стокового 2), фит 7 MW, итог 12 MW, PP A=12.5 даёт запас +0.5")
    ok(st_c["power_ok"] is False and st_c["balance_mw"] == -4.0 and st_c["recommended_pp_rating"] == "A"
       and abs(st_fact["base_draw_mw"] - 3.0) < 1e-6,
       "при рейтинге PP C дефицит -4 MW и программа советует рейтинг A; без Loadout берётся база по заводскому E (3.0 MW)")

    # 4. Фильтры доступности: exact ship, only_system, LS, пады, BFS-прыжки через промежуточную систему
    rows = [
        {"market_id": 1, "name": "Near L", "system_name": "Anchor", "x": 0, "y": 0, "z": 0, "distance_ls": 200,
         "large_pads": 1, "medium_pads": 1, "small_pads": 1, "outfitting_updated_at": "2026-12-27T11:00:00Z",
         "item_symbol": "Int_X_A", "item_name": "Widget", "item_cls": 1, "item_rating": "A", "item_price": 500},
        {"market_id": 1, "name": "Near L", "system_name": "Anchor", "x": 0, "y": 0, "z": 0, "distance_ls": 200,
         "large_pads": 1, "medium_pads": 1, "small_pads": 1, "outfitting_updated_at": "2026-12-27T11:00:00Z",
         "item_symbol": "Int_X_E", "item_name": "Widget", "item_cls": 1, "item_rating": "E", "item_price": 100},
        {"market_id": 2, "name": "Mid M", "system_name": "HopSys", "x": 12, "y": 0, "z": 0, "distance_ls": None,
         "large_pads": 0, "medium_pads": 1, "small_pads": 1, "outfitting_updated_at": "2026-12-20T11:00:00Z",
         "item_symbol": "Int_Other", "item_name": "Other", "item_cls": 1, "item_rating": "A", "item_price": 10},
        {"market_id": 3, "name": "Target L", "system_name": "TargetSys", "x": 25, "y": 0, "z": 0, "distance_ls": 900,
         "large_pads": 1, "medium_pads": 0, "small_pads": 0, "outfitting_updated_at": "2026-12-25T11:00:00Z",
         "item_symbol": "Int_X_A", "item_name": "Widget", "item_cls": 1, "item_rating": "A", "item_price": None,
         "ship_restriction": None},
        {"market_id": 4, "name": "Bulk Stat", "system_name": "Anchor", "x": 0, "y": 0, "z": 0, "distance_ls": 50,
         "large_pads": 1, "medium_pads": 1, "small_pads": 1,
         "item_symbol": "Int_X_A", "item_name": "Widget", "item_cls": 1, "item_rating": "A",
         "ship_restriction": "Some Ship"},
    ]
    r_exact, _ = ee.filter_availability_rows(rows, kind="module", symbol="int_x_a",
                                             anchor_name="Anchor", radius_ly=50, jump_range_ly=14)
    ok([r["station_name"] for r in r_exact] == ["Near L", "Target L"],
       "точный symbol (регистронезависимо) и пропуск ship_restriction брони; сортировка по дистанции")
    r_var, _ = ee.filter_availability_rows(rows, kind="module", name="Widget", any_variant=True,
                                           anchor_name="Anchor", only_system=True)
    ok({r["symbol"] for r in r_var} == {"Int_X_A", "Int_X_E"} and all(r["system_name"] == "Anchor" for r in r_var),
       "режим «любой класс/рейтинг» + only_system строго в системе якоря")
    r_j2, _ = ee.filter_availability_rows(rows, kind="module", symbol="int_x_a",
                                          anchor_name="Anchor", radius_ly=50, jump_range_ly=14, max_jumps=2)
    r_j1, m_j1 = ee.filter_availability_rows(rows, kind="module", symbol="int_x_a",
                                             anchor_name="Anchor", radius_ly=50, jump_range_ly=14, max_jumps=1)
    tgt_j2 = [r for r in r_j2 if r["station_name"] == "Target L"]
    ok(len(tgt_j2) == 1 and tgt_j2[0]["jumps"] == 2
       and all(r["station_name"] != "Target L" for r in r_j1),
       "[ОЦЕНКА] прыжки BFS через промежуточную систему (0->12->25 = 2 прыжка при дальности 14 ly) и фильтр max_jumps")
    ok(tgt_j2[0]["price"] == None or tgt_j2[0]["price_kind"] in ("catalog", "unknown"),
       "при отсутствии цены станции цена не выдумывается (price_kind не station)")
    r_ls, m_ls = ee.filter_availability_rows(rows, kind="module", symbol="int_x_a",
                                             anchor_name="Anchor", radius_ly=50, max_ls=500)
    ok(all(r["station_name"] == "Near L" for r in r_ls) and m_ls["ls_excluded"] == 1,
       "фильтр LS отсекает станцию на 900 LS (Mid M без товара тоже отфильтрован до цели)")
    r_pad, _ = ee.filter_availability_rows(rows, kind="module", symbol="int_x_a",
                                           anchor_name="Anchor", radius_ly=50, ship_pad="L")
    # Pad filter проверяем на наборе, где Near L имеет large_pads=1, а Target L тоже L — сделаем у Near L только M через копию
    rows_m = [dict(r, large_pads=0, medium_pads=1) if r["market_id"] == 1 else r for r in rows]
    r_pad_l, m_pad = ee.filter_availability_rows(rows_m, kind="module", symbol="int_x_a",
                                                anchor_name="Anchor", radius_ly=50, ship_pad="L")
    ok(all(r["station_name"] != "Near L" for r in r_pad_l) and m_pad["pad_excluded"] == 1,
       "фильтр пада L отсекает станцию только с падами M")

    ship_rows = [
        {"market_id": 10, "name": "S1", "system_name": "Anchor", "x": 0, "y": 0, "z": 0,
         "item_ship_name": "Python", "item_price": 1},
        {"market_id": 10, "name": "S1", "system_name": "Anchor", "x": 0, "y": 0, "z": 0,
         "item_ship_name": "Python MkII", "item_price": 2},
        {"market_id": 11, "name": "S2", "system_name": "Anchor", "x": 0, "y": 0, "z": 0,
         "item_ship_name": "Cobra MkV", "item_price": 3},
    ]
    rs, _ = ee.filter_availability_rows(ship_rows, kind="ship", name="Python", anchor_name="Anchor", radius_ly=10)
    rc, _ = ee.filter_availability_rows(ship_rows, kind="ship", name="Cobra Mk V", anchor_name="Anchor", radius_ly=10)
    ok(len(rs) == 1 and rs[0]["name"] == "Python" and len(rc) == 1 and rc[0]["name"] == "Cobra MkV",
       "поиск корабля строгий: Python != Python MkII, Cobra Mk V == Cobra MkV")

    # 5. Жадный план закупки: qty x2, set-cover, uncovered, max_jumps
    pdb = Path(_TMP.name) / "plan_db.db"
    cache_db.upsert_equipment_stations(pdb, [
        {"market_id": 1, "name": "OnlyML", "system_name": "P", "x": 0, "y": 0, "z": 0, "distance_ls": 100,
         "large_pads": 2, "outfitting_updated_at": "2026-12-27T10:00:00Z",
         "modules": [{"symbol": "ML", "name": "ML", "cls": 1, "rating": "D", "price": 6000}], "ships": []},
        {"market_id": 2, "name": "BundleHub", "system_name": "P", "x": 0, "y": 0, "z": 0, "distance_ls": 200,
         "large_pads": 2, "outfitting_updated_at": "2026-12-27T10:00:00Z",
         "modules": [{"symbol": "ML", "name": "ML", "cls": 1, "rating": "D", "price": 6800},
                     {"symbol": "RF", "name": "RF", "cls": 2, "rating": "C", "price": 113400}], "ships": []},
        {"market_id": 3, "name": "DeepSysStat", "system_name": "DeepSys", "x": 28, "y": 0, "z": 0, "distance_ls": 100,
         "large_pads": 2, "outfitting_updated_at": "2026-12-27T10:00:00Z",
         "modules": [{"symbol": "FARMOD", "name": "FarMod", "cls": 1, "rating": "A", "price": 500}], "ships": []},
        {"market_id": 4, "name": "Hop1Stat", "system_name": "Hop1", "x": 14, "y": 0, "z": 0, "distance_ls": 100,
         "large_pads": 2, "outfitting_updated_at": "2026-12-27T10:00:00Z",
         "modules": [{"symbol": "OTHER", "name": "Other", "cls": 1, "rating": "A", "price": 1}], "ships": []},
    ], "2026-12-27T12:00:00Z")
    positions = [{"pos_key": "a", "label": "ML #1", "symbol": "ML", "cost": 6800},
                 {"pos_key": "b", "label": "ML #2", "symbol": "ML", "cost": 6800},
                 {"pos_key": "c", "label": "RF #1", "symbol": "RF", "cost": 113400},
                 {"pos_key": "d", "label": "FAR #1", "symbol": "FARMOD", "cost": 500},
                 {"pos_key": "e", "label": "MISSING #1", "symbol": "NONEHERE", "cost": 100}]
    pl = ee.plan_shopping(positions, pdb, anchor_name="P", radius_ly=40, jump_range_ly=15.0,
                          catalog_cost_by_symbol={"nonehere": 100})
    ok(len(pl["stops"]) == 2 and pl["positions_covered"] == 4 and len(pl["uncovered"]) == 1
       and pl["stops"][0]["station_name"] == "BundleHub" and pl["stops"][0]["stop_cost"] == 2 * 6800 + 113400,
       "план закупки: BundleHub закрывает 3 позиции (2 лазера x2 + RF) одной остановкой, ML/RF закрыты")
    pl_j1 = ee.plan_shopping(positions, pdb, anchor_name="P", radius_ly=40, max_jumps=1, jump_range_ly=15.0)
    ok({u["symbol"] for u in pl_j1["uncovered"]} == {"FARMOD", "NONEHERE"}
       and pl_j1["meta"]["stations_in_scope"] == 3,
       "max_jumps=1 в плане закупки исключает дальнюю систему за 2 прыжка, честно вынося FARMOD в ненайденные")
    ok("BundleHub" in ee.shopping_plan_text(pl) and "НЕ НАЙДЕНО" in ee.shopping_plan_text(pl),
       "текстовый план закупки содержит остановки и список ненайденного")

    # 6. Локальные файлы игры: независимость станций и точность цен + Loadout item_list
    jdir = Path(_TMP.name) / "j_local"
    jdir.mkdir(exist_ok=True)
    ml_mod = next(m for m in cat["modules"] if m["name"] == "Mining Laser" and m["cls"] == 1 and m["mount"] != "T")
    rf_mod = next(m for m in cat["modules"] if m["name"] == "Refinery" and m["cls"] == 2 and m["rating"] == "C")
    (jdir / "Outfitting.json").write_text(json.dumps({
        "timestamp": "2026-12-27T15:02:46Z", "event": "Outfitting", "MarketID": 501,
        "StationName": "Outfit Station", "StarSystem": "Outfit Sys",
        "Items": [{"id": ml_mod["edid"], "Name": ml_mod["symbol"].lower(), "BuyPrice": 6543},
                  {"id": rf_mod["edid"], "Name": rf_mod["symbol"].lower(), "BuyPrice": 0, "BuyMercCoinsPrice": 450},
                  {"id": 123456789, "Name": "belugaliner_armour_grade1", "BuyPrice": 999}],
    }), encoding="utf-8")
    (jdir / "Shipyard.json").write_text(json.dumps({
        "timestamp": "2026-12-27T11:22:50Z", "event": "Shipyard", "MarketID": 502,
        "StationName": "Yard Station", "StarSystem": "Yard Sys",
        "PriceList": [{"id": 0, "ShipType": "hauler", "ShipPrice": 48348}],
    }), encoding="utf-8")
    imp = sync_service.import_local_equipment_files(cat, journal_dir=jdir)
    ok(imp["status"] == "ok" and imp["counts"]["stations"] == 2 and imp["counts"]["ships"] == 1,
       "локальный импорт записал 2 станции независимо")
    ldb = sync_service.local_cache_db_path()
    lm = [r for r in cache_db.equip_fetch_joined(ldb, "module") if r["market_id"] == 501]
    ls = [r for r in cache_db.equip_fetch_joined(ldb, "ship") if r["market_id"] == 502]
    ok(len(lm) == 3 and any(r["item_price"] == 6543 for r in lm)
       and all(r.get("shipyard_updated_at") is None or r["market_id"] != 502 for r in lm)
       and len(ls) == 1 and ls[0]["item_ship_name"] == "Hauler" and ls[0]["item_price"] == 48348
       and ls[0]["shipyard_updated_at"] == "2026-12-27T11:22:50Z"
       and ls[0]["outfitting_updated_at"] is None,
       "Outfitting.json и Shipyard.json легли на СВОИ MarketID со своими timestamp и точными ценами (Hauler по ShipType)")
    # W1-J2 (замена старой ARX-проверки по DOD п.4.1-4.3): BuyMercCoinsPrice —
    # цена в MERC COINS (схема EDDN outfitting-v3), НЕ ARX. Старое ожидание
    # «item_arc_price=450, price_kind='arx', «450 ARX» в таблице» противоречит
    # DOD и заменено на: merc_coins_price=450 при импорте, price_kind='merc_coins',
    # «ARX» в выводе нет нигде; кредитный план закупки Merc-позицию не закрывает.
    built_imp = ee.build_local_import_stations(journal_dir=jdir, catalog=cat)
    st501 = next(s for s in built_imp["stations"] if s["market_id"] == 501)
    rf_item = next(m for m in st501["modules"] if m["symbol"] == rf_mod["symbol"])
    ok(rf_item.get("merc_coins_price") == 450 and rf_item.get("arc_price") is None
       and rf_item.get("price") is None,
       "импорт Outfitting.json: BuyMercCoinsPrice=450 -> merc_coins_price=450, "
       "arc_price не пишется, кредитная цена не подставлена (BuyPrice=0)")
    rf_l = [r for r in cache_db.equip_fetch_joined(ldb, "module") if r["market_id"] == 501 and r["item_symbol"] == rf_mod["symbol"]]
    merc_res, _ = ee.filter_availability_rows(
        rf_l, kind="module", symbol=rf_mod["symbol"], anchor_name="Outfit Sys",
        only_system=True, catalog_merc_by_symbol={rf_mod["symbol"].lower(): 450})
    ok(rf_l and rf_l[0].get("item_arc_price") is None and merc_res
       and merc_res[0]["price_kind"] == "merc_coins" and merc_res[0]["price"] is None
       and merc_res[0].get("merc_coins_price") == 450,
       "Merc-позиция в таблице: price_kind='merc_coins', цена CR не выдумывается, "
       "merc_coins_price=450 (по каталогу Merc), «arx» больше не выставляется")
    # Старый кэш: arc_price=450 у модуля с каталожным mercCoin=450 — хелпер
    # совместимости распознаёт как Merc Coins; без доказанного источника ARX
    # старая запись НЕ выводится как ARX (пометка «перепроверьте»)
    legacy_row = {"market_id": 1, "name": "Hub", "system_name": "Outfit Sys",
                  "x": 0, "y": 0, "z": 0, "outfitting_updated_at": "2026-12-27T10:00:00Z",
                  "item_symbol": rf_mod["symbol"], "item_name": rf_mod["name"],
                  "item_cls": rf_mod["cls"], "item_rating": rf_mod["rating"],
                  "item_price": None, "item_arc_price": 450, "ship_restriction": None}
    leg_res, _ = ee.filter_availability_rows(
        [legacy_row], kind="module", symbol=rf_mod["symbol"], anchor_name="Outfit Sys",
        only_system=True, catalog_merc_by_symbol={rf_mod["symbol"].lower(): 450})
    leg2, _ = ee.filter_availability_rows(
        [legacy_row], kind="module", symbol=rf_mod["symbol"], anchor_name="Outfit Sys",
        only_system=True)
    ok(leg_res and leg_res[0]["price_kind"] == "merc_coins"
       and leg_res[0].get("merc_coins_price") == 450
       and leg2 and leg2[0]["price_kind"] != "arx" and leg2[0].get("currency_note")
       and "ARX" not in str(leg2[0].get("currency_note")),
       "старый кэш arc_price=450 + каталог mercCoin=450 -> Merc Coins; неизвестная "
       "legacy-запись без источника ARX не показывается как ARX (есть пометка)")
    arx_plan = ee.plan_shopping(
        [{"pos_key": "x1", "label": "RF", "symbol": rf_mod["symbol"], "cost": rf_mod["cost"]}],
        ldb, anchor_name="Outfit Sys", anchor_xyz=(0.0, 0.0, 0.0), only_system=True,
        catalog_merc_by_symbol={rf_mod["symbol"].lower(): 450})
    ok(arx_plan["positions_covered"] == 0 and len(arx_plan["uncovered"]) == 1
       and "ARX" not in ee.shopping_plan_text(arx_plan),
       "Merc-позиция не закрывается кредитным планом закупки; «ARX» в тексте плана нет")
    # Текстовый вывод позиции за Merc Coins: «N Merc Coins» явно, «ARX» нет
    merc_txt = ee.shopping_plan_text({
        "meta": {"anchor_name": "Outfit Sys"},
        "stops": [{"station_name": "S", "system_name": "Outfit Sys", "distance_ly": 1.0,
                   "distance_ls": 100, "age_text": "1 ч", "age_basis": "тест",
                   "stale": False,
                   "items": [{"label": "MercMod", "symbol": "M", "qty": 1,
                              "unit_price": 450, "price_kind": "merc_coins",
                              "line_cost": 0}],
                   "stop_cost": 0}],
        "uncovered": [], "positions_total": 1, "positions_covered": 1,
        "total_cost": 0})
    ok("Merc Coins" in merc_txt and "ARX" not in merc_txt,
       "текст плана для Merc-позиции содержит «Merc Coins» и не содержит «ARX»")
    # Метка «за Merc Coins» в rarity_marks — только для Merc-преинженерии
    # (булево preEngineered-legacy метку не получает: старые ожидания не меняются)
    import sqlite3 as _sq3
    mdb = Path(_TMP.name) / "marks_merc.db"
    _con = _sq3.connect(mdb)
    _con.executescript(
        "CREATE TABLE ships (id INTEGER PRIMARY KEY, name TEXT);"
        "CREATE TABLE modules (id INTEGER PRIMARY KEY, symbol TEXT, extra_json TEXT);"
        "CREATE TABLE fdev_outfitting (id INTEGER PRIMARY KEY, symbol TEXT, entitlement TEXT);"
        "INSERT INTO modules VALUES (1,'Merc_Mod','{\"preEngineered\": "
        "{\"availability\": \"MercCoin\", \"mercCoin\": 450}}');"
        "INSERT INTO modules VALUES (2,'Old_Mod','{\"preEngineered\": true}');")
    _con.commit()
    _con.close()
    mm = ee.rarity_marks_by_symbol(mdb)
    ok(mm.get("merc_mod") == ["преинженерный/CG", "за Merc Coins"]
       and mm.get("old_mod") == ["преинженерный/CG"],
       "метка «за Merc Coins» добавляется только Merc-преинженерии; legacy-метки не тронуты")

    # 7. W3-J1: новые необязательные фильтры filter_availability_rows.
    # Дефолты НЕ меняют старое поведение; factories — та же схема плоских
    # dict-строк, что у секции 4 (быстро, без реального профиля). Оружейные
    # символы — фактические из ed.db (mount/damagedist проверены SELECT'ом).
    def _mk_row(mid, name, sym, cls, price=None, ls=200, ts="2026-12-27T11:00:00Z", **extra):
        row = {"market_id": mid, "name": name, "system_name": "Anchor",
               "x": 0, "y": 0, "z": 0, "distance_ls": ls,
               "large_pads": 1, "medium_pads": 1, "small_pads": 1,
               "outfitting_updated_at": ts, "item_symbol": sym, "item_name": "Widget",
               "item_cls": cls, "item_rating": "A", "item_price": price,
               "ship_restriction": None}
        row.update(extra)
        return row

    # 7a. Обратная совместимость: старый вызов -> тот же набор строк, все
    # существующие ключи позиций и meta сохранены (старые тесты выше зелёные).
    r_bc, m_bc = ee.filter_availability_rows(rows, kind="module", symbol="int_x_a",
                                             anchor_name="Anchor", radius_ly=50,
                                             jump_range_ly=14)
    _pos_keys = {"kind", "market_id", "station_name", "system_name", "body_name",
                 "station_type", "distance_ly", "distance_ls", "jumps", "item_label",
                 "name", "symbol", "cls", "rating", "rarity_marks", "price",
                 "station_price", "catalog_price", "price_kind", "merc_coins_price",
                 "currency_note", "age_h", "age_text", "age_basis", "source_ts",
                 "stale", "large_pads", "medium_pads", "small_pads", "max_pad",
                 "is_planetary", "data_source", "synced_at"}
    _meta_keys = {"count", "stations_count", "anchor_name", "anchor_xyz", "radius_ly",
                  "only_system", "jump_range_ly", "error", "scope_excluded",
                  "bulkhead_skipped", "ls_excluded", "unknown_ls_excluded",
                  "pad_excluded", "jumps_excluded", "no_coords", "stats", "warnings"}
    ok([r["station_name"] for r in r_bc] == ["Near L", "Target L"]
       and all(_pos_keys <= set(r) for r in r_bc)
       and (_meta_keys - {"stats"}) <= set(m_bc),
       "W3-J1 обратная совместимость: старый вызов даёт тот же набор и все прежние "
       "ключи позиций/meta (новые поля добавлены сверх старых)")

    rows_wm = [
        _mk_row(31, "TurretBeam", "Hpt_BeamLaser_Turret_Small", 1, price=1000),
        _mk_row(32, "FixedBeam", "Hpt_BeamLaser_Fixed_Small", 1, price=1000),
        _mk_row(33, "PAS", "Int_PlanetApproachSuite", 1, price=1000),
    ]
    # 7b. weapon_mount='T' — фактические коды mount ed.db ('F'/'G'/'T').
    r_wm, m_wm = ee.filter_availability_rows(rows_wm, kind="module", name="widget",
                                             anchor_name="Anchor", radius_ly=50,
                                             weapon_mount="T")
    ok(len(r_wm) == 1 and r_wm[0]["symbol"] == "Hpt_BeamLaser_Turret_Small"
       and r_wm[0]["mount"] == "T" and r_wm[0]["mount_label_ru"] == "турельный"
       and m_wm["mount_excluded"] == 2,
       "W3-J1 weapon_mount='T': остаётся только турельный луч (mount ed.db='T'), "
       "фиксированный луч и внутренний модуль без монтажа — mount_excluded=2")

    # 7c. required_damage_types — семантика «И» по долям extra.damagedist ed.db
    # (Beam Laser {'T':1}, Multi-Cannon {'K':1}).
    rows_dd = [
        _mk_row(41, "BeamT", "Hpt_BeamLaser_Fixed_Small", 1, price=100),
        _mk_row(42, "MultiK", "Hpt_MultiCannon_Fixed_Small", 1, price=100),
    ]
    r_k, m_k = ee.filter_availability_rows(rows_dd, kind="module", name="widget",
                                           anchor_name="Anchor", radius_ly=50,
                                           required_damage_types={"K"})
    ok(len(r_k) == 1 and r_k[0]["symbol"] == "Hpt_MultiCannon_Fixed_Small"
       and m_k["damage_type_excluded"] == 1,
       "W3-J1 required_damage_types={'K'}: чистый термический луч (dd={'T':1}) "
       "исключён, кинетический мультикэннон (dd={'K':1}) остался")
    r_kt, m_kt = ee.filter_availability_rows(rows_dd, kind="module", name="widget",
                                             anchor_name="Anchor", radius_ly=50,
                                             required_damage_types={"K", "T"})
    ok(len(r_kt) == 0 and m_kt["damage_type_excluded"] == 2,
       "W3-J1 {'K','T'} требует оба типа («И»): оба орудия исключены")

    # 7d. Цены: max_price_cr — только CR; max_merc_coins — только Merc Coins.
    rows_pc = [
        _mk_row(51, "Cheap", "Int_A", 1, price=500),
        _mk_row(52, "Pricey", "Int_B", 1, price=6000),
        _mk_row(53, "Mercy", "Int_C", 1, price=None, item_merc_coins_price=450),
    ]
    r_pc, m_pc = ee.filter_availability_rows(rows_pc, kind="module", name="widget",
                                             anchor_name="Anchor", radius_ly=50,
                                             max_price_cr=1000)
    ok({r["symbol"] for r in r_pc} == {"Int_A", "Int_C"} and m_pc["price_cap_excluded"] == 1,
       "W3-J1 max_price_cr=1000: отсеян только кредитный 6000 CR; Merc-позиция "
       "с CR-потолком НЕ сравнивается (450 Merc Coins не тронуты)")
    r_mc, m_mc = ee.filter_availability_rows(rows_pc, kind="module", name="widget",
                                             anchor_name="Anchor", radius_ly=50,
                                             max_merc_coins=400)
    ok(all(r["symbol"] != "Int_C" for r in r_mc) and m_mc["price_cap_excluded"] == 1,
       "W3-J1 max_merc_coins=400: дорогая Merc-позиция (450) отсеяна по своей валюте")
    r_mc2, m_mc2 = ee.filter_availability_rows(rows_pc, kind="module", name="widget",
                                               anchor_name="Anchor", radius_ly=50,
                                               max_merc_coins=500)
    ok(any(r["symbol"] == "Int_C" for r in r_mc2) and m_mc2["price_cap_excluded"] == 0,
       "W3-J1 max_merc_coins=500: Merc-позиция 450 проходит")

    # 7e. only_cr: True — только обычные CR; False (дефолт) — Merc остаётся
    # с price_kind='merc_coins' и ценой «N Merc Coins» (результат Волны 1).
    r_ocr, m_ocr = ee.filter_availability_rows(rows_pc, kind="module", name="widget",
                                               anchor_name="Anchor", radius_ly=50,
                                               only_cr=True)
    ok(len(r_ocr) == 2 and all(r["symbol"] != "Int_C" for r in r_ocr)
       and m_ocr["merc_or_special_excluded"] == 1,
       "W3-J1 only_cr=True: Merc-позиция исключена (merc_or_special_excluded=1)")
    r_ocr0, m_ocr0 = ee.filter_availability_rows(rows_pc, kind="module", name="widget",
                                                 anchor_name="Anchor", radius_ly=50)
    merc_pos = [r for r in r_ocr0 if r["price_kind"] == "merc_coins"]
    ok(len(r_ocr0) == 3 and len(merc_pos) == 1 and merc_pos[0]["merc_coins_price"] == 450
       and merc_pos[0]["price"] is None and m_ocr0["merc_or_special_excluded"] == 0,
       "W3-J1 only_cr=False (дефолт): Merc-позиция остаётся с price_kind="
       "'merc_coins' и merc_coins_price=450 (не ARX)")

    # 7f. max_age_hours: старый и неизвестный возраст отсекаются.
    rows_age = [
        _mk_row(61, "Fresh", "Int_A", 1, price=100, ts="2026-12-27T11:00:00Z"),
        _mk_row(62, "Old", "Int_B", 1, price=100, ts="2026-12-01T00:00:00Z"),
        _mk_row(63, "NoDate", "Int_C", 1, price=100, ts=None),
    ]
    r_age, m_age = ee.filter_availability_rows(rows_age, kind="module", name="widget",
                                               anchor_name="Anchor", radius_ly=50,
                                               max_age_hours=24, now=now_dt)
    ok(len(r_age) == 1 and r_age[0]["symbol"] == "Int_A"
       and m_age["age_excluded"] == 2 and m_age["age_unknown_excluded"] == 1,
       "W3-J1 max_age_hours=24: старый позиция отсеян, неизвестный возраст — "
       "age_excluded=2 (в т.ч. age_unknown_excluded=1)")

    # 7g. max_ls + exclude_ls_unknown: две станции — известная 50000 LS и
    # неизвестная (ls=None).
    rows_ls = [
        _mk_row(71, "KnownFar", "Int_A", 1, price=100, ls=50000),
        _mk_row(72, "UnknownLS", "Int_B", 1, price=100, ls=None),
    ]
    r_ls1, m_ls1 = ee.filter_availability_rows(rows_ls, kind="module", name="widget",
                                               anchor_name="Anchor", radius_ly=50,
                                               max_ls=500)
    ok(len(r_ls1) == 0 and m_ls1["ls_excluded"] == 1 and m_ls1["unknown_ls_excluded"] == 1,
       "W3-J1 max_ls=500 дефолт: известная 50000 LS отсеяна (ls_excluded=1), "
       "неизвестная — тоже (unknown_ls_excluded=1, старое поведение)")
    r_ls2, m_ls2 = ee.filter_availability_rows(rows_ls, kind="module", name="widget",
                                               anchor_name="Anchor", radius_ly=50,
                                               max_ls=500, exclude_ls_unknown=False)
    ok(len(r_ls2) == 1 and r_ls2[0]["symbol"] == "Int_B" and r_ls2[0]["ls_unknown"] is True
       and m_ls2["ls_unknown_kept"] == 1 and m_ls2["ls_excluded"] == 1,
       "W3-J1 exclude_ls_unknown=False: станция с неизвестным LS осталась "
       "(ls_unknown=True, ls_unknown_kept=1), известное превышение — ls_excluded=1")

    # 7h. installed_symbols: скрытие уже установленных модулей.
    r_ins, m_ins = ee.filter_availability_rows(rows_wm, kind="module", name="widget",
                                               anchor_name="Anchor", radius_ly=50,
                                               installed_symbols=["hpt_beamlaser_turret_small"])
    ok(all(r["symbol"] != "Hpt_BeamLaser_Turret_Small" for r in r_ins)
       and m_ins["installed_excluded"] == 1,
       "W3-J1 installed_symbols: позиция установленного символа скрыта "
       "(installed_excluded=1, сравнение по symbol.lower())")

    # 7i. slot_context через module_slot_fit: слишком большой модуль отсеян
    # со счётчиком slot_excluded, помещающийся прошёл; slot_fit — отдельное
    # поле позиции (не смешано со статусом площадки ship_pad/max_pad).
    rows_slot = [
        _mk_row(81, "HugeGun", "Hpt_MultiCannon_Fixed_Huge", 4, price=100),
        _mk_row(82, "MedGun", "Hpt_MultiCannon_Fixed_Medium", 2, price=100),
    ]
    _ctx_mh2 = {"category": "hardpoints", "slot_name": "MediumHardpoint1",
                "max_class": 2}
    r_slot, m_slot = ee.filter_availability_rows(rows_slot, kind="module", name="widget",
                                                 anchor_name="Anchor", radius_ly=50,
                                                 slot_context=_ctx_mh2,
                                                 ship_id_for_slot="adder")
    ok(len(r_slot) == 1 and r_slot[0]["symbol"] == "Hpt_MultiCannon_Fixed_Medium"
       and r_slot[0]["slot_fit"] and r_slot[0]["slot_fit"]["fits"] is True
       and r_slot[0]["slot_fit"]["reason_ru"] and "max_pad" in r_slot[0]
       and m_slot["slot_excluded"] == 1,
       "W3-J1 slot_context (MediumHardpoint1, max_class=2): мультикэннон класса 4 "
       "отсеян (slot_excluded=1), класс 2 прошёл; slot_fit — отдельное поле, "
       "площадка станции (max_pad) не смешана")

    (jdir / "Journal.2026-12-27T150000.log").write_text(
        "\n".join([
            json.dumps({"timestamp": "2026-12-27T15:00:00Z", "event": "Loadout", "Ship": "adder",
                        "Modules": [{"Item": "hpt_old"}]}),
            json.dumps({"timestamp": "2026-12-27T15:10:00Z", "event": "Loadout", "Ship": "hauler",
                        "Modules": [{"Item": "Int_CargoRack_Size2_Class1"}, {"Item": "int_cargorack_size2_class1"}]}),
        ]), encoding="utf-8")
    ld = ee.read_player_installed_loadout(journal_dir=jdir)
    ok(ld is not None and ld["ship_id"] == "hauler" and ld["item_list"] == ["int_cargorack_size2_class1"] * 2,
       "Loadout читается последним событием журнала, item_list хранит повторяющиеся модули для Counter")


if __name__ == "__main__":
    try:
        run()
    finally:
        _TMP.cleanup()
    print("RESULT: %s (%d проверок провалено)" % ("OK — все тесты зелёные" if not FAILURES else "FAIL", len(FAILURES)))
    sys.exit(1 if FAILURES else 0)
