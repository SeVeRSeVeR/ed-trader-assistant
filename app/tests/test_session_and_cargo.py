"""Тесты пакета улучшений: калибровка времени по журналу, факт заработка сессии,
сбыт фактического груза из Cargo.json, топливо/цель навигатора из Status.json,
чёрные рынки из журнала, автопересчёт и память ширин, атомарный settings.json.
Без сети."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "app" / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "app" / "tests"))


def _ev(ts, event, **kw):
    d = {"timestamp": ts, "event": event}
    d.update(kw)
    return json.dumps(d, ensure_ascii=False)


def main() -> int:
    checks = 0

    def ok(cond, msg):
        nonlocal checks
        assert cond, "FAIL: %s" % msg
        checks += 1

    from app import game_session as gs

    # Журнал синтетической сессии: 3 чистых цикла (4 мин док, 5 мин перелёт),
    # 1 простой 2,5 ч (должен быть отброшен), 2 сделки MarketSell (одна без AvgPricePaid),
    # 1 задание Reward=5000, FSDJump нет (t_jump не должен обновляться).
    lines = []
    base_h, base_m = 12, 0
    for cyc in range(3):
        s = base_h * 60 + base_m
        u = s + 4
        d = u + 5
        fmt = lambda mins: "2026-12-27T%02d:%02d:00Z" % (mins // 60, mins % 60)
        lines += [
            _ev(fmt(s), "Docked", StarSystem="Cur", StationName="A", StationServices=["dock"]),
            _ev(fmt(u), "Undocked", StarSystem="Cur"),
            _ev(fmt(d), "Docked", StarSystem="Cur", StationName="B", StationServices=["dock"]),
        ]
        base_m += 12
    lines += [
        _ev("2026-12-27T14:00:00Z", "Docked", StarSystem="Cur", StationName="C",
            StationServices=["dock", "blackmarket"]),
        _ev("2026-12-27T16:30:00Z", "Undocked", StarSystem="Cur"),  # 150 мин — отсекается
        _ev("2026-12-27T16:31:00Z", "MarketBuy", Type="gold", Type_Localised="Золото",
            Count=8, BuyPrice=1200, TotalCost=9600),
        _ev("2026-12-27T16:35:00Z", "MarketSell", Type="gold", Type_Localised="Золото",
            Count=3, SellPrice=1400, TotalSale=4200, AvgPricePaid=1200),
        _ev("2026-12-27T16:36:00Z", "MarketSell", Type="gold", Type_Localised="Золото",
            Count=2, SellPrice=100, TotalSale=200),  # без AvgPricePaid
        _ev("2026-12-27T16:40:00Z", "MissionCompleted", Reward=5000, Name="x"),
    ]
    with tempfile.TemporaryDirectory() as td:
        jd = Path(td)
        (jd / "Journal.2026-12-27T120000.01.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (jd / "Cargo.json").write_text(json.dumps(
            {"timestamp": "2026-12-27T16:32:00Z", "Count": 8,
             "Inventory": [{"Name": "gold", "Name_Localised": "Золото", "Count": 8}]}), encoding="utf-8")
        (jd / "Status.json").write_text(json.dumps(
            {"timestamp": "2026-12-27T16:33:00Z", "Balance": 77777, "LegalState": "Clean",
             "Fuel": {"FuelMain": 3.5, "FuelReservoir": 0.25},
             "Destination": {"System": 2557619442410, "Body": 2, "Name": "Dest Point"}}), encoding="utf-8")

        # 1) калибровка
        evs = gs.read_session_events(journal_dir=jd)
        ok(len(evs["events"]) > 5 and evs["file"].endswith(".log"), "чтение событий сессии из новейшего файла")
        cal = gs.compute_time_calibration(evs["events"])
        ok(cal["t_dock_min"]["value"] == 4.0 and cal["t_dock_min"]["n"] == 3,
           "t_dock_min: медиана 4.0 по 3 замерам, простой 150 мин отсечён: %s" % cal["t_dock_min"])
        ok(cal["t_intra_min"]["value"] == 5.0 and cal["t_intra_min"]["n"] == 3,
           "t_intra_min: медиана 5.0 по 3 замерам без FSDJump: %s" % cal["t_intra_min"])
        ok(cal["t_jump_min"]["value"] is None and cal["t_jump_min"]["n"] == 0,
           "при отсутствии FSDJump t_jump_min = None (не подменяется шумом)")

        # 2) факт заработка сессии
        prof = gs.compute_session_profit(evs["events"], evs["file"])
        # сделка 1: 4200 - 1200*3 = 600; сделка 2 без AvgPricePaid в прибыль не входит
        ok(prof["trade_profit_cr"] == 600 and prof["no_cost_n"] == 1
           and prof["missions_cr"] == 5000 and prof["trades_n"] == 2
           and abs(prof["trade_revenue_cr"] - 4400) < 1,
           "факт прибыли сделки = TotalSale − AvgPricePaid×Count; награды и выручка точные: %s" % prof)

        # 3) Cargo, цены закупки, Status extras, чёрный рынок
        inv = gs.read_cargo_inventory(journal_dir=jd)
        ok(inv["found"] and len(inv["items"]) == 1 and inv["items"][0]["count_t"] == 8
           and inv["items"][0]["token"] == "gold", "Cargo.json: найдено 8 т золота с токеном gold")
        last_buys = gs.read_last_buy_prices(journal_dir=jd)
        ok(last_buys.get("gold", {}).get("buy_price") == 1200, "последняя закупка gold = 1200 из MarketBuy")
        stx = gs.read_player_status_extras(journal_dir=jd)
        ok(stx["fuel_main_t"] == 3.5 and stx["fuel_reserve_t"] == 0.25
           and stx["dest_system_id64"] == 2557619442410 and stx["dest_name"] == "Dest Point",
           "Status.json: топливо и цель навигатора прочитаны точно")
        bms = gs.read_blackmarket_stations(journal_dir=jd)
        ok("a" not in bms and len(bms) == 1
           and next(iter(bms.values()))["name"] == "C",
           "чёрный рынок найден только на станции C с услугой blackmarket")

        # 4) движок сбыта груза: объём по товару и спросу (не весь трюм), дистанции/лимиты
        from app.trade_engine import TradeConfig
        markets = [
            {"system_name": "Cur", "station_name": "LocalBuy", "x": 0.0, "y": 0.0, "z": 0.0,
             "station_id": 11, "system_id64": 100, "sell_price": 1400, "demand": 5,
             "data_date": "2026-12-27T16:00:00Z"},
            {"system_name": "Far", "station_name": "FarBuy", "x": 30.0, "y": 0.0, "z": 0.0,
             "station_id": 22, "system_id64": 200, "sell_price": 1500, "demand": 100,
             "data_date": "2026-12-27T16:00:00Z"},
        ]
        tcfg = TradeConfig(ship_name="Hauler", cargo_max_t=10, pad_size="S", capital_cr=100_000,
                           t_jump_min=4, t_intra_min=3, t_dock_min=3, jump_range_ly=15.0,
                           max_price_age_h=None)
        offers, dmap = gs.evaluate_cargo_offers(
            inv["items"], last_buys, lambda tok, ru: "Gold",
            lambda s: markets, (0.0, 0.0, 0.0), "Cur", 100, tcfg, max_radius_ly=20.0, now=datetime(2026, 12, 27, 17, 0, tzinfo=timezone.utc))
        ok(len(offers) == 1 and offers[0].volume_t == 5 and offers[0].source == "cargo_sell"
           and offers[0].profit_cr == 5 * (1400 - 1200) and offers[0].hops == 0,
           "сбыт груза: дальний 30 ly отсечён радиусом 20, продано min(8 т в трюме, спрос 5 т)=5 т, прибыль от закупки 1200")
        dinfo = dmap[(offers[0].sell_station_id, offers[0].symbol)]
        ok(dinfo["cargo_t"] == 8 and dinfo["sell_p"] == 1400 and dinfo["buy_paid"] == 1200,
           "details хранит точные цены закупки/сбыта и тонны товара в трюме")
        off_nc, _ = gs.evaluate_cargo_offers(
            inv["items"], {}, lambda tok, ru: "Gold", lambda s: markets,
            (0.0, 0.0, 0.0), "Cur", 100, tcfg, now=datetime(2026, 12, 27, 17, 0, tzinfo=timezone.utc))
        ok(all(o.source == "cargo_sell_nocost" and o.margin_pct == 0.0 for o in off_nc),
           "без цены закупки ставится честный тип cargo_sell_nocost (margin_pct=0)")

    # Маппинг токенов на реальной ed.db
    from app.data_layer import DataLayer
    dl = DataLayer()
    try:
        ok(dl.commodity_symbol_for_token("lepidolite") == "Lepidolite",
           "маппинг токена журнала 'lepidolite' -> symbol 'Lepidolite'")
        ok(dl.commodity_symbol_for_token(None, "Лепидолит") == "Lepidolite",
           "маппинг по русскому названию 'Лепидолит' через словарь -> 'Lepidolite'")
    finally:
        dl.close()

    # UI-прогон новых кнопок, автопересчёта, layout и текста деталей
    from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QDialog
    app = QApplication.instance() or QApplication([])
    import app.window as wm
    from test_ui_smoke import FakeDataLayer
    from app.data_layer import ShipInfo, StationInfo, SystemInfo
    from app.settings import default_settings, save_settings, load_settings

    class NewDL(FakeDataLayer):
        def __init__(self):
            super().__init__()
            self.sell_calls = []

        def get_ships(self):
            return [ShipInfo("Adder", "S", 30, 72_000, "t", "2026-12-27"),
                    ShipInfo("Hauler", "S", 26, 52_000, "t", "2026-12-27")]

        def get_systems(self):
            return [SystemInfo(100, "Cur", 0.0, 0.0, 0.0, "High", "2026-12-27", "t", "2026-12-27"),
                    SystemInfo(2557619442410, "TargetSys", 10.0, 0.0, 0.0, "High", "2026-12-27", "t", "2026-12-27")]

        def get_stations(self, system_id64=None):
            def st(sid, name, sid64):
                return StationInfo(station_id=sid, system_id64=sid64, station_name=name,
                                   station_type="Orbis", pads_large=True, pads_medium=True,
                                   pads_small=True, market_update_time="2026-12-27T16:00:00Z",
                                   update_time_valid=True, data_date="2026-12-27T16:00:00Z",
                                   source="t", verified_at="2026-12-27")
            return [st(10, "Cur Port", 100), st(11, "LocalBuy", 100)]

        def sell_markets_for_symbol(self, symbol):
            self.sell_calls.append(symbol)
            return markets

    with tempfile.TemporaryDirectory() as td2:
        jd2 = Path(td2)
        # повторно положим сессию/груз/статус с целью навигатора на систему TargetSys (id64=2557619442410 — но в DL TargetSys id64=255... подставим 2557619442410 как есть или поправим DL)
        (jd2 / "Journal.2026-12-27T120000.01.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (jd2 / "Cargo.json").write_text(json.dumps(
            {"timestamp": "2026-12-27T16:32:00Z", "Count": 8,
             "Inventory": [{"Name": "gold", "Name_Localised": "Золото", "Count": 8}]}), encoding="utf-8")
        (jd2 / "Status.json").write_text(json.dumps(
            {"timestamp": "2026-12-27T16:33:00Z", "Balance": 77777, "LegalState": "Clean",
             "Fuel": {"FuelMain": 3.5, "FuelReservoir": 0.25},
             "Destination": {"System": 2557619442410, "Name": "Dest Point"}}), encoding="utf-8")
        os.environ["ED_JOURNAL_DIR"] = str(jd2)
        orig_info = QMessageBox.information
        QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
        orig_txt = wm._show_text_dialog
        shown_texts = []
        wm._show_text_dialog = staticmethod(lambda parent, title, text: shown_texts.append((title, text)))
        orig_save = wm.save_settings
        wm.save_settings = lambda s, path=None: None
        orig_exec = QDialog.exec
        QDialog.exec = lambda self: 0

        # В DL для проверки цели навигатора используем id64=2557619442410
        class NavDL(NewDL):
            def get_systems(self):
                return [SystemInfo(100, "Cur", 0.0, 0.0, 0.0, "High", "2026-12-27", "t", "2026-12-27"),
                        SystemInfo(2557619442410, "TargetSys", 10.0, 0.0, 0.0, "High", "2026-12-27", "t", "2026-12-27")]

        win = wm.MainWindow(NavDL(), default_settings(), None)
        try:
            # калибровка времени из журнала: t_dock -> 4.0, t_intra -> 5.0, t_jump остаётся прежним (15-й дефолт? s.t_jump_min=4.0)
            old_tj = win._settings.t_jump_min
            win.calib_time_btn.click()
            app.processEvents()
            ok(abs(win._settings.t_dock_min - 4.0) < 1e-6 and abs(win._settings.t_intra_min - 5.0) < 1e-6,
               "кнопка калибровки подставила медианы 4 и 5 мин в настройки сессии")
            ok(abs(win._settings.t_jump_min - old_tj) < 1e-6,
               "t_jump без замеров FSDJump не изменился")
            ok(shown_texts and "Калибровка" in shown_texts[-1][0] or "Калибровка" in str(shown_texts[-1]),
               "окно отчёта калибровки выведено через диалог текста")

            # факт заработка сессии
            shown_texts.clear()
            win.session_profit_btn.click()
            ok(shown_texts and "фактический торговый результат" in shown_texts[-1][1],
               "кнопка факта сессии выводит отчёт с расчётом торгового результата")

            # индикатор Status.json и якорь по цели навигатора
            ok("3.5" in win.game_fuel_label.text() and "Dest Point" in win.game_fuel_label.text(),
               "индикатор Status.json показывает топливо и цель навигатора: %s" % win.game_fuel_label.text())
            win._anchor_from_nav_dest()
            ok(win.region_anchor_combo.currentText() == "TargetSys",
               "кнопка «Якорь = цель навигатора» ставит систему по точному id64 из Destination")

            # сбыт груза из Cargo.json (реальный DL метод маппинга символа подменим лямбдой на DL)
            win._data.commodity_symbol_for_token = lambda tok, ru=None: "Gold"
            win.cargo_sell_btn.click()
            ok(len(win._offers) >= 1 and all(str(o.source).startswith("cargo_sell") for o in win._offers),
               "кнопка «Продать груз из трюма» заполнила таблицу строками сбыта груза")
            o0 = win._offers[0]
            cd = win._cargo_detail_map[(o0.sell_station_id, o0.symbol)]
            dtext = win._offer_details_text(o0, {"cargo_detail": cd,
                                                "status_footer": win._status_footer_text(o0.sell_station_name)})
            footer = win._status_footer_text("LocalBuy")
            ok("Cargo.json" in dtext and "чёрный" in dtext.lower() and "permits" in dtext
               and "в данных программы их нет" in dtext
               and "community-справочник: https://inara.cz/elite/logbook/78774/" in dtext
               and "данные сообщества, могут устаревать" in dtext,
               "детали сбыта груза и честный блок статуса/пермитов/чёрного рынка "
               "сформированы (атрибуция источника — вердикт 03 §7.2 правка 3)")
            ok("GAPS ED-26" not in footer and "Community" not in footer
               and "EDSM sphere-systems" not in footer,
               "в футере статуса нет старых запрещённых формулировок "
               "(GAPS ED-26/Community/EDSM sphere-systems)")
            # двойной клик путь (_open_details) не падает (exec подменён)
            win._open_details(0)

            # ширины таблиц и размер окна сохраняются и восстанавливаются
            win.results_table.setColumnWidth(2, 214)
            s_layout = win._settings
            win._collect_layout_to_settings()
            win._save_layout_silent()
            # проверим прямо через отдельный settings round-trip во временный путь
            sp = jd2 / "roundtrip.json"
            s_rt = default_settings()
            s_rt.table_widths = s_layout.table_widths
            s_rt.window_width = 1333
            save_settings(s_rt, path=sp)
            s_loaded, warns = load_settings(path=sp)
            ok(s_loaded.table_widths.get("results_table", {}).get("2") == 214
               and s_loaded.window_width == 1333 and not (jd2 / "roundtrip.json.tmp").exists(),
               "атомарное сохранение и загрузка table_widths/window_width без остатка .tmp")

            # память ширин в новом окне из сохранённых настроек
            s2 = default_settings()
            s2.layout_version = 2
            s2.table_widths = {"results_table": {"2": 214}}
            win2 = wm.MainWindow(FakeDataLayer(), s2, None)
            try:
                ok(win2.results_table.columnWidth(2) == 214,
                   "новое окно восстанавливает сохранённую ширину колонки 2 = 214")
            finally:
                win2.close()
            # а старый слепок layout_version=0 разово игнорируется (миграция на новые дефолты)
            s_old = default_settings()
            s_old.layout_version = 0
            s_old.table_widths = {"results_table": {"2": 55}}
            win3 = wm.MainWindow(FakeDataLayer(), s_old, None)
            try:
                ok(win3.results_table.columnWidth(2) != 55 and win3._settings.layout_version == 2,
                   "старый слепок ширин (layout_version=0) разово заменяется выверенными дефолтами")
            finally:
                win3.close()

            # дождаться завершения фоновых воркеров поиска, запущенных после калибровки
            import time as _time
            t_wait = _time.time() + 5
            while (win._search_running or win._region_running) and _time.time() < t_wait:
                app.processEvents()
                _time.sleep(0.03)
            app.processEvents()

            # автопересчёт добычи БЕЗ сети при смене трюма (по уже загруженным сканам)
            win._mining_last_sites = [{"system_name": "S", "ring_name": "R", "x": 0.0, "y": 0.0, "z": 0.0,
                                       "distance_ly": 0.0, "target_mineral": "Gold", "signals": []}]
            win._mining_symbol_lookup = lambda n: "Gold"
            win._mining_market_lookup = lambda s: markets
            from app.mining_engine import evaluate_sites as _ev_s, MiningConfig as _MC
            offers0, _ = _ev_s(win._mining_last_sites, _MC(cargo_max_t=10), win._mining_symbol_lookup, win._mining_market_lookup)
            win._mining_offers = offers0
            win._populate_mining_results()
            win.tabs.setCurrentWidget(win.mining_tab)
            orig_fm = wm.sync_service.fetch_mining_data
            called_net = []
            wm.sync_service.fetch_mining_data = lambda *a, **k: called_net.append(1) or {"status": "error"}
            try:
                win.mining_cargo_spin.setValue(20.0)
                ok(win._recalc_timer.isActive(), "изменение трюма на панели запускает дебаунс-автопересчёт")
                win._recalc_timer.stop()
                win._auto_rerun_filtered()
                ok(not called_net and win._mining_offers and abs(win._mining_offers[0].volume_t - 20.0) < 1e-6,
                   "автопересчёт добычи прошёл по загруженным сканам с новым трюмом 20 т и БЕЗ обращения к сети")
            finally:
                wm.sync_service.fetch_mining_data = orig_fm

            # вариант A: переключатель режима показывает ровно одну панель и запоминает режим
            win.search_mode_region_rb.setChecked(True)
            win._apply_search_ui_mode_visibility()
            ok(not win.grp_region_group.isHidden() and win.filters_group.isHidden()
               and win._settings.search_ui_mode == "region",
               "вариант A: в режиме region видна только панель «От текущей точки», панель системы скрыта")
            win.search_mode_v1_rb.setChecked(True)
            win._apply_search_ui_mode_visibility()
            ok(win.grp_region_group.isHidden() and not win.filters_group.isHidden()
               and win._settings.search_ui_mode == "system",
               "вариант A: в режиме system видна только панель текущей системы, панель региона скрыта")
            win.resize(1100, 600)
            app.processEvents()
            ok(win.minimumHeight() < 620,
               "вариант A: минимальная высота окна снижена (получено %d px < 620, было 796)" % win.minimumHeight())
            win.tabs.setCurrentWidget(win.settings_tab)
            win.tabs.setCurrentWidget(win.search_tab)

            # у всех кнопок (включая новые) непустые тултипы
            missing = [b.text() for b in win.findChildren(QPushButton) if not (b.toolTip() or "").strip()]
            ok(not missing, "все кнопки с новыми функциями имеют тултипы: без тултипа %s" % missing)
        finally:
            wm.save_settings = orig_save
            wm._show_text_dialog = orig_txt
            QMessageBox.information = orig_info
            QDialog.exec = orig_exec
            win.close()
            os.environ.pop("ED_JOURNAL_DIR", None)

    print("OK test_session_and_cargo: %d checks" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
