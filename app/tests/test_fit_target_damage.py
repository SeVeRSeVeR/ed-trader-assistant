"""Тесты app/fit_target_damage.py — приведённый DPS по щитам/корпусу цели
(заказ W2-J5, instructions/2027-01-02-fit-tiers/WAVE-2.md §3.1).

Фикстуры: реальные модули Beam Laser 2D и Cannon 2D (Fixed) из knowledge/ed.db
(mode=ro, поиск по имени/классу, symbol не выдумывается) и корпус Vulture;
синтетические позиции — для A/X/шахтёр/falloff/боекомплекта. Ожидаемая
арифметика считается НЕЗАВИСИМОЙ формулой прямо в тесте из фактических
damage/fireint/clip/reload/piercing/res БД.

Изоляция: ED_TRADER_USER_DATA/ED_JOURNAL_DIR — tempfile до импортов app.*.
Запуск: python _scratch/night-fit-tools/run_target_tests.py
app/tests/test_fit_target_damage.py (или python app/tests/test_fit_target_damage.py).
"""
from __future__ import annotations

import json
import os
import socket
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
_TMP = tempfile.TemporaryDirectory(prefix="ed_fit_target_damage_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "ud")
os.environ["ED_JOURNAL_DIR"] = str(Path(_TMP.name) / "j_empty")
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

from app import fit_target_damage as ftd  # noqa: E402

FAILURES = []


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def _pos(name, damage, extra, cls=2, rating="E", kind="hardpoint", fitted=True,
         symbol=None, grp=None, falloff=None, rng=None, mount="F"):
    """Синтетическая позиция фита в формате fit_engine.build_fit."""
    module = {"name": name, "damage": damage, "extra": extra, "mount": mount}
    if falloff is not None:
        module["falloff"] = falloff
    if rng is not None:
        module["rng"] = rng
    return {"key": "w_%s" % name, "label": name, "kind": kind, "fitted": fitted,
            "cls": cls, "rating": rating, "grp": grp,
            "symbol": symbol or ("hpt_test_%s" % name), "module": module}


def _db():
    db = ROOT / "knowledge" / "ed.db"
    if not db.is_file():
        return None
    return sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)


def _weapon_row(con, name, cls, mount="F"):
    row = con.execute(
        "SELECT symbol, name, damage, rng, falloff, extra_json FROM modules "
        "WHERE lower(name) = lower(?) AND class = ? AND mount = ? LIMIT 1",
        (name, cls, mount)).fetchone()
    if row is None:
        return None
    return {"symbol": row[0], "name": row[1], "damage": row[2],
            "rng": row[3], "falloff": row[4], "extra": json.loads(row[5])}


def _pos_from_row(row):
    return _pos(row["name"], row["damage"], row["extra"], symbol=row["symbol"],
                falloff=row["falloff"], rng=row["rng"],
                grp={"Beam Laser": "bl", "Cannon": "c"}.get(row["name"], "w"))


def run():
    con = _db()
    if con is None:
        print("  SKIP: knowledge/ed.db отсутствует — все проверки пропущены")
        return
    try:
        # === Факты цели из БД (независимо от модуля) ===
        ship = con.execute("SELECT id, name, hardness FROM ships WHERE lower(id)='vulture'").fetchone()
        ok(ship is not None and abs(ship[2] - 55.0) < 1e-9,
           "ed.db: Vulture hardness=55 (получено %s)" % (ship[2] if ship else "?"))
        hardness = float(ship[2])
        bh = con.execute(
            "SELECT name, kinres, thermres, explres FROM ship_bulkheads "
            "WHERE ship_id='vulture' ORDER BY mass ASC, hullboost ASC LIMIT 1").fetchone()
        ok(bh is not None and bh[0] == "Lightweight Alloy",
           "ed.db: стоковая броня Vulture (мин. масса) = Lightweight Alloy (получено %s)"
           % (bh[0] if bh else "?"))
        sg_slot = con.execute(
            "SELECT slot_name, slot_class FROM ship_slots "
            "WHERE ship='vulture' AND slot_category='internal' AND slot_index=0").fetchone()
        ok(sg_slot is not None and int(sg_slot[1]) == 5,
           "ed.db ship_slots: внутренний слот 0 Vulture — %s класса %s (щит-генератор "
           "ставится в generic-внутренний слот, не угадан числом)"
           % (sg_slot[0] if sg_slot else "?", sg_slot[1] if sg_slot else "?"))
        sg = con.execute(
            "SELECT symbol, extra_json FROM modules WHERE grp='sg' AND class=5 "
            "AND rating='E' LIMIT 1").fetchone()
        ok(sg is not None and sg[0] == "Int_ShieldGenerator_Size5_Class1",
           "ed.db: стоковый щит-генератор 5E = %s" % (sg[0] if sg else "?"))
        sgx = json.loads(sg[1])
        # Независимые множители стоковой цели (без бустеров, без HRP; pips=0):
        sh_mult = {"T": 1.0 - sgx["thermres"], "K": 1.0 - sgx["kinres"],
                   "E": 1.0 - sgx["explres"], "A": 1.0}
        hu_mult = {"T": 1.0 - bh[2], "K": 1.0 - bh[1], "E": 1.0 - bh[3], "A": 1.0}

        # === 1. Реальная пара Beam Laser 2D / Cannon 2D (Fixed) + Vulture ===
        beam_row = _weapon_row(con, "Beam Laser", 2)
        cannon_row = _weapon_row(con, "Cannon", 2)
        ok(beam_row is not None and cannon_row is not None,
           "ed.db: найдены реальные Beam Laser 2 (%s) и Cannon 2 (%s)"
           % (beam_row["symbol"] if beam_row else "?",
              cannon_row["symbol"] if cannon_row else "?"))
        bx, cx = beam_row["extra"], cannon_row["extra"]
        ok(bx.get("piercing") == 35 and cx.get("piercing") == 50,
           "ed.db: Beam 2D piercing=35, Cannon 2D piercing=50 (получено %s/%s)"
           % (bx.get("piercing"), cx.get("piercing")))
        # Независимая арифметика прямо в тесте:
        b_sdps = float(beam_row["damage"])  # без fireint — damage уже DPS (ловушка D7)
        c_clip, c_fi, c_rl = cx["clip"], cx["fireint"], cx["reload"]
        c_sdps = float(cannon_row["damage"]) * c_clip / (c_clip * c_fi + c_rl)
        b_am = 35.0 / hardness          # 35 < 55 -> piercing/hardness (Calculations.js:981)
        c_am = 50.0 / hardness
        exp_b_shield = b_sdps * 1.0 * sh_mult["T"]
        exp_b_hull = b_sdps * b_am * hu_mult["T"]
        exp_c_shield = c_sdps * 1.0 * sh_mult["K"]
        exp_c_hull = c_sdps * c_am * hu_mult["K"]

        pos = [_pos_from_row(beam_row), _pos_from_row(cannon_row)]
        r = ftd.compute_target_damage(pos, target_ship_id="vulture")
        ok(abs(r["effective_dps_vs_shields"] - round(exp_b_shield + exp_c_shield, 2)) < 0.011,
           "Beam+Cannon: DPS по щитам = %.2f (независимо %.2f)"
           % (r["effective_dps_vs_shields"], exp_b_shield + exp_c_shield))
        ok(abs(r["effective_dps_vs_hull"] - round(exp_b_hull + exp_c_hull, 2)) < 0.011,
           "Beam+Cannon: DPS по корпусу = %.2f (независимо %.2f)"
           % (r["effective_dps_hull"] if "effective_dps_hull" in r else r["effective_dps_vs_hull"],
              exp_b_hull + exp_c_hull))
        pw = {w["name"]: w for w in r["per_weapon"]}
        ok(len(pw) == 2 and abs(pw["Beam Laser"]["sDps"] - round(b_sdps, 2)) < 0.011
           and abs(pw["Cannon"]["sDps"] - round(c_sdps, 2)) < 0.011,
           "per_weapon: sDps луча=%.2f пушки=%.2f (независимо %.2f/%.2f)"
           % (pw.get("Beam Laser", {}).get("sDps", -1), pw.get("Cannon", {}).get("sDps", -1),
              b_sdps, c_sdps))
        ok(abs(pw["Beam Laser"]["armourMultiple"] - b_am) < 1e-3
           and abs(pw["Cannon"]["armourMultiple"] - c_am) < 1e-3,
           "armourMultiple: луч 35/55=%.4f, пушка 50/55=%.4f (Calculations.js:981)"
           % (b_am, c_am))
        # Физический инвариант: луч относительно сильнее по щиту, чем по корпусу.
        sh_ratio = exp_b_shield / exp_c_shield
        hu_ratio = exp_b_hull / exp_c_hull
        paper_ratio = b_sdps / c_sdps
        ok(sh_ratio > paper_ratio and hu_ratio < sh_ratio,
           "инвариант:отношение луч/пушка по щиту %.3f > бумажное sDps %.3f; "
           "по корпусу %.3f < по щиту" % (sh_ratio, paper_ratio, hu_ratio))
        t = r["target"]
        ok(t["id"] == "vulture" and t["name"] == "Vulture" and abs(t["hardness"] - 55.0) < 1e-9
           and t["bulkhead_name"] == "Lightweight Alloy"
           and "Int_ShieldGenerator_Size5_Class1" in str(t["shield_module_label"])
           and t["sys_pips"] == 0,
           "target: id/name/hardness/bulkhead/щит-модуль/sys_pips из БД (получено %s)" % t)
        ok(r["total_ammo_units"] == int(cx.get("ammo") or 0),
           "total_ammo_units: Cannon ammo=%s учтён (получено %s)"
           % (cx.get("ammo"), r["total_ammo_units"]))
        ok(any("конденсатор" in s for s in r["assumptions"]),
           "ассемпшены: у луча ammo=None — пометка про конденсатор WEP и нагрев")

        # === 2. Формула бронебойности: piercing>=hardness -> 1.0; 35 vs 55 -> 35/55 ===
        big = _pos("PierceBig", 10.0, {"damagedist": {"K": 1}, "piercing": 100}, grp="c")
        r2 = ftd.compute_target_damage([big], target_ship_id="vulture")
        ok(abs(r2["per_weapon"][0]["armourMultiple"] - 1.0) < 1e-9,
           "piercing=100 >= hardness=55 -> armourMultiple=1.0 (получено %s)"
           % r2["per_weapon"][0]["armourMultiple"])
        ok(abs(pw["Beam Laser"]["armourMultiple"] - 35.0 / 55.0) < 1e-3,
           "piercing=35 против hardness=55 -> 35/55 (получено %.4f)"
           % pw["Beam Laser"]["armourMultiple"])

        # === 3. Нет piercing -> 1.0 + предупреждение (НЕ 0!) ===
        nop = _pos("NoPierce", 10.0, {"damagedist": {"K": 1}}, grp="c")
        r3 = ftd.compute_target_damage([nop], target_ship_id="vulture")
        ok(abs(r3["per_weapon"][0]["armourMultiple"] - 1.0) < 1e-9
           and any("бронебойности" in w and "[не подтверждено]" in w for w in r3["warnings"])
           and r3["effective_dps_vs_hull"] > 0,
           "без piercing: armourMultiple=1.0 + warning «...бронебойности...[не подтверждено]», "
           "урон по корпусу > 0 (получено hull=%.2f)" % r3["effective_dps_vs_hull"])

        # === 4. Тип A: не режется % резистами брони; щит — только пипсы SYS ===
        aw = _pos("PureA", 10.0, {"damagedist": {"A": 1}, "piercing": 60}, grp="pa")
        r0 = ftd.compute_target_damage([aw], target_ship_id="vulture", target_sys_pips=0)
        r4 = ftd.compute_target_damage([aw], target_ship_id="vulture", target_sys_pips=4)
        sys_res4 = (4 ** 0.85) * 0.6 / (4 ** 0.85)  # Calculations.js:792, независимо
        ok(abs(r0["effective_dps_vs_shields"] - 10.0) < 0.011
           and abs(r0["effective_dps_vs_hull"] - 10.0) < 0.011,
           "A при pips=0: щит=10.0 (множитель 1.0), корпус=10.0 (процентные резисты брони не действуют; "
           "получено %.2f/%.2f)" % (r0["effective_dps_vs_shields"], r0["effective_dps_vs_hull"]))
        ok(abs(r4["effective_dps_vs_shields"] - 10.0 * (1.0 - sys_res4)) < 0.011
           and abs(r4["effective_dps_vs_hull"] - 10.0) < 0.011,
           "A при pips=4: щит=10*(1-sysResistance(4))=%.2f, корпус без изменений=10.0 "
           "(получено %.2f/%.2f)" % (10.0 * (1.0 - sys_res4),
                                     r4["effective_dps_vs_shields"], r4["effective_dps_vs_hull"]))

        # === 5. Ключ X не удваивает урон по обычной цели ===
        xw = _pos("AXlike", 10.0, {"damagedist": {"K": 1, "X": 1}, "piercing": 60}, grp="ax")
        rx = ftd.compute_target_damage([xw], target_ship_id="vulture")
        exp_x_shield = 10.0 * 1.0 * sh_mult["K"]  # только вклад K
        ok(abs(rx["effective_dps_vs_shields"] - exp_x_shield) < 0.011
           and rx["x_info"] and "X" in rx["x_info"],
           "X-ключ: щит=%.2f ровно вклад K (без добавки X), x_info выдана (получено %.2f)"
           % (exp_x_shield, rx["effective_dps_vs_shields"]))

        # === 6. Шахтёрский лазер исключён ===
        ml = _pos("Mining Laser", 20.0, {"damagedist": {"T": 1}}, grp="ml")
        rm = ftd.compute_target_damage([ml], target_ship_id="vulture")
        ok(not rm["per_weapon"] and rm["effective_dps_vs_shields"] == 0.0
           and rm["effective_dps_vs_hull"] == 0.0
           and any("шахтёр" in w for w in rm["warnings"]),
           "шахтёрский лазер (grp 'ml') исключён, попадает в warnings (получено %s)"
           % [w[:60] for w in rm["warnings"]])

        # === 7. Снижение piercing 100->25: hull падает, sDps тот же ===
        p100 = _pos("CannonX", 10.0, {"damagedist": {"K": 1}, "piercing": 100}, grp="c")
        p25 = _pos("CannonX", 10.0, {"damagedist": {"K": 1}, "piercing": 25}, grp="c")
        r100 = ftd.compute_target_damage([p100], target_ship_id="vulture")
        r25 = ftd.compute_target_damage([p25], target_ship_id="vulture")
        ok(r100["per_weapon"][0]["sDps"] == r25["per_weapon"][0]["sDps"] == 10.0
           and r25["effective_dps_vs_hull"] < r100["effective_dps_vs_hull"],
           "piercing 100->25 при неизменном damage: sDps=10.0 у обоих, hull %.2f -> %.2f упал"
           % (r100["effective_dps_vs_hull"], r25["effective_dps_vs_hull"]))

        # === 8. Боекомплект: full_ammo_fire_seconds = 12*1.0 + 1*3 = 15.0 ===
        ammo_pos = _pos("AmmoTest", 2.0,
                        {"damagedist": {"K": 1}, "ammo": 12, "clip": 6,
                         "fireint": 1.0, "reload": 3, "piercing": 60}, grp="c")
        ra = ftd.compute_target_damage([ammo_pos], target_ship_id="vulture")
        ok(ra["per_weapon"][0]["full_ammo_fire_seconds"] == 15.0
           and ra["total_ammo_units"] == 12,
           "full_ammo_fire_seconds(ammo=12, clip=6, fireint=1.0, reload=3)=15.0 "
           "(получено %s), total_ammo_units=12" % ra["per_weapon"][0]["full_ammo_fire_seconds"])
        ok(pw["Cannon"]["ammo"] == 120,
           "реальный Cannon 2D: ammo=120 в per_weapon (получено %s)" % pw["Cannon"]["ammo"])
    finally:
        con.close()

    # === 9. Falloff: engagement_m=1500, falloff=1000, rng=2000 -> dropoff=0.5 ===
    fall_pos = _pos("FalloffGun", 10.0, {"damagedist": {"K": 1}, "piercing": 60},
                    grp="c", falloff=1000.0, rng=2000.0)
    r_none = ftd.compute_target_damage([fall_pos], target_ship_id="vulture")
    r_far = ftd.compute_target_damage([fall_pos], target_ship_id="vulture", engagement_m=1500.0)
    exp_drop_hull = r_none["effective_dps_vs_hull"] * 0.5
    ok(abs(r_far["per_weapon"][0]["dropoff"] - 0.5) < 1e-9
       and abs(r_far["effective_dps_vs_hull"] - exp_drop_hull) < 0.011
       and abs(r_far["effective_dps_vs_shields"] - r_none["effective_dps_vs_shields"] * 0.5) < 0.011,
       "falloff: engagement_m=1500 -> dropoff=0.5, DPS ровно вдвое (%.2f -> %.2f); "
       "engagement_m=None — без спада (%.2f)"
       % (r_none["effective_dps_vs_hull"], r_far["effective_dps_vs_hull"],
          r_none["effective_dps_vs_hull"]))

    # === 10. assumptions: [МОДЕЛЬ], бустеры, промахи ===
    con2 = _db()
    if con2 is not None:
        try:
            rp = _pos_from_row(_weapon_row(con2, "Beam Laser", 2))
            r_as = ftd.compute_target_damage([rp], target_ship_id="vulture")
        finally:
            con2.close()
        a = " | ".join(r_as["assumptions"])
        ok("[МОДЕЛЬ]" in a and "бустер" in a and "промахо" in a,
           "assumptions: есть [МОДЕЛЬ], про бустеры/пипсы цели и промахи")

    # === 11. Невозможность сетевых вызовов в расчёте ===
    class _NoNet(Exception):
        pass

    orig_socket, orig_create = socket.socket, socket.create_connection

    def _blocked(*a, **k):
        raise _NoNet("сетевой вызов в расчёте target damage!")

    socket.socket = _blocked
    socket.create_connection = _blocked
    try:
        con3 = _db()
        if con3 is not None:
            try:
                rn = _pos_from_row(_weapon_row(con3, "Cannon", 2))
                ftd.compute_target_damage([rn], target_ship_id="vulture")
            finally:
                con3.close()
        net_ok = True
    except _NoNet:
        net_ok = False
    finally:
        socket.socket, socket.create_connection = orig_socket, orig_create
    ok(net_ok, "0 сетевых вызовов: compute_target_damage не трогает socket")

    # === 12. compare_target_damage: строки сравнения ===
    con4 = _db()
    if con4 is not None:
        try:
            b_row = _weapon_row(con4, "Beam Laser", 2)
            c_row = _weapon_row(con4, "Cannon", 2)
        finally:
            con4.close()
        ra1 = ftd.compute_target_damage([_pos_from_row(b_row)], target_ship_id="vulture")
        rb1 = ftd.compute_target_damage([_pos_from_row(b_row), _pos_from_row(c_row)],
                                        target_ship_id="vulture")
        rows = ftd.compare_target_damage(ra1, rb1, "Только луч", "Луч+пушка")
        rus = [row[0] for row in rows]
        ok(all(len(row) == 6 for row in rows)
           and any("DPS по щитам цели" in x for x in rus)
           and any("DPS по корпусу цели" in x for x in rus)
           and any("МОДЕЛЬ" in str(row[5]) for row in rows),
           "compare: 6-колоночные строки, «DPS по щитам цели»/«DPS по корпусу цели», "
           "пометка [МОДЕЛЬ] (строки: %s)" % rus)


if __name__ == "__main__":
    try:
        run()
    finally:
        try:
            _TMP.cleanup()
        except OSError:
            pass
    print("RESULT: %s (%d провалов)" % ("OK — все тесты зелёные" if not FAILURES else "FAIL",
                                         len(FAILURES)))
    sys.exit(1 if FAILURES else 0)
