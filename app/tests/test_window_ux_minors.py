"""Тесты косметических UX-правок app/window.py (m3/m6/m7 из UX-ревью
_expert_reports/20270102-fit-night/final-ux-review.md, 2027-01-02).

m3 — подсказка «Двойной клик или Enter по строке…» в «Поиске контрактов»:
скрыта при пустой таблице выдачи, видима при непустой (v1 и региональная
таблицы; начальное состояние честное).
m6 — колесо мыши над комбобоксом: без фокуса Wheel-событие игнорируется
(_ComboWheelGuard + фабрика _new_combo), в фокусе — обычное поведение Qt.
m7 — контекстное меню фита «Прокачка модуля…/Синтез расходника…»: при
наличии данных (реальные датасеты data/engineering/, data/synthesis/ и
каталог) — переход на подвкладку 5/7 и ЗАПОЛНЕННЫЙ расчёт; без данных —
честный статус-строка без переключения подвкладки. Индексы подвкладок целы
(count=7, widget(5) is ft_tiers_widget).

Сеть не используется: только локальный каталог/датасеты. Изоляция:
QT_QPA_PLATFORM=offscreen + временные ED_TRADER_USER_DATA / ED_JOURNAL_DIR
до импорта PySide6 (образец — test_ui_wave3_integration.py).
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

_TMP = tempfile.TemporaryDirectory(prefix="ed_ui_ux_minors_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "userdata")
JDIR = Path(_TMP.name) / "journal"
JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(JDIR)

from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import app.window as wm  # noqa: E402
from app import module_slot_fit  # noqa: E402
from app.data_layer import DataLayer  # noqa: E402
from app.settings import AppSettings  # noqa: E402
from app.trade_engine import InterstellarOffer, TradeOffer  # noqa: E402

FAILURES = []


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def _wheel(delta: int) -> QWheelEvent:
    return QWheelEvent(QPointF(10, 10), QPoint(0, 0), QPoint(0, 0),
                       QPoint(0, delta), Qt.MouseButton.NoButton,
                       Qt.KeyboardModifier.NoModifier,
                       Qt.ScrollPhase.NoScrollPhase, False)


def _trade_offer() -> TradeOffer:
    """Минимальный валидный контракт v1 для _populate_results (данные
    тестовые; формат — app/trade_engine.TradeOffer)."""
    return TradeOffer(
        buy_station_id=1, buy_station_name="Покупка Стация",
        buy_system_id64=101, sell_station_id=2,
        sell_station_name="Продажа Стация", sell_system_id64=202,
        symbol="gold", commodity_name="Gold", category="Metals",
        unit_margin_cr=100, margin_pct=5.0, volume_t=10, profit_cr=1000,
        hops=0, distance_ly=None, time_min=30.0, cr_per_h=2000.0,
        legs=2, data_age_h=1.0, data_date="2027-01-01", source="test",
        age_flag="fresh")


def _interstellar_offer() -> InterstellarOffer:
    return InterstellarOffer(
        buy_station_id=1, buy_station_name="Покупка Стация",
        buy_system_name="Система А", buy_system_id64=101,
        sell_station_id=2, sell_station_name="Продажа Стация",
        sell_system_name="Система Б", sell_system_id64=202,
        symbol="gold", commodity_name="Gold", category="Metals",
        unit_margin_cr=100, margin_pct=5.0, volume_t=10, profit_cr=1000,
        hops=1, distance_ly=10.0, time_min=30.0, cr_per_h=2000.0,
        legs=2, data_age_h=1.0, data_date="2027-01-01", source="test",
        age_flag="fresh")


def _test_m3(win) -> None:
    print("[m3] подсказка «Поиск контрактов» синхронна с таблицей выдачи")
    hint = win.results_hint_label
    ok(hint.isHidden(),
       "m3: начальное состояние — подсказка скрыта (таблицы пустые)")
    win._populate_results([_trade_offer()])
    ok(win.results_table.rowCount() == 1
       and win.states.currentWidget() is win._results_page
       and not hint.isHidden(),
       "m3: v1-таблица с строкой — подсказка видима")
    win._populate_results([])
    ok(hint.isHidden()
       and win.states.currentWidget() is win._empty_page,
       "m3: пустая выдача (нулевые маршруты) — подсказка скрыта")
    row = SimpleNamespace(offer=_interstellar_offer(),
                          buy_price=10000, sell_price=11000)
    win._populate_region_results([row])
    win.states.setCurrentWidget(win._region_results_page)
    ok(win.region_table.rowCount() == 1 and not hint.isHidden(),
       "m3: региональная таблица со строкой — подсказка видима")
    win.region_table.setRowCount(0)
    ok(hint.isHidden(),
       "m3: региональная таблица очищена — подсказка скрыта")
    win.states.setCurrentWidget(win._empty_page)


def _test_m6(win) -> None:
    print("[m6] колесо мыши над комбобоксом только в фокусе")
    # Комбобокс окна БЕЗ фокуса: колесо игнорируется (оба направления;
    # индекс НЕ трогаем — у пресет-комбо есть побочные обработчики).
    wc = win.ft_preset_combo
    if wc.count() >= 2:
        idx0 = wc.currentIndex()
        QApplication.sendEvent(wc, _wheel(-120))
        QApplication.sendEvent(wc, _wheel(120))
        ok(wc.currentIndex() == idx0,
           "m6: колесо над комбобоксом окна без фокуса значение не меняет")
    else:
        ok(False, "m6: у ft_preset_combo меньше 2 пунктов — проверка не выполнена")
    # Механизм на показанном комбобоксе: без фокуса — игнор, в фокусе —
    # обычное поведение Qt (значение меняется).
    c = wm._new_combo()
    c.addItem("A")
    c.addItem("B")
    c.setCurrentIndex(0)
    c.show()
    app = QApplication.instance()
    app.processEvents()
    c.clearFocus()
    app.processEvents()
    QApplication.sendEvent(c, _wheel(-120))
    ok(c.currentIndex() == 0,
       "m6: показанный комбобокс без фокуса — колесо игнорируется")
    c.setFocus()
    app.processEvents()
    ok(c.hasFocus(), "m6: предусловие — комбобокс в фокусе")
    QApplication.sendEvent(c, _wheel(-120))
    ok(c.currentIndex() == 1,
       "m6: колесо над комбобоксом В ФОКУСЕ меняет значение (обычное Qt)")
    c.close()
    c.deleteLater()
    app.processEvents()


def _test_m7(win, dl) -> None:
    print("[m7] контекстное меню фита: позитивный сценарий и честные статусы")
    ft = win.ft_subtabs
    ok(ft.count() == 7
       and ft.widget(5) is win.ft_tiers_widget
       and ft.widget(4) is win._ft_eng_calc_widget
       and ft.widget(6) is win._synthesis_resources_widget,
       "m7: индексы подвкладок целы (count=7, widget(5) — тиры)")
    positions = (win._fit_result or {}).get("positions") or []
    msgs = []
    win._ft_status_line = lambda t: msgs.append(str(t))

    # --- Инженерия: позитивный сценарий на РЕАЛЬНОМ датасете ---
    eng_row = next((i for i, p in enumerate(positions)
                    if p.get("fitted") and p.get("module")
                    and win.ft_eng_calc_module_combo.findData(
                        "pos:%d" % i) >= 0), None)
    ok(eng_row is not None,
       "m7: в фите есть позиция с чертежами (реальный датасет)")
    if eng_row is not None:
        ft.setCurrentIndex(0)
        msgs.clear()
        win._ft_eng_note_for_row(eng_row)
        ok(ft.currentIndex() == 4
           and ft.currentWidget() is win._ft_eng_calc_widget,
           "m7: инженерия — фокус на подвкладке «5. Инженерия-расчёт»")
        ok(win.ft_eng_calc_module_combo.currentData() == "pos:%d" % eng_row,
           "m7: инженерия — позиция выбран в комбо модулей")
        ok(win.ft_eng_calc_table.rowCount() > 0,
           "m7: инженерия — таблица «до/после» заполнена")
        ok(bool(win.ft_eng_calc_summary_label.text().strip()),
           "m7: инженерия — итоги расчёта заполнены")
        ok(not msgs, "m7: инженерия — позитивный сценарий без статус-строки")

    # --- Инженерия: нет данных в справочнике — честный статус, подвкладка
    # не переключается (патч справочника — образец test_ui_wave3 §6) ---
    with unittest.mock.patch.object(
            wm.engineering_lookup, "load_dataset",
            return_value={"blueprints": [], "meta": {}}):
        ft.setCurrentIndex(0)
        msgs.clear()
        win._ft_eng_note_for_row(eng_row if eng_row is not None else 0)
        ok(ft.currentIndex() == 0,
           "m7: инженерия без данных — подвкладка НЕ переключается")
        ok(any("нет подходящих модификаций" in m for m in msgs),
           "m7: инженерия без данных — прежний честный статус")

    # --- Инженерия: чертёж есть, но позиции нет в списке расчёта —
    # подвкладка не переключается (порядок m7: статус вместо пустой вкладки)
    win.ft_eng_calc_module_combo.clear()
    ft.setCurrentIndex(0)
    msgs.clear()
    with unittest.mock.patch.object(
            wm.fit_slot_notes, "slot_engineering_note",
            return_value={"can_engineer": True, "suggested_mod_name": None}):
        win._ft_eng_note_for_row(0)
    ok(ft.currentIndex() == 0,
       "m7: позиция вне списка расчёта — подвкладка НЕ переключается")
    ok(any("инженерии-расчёта" in m for m in msgs),
       "m7: позиция вне списка расчёта — честный статус")
    win._refresh_eng_calc()  # комбо модулей восстановлено из selections

    # --- Синтез: модуль без рецепта (энергетическое оружие) — статус ---
    ml_row = next((i for i, p in enumerate(positions)
                   if str((p.get("module") or {}).get("name") or "")
                   == "Mining Laser"), None)
    if ml_row is not None:
        ft.setCurrentIndex(0)
        msgs.clear()
        win._ft_synthesis_note_for_row(ml_row)
        ok(ft.currentIndex() == 0,
           "m7: синтез без данных — подвкладка НЕ переключается")
        ok(any("не предусмотрен" in m for m in msgs),
           "m7: синтез без данных — прежний честный статус")
    else:
        ok(False, "m7: в фите нет Mining Laser — проверка не выполнена")

    # --- Синтез: позитивный сценарий на РЕАЛЬНОМ датасете рецептов ---
    # Auto Field-Maintenance Unit (grp «am», рецепт afm_refill) ставится
    # штатной установкой в совместимый слот фита (каталог + слоты).
    afm = next((m for m in dl.get_equipment_catalog()["modules"]
                if m.get("symbol") == "Int_Repairer_Size1_Class5"), None)
    ok(afm is not None, "m7: каталог содержит Auto Field-Maintenance Unit")
    ship = win._ft_selected_ship() or {}
    target_i = None
    for i, p in enumerate(positions):
        if not (p.get("fitted") and p.get("module")):
            continue
        ctx = win._ft_slot_context(p, i)
        check = module_slot_fit.check_module_in_ship_slot(afm, ship.get("id"),
                                                          ctx)
        if isinstance(check, dict) and check.get("fits"):
            target_i = i
            break
    ok(target_i is not None, "m7: AFM помещается в один из слотов фита")
    if target_i is not None:
        ctx = win._ft_slot_context(positions[target_i], target_i)
        item = {"symbol": afm["symbol"], "name": afm.get("name"),
                "cls": afm["cls"], "rating": afm.get("rating"),
                "price": 1000, "market_id": 1, "station_name": "Тест Станция",
                "system_name": "TestAnchor"}
        win._on_finder_pick_for_slot({"module_item": item,
                                      "slot_context": ctx})
        ft.setCurrentIndex(0)
        msgs.clear()
        win._ft_synthesis_note_for_row(target_i)
        w = win._synth_widget()
        ok(ft.currentIndex() == 6 and ft.currentWidget() is w,
           "m7: синтез — фокус на подвкладке «7. Синтез и ресурсы»")
        ok(w.recipe_combo.currentData() == "afm_refill",
           "m7: синтез — рецепт AFM Refill выбран в комбо")
        ok(w.ingredients_table.rowCount() > 0,
           "m7: синтез — таблица материалов заполнена")
        ok(not msgs, "m7: синтез — позитивный сценарий без статус-строки")


if __name__ == "__main__":
    app = QApplication.instance() or QApplication([])
    dl = DataLayer()
    settings = AppSettings(player_system="TestAnchor", ship_name="Hauler",
                           cargo_capacity_t=20, jump_range_ly=14.0)
    win = wm.MainWindow(dl, settings, None)
    win.resize(1360, 900)
    win.ft_rebuild_fit()
    try:
        _test_m3(win)
        _test_m6(win)
        _test_m7(win, dl)
    finally:
        win.close()
        app.processEvents()

    if FAILURES:
        print("RESULT: FAIL (%d)" % len(FAILURES))
        sys.exit(1)
    print("RESULT: OK")
    sys.exit(0)