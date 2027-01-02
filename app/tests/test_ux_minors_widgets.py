# -*- coding: utf-8 -*-
"""Тесты UX-мелочей U1-B (2027-01-02, _expert_reports/20270102-followup):
m1 — читаемые заголовки колонок (полный текст помещается + тултип заголовка);
m2 — поиск модулей: пояснение «нет данных кэша» только когда причина —
пустой источник, а не фильтры;
бейдж «Merc» в таблице тиров — только по фактическим данным каталога.

Все проверки — offscreen Qt: 0 сети, 0 БД, НИ ОДНОГО вызова exec().
Изоляция профиля/журнала — до импорта PySide6 (образец — test_ui_module_finder).
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

_TMP = tempfile.TemporaryDirectory(prefix="ed_ux_minors_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "userdata")
JDIR = Path(_TMP.name) / "journal"
JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(JDIR)

from PySide6.QtGui import QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ui_fit_tiers import (  # noqa: E402
    MERC_BADGE_TEXT,
    FitTiersWidget,
)
from app.ui_module_finder import (  # noqa: E402
    FINDER_HEADERS,
    ModuleFinderWidget,
)
from app.ui_system_overview import (  # noqa: E402
    SystemOverviewWidget,
    WATCH_HEADERS,
)

FAILURES = []
WIDGETS = []


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def make(widget):
    WIDGETS.append(widget)
    return widget


def _merc_module(symbol="Int_PowerDistributor_Size6_Class5"):
    """Модуль с фактическим признаком Merc в каталожных данных (ed.db-форма:
    extra.preEngineered.availability=MercCoin + mercCoin)."""
    return {"name": "Power Distributor — Support Focused", "symbol": symbol,
            "extra": {"preEngineered": {"availability": "MercCoin",
                                        "mercCoin": 500}}}


def _cr_module(symbol="Int_DriveCarger_Size4_Class2"):
    return {"name": "Drive Carger", "symbol": symbol, "extra": {}}


def _pos(mod, fitted=True):
    return {"fitted": fitted, "module": mod, "symbol": mod.get("symbol"),
            "name": mod.get("name")}


def _row(step, positions, **extra):
    row = {"tier": step, "step_display": step, "positions": positions,
           "cell_zero_cr": "1 000 CR", "cell_topup_cr": "500 CR",
           "metric_display": "x", "metric_delta_display": "y",
           "energy_mass_display": "z", "notes": ""}
    row.update(extra)
    return row


# ---------------------------------------------------------------- m1
def test_m1_module_finder_headers():
    print("[1] m1: поиск модулей — заголовки колонок читаемы")
    w = make(ModuleFinderWidget())
    hdr = w.table.horizontalHeader()
    fm = hdr.fontMetrics()
    for col, expected in enumerate(FINDER_HEADERS):
        item = w.table.horizontalHeaderItem(col)
        ok(item is not None and item.text() == expected,
           "колонка %d: заголовок «%s»" % (col, expected))
        width = w.table.columnWidth(col)
        need = fm.horizontalAdvance(expected)
        ok(width >= need,
           "колонка %d «%s»: ширина %d >= полная ширина текста %d px" %
           (col, expected, width, need))
        tip = item.toolTip() if item is not None else ""
        ok(bool(tip.strip()), "колонка %d «%s»: тултип заголовка непуст" %
           (col, expected))


def test_m1_watchlist_headers():
    print("[2] m1: Watchlist — заголовки колонок читаемы")
    w = make(SystemOverviewWidget())
    tbl = w.results_table
    hdr = tbl.horizontalHeader()
    fm = hdr.fontMetrics()
    for col, expected in enumerate(WATCH_HEADERS):
        item = tbl.horizontalHeaderItem(col)
        ok(item is not None and item.text() == expected,
           "колонка %d: заголовок «%s»" % (col, expected))
        width = tbl.columnWidth(col)
        need = fm.horizontalAdvance(expected)
        ok(width >= need,
           "колонка %d «%s»: ширина %d >= полная ширина текста %d px" %
           (col, expected, width, need))
        tip = item.toolTip() if item is not None else ""
        ok(bool(tip.strip()), "колонка %d «%s»: тултип заголовка непуст" %
           (col, expected))


# ---------------------------------------------------------------- m2
def test_m2_empty_cache_hint():
    print("[3] m2: пустой результат без отсева — пояснение «нет данных кэша»")
    w = make(ModuleFinderWidget())
    w.set_results([], {"stats": {}})
    txt = w.stats_label.text()
    ok("Показано позиций: 0" in txt, "статус сохраняет число позиций")
    ok("Нет данных кэша" in txt, "появление «Нет данных кэша»")
    ok("Обновить наличие онлайн" in txt, "указана кнопка синхронизации")
    ok("Найти по сохранённым данным" in txt, "указан порядок повторного поиска")


def test_m2_filters_no_cache_hint():
    print("[4] m2: пустой результат из-за фильтров — БЕЗ пояснения про кэш")
    w = make(ModuleFinderWidget())
    w.set_results([], {"stats": {"pad_excluded": 3, "jumps_excluded": 2}})
    txt = w.stats_label.text()
    ok("Нет данных кэша" not in txt, "фильтры: «Нет данных кэша» НЕ добавляется")
    ok("Отфильтровано по условиям" in txt, "причина — отсев по фильтрам названа")
    w.set_results([], {"stats": {"scope_excluded": 7}})
    txt2 = w.stats_label.text()
    ok("Нет данных кэша" not in txt2, "scope-отсев: без пояснения про кэш")
    ok("вне охвата поиска" in txt2, "scope-отсев назван честно")


def test_m2_name_filter_dual_cause():
    print("[5] m2: активный фильтр названия — обе причины названы честно")
    w = make(ModuleFinderWidget())
    w.name_edit.setText("Pulse Laser")
    w.set_results([], {"stats": {}})
    txt = w.stats_label.text()
    ok("фильтр по названию" in txt, "названа возможная причина — фильтр названия")
    ok("Нет данных кэша" not in txt,
       "одностороннее «Нет данных кэша» при активном фильтре названия НЕ "
       "выдумывается")
    w.set_results([], {"stats": {"age_excluded": 4}})
    txt2 = w.stats_label.text()
    ok("Нет данных кэша" not in txt2 and "фильтр по названию" not in txt2,
       "засчитанный отсев (age) перекрывает обе догадки — только «Отфильтровано»")


def test_m2_nonempty_no_hint():
    print("[6] m2: непустой результат — пояснение про кэш не нужно")
    w = make(ModuleFinderWidget())
    w.set_results([{"label": "Pulse Laser I", "price": 1234}], {"stats": {}})
    txt = w.stats_label.text()
    ok("Показано позиций: 1" in txt, "позиции показаны")
    ok("Нет данных кэша" not in txt, "без пояснения про кэш")


# ---------------------------------------------------------------- бейдж Merc
def _flat(tip: str) -> str:
    """Тултип после normalize_tooltip может содержать ZWSP и переносы строк
    (обрезки нет, только переносы) — сравниваем по «склеенному» тексту."""
    return " ".join(tip.replace("\u200b", "").split())


def test_merc_badge_marked():
    print("[7] бейдж «Merc»: модуль из Merc-каталога помечен, обычный — нет")
    w = make(FitTiersWidget())
    rows = [
        _row("Ваш корабль сейчас (Loadout)",
             [_pos(_cr_module()), _pos(_merc_module())],
             is_current_loadout=True),
        _row("T0", [_pos(_merc_module()), _pos(_cr_module())]),
        _row("T1", [_pos(_merc_module("Int_ModuleReinforcement_Size5_Class2")),
                    _pos(_merc_module("Hpt_PulseLaser_Fixed_Small"))]),
        _row("T2", [_pos(_cr_module())]),
    ]
    w.set_comparison_data({"rows": rows})
    from app.ui_fit_tiers import MERC_COLUMN
    ok(w.table.horizontalHeaderItem(MERC_COLUMN).text() == "Merc",
       "заголовок колонки — «Merc»")
    ok(w.table.item(1, MERC_COLUMN).text() == MERC_BADGE_TEXT,
       "строка T0 с 1 Merc-модулем — бейдж «Merc»")
    ok(w.table.item(2, MERC_COLUMN).text() == "Merc ×2",
       "строка T1 с 2 Merc-модулями — бейдж «Merc ×2»")
    ok(w.table.item(3, MERC_COLUMN).text() == "",
       "строка T2 без Merc-модулей — бейджа нет")
    ok(w.table.item(0, MERC_COLUMN).text() == MERC_BADGE_TEXT,
       "Loadout-строка с Merc-модулем тоже помечена (факт, а не режим)")
    # не зависит от галочки особого доступа
    w.chk_special.setChecked(True)
    ok(w.table.item(1, MERC_COLUMN).text() == MERC_BADGE_TEXT,
       "бейдж не зависит от галочки «Разрешить модули за Merc Coins»")
    w.chk_special.setChecked(False)


def test_merc_badge_tooltip():
    print("[8] бейдж «Merc»: tooltip корректен, «ARX» в подписях нет")
    w = make(FitTiersWidget())
    rows = [_row("T0", [_pos(_merc_module())])]
    w.set_comparison_data({"rows": rows})
    from app.ui_fit_tiers import MERC_COLUMN
    item = w.table.item(0, MERC_COLUMN)
    tip = _flat(item.toolTip())
    ok("Merc Coin — валюта Operations, не ARX" in tip,
       "tooltip: пояснение про Merc Coin / Operations")
    ok("справку «Merc Coins…»" in tip, "tooltip: отсылка к справке «Merc Coins…»")
    ok("Power Distributor — Support Focused" in tip,
       "tooltip: перечислены Merc-модули ступени")
    htip = _flat(w.table.horizontalHeaderItem(MERC_COLUMN).toolTip())
    ok("Merc Coins" in htip, "тултип заголовка колонки «Merc» непустой")
    # «ARX» никогда как подпись/текст ячейки (в tooltip допустимо «не ARX»)
    arx_cells = []
    for r in range(w.table.rowCount()):
        for c in range(w.table.columnCount()):
            it = w.table.item(r, c)
            if it is not None and "ARX" in it.text():
                arx_cells.append((r, c, it.text()))
    ok(not arx_cells, "в текстах ячеек «ARX» не встречается: %s" % (arx_cells,))


def test_merc_badge_unfitted_ignored():
    print("[9] бейдж «Merc»: unequipped-позиции не считаются")
    w = make(FitTiersWidget())
    rows = [_row("T0", [_pos(_merc_module(), fitted=False),
                        _pos(_cr_module())])]
    w.set_comparison_data({"rows": rows})
    from app.ui_fit_tiers import MERC_COLUMN
    ok(w.table.item(0, MERC_COLUMN).text() == "",
       "Merc-модуль не установлен в слот — бейджа нет")


def main():
    app = QApplication.instance() or QApplication([])
    for fn in (test_m1_module_finder_headers, test_m1_watchlist_headers,
               test_m2_empty_cache_hint, test_m2_filters_no_cache_hint,
               test_m2_name_filter_dual_cause, test_m2_nonempty_no_hint,
               test_merc_badge_marked, test_merc_badge_tooltip,
               test_merc_badge_unfitted_ignored):
        fn()
    for w in WIDGETS:
        w.close()
        w.deleteLater()
    app.processEvents()
    if FAILURES:
        print("RESULT: FAIL — %d провалов" % len(FAILURES))
        for m in FAILURES:
            print("  -", m)
        sys.exit(1)
    print("RESULT: OK — все проверки U1-B (m1, m2, бейдж Merc) зелёные")
    sys.exit(0)


if __name__ == "__main__":
    main()