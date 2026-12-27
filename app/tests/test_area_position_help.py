"""Тесты охватов «не от якоря», снимка позиции/корабля/трюма из игры,
параметров удалённости сбыта в добыче, колонки маржи v2, вкладки «Помощь»
и всплывающих подсказок всех кнопок. Без сети."""
from __future__ import annotations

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

NOW = datetime.now(timezone.utc)
FRESH = (NOW - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sys(name, id64, x, stations):
    return {"name": name, "id64": id64, "coords": {"x": x, "y": 0.0, "z": 0.0},
            "distance_ly": abs(x), "stations": stations}


def _st(sid, name, coms):
    return {"id": sid, "name": name, "landing_pads": {"large": True, "medium": True, "small": True},
            "commodities": coms, "data_date": FRESH, "market_update_time": FRESH}


def _c(sym, buy, sell, supply=100, demand=100):
    return {"symbol": sym, "name": sym, "category": "Metals",
            "buy_price": buy, "sell_price": sell, "supply": supply, "demand": demand}


def main() -> int:
    checks = 0

    def ok(cond, msg):
        nonlocal checks
        assert cond, "FAIL: %s" % msg
        checks += 1

    from app.trade_engine import TradeConfig, find_area_offers

    cache = {
        "meta": {"anchor": "S0", "radius_ly": 50.0, "generated_at": FRESH},
        "anchor": {"name": "S0", "coords": {"x": 0.0, "y": 0.0, "z": 0.0}},
        "systems": [
            _sys("S0", 100, 0.0, [
                _st(1, "AnchorPort", [_c("Gold", 1000, 0)]),
                _st(2, "OtherPort", [_c("Gold", 0, 1500)]),
            ]),
            _sys("S1", 200, 12.0, [
                _st(3, "NearBuy", [_c("Ore", 200, 0), _c("Gold", 1100, 0)]),
            ]),
            _sys("S2", 300, 40.0, [
                _st(4, "FarSell", [_c("Ore", 0, 400), _c("Gold", 0, 1500)]),
            ]),
        ],
    }
    base_cfg = TradeConfig(
        ship_name="Hauler", cargo_max_t=10, pad_size="S", capital_cr=100_000,
        jump_range_ly=15.0, max_price_age_h=None, strict_stock=True, strict_demand=False,
        horizon_radius_ly=50.0)

    # 1) охват 'system' — только сделки внутри системы якоря S0 (Gold AnchorPort -> OtherPort)
    off_sys = find_area_offers(cache, base_cfg, area_mode="system", now=NOW)
    ok(len(off_sys) == 1 and off_sys[0].buy_system_name == "S0"
       and off_sys[0].sell_system_name == "S0" and off_sys[0].hops == 0
       and off_sys[0].legs == 1, "охват «В текущей системе»: только пары системы якоря, 0 прыжков")

    # 2) охват 'jumps' N=1 — системы S0 и S1 (12 ly / 15 = 1 пр.), S2 (40 ly = 3 пр.) НЕ входит
    off_j1 = find_area_offers(cache, base_cfg, area_mode="jumps", area_jumps=1, now=NOW)
    sys_pairs_j1 = {(o.buy_system_name, o.sell_system_name) for o in off_j1}
    ok(all(s in ("S0", "S1") for pair in sys_pairs_j1 for s in pair),
       "охват «В пределах 1 прыжка» не включает систему в 3 прыжках")
    ore_j1 = [o for o in off_j1 if o.symbol == "Ore"]
    ok(ore_j1 == [], "Ore (покупка S1 → продажа S2) недоступен при охвате 1 прыжок, т.к. S2 дальше")

    # 3) охват 'radius' 50 ly — Ore из S1 продаётся в S2 (не из якоря S0!), плечо A→B = 28 ly = 2 пр.
    off_r = find_area_offers(cache, base_cfg, area_mode="radius", now=NOW)
    ore_r = [o for o in off_r if o.symbol == "Ore"]
    ok(len(ore_r) == 1 and ore_r[0].buy_system_name == "S1"
       and ore_r[0].sell_system_name == "S2" and ore_r[0].hops == 2
       and abs(ore_r[0].distance_ly - 28.0) < 1e-6 and ore_r[0].volume_t == 10,
       "охват радиуса: сделка не из якоря (S1→S2), прыжки/дистанция считаются по плечу A→B")

    # лимит «Макс. прыжков до цели» ограничивает именно плечо A→B
    from dataclasses import replace
    off_h1 = find_area_offers(cache, replace(base_cfg, max_hops=1), area_mode="radius", now=NOW)
    ok(all(o.hops <= 1 for o in off_h1) and not [o for o in off_h1 if o.symbol == "Ore"],
       "фильтр max_hops=1 в режиме области отсекает плечо в 2 прыжка")

    # трюм влияет на объём и прибыль: cargo=4 → profit = 4*(400-200) = 800
    off_c4 = find_area_offers(cache, replace(base_cfg, cargo_max_t=4), area_mode="radius", now=NOW)
    ore_c4 = next(o for o in off_c4 if o.symbol == "Ore")
    ok(ore_c4.volume_t == 4 and ore_c4.profit_cr == 800,
       "расчёт прибыли в охвате строго от заданного трюма (4 т × 200 CR = 800 CR)")
    # капитал 150 CR < цены 200 CR — пара Ore отсекается полностью
    off_cap = find_area_offers(cache, replace(base_cfg, capital_cr=150), area_mode="radius", now=NOW)
    ok(not [o for o in off_cap if o.symbol == "Ore"], "нехватка капитала на 1 т отсекает сделку")

    # 4) добыча: фильтры удалённости рынка в ly, прыжках и «только текущая система»
    from app.mining_engine import MiningConfig, evaluate_sites
    sites = [{"system_name": "CurSys", "ring_name": "Cur Ring", "x": 0.0, "y": 0.0, "z": 0.0,
              "distance_ly": 5.0, "target_mineral": "Gold", "signals": []}]
    markets = [
        {"system_name": "CurSys", "station_name": "LocalBuy", "x": 20.0, "y": 0.0, "z": 0.0,
         "sell_price": 1000, "demand": 100, "data_date": FRESH},
        {"system_name": "OtherSys", "station_name": "FarBuy", "x": 100.0, "y": 0.0, "z": 0.0,
         "sell_price": 5000, "demand": 100, "data_date": FRESH},
    ]
    o_any, _ = evaluate_sites(sites, MiningConfig(jump_range_ly=10, max_sell_dist_ly=None),
                              lambda n: "Gold", lambda s: markets)
    ok(len(o_any) == 1 and o_any[0].sell_station_name == "FarBuy",
       "без ограничения добыча выбирает выгодный дальний рынок")
    o_dist, _ = evaluate_sites(sites, MiningConfig(jump_range_ly=10, max_sell_dist_ly=50),
                               lambda n: "Gold", lambda s: markets)
    ok(len(o_dist) == 1 and o_dist[0].sell_station_name == "LocalBuy",
       "ограничение удалённости сбыта 50 ly отсекает дальний рынок в 100 ly")
    o_sys_only, _ = evaluate_sites(
        sites, MiningConfig(jump_range_ly=10, max_sell_dist_ly=500, sell_system_name="cursys"),
        lambda n: "Gold", lambda s: markets)
    ok(len(o_sys_only) == 1 and o_sys_only[0].sell_station_name == "LocalBuy"
       and o_sys_only[0].sell_jumps == 0,
       "выбор «только текущая система» отдаёт сбыт только в текущей системе (0 прыжков)")
    o_both, _ = evaluate_sites(
        sites, MiningConfig(jump_range_ly=10, max_sell_dist_ly=500, max_sell_jumps=3),
        lambda n: "Gold", lambda s: markets)
    ok(len(o_both) == 1 and o_both[0].sell_station_name == "LocalBuy",
       "совместный фильтр: 500 ly проходит, но лимит 3 прыжков отсекает 10 прыжков до FarBuy")

    # 5) journal_tracker: снимок позиции + Loadout (трюм/дальность) + Status (Balance) + Cargo
    from app import journal_tracker
    with tempfile.TemporaryDirectory() as jd:
        log_lines = [
            {"timestamp": "2026-12-27T10:00:00Z", "event": "Loadout", "Ship": "hauler",
             "ShipName": "", "CargoCapacity": 14, "MaxJumpRange": 11.62},
            {"timestamp": "2026-12-27T10:01:00Z", "event": "Docked", "StarSystem": "HIP 97950",
             "StationName": "Sellings Holdings", "MarketID": 3503252736},
        ]
        (Path(jd) / "Journal.2026-12-27T100000.01.log").write_text(
            "\n".join(json.dumps(x) for x in log_lines) + "\n", encoding="utf-8")
        (Path(jd) / "Status.json").write_text(json.dumps(
            {"timestamp": "2026-12-27T10:02:00Z", "Balance": 250000, "LegalState": "Clean"}), encoding="utf-8")
        (Path(jd) / "Cargo.json").write_text(json.dumps({"Count": 3, "Inventory": []}), encoding="utf-8")
        snap = journal_tracker.read_game_snapshot(journal_dir=jd)
        ok(snap and snap["location"]["station"] == "Sellings Holdings"
           and snap["ship"]["cargo_capacity_t"] == 14.0
           and abs(snap["ship"]["max_jump_range_ly"] - 11.62) < 1e-6
           and snap["ship"]["ship_id"] == "hauler"
           and snap["status"]["balance_cr"] == 250000
           and snap["cargo"]["count_t"] == 3.0,
           "read_game_snapshot возвращает точные факты из журнала и JSON файлов игры")

        # UI: полный снимок по кнопке и применение позиции к панели поиска
        os.environ["ED_JOURNAL_DIR"] = jd
        from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton
        app = QApplication.instance() or QApplication([])
        import app.window as wm
        from test_ui_smoke import FakeDataLayer
        from app.data_layer import ShipInfo, StationInfo, SystemInfo
        from app.settings import default_settings

        class PosDL(FakeDataLayer):
            def get_ships(self):
                return [ShipInfo("Adder", "S", 30, 72_000, "t", FRESH),
                        ShipInfo("Hauler", "S", 26, 52_000, "t", FRESH)]

            def get_systems(self):
                return [SystemInfo(2557619442410, "HIP 97950", None, None, None,
                                   "High", FRESH, "t", FRESH),
                        SystemInfo(100, "Sol", None, None, None, "High", FRESH, "t", FRESH)]

            def get_stations(self, system_id64=None):
                def st(sid, name, sid64):
                    return StationInfo(station_id=sid, system_id64=sid64, station_name=name,
                                       station_type="Orbis", pads_large=True, pads_medium=True,
                                       pads_small=True, market_update_time=FRESH, update_time_valid=True,
                                       data_date=FRESH, source="t", verified_at=FRESH)
                if system_id64 in (2557619442410, None):
                    return [st(111, "Hausdorff Holdings", 2557619442410),
                            st(43790, "Sellings Holdings", 2557619442410)]
                return [st(10, "Sol Port", 100)]

            def get_ship_by_journal_id(self, jid):
                return self.get_ships()[1] if (jid or "").lower() == "hauler" else None

            def get_market_rows(self, system_id64=None, liquid_only=False):
                return []

        orig_info = QMessageBox.information
        QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
        orig_save = wm.save_settings
        wm.save_settings = lambda s, path=None: None
        win = wm.MainWindow(PosDL(), default_settings(), None)
        try:
            # Авто-заполнение позиции уже сработало при старте окна из временного журнала
            ok(win.system_combo.currentText() == "HIP 97950",
               "при старте поле системы само заполнилось позицией из журнала")
            win.search_pos_now_btn.click()
            ok(win.station_combo.currentText() == "Sellings Holdings"
               and win.station_combo.currentData() == 43790,
               "после «Позиции из игры» выбрана фактическая станция Sellings Holdings (не старая)")
            ok(win.mode_combo.currentData() == "from_station"
               or win.station_combo.currentData() == 43790,
               "станция игрока задана в поиске")
            ok(win.ship_combo.currentText() == "Hauler",
               "корабль Hauler подтянут из события Loadout по коду 'hauler'")
            ok(win.search_cargo_spin.value() == 14 and win.mining_cargo_spin.value() == 14.0,
               "трюм с модулями 14 т подставлен и в поиск, и в добычу (не базовые 26)")
            ok(win.capital_edit.text() == "250000",
               "капитал в поиске подставлен из Balance Status.json (250000)")
            ok(abs(win._settings.jump_range_ly - 11.62) < 1e-6,
               "дальность прыжка 11.62 ly подставлена из MaxJumpRange в настройки")

            # ручной выбор станции в station_combo переключает схему на «от станции»
            win.mode_combo.setCurrentIndex(win.mode_combo.findData("loops"))
            idx_h = win.station_combo.findText("Hausdorff Holdings")
            win.station_combo.setCurrentIndex(idx_h)
            ok(win.mode_combo.currentData() == "from_station",
               "ручной выбор «Станции игрока» переключает поиск на режим «от станции»")

            # колонка маржи в таблице v2 есть на индексе 5
            hdr5 = win.region_table.horizontalHeaderItem(5)
            ok(hdr5 is not None and "Маржа, %" in hdr5.text(),
               "в таблице «От текущей точки» присутствует колонка «Маржа, %»")

            # добыча: параметры ly и «текущая система» читаются в MiningConfig из UI
            win.mining_anchor_combo.setCurrentText("HIP 97950")
            win.mining_sell_dist_spin.setValue(45)
            win.mining_max_jumps_spin.setValue(2)
            win.mining_sell_scope_combo.setCurrentIndex(1)
            mcfg = win._mining_config_from_ui()
            ok(mcfg.max_sell_dist_ly == 45.0 and mcfg.max_sell_jumps == 2
               and mcfg.sell_system_name == "HIP 97950",
               "параметры добычи (45 ly, 2 пр., только текущая система) передаются в модель расчёта")

            # вкладка «Помощь»: наличие, разделы, фильтр поиска
            ok(win.tabs.count() == 8 and win.tabs.tabText(7) == "Помощь",
               "в приложении есть вкладка «Помощь» в конце (всего 8 вкладок)")
            total_topics = win.help_list.count()
            ok(total_topics >= 10, "в помощи %d подробных разделов" % total_topics)
            win.help_filter_edit.setText("трюм с модулями")
            ok(0 < win.help_list.count() < total_topics
               and "трюм" in win.help_browser.toPlainText().lower(),
               "поиск по справке фильтрует разделы и показывает текст выбранной темы")
            win.help_filter_edit.setText("")
            ok(win.help_list.count() == total_topics, "очистка поиска возвращает все темы помощи")

            # все кнопки окна имеют непустой тултип; Sol-кнопки экономики больше нет
            buttons = win.findChildren(QPushButton)
            no_tip = [b.text() for b in buttons if not (b.toolTip() or "").strip()]
            ok(not no_tip, "у всех %d кнопок окна есть описание при наведении: без тултипа %s" % (len(buttons), no_tip))
            ok(not any(b.text() == "Синхронизировать экономику (Sol)" for b in buttons),
               "кнопка «Синхронизировать экономику (Sol)» убрана из приложения")
        finally:
            wm.save_settings = orig_save
            QMessageBox.information = orig_info
            win.close()
            os.environ.pop("ED_JOURNAL_DIR", None)

    print("OK test_area_position_help: %d checks" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
