"""Тесты app/fit_ship_stats.py — пересчёт характеристик корабля по формулам
Coriolis (заказ W2-J4, instructions/2027-01-02-fit-tiers/WAVE-2.md §2.2).

Изоляция: 0 сетевых вызовов; настоящий knowledge/ed.db читается mode=ro
только для контрольных точек реальных модулей (Thrusters 8A, генератор щита,
HRP, Cargo Rack, ship_bulkheads Mirrored/Reactive Surface Composite) и
пропускается при его отсутствии; остальные тесты — на синтетических
фикстурах. Ожидаемые значения кривых масса вычисляются НЕЗАВИСИМЫМ
переносом формулы Coriolis (Calculations.js:61-75) внутри самого теста
(DOD п.п. 1, 5: «тест проверяет равенство Python-функции контрольному
значению, вычисленному независимым расчётом формулы»).

Стиль — как app/tests/test_fit_cost.py. Запуск: из корня
`python _scratch/night-fit-tools/run_target_tests.py app/tests/test_fit_ship_stats.py`.
"""
from __future__ import annotations

import json
import math
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import fit_ship_stats as fss  # noqa: E402

DB = ROOT / "knowledge" / "ed.db"


class _Skip(Exception):
    """Пропуск теста при отсутствии ed.db (автономный запуск без pytest)."""


def _db():
    if not DB.exists():
        raise _Skip("ed.db отсутствует")
    return sqlite3.connect(DB.resolve().as_uri() + "?mode=ro", uri=True)


def _extra_of(sql, params=()):
    con = _db()
    try:
        row = con.execute(sql, params).fetchone()
    finally:
        con.close()
    assert row is not None, "строка не найдена в ed.db: %s" % sql
    return json.loads(row[0]) if row[0] else {}


def _js_mul(mass, min_mass, opt_mass, max_mass, min_mul, opt_mul, max_mul):
    """Независимый дословный перенос Calculations.js:61-75 для сверки."""
    xnorm = min(1.0, (max_mass - mass) / (max_mass - min_mass))
    exponent = math.log((opt_mul - min_mul) / (max_mul - min_mul)) / \
        math.log(min(1.0, (max_mass - opt_mass) / (max_mass - min_mass)))
    return min_mul + (xnorm ** exponent) * (max_mul - min_mul)


SHIP = {"id": "test_ship", "name": "Test Ship", "hull_mass_t": 30.0,
        "base_armour": 90.0, "base_shield_mj": 100.0, "hardness": 35.0,
        "heat_capacity": 170.0, "speed_ms": 220.0, "boost_ms": 320.0,
        "pitch_dps": 38.0, "roll_dps": 100.0, "yaw_dps": 14.0}


def _pos(grp, name, extra=None, **kw):
    # Колонки модуля (damage/mass/power) — в module (как в fit_engine),
    # остальные kw (on/cargo_t/...) — на уровень позиции.
    module = {"name": name, "extra": dict(extra or {}),
              "mass": kw.pop("mass", 0.0)}
    for col in ("damage", "power", "integrity"):
        if col in kw:
            module[col] = kw.pop(col)
    p = {"key": name, "label": name, "symbol": None, "fitted": True,
         "grp": grp, "module": module}
    p.update(kw)
    return p


def _sg_pos(**over):
    extra = {"minmass": 1680.0, "optmass": 3360.0, "maxmass": 5040.0,
             "minmul": 0.96, "optmul": 1.0, "maxmul": 1.16,
             "thermres": -0.2, "kinres": 0.4, "explres": 0.0,
             "regen": 40.0, "brokenregen": 20.0, "distdraw": 2.0}
    extra.update(over)
    return _pos("sg", "Shield Generator", extra, mass=20.0)


def _thr_pos():
    return _pos("t", "Thrusters", {"minmass": 1680.0, "optmass": 3360.0,
                                   "maxmass": 5040.0, "minmul": 0.96,
                                   "optmul": 1.0, "maxmul": 1.16}, mass=100.0)


# ---------------------------------------------------------------------------
# п.1: кривая массы множителя (Calculations.js:61-75)
# ---------------------------------------------------------------------------

THR8A = (1680.0, 3360.0, 5040.0, 0.96, 1.0, 1.16)  # DOD: minmass..maxmul


def test_thrusters_8a_params_match_dod():
    extra = _extra_of("SELECT extra_json FROM modules WHERE grp='t' "
                      "AND class=8 AND rating='A' LIMIT 1")
    assert float(extra["minmass"]) == THR8A[0]
    assert float(extra["optmass"]) == THR8A[1]
    assert float(extra["maxmass"]) == THR8A[2]
    assert float(extra["minmul"]) == THR8A[3]
    assert float(extra["optmul"]) == THR8A[4]
    assert float(extra["maxmul"]) == THR8A[5]


def test_mass_curve_control_points_thrusters():
    mul, note = fss.mass_curve_mul(THR8A[1], *THR8A)  # mass == optMass
    assert note is None
    assert abs(mul - THR8A[4]) < 1e-6  # ровно optMul (корни логарифмов)
    # Крайние точки дословной формулы: лёгкий корабль — БОЛЬШИЙ множитель.
    # mul(minMass) = minMul + 1*(maxMul-minMul) = maxMul; mul(maxMass) = minMul.
    m_min, _ = fss.mass_curve_mul(THR8A[0], *THR8A)
    m_max, _ = fss.mass_curve_mul(THR8A[2], *THR8A)
    assert abs(m_min - THR8A[5]) < 1e-9
    assert abs(m_max - THR8A[3]) < 1e-9
    # Независимый перенос формулы JS на массах ДО maxMass включительно:
    # за maxMass JS-формула дала бы NaN (отрицательное основание дроби),
    # а Python намеренно упинает кривую в плато minMul — защита из DOD п.1.
    for mass in (0.0, 500.0, 1680.0, 2500.0, 3360.0, 4200.0, 5040.0):
        got, _ = fss.mass_curve_mul(mass, *THR8A)
        assert abs(got - _js_mul(mass, *THR8A)) < 1e-12


def test_mass_curve_overflow_and_guards():
    # масса 2*maxMass — конечное число без исключения (плато minMul).
    mul, _ = fss.mass_curve_mul(2 * THR8A[2], *THR8A)
    assert math.isfinite(mul)
    assert abs(mul - THR8A[3]) < 1e-9
    # Свип по всей области — никогда не NaN/комплексное/исключение.
    for i in range(201):
        mass = 2 * THR8A[2] * i / 200.0
        mul, _ = fss.mass_curve_mul(mass, *THR8A)
        assert math.isfinite(mul)
        assert THR8A[3] - 1e-9 <= mul <= THR8A[5] + 1e-9
    # Вырожденная кривая (maxMass <= minMass) — optMul без падения.
    mul, note = fss.mass_curve_mul(100.0, 500.0, 300.0, 500.0,
                                   0.9, 1.0, 1.1)
    assert abs(mul - 1.0) < 1e-12 and note


# ---------------------------------------------------------------------------
# п.2: ёмкость щита (масса = hull_mass_t, НЕ масса фита)
# ---------------------------------------------------------------------------

def test_shield_generator_uses_hull_mass_not_fit_mass():
    light = fss.compute_ship_fit_stats(SHIP, [_sg_pos(), _thr_pos()])
    heavy = fss.compute_ship_fit_stats(
        SHIP, [_sg_pos(), _thr_pos(),
               _pos("hr", "HRP", {"hullreinforcement": 10.0}, mass=400.0)])
    assert light["shield"]["generator_mj"] == heavy["shield"]["generator_mj"]
    expected = 100.0 * _js_mul(SHIP["hull_mass_t"], *THR8A)
    assert abs(light["shield"]["generator_mj"] - expected) < 1e-9


def test_shield_generator_real_sg_params():
    extra = _extra_of("SELECT extra_json FROM modules WHERE grp='sg' "
                      "AND class=7 AND rating='A' LIMIT 1")
    params = (float(extra["minmass"]), float(extra["optmass"]),
              float(extra["maxmass"]), float(extra["minmul"]),
              float(extra["optmul"]), float(extra["maxmul"]))
    mass = SHIP["hull_mass_t"]
    mul, _ = fss.mass_curve_mul(mass, *params)
    assert abs(mul - _js_mul(mass, *params)) < 1e-12
    assert abs(fss.mass_curve_mul(params[1], *params)[0] - params[4]) < 1e-6


def test_shield_total_with_boosters_and_gsrp():
    b1 = _pos("sb", "Booster 1", {"shieldboost": 0.05}, mass=5.0)
    b2 = _pos("sb", "Booster 2", {"shieldboost": 0.05}, mass=5.0)
    g = _pos("gsrp", "Guardian Shield Reinforcement",
             {"shieldaddition": 44}, mass=2.0)
    st = fss.compute_ship_fit_stats(SHIP, [_sg_pos(), b1, b2, g])
    gen = st["shield"]["generator_mj"]
    assert abs(st["shield"]["total_mj"] - (gen * 1.10 + 44.0)) < 1e-9


# ---------------------------------------------------------------------------
# п.3: сопротивления щита
# ---------------------------------------------------------------------------

def test_shield_resistances_no_boosters():
    st = fss.compute_ship_fit_stats(SHIP, [_sg_pos(), _thr_pos()],
                                    sys_pips=4)
    sh = st["shield"]
    # sg kinres=0.4 → sg_mult=0.6, combined<max(0.42)? 0.6 >= 0.42 → base=0.6.
    assert sh["res_pct_no_sys"]["K"] == 40.0
    # thermres=-0.2 → base=1.2 → уязвимость −20%.
    assert sh["res_pct_no_sys"]["T"] == -20.0
    # SYS-пипсы: sysResistance(4)=0.6 → множитель *0.4.
    assert abs(sh["damage_mult_with_sys"]["K"]
               - sh["damage_mult_no_sys"]["K"] * (1.0 - 0.6)) < 1e-9
    assert any("60%" in a or "0.6" in a for a in st["assumptions"])


def test_shield_boosters_diminishing_and_low_gain_hint():
    # 8 бустеров thermres=0.5: diminishing (max=0.84) → base=combined/2,
    # прирост 9-го бустера < 1 п.п. → подсказка модели.
    boosters = [_pos("sb", "B%d" % i,
                     {"shieldboost": 0.02, "thermres": 0.5}, mass=5.0)
                for i in range(8)]
    st = fss.compute_ship_fit_stats(SHIP, [_sg_pos()] + boosters)
    sg_mult_T = 1.2
    combined = sg_mult_T * (0.5 ** 8)
    assert combined < sg_mult_T * 0.7  # ветка diminishing
    expected = fss.map_into_diminishing_range(sg_mult_T * 0.7 / 2.0,
                                              sg_mult_T * 0.7, combined)
    assert abs(st["shield"]["damage_mult_no_sys"]["T"] - expected) < 1e-12
    assert any("убывающей отдачи" in h for h in
               st["shield"]["booster_hints"])


def test_respect_on_off_excludes_disabled_booster():
    off = _pos("sb", "Booster off", {"shieldboost": 0.2}, mass=5.0, on=False)
    st_default = fss.compute_ship_fit_stats(SHIP, [_sg_pos(), off])
    st_strict = fss.compute_ship_fit_stats(SHIP, [_sg_pos(), off],
                                           respect_on_off=True)
    gen = st_default["shield"]["generator_mj"]
    assert abs(st_default["shield"]["total_mj"] - gen * 1.2) < 1e-9
    assert abs(st_strict["shield"]["total_mj"] - gen) < 1e-9# ---------------------------------------------------------------------------
# п.4: корпус/броня (Calculations.js:614-695, 628-631, 1113-1122)
# ---------------------------------------------------------------------------

def test_hull_composites_from_db_by_diminishing_formula():
    con = _db()
    try:
        rows = {r[0]: r for r in con.execute(
            "SELECT name, mass, hullboost, kinres, thermres, explres, causres "
            "FROM ship_bulkheads WHERE ship_id='adder' AND name IN "
            "('Mirrored Surface Composite','Reactive Surface Composite')")}
    finally:
        con.close()
    mirrored = {"mass": rows["Mirrored Surface Composite"][1],
                "hullboost": rows["Mirrored Surface Composite"][2],
                "kinres": rows["Mirrored Surface Composite"][3],
                "thermres": rows["Mirrored Surface Composite"][4],
                "explres": rows["Mirrored Surface Composite"][5],
                "causres": rows["Mirrored Surface Composite"][6]}
    reactive = {"mass": rows["Reactive Surface Composite"][1],
                "hullboost": rows["Reactive Surface Composite"][2],
                "kinres": rows["Reactive Surface Composite"][3],
                "thermres": rows["Reactive Surface Composite"][4],
                "explres": rows["Reactive Surface Composite"][5],
                "causres": rows["Reactive Surface Composite"][6]}
    # Без HRP: combined = armour_mult, формула diminishingReturnsArmour.
    st_m = fss.compute_ship_fit_stats(SHIP, [_thr_pos()],
                                      bulkhead_row=mirrored)
    st_r = fss.compute_ship_fit_stats(SHIP, [_thr_pos()],
                                      bulkhead_row=reactive)
    hull_m, hull_r = st_m["hull"], st_r["hull"]
    # armorBulkheads = 90 * (1 + 2.5) = 315 (Calculations.js:616).
    assert abs(hull_m["bulkhead_armor"] - 315.0) < 1e-9
    assert hull_m["hrp_reinforcement"] == 0.0
    assert hull_m["total_armor"] == 315.0
    # Mirrored: kin −0.75 → mult 1.75 → max_a=0.7, diminished 1.225 >= 0.7 →
    # итог combined → res = −75%; therm 0.5 → mult 0.5 → res = 50%.
    assert hull_m["res_pct"]["K"] == -75.0
    assert hull_m["res_pct"]["T"] == 50.0
    assert hull_m["res_pct"]["E"] == -50.0
    # Reactive: kin 0.25 → mult 0.75 → max_a=0.7, combined 0.75,
    # diminished 0.725 >= 0.7 → combined → res = 25% (НЕ простое «+25%
    # из 1-res» только совпадением: формула даёт тот же итог через ветку
    # combined; при mult < 0.7 сработала бы ветка diminished).
    assert hull_r["res_pct"]["K"] == 25.0
    assert hull_r["res_pct"]["T"] == -40.0
    assert hull_r["res_pct"]["E"] == 20.0
    # Контроль независимой формулой:
    dim = fss.diminishing_returns_armour([0.75])
    assert abs(dim - 0.75) < 1e-12
    assert dim == hull_r["damage_mult"]["K"]


def test_hrp_reinforcement_two_terms():
    # Calculations.js:628-631: базовый hullreinforcement + baseArmour*
    # *hullboost/10000. Стоковый hr из каталога hullboost не имеет → 0.
    hr_extra = {"hullreinforcement": 30.0, "kinres": 0.0,
                "thermres": 0.0, "explres": 0.0}
    st = fss.compute_ship_fit_stats(
        SHIP, [_thr_pos(), _pos("hr", "HRP", hr_extra, mass=2.0)],
        bulkhead_row={"mass": 0.0, "hullboost": 0.0, "kinres": 0.0,
                      "thermres": 0.0, "explres": 0.0, "causres": 0.0})
    hull = st["hull"]
    assert abs(hull["hrp_reinforcement"] - 30.0) < 1e-9
    assert abs(hull["total_armor"] - (90.0 + 30.0)) < 1e-9
    # Инженерный hullboost в промилле (если поле есть в modified_extra).
    st2 = fss.compute_ship_fit_stats(
        SHIP, [_thr_pos(),
               {"key": "hr2", "label": "HRP mod", "fitted": True, "grp": "hr",
                "module": {"name": "HRP", "extra": hr_extra},
                "modified_extra": dict(hr_extra, hullboost=2000.0)}],
        bulkhead_row={"mass": 0.0, "hullboost": 0.0, "kinres": 0.0,
                      "thermres": 0.0, "explres": 0.0, "causres": 0.0})
    # 30 + (90 * 2000 / 10000) = 30 + 18 = 48.
    assert abs(st2["hull"]["hrp_reinforcement"] - 48.0) < 1e-9


def test_hrp_real_module_keys_from_db():
    extra = _extra_of("SELECT extra_json FROM modules WHERE grp='hr' "
                      "AND class=5 LIMIT 1")
    for key in ("hullreinforcement", "kinres", "thermres", "explres"):
        assert key in extra, "в hr extra_json нет ключа %s" % key
    st = fss.compute_ship_fit_stats(
        SHIP, [_thr_pos(), _pos("hr", "HRP", extra, mass=2.0)],
        bulkhead_row={"mass": 0.0, "hullboost": 0.0, "kinres": 0.0,
                      "thermres": 0.0, "explres": 0.0, "causres": 0.0})
    expected = float(extra["hullreinforcement"])  # hullboost у стока отсутствует
    assert abs(st["hull"]["hrp_reinforcement"] - expected) < 1e-9


# ---------------------------------------------------------------------------
# п.5: скорость/буст/манёвренность (Calculations.js:270-316)
# ---------------------------------------------------------------------------

def test_speed_boost_at_opt_mass_and_4_eng_pips():
    ship = dict(SHIP)
    # масса раскладки = optmass двигателей → speed ≈ speed_ms * optmul.
    st = fss.compute_ship_fit_stats(ship, [_sg_pos(), _thr_pos()],
                                    power_stats={"mass_total_t": 3360.0,
                                                 "pd_info": None})
    dy = st["dynamics"]
    assert dy["eng_pips"] == 4
    assert abs(dy["speed_ms"] - 220.0 * 1.0) < 1e-6
    assert abs(dy["boost_ms"] - 320.0 * 1.0) < 1e-6
    assert dy["above_opt_mass_t"] == 0.0
    # Направление: тяжелее оптимума → множитель ниже optmul; легче → выше.
    mul_heavy, _ = fss.mass_curve_mul(4200.0, *THR8A)
    mul_light, _ = fss.mass_curve_mul(1000.0, *THR8A)
    assert mul_heavy < 1.0 < mul_light


def test_speed_curve_matches_js_and_overflow_safe():
    st = fss.compute_ship_fit_stats(SHIP, [_sg_pos(), _thr_pos()],
                                    power_stats={"mass_total_t": 2500.0,
                                                 "pd_info": None})
    expected = 220.0 * _js_mul(2500.0, *THR8A)
    assert abs(st["dynamics"]["speed_ms"] - expected) < 0.05
    # Перегруз за maxMass: конечное число, предупреждение человеческим текстом.
    st2 = fss.compute_ship_fit_stats(SHIP, [_sg_pos(), _thr_pos()],
                                     power_stats={"mass_total_t": 10080.0,
                                                  "pd_info": None})
    assert math.isfinite(st2["dynamics"]["speed_ms"])
    assert any("максимальной массы двигателей" in w
               for w in st2["warnings"])


def test_maneuver_index_no_rotation_keys():
    st = fss.compute_ship_fit_stats(SHIP, [_sg_pos(), _thr_pos()],
                                    power_stats={"mass_total_t": 3360.0,
                                                 "pd_info": None})
    dy = st["dynamics"]
    assert dy["maneuver_index"] == dy["cur_nav_spd_mul"]
    assert any("НЕ градусы/с" in a for a in st["assumptions"])
    assert any("заводские базовые угловые скорости" in a
               for a in st["assumptions"])


# ---------------------------------------------------------------------------
# п.6: WEP-конденсатор (Calculations.js:1036-1056, 813-815)
# ---------------------------------------------------------------------------

def _laser_pos():
    return _pos("bl", "Beam Laser",
                {"distdraw": 1.94, "damagedist": {"T": 1},
                 "thermload": 3.5}, damage=9.8, mass=2.0)


def _pd(power_stats, weprate=2.0, wepcap=120.0):
    power_stats["pd_info"] = {"weprate": weprate, "wepcap": wepcap}
    return power_stats


def test_wep_drain_direction_pips_nonlinear():
    ps4 = _pd({"mass_total_t": 100.0})
    ps2 = _pd({"mass_total_t": 100.0})
    st4 = fss.compute_ship_fit_stats(SHIP, [_sg_pos(), _thr_pos(),
                                            _laser_pos(), _laser_pos()],
                                     wep_pips=4, power_stats=ps4)
    st2 = fss.compute_ship_fit_stats(SHIP, [_sg_pos(), _thr_pos(),
                                            _laser_pos(), _laser_pos()],
                                     wep_pips=2, power_stats=ps2)
    t4 = st4["weapons"]["sustained_fire_seconds"]
    t2 = st2["weapons"]["sustained_fire_seconds"]
    seps = 2 * 1.94
    rate4 = 2.0 * (4 / 4.0) ** 1.1          # = 2.0
    rate2 = 2.0 * (2 / 4.0) ** 1.1          # ≈ 0.933 — НЕ линейно 1.0!
    assert abs(rate2 - 2.0 * 0.5 ** 1.1) < 1e-12
    assert abs(t4 - 120.0 / (seps - rate4)) < 0.1
    assert abs(t2 - 120.0 / (seps - rate2)) < 0.1
    # Направление: меньше пипсов WEP → зарядка ниже → время короче.
    assert t2 < t4


def test_wep_infinite_fire_when_recharge_covers():
    ps = _pd({"mass_total_t": 100.0}, weprate=10.0)
    st = fss.compute_ship_fit_stats(SHIP, [_sg_pos(), _thr_pos(),
                                           _laser_pos()], wep_pips=4,
                                    power_stats=ps)
    w = st["weapons"]
    assert w["infinite_fire"] is True
    assert w["sustained_fire_seconds"] is None
    assert "∞" in w["wep_note"]


def test_wep_projectile_cycle_formula():
    # Снарядное оружие: seps = clip*distdraw/(clip*fireint+reload)
    # (тождество строки 1042 при rof=1/fireint).
    mc = _pos("mc", "Multi-Cannon",
              {"clip": 100, "fireint": 0.14, "reload": 4, "distdraw": 0.11,
               "damagedist": {"K": 1}}, damage=2.19, mass=8.0)
    ps = _pd({"mass_total_t": 100.0}, weprate=0.5, wepcap=100.0)
    st = fss.compute_ship_fit_stats(SHIP, [_sg_pos(), _thr_pos(), mc],
                                    wep_pips=4, power_stats=ps)
    seps = 100 * 0.11 / (100 * 0.14 + 4)  # = 11/18
    drain = seps - 0.5
    assert abs(st["weapons"]["total_seps"] - seps) < 1e-3
    assert abs(st["weapons"]["sustained_fire_seconds"] - 100.0 / drain) < 0.1


def test_wep_no_pd_data_honest_none():
    st = fss.compute_ship_fit_stats(SHIP, [_sg_pos(), _thr_pos(), _laser_pos()],
                                    power_stats={"pd_info": None})
    w = st["weapons"]
    assert w["sustained_fire_seconds"] is None
    assert "распределителя WEP" in w["wep_note"]


def test_modified_damage_positions_change_dps():
    stock = _pos("mc", "Multi-Cannon",
                 {"clip": 100, "fireint": 0.14, "reload": 4,
                  "distdraw": 0.11, "damagedist": {"K": 1}},
                 damage=2.19, mass=8.0)
    mod = _pos("mc", "Multi-Cannon",
               {"clip": 100, "fireint": 0.14, "reload": 4,
                "distdraw": 0.11, "damagedist": {"K": 1}},
               damage=10.0, mass=8.0)  # ступень В: колонка damage уже изменена
    st_s = fss.compute_ship_fit_stats(SHIP, [_sg_pos(), _thr_pos(), stock],
                                      power_stats={"pd_info": None})
    st_m = fss.compute_ship_fit_stats(SHIP, [_sg_pos(), _thr_pos(), mod],
                                      power_stats={"pd_info": None})
    assert st_m["weapons"]["per_type_dps"]["K"] > \
        st_s["weapons"]["per_type_dps"]["K"] * 4


# ---------------------------------------------------------------------------
# пп.7–8: тепло, трюм, предупреждения
# ---------------------------------------------------------------------------

def test_heat_thermload_sum_and_ratio():
    st = fss.compute_ship_fit_stats(
        SHIP, [_sg_pos(), _thr_pos(), _laser_pos(), _laser_pos()],
        power_stats={"pd_info": None}, baseline_thermload=3.5)
    w = st["weapons"]
    assert abs(w["heat_thermload_sum"] - 7.0) < 1e-9  # sg thermload нет, 2*3.5
    assert abs(w["heat_ratio_to_baseline"] - 2.0) < 1e-9
    assert any("абсолютные градусы" in a for a in st["assumptions"])


def test_cargo_capacity_key_and_limpet_warning():
    extra = _extra_of("SELECT extra_json FROM modules WHERE grp='cr' "
                      "AND class=6 LIMIT 1")
    assert "cargo" in extra  # фактический ключ вместимости Cargo Rack
    rack = _pos("cr", "Cargo Rack", {"cargo": 32}, mass=0.0)
    st = fss.compute_ship_fit_stats(SHIP, [_sg_pos(), _thr_pos(), rack])
    assert st["practicality"]["cargo_capacity_t"] == 32.0
    assert st["practicality"]["cargo_warning"] is None
    # Контроллер лимпетов без грузовых стоек → предупреждение.
    limpet = _pos("cc", "Collector Limpet Controller", {}, mass=1.0)
    st2 = fss.compute_ship_fit_stats(SHIP, [_sg_pos(), _thr_pos(), limpet])
    assert st2["practicality"]["cargo_capacity_t"] == 0.0
    assert "лимпетам и добываемым материалам нужно место в трюме" in \
        st2["practicality"]["cargo_warning"]


def test_engine_mass_warnings_human_text():
    st = fss.compute_ship_fit_stats(SHIP, [_sg_pos(), _thr_pos()],
                                    power_stats={"mass_total_t": 4000.0,
                                                 "pd_info": None})
    assert any("оптимальной массы двигателей" in w for w in st["warnings"])
    assert any("сухая" in a for a in st["assumptions"])


# ---------------------------------------------------------------------------
# п.9: compare_two_fit_stats — «п.п.» и разделители
# ---------------------------------------------------------------------------

def test_compare_two_fit_stats_pp_and_formatting():
    ship = dict(SHIP, base_shield_mj=1234.0)
    st_a = fss.compute_ship_fit_stats(ship, [_sg_pos(), _thr_pos()],
                                      power_stats={"mass_total_t": 3360.0,
                                                   "pd_info": None})
    b1 = _pos("sb", "Booster 1", {"shieldboost": 0.05, "kinres": 0.25},
              mass=5.0)
    b2 = _pos("sb", "Booster 2", {"shieldboost": 0.05, "kinres": 0.25},
              mass=5.0)
    st_b = fss.compute_ship_fit_stats(ship, [_sg_pos(), _thr_pos(), b1, b2],
                                      power_stats={"mass_total_t": 3370.0,
                                                   "pd_info": None})
    rows = fss.compare_two_fit_stats(st_a, st_b, "Loadout", "Ступень T3b")
    by_metric = {r[0]: r for r in rows}
    kin_row = by_metric["Сопротивление щита (кинетический), %"]
    assert kin_row[3].endswith("п.п.")  # дельта в ПРОЦЕНТНЫХ ПУНКТАХ
    assert "%" not in kin_row[3] or "п.п." in kin_row[3]
    mj_row = by_metric["Ёмкость щита, МДж"]
    # A: 1234 * mul(30т)=1.16 (плато) = 1431.44 -> «1 431»;
    # B: * 1.10 (бустеры) = 1574.584 -> «1 575»; разделители тысяч.
    assert mj_row[1] == "1 431"
    assert mj_row[2] == "1 575"
    assert mj_row[3].startswith("+")
    mass_row = by_metric["Масса, т"]
    assert mass_row[3].startswith("+")
    hull_row = by_metric["Прочность корпуса (ед. каталога)"]
    assert hull_row[3] == "—"  # броня не передавалась в обоих — равны None
    # Сопротивление корпуса: дельта тоже «п.п.» (строка присутствует).
    assert "Сопротивление корпуса (кинетический), %" in by_metric


def test_compare_rows_delta_minus_sign():
    rows = fss.compare_two_fit_stats(
        {"shield": {"total_mj": 100.0}, "hull": {}, "dynamics":
         {"mass_t": 100.0, "speed_ms": 200.0, "boost_ms": 300.0},
         "weapons": {}, "practicality": {}},
        {"shield": {"total_mj": 80.0}, "hull": {}, "dynamics":
         {"mass_t": 120.0, "speed_ms": 200.0, "boost_ms": 300.0},
         "weapons": {}, "practicality": {}},
        "A", "B")
    by_metric = {r[0]: r for r in rows}
    assert by_metric["Ёмкость щита, МДж"][3].startswith("−")  # U+2212
    assert by_metric["Масса, т"][3].startswith("+")


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    n_skip = 0
    for t in tests:
        try:
            t()
        except _Skip as e:
            n_skip += 1
            print("skip: %s (%s)" % (t.__name__, e))
            continue
        print("ok:", t.__name__)
    print("FIT SHIP STATS: PASS (%d тестов, %d пропущено без ed.db)"
          % (len(tests) - n_skip, n_skip))
    return 0


if __name__ == "__main__":
    sys.exit(main())