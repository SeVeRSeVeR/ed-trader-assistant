# -*- coding: utf-8 -*-
"""UI-тесты виджета подвкладки «Тиры по цели» `app/ui_fit_tiers.py` (W2-J6).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_ui_fit_tiers.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen и изолированные
ED_TRADER_USER_DATA/ED_JOURNAL_DIR до импортов PySide6/app — образец
шапки test_ui_equipment.py).

Покрытие (DOD W2-J6 п.4): UserRole-совпадение строк и зафиксированные ключи
колонок; переключение price_mode меняет только колонку цены без
recalc_requested; строка Loadout → selected_tier() None + кнопка «Применить»
disabled + click без сигнала; строка T1 → ровно по одному сигналу с правильным
tier/positions/покупками (правило topup_shopping_positions); current_params по
умолчанию / «без лимита CR» / монтаж 'T' / клик «Рассчитать ступени»;
непустые тултипы; layout при resize(1000, 700) без исключений; закрытие
виджетов в конце. Модальных окон виджет не открывает — зависаний нет.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

_TMP = tempfile.TemporaryDirectory(prefix="ed_ui_fit_tiers_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "userdata")
JDIR = Path(_TMP.name) / "journal"
JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(JDIR)

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ui_fit_tiers import (  # noqa: E402
    BEST_TIER_BG,
    NOTES_COLUMN,
    PRICE_COLUMN,
    FitTiersWidget,
)

FAILURES = []
CHECKS = 0

PRESETS = [("cqb", "PvE-фарм"), ("pvp", "ПвП-дуэль")]
TARGETS = [("ship_anaconda", "Anaconda"), ("ship_cutter", "Cutter")]

T1_POSITIONS = [{"slot": "LargeHardpoint1", "module": "M1"},
                {"slot": "LargeHardpoint2", "module": "M2"}]
T1_SHOP = [{"name": "Module A", "count": 2, "system": "Hip 10216"},
           {"name": "Module B", "count": 1}]
T1_TOPUP_SHOP = [{"name": "Module A (докупка)", "count": 1}]


def _row(tier, **kw):
    base = {
        "tier": tier,
        "positions": [],
        "metrics": {},
        "cell_zero_cr": f"{tier}: цена с нуля",
        "cell_topup_cr": f"{tier}: цена докупки",
        "step_display": f"Ступень {tier}" if tier else "Ваш корабль сейчас",
        "metric_display": "щиты 1200",
        "metric_delta_display": "+5%",
        "energy_mass_display": "4.2 МВт / 120 т",
        "notes": "примечание",
        "shopping_positions": list(T1_SHOP),
    }
    base.update(kw)
    return base


ROWS = [
    _row("", is_current_loadout=True, shopping_positions=[]),
    _row("T0"),
    _row("T1", positions=list(T1_POSITIONS),
         topup_shopping_positions=list(T1_TOPUP_SHOP)),
    _row("T3a"),
]

ROW_KEYS = {
    "tier", "positions", "metrics", "cell_zero_cr", "cell_topup_cr",
    "step_display", "metric_display", "metric_delta_display",
    "energy_mass_display", "notes", "shopping_positions",
}

# W5-J1: позиция с Merc-модулем (Marker в dict — Merc-признак без ed.db;
# CR-альтернатива ищется в ed.db по symbol, как в fit_merc_compare).
MERC_POS = {
    "key": "IntPD6", "label": "Power Distributor", "kind": "internal",
    "fitted": True, "symbol": "Int_PowerDistributor_Size6_Class5",
    "module": {
        "name": "Support Focused",
        "symbol": "Int_PowerDistributor_Size6_Class5",
        "extra": {"mercCoin": 550,
                  "preEngineered": {"availability": "MercCoin"}},
    },
}
ROWS_MERC = [
    _row("", is_current_loadout=True, shopping_positions=[]),
    _row("T1", positions=[MERC_POS]),
]
ED_DB = ROOT / "knowledge" / "ed.db"


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def new_widget(with_data=True):
    w = FitTiersWidget()
    w.set_presets(PRESETS)
    w.set_target_ships(TARGETS)
    if with_data:
        w.set_comparison_data({"rows": ROWS})
    return w


def close(w):
    w.close()
    w.deleteLater()
    QApplication.processEvents()


def test_userrole_rows_and_keys():
    w = new_widget()
    try:
        check(w.table.rowCount() == 4, "таблица содержит 4 строки")
        for i, row in enumerate(ROWS):
            item = w.table.item(i, 0)
            check(item is not None
                  and item.data(Qt.ItemDataRole.UserRole) == row,
                  f"item({i}, 0).data(UserRole) совпадает со словарём строки")
        for i, row in enumerate(ROWS):
            check(ROW_KEYS <= set(row),
                  f"строка {i} содержит зафиксированные ключи колонок")
        check(w.table.isSortingEnabled() is False,
              "setSortingEnabled(False): лестница не перемешивается")
        check(w.table.item(0, PRICE_COLUMN).text()
              == ROWS[0]["cell_zero_cr"],
              "ячейка цены заполнена из cell_zero_cr (режим по умолчанию)")
    finally:
        close(w)


def test_price_mode_switch_no_recalc():
    w = new_widget()
    try:
        emitted = []
        w.recalc_requested.connect(emitted.append)
        w.price_mode_combo.setCurrentIndex(1)  # 'topup'
        check(w.table.item(1, PRICE_COLUMN).text()
              == ROWS[1]["cell_topup_cr"],
              "режим 'topup': ячейка цены показывает cell_topup_cr")
        w.price_mode_combo.setCurrentIndex(0)  # обратно 'zero'
        check(w.table.item(1, PRICE_COLUMN).text()
              == ROWS[1]["cell_zero_cr"],
              "возврат в 'zero': ячейка цены снова cell_zero_cr")
        check(emitted == [],
              "переключение price_mode НЕ эмитит recalc_requested")
    finally:
        close(w)


def test_loadout_row_no_apply():
    w = new_widget()
    try:
        # пустая таблица: кнопки действий неактивны
        w0 = new_widget(with_data=False)
        check(not w0.btn_apply.isEnabled()
              and not w0.btn_shopping.isEnabled()
              and not w0.btn_compare.isEnabled(),
              "при пустой таблице кнопки действий disabled")
        close(w0)

        emitted = []
        w.apply_tier_requested.connect(emitted.append)
        w.table.selectRow(0)  # строка Loadout
        check(w.selected_tier() is None,
              "Loadout: selected_tier() возвращает None")
        check(not w.btn_apply.isEnabled(),
              "Loadout: кнопка «Применить тир в фит» disabled")
        w.btn_apply.click()
        check(emitted == [],
              "Loadout: click() НЕ эмитит apply_tier_requested")
        check(w.status_label.wordWrap() is True,
              "статус — немодалый QLabel с wordWrap")
    finally:
        close(w)


def test_tier_selection_signals():
    w = new_widget()
    try:
        apply_trap, shop_trap, cmp_trap = [], [], []
        w.apply_tier_requested.connect(apply_trap.append)
        w.shopping_requested.connect(shop_trap.append)
        w.compare_stats_requested.connect(cmp_trap.append)
        w.table.selectRow(2)  # строка T1
        check(w.btn_apply.isEnabled() and w.btn_shopping.isEnabled()
              and w.btn_compare.isEnabled(),
              "T1: все кнопки действий enabled")
        # режим 'zero' (по умолчанию)
        w.btn_apply.click()
        w.btn_shopping.click()
        w.btn_compare.click()
        check(len(apply_trap) == 1 and apply_trap[0]["tier"] == "T1"
              and apply_trap[0]["positions"] == T1_POSITIONS,
              "apply_tier_requested: ровно один сигнал, tier/positions T1")
        check(len(shop_trap) == 1
              and shop_trap[0] == ROWS[2]["shopping_positions"],
              "режим 'zero': shopping_requested = shopping_positions")
        check(len(cmp_trap) == 1 and cmp_trap[0]["tier"] == "T1",
              "compare_stats_requested: ровно один сигнал со словарём T1")
        # режим 'topup': приоритет topup_shopping_positions
        w.price_mode_combo.setCurrentIndex(1)
        shop_trap.clear()
        w.btn_shopping.click()
        check(len(shop_trap) == 1
              and shop_trap[0] == ROWS[2]["topup_shopping_positions"],
              "режим 'topup': shopping_requested = topup_shopping_positions")
        # строка без topup-плана → fallback на shopping_positions
        w.table.selectRow(3)  # T3a
        shop_trap.clear()
        w.btn_shopping.click()
        check(len(shop_trap) == 1
              and shop_trap[0] == ROWS[3]["shopping_positions"],
              "T3a без topup_shopping_positions: fallback shopping_positions")
    finally:
        close(w)


def test_current_params_and_recalc():
    w = new_widget()
    try:
        p = w.current_params()
        check(p["allow_special_currency"] is False,
              "allow_special_currency по умолчанию False")
        check(p["preset_key"] == "cqb",
              "preset_key = userData первого пресета")
        check(p["target_ship_id"] == "ship_anaconda",
              "target_ship_id = userData первого корабля цели")
        check(p["price_mode"] == "zero" and isinstance(p["budget_cr"], int),
              "price_mode 'zero', budget_cr — число из спинбокса")
        w.chk_no_limit.setChecked(True)
        check(w.current_params()["budget_cr"] is None,
              "чекбокс «Без лимита CR» → budget_cr is None")
        w.chk_no_limit.setChecked(False)
        for idx in range(w.mount_combo.count()):
            if w.mount_combo.itemData(idx) == "T":
                w.mount_combo.setCurrentIndex(idx)
        check(w.current_params()["preferred_mount"] == "T",
              "монтаж 'T' через userData → preferred_mount == 'T'")
        emitted = []
        w.recalc_requested.connect(emitted.append)
        w.btn_recalc.click()
        check(len(emitted) == 1
              and emitted[0] == w.current_params()
              and emitted[0]["preferred_mount"] == "T",
              "клик «Рассчитать ступени» эмитит recalc_requested "
              "с актуальным current_params()")
    finally:
        close(w)


def test_tooltips_nonempty():
    w = new_widget()
    try:
        for btn in (w.btn_apply, w.btn_shopping, w.btn_compare, w.btn_recalc,
                    w.btn_merc_help):
            check(bool(btn.toolTip()),
                  f"тултип кнопки «{btn.text()}» непустой")
        for combo in (w.preset_combo, w.mount_combo, w.price_mode_combo,
                      w.target_combo):
            check(bool(combo.toolTip()),
                  "тултип комбобокса непустой")
        check("Merc Coins" in w.chk_special.toolTip(),
              "тултип чекбокса особого доступа содержит «Merc Coins»")
    finally:
        close(w)


def test_merc_help_button():
    """W5-J1 DOD п.3: кнопка «Справка… (Merc Coins)» рядом с галочкой
    строит немодалый диалог справки БЕЗ сети (текст механики Operations
    + сравнение по модулям фита)."""
    w = new_widget()
    try:
        check(w.btn_merc_help.text() == "Справка… (Merc Coins)",
              "кнопка «Справка… (Merc Coins)» создана")
        emitted = []
        w.recalc_requested.connect(emitted.append)
        w.btn_merc_help.click()
        dlg = w._merc_help_dialog
        check(dlg is not None and dlg.isVisible(),
              "клик открывает диалог справки (show, без exec)")
        check(dlg is not None and not dlg.isModal(),
              "диалог НЕ модальный (регламент виджета: без modal exec)")
        text = w._merc_help_edit.toPlainText()
        check("Operations" in text and "Merc Coin" in text,
              "текст справки содержит механику Operations/Merc Coins")
        check("четверг" in text,
              "текст справки содержит сброс кана по четвергам")
        first = dlg
        w.btn_merc_help.click()
        check(w._merc_help_dialog is first,
              "повторный клик переиспользует тот же диалог")
        check(emitted == [], "клик по Справке НЕ эмитит recalc_requested")
    finally:
        close(w)


def test_merc_notes_toggle_special():
    """W5-J1 DOD п.1/2/5: при включённой галочке Merc-позиция получает
    примечание с дельтой и CR-альтернативой; при выключенной колонка
    «Примечания» не меняется (старое поведение)."""
    w = FitTiersWidget()
    w.set_presets(PRESETS)
    w.set_target_ships(TARGETS)
    w.set_comparison_data({"rows": ROWS_MERC})
    try:
        emitted = []
        w.recalc_requested.connect(emitted.append)
        base = ROWS_MERC[1]["notes"]
        check(w.table.item(1, NOTES_COLUMN).text() == base,
              "галочка выключена: примечания без Merc-хвоста (DOD п.5)")
        w.chk_special.setChecked(True)
        text = w.table.item(1, NOTES_COLUMN).text()
        check(text.startswith(base),
              "галочка включена: базовое примечание сохранено")
        check("Merc" in text and "CR-альтернатива" in text,
              "Merc-примечание содержит дельту и CR-альтернативу (DOD п.1/2)")
        if ED_DB.exists():
            check("Power Distributor" in text and "550" in text,
                  "CR-альтернатива из ed.db: Power Distributor, 550 Merc Coins")
        w.chk_special.setChecked(False)
        check(w.table.item(1, NOTES_COLUMN).text() == base,
              "выключение галочки возвращает исходные примечания")
        check(emitted == [],
              "переключение галочки НЕ эмитит recalc_requested")
    finally:
        close(w)


def test_best_tier_highlight():
    """W5-J2 DOD п.2: «выгодная» ступень (минимум CR за Δметрики)
    подсвечивается в таблице; строки без числовых данных подсветки не
    получают (старое поведение)."""
    rows = [
        _row("", is_current_loadout=True, shopping_positions=[]),
        _row("T1", delta_step_cost_cr=100_000, delta_metric=10),
        _row("T2", delta_step_cost_cr=500_000, delta_metric=100),
        _row("T3", delta_step_cost_cr=2_000_000, delta_metric=100),
    ]
    w = FitTiersWidget()
    w.set_presets(PRESETS)
    w.set_target_ships(TARGETS)
    w.set_comparison_data({"rows": rows})
    try:
        check(w.best_tier_row_index() == 2,
              "индекс «выгодной» ступени: T2 (5 000 CR за Δметрики — минимум)")
        hl = w.table.item(2, 0).background().color()
        check(hl.isValid() and hl.name() == BEST_TIER_BG.name(),
              "ячейки ступени T2 подсвечены фоном «выгодной» ступени")
        check(all(w.table.item(2, col).background().color().isValid()
                  for col in range(w.table.columnCount())),
              "подсветка покрывает все колонки подсвеченной строки")
        other = w.table.item(0, 0).background()
        check(other.style() == Qt.BrushStyle.NoBrush,
              "остальные строки без подсветки ( brush не задан, NoBrush)")
        # строки без числовых полей (старые данные) — подсветки нет, ошибок нет
        w.set_comparison_data({"rows": ROWS})
        check(w.best_tier_row_index() is None
              and w.table.item(1, 0).background().style()
              == Qt.BrushStyle.NoBrush,
              "строки без cost/delta-полей: подсветки нет, виджет не падает")
    finally:
        close(w)


def test_layout_resize_1000():
    w = new_widget()
    try:
        w.resize(1000, 700)
        w.show()
        QApplication.processEvents()
        check(w.layout() is not None and w.table.rowCount() == 4,
              "resize(1000, 700)+show()+processEvents() без исключений, "
              "layout цел")
    finally:
        close(w)


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    app = QApplication.instance() or QApplication([])
    for t in tests:
        print("=== %s ===" % t.__name__)
        t()
    QApplication.processEvents()
    if FAILURES:
        print("RESULT: FAIL — %d из %d проверок: %s"
              % (len(FAILURES), CHECKS, "; ".join(FAILURES)))
        return 1
    print("RESULT: PASS — %d проверок в %d тестах" % (CHECKS, len(tests)))
    return 0


if __name__ == "__main__":
    sys.exit(main())