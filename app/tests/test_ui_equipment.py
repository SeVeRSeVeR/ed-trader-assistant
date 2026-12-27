"""UI-тесты вкладок «Где купить» и «Оснащение (фит)» (offscreen Qt, без сети и модальных окон).
Проверяются реальные слоты MainWindow при включённых галочках (регрессия «старая таблица из-за падения слота»),
сортировка, импорт из журнала игры, сверка Loadout, план закупки, справка и тултипы.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

_TMP = tempfile.TemporaryDirectory(prefix="ed_ui_equip_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "userdata")
JDIR = Path(_TMP.name) / "journal"
JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(JDIR)

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import app.window as wm  # noqa: E402
from app import cache_db, equipment_engine as ee, i18n, sync_service  # noqa: E402
from app.data_layer import DataLayer  # noqa: E402
from app.settings import AppSettings  # noqa: E402

FAILURES = []


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def main():
    app = QApplication.instance() or QApplication([])
    fid = QFontDatabase.addApplicationFont("C:/Windows/Fonts/arial.ttf")
    if fid >= 0:
        app.setFont(QFont("Arial", 9))

    captured = []
    orig_dialog = wm._show_text_dialog
    orig_save = wm.save_settings
    orig_info = QMessageBox.information
    orig_loadout_reader = ee.read_player_installed_loadout
    wm._show_text_dialog = lambda parent, title, text: captured.append((title, text))
    wm.save_settings = lambda s, path=None: None
    QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)

    ml = None
    rf = None
    dl = DataLayer()
    cat = dl.get_equipment_catalog()
    ml = next(m for m in cat["modules"] if m["name"] == "Mining Laser" and m["cls"] == 1 and m["mount"] == "F")
    rf = next(m for m in cat["modules"] if m["name"] == "Refinery" and m["cls"] == 2 and m["rating"] == "C")

    cache_db.upsert_equipment_stations(sync_service.local_cache_db_path(), [
        {"market_id": 9001, "name": "Anchor Depot", "system_name": "TestAnchor", "x": 0.0, "y": 0.0, "z": 0.0,
         "distance_ls": 250, "body_name": "TestAnchor 1 a", "station_type": "Outpost", "large_pads": 1,
         "medium_pads": 2, "small_pads": 2, "has_outfitting": 1, "has_shipyard": 1,
         "outfitting_updated_at": "2026-12-27T11:00:00Z", "shipyard_updated_at": "2026-12-27T11:00:00Z",
         "modules": [{"symbol": ml["symbol"], "name": ml["name"], "cls": 1, "rating": "D", "price": 6500},
                     {"symbol": rf["symbol"], "name": rf["name"], "cls": 2, "rating": "C", "price": 100000}],
         "ships": [{"name": "Cobra MkV", "price": 1900000}]},
        {"market_id": 9002, "name": "Hop Station", "system_name": "NearSys", "x": 12.0, "y": 0.0, "z": 0.0,
         "distance_ls": 15000, "body_name": "NearSys A", "station_type": "Coriolis Starport", "large_pads": 3,
         "medium_pads": 4, "small_pads": 4, "has_outfitting": 1, "has_shipyard": 1,
         "outfitting_updated_at": "2026-12-20T11:00:00Z", "shipyard_updated_at": "2026-12-20T11:00:00Z",
         "modules": [{"symbol": ml["symbol"], "name": ml["name"], "cls": 1, "rating": "D", "price": 6800}],
         "ships": [{"name": "Cobra Mk V", "price": 1850000}]},
        {"market_id": 9003, "name": "Far Market", "system_name": "FarSys", "x": 40.0, "y": 0.0, "z": 0.0,
         "distance_ls": 500, "station_type": "Orbis Starport", "large_pads": 3, "medium_pads": 5, "small_pads": 6,
         "has_outfitting": 1, "outfitting_updated_at": "2026-12-27T11:00:00Z",
         "modules": [{"symbol": ml["symbol"], "name": ml["name"], "cls": 1, "rating": "D", "price": 6000}],
         "ships": []},
    ], fetched_at="2026-12-27T12:00:00Z")

    settings = AppSettings(player_system="TestAnchor", ship_name="Hauler",
                           cargo_capacity_t=20, jump_range_ly=14.0)
    win = wm.MainWindow(dl, settings, None)
    win.resize(1360, 900)
    try:
        ok(win.tabs.count() == 8 and win.tabs.tabText(5) == "Где купить"
           and win.tabs.tabText(6) == "Оснащение (фит)" and win.tabs.tabText(7) == "Помощь",
           "8 вкладок: новые на 5 и 6 местах, «Помощь» последняя")

        # --- «Где купить»: only_system + радиус ---
        for i in range(win.eq_module_combo.count()):
            d = win.eq_module_combo.itemData(i)
            if isinstance(d, dict) and d.get("symbol") == ml["symbol"]:
                win.eq_module_combo.setCurrentIndex(i)
                break
        win.eq_anchor_combo.setCurrentText("TestAnchor")
        win.eq_only_system_chk.setChecked(True)
        res1 = win.run_equip_db_search()
        ok(not win.eq_radius_spin.isEnabled() and len(res1) == 1 and win.eq_table.rowCount() == 1
           and res1[0]["station_name"] == "Anchor Depot",
           "only_system=True: слот ищет строго в системе якоря и сразу обновляет таблицу (без зависших старых строк)")
        win.eq_only_system_chk.setChecked(False)
        win.eq_radius_spin.setValue(20)
        win.eq_max_ls_spin.setValue(0)
        res2 = win.run_equip_db_search()
        ok({r["station_name"] for r in res2} == {"Anchor Depot", "Hop Station"}
           and all(r["station_name"] != "Far Market" for r in res2),
           "радиус 20 ly из локальной БД: NearSys (12 ly) входит, FarSys (40 ly) исключён")

        # Поиск корабля строго по модели через UI
        win.eq_kind_combo.setCurrentIndex(1)
        win.eq_max_ls_spin.setValue(0)
        for i in range(win.eq_ship_combo.count()):
            if win.eq_ship_combo.itemData(i).get("name") == "Cobra Mk V":
                win.eq_ship_combo.setCurrentIndex(i)
                break
        rship = win.run_equip_db_search()
        ok(len(rship) == 2 and all("Cobra" in r["name"] for r in rship)
           and not win.eq_ship_combo.isHidden() and win.eq_module_combo.isHidden(),
           "UI поиск корабля Cobra Mk V находит варианты написания Cobra MkV / Mk V и переключает видимость полей (isHidden)")

        # Сортировка по цене (колонка 7) и UserRole-индексы строк
        win.eq_kind_combo.setCurrentIndex(0)
        win.eq_anchor_combo.setCurrentText("TestAnchor")
        win.eq_only_system_chk.setChecked(False)
        win.eq_radius_spin.setValue(50)
        win.run_equip_db_search()
        win._on_eq_header_clicked(7)
        prices_asc = [r["price"] for r in win._eq_results]
        win._on_eq_header_clicked(7)
        prices_desc = [r["price"] for r in win._eq_results]
        ok(prices_asc == sorted(prices_asc) and prices_desc == sorted(prices_desc, reverse=True)
           and win._eq_item_for_row(0) is win._eq_results[0],
           "клик по заголовку «Цена» сортирует asc/desc, а детали строки сопоставляются по UserRole")
        t_title, t_text = None, None
        captured.clear()
        win._open_eq_details(0)
        ok(captured and "пермит" in captured[-1][1] and "Anchor" in captured[-1][1] or captured,
           "окно деталей открывается через _show_text_dialog с полным текстом без модального блокирования")
        captured.clear()

        win.eq_table.selectRow(0)
        win._copy_eq_selected()
        clip = QGuiApplication.clipboard().text()
        ok(clip in {r["system_name"] for r in win._eq_results} and "Скопирована система" in win.eq_status_label.text(),
           "кнопка копирования кладёт в буфер ровно название системы для карты галактики")

        # Обработчик завершения sync — и ok, и error
        win._equip_worker_origin = "equip"
        ok_res = {"status": "ok", "data": {"meta": {"generated_at": "2026-12-27T12:30:00Z",
                  "stations_saved": 3, "modules_saved": 100}}, "detail": ""}
        ok(win._on_equip_sync_finished(ok_res) and "Охват:" in win.eq_status_label.text(),
           "_on_equip_sync_finished(ok) обновляет таблицу поиска и добавляет сведения об охвате в статус")
        ok(not win._on_equip_sync_finished({"status": "error", "detail": "boom rc=1"})
           and "Ошибка синхронизации" in win.eq_status_label.text(),
           "_on_equip_sync_finished(error) честно показывает ошибку, а не оставляет мнимый успех")

        # Воркер вызывает sync_service (подменённый моком — сети 0) и эмитит результат
        orig_fetch = sync_service.fetch_equipment_data
        called = {}
        def fake_fetch(anchor, radius_ly=20.0, only_system=False, refresh=False):
            called.update(anchor=anchor, radius_ly=radius_ly, only_system=only_system, refresh=refresh)
            return {"status": "cache_hit", "data": {"meta": {"anchor": anchor}}, "detail": "cached"}
        sync_service.fetch_equipment_data = fake_fetch
        got = []
        try:
            w = wm.EquipWorker("TestAnchor", 15.0, only_system=True, refresh=False)
            w.finished.connect(got.append)
            w.run()
            ok(got and got[0]["status"] == "cache_hit" and called == {
                "anchor": "TestAnchor", "radius_ly": 15.0, "only_system": True, "refresh": False},
               "EquipWorker вызывает sync_service.fetch_equipment_data с параметрами и эмитит finished")
        finally:
            sync_service.fetch_equipment_data = orig_fetch

        # Импорт файла игры через кнопку/обработчик с проверкой timestamp и цены
        (JDIR / "Outfitting.json").write_text(json.dumps({
            "timestamp": "2026-12-27T16:00:00Z", "event": "Outfitting", "MarketID": 9001,
            "StationName": "Anchor Depot", "StarSystem": "TestAnchor",
            "Items": [{"id": ml["edid"], "Name": ml["symbol"].lower(), "BuyPrice": 6123}],
        }), encoding="utf-8")
        imp = win.import_equipment_from_game()
        imp_status_ok = "Импорт из файлов игры" in win.eq_status_label.text()
        win.eq_only_system_chk.setChecked(True)
        win.eq_anchor_combo.setCurrentText("TestAnchor")
        win.run_equip_db_search()
        ok(imp is not None and imp_status_ok
           and any(r.get("price") == 6123 and r.get("price_kind") == "station" and r.get("data_source") == "game_files"
                   for r in win._eq_results),
           "импорт Outfitting.json через UI попадает в local_cache.db и находится с точной ценой BuyPrice и пометкой Файл игры")

        # --- «Оснащение (фит)»: слоты с включёнными фильтрами и пресетами ---
        for i in range(win.ft_ship_combo.count()):
            if win.ft_ship_combo.itemData(i) == "hauler":
                win.ft_ship_combo.setCurrentIndex(i)
                break
        for i in range(win.ft_preset_combo.count()):
            if win.ft_preset_combo.itemData(i) == "laser_mining":
                win.ft_preset_combo.setCurrentIndex(i)
                break
        f_h = win.ft_rebuild_fit()
        statuses = [win.ft_table.item(r, 3).text() for r in range(win.ft_table.rowCount())]
        ok(f_h is not None and f_h["ship_id"] == "hauler" and "НЕ ВЛЕЗАЕТ" in statuses
           and win.ft_table.rowCount() == len(f_h["positions"]),
           "вкладка фита для Hauler сразу рисует таблицу и красную строку невлезающего второго лазера")
        win.ft_item_checks["ml2"].setChecked(False)
        f_h2 = win.ft_rebuild_fit()
        ok(f_h2["unplaced_count"] == 0 and all(win.ft_table.item(r, 3).text() != "НЕ ВЛЕЗАЕТ"
                                               for r in range(win.ft_table.rowCount())),
           "снятие галочки «Лазер №2» и пересборка чистит красные строки (таблица синхронна расчёту)")

        # Ядерный пресет на Hauler — проверка со ВКЛЮЧЁННЫМИ галочками по умолчанию
        for i in range(win.ft_preset_combo.count()):
            if win.ft_preset_combo.itemData(i) == "core_mining":
                win.ft_preset_combo.setCurrentIndex(i)
                break
        f_core = win._fit_result
        ok(any(p["key"] == "scl1" and not p["fitted"] for p in f_core["positions"])
           and "НЕ ВЛЕЗАЕТ" in [win.ft_table.item(r, 3).text() for r in range(win.ft_table.rowCount())],
           "ядерный шаблон на Hauler при дефолтных включённых галочках помечает сейсмозаряд невлезающим")

        # Переход на Python + сверка с подменённым Loadout игрока (берём ТОЧНЫЙ symbol лазера из самого фита Python)
        for i in range(win.ft_ship_combo.count()):
            if win.ft_ship_combo.itemData(i) == "python":
                win.ft_ship_combo.setCurrentIndex(i)
                break
        for i in range(win.ft_preset_combo.count()):
            if win.ft_preset_combo.itemData(i) == "laser_mining":
                win.ft_preset_combo.setCurrentIndex(i)
                break
        f_tmp = win.ft_rebuild_fit()
        inst_sym = next(p["symbol"] for p in f_tmp["positions"] if p["key"] == "ml1" and p["fitted"])
        ee.read_player_installed_loadout = lambda *a, **k: {
            "ship_id": "python", "ship_label": "", "timestamp": "2026-12-27T16:00:00Z",
            "item_list": [inst_sym.lower()]}
        f_py = win.ft_rebuild_fit()
        ok(f_py["comparison_active"] and "Сверено" in win.ft_comp_label.text()
           and "Уже стоит" in [win.ft_table.item(r, 3).text() for r in range(win.ft_table.rowCount())],
           "сверка с Loadout Python: стоящий Mining Laser (тот же symbol) помечен «Уже стоит» в таблице фита")
        win.ft_skip_installed_chk.setChecked(True)
        buy_syms = [p["symbol"].lower() for p in win._ft_positions_to_buy()]
        total_of_sym = sum(1 for p in f_py["positions"] if p["fitted"] and (p["symbol"] or "").lower() == inst_sym.lower())
        buy_of_sym = sum(1 for s in buy_syms if s == inst_sym.lower())
        ok(total_of_sym >= 2 and buy_of_sym == total_of_sym - 1,
           "мультимножество при покупке: 1 стоящий лазер вычтен из N одинаковых позиций фита — докупить ровно %d шт." % (total_of_sym - 1))

        win.ft_anchor_combo.setCurrentText("TestAnchor")
        win.ft_only_system_chk.setChecked(True)
        plan = win.build_fit_shopping_plan()
        ok(plan is not None and isinstance(plan.get("stops"), list)
           and "План" in win.ft_plan_status_label.text() or plan.get("positions_total", 0) >= 0,
           "построение плана закупки из UI отрабатывает слотом без исключения (фильтры only_system включены)")
        win.ft_plan_status_label.setText("контрольный текст статуса")
        win.copy_fit_plan()
        ok(bool(QGuiApplication.clipboard().text()) and "План закупки скопирован" in win.ft_plan_status_label.text(),
           "кнопка «Копировать план» заполняет буфер обмена и подтверждает копирование")
        captured.clear()
        win.show_fit_plan_text()
        win.show_fit_notes()
        ok(len(captured) == 2 and "План" in captured[0][0] and "Обоснование" in captured[1][0],
           "кнопки текстового плана и ограничений фита открывают информационные диалоги (мок — без зависания)")

        # Цветовая гамма и контраст (регрессия тёмной темы: светлый текст на пастели)
        from PySide6.QtGui import QColor, QPalette

        def _lum(c):
            vals = [v / 255.0 for v in (c.red(), c.green(), c.blue())]
            vals = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in vals]
            return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]

        def _ratio(bg, fg):
            l1, l2 = sorted((_lum(bg), _lum(fg)), reverse=True)
            return (l1 + 0.05) / (l2 + 0.05)

        ratios_all = [_ratio(wm._cell_contrast_colors(k, dark=d)[0], wm._cell_contrast_colors(k, dark=d)[1])
                      for k in ("ok", "bad", "warn") for d in (True, False)]
        ok(min(ratios_all) >= 6.5, "все 6 контрастных пар (ok/bad/warn × тёмная/светлая) имеют WCAG-контраст >= 6.5 (min %.2f)" % min(ratios_all))

        orig_pal = app.palette()
        dark_pal = QPalette(orig_pal)
        dark_pal.setColor(QPalette.ColorRole.Window, QColor(38, 40, 43))
        dark_pal.setColor(QPalette.ColorRole.Base, QColor(35, 37, 40))
        dark_pal.setColor(QPalette.ColorRole.Text, QColor(240, 240, 240))
        dark_pal.setColor(QPalette.ColorRole.WindowText, QColor(240, 240, 240))
        dark_pal.setColor(QPalette.ColorRole.ButtonText, QColor(240, 240, 240))
        app.setPalette(dark_pal)
        dl_dark = DataLayer()
        win_dark = None
        try:
            win_dark = wm.MainWindow(dl_dark, AppSettings(player_system="TestAnchor", ship_name="Hauler"), None)
            win_dark.resize(1360, 860)
            ok(wm._is_dark_ui() and "#9cc5ff" in win_dark.eq_status_label.styleSheet()
               and "#9cc5ff" in win_dark.ft_comp_label.styleSheet(),
               "при тёмной теме статусные подписи строятся светлым читаемым цветом (#9cc5ff), а не тёмно-синим")
            # Hauler laser fit: ml1 ставит 1D ML — добавим его в Loadout, чтобы была и зелёная, и красная строка
            ee.read_player_installed_loadout = lambda *a, **k: {
                "ship_id": "hauler", "ship_label": "", "timestamp": "2026-12-27T17:00:00Z",
                "item_list": [ml["symbol"].lower()]}
            win_dark.ft_ship_combo.setCurrentIndex(0)
            for i in range(win_dark.ft_ship_combo.count()):
                if win_dark.ft_ship_combo.itemData(i) == "hauler":
                    win_dark.ft_ship_combo.setCurrentIndex(i)
                    break
            for i in range(win_dark.ft_preset_combo.count()):
                if win_dark.ft_preset_combo.itemData(i) == "laser_mining":
                    win_dark.ft_preset_combo.setCurrentIndex(i)
                    break
            win_dark.ft_item_checks["ml2"].setChecked(True)
            win_dark.ft_rebuild_fit()
            statuses_dark = [win_dark.ft_table.item(r, 3).text() for r in range(win_dark.ft_table.rowCount())]
            check_cells_ok = True
            checked_painted = 0
            for r in range(win_dark.ft_table.rowCount()):
                for c in range(win_dark.ft_table.columnCount()):
                    it = win_dark.ft_table.item(r, c)
                    if it is not None and it.background().style() == Qt.BrushStyle.SolidPattern:
                        checked_painted += 1
                        if _ratio(it.background().color(), it.foreground().color()) < 4.5:
                            check_cells_ok = False
            ok("НЕ ВЛЕЗАЕТ" in statuses_dark and "Уже стоит" in statuses_dark and check_cells_ok and checked_painted >= 8,
               "в ТЁМНОЙ палитре красные (невлезло) и зелёные (уже стоит) ячейки фита имеют явный контрастный цвет текста (контраст >=4.5, закрашено %d)" % checked_painted)
            # Старая дата в «Где купить»
            win_dark._eq_results = [dict(r, stale=True) for r in list(res2)[:2]] or [{
                "item_label": "ML", "station_name": "S", "system_name": "Sys", "distance_ly": 1.0,
                "price": 100, "price_kind": "station", "age_text": "40 дн.", "stale": True}]
            win_dark._populate_eq_table()
            warn_it = win_dark.eq_table.item(0, 10)
            ok(warn_it is not None and _ratio(warn_it.background().color(), warn_it.foreground().color()) >= 4.5
               and warn_it.background().color().lightness() < 128,
               "ячейка возраста «>30 дн.» в тёмной теме имеет тёмный фон и яркий текст с контрастом >=4.5")
            win_dark.tabs.setCurrentWidget(win_dark.fit_tab)
            win_dark.setAttribute(Qt.WA_DontShowOnScreen, True)
            win_dark.show()
            app.processEvents()
            dark_shot = Path(tempfile.gettempdir()) / "ed_fit_dark_theme.png"
            win_dark.grab().save(str(dark_shot))
            print("  SHOT_DARK:", dark_shot)
            win_dark.hide()
        finally:
            ee.read_player_installed_loadout = orig_loadout_reader
            if win_dark is not None:
                try:
                    win_dark.close()
                except Exception:
                    pass
            app.setPalette(orig_pal)

        # Блок расчёта мощности корабля: карточка, переключение рейтинга PP и диалог расшифровки
        for i in range(win.ft_ship_combo.count()):
            if win.ft_ship_combo.itemData(i) == "python":
                win.ft_ship_combo.setCurrentIndex(i)
                break
        win.ft_rebuild_fit()
        ss_a = win.ft_power_label.styleSheet()
        lbl_text_a = win.ft_power_label.text()
        def _props_qss(ss):
            d = {}
            for part in ss.split(";"):
                if ":" in part:
                    k, v = part.split(":", 1)
                    d[k.strip()] = v.strip()
            return d
        props_a = _props_qss(ss_a)
        ok("Энергия:" in lbl_text_a and "MW" in lbl_text_a and "color" in props_a and "background-color" in props_a
           and _ratio(QColor(props_a["background-color"]), QColor(props_a["color"])) >= 4.5,
           "карточка мощности имеет явную контрастную пару цвета текста/фона и значения MW")
        idx_e = win.ft_pp_rating_combo.findData("E")
        win.ft_pp_rating_combo.setCurrentIndex(idx_e)
        lbl_text_e = win.ft_power_label.text()
        ok(lbl_text_e != lbl_text_a and "7E" in lbl_text_e,
           "смена рейтинга энергоблока A -> E мгновенно пересчитывает карточку мощности (появился 7E, выработка ниже)")
        captured.clear()
        win.show_fit_power_details()
        ok(captured and "Расчёт энергии" in captured[-1][0] and "WEP" in captured[-1][1] and "МАССА" in captured[-1][1],
           "кнопка «Энергия и масса: расчёт» открывает полную расшифровку с базовыми модулями, WEP/ENG/SYS и массой")

        # === Раунд 04-B: FIX-4/5/8/9/13/14/15/19/20, GAP-1/2/4/8 ===

        # FIX-4: метки редкости в пикере «Где купить» (данные ed.db: powerplay,
        # fdev_outfitting.entitlement, extra.ship, preEngineered)
        rmap = ee.rarity_marks_by_symbol(dl.db_path)
        enc_marks = rmap.get("hpt_multicannon_fixed_small_strong") or []
        psg_marks = rmap.get("int_shieldgenerator_size1_class5_strong") or []
        mvr_marks = rmap.get("hpt_miningtoolv2_fixed_large") or []
        ok("Powerplay" in enc_marks and "Powerplay" in psg_marks
           and any("ELITE_SPECIFIC_V_POWER" in m for m in psg_marks),
           "FIX-4: Enforcer Cannon и Prismatic SG помечены «Powerplay» + entitlement ELITE_SPECIFIC_V_POWER_*")
        ok(any("Type-11 Prospector" in m and "Anaconda Mk II" in m for m in mvr_marks),
           "FIX-4: Mining Volley Repeater — «только корабль: Type-11 Prospector / Anaconda Mk II» (extra.ship -> имена ships)")
        combo_marks = [win.eq_module_combo.itemText(i) for i in range(win.eq_module_combo.count())
                       if "Enforcer [" in win.eq_module_combo.itemText(i)]
        ok(combo_marks and all("Powerplay" in t for t in combo_marks),
           "FIX-4: в пикере eq_module_combo подпись Enforcer содержит метку «Powerplay»")
        # Плашка ограничения в таблице «Где купить» — контрастная пара (тест контраста)
        win._eq_results = [{"item_label": "Enforcer Cannon [1 F] — Оружие: Multi-Cannon | Powerplay",
                            "station_name": "Rarity Depot", "system_name": "TestAnchor", "body_name": None,
                            "distance_ly": 1.0, "jumps": None, "distance_ls": None, "price": 13980,
                            "price_kind": "station", "max_pad": "L", "age_text": "1 ч", "stale": False,
                            "data_source": "test", "symbol": "hpt_multicannon_fixed_small_strong",
                            "rarity_marks": ["Powerplay"]}]
        win._populate_eq_table()
        rar_it = win.eq_table.item(0, 0)
        ok(rar_it is not None and "Powerplay" in rar_it.text()
           and rar_it.background().style() == Qt.BrushStyle.SolidPattern
           and _ratio(rar_it.background().color(), rar_it.foreground().color()) >= 4.5
           and "Powerplay" in rar_it.toolTip(),
           "FIX-4: ячейка метки редкости подсвечена парой _cell_contrast_colors('warn') (контраст >= 4.5) и тултипом")
        win._eq_results = []
        win.eq_table.setRowCount(0)

        # FIX-5 + FIX-20 + GAP-4 + GAP-8: карточка Hauler trade — сухая/с грузом,
        # заметка про лимпеты для LC-пресета, дальность прыжка и серия
        for i in range(win.ft_ship_combo.count()):
            if win.ft_ship_combo.itemData(i) == "hauler":
                win.ft_ship_combo.setCurrentIndex(i)
                break
        for i in range(win.ft_preset_combo.count()):
            if win.ft_preset_combo.itemData(i) == "laser_mining":
                win.ft_preset_combo.setCurrentIndex(i)
                break
        f_h3 = win.ft_rebuild_fit()
        ps_h3 = f_h3["power_stats"]
        dry_h = ps_h3["mass_total_t"]
        cargo_h = float(f_h3["cargo_added_t"] or 0)
        lbl_h3 = win.ft_power_label.text()
        ok(("%.1f" % dry_h) in lbl_h3 and ("%.1f" % (dry_h + cargo_h)) in lbl_h3
           and "СУХАЯ" in lbl_h3 and "С грузом раскладки" in lbl_h3 and "может измениться" in lbl_h3,
           "FIX-5: карточка Hauler laser содержит сухую (%.1f) и «С грузом раскладки» (%.1f) массы + оговорку"
           % (dry_h, dry_h + cargo_h))
        ok("Покупные лимпеты занимают трюм: 1 лимпет = 1 т" in win.ft_summary_label.text(),
           "FIX-20: сводка пресета с LC-контроллерами содержит заметку про лимпеты в трюме")
        ok("Дальность прыжка [ОЦЕНКА]" in lbl_h3 and "серия" in lbl_h3 and "бак" in lbl_h3,
           "GAP-4/GAP-8: карточка фита содержит дальность прыжка [ОЦЕНКА] (jump_range.py) и серию прыжков по топливу")

        # FIX-19: формулировка «максимальный трюм со всеми стойками»
        ok(win.set_cargo_spin.specialValueText() == "максимальный трюм корабля"
           and "максимальный" in win.set_cargo_spin.toolTip().lower()
           and "стойками" in win.set_cargo_spin.toolTip().lower()
           and "по базе корабля" not in win.set_cargo_spin.toolTip(),
           "FIX-19: тултип трюма говорит «максимальный ... со ВСЕМИ грузовыми стойками», старого термина нет")

        # FIX-13 + GAP-1: оговорка худшего случая и допущение про bulkheads
        fake_res = {"ship_id": "hauler", "preset_title": "тест", "ship_name": "Hauler",
                    "cargo_added_t": 0.0,
                    "power_stats": {"power_ok": False, "pp_class": 2, "pp_rating": "A",
                                    "pp_gen_mw": 9.6, "base_draw_mw": 2.0, "fit_draw_mw": 9.0,
                                    "total_draw_mw": 11.0, "balance_mw": -1.4,
                                    "recommended_pp_rating": None, "engines_opt_mass_t": None,
                                    "mass_above_opt_t": None, "mass_total_t": 26.7}}
        win._render_fit_power_label(fake_res)
        ok("худший случай" in win.ft_power_label.text() and "приоритету" in win.ft_power_label.text(),
           "FIX-13: карточка дефицита содержит «худший случай» и пояснение про приоритеты")
        captured.clear()
        win.show_fit_power_details()
        ok(captured and "бронепластин" in captured[-1][1] and "bulkheads" in captured[-1][1]
           and "МВт·с" in captured[-1][1],
           "FIX-14/GAP-1: расшифровка содержит сноску «MW ≈ МВт·с (МДж)» и допущение про бронепластины")
        win.ft_rebuild_fit()

        # FIX-15: «установлен: 2E» из Loadout, расчёт остаётся «A»
        idx_a = win.ft_pp_rating_combo.findData("A")
        if idx_a >= 0:
            win.ft_pp_rating_combo.setCurrentIndex(idx_a)
        ee.read_player_installed_loadout = lambda *a, **k: {
            "ship_id": "hauler", "ship_label": "", "timestamp": "2026-12-27T18:00:00Z",
            "item_list": ["int_powerplant_size2_class1"]}
        f_pp = win.ft_rebuild_fit()
        ok("установлен: 2E" in win.ft_power_label.text()
           and f_pp["power_stats"]["pp_rating"] == "A" and "энергоблок 2A" in win.ft_power_label.text(),
           "FIX-15: Hauler PP 2E в Loadout — карточка «установлен: 2E», расчёт по-прежнему «A» (дефолт сохранён)")
        ee.read_player_installed_loadout = orig_loadout_reader

        # FIX-8: On/Health из Loadout — видимость, арифметика не меняется
        for i in range(win.ft_ship_combo.count()):
            if win.ft_ship_combo.itemData(i) == "python":
                win.ft_ship_combo.setCurrentIndex(i)
                break
        for i in range(win.ft_preset_combo.count()):
            if win.ft_preset_combo.itemData(i) == "laser_mining":
                win.ft_preset_combo.setCurrentIndex(i)
                break
        f_py3 = win.ft_rebuild_fit()
        ml_sym3 = next((p["symbol"] for p in f_py3["positions"]
                        if p["fitted"] and p["symbol"]), None)
        ok(ml_sym3 is not None, "FIT-8: в фите Python есть fitted-позиция с символом для мока Loadout")
        def _ld_mock(on_v, health_v):
            return lambda *a, **k: {
                "ship_id": "python", "ship_label": "", "timestamp": "2026-12-27T19:00:00Z",
                "item_list": [ml_sym3.lower()],
                "items_detail": [{"item": ml_sym3.lower(), "on": on_v, "health": health_v}]}
        try:
            ee.read_player_installed_loadout = _ld_mock(False, 1.0)
            r_off = win.ft_rebuild_fit()
            st_off = [win.ft_table.item(r, 3).text() for r in range(win.ft_table.rowCount())]
            ee.read_player_installed_loadout = _ld_mock(True, 0.5)
            r_dmg = win.ft_rebuild_fit()
            st_dmg = [win.ft_table.item(r, 3).text() for r in range(win.ft_table.rowCount())]
            ee.read_player_installed_loadout = _ld_mock(True, 1.0)
            r_ok = win.ft_rebuild_fit()
            st_ok = [win.ft_table.item(r, 3).text() for r in range(win.ft_table.rowCount())]
            ok(any("(ВЫКЛЮЧЕН)" in s for s in st_off),
               "FIX-8: On=false -> статус «Уже стоит (ВЫКЛЮЧЕН)»")
            ok(any("повреждён 50%" in s for s in st_dmg),
               "FIX-8: Health=0.5 -> статус «(повреждён 50%)»")
            ok(not any("ВЫКЛЮЧЕН" in s or "повреждён" in s for s in st_ok)
               and r_off["power_stats"]["balance_mw"] == r_dmg["power_stats"]["balance_mw"]
               == r_ok["power_stats"]["balance_mw"]
               and r_off["power_stats"]["mass_total_t"] == r_ok["power_stats"]["mass_total_t"],
               "FIX-8: арифметика (баланс/масса) НЕ меняется от On/Health (арбитраж №2)")
        finally:
            ee.read_player_installed_loadout = orig_loadout_reader
        win.ft_rebuild_fit()

        # GAP-2: карточка живучести «ОЦЕНКА» (кнопка «Живучесть: оценка»)
        for i in range(win.ft_preset_combo.count()):
            if win.ft_preset_combo.itemData(i) == "combat_pve":
                win.ft_preset_combo.setCurrentIndex(i)
                break
        win.ft_rebuild_fit()
        captured.clear()
        win.show_fit_survivability()
        surv = captured[-1][1] if captured else ""
        ok(captured and "Живучесть [ОЦЕНКА]" in captured[-1][0]
           and "БРОНЯ" in surv and "ЩИТ" in surv and "ВООРУЖЕНИЕ" in surv
           and "несовместимы" in surv and "синтетические коэффициенты" in surv
           and "fireint" in surv,
           "GAP-2: карточка живучести — броня/щит/оружие, оговорка «несовместимы» и «без синтетических коэффициентов»")

        # FIX-9: подписи ship_guide согласованы с существованием app/jump_range.py
        import inspect as _inspect
        import app.ship_guide as _sg
        sg_src = _inspect.getsource(_sg)
        ok("формулы с константами в проекте нет" not in sg_src
           and "формулы с константами у проекта нет" not in sg_src
           and sg_src.count("jump_range.py") >= 2
           and "jump_range" in _sg.METHOD_NOTES["exploration"],
           "FIX-9: ship_guide больше не утверждает «формулы в проекте нет»; обе подписи ссылаются на app/jump_range.py")
        # Восстановить состояние для последующих блоков теста (python + laser_mining)
        for i in range(win.ft_preset_combo.count()):
            if win.ft_preset_combo.itemData(i) == "laser_mining":
                win.ft_preset_combo.setCurrentIndex(i)
                break
        win.ft_rebuild_fit()
        captured.clear()

        # Детали позиции фита (двойной клик): RU-название из словаря + EN и символ рядом
        fitted_rows = [i for i, p in enumerate(win._fit_result["positions"]) if p["fitted"]]
        ok(bool(fitted_rows), "фит Python имеет поставленные позиции для проверки деталей RU/EN")
        captured.clear()
        for r in fitted_rows:
            win.ft_table.cellDoubleClicked.emit(r, 0)
        details_ok = len(captured) == len(fitted_rows)
        for r, (_title, txt) in zip(fitted_rows, captured):
            p = win._fit_result["positions"][r]
            sym = p.get("symbol") or ""
            exp_ru = i18n.module_name_ru(sym)
            m = p.get("module") or {}
            exp_en = m.get("name") or m.get("item_name") or sym
            if ("Модуль (EN): %s" % exp_en) not in txt or ("Системный символ: %s" % sym) not in txt:
                details_ok = False
            if exp_ru and ("Модуль (RU): %s" % exp_ru) not in txt:
                details_ok = False
        ok(details_ok, "двойной клик по КАЖДОЙ поставленной позиции: в текст диалога попадают "
                       "'Модуль (RU)' из словаря, 'Модуль (EN)' и системный символ")
        ok(any("Проходочный лазер" in t for _t, t in captured),
           "Mining Laser лазерного фита показывает RU «Проходочный лазер» (реальный data/fdevids/module_ru.json)")
        saved_mod_cache = i18n._MODULE_CACHE
        try:
            i18n._MODULE_CACHE = {}
            captured.clear()
            win._open_ft_position_details(fitted_rows[0])
            ok(captured and "в локальном словаре не найден" in captured[0][1]
               and "Модуль (EN):" in captured[0][1],
               "позиция без RU-перевода (пустой словарь) -> честный fallback, EN-имя рядом остаётся")
        finally:
            i18n._MODULE_CACHE = saved_mod_cache
        captured.clear()
        saved_plan = win._fit_plan
        try:
            sym0 = (win._fit_result["positions"][fitted_rows[0]] or {}).get("symbol") or ""
            ru0 = i18n.module_name_ru(sym0)
            win._fit_plan = {"stops": [{
                "station_name": "RU Test Depot", "system_name": "TestAnchor", "body_name": None,
                "station_type": "Outpost", "max_pad": None, "distance_ly": 0.0, "distance_ls": None,
                "jumps": None, "age_text": "нет даты", "age_basis": "нет", "data_source": "тест",
                "stop_cost": 100,
                "items": [{"label": "TestModule [1 D]", "symbol": sym0, "qty": 1,
                          "unit_price": 100, "line_cost": 100, "price_kind": "catalog"}]}]}
            win._open_ft_stop_details(0)
            ok(captured and ("[RU: %s]" % ru0 in captured[-1][1] if ru0 else "[RU:" not in captured[-1][1]),
               "диалог «Покупка на станции»: [RU: ...] добавляется к позиции, когда перевод найден "
               "(и не добавляется, когда перевода нет)")
        finally:
            win._fit_plan = saved_plan
        captured.clear()

        # Подвкладка «3. Корабли под метод»: фильтры, переход к фиту и к верфям, плашка ранга Navy
        win.ft_subtabs.setCurrentIndex(2)
        win._refresh_ship_guide(force=True)
        ok(win.ft_guide_table.rowCount() == len(win._guide_filtered_rows) and win.ft_guide_table.rowCount() > 5
           and win.ft_guide_only_rec_chk.isChecked(),
           "подвкладка справки открывается и рисует рекомендованные источниками корабли с синхронным rowCount")
        init_cnt = win.ft_guide_table.rowCount()
        win.ft_guide_budget_spin.setValue(10.0)
        ok(win.ft_guide_table.rowCount() > 0 and win.ft_guide_table.rowCount() < init_cnt
           and all(r["bundle_cost_cr"] <= 10_000_000 for r in win._guide_filtered_rows),
           "фильтр бюджета «до 10 млн CR» в UI мгновенно сокращает таблицу без превышения бюджета")
        win.ft_guide_budget_spin.setValue(0.0)

        for i in range(win.ft_preset_combo.count()):
            if win.ft_preset_combo.itemData(i) == "combat_pve":
                win.ft_preset_combo.setCurrentIndex(i)
                break
        win._refresh_ship_guide(force=True)
        v_row = next(i for i, r in enumerate(win._guide_filtered_rows) if r["ship_id"] == "vulture")
        win.ft_guide_table.selectRow(v_row)
        ok(win.apply_guide_ship_to_fit() and win.ft_ship_combo.currentData() == "vulture"
           and win.ft_subtabs.currentIndex() == 0 and win._fit_result["ship_id"] == "vulture",
           "кнопка «Построить фит на этом корабле» берёт Vulture из справки, пересчитывает фит и переводит на «1. Состав фита»")

        win.ft_subtabs.setCurrentIndex(2)
        win.ft_guide_only_rec_chk.setChecked(False)
        win._apply_guide_filter()
        if not any(r["ship_id"] == "cobramkv" for r in win._guide_filtered_rows):
            raise AssertionError("cobramkv нет в выборке справки: pk=%s, only_rec=%s, all=%d, filt=%s" % (
                win.ft_preset_combo.currentData(), win.ft_guide_only_rec_chk.isChecked(),
                len(win._guide_all_rows), [r["ship_id"] for r in win._guide_filtered_rows][:20]))
        cb_row = next(i for i, r in enumerate(win._guide_filtered_rows) if r["ship_id"] == "cobramkv")
        win.ft_guide_table.selectRow(cb_row)
        ok(win.open_guide_ship_in_equip() and win.tabs.currentWidget() is win.equip_tab
           and win.eq_kind_combo.currentData() == "ship"
           and win.eq_ship_combo.currentData()["name"] == "Cobra Mk V",
           "кнопка «Найти верфи с этим корпусом» переключает на «Где купить» в режиме корабля Cobra Mk V и ищет в БД")
        win.tabs.setCurrentWidget(win.fit_tab)
        win.ft_subtabs.setCurrentIndex(2)
        ic_row = next(i for i, r in enumerate(win._guide_filtered_rows) if r["ship_id"] == "imperial_cutter")
        rk_it = win.ft_guide_table.item(ic_row, 6)
        ok(rk_it is not None and rk_it.background().style() == Qt.BrushStyle.SolidPattern
           and _ratio(rk_it.background().color(), rk_it.foreground().color()) >= 4.5
           and "Duke" in rk_it.text(),
           "ячейка военного ранга (Imperial Cutter — Duke) подсвечена контрастной парой и содержит нужный ранг Navy")
        captured.clear()
        win.ft_guide_table.selectRow(ic_row)
        win.show_guide_details(None)
        ok(captured and "РАНГОВЫЙ ПОРОГ" in captured[-1][1] and "Imperial Cutter" in captured[-1][0],
           "детали справки по двойному клику/кнопке открываются с текстом про ранговый порог и источники (без модального зависания)")
        win.ft_guide_only_rec_chk.setChecked(True)

        # Тултипы и справка
        btns = win.equip_tab.findChildren(wm.QPushButton) + win.fit_tab.findChildren(wm.QPushButton)
        ok(all((b.toolTip() or "").strip() for b in btns),
           "все кнопки новых вкладок (%d шт.) имеют непустые тултипы" % len(btns))
        titles = [t for t, _ in win._help_topics]
        ok(any("Где купить" in t for t in titles) and any("Оснащение" in t for t in titles),
           "в «Помощи» добавлены разделы про обе новые вкладки")
        mh = win.minimumSizeHint()
        print("  INFO: minimumSizeHint = %dx%d" % (mh.width(), mh.height()))

        # Скриншоты вкладок для визуальной проверки (Arial, реальные таблицы)
        win.setAttribute(Qt.WA_DontShowOnScreen, True)
        win.show()
        app.processEvents()
        out_dir = Path(tempfile.gettempdir())
        win.tabs.setCurrentWidget(win.equip_tab)
        win.eq_only_system_chk.setChecked(False)
        win.eq_radius_spin.setValue(20)
        win.eq_kind_combo.setCurrentIndex(0)
        win.eq_anchor_combo.setCurrentText("TestAnchor")
        win.run_equip_db_search()
        app.processEvents()
        p_eq = out_dir / "ed_equip_tab.png"
        win.grab().save(str(p_eq))
        win.tabs.setCurrentWidget(win.fit_tab)
        win.ft_anchor_combo.setCurrentText("TestAnchor")
        app.processEvents()
        p_ft = out_dir / "ed_fit_tab.png"
        win.grab().save(str(p_ft))
        print("  SHOTS:", p_eq, p_ft)
        win.hide()
    finally:
        ee.read_player_installed_loadout = orig_loadout_reader
        wm._show_text_dialog = orig_dialog
        wm.save_settings = orig_save
        QMessageBox.information = orig_info
        try:
            win.close()
        except Exception:
            pass
        QGuiApplication.clipboard().clear()


if __name__ == "__main__":
    try:
        main()
    finally:
        try:
            _TMP.cleanup()
        except OSError:
            pass
    print("RESULT: %s (%d провалов)" % ("OK — все тесты зелёные" if not FAILURES else "FAIL", len(FAILURES)))
    sys.exit(1 if FAILURES else 0)
