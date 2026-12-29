# -*- coding: utf-8 -*-
"""Тесты app/engineering_calc.py (задача N6, вечерний batch 2026-12-29).

Запуск из корня проекта: `python app/tests/test_engineering_calc.py`
(или run_all.py). БЕЗ pytest; изоляция ED_TRADER_USER_DATA/ED_JOURNAL_DIR
во временную папку ДО импортов app (образец test_hull_armor_fit.py).

Покрытие:
  (а) таксономия: файл существует (сборщик build_engineering_taxonomy.py),
      59 записей, ВСЕ 45 ключей features датасета покрыты, грабля 'damage'
      (маппинг по КЛЮЧУ словаря, не по name), CJK=0;
  (б) детерминизм сборщика таксономии (синтетический вход, build×2);
  (в) золотые формулы apply_mod (Module.js:240-286): multiplicative,
      rof-инверсия интервала, резисты-остаток (0.5+0.5*0.165=0.5825),
      jitter additive, burst overwrite, shieldboost/hullboost-композиция;
  (г) расчёты на ФАКТИЧНЫХ данных (датасет + ed.db mode=ro):
      Weapon_Overcharged G5 damage Beam Laser 9.8 -> [15.68, 16.66];
      AFM_Shielded G5 power ×2.0 (целостность — честный пропуск, базы нет);
      Engine_Dirty G5 power +12% -> энергобаланс; PowerPlant_Boosted G5 pgen;
      FSD_LongRange G5 -> прыжок ×[1.45, 1.55] (adder);
      Armour_HeavyDuty G5 -> масса ×1.3, броня через hull_armor;
  (д) деградация: битая/отсутствующая таксономия — unavailable без
      исключений; отсутствие базы — пропуск-строка;
  (е) отсутствие сети (мок socket — расчёт не обращается).

ed.db читается ТОЛЬКО mode=ro и закрывается (правило сессии). Если ed.db или
датасет отсутствуют — соответствующие проверки печатают «ОЖИДАЕТ» и не падают.
"""
from __future__ import annotations

import io
import json
import os
import socket
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest import mock

_ROOT_TMP = tempfile.mkdtemp(prefix="ed_eng_calc_test_")
os.environ.setdefault("ED_TRADER_USER_DATA", str(Path(_ROOT_TMP) / "ud"))
os.environ.setdefault("ED_JOURNAL_DIR", str(Path(_ROOT_TMP) / "j_empty"))
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import engineering_calc as ec  # noqa: E402
from app import engineering_lookup as el  # noqa: E402
from app import hull_armor as ha  # noqa: E402
from app import jump_range as jr  # noqa: E402

try:  # консоль Windows может быть cp1251
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

DB_PATH = ROOT / "knowledge" / "ed.db"
CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def _db():
    return sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)


def _first_symbol(query, params=()):
    con = _db()
    try:
        row = con.execute(query, params).fetchone()
    finally:
        con.close()
    return row[0] if row else None


def _dataset():
    ds = el.load_dataset()
    if not isinstance(ds, dict):
        return None
    return ds


# ---------------------------------------------------------------- (а)+(б)

def test_taxonomy_file():
    ok, reason = ec.taxonomy_status()
    check(ok, "таксономия читается: %r" % reason)
    tax = ec.load_taxonomy()
    check(isinstance(tax, dict) and len(tax) == 59,
          "таксономия: 59 записей (получено %s)"
          % (len(tax) if isinstance(tax, dict) else tax))
    # Грабля 'damage': две записи с name='damage'; маппинг ПО КЛЮЧУ.
    check(tax["damage"]["type"] == "percentage"
          and tax["damage"]["method"] == "multiplicative",
          "ключ 'damage' — percentage/multiplicative (id=5)")
    check(tax["damagedist"]["name"] == "damage"
          and tax["damagedist"]["method"] == "overwrite",
          "ключ 'damagedist' — ДРУГАЯ запись с name='damage' (id=40)")
    # Покрытие: все ключи features датасета есть в таксономии.
    ds = _dataset()
    if ds is None:
        print("ОЖИДАЕТ датасета: покрытие features не проверяется")
        return
    feats = set()
    for bp in ds["blueprints"]:
        for gd in (bp.get("grades") or {}).values():
            feats |= set((gd.get("features") or {}).keys())
    check(len(feats) == 45, "45 ключей features (получено %d)" % len(feats))
    uncovered = sorted(feats - set(tax))
    check(not uncovered, "все 45 ключей покрыты таксономией: %s" % uncovered)
    # CJK=0 в таксономии и в модуле.
    import re
    raw = ec.taxonomy_path().read_text(encoding="utf-8")
    check(re.search("[\u3400-\u9fff]", raw) is None, "CJK=0 в таксономии")
    src = (ROOT / "app" / "engineering_calc.py").read_text(encoding="utf-8")
    check(re.search("[\u3400-\u9fff]", src) is None, "CJK=0 в engineering_calc")


def test_builder_determinism():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "build_engineering_taxonomy",
        ROOT / "tools" / "build" / "build_engineering_taxonomy.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    src = {"damage": {"id": 5, "name": "damage", "type": "percentage",
                      "method": "multiplicative", "higherbetter": True},
           "damagedist": {"id": 40, "name": "damage", "type": "object",
                          "method": "overwrite", "hidden": True}}
    with tempfile.TemporaryDirectory() as td:
        indir = Path(td)
        (indir / "modifications.json").write_text(
            json.dumps(src, ensure_ascii=False), encoding="utf-8")
        a = mod.build(indir, "sha1", "2026-12-29", "2026-04-24")
        b = mod.build(indir, "sha1", "2026-12-29", "2026-04-24")
        ta = json.dumps(a, sort_keys=True, indent=2, ensure_ascii=False)
        tb = json.dumps(b, sort_keys=True, indent=2, ensure_ascii=False)
        check(ta == tb, "сборщик детерминирован (одинаковый вход -> байты)")
        check(len(a["modifications"]) == 2 and a["meta"]["commit_sha"] == "sha1",
              "сборщик: записи + meta.commit_sha из CLI-параметра")
        check(a["modifications"]["damagedist"].get("hidden") is True,
              "скрытая запись сохраняется")


# ---------------------------------------------------------------- (в)

def test_apply_mod_golden():
    tax = ec.load_taxonomy()
    # multiplicative: 10 * (1+0.3) = 13
    check(abs(ec.apply_mod(10.0, 0.3, "mass", tax["mass"]) - 13.0) < 1e-12,
          "mass: 10*(1+0.3)=13")
    # rof: инверсия интервала mod'=1/(1+mod)-1 -> base/(1+mod) (Module.js:272-275)
    got = ec.apply_mod(5.0, 0.1, "rof", tax["rof"])
    check(abs(got - 5.0 / 1.1) < 1e-12, "rof: 5/(1.1)=%.6f" % got)
    # резисты-остаток: 0.5 + (1-0.5)*0.165 = 0.5825 (пример P2 §2.3)
    got = ec.apply_mod(0.5, 0.165, "kinres", tax["kinres"])
    check(abs(got - 0.5825) < 1e-12, "kinres остаток: 0.5825 (получено %s)" % got)
    check(abs(ec.apply_mod(0.5, 0.165, "thermres", tax["thermres"])
               - 0.5825) < 1e-12, "thermres остаток: 0.5825")
    # jitter: numeric/additive (без базы старт с нуля)
    check(abs(ec.apply_mod(None, 0.5, "jitter", tax["jitter"]) - 0.5) < 1e-12,
          "jitter: 0+0.5")
    check(abs(ec.apply_mod(0.5, 0.5, "jitter", tax["jitter"]) - 1.0) < 1e-12,
          "jitter: 0.5+0.5=1.0")
    # burst: numeric/overwrite — абсолютное значение (Module.js:277-280)
    check(ec.apply_mod(None, 2.0, "burst", tax["burst"]) == 2.0,
          "burst без базы = mod")
    check(ec.apply_mod(7.0, 2.0, "burst", tax["burst"]) == 2.0,
          "burst overwrite: база не прибавляется")
    # shieldboost/hullboost: композиция (1+b)*(1+mod)-1 (Module.js:267-268)
    got = ec.apply_mod(1.52, 0.3, "hullboost", tax["hullboost"])
    check(abs(got - ((1 + 1.52) * 1.3 - 1)) < 1e-12,
          "hullboost композиция: (1+1.52)*(1.3)-1=%.6f" % got)
    got = ec.apply_mod(0.4, 0.2, "shieldboost", tax["shieldboost"])
    check(abs(got - (1.4 * 1.2 - 1)) < 1e-12, "shieldboost композиция")
    # базы нет и она обязательна — None (честный пропуск, не 0)
    check(ec.apply_mod(None, 0.3, "mass", tax["mass"]) is None,
          "mass без базы -> None")
    # нечисловая mod — None
    check(ec.apply_mod(1.0, "x", "mass", tax["mass"]) is None,
          "нечисловая mod -> None")


# ---------------------------------------------------------------- (г)

def _synthetic_fit(beam_sym, ship_id="adder", mass_total=50.0):
    return {
        "ship_id": ship_id,
        "positions": [{
            "label": "Оружие 1", "fitted": True, "grp": "bl", "mass": 2.0,
            "symbol": beam_sym,
            "module": {"name": "Beam Laser", "symbol": beam_sym, "grp": "bl",
                       "category": "hardpoint", "mass": 2.0, "power": 0.62}},
        ],
        "power_stats": {
            "pp_gen_mw": 8.4, "base_draw_mw": 2.0, "fit_draw_mw": 0.62,
            "total_draw_mw": 2.62, "balance_mw": 5.78,
            "mass_total_t": mass_total, "mass_fit_t": 2.0,
            "used_core": {},
        },
        "cost_total_cr": 100000,
    }


def _bp_index(sel, fdname, variant=None):
    for i, bp in enumerate(sel["blueprints"]):
        if bp["fdname"] == fdname and (variant is None
                                       or ("вариант %s/" % variant) in bp["label"]):
            return i
    return -1


def test_evaluate_weapon_golden():
    if not DB_PATH.is_file():
        print("ОЖИДАЕТ ed.db: расчёты на фактических данных пропущены")
        return
    ds = _dataset()
    tax = ec.load_taxonomy()
    if ds is None or tax is None:
        print("ОЖИДАЕТ датасета/таксономии")
        return
    beam_sym = _first_symbol(
        "SELECT symbol FROM modules WHERE name='Beam Laser' AND class=1 "
        "AND rating='E' AND damage IS NOT NULL LIMIT 1")
    check(bool(beam_sym), "Beam Laser есть в каталоге")
    con = _db()
    try:
        dmg = con.execute(
            "SELECT damage FROM modules WHERE symbol=? LIMIT 1",
            (beam_sym,)).fetchone()[0]
    finally:
        con.close()
    # золотое значение анализа N6: Beam Laser (Fixed, Small) damage 9.8,
    # Weapon_Overcharged G5 damage [0.6, 0.7] -> [9.8*1.6, 9.8*1.7].
    check(abs(float(dmg) - 9.8) < 1e-9,
          "золото: damage Beam Laser 9.8 в ed.db (получено %s)" % dmg)
    fit = _synthetic_fit(beam_sym)
    sels = ec.build_selections(ds, tax, fit, None)
    sel = next(s for s in sels if s["key"] == "pos:0")
    # обе записи Weapon_Overcharged (ED-35) — с метками вариантов
    idx1 = _bp_index(sel, "Weapon_Overcharged", variant=1)
    idx2 = _bp_index(sel, "Weapon_Overcharged", variant=2)
    check(idx1 >= 0 and idx2 >= 0, "обе записи Weapon_Overcharged в подборе")
    g1 = sel["blueprints"][idx1]["grades"]["5"]["features"]
    g2 = sel["blueprints"][idx2]["grades"]["5"]["features"]
    check("clip" in g1 and "clip" not in g2,
          "вариант 1 — со штрафом Clip (Multi-cannon), вариант 2 — общий")
    r = ec.evaluate_selection(fit, None, None, sel, idx1, "5", ds, tax)
    drow = next(x for x in r["rows"] if x["feature"] == "damage")
    check(drow["base"] == 9.8, "база damage 9.8")
    check(abs(drow["low"] - 15.68) < 1e-9 and abs(drow["high"] - 16.66) < 1e-9,
          "золото: damage G5 -> [15.68, 16.66] (получено [%s, %s])"
          % (drow["low"], drow["high"]))
    # clip: базы нет у Beam Laser — честный пропуск без выдуманного числа
    crow = next(x for x in r["rows"] if x["feature"] == "clip")
    check(crow["low"] is None and crow["high"] is None
          and "пропуск" in crow["note"],
          "clip без базы — пропуск: %r" % crow["note"])
    # агрегат массы без масс-фичи: диапазон = база
    check(r["summary"]["mass_range"] == (50.0, 50.0),
          "масса фита без масс-модификации не меняется: %r"
          % (r["summary"]["mass_range"],))
    check(r["summary"]["materials"], "материалы grade непусты")
    check(any("ED-35" in n or "вариант" in n.lower() for n in r["notes"]),
          "заметка про дубль Weapon_Overcharged есть")


def test_evaluate_afm_power_golden():
    if not DB_PATH.is_file():
        print("ОЖИДАЕТ ed.db")
        return
    ds = _dataset()
    tax = ec.load_taxonomy()
    if ds is None or tax is None:
        print("ОЖИДАЕТ датасета/таксономии")
        return
    afm_sym = _first_symbol(
        "SELECT symbol FROM modules WHERE "
        "name='Auto Field-Maintenance Unit' AND class=1 LIMIT 1")
    check(bool(afm_sym), "AFM есть в каталоге")
    con = _db()
    try:
        pwr, integ = con.execute(
            "SELECT power, integrity FROM modules WHERE symbol=? LIMIT 1",
            (afm_sym,)).fetchone()
    finally:
        con.close()
    fit = {
        "ship_id": "adder", "positions": [],
        "power_stats": {"pp_gen_mw": 8.4, "base_draw_mw": float(pwr or 0),
                        "fit_draw_mw": 0.0, "total_draw_mw": float(pwr or 0),
                        "balance_mw": 8.4 - float(pwr or 0),
                        "mass_total_t": 50.0, "mass_fit_t": 0.0,
                        "used_core": {}},
        "cost_total_cr": 10,
    }
    fit["positions"] = [{
        "label": "AFM", "fitted": True, "grp": "am", "mass": 0.0,
        "symbol": afm_sym,
        "module": {"name": "Auto Field-Maintenance Unit", "symbol": afm_sym,
                   "grp": "am", "category": "internal", "mass": 0.0,
                   "power": float(pwr or 0.0)}},
    ]
    sels = ec.build_selections(ds, tax, fit, None)
    sel = next(s for s in sels if s["key"] == "pos:0")
    idx = _bp_index(sel, "AFM_Shielded")
    check(idx >= 0, "AFM_Shielded подобран к AFM-модулю (алиасы имён)")
    r = ec.evaluate_selection(fit, None, None, sel, idx, "5", ds, tax)
    prow = next(x for x in r["rows"] if x["feature"] == "power")
    # золото анализа: AFM_Shielded G5 power [1.0, 1.0] -> ×2.0
    check(abs(prow["low"] - 2.0 * prow["base"]) < 1e-9
          and abs(prow["high"] - 2.0 * prow["base"]) < 1e-9,
          "AFM G5 power ×2.0: %s -> [%s, %s]"
          % (prow["base"], prow["low"], prow["high"]))
    # integrity: базы в ed.db нет (None) — честный пропуск
    irow = next(x for x in r["rows"] if x["feature"] == "integrity")
    check(irow["low"] is None and "пропуск" in irow["note"],
          "AFM integrity без базы — пропуск: %r" % irow["note"])
    # энергобаланс: P' = 2P -> баланс' = баланс - P
    exp_lo = r["summary"]["balance_mw"] - float(pwr)
    br = r["summary"]["balance_range"]
    check(br is not None and abs(br[0] - exp_lo) < 1e-6
          and abs(br[1] - exp_lo) < 1e-6,
          "энергобаланс при power ×2: %s (ожид. %.4f)" % (br, exp_lo))


def test_evaluate_fsd_jump_golden():
    if not DB_PATH.is_file():
        print("ОЖИДАЕТ ed.db")
        return
    ds = _dataset()
    tax = ec.load_taxonomy()
    if ds is None or tax is None:
        print("ОЖИДАЕТ датасета/таксономии")
        return
    try:
        base = jr.compute_jump_range("adder")
    except jr.JumpRangeError as e:
        print("ОЖИДАЕТ данных прыжка (coriolis-реестр): %s" % e)
        return
    fsd_sym = _first_symbol(
        "SELECT symbol FROM modules WHERE grp='fsd' AND class=? "
        "AND rating=? LIMIT 1", (base.fsd_class, base.fsd_rating))
    check(bool(fsd_sym), "FSD adder есть в каталоге ed.db")
    fit = {
        "ship_id": "adder", "positions": [],
        "power_stats": {"pp_gen_mw": 8.4, "base_draw_mw": 2.0,
                        "fit_draw_mw": 0.0, "total_draw_mw": 2.0,
                        "balance_mw": 6.4, "mass_total_t": base.mass_t,
                        "mass_fit_t": 0.0,
                        "used_core": {"fsd": {
                            "name": "Frame Shift Drive", "cls": base.fsd_class,
                            "rating": base.fsd_rating, "symbol": fsd_sym,
                            "power": 0.32}}},
        "cost_total_cr": 10,
    }
    sels = ec.build_selections(ds, tax, fit, None)
    sel = next(s for s in sels if s["key"] == "core:fsd")
    idx = _bp_index(sel, "FSD_LongRange")
    check(idx >= 0, "FSD_LongRange подобран к FSD базовой системы")
    r = ec.evaluate_selection(fit, None, None, sel, idx, "5", ds, tax)
    # Ожидание: FSD_LongRange G5 — mass [0.3, 0.3] (масса FSD растёт -> прыжок
    # уменьшается) и optmass [0.45, 0.55] (прыжок ×[1.45, 1.55]; формула
    # линейна по optmass — допущение зафиксировано в модуле). Масс-эффект
    # считаем ТОЙ ЖЕ функцией jump_range (эталон independent от кода расчёта).
    con = _db()
    try:
        fsd_mass = con.execute(
            "SELECT mass FROM modules WHERE symbol=? LIMIT 1",
            (fsd_sym,)).fetchone()[0]
    finally:
        con.close()
    m_new = float(fsd_mass or 0.0) * 1.3
    m_fit = base.mass_t - float(fsd_mass or 0.0) + m_new
    jr_exp = jr.compute_jump_range("adder",
                                   fsd=(base.fsd_class, base.fsd_rating),
                                   mass_override_t=m_fit)
    jr_range = r["summary"]["jump_range"]
    check(isinstance(jr_range, (list, tuple)) and len(jr_range) == 2,
          "диапазон прыжка построен: %s" % (jr_range,))
    check(abs(jr_range[0] - jr_exp.jump_range_ly * 1.45) < 0.05
          and abs(jr_range[1] - jr_exp.jump_range_ly * 1.55) < 0.05,
          "прыжок G5: масса %s->%s т, optmass ×[1.45, 1.55]: %s (эталон %.2f)"
          % (fsd_mass, round(m_new, 2), jr_range, jr_exp.jump_range_ly))
    check(abs(r["summary"]["jump_ly_base"] - base.jump_range_ly) < 0.05,
          "базовый прыжок = прыжок при ИСХОДНОЙ массе фита (%.2f)"
          % r["summary"]["jump_ly_base"])
    orow = next(x for x in r["rows"] if x["feature"] == "optmass")
    check(orow["low"] is not None and orow["low"] > orow["base"],
          "optmass увеличена: %s -> %s" % (orow["base"], orow["low"]))
    mrow = next(x for x in r["rows"] if x["feature"] == "mass")
    check(mrow["low"] is not None and abs(mrow["low"] - m_new) < 1e-9,
          "масса FSD ×1.3: %s -> %s" % (mrow["base"], mrow["low"]))


def test_evaluate_powerplant_pgen_golden():
    if not DB_PATH.is_file():
        print("ОЖИДАЕТ ed.db")
        return
    ds = _dataset()
    tax = ec.load_taxonomy()
    if ds is None or tax is None:
        print("ОЖИДАЕТ датасета/таксономии")
        return
    pp_sym = _first_symbol(
        "SELECT symbol FROM modules WHERE grp='pp' AND name='Power Plant' "
        "AND rating='A' AND class=2 AND extra_json LIKE '%pgen%' LIMIT 1")
    check(bool(pp_sym), "Power Plant есть в каталоге")
    con = _db()
    try:
        row = con.execute(
            "SELECT mass, power, extra_json FROM modules "
            "WHERE symbol=? LIMIT 1", (pp_sym,)).fetchone()
    finally:
        con.close()
    pgen = float(json.loads(row[2])["pgen"])
    pp_mass = float(row[0] or 0.0)
    pp_power = float(row[1] or 0.0)
    fit = {
        "ship_id": "adder", "positions": [],
        "power_stats": {"pp_gen_mw": pgen, "base_draw_mw": 2.0,
                        "fit_draw_mw": 0.0, "total_draw_mw": 2.0 + pp_power,
                        "balance_mw": pgen - 2.0 - pp_power,
                        "mass_total_t": 40.0 + pp_mass, "mass_fit_t": 0.0,
                        "used_core": {"pp": {"name": "Power Plant", "cls": 2,
                                             "rating": "A", "symbol": pp_sym,
                                             "power": pp_power}}},
        "cost_total_cr": 10,
    }
    sels = ec.build_selections(ds, tax, fit, None)
    sel = next(s for s in sels if s["key"] == "core:pp")
    idx = _bp_index(sel, "PowerPlant_Boosted")
    check(idx >= 0, "PowerPlant_Boosted подобран к энергоблоку")
    r = ec.evaluate_selection(fit, None, None, sel, idx, "5", ds, tax)
    # PowerPlant_Boosted G5: pgen [0.33, 0.4] (датасет) — выработка ×[1.33, 1.4]
    prows = [x for x in r["rows"] if x["feature"] == "pgen"][0]
    check(abs(prows["base"] - pgen) < 1e-9, "база pgen = %s" % pgen)
    check(abs(prows["low"] - pgen * 1.33) < 1e-9
          and abs(prows["high"] - pgen * 1.4) < 1e-9,
          "pgen G5 ×[1.33, 1.4]: %s -> [%s, %s]"
          % (pgen, prows["low"], prows["high"]))
    # энергобаланс: draw_others = 2.0; баланс' = pp*(1+mod) - 2.0
    b_lo, b_hi = r["summary"]["balance_range"]
    check(abs(b_lo - (pgen * 1.33 - 2.0)) < 1e-6
          and abs(b_hi - (pgen * 1.4 - 2.0)) < 1e-6,
          "энергобаланс с pgen-модом: [%s, %s]" % (b_lo, b_hi))


def test_evaluate_bulkhead_armor_golden():
    if not DB_PATH.is_file():
        print("ОЖИДАЕТ ed.db")
        return
    ds = _dataset()
    tax = ec.load_taxonomy()
    if ds is None or tax is None:
        print("ОЖИДАЕТ датасета/таксономии")
        return
    bh = {"ship_id": "adder", "id": "BD", "name": "Reinforced Alloy",
          "mass": 3.0, "hullboost": 1.52}
    con = _db()
    try:
        row = con.execute(
            "SELECT mass, hullboost, base_armour FROM ship_bulkheads "
            "JOIN ships ON lower(ships.id)=lower(ship_bulkheads.ship_id) "
            "WHERE lower(ship_bulkheads.ship_id)='adder' "
            "AND lower(ship_bulkheads.id)='bd' LIMIT 1").fetchone()
        base_armour = float(row[2])
        bh_mass, bh_hb = float(row[0]), float(row[1])
    finally:
        con.close()
    check(abs(bh_mass - 3.0) < 1e-9 and abs(bh_hb - 1.52) < 1e-9,
          "золото: adder BD mass=3.0 hullboost=1.52 (получено %s/%s)"
          % (bh_mass, bh_hb))
    bh = dict(bh, mass=bh_mass, hullboost=bh_hb)
    fit = {"ship_id": "adder", "positions": [],
           "power_stats": {"pp_gen_mw": 8.4, "base_draw_mw": 2.0,
                           "fit_draw_mw": 0.0, "total_draw_mw": 2.0,
                           "balance_mw": 6.4, "mass_total_t": 40.0 + bh_mass,
                           "mass_fit_t": 0.0, "used_core": {}},
           "cost_total_cr": 10}
    sels = ec.build_selections(ds, tax, fit, bh)
    sel = next((s for s in sels if s["key"] == "bulkhead"), None)
    check(sel is not None, "позиция «Броня корпуса» доступна при выбранной броне")
    idx = _bp_index(sel, "Armour_HeavyDuty")
    check(idx >= 0, "Armour_HeavyDuty в подборе брони")
    r = ec.evaluate_selection(fit, bh, base_armour, sel, idx, "5", ds, tax)
    # золото анализа: Armour_HeavyDuty G5 mass [0.3, 0.3] -> ×1.3
    mrow = next(x for x in r["rows"] if x["feature"] == "mass")
    check(abs(mrow["low"] - bh_mass * 1.3) < 1e-9,
          "масса брони ×1.3: %s -> %s" % (bh_mass, mrow["low"]))
    mr = r["summary"]["mass_range"]
    check(abs(mr[0] - (40.0 + bh_mass - bh_mass + bh_mass * 1.3)) < 1e-6
          and abs(mr[1] - mr[0]) < 1e-6,
          "масса фита с бронёй ×1.3: [%s, %s]" % (mr[0], mr[1]))
    # броня: композиция hullboost + формула hull_armor (Calculations.js:616)
    hb_low = (1.0 + bh_hb) * 1.27 - 1.0
    hb_high = (1.0 + bh_hb) * 1.32 - 1.0
    ar = r["summary"]["armor_range"]
    check(abs(ar[0] - ha.bulkhead_armor(base_armour, hb_low)) < 0.05
          and abs(ar[1] - ha.bulkhead_armor(base_armour, hb_high)) < 0.05,
          "броня [%s, %s] = hull_armor(%s, композиция)" % (ar[0], ar[1],
                                                           base_armour))
    # резисты — масштаб от остатка (база BD kinres = -0.2)
    krow = next(x for x in r["rows"] if x["feature"] == "kinres")
    check(krow["low"] is not None and "остатк" in krow["note"],
          "kinres брони — масштаб от остатка: %s" % krow["note"])


# ---------------------------------------------------------------- (д)+(е)

def test_degradation_and_no_network():
    # отсутствующая таксономия
    with tempfile.TemporaryDirectory() as td:
        missing = Path(td) / "nope.json"
        ok, reason = ec.taxonomy_status(missing)
        check(not ok and reason == "file_missing", "file_missing: %s" % reason)
        check(ec.load_taxonomy(missing) is None, "load_taxonomy -> None")
        broken = Path(td) / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        ok, reason = ec.taxonomy_status(broken)
        check(not ok and reason == "invalid_json", "invalid_json: %s" % reason)
        check(ec.load_taxonomy(broken) is None, "битая таксономия -> None")
        empty = Path(td) / "empty.json"
        empty.write_text(json.dumps({"modifications": {}}), encoding="utf-8")
        ok, reason = ec.taxonomy_status(empty)
        check(not ok and reason == "wrong_structure",
              "пустая таксономия -> wrong_structure: %s" % reason)
    # calc_status / evaluate без данных — без исключений
    tax = ec.load_taxonomy()
    ok, reason = ec.calc_status(None, tax)
    check(not ok and reason == "dataset_missing", "dataset_missing: %s" % reason)
    ok, reason = ec.calc_status({"blueprints": []}, None)
    check(not ok and reason == "taxonomy_missing", "taxonomy_missing: %s" % reason)
    check(ec.build_selections(None, tax, None, None) == [],
          "build_selections(None) -> []")
    r = ec.evaluate_selection(None, None, None, None, 0, "5",
                              {"blueprints": []}, tax)
    check(r["summary"].get("unavailable") == "taxonomy_missing"
          or r["summary"].get("unavailable") == "no_selection",
          "evaluate без таксономии/выбора — честный unavailable: %s"
          % r["summary"].get("unavailable"))
    # отсутствие сети: мок socket — расчёт не обращается к сети
    ds = _dataset()
    if ds is None or tax is None:
        print("ОЖИДАЕТ датасета: no-network проверка пропущена")
        return
    fit = _synthetic_fit("Hpt_BeamLaser_Fixed_Small")
    sels = ec.build_selections(ds, tax, fit, None)

    def _boom(*a, **k):
        raise AssertionError("сетевой доступ в расчёте запрещён")

    with mock.patch.object(socket, "socket", _boom), \
            mock.patch.object(socket, "create_connection", _boom):
        for s in sels:
            ec.evaluate_selection(fit, None, None, s, 0, "1", ds, tax)
    check(True, "расчёт без сети (мок socket не вызван)")


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("OK: %s" % t.__name__)
    print("RESULT: PASS — %d проверок в %d тестах" % (CHECKS, len(tests)))
    return 0


if __name__ == "__main__":
    sys.exit(main())