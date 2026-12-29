"""UI-тесты брони корпуса (bulkheads) и теплоёмкости — волна 2 этапа 02
(вердикт 2026-12-29 instructions/2026-12-29/reports/01-hull-db-consensus.md
§7.1-7.4, §8; исполнение EXEC-02-UI).

Проверяются реальные слоты MainWindow (offscreen Qt, БЕЗ pytest, БЕЗ сети):
- комбо «Тип брони корпуса» существует, значения — EN-имена из ed.db
  ship_bulkheads + русская подпись поля (самодельные переводы запрещены,
  решение ГЧ OI-5 / вердикт §8);
- дефолт «не выбрана» = стоковое поведение без изменений (голый корпус:
  броня = base_armour, прибавка массы 0.0 — решение ГЧ, вердикт §7.4);
- эталон Python (baseArmour=260, hullMass=350 — вердикт §5.4): итоговая
  броня Lightweight 468 / Reinforced 655.2 / Military 910; массы корпуса
  350/376/403 (карточка корабля);
- дельта массы +53 т при Military (единая точка прибавки, вердикт §7.1);
- ОБЯЗАТЕЛЬНЫЕ метки брони (§7.2): «формула EDCD/coriolis Calculations.js,
  сверка 2026-12-29» + «игровая сверка не выполнена»; слово «точно» в
  метках брони запрещено до CLIENT_CHECKS (N-14);
- текст теплоёмкости дословно (§7.3, решение ГЧ OI-6) + строка источника;
  «время до перегрева» НЕ показывается (N-10);
- оговорка «оценка по голому корпусу, броня не учтена» в месте чистой
  оценки («Маршрут поездок», вердикт §7.1);
- сети нет: каталог брони/теплоёмкости — только read-only ed.db.

Запуск из корня проекта: `python app/tests/test_ui_hull_armor.py`
(или через run_all.py). Изоляция ED_TRADER_USER_DATA/ED_JOURNAL_DIR — ДО
импортов app (образец — test_ui_equipment.py).
"""
from __future__ import annotations

import io
import os
import re
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

_TMP = tempfile.TemporaryDirectory(prefix="ed_ui_hull_armor_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "userdata")
JDIR = Path(_TMP.name) / "journal"
JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(JDIR)

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

import app.window as wm  # noqa: E402
from app.data_layer import DataLayer  # noqa: E402
from app.settings import AppSettings  # noqa: E402

FAILURES = []

# Эталон Python из вердикта §5.4 (baseArmour=260, hullMass=350):
# (bulkhead id, EN-имя, масса т, итоговая броня, масса корпуса т)
PYTHON_REFERENCE = [
    ("bO", "Lightweight Alloy", 0.0, 468.0, 350.0),
    ("bP", "Reinforced Alloy", 26.0, 655.2, 376.0),
    ("bQ", "Military Grade Composite", 53.0, 910.0, 403.0),
]
PYTHON_ALL_EN = ["Lightweight Alloy", "Reinforced Alloy",
                 "Military Grade Composite", "Mirrored Surface Composite",
                 "Reactive Surface Composite"]
HEAT_TEXT_PY = ("Теплоёмкость (параметр корпуса): 300 — условная единица из "
                "данных Coriolis; физические единицы и модель нагрева не "
                "подтверждены")
HEAT_SOURCE_LINE = "данные: EDCD/coriolis-data (локальный каталог)"


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def _combo_index_by_id(combo, bh_id):
    for i in range(combo.count()):
        d = combo.itemData(i)
        if isinstance(d, dict) and d.get("id") == bh_id:
            return i
    return -1


def main():
    app = QApplication.instance() or QApplication([])
    captured = []
    orig_dialog = wm._show_text_dialog
    orig_save = wm.save_settings
    wm._show_text_dialog = lambda parent, title, text: captured.append((title, text))
    wm.save_settings = lambda s, path=None: None

    dl = DataLayer()
    settings = AppSettings(player_system="TestAnchor", ship_name="Python",
                           cargo_capacity_t=20, jump_range_ly=14.0)
    win = wm.MainWindow(dl, settings, None)
    win.resize(1360, 900)
    try:
        # --- 1. Комбо «Тип брони корпуса»: наличие + EN-значения + подпись (§8) ---
        combo = getattr(win, "ft_bulkhead_combo", None)
        ok(combo is not None, "комбо «Тип брони корпуса» есть на вкладке «Оснащение (фит)»")
        if combo is None:
            return
        ok(combo.count() >= 1 and "не выбрана" in combo.itemText(0),
           "первый элемент комбо — «не выбрана (голый корпус)» (дефолт = стоковое поведение)")
        win.ft_ship_combo.setCurrentIndex(
            next(i for i in range(win.ft_ship_combo.count())
                 if win.ft_ship_combo.itemData(i) == "python"))
        win.ft_rebuild_fit()
        items = [combo.itemText(i) for i in range(1, combo.count())]
        ok(all(en in items for en in PYTHON_ALL_EN),
           "значения комбо — EN-имена брони из ed.db ship_bulkheads: %s" % items)
        labels = [lbl.text() for lbl in win.findChildren(QLabel)]
        ok(any("Тип брони корпуса:" in t for t in labels),
           "русская подпись поля «Тип брони корпуса:» присутствует (вердикт §8.1)")
        ok(all(re.search(r"^[A-Z]", combo.itemText(i)) for i in range(1, combo.count())),
           "значения брони — EN-имена (самодельные переводы не используются, OI-5)")

        # --- 2. Дефолт «не выбрана» = стоковый расчёт (вердикт §7.4, решение ГЧ) ---
        combo.setCurrentIndex(0)
        res_stock = win.ft_rebuild_fit()
        m_stock = res_stock["power_stats"]["mass_total_t"]
        ok(res_stock["ship_id"] == "python", "фит построен на Python")
        ok(abs(m_stock - 595.8) < 0.5,
           "стоковая масса фита Python без брони (%.1f т — голый корпус)" % m_stock)
        ok("Голый корпус" in win.ft_bulkhead_info_label.text(),
           "плашка под комбо (стоковое состояние) говорит про голый корпус")
        ok("итоговая броня" not in win.ft_power_label.text().lower(),
           "карточка «Энергия и масса» без выбранной брони — строки итоговой брони нет")

        # --- 3. Эталон брони Python: 468 / 655.2 / 910 (вердикт §5.4, §7.2) ---
        for bh_id, en_name, bh_mass, armor_ref, hull_total in PYTHON_REFERENCE:
            idx = _combo_index_by_id(combo, bh_id)
            ok(idx > 0, "броня %s присутствует в комбо" % en_name)
            if idx <= 0:
                continue
            combo.setCurrentIndex(idx)
            res = win.ft_rebuild_fit()
            ps = res["power_stats"]
            # дельта массы = сырая масса брони (единая точка прибавки, §7.1)
            ok(abs((ps["mass_total_t"] - m_stock) - bh_mass) < 1e-6,
               "%s: дельта массы фита %.1f т == масса брони %.1f т (ровно один раз)"
               % (en_name, ps["mass_total_t"] - m_stock, bh_mass))
            # итоговая броня в метках UI — через app/hull_armor.py
            armor_txt = win.ft_power_label.text()
            ok(("итоговая броня: %g" % armor_ref) in armor_txt,
               "%s: итоговая броня %g в карточке «Энергия и масса»" % (en_name, armor_ref))
            ok("EDCD/coriolis Calculations.js, сверка 2026-12-29" in armor_txt
               and "игровая сверка не выполнена" in armor_txt,
               "%s: ОБЯЗАТЕЛЬНЫЕ метки §7.2 (источник формулы + «игровая сверка не выполнена»)" % en_name)
            armor_line = [ln for ln in armor_txt.split("\n") if "итоговая броня" in ln]
            ok(armor_line and "точно" not in armor_line[0].lower(),
               "%s: слово «точно» в метке брони отсутствует (N-14)" % en_name)

        # --- 4. Живучесть: итоговая броня при выбранной броне (§7.2) ---
        idx_q = _combo_index_by_id(combo, "bQ")
        combo.setCurrentIndex(idx_q)
        win.ft_rebuild_fit()
        captured.clear()
        win.show_fit_survivability()
        surv = captured[-1][1] if captured else ""
        ok("910" in surv and "игровая сверка не выполнена" in surv
           and "Military Grade Composite" in surv,
           "живучесть: итоговая броня 910 + EN-имя брони + метка «игровая сверка не выполнена»")
        combo.setCurrentIndex(0)
        win.ft_rebuild_fit()
        captured.clear()
        win.show_fit_survivability()
        surv_stock = captured[-1][1] if captured else ""
        # Раунд 1.3 (фикс после правки 1.2): карточка «голый корпус» честно
        # ссылается на ЛОКАЛЬНЫЙ КАТАЛОГ; внутренняя строка «ИТОГО» (секция
        # брони) НЕ содержит внутренних имён ed.db/ship_bulkheads. Проверка
        # ограничена строкой «ИТОГО»: в щитовой/оружейной секциях той же карточки
        # упоминания ed.db остались ВНЕ объёма правок 1.2 (наблюдение в отчёте).
        itog_line = [ln for ln in surv_stock.split("\n")
                     if "Множитель бронепластин" in ln]
        ok(itog_line and "НЕ включён" in itog_line[0]
           and "не выбрана" in itog_line[0]
           and "данные брони есть в локальном каталоге" in itog_line[0]
           and "ed.db" not in itog_line[0]
           and "ship_bulkheads" not in itog_line[0],
           "живучесть (стоковое состояние): броня НЕ включена — голый корпус; "
           "строка «ИТОГО» честно ссылается на локальный каталог и НЕ содержит "
           "внутренних имён ed.db/ship_bulkheads (правка раунда 1.2)")

        # --- 5. Карточка корабля: массы 350/376/403 + теплоёмкость (§5.4, §7.3) ---
        for bh_id, en_name, bh_mass, armor_ref, hull_total in PYTHON_REFERENCE:
            idx = _combo_index_by_id(combo, bh_id)
            combo.setCurrentIndex(idx)
            win.ft_rebuild_fit()
            captured.clear()
            win._show_ship_card()
            card = captured[-1][1] if captured else ""
            ok(("броня %g т (%s)" % (bh_mass, en_name)) in card
               and ("= %.1f т" % hull_total) in card,
               "карточка корабля (%s): корпус 350 т + броня %g т = %.1f т (ровно один раз)"
               % (en_name, bh_mass, hull_total))
            ok(HEAT_TEXT_PY in card and HEAT_SOURCE_LINE in card,
               "карточка корабля: текст теплоёмкости дословно §7.3 (python=300) + строка источника")
            ok("перегрев" not in card.lower(),
               "карточка корабля: «время до перегрева» НЕ показывается (N-10)")
        combo.setCurrentIndex(0)
        win.ft_rebuild_fit()
        captured.clear()
        win._show_ship_card()
        card_stock = captured[-1][1] if captured else ""
        ok("броня не учтена — голый корпус" in card_stock,
           "карточка корабля (дефолт): честная пометка «броня не учтена — голый корпус»")

        # --- 6. «Энергия и масса: расчёт»: масса брони + теплоёмкость + оговорка ---
        idx_q = _combo_index_by_id(combo, "bQ")
        combo.setCurrentIndex(idx_q)
        win.ft_rebuild_fit()
        captured.clear()
        win.show_fit_power_details()
        det = captured[-1][1] if captured else ""
        # Раунд 1.4 (решение ГЧ): строка источника массы брони
        # «ship_bulkheads.mass в ed.db» → «из каталога брони». Проверка
        # НОВОГО текста + отсутствие внутренних имён ed.db/ship_bulkheads
        # в строке (тот же принцип, что раунд 1.3).
        mass_line = [ln for ln in det.split("\n")
                     if "Броня корпуса (bulkhead)" in ln]
        ok("+53 т" in det and mass_line
           and "сырое значение из каталога брони" in mass_line[0]
           and "ed.db" not in mass_line[0]
           and "ship_bulkheads" not in mass_line[0],
           "расчёт энергии и массы: строка массы брони +53 т — источник "
           "«каталог брони», без внутренних имён ed.db/ship_bulkheads "
           "(правка раунда 1.4)")
        ok("Итоговая броня: 910" in det and "игровая сверка не выполнена" in det,
           "расчёт энергии и массы: итоговая броня 910 + метка §7.2")
        ok(HEAT_TEXT_PY in det and HEAT_SOURCE_LINE in det,
           "расчёт энергии и массы: теплоёмкость дословно §7.3 + строка источника")
        ok("учтена: +53 т" in det and "РОВНО один раз" in det,
           "расчёт энергии и массы: допущение про bulkheads честно описывает выбор (+53 т, один раз)")

        # --- 7. Оговорка «оценка по голому корпусу, броня не учтена» (§7.1) ---
        win._fit_plan = {"stops": [
            {"market_id": 9001, "station_name": "Anchor Depot",
             "system_name": "TestAnchor", "xyz": [0.0, 0.0, 0.0],
             "order_index": 1},
        ]}
        win.ft_anchor_combo.setCurrentText("TestAnchor")
        win._ft_route_clicked()
        status_txt = win.ft_plan_status_label.text()
        ok("оценка по голому корпусу, броня не учтена" in status_txt,
           "«Маршрут поездок»: оговорка §7.1 в статус-строке (чистый расчёт route_order)")
        route_dialog = captured[-1][1] if captured else ""
        ok("оценка по голому корпусу, броня не учтена" in route_dialog,
           "«Маршрут поездок»: оговорка §7.1 в тексте диалога (код route_order.py не правился)")

        # --- 8. Сети нет: каталог брони/теплоёмкости — только read-only ed.db ---
        src = io.open(ROOT / "app" / "data_layer.py", encoding="utf-8").read()
        net_hits = re.findall(r"\bimport\s+(requests|urllib|socket|http\.client)\b"
                              r"|\bfrom\s+(requests|urllib|socket|http)\b", src)
        ok(not net_hits, "app/data_layer.py — сетевых импортов нет (каталог брони из ed.db)")
        bhs = dl.get_ship_bulkheads("python")
        ok(len(bhs) == 5 and {b.id for b in bhs} == {"bO", "bP", "bQ", "bR", "bS"},
           "data_layer.get_ship_bulkheads('python'): 5 записей (bO..bS), provenance построчный")
        ok(all(b.source and b.verified_at for b in bhs),
           "данные брони: provenance source/verified_at не пуст (правила db-rules)")
        ok(dl.get_heat_capacity("python") == 300.0 and dl.get_heat_capacity("adder") == 170.0,
           "data_layer.get_heat_capacity: python=300, adder=170 (замеры вердикта §5.4)")
        ok(dl.get_ship_bulkheads("нет_такого") == [] and dl.get_heat_capacity("нет_такого") is None,
           "неизвестный корабль — пустой ответ (старая ed.db без таблицы/колонки деградирует молча)")

        win.hide()
    finally:
        wm._show_text_dialog = orig_dialog
        wm.save_settings = orig_save
        try:
            win.close()
        except Exception:
            pass


if __name__ == "__main__":
    try:
        main()
    finally:
        try:
            _TMP.cleanup()
        except OSError:
            pass
    print("RESULT: %s (%d провалов)"
          % ("OK — все тесты зелёные" if not FAILURES else "FAIL", len(FAILURES)))
    sys.exit(1 if FAILURES else 0)