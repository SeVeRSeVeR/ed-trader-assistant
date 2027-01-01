# -*- coding: utf-8 -*-
"""Тесты пассивного виджета «Найти модуль для слота…» (заказ W3-J4, волна 3).

Все проверки — offscreen Qt: 0 сети, 0 БД, НИ ОДНОГО вызова exec() (запрет
прямо в DOD заказа). Виджеты собираются с изоляцией QT_QPA_PLATFORM=offscreen
и временных ED_TRADER_USER_DATA/ED_JOURNAL_DIR до импорта PySide6 (образец —
первые строки test_ui_equipment.py). В конце — close()/deleteLater() +
QApplication.processEvents().
"""
from __future__ import annotations

import inspect
import os
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

_TMP = tempfile.TemporaryDirectory(prefix="ed_ui_modfinder_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "userdata")
JDIR = Path(_TMP.name) / "journal"
JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(JDIR)

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import app.equipment_engine as ee  # noqa: E402
from app.ui_module_finder import (  # noqa: E402
    ModuleFinderWidget,
    create_module_finder_dialog,
)

FAILURES = []
WIDGETS = []


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def make_widget():
    w = ModuleFinderWidget()
    WIDGETS.append(w)
    return w


def item_station():
    return {
        "item_label": "Pulse Laser I", "name": "Pulse Laser I",
        "symbol": "hplaser_frame5_shockburst_huge", "cls": 3, "rating": None,
        "station_name": "Abraham Station", "system_name": "Alpha Centauri",
        "price": 12345, "price_kind": "station", "merc_coins_price": None,
        "age_text": "свежие, 1,0 ч", "stale": False,
        "slot_fit": {"fits": True, "reason_ru": "ок", "slot_kind": "hardpoint"},
        "ls_unknown": False, "rarity_marks": [], "mount_label_ru": "Фиксированный",
        "max_pad": "Large",
    }


def item_merc():
    return {
        "item_label": "Beam Laser II", "name": "Beam Laser II",
        "symbol": "hplaser_beam_short", "cls": 4, "rating": "B",
        "station_name": "Earl Carver Dock", "system_name": "Wolf 359",
        "price": None, "price_kind": "merc_coins", "merc_coins_price": 450,
        "age_text": "старые, 40,0 ч", "stale": True,
        "slot_fit": None, "ls_unknown": True, "rarity_marks": [],
        "mount_label_ru": None, "max_pad": "Medium",
    }


def test_signature_contract():
    print("[1] Контракт сигнатуры filter_availability_rows")
    w = make_widget()
    sig_params = set(inspect.signature(ee.filter_availability_rows).parameters)
    crit = w.collect_criteria()
    keys = set(crit) - {"online"}
    ok(keys <= sig_params,
       f"ключи criteria минус 'online' ⊆ параметров сигнатуры (лишние: {sorted(keys - sig_params)})")
    ok("online" in crit and crit["online"] is False,
       "служебный ключ 'online' присутствует и по умолчанию False")
    ok(crit["kind"] == "module", "kind='module' по умолчанию")


def test_defaults_and_toggles():
    print("[2] Дефолты фильтров и переключатели")
    w = make_widget()
    crit = w.collect_criteria()
    ok(crit["only_cr"] is True, "по умолчанию only_cr is True")
    ok(crit["exclude_ls_unknown"] is True, "по умолчанию exclude_ls_unknown is True")
    ok(crit["installed_symbols"] is None, "по умолчанию installed_symbols is None")
    ok(crit["max_price_cr"] is None, "по умолчанию max_price_cr is None (без потолка)")
    ok(crit["ship_pad"] is None, "по умолчанию ship_pad is None")
    ok(crit["name"] is None and crit["cls"] is None and crit["rating"] is None,
       "название/класс/рейтинг по умолчанию не фильтруются")
    ok(crit["required_damage_types"] == set(), "нет галочек урона → пустое множество")
    ok(crit["max_ls"] is None and crit["max_jumps"] is None,
       "по умолчанию без лимитов LS и прыжков")
    ok(crit["radius_ly"] == 20.0, "радиус по умолчанию 20 св. лет")
    w.chk_only_cr.setChecked(False)
    ok(w.collect_criteria()["only_cr"] is False, "снятие галочки → only_cr is False")
    w.chk_keep_ls_unknown.setChecked(True)
    ok(w.collect_criteria()["exclude_ls_unknown"] is False,
       "галочка «не отбрасывать неизвестный LS» → exclude_ls_unknown=False")
    w.chk_hide_installed.setChecked(True)
    w.set_installed_symbols(["hpturret_bladederp_gigacannon"])
    ok(w.collect_criteria()["installed_symbols"] == ["hpturret_bladederp_gigacannon"],
       "галочка «скрыть установленные» → installed_symbols из set_installed_symbols")
    w.set_ship_pad("Large")
    ok(w.chk_pad.isEnabled() and w.collect_criteria()["ship_pad"] == "Large",
       "set_ship_pad('Large') → chk_pad включён, criteria['ship_pad']='Large'")
    w.chk_pad.setChecked(False)
    ok(w.collect_criteria()["ship_pad"] is None,
       "выключенная галочка площадки → ship_pad=None")


def test_search_signals():
    print("[3] Сигналы поиска (0 сети, 0 БД)")
    w = make_widget()
    search_caps, online_caps = [], []
    w.search_requested.connect(search_caps.append)
    w.online_search_requested.connect(online_caps.append)
    w.btn_search.click()
    ok(len(search_caps) == 1 and search_caps[0]["online"] is False,
       "«Найти по сохранённым данным» → search_requested с online=False")
    ok(len(online_caps) == 0, "кнопка поиска не эмитит online_search_requested")
    w.btn_online.click()
    ok(len(online_caps) == 1 and online_caps[0]["online"] is True,
       "«Обновить наличие онлайн» → online_search_requested с online=True")
    ok(w.status_label.text() == "", "виджет сам в сеть не идёт и статус не заполняет")


def test_slot_context_and_anchor():
    print("[4] Контекст слота, якорь, свободный режим")
    w = make_widget()
    ctx = {"category": "hardpoint", "slot_name": "H1", "max_class": 4,
           "ship_id": "vulture"}
    w.apply_slot_context(ctx, ship_label="Vulture")
    ok("Контекст" in w.ctx_label.text() and "H1" in w.ctx_label.text(),
       f"контекст слота отражён в метке: {w.ctx_label.text()!r}")
    cls_vals = [w.cls_combo.itemData(i) for i in range(w.cls_combo.count())]
    ok(all(v is None or v <= 4 for v in cls_vals),
       f"список классов ограничен max_class=4: {cls_vals}")
    ok(w.btn_pick.isEnabled() is False,
       "без выбора строки «Поставить в этот слот фита» выключена")
    ok(w.collect_criteria()["slot_context"] is ctx
       and w.collect_criteria()["ship_id_for_slot"] == "vulture",
       "slot_context и ship_id_for_slot уходят в критерии")
    w.set_anchor_options(["Sol", "Alpha Centauri"], "Alpha Centauri",
                         (31.0, -12.0, 5.0))
    crit = w.collect_criteria()
    ok(crit["anchor_name"] == "Alpha Centauri"
       and crit["anchor_xyz"] == (31.0, -12.0, 5.0),
       "якорь из set_anchor_options попадает в criteria")
    ok(w.get_anchor() == ("Alpha Centauri", (31.0, -12.0, 5.0)),
       "get_anchor() возвращает (имя, координаты)")
    ok(w.anchor_combo.isEditable(), "комбобокс якоря редактируемый")
    w.anchor_combo.setCurrentText("Какая-то неизвестная система")
    ok(w.collect_criteria()["anchor_xyz"] is None,
       "ручной ввод неизвестного якоря → anchor_xyz=None (ошибку поставит движок)")
    w.apply_slot_context(None)
    ok("Свободный поиск" in w.ctx_label.text(), "apply_slot_context(None) → свободный режим")
    ok(w.btn_pick.isEnabled() is False, "в свободном режиме «Поставить в слот» всегда выключена")
    ok(w.collect_criteria()["slot_context"] is None, "slot_context=None в свободном режиме")


def test_set_results_rendering():
    print("[5] set_results: таблица, цена Merc Coins, отсев, устаревание")
    w = make_widget()
    i1, i2 = item_station(), item_merc()
    meta = {"stats": {"slot_excluded": 2, "pad_excluded": 1}}
    w.set_results([i1, i2], meta)
    ok(w.table.rowCount() == 2, f"таблица содержит 2 строки (факт {w.table.rowCount()})")
    first = w.table.item(0, 0)
    # PySide6 хранит dict в QVariant через roundtrip по значению — сверяем
    # равенство; идентичность исходного словаря гарантирует selected_item().
    ok(first.data(Qt.UserRole) == i1, "словарь позиции лежит в UserRole первой ячейки")
    price_merc = w.table.item(1, 3).text()
    ok("Merc Coins" in price_merc and "450" in price_merc,
       f"цена merc-позиции содержит «Merc Coins» и 450: {price_merc!r}")
    ok("ARX" not in price_merc, "в цене Merc-позиции НИКОГДА нет «ARX»")
    price_cr = w.table.item(0, 3).text()
    ok("12 345" in price_cr and "CR" in price_cr,
       f"цена CR с пробелами тысяч: {price_cr!r}")
    stats_txt = w.stats_label.text()
    ok("слот" in stats_txt and "площадк" in stats_txt,
       f"блок отсева содержит русские причины про слот и площадку: {stats_txt!r}")
    ok("Показано позиций: 2" in stats_txt, "в блоке отсева видно число позиций")
    age_stale = w.table.item(1, 5).text()
    ok("устарел" in age_stale, f"возраст старой позиции содержит «устарел»: {age_stale!r}")
    ok(w.table.item(0, 5).text() == "свежие, 1,0 ч",
       "age_text свежей позиции используется как есть")
    ok("неизвестна" in w.table.item(1, 6).text(),
       "метка «дистанция от звезды неизвестна» в колонке ограничений")


def test_selection_actions():
    print("[6] Выбор строки: план закупки и установка в слот фита")
    w = make_widget()
    i1 = item_station()
    w.set_results([i1], {"stats": {}})
    ok(w.btn_shopping.isEnabled() is False, "без выбора «В план закупки» выключена")
    w.table.selectRow(0)
    ok(w.btn_shopping.isEnabled(), "после выбора строки «В план закупки» активна")
    shop_caps = []
    w.add_to_shopping_requested.connect(shop_caps.append)
    w.btn_shopping.click()
    ok(len(shop_caps) == 1 and shop_caps[0] == [i1] and shop_caps[0][0] is i1,
       "«В план закупки» эмитит список из 1 выбранной позиции")
    ok(w.selected_item() is i1, "selected_item() возвращает словарь выбранной строки")
    w.apply_slot_context({"category": "hardpoint", "slot_name": "H1"}, ship_label="Vulture")
    ok(w.btn_pick.isEnabled(), "со слотом и выбранной подходящей строкой «Поставить» активна")
    pick_caps = []
    w.module_pick_for_slot.connect(pick_caps.append)
    w.btn_pick.click()
    ok(len(pick_caps) == 1 and pick_caps[0]["module_item"] is i1
       and pick_caps[0]["slot_context"]["slot_name"] == "H1",
       "«Поставить в этот слот фита» эмитит {module_item, slot_context}")
    bad = item_merc()
    bad["slot_fit"] = {"fits": False, "reason_ru": "класс больше слота"}
    w.set_results([bad], {"stats": {}})
    w.table.selectRow(0)
    ok(w.btn_pick.isEnabled() is False,
       "при slot_fit.fits == False кнопка «Поставить в слот фита» выключена")


def test_error_results_and_status():
    print("[7] meta['error'], строка статуса, тултипы, ширина")
    w = make_widget()
    w.apply_slot_context({"category": "hardpoint"}, ship_label="Vulture")
    w.set_results([], {"error": "неизвестные координаты якоря"})
    ok("неизвестные координаты якоря" in w.stats_label.text(),
       "meta['error'] отображается в блоке отсева")
    ok(w.table.rowCount() == 0, "при пустом результате таблица пуста")
    ok(w.btn_pick.isEnabled() is False, "кнопка «Поставить» отключена при пустой выдаче")
    ok(w.btn_shopping.isEnabled() is False, "кнопка «В план закупки» отключена без выбора")
    w.set_status("Онлайн-проверка недоступна: режим без сети", warning=True)
    ok(w.status_label.text() == "Онлайн-проверка недоступна: режим без сети",
       "set_status(text, warning=True) выводит текст в строку статуса")
    controls = (w.name_edit, w.cls_combo, w.rating_combo, w.mount_combo,
                w.anchor_combo, w.age_combo, w.chk_only_cr, w.chk_keep_ls_unknown,
                w.chk_hide_installed, w.chk_pad, w.btn_search, w.btn_online,
                w.btn_pick, w.btn_shopping)
    ok(all(c.toolTip().strip() for c in controls), "тултипы всех ключевых контролов непустые")
    w.resize(1000, 700)
    mw = w.minimumSizeHint().width()
    ok(mw <= 1150, f"minimumSizeHint().width()={mw} <= 1150 (компактная вёрстка)")


def test_dialog_factory():
    print("[8] Фабрика create_module_finder_dialog (без exec())")
    dlg = create_module_finder_dialog()
    try:
        ok(dlg.windowTitle() == "Найти модуль для слота…", "заголовок диалога")
        inner = dlg.findChild(ModuleFinderWidget)
        ok(inner is not None, "внутри диалога жив виджет ModuleFinderWidget")
        dlg.resize(1100, 700)
        dlg.show()
        ok(dlg.size().width() >= 1000, f"диалог принимает размер 1100x700: {dlg.size().width()}")
    finally:
        dlg.close()
        dlg.deleteLater()
    dlg2 = create_module_finder_dialog(slot_context={"category": "utility"}, ship_label="Vulture")
    try:
        inner2 = dlg2.findChild(ModuleFinderWidget)
        ok(inner2 is not None and "Контекст" in inner2.ctx_label.text(),
           "фабрика применяет slot_context к виджету")
    finally:
        dlg2.close()
        dlg2.deleteLater()


def main():
    app = QApplication.instance() or QApplication([])
    for fn in (test_signature_contract, test_defaults_and_toggles,
               test_search_signals, test_slot_context_and_anchor,
               test_set_results_rendering, test_selection_actions,
               test_error_results_and_status, test_dialog_factory):
        fn()
    for w in WIDGETS:
        w.close()
        w.deleteLater()
    app.processEvents()
    if FAILURES:
        print(f"RESULT: FAIL — {len(FAILURES)} провалов")
        for m in FAILURES:
            print("  -", m)
        sys.exit(1)
    print("RESULT: OK — все проверки W3-J4 зелёные")
    sys.exit(0)


if __name__ == "__main__":
    main()