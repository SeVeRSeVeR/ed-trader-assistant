"""Интеграционные тесты Волны 3 в app/window.py (WAVE-3.md §4.5).

Проверяются БЕЗ модальных exec() и БЕЗ сети (моки/патчи):
1. подвкладки ft_subtabs (новые в конце, первые 5 индексов целы, 8 главных
   вкладок, «Помощь» последняя);
2. сквозной тест «фильтры виджета → настоящий filter_availability_rows на
   мок-строках кэша → таблица виджета»;
3. офлайн-режим «Только сохранённые данные (без сети)»: ноль сетевых вызовов
   (assert_not_called) + понятный статус + локальные результаты;
4. установка модуля через module_pick_for_slot в целевую позицию (другие
   позиции НЕ затираются);
5. переход из сноски «Прокачка модуля…» на подвкладку инженерии-расчёта;
6. безопасность отсутствия инженерных чертежей (патч справочника);
7. защита от обращения к закрытому виджету при позднем ответе синхронизации.

Изоляция: QT_QPA_PLATFORM=offscreen + временные ED_TRADER_USER_DATA /
ED_JOURNAL_DIR до импорта PySide6 (образец — test_ui_equipment.py).
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest.mock
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

_TMP = tempfile.TemporaryDirectory(prefix="ed_ui_w3_int_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "userdata")
JDIR = Path(_TMP.name) / "journal"
JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(JDIR)

from PySide6.QtWidgets import QApplication  # noqa: E402

import app.window as wm  # noqa: E402
from app import cache_db, journal_materials, material_trader  # noqa: E402
from app.data_layer import DataLayer  # noqa: E402
from app.settings import AppSettings  # noqa: E402

FAILURES = []


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def _mock_rows(ml):
    """Мок-строки кэша наличия (формат equip_fetch_joined) для настоящего
    фильтра filter_availability_rows: станция в системе якоря + далёкая."""
    return [
        {"system_name": "TestAnchor", "name": "Anchor Depot",
         "x": 0.0, "y": 0.0, "z": 0.0, "distance_ls": 200,
         "station_type": "Outpost", "large_pads": 2, "medium_pads": 2,
         "small_pads": 2, "outfitting_updated_at": "2026-12-27T11:00:00Z",
         "item_symbol": ml["symbol"], "item_name": ml["name"],
         "item_cls": ml["cls"], "item_rating": "D", "item_price": 6500},
        {"system_name": "FarSys", "name": "Far Market",
         "x": 40.0, "y": 0.0, "z": 0.0, "distance_ls": 500,
         "station_type": "Orbis Starport", "large_pads": 3, "medium_pads": 5,
         "small_pads": 6, "outfitting_updated_at": "2026-12-27T11:00:00Z",
         "item_symbol": ml["symbol"], "item_name": ml["name"],
         "item_cls": ml["cls"], "item_rating": "D", "item_price": 6000},
    ]


def main():
    app = QApplication.instance() or QApplication([])
    dl = DataLayer()
    cat = dl.get_equipment_catalog()
    ml = next(m for m in cat["modules"]
              if m["name"] == "Mining Laser" and m["cls"] == 1
              and m.get("mount") == "F")
    rows = _mock_rows(ml)
    criteria = {"kind": "module", "name": ml["name"], "any_variant": True,
                "online": False, "anchor_name": "TestAnchor",
                "only_system": True, "radius_ly": 20.0, "max_ls": None,
                "max_jumps": None, "ship_pad": None}

    settings = AppSettings(player_system="TestAnchor", ship_name="Hauler",
                           cargo_capacity_t=20, jump_range_ly=14.0)
    win = wm.MainWindow(dl, settings, None)
    win.resize(1360, 900)
    dialogs = []
    try:
        # --- 1. Подвкладки: новые в конце, старые индексы целы, 8 вкладок ---
        ft = win.ft_subtabs
        ok(ft.count() == 7, "ft_subtabs: 7 подвкладок (5 прежних + тиры + синтез)")
        ok(ft.tabText(4) == "5. Инженерия-расчёт [ОЦЕНКА]"
           and ft.tabText(5) == "6. Тиры по цели"
           and ft.tabText(6) == "7. Синтез и ресурсы",
           "первые 5 индексов и «6. Тиры по цели» не сдвинуты, синтез — в конце")
        ok(ft.widget(6) is win._synthesis_resources_widget
           and ft.widget(5) is win.ft_tiers_widget
           and ft.widget(4) is win._ft_eng_calc_widget,
           "ссылки виджетов подвкладок (синтез/тиры/инженерия) на месте")
        ok(win.tabs.count() == 8 and win.tabs.tabText(7) == "Помощь",
           "число ГЛАВНЫХ вкладок остаётся 8, «Помощь» последняя")

        # Реальный фит и позиция слота для slot_context.
        win.ft_rebuild_fit()
        positions = (win._fit_result or {}).get("positions") or []
        fitted = [(i, p) for i, p in enumerate(positions)
                  if p.get("fitted") and p.get("symbol") and p.get("module")]
        ok(bool(fitted), "тестовый фит содержит установленные позиции")
        row_i, pos0 = fitted[0]
        ctx = win._ft_slot_context(pos0, row_i)
        ok(isinstance(ctx, dict)
           and {"category", "slot_name", "max_class", "is_restricted",
                "allowed_categories", "is_core_slot"} <= set(ctx),
           "slot_context содержит документированные ключи check_module_in_ship_slot")

        # --- 2. Фабрика диалога + сквозной локальный поиск на мок-строках ---
        dlg = win._build_module_finder_dialog(slot_context=ctx)
        dialogs.append(dlg)
        widget = dlg.findChild(wm.ModuleFinderWidget)
        ok(widget is not None, "диалог построен фабрикой без exec()/show()")
        with unittest.mock.patch.object(cache_db, "equip_fetch_joined",
                                        return_value=rows):
            win._on_finder_search_requested(dict(criteria))
        ok(widget.table.rowCount() == 1
           and "Anchor Depot" in widget.table.item(0, 2).text(),
           "фильтры виджета → настоящий filter_availability_rows на мок-строках "
           "→ таблица (1 строка из системы якоря, далёкая отсечена)")
        ok("Показано позиций: 1" in widget.stats_label.text(),
           "stats виджета показывает реальный отбор фильтра")

        # --- 3. Офлайн-гейт: 0 сетевых вызовов + понятный статус ---
        win._settings.economy_mode = "offline"
        try:
            with unittest.mock.patch.object(wm, "EquipWorker") as mock_ew, \
                 unittest.mock.patch.object(wm.sync_service,
                                            "fetch_equipment_data") as mock_fetch, \
                 unittest.mock.patch.object(
                     material_trader, "fetch_material_trader_stations_online") \
                     as mock_mt_online, \
                 unittest.mock.patch.object(cache_db, "equip_fetch_joined",
                                            return_value=rows):
                win._on_finder_online_requested(dict(criteria))
                mock_ew.assert_not_called()
                mock_fetch.assert_not_called()
                win._on_trader_online_refresh_requested(
                    {"anchor_name": "TestAnchor", "trader_type": "Raw",
                     "radius_ly": 20.0, "online": True})
                mock_mt_online.assert_not_called()
            ok("без сети" in widget.status_label.text()
               and widget.table.rowCount() == 1,
               "офлайн-режим поиска модулей: EquipWorker/fetch не вызваны, "
               "статус про «без сети» + локальные результаты")
            ok("без сети" in win._synthesis_resources_widget.status_label.text(),
               "офлайн-режим станций торговцев: сеть не вызвана, статус понятен")
        finally:
            win._settings.economy_mode = "hybrid"

        # --- 4. Установка модуля в целевую позицию (другие не затираются) ---
        before = [(p.get("key"), p.get("symbol")) for p in positions]
        mod = pos0["module"]
        item = {"symbol": mod["symbol"], "name": mod.get("name"),
                "cls": mod["cls"], "rating": mod.get("rating"),
                "price": 12345, "market_id": 555,
                "station_name": "Finder Station", "system_name": "TestAnchor"}
        win._on_finder_pick_for_slot({"module_item": item, "slot_context": ctx})
        after = [(p.get("key"), p.get("symbol"))
                 for p in (win._fit_result or {}).get("positions") or []]
        ok(len(after) == len(before)
           and all(a == b for i, (a, b) in enumerate(zip(after, before))
                   if i != row_i),
           "module_pick_for_slot: целевая позиция заменена, остальные НЕ затёрты")
        ok(after[row_i][1] == mod["symbol"],
           "модуль встал именно в целевую позицию (symbol совпал)")
        ok("установлен в позицию" in widget.status_label.text(),
           "статус виджета — «установлен», главное окно пересчитано")

        # --- 5. Переход из сноски «Прокачка модуля…» ---
        eng_row = next((i for i, p in enumerate(positions)
                        if p.get("fitted") and p.get("module")
                        and win.ft_eng_calc_module_combo.findData(
                            "pos:%d" % i) >= 0), None)
        ok(eng_row is not None, "в фите есть позиция с чертежами (pos:<i> в комбо)")
        if eng_row is not None:
            win._ft_eng_note_for_row(eng_row)
            ok(ft.currentWidget() is win._ft_eng_calc_widget
               and win.ft_eng_calc_module_combo.currentData() == "pos:%d" % eng_row,
               "сноска инженерии: подвкладка 5 активна, модуль позиции выбран "
               "в комбо (currentData)")

        # --- 6. Безопасность отсутствия инженерных чертежей ---
        with unittest.mock.patch.object(
                wm.engineering_lookup, "load_dataset",
                return_value={"blueprints": [], "meta": {}}):
            crashed = False
            msgs = []
            with unittest.mock.patch.object(win, "_ft_status_line",
                                            side_effect=lambda t: msgs.append(t)):
                try:
                    for i, p in enumerate(positions):
                        if p.get("fitted") and p.get("module"):
                            win._ft_eng_note_for_row(i)
                            break
                    win.ft_rebuild_fit()
                except Exception as exc:  # noqa: BLE001
                    crashed = True
                    print("    исключение:", exc)
            ok(not crashed, "отсутствие чертежей: обработчик сноски и "
                            "ft_rebuild_fit не падают")
            ok(any("нет подходящих модификаций" in m for m in msgs),
               "честное сообщение «нет подходящих модификаций» в статус-баре")

        # --- 7. Защита от закрытого виджета при позднем ответе синхронизации ---
        dlg2 = win._build_module_finder_dialog()
        dialogs.append(dlg2)
        w2 = dlg2.findChild(wm.ModuleFinderWidget)
        dlg2.close()
        dlg2.deleteLater()
        app.processEvents()
        import shiboken6
        if shiboken6.isValid(w2):
            # deleteLater не обработан — эмулируем закрытие чистым обнулением
            win._module_finder_widget = None
        raised = False
        try:
            win._on_finder_sync_finished({"status": "cache_hit"})
            win._on_finder_online_requested(dict(criteria))
        except RuntimeError as exc:
            raised = True
            print("    RuntimeError:", exc)
        ok(not raised, "поздний ответ синхронизации на закрытом виджете не "
                       "вызывает RuntimeError")

        # Сноски тултипа строк фита (§4.2): кэш по symbol, строки добавлены.
        item1 = win.ft_table.item(row_i, 1)
        tip = item1.toolTip() if item1 is not None else ""
        ok(bool(tip) and ("Инженерия" in tip or "Синтез" in tip),
           "тултип модульной ячейки содержит сноску инженерии/синтеза")
        ok(str(pos0["symbol"]) in getattr(win, "_slot_notes_cache", {}),
           "кэш сносок _slot_notes_cache заполнен по symbol")
    finally:
        for dlg in dialogs:
            try:
                dlg.close()
                dlg.deleteLater()
            except RuntimeError:
                pass
        win.close()
        app.processEvents()

    if FAILURES:
        print("RESULT: FAIL (%d)" % len(FAILURES))
        sys.exit(1)
    print("RESULT: OK")
    sys.exit(0)


if __name__ == "__main__":
    main()