"""Тесты app/fit_cost.py — арифметика каталожных цен фита + rebuy по уровням
страховки 95.0/96.3/97.5 (06B волна 4A, пункт 6).

Изоляция: ed.db — временная SQLite-копия минимальной схемы ships+modules
(синтетические fixture-цены — тестовая арифметика, НЕ игровые данные);
настоящий knowledge/ed.db читается mode=ro только в последнем тесте и
пропускается при его отсутствии. Запуск: из корня
`python -m pytest app/tests/test_fit_cost.py -q` или `python
app/tests/test_fit_cost.py` (run_all.py)."""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.fit_cost import compute_fit_cost, format_cr, rebuy_by_insurance  # noqa: E402


def _tmp_db(ships_rows, modules_rows) -> Path:
    fd, name = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    path = Path(name)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE ships (id TEXT, name TEXT, retail_cost_cr INTEGER)")
    con.execute("CREATE TABLE modules (symbol TEXT, name TEXT, class INTEGER, "
                "rating TEXT, cost INTEGER)")
    con.executemany("INSERT INTO ships VALUES (?,?,?)", ships_rows)
    con.executemany("INSERT INTO modules VALUES (?,?,?,?,?)", modules_rows)
    con.commit()
    con.close()
    return path


def _positions():
    return [
        {"key": "w1", "label": "Лазер", "symbol": "Hpt_MiningLaser_Fixed_Small",
         "fitted": True, "cost": 1000000, "cls": 1, "rating": "E"},
        {"key": "abl1", "label": "Абразивник", "symbol": "Hpt_Mining_AbrBlstr_Fixed_Small",
         "fitted": True, "cost": 2000000, "cls": 1, "rating": "D"},
    ]


def test_rebuy_arithmetic_fixture_db():
    db = _tmp_db([("python", "Python", 10000000)],
                 [("Hpt_MiningLaser_Fixed_Small", "Mining Laser", 1, "E", 1000000),
                  ("Hpt_Mining_AbrBlstr_Fixed_Small", "Abrasion Blaster", 1, "D", 2000000)])
    try:
        r = compute_fit_cost("python", _positions(), db_path=db)
        assert r.ship_cost_cr == 10000000
        assert r.modules_cr == 3000000
        assert r.total_fit_cr == 13000000
        # формула AN2 п.8: доля от (hull + модули) по уровню страховки
        assert r.rebuy_cr[95.0] == int(round(13000000 * 0.95)) == 12350000
        assert r.rebuy_cr[96.3] == int(round(13000000 * 0.963)) == 12519000
        assert r.rebuy_cr[97.5] == int(round(13000000 * 0.975)) == 12675000
        assert tuple(sorted(r.rebuy_cr)) == (95.0, 96.3, 97.5)
    finally:
        db.unlink(missing_ok=True)


def test_summary_has_required_marks():
    db = _tmp_db([("python", "Python", 10000000)],
                 [("Hpt_MiningLaser_Fixed_Small", "Mining Laser", 1, "E", 1000000)])
    try:
        r = compute_fit_cost("python", _positions(), db_path=db)
        s = r.summary
        assert "[ОЦЕНКА]" in s, "в сводке обязателна пометка [ОЦЕНКА]"
        assert "каталожные цены" in s, "в сводке обязательны «каталожные цены»"
        assert "страховка 95.0%" in s and "страховка 96.3%" in s \
            and "страховка 97.5%" in s
        assert format_cr(13000000) == "13 000 000"
    finally:
        db.unlink(missing_ok=True)


def test_lookup_fallback_and_unknown_price():
    db = _tmp_db([("python", "Python", 10000000)],
                 [("Hpt_MiningLaser_Fixed_Small", "Mining Laser", 1, "E", 1000000)])
    try:
        pos = [
            # без cost — lookup по symbol в ed.db modules
            {"key": "w1", "label": "Лазер", "symbol": "Hpt_MiningLaser_Fixed_Small",
             "fitted": True, "cls": 1, "rating": "E"},
            # символ не найден в каталоге — цена честно неизвестна
            {"key": "w2", "label": "Странное", "symbol": "Hpt_Unknown_Thing",
             "fitted": True},
        ]
        r = compute_fit_cost("python", pos, db_path=db)
        assert r.modules_cr == 1000000
        assert r.modules_n == 1 and r.modules_unknown_n == 1
        assert r.total_fit_cr == 11000000
        assert any("Hpt_Unknown_Thing" in w for w in r.warnings)
    finally:
        db.unlink(missing_ok=True)


def test_multiple_rows_max_cost_rule_and_unfitted_excluded():
    db = _tmp_db([("python", "Python", 10000000)],
                 [("Hpt_X_Fixed_Small", "Variant A", 1, "E", 500000),
                  ("Hpt_X_Fixed_Small", "Variant B", 1, "E", 800000),
                  ("Hpt_X_Fixed_Small", "Cheap", 1, "E", 0)])
    try:
        pos = [
            {"key": "w1", "symbol": "Hpt_X_Fixed_Small", "fitted": True,
             "cls": 1, "rating": "E"},
            # fitted=False — в цену комплекта НЕ входит
            {"key": "w2", "symbol": "Hpt_X_Fixed_Small", "fitted": False},
        ]
        r = compute_fit_cost("python", pos, db_path=db)
        # правило каталога DataLayer: среди строк cost>0 побеждает более дорогая
        assert r.modules_cr == 800000
        assert r.modules_n == 1
        # Этап 08 (T9/U3-9): «позиц(ий)» раскрыто + согласование числа —
        # при n=1 текст «не установлена» (проверяем общий префикс)
        assert any("не установл" in w for w in r.warnings)
    finally:
        db.unlink(missing_ok=True)


def test_ship_not_found_honest():
    db = _tmp_db([("python", "Python", 10000000)], [])
    try:
        # позиции с готовыми ценами fit_engine; корабль в каталоге отсутствует
        r = compute_fit_cost("Type-11 Prospector", _positions(), db_path=db)
        assert r.ship_cost_cr is None
        assert r.total_fit_cr is None
        assert all(v is None for v in r.rebuy_cr.values())
        # модули посчитаны (цены позиций), но полная цена и rebuy — нет
        assert r.modules_n == 2 and r.modules_cr == 3000000
        assert "не найден" in r.summary
        assert "не посчитана" in r.summary
    finally:
        db.unlink(missing_ok=True)


def test_empty_fit_message():
    db = _tmp_db([], [])
    try:
        r = compute_fit_cost(None, [], db_path=db)
        assert r.total_fit_cr is None
        assert "Фит пуст" in r.summary
    finally:
        db.unlink(missing_ok=True)


def test_rebuy_by_insurance_pure():
    out = rebuy_by_insurance(1000000)
    assert out[95.0] == 950000 and out[96.3] == 963000 and out[97.5] == 975000
    out2 = rebuy_by_insurance(None)
    assert all(v is None for v in out2.values())


def test_real_edb_readonly_if_present():
    db = ROOT / "knowledge" / "ed.db"
    if not db.is_file():
        return  # БД нет — тест пропускается (само-изоляция)
    r = compute_fit_cost("python", [], db_path=db)
    assert r.ship_cost_cr is not None and r.ship_cost_cr > 0
    assert r.total_fit_cr == r.ship_cost_cr
    assert "[ОЦЕНКА]" in r.summary and "каталожные цены" in r.summary


def _tmp_db_extra(ships_rows, modules_rows) -> Path:
    """Временная БД со схемой modules + extra_json (W1-J2: Merc/CG-признаки
    каталога). modules_rows: (symbol, name, class, rating, cost, extra_json)."""
    fd, name = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    path = Path(name)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE ships (id TEXT, name TEXT, retail_cost_cr INTEGER)")
    con.execute("CREATE TABLE modules (symbol TEXT, name TEXT, class INTEGER, "
                "rating TEXT, cost INTEGER, extra_json TEXT)")
    con.executemany("INSERT INTO ships VALUES (?,?,?)", ships_rows)
    con.executemany("INSERT INTO modules VALUES (?,?,?,?,?,?)", modules_rows)
    con.commit()
    con.close()
    return path


def test_merc_module_separate_from_cr_sum():
    # DOD п.4.4: фит из кредитного модуля и Merc-модуля (mercCoin=450):
    # кредитная сумма — только кредитный модуль; 450 Merc Coins — отдельным
    # полем и строкой сводки, НИКОГДА не прибавляются к CR
    db = _tmp_db([("python", "Python", 10000000)],
                 [("Hpt_MiningLaser_Fixed_Small", "Mining Laser", 1, "E", 1000000)])
    try:
        pos = _positions()[:1] + [
            {"key": "m1", "label": "Преинж модуль", "symbol": "Hpt_PreEng_Merc",
             "fitted": True, "cost": 0,
             "extra": {"preEngineered": {"availability": "MercCoin",
                                         "mercCoin": 450}}},
        ]
        r = compute_fit_cost("python", pos, db_path=db)
        assert r.modules_cr == 1000000  # только кредитная позиция
        assert r.modules_n == 1
        assert r.merc_coins_total == 450
        assert r.merc_coins_positions_n == 1
        assert r.merc_coins_unknown_n == 0
        # 450 Merc Coins НЕ прибавлены к общей цене
        assert r.total_fit_cr == 11000000
        s = r.summary
        assert "Merc Coins" in s, s
        assert "не входит в сумму CR" in s, s
        assert "Стоимость модулей за кредиты (CR): 1 000 000" in s, s
        assert "от кредитной части" in s, s  # пометка rebuy
        assert any(d["reason"] == "за Merc Coins" for d in r.non_cr_positions)
        # rebuy посчитан от кредитной части (11 000 000), не от 11 000 450
        assert r.rebuy_cr[95.0] == int(round(11000000 * 0.95))
    finally:
        db.unlink(missing_ok=True)


def test_merc_unknown_price_honest():
    # Merc-позиция без числа mercCoin: merc_coins_total=None (явный флаг
    # merc_coins_unknown_n), сводка честно «точная цена ... не указана»
    db = _tmp_db([("python", "Python", 10000000)], [])
    try:
        pos = [{"key": "m1", "label": "Merc без числа", "symbol": "Hpt_PreEng_N",
                "fitted": True, "cost": 0,
                "extra": {"preEngineered": {"availability": "MercCoin"}}}]
        r = compute_fit_cost("python", pos, db_path=db)
        assert r.modules_cr == 0 and r.modules_n == 0
        assert r.merc_coins_positions_n == 1
        assert r.merc_coins_unknown_n == 1
        assert r.merc_coins_total is None
        assert "точная цена в Merc Coins в каталоге не указана" in r.summary
        assert "Merc Coins" in r.summary
    finally:
        db.unlink(missing_ok=True)


def test_placeholder_and_zero_cost_not_free_purchase():
    # DOD п.4.5: cost=0 без особой причины и плейсхолдер Hpt_Missing_Utility —
    # НЕ бесплатная валидная покупка: предупреждение «цена не учтена — проверьте
    # доступность позиции», в суммы не включены
    db = _tmp_db([("python", "Python", 10000000)], [])
    try:
        pos = [
            {"key": "ph", "label": "Плейсхолдер", "symbol": "Hpt_Missing_Utility",
             "fitted": True, "cost": 0},
            {"key": "z0", "label": "Без цены", "symbol": "Hpt_NoPrice_At_All",
             "fitted": True, "cost": 0},
        ]
        r = compute_fit_cost("python", pos, db_path=db)
        assert r.modules_cr == 0 and r.modules_n == 0
        assert r.modules_unknown_n == 2
        assert r.merc_coins_positions_n == 0
        assert any("плейсхолдер" in w and "проверьте доступность позиции" in w
                   for w in r.warnings), r.warnings
        assert any("проверьте доступность позиции" in w for w in r.warnings)
        assert len(r.non_cr_positions) == 2
        assert "бесплатн" not in r.summary  # «бесплатной» подача запрещена
    finally:
        db.unlink(missing_ok=True)


def test_catalog_lookup_merc_via_extra_json():
    # Merc-признак найден в каталоге ed.db (extra_json): позиция без cost и
    # без extra распознаётся по строке modules (cost=0, MercCoin=450)
    db = _tmp_db_extra(
        [("python", "Python", 10000000)],
        [("Hpt_PreEng_Cat", "PreEng Cat", 1, "E", 0,
          '{"preEngineered": {"availability": "MercCoin", "mercCoin": 450}}'),
         ("Hpt_CG_Cat", "CG Cat", 1, "E", 0,
          '{"preEngineered": {"availability": "CG"}}')])
    try:
        pos = [
            {"key": "m1", "label": "Merc из каталога", "symbol": "Hpt_PreEng_Cat",
             "fitted": True},
            {"key": "c1", "label": "CG из каталога", "symbol": "Hpt_CG_Cat",
             "fitted": True},
        ]
        r = compute_fit_cost("python", pos, db_path=db)
        assert r.modules_cr == 0 and r.modules_n == 0
        assert r.merc_coins_total == 450 and r.merc_coins_positions_n == 1
        reasons = [d["reason"] for d in r.non_cr_positions]
        assert "за Merc Coins" in reasons and any("Community Goal" in x
                                                  for x in reasons), reasons
    finally:
        db.unlink(missing_ok=True)


def test_powerplay_removed_positions_not_cr_but_priced():
    # Powerplay/removed: is_cr_only_eligible=False (классификация), в non_cr —
    # только removed (снят с продажи); powerplay с ценой >0 остаётся в CR-сумме
    # (DOD п.4.3: из CR исключаются только спецвалюты/плейсхолдер)
    db = _tmp_db([("python", "Python", 10000000)], [])
    try:
        pos = [
            {"key": "pp", "label": "PP модуль", "symbol": "Hpt_PP_X",
             "fitted": True, "cost": 5000, "extra": {"powerplay": True}},
            {"key": "rm", "label": "Снятый", "symbol": "Hpt_Rem_X",
             "fitted": True, "cost": 7000, "entitlement": "removed"},
        ]
        r = compute_fit_cost("python", pos, db_path=db)
        assert r.modules_cr == 5000 and r.modules_n == 1
        assert any(d["reason"] == "снят с продажи (особый доступ)"
                   for d in r.non_cr_positions)
        assert "Стоимость модулей за кредиты (CR): 5 000" in r.summary
    finally:
        db.unlink(missing_ok=True)


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("ok:", t.__name__)
    print("FIT COST: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())