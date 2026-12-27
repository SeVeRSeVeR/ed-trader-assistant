"""Тесты app/jump_range.py (постановка night-12 A1; спека v2 решение Q2).

Золотые значения — арифметика формулы night-10c F1 / night-11 D1.1 по
ФАКТИЧЕСКИМ полям data/coriolis (сверено перед написанием тестов, НЕ подгонка):
  5E  Int_Hyperdrive_Size5_Class1: optmass=560, fuelmul=0.011, fuelpower=2.45,
      maxfuel=3.3.  @250 т, fuel>=3.3: (3.3/0.011)^(1/2.45) x 560/250 =
      300^0.408163 x 2.24 = 10.2589 x 2.24 = 22.98 ly  (сходится с F4 night-10c);
  7E  Int_Hyperdrive_Size7_Class1: optmass=1440, fuelmul=0.011, fuelpower=2.75,
      maxfuel=8.5.  @900 т, fuel>=8.5: (8.5/0.011)^(1/2.75) x 1440/900 =
      772.727^0.363636 x 1.6 = 11.2251 x 1.6 = 17.96 ly;
  Adder defaults: hull 35 + PP 5 + движки 5 + FSD 5 + LS 1.3 + PD 2.5 +
      радар 5 + бак 0 = 58.8 т; fuel = min(0.36+8, maxfuel 1.2) = 1.2;
      (1.2/0.011)^(1/2.15) x 80/58.8 = 8.868 x 1.3605 = 12.06 ly;
  Cobra Mk V (cobramkv): FSD-дефолт — id-код 'FS' ->
      Int_Hyperdrive_Overcharge_Size4_Class1 (optmass 350, maxfuel 2);
      масса defaults = 200 т (hull 150 + модули 50); fuel cap = 2.
ВНИМАНИЕ: суффикс 'ClassN' в symbol coriolis НЕ равен полю class (Class1 =
рейтинг E) — резолв только по полям class/rating (проверено данным).
Запуск: из корня `python app/tests/test_jump_range.py` или run_all.py.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.jump_range import (JumpRangeError, compute_jump_range,  # noqa: E402
                            jump_range_from_fsd, resolve_fsd, resolve_ship)


def main() -> int:
    checks = 0

    def ok(cond: bool, msg: str) -> None:
        nonlocal checks
        assert cond, f"FAIL: {msg}"
        checks += 1

    # ================= чистая формула (золотые) =================
    f5e = resolve_fsd((5, "E"))
    ok(f5e["symbol"] == "Int_Hyperdrive_Size5_Class1",
       "5E резолвится в Int_Hyperdrive_Size5_Class1 (%s)" % f5e["symbol"])
    r = jump_range_from_fsd(f5e, 250.0, 10.0)
    ok(abs(r - 22.98) < 0.05, "5E @250 т fuel>=3.3 -> ~22.98 ly (%.4f)" % r)
    # fuel ограничен maxfuel: fuel_available=100 -> тот же результат, что и 3.3
    r_cap = jump_range_from_fsd(f5e, 250.0, 100.0)
    ok(abs(r_cap - r) < 1e-9, "fuel cap maxfuel: 100 т == 3.3 т (%.4f)" % r_cap)
    # fuel < maxfuel уменьшает дальность
    r_low = jump_range_from_fsd(f5e, 250.0, 2.0)
    ok(r_low < r, "fuel 2.0 < maxfuel 3.3 -> дальность ниже (%.4f < %.4f)"
       % (r_low, r))
    f7e = resolve_fsd((7, "E"))
    r7 = jump_range_from_fsd(f7e, 900.0, 20.0)
    ok(abs(r7 - 17.96) < 0.05, "7E @900 т fuel>=8.5 -> ~17.96 ly (%.4f)" % r7)
    # бустер в чистой формуле: +4 ly ровно (масса не меняется)
    r_b = jump_range_from_fsd(f5e, 250.0, 10.0, booster_boost_ly=4.0)
    ok(abs((r_b - r) - 4.0) < 1e-9, "booster +4 ly -> ровно +4.0")
    # guard'ы формулы
    for bad_mass, bad_fuel in ((0.0, 10.0), (-5.0, 10.0), (250.0, 0.0)):
        try:
            jump_range_from_fsd(f5e, bad_mass, bad_fuel)
            ok(False, "mass=%s fuel=%s должен давать ошибку" % (bad_mass, bad_fuel))
        except JumpRangeError:
            ok(True, "mass=%s fuel=%s -> JumpRangeError" % (bad_mass, bad_fuel))

    # ================= резолв кораблей =================
    key_adder, data_adder, name_adder = resolve_ship("Adder")
    ok(key_adder == "adder" and name_adder == "Adder",
       "resolve_ship('Adder') -> ('adder', 'Adder')")
    ok(resolve_ship("Cobra Mk V")[0] == "cobramkv",
       "отображаемое имя 'Cobra Mk V' -> ключ 'cobramkv'")
    ok(resolve_ship("cobramkv")[0] == "cobramkv", "ключ coriolis принимается")
    ok(resolve_ship("Anaconda Mk II")[0] == "anaconda2",
       "'Anaconda Mk II' -> 'anaconda2' (id ed_commons == ключ coriolis)")
    try:
        resolve_ship("Not A Ship")
        ok(False, "неизвестный корабль должен давать ошибку")
    except JumpRangeError as e:
        ok("не найден" in str(e), "неизвестный корабль -> JumpRangeError с текстом")

    # ================= Adder: дефолтная конфигурация =================
    res = compute_jump_range("Adder")
    ok(res.fsd_symbol == "Int_Hyperdrive_Size3_Class1",
       "Adder FSD-дефолт '3E' -> Size3_Class1 (%s)" % res.fsd_symbol)
    ok(abs(res.mass_t - 58.8) < 0.01, "Adder масса defaults 58.8 (%.2f)" % res.mass_t)
    ok(abs(res.fuel_available_t - 8.36) < 1e-6,
       "Adder fuel = 0.36 + 8 (бак 3C) = 8.36 (%.2f)" % res.fuel_available_t)
    ok(abs(res.fuel_jump_t - 1.2) < 1e-6,
       "fuel на прыжок = min(8.36, maxfuel 1.2) = 1.2 (%.2f)" % res.fuel_jump_t)
    ok(11.5 < res.jump_range_ly < 12.6,
       "Adder ~12.06 ly в диапазоне (получено %.3f)" % res.jump_range_ly)
    ok(res.mass_is_estimate is True, "масса по defaults -> mass_is_estimate")
    ok(any("[ОЦЕНКА]" in w for w in res.warnings),
       "warnings содержат [ОЦЕНКА] про internal-модули")

    # override массы: 45 т -> (1.2/0.011)^(1/2.15) x 80/45 = 8.868 x 1.7778 = 15.77
    res45 = compute_jump_range("Adder", mass_override_t=45.0)
    ok(abs(res45.jump_range_ly - 15.77) < 0.05,
       "Adder @45 т -> ~15.77 ly (%.4f)" % res45.jump_range_ly)
    ok(res45.mass_is_estimate is False, "mass_override -> mass_is_estimate False")

    # ================= Cobra Mk V: SCO-дефолт через id-код 'FS' =================
    res_cv = compute_jump_range("Cobra Mk V")
    ok(res_cv.fsd_symbol == "Int_Hyperdrive_Overcharge_Size4_Class1",
       "Cobra Mk V дефолт 'FS' -> SCO Size4 Class1 (%s)" % res_cv.fsd_symbol)
    ok(abs(res_cv.mass_t - 200.0) < 0.01, "Cobra Mk V масса defaults 200 (%.1f)"
       % res_cv.mass_t)
    ok(abs(res_cv.fuel_jump_t - 2.0) < 1e-6,
       "Cobra Mk V fuel cap maxfuel=2 (%.2f)" % res_cv.fuel_jump_t)
    # явная спецификация symbol/id эквивалентна дефолту
    res_cv2 = compute_jump_range("cobramkv",
                                 fsd="Int_Hyperdrive_Overcharge_Size4_Class1")
    ok(abs(res_cv2.jump_range_ly - res_cv.jump_range_ly) < 1e-9,
       "symbol-спецификация == дефолт")
    res_cv3 = compute_jump_range("cobramkv", fsd="FS")
    ok(abs(res_cv3.jump_range_ly - res_cv.jump_range_ly) < 1e-9,
       "id-спецификация 'FS' == дефолт")
    # класс слота (4) — FSD другого класса отвергается
    try:
        compute_jump_range("Cobra Mk V", fsd=(5, "E"))
        ok(False, "FSD класса 5 в слот 4 должен давать ошибку")
    except JumpRangeError as e:
        ok("слот" in str(e), "FSD не по слоту -> JumpRangeError (%s)"
           % str(e)[:60])

    # ================= Anaconda Mk II: id-код '6P' (SCO Size8) =================
    res_a2 = compute_jump_range("Anaconda Mk II")
    ok(res_a2.fsd_symbol == "Int_Hyperdrive_Overcharge_Size8_Class1",
       "Anaconda Mk II дефолт '6P' -> SCO Size8 Class1 (%s)" % res_a2.fsd_symbol)
    ok(res_a2.fsd_class == 8, "6P -> класс 8")

    # ================= бустеры =================
    base = compute_jump_range("Adder")
    with_b1 = compute_jump_range("Adder", boosters=(1,))
    ok(abs(with_b1.mass_t - base.mass_t - 1.3) < 1e-6,
       "бустер Size1: масса +1.3 т (%.2f)" % with_b1.mass_t)
    ok(with_b1.jump_range_ly < base.jump_range_ly + 4.0,
       "бустер с массой: прирост < 4.0 (масса снижает базу)")
    # при override массы масса бустера НЕ добавляется -> прирост ровно +4.0
    b_no = compute_jump_range("Adder", mass_override_t=58.8)
    b_yes = compute_jump_range("Adder", mass_override_t=58.8, boosters=(1,))
    ok(abs((b_yes.jump_range_ly - b_no.jump_range_ly) - 4.0) < 1e-9,
       "override массы: бустер +4.0 ровно")
    ok(abs(b_yes.booster_boost_ly - 4.0) < 1e-9, "booster_boost_ly = 4.0")
    b5 = compute_jump_range("Adder", mass_override_t=58.8, boosters=(5,))
    ok(abs((b5.jump_range_ly - b_no.jump_range_ly) - 10.5) < 1e-9,
       "бустер Size5 -> +10.5 ly")
    try:
        compute_jump_range("Adder", boosters=(7,))
        ok(False, "бустер Size7 должен давать ошибку")
    except JumpRangeError:
        ok(True, "бустер Size7 -> JumpRangeError")
    try:
        compute_jump_range("Adder", boosters=("x",))
        ok(False, "бустер 'x' должен давать ошибку")
    except JumpRangeError:
        ok(True, "бустер 'x' -> JumpRangeError")

    # ================= ошибки входа =================
    try:
        compute_jump_range("Adder", mass_override_t=0)
        ok(False, "mass_override 0 -> ошибка")
    except JumpRangeError:
        ok(True, "mass_override 0 -> JumpRangeError")
    try:
        compute_jump_range("Adder", fuel_override_t=0)
        ok(False, "fuel_override 0 -> ошибка")
    except JumpRangeError:
        ok(True, "fuel_override 0 -> JumpRangeError")
    res_f = compute_jump_range("Adder", fuel_override_t=0.5)
    ok(abs(res_f.fuel_jump_t - 0.5) < 1e-9, "fuel_override 0.5 -> fuel_jump 0.5")
    ok(res_f.jump_range_ly < base.jump_range_ly, "меньше топлива -> меньше дальность")
    try:
        resolve_fsd((9, "Q"))
        ok(False, "FSD (9,'Q') -> ошибка")
    except JumpRangeError:
        ok(True, "FSD (9,'Q') -> JumpRangeError")
    try:
        resolve_fsd("NoSuchFSD")
        ok(False, "FSD 'NoSuchFSD' -> ошибка")
    except JumpRangeError:
        ok(True, "FSD 'NoSuchFSD' -> JumpRangeError")
    try:
        jump_range_from_fsd({"optmass": 100}, 250.0, 5.0)
        ok(False, "FSD без полей формулы -> ошибка")
    except JumpRangeError:
        ok(True, "FSD без полей формулы -> JumpRangeError")

    # ================= смоук: все 49 кораблей =================
    ec = json.loads((ROOT / "data" / "ed_commons" / "ships.json")
                    .read_text(encoding="utf-8"))
    fails = []
    for entry in ec:
        try:
            r = compute_jump_range(entry["name"])
            if not (r.jump_range_ly > 0 and r.mass_t > 0):
                fails.append(entry["name"])
        except Exception as e:  # noqa: BLE001
            fails.append("%s: %s" % (entry["name"], e))
    ok(not fails, "все %d кораблей считаются без ошибок; сбой: %s"
       % (len(ec), fails[:3]))

    print(f"OK test_jump_range: {checks} checks")
    return 0


if __name__ == "__main__":
    sys.exit(main())