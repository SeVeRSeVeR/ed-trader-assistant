"""Тест влияния массы bulkhead на массу фита и дальность прыжка — волна 1
EXEC-02-CORE (вердикт этапа 01 §7.1/§10.2 файл 2; H4 r2 OI-7 — прямая
верификация красной линии r1 §5 п.1 «двойной счёт массы брони»).

Проверяется:
(а) масса НЕ удваивается: итоговая масса фита с bulkhead =
    mass_total(baseline) + mass_bulkhead РОВНО один раз (Python + Lightweight
    Alloy — дельта 0.0; Python + Military Grade — +53 т; сравнение
    power_stats["mass_total_t"]);
(б) дальность: compute_jump_range(ship, mass_override_t=масса_с_bulkhead) > 0
    и МЕНЬШЕ базовой при более тяжёлой броне (монотонность «тяжелее ->
    дальность не растёт»); Lightweight (масса 0) — дальность НЕ хуже базовой
    (дельта == 0 в пределах 1e-9);
(в) регресс контракта mass_override_t: None по-прежнему даёт [оценка]-
    поведение (mass_is_estimate=True, пометка в warnings), override — снимает
    [оценка]. Существующий test_jump_range.py НЕ трогается.

Данные: РЕАЛЬНЫЕ data/coriolis/ships/python.json (hullMass=350, bulkheads
bO/bP/bQ — сырые значения вердикта §5.4). Реальная ed.db НЕ читается:
compute_power_stats вызывается с минимальными входными списками (core_modules/
positions пустые —mass_core/mass_fit=0; инвариант теста — ДЕЛЬТА массы при
вводе bulkhead, от абсолютных масс core-модулей не зависит), compute_jump_range
читает только локальные data/coriolis. Поэтому минимальная temp-схема ed.db
(образец test_jump_range_laden.py:31-43) здесь не нужна — в БД не ходим вовсе.
Эталонные числа (468/655.2/910 и массы) — расчёт по формуле источника
(Calculations.js:616 / Ship.js:1551-1557), игровая сверка не выполнена.

Изоляция: ED_TRADER_USER_DATA/ED_JOURNAL_DIR во временную папку ДО импортов
app. Запуск: `python app/tests/test_bulkhead_mass_jump.py` (или run_all.py).
БЕЗ pytest.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
_TMP = tempfile.TemporaryDirectory(prefix="ed_bulkhead_jump_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "ud")
os.environ["ED_JOURNAL_DIR"] = str(Path(_TMP.name) / "j_empty")
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

from app import fit_engine as fe          # noqa: E402
from app import hull_armor as ha          # noqa: E402
from app.jump_range import compute_jump_range  # noqa: E402

FAILURES: list[str] = []


def ok(cond: bool, msg: str) -> None:
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def close(a: float, b: float, tol: float = 1e-9) -> bool:
    return abs(a - b) <= tol


def run() -> int:
    # --- реальные данные Python (только чтение data/coriolis) ----------------
    pj = json.loads((ROOT / "data" / "coriolis" / "ships" / "python.json")
                    .read_text(encoding="utf-8"))["python"]
    props = pj["properties"]
    hull_mass = float(props["hullMass"])          # 350 (вердикт §5.3/§5.4)
    bh = {b["id"]: b for b in pj["bulkheads"]}
    # (id, имя, сырая масса т) — вердикт §5.4: bO 0, bP 26, bQ 53
    light = bh["bO"]   # Lightweight Alloy
    mil = bh["bQ"]     # Military Grade Composite
    ok(hull_mass == 350.0, "python.json hullMass = 350.0")
    ok(float(light["mass"]) == 0.0 and float(mil["mass"]) == 53.0,
       "python.json: bO mass=0.0, bQ mass=53.0 (сырые значения)")

    ship = {"id": "python", "name": "Python", "hull_mass_t": hull_mass,
            "core_slots": []}

    # === (а) масса не удваивается: дельта == масса брони РОВНО один раз =====
    base = fe.compute_power_stats(ship, [], [], {})
    lig_ps = fe.compute_power_stats(ship, [], [], {},
                                    bulkhead_mass_t=float(light["mass"]))
    mil_ps = fe.compute_power_stats(ship, [], [], {},
                                    bulkhead_mass_t=float(mil["mass"]))
    m0 = base["mass_total_t"]
    ok(close(m0, hull_mass),
       "baseline mass_total_t = 350.0 (голый корпус)")
    d_light = lig_ps["mass_total_t"] - m0
    ok(close(d_light, 0.0),
       "Python+Lightweight: дельта массы 0.0 (масса bulkhead=0 -> та же масса, "
       "что у голого корпуса)")
    d_mil = mil_ps["mass_total_t"] - m0
    ok(close(d_mil, 53.0),
       "Python+Military: дельта массы == 53.0 РОВНО один раз (не 106, не "
       "«база+полная масса»: получено %.4f)" % d_mil)
    ok(close(mil_ps["mass_total_t"], ha.hull_mass_with_bulkhead(hull_mass, 53.0)),
       "mass_total с Military == hull_mass_with_bulkhead(350, 53) = 403.0")
    # масса брони НЕ проникает в mass_hull_t (семантика hull_mass_t не меняется)
    ok(close(mil_ps["mass_hull_t"], hull_mass),
       "mass_hull_t при Military остаётся 350.0 (семантика ships.hull_mass_t "
       "не изменилась)")

    # === (б) дальность: монотонность «тяжелее -> не дальше» и Lightweight == 0
    # Базовая масса — из (а): 350.0 т (override замещает внутреннюю массу
    # jump_range.py:391-398 полностью — двойного счёта с fit-массой нет).
    m_light = m0 + float(light["mass"])    # 350.0
    m_mil = m0 + float(mil["mass"])        # 403.0
    r_base = compute_jump_range("python", mass_override_t=m0)
    r_light = compute_jump_range("python", mass_override_t=m_light)
    r_mil = compute_jump_range("python", mass_override_t=m_mil)
    ok(r_base.jump_range_ly > 0,
       "дальность @350 т > 0 (%.4f ly)" % r_base.jump_range_ly)
    ok(close(r_light.jump_range_ly, r_base.jump_range_ly, 1e-9),
       "Lightweight (масса 0): дальность НЕ хуже базовой — дельта == 0 в "
       "пределах 1e-9 (%.9f)" % (r_light.jump_range_ly - r_base.jump_range_ly))
    ok(r_mil.jump_range_ly > 0,
       "дальность @403 т > 0 (%.4f ly)" % r_mil.jump_range_ly)
    ok(r_mil.jump_range_ly < r_base.jump_range_ly,
       "более тяжёлая броня -> дальность МЕНЬШЕ базовой "
       "(%.4f < %.4f)" % (r_mil.jump_range_ly, r_base.jump_range_ly))
    # монотонность на всей цепочке эталона §5.4 (350 -> 376 -> 403)
    m_reinf = m0 + float(bh["bP"]["mass"])   # 376.0
    r_reinf = compute_jump_range("python", mass_override_t=m_reinf)
    ok(r_base.jump_range_ly > r_reinf.jump_range_ly > r_mil.jump_range_ly > 0,
       "монотонность 350 т > 376 т > 403 т: %.4f > %.4f > %.4f"
       % (r_base.jump_range_ly, r_reinf.jump_range_ly, r_mil.jump_range_ly))

    # === (в) регресс контракта mass_override_t ==============================
    r_none = compute_jump_range("python")   # без override — [оценка]-поведение
    ok(r_none.mass_is_estimate is True,
       "mass_override_t=None -> mass_is_estimate=True ([оценка]-поведение "
       "сохранено)")
    ok(any("[ОЦЕНКА]" in w for w in r_none.warnings),
       "mass_override_t=None -> пометка [ОЦЕНКА] в warnings")
    ok(r_none.jump_range_ly > 0,
       "оценка без override > 0 (%.4f ly)" % r_none.jump_range_ly)
    ok(r_base.mass_is_estimate is False,
       "mass_override_t=350 -> [оценка] снята (mass_is_estimate=False)")
    ok(any("масса задана пользователем" in w for w in r_base.warnings),
       "mass_override_t=350 -> warning «масса задана пользователем»")
    # override из массы фита с бронёй — та же схема вызова, что у окна
    # (mass_total_t -> mass_override_t, вердикт §7.1; правок jump_range.py нет)
    r_from_fit = compute_jump_range("python", mass_override_t=mil_ps["mass_total_t"])
    ok(close(r_from_fit.jump_range_ly, r_mil.jump_range_ly, 1e-9),
       "compute_jump_range(mass_override_t=mass_total_t с Military) совпадает "
       "с прямым вызовом @403 т")

    print()
    if FAILURES:
        print("ПРОВАЛЕНО: %d" % len(FAILURES))
        for m in FAILURES:
            print("  -", m)
        return 1
    print("ВСЕ ПРОВЕРКИ ПРОЙДЕНЫ")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(run())
