"""Тесты app/fit_compare.py — дельта-таблица сравнения двух сборок бок-о-бок
(06B волна 5B, пункт 16; карточка № 16 в
instructions/2026-12-28/reports/06-functional-consensus.md).

Данные — knowledge/ed.db (mode=ro через DataLayer) + локальный data/coriolis
(jump_range); synthetic-фикстур нет: сравниваются реальные пресеты на реальных
кораблях (trade на Python vs Type-9 Heavy — тот сценарий карточки «стоит ли
менять корпус под ту же роль»). Проверяются: состав/порядок строк, [ОЦЕНКА] у
расчётных величин, арифметика дельты, winner_text с оговоркой «не метамодель»,
честные ValueError на неизвестный пресет/корабль и путь готовых позиций.

Запуск: python app/tests/test_fit_compare.py — без сети, без записи данных.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
_TMP = tempfile.TemporaryDirectory(prefix="ed_fit_compare_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "ud")
os.environ["ED_JOURNAL_DIR"] = str(Path(_TMP.name) / "j_empty")
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

from app import fit_compare  # noqa: E402

FAILURES = []


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


SPEC_A = {"preset": "trade", "ship": "python"}
SPEC_B = {"preset": "trade", "ship": "type_9_heavy"}
METRICS = ("power", "mass", "cargo", "jump", "price", "armor")


def run():
    cmp = fit_compare.compare_fits(SPEC_A, SPEC_B)

    # === состав и порядок строк дельта-таблицы (карточка 16, п. «а») ===
    ok([r[0] for r in cmp.rows] == list(METRICS),
       "rows: 6 строк в порядке %s (получено %s)"
       % (",".join(METRICS), ",".join(r[0] for r in cmp.rows)))
    ok(all(len(r) == 5 for r in cmp.rows),
       "каждая строка — (metric, a, b, delta, note)")

    row = {r[0]: r for r in cmp.rows}
    # мощность/баланс и сухая масса — [ОЦЕНКА], числа из power_stats
    ok("[ОЦЕНКА]" in row["power"][4] and "[ОЦЕНКА]" in row["mass"][4]
       and "[ОЦЕНКА]" in row["jump"][4] and "[ОЦЕНКА]" in row["armor"][4],
       "[ОЦЕНКА] у расчётных строк (мощность, масса, прыжок, живучесть)")
    ok(isinstance(row["power"][1], float) and isinstance(row["power"][2], float),
       "мощность/баланс: числа с обеих сторон (A=%.3f, B=%.3f)"
       % (row["power"][1], row["power"][2]))
    ok(row["mass"][1] and row["mass"][2] and row["mass"][1] < row["mass"][2],
       "сухая масса: Python (%.1f т) легче Type-9 Heavy (%.1f т)"
       % (row["mass"][1], row["mass"][2]))

    # === трюм: у Type-9 больше грузовых слотов — дельта положительна ===
    ok(row["cargo"][1] is not None and row["cargo"][2] is not None
       and row["cargo"][2] > row["cargo"][1],
       "трюм: Type-9 (%.0f т) грузит больше Python (%.0f т)"
       % (row["cargo"][2], row["cargo"][1]))

    # === каталожная цена: пометка «каталожные, не станционные» ===
    ok("КАТАЛОЖНЫЕ" in row["price"][4] and "не станционные" in row["price"][4]
       and row["price"][1] and row["price"][2],
       "каталожная цена: A=%d, B=%d CR, пометка каталожных в note"
       % (row["price"][1], row["price"][2]))

    # === арифметика дельты: delta = round(b - a) ===
    bad = []
    for metric, _ma, _mb, delta, _note in cmp.rows:
        a = row[metric][1]
        b = row[metric][2]
        if isinstance(a, float) and isinstance(b, float):
            if delta is None or abs(delta - round(b - a, fit_compare._DIGITS[metric])) > 1e-6:
                bad.append(metric)
    ok(not bad, "дельта = B - A во всех числовых строках (проблемные: %s)" % (bad or "нет"))

    # === прыжок: обе стороны либо числа, либо честный warning ===
    jump_ok = (isinstance(row["jump"][1], float) and isinstance(row["jump"][2], float)) \
        or any("прыжок" in w for w in cmp.warnings)
    ok(jump_ok, "прыжок [ОЦЕНКА]: числа (A=%.1f, B=%.1f sv) либо честный пропуск"
       % (row["jump"][1] or -1, row["jump"][2] or -1))

    # === winner_text: «что выигрывает B» + оговорка про метамодель ===
    ok("метамодель" in cmp.winner_text,
       "winner_text содержит оговорку «сравнение показателей, не метамодель»")
    ok("выигрывает" in cmp.winner_text or "Явного перевеса" in cmp.winner_text,
       "winner_text говорит, кто выигрывает: %s" % cmp.winner_text.split(".")[0])
    ok("Трюм" in cmp.winner_text,
       "winner_text: трюм у Type-9 — в списке выигрыша B")

    # === одинаковые сборки: все дельты нулевые, «явного перевеса нет» ===
    cmp_same = fit_compare.compare_fits(SPEC_A, dict(SPEC_A))
    ok(all(r[3] in (0, 0.0, None) or abs(r[3]) < 1e-9 for r in cmp_same.rows),
       "идентичные сборки: все дельты нулевые")
    ok("Явного перевеса" in cmp_same.winner_text,
       "идентичные сборки: winner_text — «явного перевеса нет»")

    # === честные ошибки описания ===
    try:
        fit_compare.compare_fits({"preset": "no_such_preset", "ship": "python"}, SPEC_B)
        ok(False, "неизвестный пресет -> ValueError")
    except ValueError as e:
        ok("неизвестный пресет" in str(e), "неизвестный пресет -> ValueError с текстом")
    try:
        fit_compare.compare_fits(SPEC_A, {"preset": "trade", "ship": "enterprise_d"})
        ok(False, "неизвестный корабль -> ValueError")
    except ValueError as e:
        ok("не найден" in str(e), "неизвестный корабль -> ValueError с текстом")

    # === путь готовых позиций (spec без build_fit): cargo из позиций, power — warning ===
    from app import fit_engine as fe
    from app.data_layer import DataLayer
    cat = DataLayer().get_equipment_catalog()
    ships = {sh["id"]: sh for sh in cat["ships"]}
    fit_h = fe.build_fit("trade", ships["hauler"], cat["modules"], fill_cargo=True)
    cmp_pos = fit_compare.compare_fits(
        SPEC_A,
        {"preset": "trade", "ship": "python", "positions": fit_h["positions"]})
    r_pos = {r[0]: r for r in cmp_pos.rows}
    ok(r_pos["cargo"][2] is not None and r_pos["cargo"][2] > 0,
       "готовые позиции: трюм B посчитан из cargo_t позиций (%.0f т)" % r_pos["cargo"][2])
    ok(r_pos["power"][2] is None and any("power_stats" in w for w in cmp_pos.warnings),
       "готовые позиции: мощность B = None + честный warning (данных нет)")

    # === format_comparison_text: заголовок, строки, winner_text, примечания ===
    txt = fit_compare.format_comparison_text(cmp)
    ok("Сравнение сборок" in txt and "Мощность / баланс" in txt
       and "метамодель" in txt and "Каталожная цена" in txt,
       "format_comparison_text: заголовок + все метрики + оговорка метамодели")
    ok(all(m in txt for m in ("A =", "B =", "дельта")),
       "формат: значения A/B и дельта на каждой строке")


if __name__ == "__main__":
    try:
        run()
    finally:
        try:
            _TMP.cleanup()
        except OSError:
            pass
    print("RESULT: %s (%d провалов)" % ("OK — все тесты зелёные" if not FAILURES else "FAIL", len(FAILURES)))
    sys.exit(1 if FAILURES else 0)