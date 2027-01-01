# -*- coding: utf-8 -*-
"""UI-тесты подвкладки «5. Инженерия-расчёт [ОЦЕНКА]» (задача N6, вечерний
batch 2026-12-29; расчётный слой — app/engineering_calc.py).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_engineering_calc_ui.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen и изолированные
ED_TRADER_USER_DATA/ED_JOURNAL_DIR до импортов PySide6/app — образец
test_engineering_ui_date.py).

Покрытие:
  (а) подвкладка №5 создана: имя дословно «5. Инженерия-расчёт [ОЦЕНКА]»,
      тултип непустой и ≤ 80 симв.; имена подвкладок 1-4 НЕ сдвинуты;
  (б) плашка-источник содержит дату/коммит датасета + обязательную метку
      «игровая сверка не выполнена» (прецедент 1.1.0 — version_info.py:49-56);
  (в) рабочий сценарий (синтетический фит + РЕАЛЬНЫЙ каталог ed.db mode=ro +
      реальные датасет/таксономия): выбор модуля/модификации/ступени заполняет
      таблицу диапазонов «до/после» и блок итогов с меткой [ОЦЕНКА];
      дубли Weapon_Overcharged видны обеими записями («вариант 1/2», «2/2»);
  (г) честный fallback: таксономия недоступна (мок) — текст дословно, комбо
      отключены, таблица пуста; датасет недоступен (мок) — свой текст;
      исключений наружу нет;
  (д) инвариант OI-6/вердикт 07 §1.2: операции экрана расчёта НЕ меняют
      итоги базового фита (ft_summary_label/ft_power_label/ft_comp_label).

Если ed.db или датасет отсутствуют — проверка (в) печатает «ОЖИДАЕТ» и не
падает (прецедент test_engineering_ui_date.py).
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ROOT_TMP = tempfile.mkdtemp(prefix="ed_eng_calc_ui_")
os.environ.setdefault("ED_TRADER_USER_DATA",
                      str(Path(_ROOT_TMP) / "userdata"))
os.environ.setdefault("ED_JOURNAL_DIR",
                      str(Path(_ROOT_TMP) / "journal_empty"))
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:  # консоль Windows может быть cp1251
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _make_window():
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    return MainWindow(FakeDataLayer(), default_settings(), None)


def _db_first(query, params=()):
    import sqlite3
    db = ROOT / "knowledge" / "ed.db"
    if not db.is_file():
        return None
    con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        row = con.execute(query, params).fetchone()
    finally:
        con.close()
    return row


def _synthetic_fit():
    """Синтетический результат фита с РЕАЛЬными символами каталога
    (Beam Laser Fixed Small + FSD adder) — для сценария (в)."""
    from app import jump_range as jr
    beam = _db_first(
        "SELECT symbol FROM modules WHERE name='Beam Laser' AND class=1 "
        "AND rating='E' AND damage IS NOT NULL LIMIT 1")
    if beam is None:
        return None
    try:
        base = jr.compute_jump_range("adder")
    except jr.JumpRangeError:
        base = None
    fsd = None
    if base is not None:
        fsd = _db_first(
            "SELECT symbol FROM modules WHERE grp='fsd' AND class=? "
            "AND rating=? AND symbol NOT LIKE '%Overcharge%' LIMIT 1",
            (base.fsd_class, base.fsd_rating))
    used_core = {}
    if fsd is not None and base is not None:
        used_core["fsd"] = {"name": "Frame Shift Drive",
                            "cls": base.fsd_class, "rating": base.fsd_rating,
                            "symbol": fsd[0], "power": 0.32}
    return {
        "ship_id": "adder",
        "positions": [{
            "label": "Оружие 1", "fitted": True, "grp": "bl", "mass": 2.0,
            "symbol": beam[0],
            "module": {"name": "Beam Laser", "symbol": beam[0], "grp": "bl",
                       "category": "hardpoint", "mass": 2.0,
                       "power": 0.62},
        }],
        "power_stats": {
            "pp_gen_mw": 8.4, "base_draw_mw": 2.0, "fit_draw_mw": 0.62,
            "total_draw_mw": 2.62, "balance_mw": 5.78,
            "mass_total_t": 58.8, "mass_fit_t": 2.0,
            "used_core": used_core,
        },
        "cost_total_cr": 100000,
    }


def test_subtab_created():
    """(а) 5-я подвкладка: имя дословно, тултип непустой ≤ 80; 1-4 на месте."""
    win = _make_window()
    try:
        # night-fit W2 (2027-01-02): 6-я подвкладка «6. Тиры по цели» добавлена
        # в конец (WAVE-2.md §4.1) — индексы 0–4 прежних подвкладок не сдвинуты.
        # night-fit W3 (2027-01-02): 7-я подвкладка «7. Синтез и ресурсы» в конец
        # (WAVE-3.md §4.3) — прежние индексы по-прежнему не сдвинуты.
        check(win.ft_subtabs.count() == 7,
              "ft_subtabs: 7 подвкладок (получено %d)"
              % win.ft_subtabs.count())
        check(win.ft_subtabs.tabText(4) == "5. Инженерия-расчёт [ОЦЕНКА]",
              "имя 5-й подвкладки дословно: %r" % win.ft_subtabs.tabText(4))
        check(win.ft_subtabs.tabText(3) == "4. Инженерия (справка)",
              "имя 4-й подвкладки НЕ сдвинуто: %r" % win.ft_subtabs.tabText(3))
        tip = win.ft_subtabs.tabToolTip(4)
        check(bool(tip.strip()), "тултип 5-й подвкладки непустой")
        check(len(tip) <= 80, "тултип 5-й подвкладки ≤ 80 симв.: %d" % len(tip))
    finally:
        win.close()


def test_plate_labels():
    """(б) Плашка: дата/коммит датасета + метка источника формул +
    «игровая сверка не выполнена»."""
    win = _make_window()
    try:
        plate = win.ft_eng_calc_source_label.text()
        check("2026-04-24" in plate or "снимок датасета от" in plate,
              "плашка содержит дату снимка: %r" % plate[:120])
        for frag in ("EDCD/coriolis-data", "Module.js:240-286",
                     "игровая сверка не выполнена"):
            check(frag in plate, "плашка fragment %r" % frag)
        check("IP Frontier Developments" in plate,
              "плашка содержит лицензионную пометку")
    finally:
        win.close()


def test_working_scenario():
    """(в) Рабочий сценарий: выбор Beam Laser + Weapon_Overcharged (вариант
    со штрафом Clip) + G5 → таблица диапазонов и итоги с [ОЦЕНКА]."""
    from app import engineering_calc as ec
    fit = _synthetic_fit()
    if fit is None:
        print("ОЖИДАЕТ ed.db/coriolis-данных: рабочий сценарий пропущен")
        return
    ds_mod = None
    try:
        from app import engineering_lookup as el
        ds_mod = el.load_dataset()
    except Exception:  # noqa: BLE001
        ds_mod = None
    if ds_mod is None or ec.load_taxonomy() is None:
        print("ОЖИДАЕТ датасета/таксономии: рабочий сценарий пропущен")
        return
    win = _make_window()
    try:
        win._fit_result = fit
        win._refresh_eng_calc()
        combo = win.ft_eng_calc_module_combo
        keys = [combo.itemData(i) for i in range(combo.count())]
        check("pos:0" in keys, "позиция фита в комбо модулей: %s" % keys)
        combo.setCurrentIndex(keys.index("pos:0"))
        mod_combo = win.ft_eng_calc_mod_combo
        labels = [mod_combo.itemText(i) for i in range(mod_combo.count())]
        oc = [t for t in labels if "Weapon_Overcharged" in t]
        check(len(oc) == 2 and any("вариант 1/2" in t for t in oc)
              and any("вариант 2/2" in t for t in oc),
              "обе записи Weapon_Overcharged с метками вариантов: %s" % oc)
        i_v1 = next(i for i, t in enumerate(labels) if "вариант 1/2" in t)
        mod_combo.setCurrentIndex(i_v1)
        grade_combo = win.ft_eng_calc_grade_combo
        gdata = [grade_combo.itemData(i) for i in range(grade_combo.count())]
        check(gdata and gdata[-1] == "5",
              "ступени G1..G5, по умолчанию высшая: %s" % gdata)
        check(grade_combo.currentData() == "5",
              "выбранная ступень по умолчанию — G5")
        # Таблица: строка damage — диапазон [15.68, 16.66] (золото N6).
        t = win.ft_eng_calc_table
        feat_col = 0
        rng_col = 2
        rows = {}
        for i in range(t.rowCount()):
            key = t.item(i, feat_col).text()
            rows[key] = t.item(i, rng_col).text()
        check("урон" in rows, "строка «урон» в таблице: %s" % list(rows))
        check(rows.get("урон") == "[15.68, 16.66]",
              "урон Beam Laser G5: [15.68, 16.66] (получено %r)"
              % rows.get("урон"))
        check(any("пропуск" in (t.item(i, rng_col).text() or "")
                  for i in range(t.rowCount())),
              "честный пропуск без базы (например, размер магазина) есть")
        # Итоги: [ОЦЕНКА] + масса + цена/материалы.
        summary = win.ft_eng_calc_summary_label.text()
        check("[ОЦЕНКА]" in summary, "итоги содержат метку [ОЦЕНКА]")
        check("Масса фита" in summary and "Цена" in summary,
              "итоги: масса и цена на месте: %r" % summary[:200])
        # Заметки: покрытие + цена инженерии + quality-ролл (пин — строгий
        # по СОДЕРЖАНИЮ заметки, не по внутренним идентификаторам: WM-UX-C2).
        notes = win.ft_eng_calc_notes_label.text()
        check("81 blueprint" in notes, "заметка покрытия: %r" % notes[:120])
        check("CR-стоимость инженерии" in notes
              and "не рассчитываются" in notes
              and "каталожная цена" in notes,
              "заметка цены инженерии: допущение о нерасчёте CR на месте: %r"
              % notes[:200])
        check("quality-ролл" in notes.lower() or "диапазон" in notes,
              "заметка quality-ролла")
        # Броня: выбранная броня + Armour_HeavyDuty — итоговая броня в итогах.
        bh = {"ship_id": "adder", "id": "BD", "name": "Reinforced Alloy",
              "mass": 3.0, "hullboost": 1.52}
        win._ft_selected_bulkhead = lambda: bh
        win._ft_selected_ship = lambda: {"base_armour": 90.0, "id": "adder"}
        win._refresh_eng_calc()
        keys = [combo.itemData(i) for i in range(combo.count())]
        check("bulkhead" in keys, "позиция «Броня корпуса» доступна: %s" % keys)
        combo.setCurrentIndex(keys.index("bulkhead"))
        labels = [mod_combo.itemText(i) for i in range(mod_combo.count())]
        check(any("Armour_HeavyDuty" in t for t in labels),
              "Armor-модификации в комбо брони: %s" % labels)
        i_hd = next(i for i, t in enumerate(labels) if "Armour_HeavyDuty" in t)
        mod_combo.setCurrentIndex(i_hd)
        summary = win.ft_eng_calc_summary_label.text()
        check("Броня:" in summary and "[ОЦЕНКА]" in summary,
              "итоги брони с [ОЦЕНКА]: %r" % summary[:240])
        check("игровая сверка не выполнена" in summary,
              "метка «игровая сверка не выполнена» в строке брони")
    finally:
        win.close()


def test_fallback_taxonomy_missing():
    """(г1) Таксономия недоступна (мок): дословный fallback, комбо отключены,
    таблица пуста, исключений нет."""
    import app.engineering_calc as ec_mod
    with mock.patch.object(ec_mod, "load_taxonomy", lambda *a, **k: None):
        win = _make_window()
    try:
        plate = win.ft_eng_calc_source_label.text()
        check(plate == win._ENG_CALC_FALLBACK_TAXONOMY,
              "fallback-плашка таксономии дословно: %r" % plate[:120])
        check(not win.ft_eng_calc_module_combo.isEnabled(),
              "комбо отключены при отсутствии таксономии")
        check(win.ft_eng_calc_table.rowCount() == 0,
              "таблица пуста (ноль строк)")
    finally:
        win.close()


def test_fallback_dataset_missing():
    """(г2) Датасет недоступен (мок): свой дословный fallback."""
    import app.engineering_lookup as el_mod
    with mock.patch.object(el_mod, "load_dataset", lambda *a, **k: None):
        win = _make_window()
    try:
        plate = win.ft_eng_calc_source_label.text()
        check(plate == win._ENG_CALC_FALLBACK_DATASET,
              "fallback-плашка датасета дословно: %r" % plate[:120])
        check(not win.ft_eng_calc_module_combo.isEnabled(),
              "комбо отключены при отсутствии датасета")
    finally:
        win.close()


def test_fit_totals_unchanged():
    """(д) Инвариант: операции экрана расчёта НЕ меняют итоги базового фита
    (вердикт 07 §1.2 binding — расчётный слой отдельный)."""
    win = _make_window()
    try:
        summary_before = win.ft_summary_label.text()
        power_before = win.ft_power_label.text()
        comp_before = win.ft_comp_label.text()
        check(bool(summary_before), "базовый фит посчитан (ft_summary_label)")
        # операции расчётного экрана: переключение подвкладок + пересборка.
        win.ft_subtabs.setCurrentIndex(4)
        win._refresh_eng_calc()
        win.ft_rebuild_fit()
        check(win.ft_summary_label.text() == summary_before,
              "ft_summary_label НЕ изменился после экрана расчёта")
        check(win.ft_power_label.text() == power_before,
              "ft_power_label НЕ изменился (энергобаланс стоковый)")
        check(win.ft_comp_label.text() == comp_before,
              "ft_comp_label НЕ изменился")
    finally:
        win.close()


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    for t in tests:
        t()
        print("OK: %s" % t.__name__)
    print("RESULT: PASS — %d проверок в %d тестах" % (CHECKS, len(tests)))
    return 0


if __name__ == "__main__":
    sys.exit(main())