"""Тесты объектного кэша добычи в SQLite, режима «Любой минерал», скана только в
текущей системе и учёта точек RES (Resource Extraction Site) из журнала FSS.
Без сети."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "sync"))


def main() -> int:
    checks = 0

    def ok(cond, msg):
        nonlocal checks
        assert cond, "FAIL: %s" % msg
        checks += 1

    import fetch_mining as fm

    # 1) payload only_system содержит проверенный серверный фильтр system_name
    pl = fm.build_search_payload({"x": 1.0, "y": 2.0, "z": 3.0}, 100.0, mineral=None,
                                 only_system=True, anchor_name="HIP 97950")
    ok(pl["filters"].get("system_name") == {"value": "HIP 97950"},
       "build_search_payload only_system ставит filters.system_name = {'value': имя}")
    bodies = [
        {"system_name": "HIP 97950", "system_id64": 10, "name": "P1", "system_x": 0, "system_y": 0,
         "system_z": 0, "rings": [{"name": "R1", "type": "Icy",
                                   "signals": [{"name": "Void Opal", "count": 2}]}]},
        {"system_name": "Neighbor", "system_id64": 11, "name": "P2", "system_x": 1, "system_y": 1,
         "system_z": 1, "rings": [{"name": "OtherRing", "type": "Icy",
                                   "signals": [{"name": "Void Opal", "count": 1}]}]},
    ]
    cand_only = fm.extract_ring_candidates(bodies, None, only_system_name="hip 97950")
    ok(len(cand_only) == 1 and cand_only[0]["ring_name"] == "R1"
       and cand_only[0]["target_mineral"] is None,
       "клиентский фильтр only_system_name строго оставляет кольца текущей системы, target_mineral=None")

    # 2) движок: «Любой минерал» выбирает лучший минерал по CR/ч из сигналов кольца
    from app.mining_engine import (MiningConfig, evaluate_sites,
                                   evaluate_res_sites, mining_offer_details_text)
    site_any = [{"system_name": "S", "ring_name": "Ring A", "ring_type": "Icy",
                 "reserve_level": "Pristine", "x": 0.0, "y": 0.0, "z": 0.0,
                 "distance_ly": 5.0, "target_mineral": None, "signals": [
                     {"name": "Gold", "count": 1}, {"name": "Void Opal", "count": 3}]}]
    mkt = {
        "Gold": [{"system_name": "BuyG", "station_name": "PortG", "x": 0.0, "y": 0.0, "z": 0.0,
                  "sell_price": 1000, "demand": 100, "data_date": "2026-12-27"}],
        "Opal": [{"system_name": "BuyO", "station_name": "PortO", "x": 0.0, "y": 0.0, "z": 0.0,
                  "sell_price": 9000, "demand": 100, "data_date": "2026-12-27"}],
    }
    offs_any, st_any = evaluate_sites(
        site_any, MiningConfig(cargo_max_t=10, yield_t_per_h=60, jump_range_ly=15),
        lambda n: {"Gold": "Gold", "Void Opal": "Opal"}.get(n),
        lambda s: mkt.get(s, []))
    ok(len(offs_any) == 1 and offs_any[0].target_mineral == "Void Opal"
       and offs_any[0].hotspot_count == 3 and offs_any[0].symbol == "Opal",
       "при «Любой минерал» кольцо даёт 1 строку с лучшим минералом Void Opal и его числом хотспотов 3")
    # конкретный минерал уважается
    site_fixed = dict(site_any[0], target_mineral="Gold", hotspot_count=1)
    offs_gold, _ = evaluate_sites(
        [site_fixed], MiningConfig(cargo_max_t=10, yield_t_per_h=60),
        lambda n: {"Gold": "Gold", "Void Opal": "Opal"}.get(n),
        lambda s: mkt.get(s, []))
    ok(len(offs_gold) == 1 and offs_gold[0].target_mineral == "Gold",
       "при явном выборе Gold остаётся Gold (фильтр минерала соблюдается)")

    # 3) объектный кэш БД: повторная запись одного кольца не плодит дубли, выборка по
    # другой точке отсчёта пересчитывает distance_ly
    from app import cache_db
    with tempfile.TemporaryDirectory() as td:
        dbp = Path(td) / "local_cache.db"
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        s1 = dict(site_any[0], signals=[{"name": "Gold", "count": 1}, {"name": "Void Opal", "count": 3}])
        s2 = {"system_name": "FarS", "system_id64": 5, "planet_name": "P", "ring_name": "Far Ring",
              "ring_type": "Metal Rich", "reserve_level": "Pristine", "x": 20.0, "y": 0.0, "z": 0.0,
              "signals": [{"name": "Gold", "count": 2}]}
        cache_db.upsert_mining_objects(dbp, [s1, s2], ts)
        cache_db.upsert_mining_objects(dbp, [s1], ts)  # повтор того же объекта кольца
        ok(cache_db.count_mining_rings(dbp) == 2,
           "объектный кэш хранит уникальные объекты колец без дублей от повторных запросов")
        # чтение от ДРУГОЙ точки отсчёта (x=5) с минералом Gold — только кольца с Gold и новой дистанцией
        q_gold = cache_db.query_mining_rings(dbp, "NewAnchor", 5.0, 0.0, 0.0, 30.0, mineral="Gold")
        q_opal = cache_db.query_mining_rings(dbp, "NewAnchor", 5.0, 0.0, 0.0, 30.0, mineral="Void Opal")
        ok(len(q_gold) == 2 and len(q_opal) == 1
           and q_opal[0]["ring_name"] == "Ring A" and q_opal[0]["hotspot_count"] == 3
           and any(abs(s["distance_ly"] - 15.0) < 1e-3 for s in q_gold if s["ring_name"] == "Far Ring"),
           "query_mining_rings фильтрует по сигналам объекта, ставит hotspot_count сигнала и пересчитывает дистанцию от нового якоря (5->20 = 15 ly)")
        q_all_any = cache_db.query_mining_rings(dbp, "NewAnchor", 5.0, 0.0, 0.0, 30.0, mineral=None)
        ok(len(q_all_any) == 2 and all(s["target_mineral"] is None for s in q_all_any),
           "query_mining_rings при mineral=None отдаёт оба кольца из БД с пересчётом расстояний")
        # учёт охватов и свежести TTL
        cache_db.upsert_mining_scan(dbp, "Sol", {"x": 0, "y": 0, "z": 0}, 60.0, False,
                                    None, "Icy", ["Pristine"], ts)
        fresh = cache_db.find_fresh_mining_scan(dbp, "Sol", 30.0, False, None, "Icy", ["Pristine"])
        ok(fresh is not None and fresh["radius_ly"] == 60.0,
           "find_fresh_mining_scan находит свежий большой охват для меньшего радиуса")

    # 4) Точки RES из журнала FSSSignalDiscovered (формат проверен живьём)
    from app import game_session as gs
    with tempfile.TemporaryDirectory() as jd:
        jlines = [
            {"timestamp": "2026-12-27T08:00:00Z", "event": "Location", "StarSystem": "HIP 97950",
             "SystemAddress": 2557619442410, "StarPos": [-91.34375, -32.625, 99.84375]},
            {"timestamp": "2026-12-27T08:00:05Z", "event": "FSSSignalDiscovered",
             "SystemAddress": 2557619442410, "SignalName": "$T77;",
             "SignalName_Localised": "Место добычи ресурсов [низк.]", "SignalType": "ResourceExtraction"},
            {"timestamp": "2026-12-27T08:00:06Z", "event": "FSSSignalDiscovered",
             "SystemAddress": 2557619442410, "SignalName": "$T88;",
             "SignalName_Localised": "Место добычи ресурсов [сред.]", "SignalType": "ResourceExtraction"},
            {"timestamp": "2026-12-27T08:00:07Z", "event": "FSSSignalDiscovered",
             "SystemAddress": 2557619442410, "SignalName": "$Beacon;",
             "SignalName_Localised": "Нав. маяк", "SignalType": "NavBeacon"},
            {"timestamp": "2026-12-27T08:00:08Z", "event": "Scan", "BodyName": "HIP 97940 2",
             "StarSystem": "HIP 97940", "PlanetClass": "Icy body",
             "Rings": [{"Name": "HIP 97940 2 A Ring", "RingClass": "eRingClass_Icy"}]},
        ]
        (Path(jd) / "Journal.2026-12-27T080000.01.log").write_text(
            "\n".join(json.dumps(x, ensure_ascii=False) for x in jlines), encoding="utf-8")
        res_items = gs.read_res_sites(journal_dir=jd)
        ok(len(res_items) == 2 and all(r["system_name"] == "HIP 97950" for r in res_items)
           and abs(res_items[0]["x"] - (-91.34375)) < 1e-6,
           "read_res_sites возвращает ровно 2 точки ResourceExtraction с именем системы и StarPos, без NavBeacon")

        res_offers, rstats = evaluate_res_sites(
            res_items,
            MiningConfig(cargo_max_t=10, yield_t_per_h=60, jump_range_ly=15, sell_system_name=None),
            "Platinum", ["Platinum"],
            lambda n: "Platinum",
            lambda s: [{"system_name": "HIP 97950", "station_name": "Sellings", "x": -91.34375,
                        "y": -32.625, "z": 99.84375, "sell_price": 40000, "demand": 50,
                        "data_date": "2026-12-27"}],
            origin_coords=(-91.34375, -32.625, 99.84375), max_dist_ly=20.0,
            only_system_name="HIP 97950")
        ok(len(res_offers) == 2 and all(o.is_res and o.hotspot_count is None for o in res_offers),
           "движок RES строит строки для обеих точек с is_res=True и без выдуманного hotspot_count")
        dt = mining_offer_details_text(res_offers[0], MiningConfig())
        ok("Resource Extraction Site" in dt and "FSSSignalDiscovered" in dt and "не кольцо" in dt.lower()
           and "не записан" in dt.lower(),
           "детали RES честно объясняют источник из FSS и отсутствие факта состава астероидов")

        conf = gs.read_scanned_ring_confirmations(journal_dir=jd)
        ok(conf.get("HIP 97940 2 A Ring") == "2026-12-27T08:00:08Z",
           "read_scanned_ring_confirmations читает кольцо из события Scan с точным временем")
        ring_off = offs_any[0]
        ring_off.player_scanned_at = conf["HIP 97940 2 A Ring"]
        rtxt = mining_offer_details_text(ring_off, MiningConfig())
        ok("Куда лететь" in rtxt and "Detailed Surface Scanner" in rtxt
           and "подтверждено игрой" in rtxt and "НАЗЕМНЫЕ" in rtxt,
           "детали кольца содержат навигацию на тело-владельца, факт подтверждения Scan и прояснение DSS/наземных сигналов")

    # 5) Регресс на NameError в _on_mining_finished при only_sys=True и на фильтр запасов
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    import app.window as wm
    sys.path.insert(0, str(ROOT / "app" / "tests"))
    from test_ui_smoke import FakeDataLayer
    from app.settings import default_settings

    wm.save_settings = lambda *a, **k: None
    win = wm.MainWindow(FakeDataLayer(), default_settings(), None)
    orig_res_fn = wm.game_session.read_res_sites
    try:
        # 1) уровень Major присутствует в пункте «без Depleted», Depleted — нет
        win.mining_reserves_combo.setCurrentIndex(0)
        res_list = win.mining_reserves_combo.currentData()
        ok("Major" in res_list and "Depleted" not in res_list and "Pristine" in res_list,
           "фильтр «без Depleted» теперь включает уровень Major и отсекает только Depleted: %s" % res_list)

        # 2) предварительно кладём старые строки чужой системы в таблицу
        win.mining_table.setRowCount(2)
        win._mining_offers = []
        # памятка на вкладке «Добыча»: содержит ключевые факты и сворачивается кнопкой
        ok(hasattr(win, "mining_memo_label")
           and all(k in win.mining_memo_label.toPlainText() for k in ("Refinery", "DSS", "Место добычи ресурсов", "Рынок сбыта")),
           "на вкладке «Добыча» есть памятка с Refinery, DSS, RES и пояснением колонок")
        ok(not win.mining_memo_label.isHidden(), "по умолчанию памятка развёрнута (сразу видна)")
        win.mining_memo_btn.setChecked(False)
        ok(win.mining_memo_label.isHidden(), "кнопкой памятка сворачивается (освобождает высоту таблицы)")
        win.mining_memo_btn.setChecked(True)

        win.mining_only_system_chk.setChecked(True)
        win.mining_include_res_chk.setChecked(True)
        win.mining_mineral_combo.setCurrentIndex(win.mining_mineral_combo.findData("Platinum"))
        win.mining_anchor_combo.setCurrentText("CurSys")
        # подменяем read_res_sites: точки из CurSys и чужой OtherSys — остаются только CurSys
        wm.game_session.read_res_sites = lambda *a, **k: [
            {"system_name": "CurSys", "system_id64": 1, "label": "Место добычи ресурсов [низк.]",
             "timestamp": "2026-12-27T12:00:00Z", "x": 0.0, "y": 0.0, "z": 0.0},
            {"system_name": "OtherSys", "system_id64": 2, "label": "Место добычи ресурсов [высок.]",
             "timestamp": "2026-12-27T12:00:00Z", "x": 50.0, "y": 0.0, "z": 0.0},
        ]
        # кольца пришли из БД от текущей системы (контракт fetch_mining_data)
        payload = {"meta": {"anchor": "CurSys", "generated_at": "2026-12-27T12:00:00Z"},
                   "sites": [{"system_name": "CurSys", "ring_name": "Cur Ring A", "ring_type": "Icy",
                              "reserve_level": "Major", "x": 0.0, "y": 0.0, "z": 0.0,
                              "target_mineral": "Platinum", "hotspot_count": 1,
                              "signals": [{"name": "Platinum", "count": 1}]}]}
        win._mining_symbol_lookup = lambda n: "Platinum" if "platinum" in str(n).lower() else None
        win._mining_market_lookup = lambda s: [
            {"system_name": "CurSys", "station_name": "LocalPort", "x": 0.0, "y": 0.0, "z": 0.0,
             "sell_price": 50000, "demand": 100, "data_date": "2026-12-27"}]
        # вызов не должен бросать NameError — иначе assert ниже не выполнится
        win._on_mining_finished({"status": "ok", "data": payload})
        sys_names = {o.system_name for o in win._mining_offers}
        ok(win.mining_table.rowCount() == len(win._mining_offers)
           and sys_names == {"CurSys"} and win.mining_table.rowCount() >= 2,
           "при включённой галочке таблица обновляется (без NameError) и содержит только текущую систему: %s (строк %d)" % (sys_names, win.mining_table.rowCount()))
    finally:
        wm.game_session.read_res_sites = orig_res_fn
        win.close()

    print("OK test_mining_cache_res: %d checks" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
