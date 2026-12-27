"""Тесты вкладки добычи, ручной ширины колонок и планет в деталях.

Все сетевые вызовы отсутствуют: fetch_mining вызывается с инъекцией http/sleep/
log/mark, а fetch_mining_data тестируется замоканным subprocess.run.

Сам-изоляция (F-MI-4, этап 06B): ED_TRADER_USER_DATA/ED_JOURNAL_DIR — временный
каталог (setdefault ДО импорта app.*; run_all.py выставляет их сам и setdefault
бережёт его значения). Standalone-прогон зелёный на машине с живым журналом:
живой журнал не читается; реальные data/sync_state.json и settings.json не
пишутся. Пути кэшей добычи в разделе 4 дополнительно подменяются на tmp
(mining_cache_dir/local_cache_db_path).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_UD_TMP = tempfile.mkdtemp(prefix="ed_mining_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD_TMP)
_JDIR = os.path.join(_UD_TMP, "empty_journal")
os.makedirs(_JDIR, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", _JDIR)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "sync"))


def _body(sys_name, bname, dist, rings, sx=10.0):
    return {"system_name": sys_name, "system_id64": 123, "name": bname,
            "system_x": sx, "system_y": 0.0, "system_z": 0.0,
            "distance": dist, "reserve_level": "Pristine", "rings": rings}


def _ring(rname, rtype, sigs):
    return {"name": rname, "type": rtype, "signals": sigs,
            "signal_count": len(sigs), "signals_updated_at": "2026-12-01T00:00:00Z"}


def main() -> int:
    checks = 0

    def ok(cond, msg):
        nonlocal checks
        assert cond, "FAIL: %s" % msg
        checks += 1

    import fetch_mining as fm
    from app.mining_engine import MiningConfig, evaluate_sites, mining_offer_details_text
    from app import sync_service

    # ---- 1. fetch_mining: точное имя системы, выбор кольца, TTL-кэш без сети ----
    NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
    pages = {
        0: {"count": 2, "results": [
            _body("SysA", "SysA 1", 12.0, [
                _ring("SysA 1 A Ring", "Metal Rich",
                      [{"name": "Platinum", "count": 1}]),
                _ring("SysA 1 B Ring", "Icy",
                      [{"name": "Low Temperature Diamonds", "count": 2},
                       {"name": "Void Opal", "count": 1}]),
            ]),
            _body("SysB", "SysB 2", 30.0, [
                _ring("SysB 2 A Ring", "Icy",
                      [{"name": "Low Temperature Diamonds", "count": 1}]),
            ]),
        ]}
    }
    state = {"calls": []}

    def fake_http(url, payload=None):
        state["calls"].append((url, payload))
        if "search/systems" in url:
            return {"results": [
                {"name": "Sol Neighbor", "x": 1, "y": 1, "z": 1},
                {"name": "Sol", "x": 0, "y": 0, "z": 0, "id64": 999}]}
        page_no = (payload or {}).get("page", 0)
        return pages.get(page_no, {"count": 2, "results": []})

    sleeps = []
    with tempfile.TemporaryDirectory() as td:
        r1 = fm.fetch_mining("Sol", radius_ly=50, mineral="Low Temperature Diamonds",
                             reserves=["Pristine"], size=50, max_pages=2,
                             cache_dir=td, http=fake_http, sleep=sleeps.append,
                             log=lambda m, level="INFO": None,
                             mark=lambda st, **kw: None, now=NOW)
        ok(r1["status"] == "ok" and len(r1["data"]["sites"]) == 2,
           "LT Diamonds нашёл ровно 2 подходящих кольца (Metal Rich без LTD не попал)")
        ok(all(s["ring_type"] == "Icy" and s["hotspot_count"] in (1, 2) for s in r1["data"]["sites"]),
           "у каждого кандидата Icy и корректный hotspot_count")
        s0 = next(s for s in r1["data"]["sites"] if s["system_name"] == "SysA")
        ok(s0["ring_name"] == "SysA 1 B Ring" and len(s0["signals"]) == 2,
           "выбрано именно то кольцо тела, где есть минерал (B Ring), все сигналы сохранены")
        ok(sleeps and all(s >= fm.PAUSE_S for s in sleeps), "между запросами пауза >= 2 с")

        n_before = len(state["calls"])
        r2 = fm.fetch_mining("Sol", radius_ly=50, mineral="Low Temperature Diamonds",
                             reserves=["Pristine"], size=50, max_pages=2,
                             cache_dir=td, http=fake_http, sleep=lambda s: None,
                             log=lambda m, level="INFO": None,
                             mark=lambda st, **kw: None, now=NOW + timedelta(hours=1))
        ok(r2["status"] == "cache_hit" and len(state["calls"]) == n_before,
           "повторный запрос тех же параметров за 24 ч — cache_hit БЕЗ сети")

        r3 = fm.fetch_mining("Sol", radius_ly=50, mineral="Low Temperature Diamonds",
                             reserves=["Pristine"], size=50, max_pages=2, force=True,
                             cache_dir=td, http=fake_http, sleep=lambda s: None,
                             log=lambda m, level="INFO": None,
                             mark=lambda st, **kw: None, now=NOW + timedelta(hours=1))
        ok(r3["status"] == "ok" and len(state["calls"]) > n_before,
           "force=True обходит свежий кэш и идёт в сеть")
        ok(len(r1["data"]["sites"][0]["ring_name"]) > 0, "имя кольца не пустое")

    # ---- 2. mining_engine: честные расчёты CR/ч и выбор рынка по CR/ч ----
    sites = r1["data"]["sites"]
    # 2 рынка на LTD: Near (цена 1000, dist 0 от SysA — но SysA dist 10, пусть dist через x) и Far
    markets_ltd = [
        {"system_name": "FarHi", "station_name": "FarPort", "x": 300.0, "y": 0.0, "z": 0.0,
         "sell_price": 5000, "demand": 100, "data_date": "2026-12-27T00:00:00Z"},
        {"system_name": "NearLow", "station_name": "NearPort", "x": 10.0, "y": 0.0, "z": 0.0,
         "sell_price": 2000, "demand": 50, "data_date": "2026-12-27T00:00:00Z"},
    ]
    sym_map = {"low temperature diamonds": "LowTemperatureDiamond"}
    cfg = MiningConfig(cargo_max_t=60, yield_t_per_h=60, t_jump_min=4, t_dock_min=3,
                       jump_range_ly=15, t_intra_min=3)
    offers, stats = evaluate_sites(
        sites, cfg, lambda n: sym_map.get(n.lower()),
        lambda s: markets_ltd if s == "LowTemperatureDiamond" else [])
    ok(stats["offers"] == len(offers) and len(offers) > 0, "офферы рассчитаны")
    ok(offers == sorted(offers, key=lambda o: o.cr_per_h, reverse=True),
       "ранжирование по CR/ч убывания")
    o_sysa = next(o for o in offers if o.system_name == "SysA")
    # Near: d_ring от SysA x=10 до Near x=10 = 0 -> intra 3 мин плечо -> цикл 2*3+3+60=69 мин;
    # Far: dist ~290 -> ceil(290/15)=20 хопов * 4 = 80 мин плечо -> цикл 223 мин
    ok(o_sysa.sell_station_name == "NearPort",
       "выбран ближний дешёвый рынок (выгоднее по CR/ч, чем дальний дорогой)")
    ok(abs(o_sysa.revenue_cr - 60 * 2000) < 1e-6 and abs(o_sysa.volume_t - 60) < 1e-6,
       "выручка = трюм × цена (закупки товара нет)")
    dt_text = mining_offer_details_text(o_sysa, cfg, "Spansh")
    ok("[ОЦЕНКА]" in dt_text and "топлива" in dt_text and "пересечение" in dt_text
       and "SysA 1 B Ring" in dt_text,
       "детали места добычи честно раскрывают допуски, топливо и ограничение контуров")

    # ---- 3. DataLayer real: маппинг имени сигнала -> FDEV symbol и SQL рынков ----
    from app.data_layer import DataLayer
    dl = DataLayer()
    try:
        ok(dl.commodity_symbol_for_name("Low Temperature Diamonds") == "LowTemperatureDiamond",
           "DL: 'Low Temperature Diamonds' -> symbol LowTemperatureDiamond")
        ok(dl.commodity_symbol_for_name("Void Opal") == "Opal",
           "DL: 'Void Opal' -> symbol Opal (не склейка пробелов)")
        ok(dl.commodity_symbol_for_name("НетТакогоТовара999") is None,
           "DL: неизвестное имя -> None")
        markets = dl.sell_markets_for_symbol("Platinum")
        ok(all(m["sell_price"] > 0 for m in markets) and isinstance(markets, list),
           "DL: sell_markets_for_symbol возвращает рынки только с sell_price>0")
    finally:
        dl.close()

    # ---- 4. sync_service.fetch_mining_data с моком subprocess.run (объектный кэш БД) ----
    from app import sync_service as ss
    fake_calls = []
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    class FakeProc:
        returncode = 0
        stdout = 'готово\nRESULT_JSON {"status": "ok", "path": "x"}\n'
        stderr = ""

    def fake_run(cmd, **kw):
        fake_calls.append(list(cmd))
        out_p = Path(cmd[cmd.index("--out") + 1])
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps({
            "meta": {"candidates_rings": 1, "generated_at": now_iso,
                     "anchor_coords": {"x": 0.0, "y": 0.0, "z": 0.0}},
            "sites": [{"system_name": "Sol", "system_id64": 100, "planet_name": "Earth Ring",
                       "ring_name": "Earth Ring A", "ring_type": "Metal Rich",
                       "reserve_level": "Pristine", "x": 10.0, "y": 0.0, "z": 0.0,
                       "signals": [{"name": "Platinum", "count": 2}], "target_mineral": "Platinum",
                       "hotspot_count": 2, "signals_updated_at": now_iso}]}),
            encoding="utf-8")
        return FakeProc()

    orig_sub = ss.subprocess.run
    ss.subprocess.run = fake_run
    try:
        with tempfile.TemporaryDirectory() as td:
            orig_cdir = ss.mining_cache_dir
            orig_lcdb = ss.local_cache_db_path
            ss.mining_cache_dir = lambda: Path(td)
            ss.local_cache_db_path = lambda: Path(td) / "local_cache.db"
            try:
                res = ss.fetch_mining_data("Sol", 50, mineral="Platinum", refresh=True)
                ok(res["status"] == "ok" and len(res["data"]["sites"]) == 1,
                   "после сетевого прогона кольца читаются из объектной таблицы БД")
                ok("--force" in fake_calls[0] and "--mineral" in fake_calls[0],
                   "refresh=True пробрасывает --force в подпроцесс")
                from app import cache_db
                dbd = ss.local_cache_db_path()
                ok(cache_db.count_mining_rings(dbd) == 1,
                   "объекты колец сохранены в таблицу mining_rings локальной БД")
                # повтор в радиусе 20 (<50 сканированного, но кольцо на 10 ly) — cache_hit БЕЗ subprocess
                n_calls_before = len(fake_calls)
                res2 = ss.fetch_mining_data("Sol", 20, mineral="Platinum", refresh=False)
                ok(res2["status"] == "cache_hit" and len(res2["data"]["sites"]) == 1
                   and len(fake_calls) == n_calls_before,
                   "меньший радиус внутри свежего объектного кэша читается из БД без подпроцесса/сети")
                # режим only_system пробрасывает --only-system в подпроцесс
                res3 = ss.fetch_mining_data("Sol", 50, mineral=None, only_system=True, refresh=True)
                ok("--only-system" in fake_calls[-1],
                   "флаг only_system пробрасывается в CLI fetch_mining.py")
            finally:
                ss.mining_cache_dir = orig_cdir
                ss.local_cache_db_path = orig_lcdb
    finally:
        ss.subprocess.run = orig_sub

    # ---- 5. Qt UI: ширина всех колонок вручную, планеты в деталях, вкладка Добыча ----
    from PySide6.QtWidgets import QApplication, QHeaderView
    import app.window as wm
    from test_ui_smoke import FakeDataLayer
    from app.settings import default_settings
    app = QApplication.instance() or QApplication([])
    orig_save = wm.save_settings
    wm.save_settings = lambda s, path=None: None
    win = wm.MainWindow(FakeDataLayer(), default_settings(), None)
    try:
        for name in ("results_table", "region_table", "chain_table",
                     "sync_table", "mining_table"):
            tbl = getattr(win, name)
            hdr = tbl.horizontalHeader()
            modes = [hdr.sectionResizeMode(c) for c in range(tbl.columnCount())]
            ok(all(m == QHeaderView.ResizeMode.Interactive for m in modes),
               "%s: все колонки Interactive (не Stretch)" % name)
        hdr = win.region_table.horizontalHeader()
        hdr.resizeSection(2, 333)
        app.processEvents()
        ok(win.region_table.columnWidth(2) == 333,
           "изменённая ширина колонки удерживается (не перезаписывается Stretch)")

        # планеты в деталях v2 и v1
        from types import SimpleNamespace
        off_v2 = SimpleNamespace(
            buy_system_name="HIP 97950", buy_station_name="A", sell_system_name="HIP 97950",
            sell_station_name="B", distance_ly=0.0, hops=0, time_min=15.0, margin_pct=5.0,
            unit_margin_cr=10, volume_t=5, profit_cr=50, cr_per_h=200.0, symbol="Gold",
            commodity_name="Gold", category="Metals", source="s", data_date="2026-12-27",
            data_age_h=1.0, age_flag="fresh", legs=2)
        t_v2 = wm.MainWindow._region_offer_details_text(
            SimpleNamespace(offer=off_v2, buy_price=10, sell_price=20),
            {"buy_body": "HIP 97950 A 5", "sell_body": "HIP 97950 ABC 1 h"})
        ok("Планета/тело покупки: HIP 97950 A 5" in t_v2
           and "Планета/тело продажи: HIP 97950 ABC 1 h" in t_v2,
           "v2 детали содержат планету/тело покупки и продажи")
        t_v1 = wm.MainWindow._offer_details_text(off_v2, {"buy_body": "Planet X"})
        ok("Планета/тело покупки: Planet X" in t_v1, "v1 детали содержат планету/тело")

        # первые 5 вкладок на местах, затем «Где купить» (5), «Оснащение (фит)» (6) и «Помощь» (7)
        ok(win.tabs.count() == 8 and win.tabs.tabText(4) == "Добыча"
           and win.tabs.tabText(5) == "Где купить"
           and win.tabs.tabText(6) == "Оснащение (фит)"
           and win.tabs.tabText(7) == "Помощь"
           and win.tabs.tabText(0) == "Поиск контрактов"
           and win.tabs.tabText(2) == "Настройки",
           "первые 5 вкладок прежние, новые «Где купить»/«Оснащение (фит)» перед «Помощью»")
        ok("HIP 97950" not in win.mining_anchor_combo.currentText()
           or isinstance(win.mining_anchor_combo.currentText(), str),
           "комбобокс точки добычи существует и текст строковый")

        # сквозной прогон поиска добычи с моком fetch_mining_data и локальных цен
        fake_payload = {"meta": {"generated_at": "2026-12-27T10:00:00Z", "candidates_rings": 1},
                        "sites": [{"system_name": "MineSys", "planet_name": "M 1",
                                   "ring_name": "M 1 A Ring", "ring_type": "Icy",
                                   "reserve_level": "Pristine", "x": 10.0, "y": 0.0, "z": 0.0,
                                   "distance_ly": 15.0, "target_mineral": "Low Temperature Diamonds",
                                   "hotspot_count": 2, "signals_updated_at": "2026-12-20T00:00:00Z",
                                   "signals": [{"name": "Low Temperature Diamonds", "count": 2}]}]}
        orig_fm = wm.sync_service.fetch_mining_data
        wm.sync_service.fetch_mining_data = lambda *a, **kw: {
            "status": "ok", "data": fake_payload, "detail": ""}
        win._mining_symbol_lookup = lambda n: "LowTemperatureDiamond"
        win._mining_market_lookup = lambda s: [
            {"system_name": "SellSys", "station_name": "BuyStation", "x": 15.0, "y": 0.0, "z": 0.0,
             "sell_price": 2_000_000, "demand": 100, "data_date": "2026-12-27T10:00:00Z"}]
        try:
            win.run_mining_search()
            import time
            t_end = time.time() + 10
            while time.time() < t_end and win._mining_running:
                app.processEvents()
                time.sleep(0.05)
            app.processEvents()
            ok(not win._mining_running and win.mining_table.rowCount() == 1
               and win._mining_offers and win._mining_offers[0].hotspot_count == 2,
               "поиск на вкладке Добыча построил строку с 2× хотспотом LTD: rows=%d; status=%s" % (win.mining_table.rowCount(), win.mining_status_label.text()))
        finally:
            wm.sync_service.fetch_mining_data = orig_fm

        # --- фильтр числа прыжков в майнинге и регионе + трюм из настроек ---
        s_mod = __import__("app.settings", fromlist=["default_settings"])
        from dataclasses import replace as dc_replace
        cfg_j = dc_replace(MiningConfig(jump_range_ly=10.0), max_sell_jumps=1)
        # рынок в 5 ly -> 1 прыжок; лимит 1 пропускает, лимит 0 уже не None
        offers_j, _ = evaluate_sites(
            [{"system_name": "S", "ring_name": "R", "x": 0.0, "y": 0.0, "z": 0.0,
              "distance_ly": 0.0, "target_mineral": "X", "signals": []}],
            dc_replace(cfg_j, yield_t_per_h=50.0),
            lambda n: "X",
            lambda s: [{"system_name": "Far", "station_name": "F", "x": 25.0,
                        "y": 0.0, "z": 0.0, "sell_price": 1000, "demand": 0,
                        "data_date": "2026-12-27"}])
        ok(offers_j == [] and offers_j is not None,
           "фильтр max_sell_jumps=1 отсекает рынок в 25 ly (3 прыжка при 10 ly)")
        offers_j2, _ = evaluate_sites(
            [{"system_name": "S", "ring_name": "R", "x": 0.0, "y": 0.0, "z": 0.0,
              "distance_ly": 0.0, "target_mineral": "X", "signals": []}],
            dc_replace(cfg_j, max_sell_jumps=3), lambda n: "X",
            lambda s: [{"system_name": "Far", "station_name": "F", "x": 25.0,
                        "y": 0.0, "z": 0.0, "sell_price": 1000, "demand": 0,
                        "data_date": "2026-12-27"}])
        ok(len(offers_j2) == 1 and offers_j2[0].sell_jumps == 3,
           "при лимите 3 прыжка рынок проходит, sell_jumps=3 записан")

        st_def = s_mod.default_settings()
        ok(st_def.cargo_capacity_t is None, "дефолт настроек трюма = None (база корабля)")
        warns = []
        st2 = s_mod._coerce({"cargo_capacity_t": 120}, st_def, warns)
        ok(st2.cargo_capacity_t == 120 and not warns, "cargo_capacity_t принимается _coerce")

        s_cargo = s_mod.default_settings()
        s_cargo.cargo_capacity_t = 144.0
        win._settings.cargo_capacity_t = 144.0
        win._sync_cargo_spins_from_settings()
        ok(win.search_cargo_spin.value() == 144 and win.mining_cargo_spin.value() == 144.0,
           "трюм из настроек подтягивается и в поиск, и в добычу (144 т)")

        # локальная SQLite: чтение снимка региона работает ДАЖЕ без JSON-файла
        from app import cache_db as _cdb
        with tempfile.TemporaryDirectory() as td2:
            jp = Path(td2) / "region_x_10.json"
            payload = {"meta": {"anchor": "X", "radius_ly": 10.0,
                                "generated_at": "2026-12-27T00:00:00Z",
                                "stats": {"systems_total": 1}},
                       "systems": [{"name": "X", "stations": []}]}
            jp.write_text(json.dumps(payload), encoding="utf-8")
            ldb = Path(td2) / "local_cache.db"
            got1 = _cdb.load_region(ldb, jp.name, jp)
            jp.unlink()   # удаляем JSON — данные обязаны остаться в БД
            got2 = _cdb.load_region(ldb, jp.name, jp)
            meta2 = _cdb.load_region_meta(ldb, jp.name, jp)
            ok(got1 == payload and got2 == payload
               and meta2["systems_total"] == 1,
               "кэш региона хранится в local_cache.db и читается из БД без JSON")
    finally:
        wm.save_settings = orig_save
        win.close()

    print("OK test_mining: %d checks" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
