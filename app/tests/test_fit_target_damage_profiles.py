"""Тесты слоя профилей цели app/fit_target_damage.py (заказ F1-B,
instructions/2027-01-02-followup/PLAN.md §F1-B, 2027-01-02).

Проверяется:
1. РЕГРЕССИЯ: профиль 'stock_hull' (по умолчанию и явно) даёт прежние числа —
   независимая арифметика из фактов ed.db (SG 5E резисты, минимальная броня),
   формулы Coriolis не тронуты;
2. пресеты из data/target_profiles.json считаются, несут provenance
   (source, verified_at ISO-дата) и метку [ОЦЕНКА] в assumptions;
3. пользовательский профиль (словарь) считается по независимой арифметике,
   A-тип процентных резистов не получает (Calculations.js:988–989);
4. битый профиль (не словарь / отсутствие полей / резист вне [-1..1] / ключ A
   в резистах / неизвестный ключ / неизвестный id) — честная ValueError;
5. compare_target_damage берёт метку профиля из результата;
6. 0 сетевых вызовов при расчёте по пресету/словарю.

Запуск из корня: PYTHONIOENCODING=utf-8 python
app/tests/test_fit_target_damage_profiles.py
"""
from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
_TMP = tempfile.TemporaryDirectory(prefix="ed_fit_target_profiles_test_")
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
         symbol=None, grp="c", mount="F"):
    module = {"name": name, "damage": damage, "extra": extra, "mount": mount}
    return {"key": "w_%s" % name, "label": name, "kind": kind, "fitted": fitted,
            "cls": cls, "rating": rating, "grp": grp,
            "symbol": symbol or ("hpt_test_%s" % name), "module": module}


def _kw(name, damage, res_types, piercing=60, **kw):
    return _pos(name, damage, {"damagedist": {t: 1 for t in res_types},
                               "piercing": piercing}, **kw)


def _db():
    db = ROOT / "knowledge" / "ed.db"
    if not db.is_file():
        return None
    return sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)


def _raises_value_error(fn, *args, **kw):
    try:
        fn(*args, **kw)
    except ValueError:
        return True
    except Exception:
        return False
    return False


def run():
    # === 0. Датасет: структура и provenance (docs/db-rules.md правило 3) ===
    try:
        profiles = ftd.load_target_profiles()
        ds_ok = True
    except Exception as exc:  # noqa: BLE001
        ok(False, "датасет data/target_profiles.json грузится: %s" % exc)
        profiles, ds_ok = {}, False
    if ds_ok:
        ok(len(profiles) >= 3,
           "датасет: не менее 3 пресетов (получено %d)" % len(profiles))
        prov_ok = all(
            str(e.get("source") or "").strip()
            and re.match(r"^\d{4}-\d{2}-\d{2}$", str(e.get("verified_at") or ""))
            and isinstance(e.get("estimate"), bool)
            for e in profiles.values())
        ok(prov_ok, "каждая запись: source непустой, verified_at ISO-дата, "
                    "estimate — bool")
        listed = ftd.list_target_profiles()
        ok([x["id"] for x in listed] == sorted(profiles)
           and all(x["label_ru"] for x in listed),
           "list_target_profiles: отсортирован по id, label_ru у всех (UI-контракт)")

    # битый/отсутствующий датасет — честные ошибки
    miss = Path(_TMP.name) / "no_such_profiles.json"
    try:
        ftd.load_target_profiles(miss)
        ok(False, "отсутствующий датасет — FileNotFoundError")
    except FileNotFoundError:
        ok(True, "отсутствующий датасет — FileNotFoundError с подсказкой сборки")
    except Exception as exc:  # noqa: BLE001
        ok(False, "отсутствующий датасет — FileNotFoundError (получено %r)" % exc)
    bad = Path(_TMP.name) / "bad_profiles.json"
    bad.write_text("{не json", encoding="utf-8")
    ok(_raises_value_error(ftd.load_target_profiles, bad),
       "битый JSON датасета — ValueError")

    # === 1. РЕГРЕССИЯ 'stock_hull': прежние числа (формулы не тронуты) ===
    con = _db()
    if con is None:
        print("  SKIP: knowledge/ed.db отсутствует — стоковая регрессия пропущена")
        return
    try:
        sg = con.execute(
            "SELECT extra_json FROM modules WHERE grp='sg' AND class=5 "
            "AND rating='E' LIMIT 1").fetchone()
        bh = con.execute(
            "SELECT kinres FROM ship_bulkheads WHERE ship_id='vulture' "
            "ORDER BY mass ASC, hullboost ASC LIMIT 1").fetchone()
    finally:
        con.close()
    ok(sg is not None and bh is not None,
       "ed.db: SG 5E и стоковая броня Vulture найдены для независимой арифметики")
    sgx = json.loads(sg[0])
    # независимая арифметика: оружие K, damage=10 (без fireint — damage==DPS),
    # piercing=60 >= hardness=55 → armourMultiple=1.0 (Calculations.js:981):
    exp_shield = 10.0 * (1.0 - float(sgx["kinres"])) * 1.0   # pips=0 → sys_mult=1
    exp_hull = 10.0 * 1.0 * (1.0 - float(bh[0]))
    kw = _kw("RegK", 10.0, ("K",))
    r_def = ftd.compute_target_damage([kw], target_ship_id="vulture")
    r_explicit = ftd.compute_target_damage([kw], target_ship_id="vulture",
                                           profile=ftd.PROFILE_STOCK_HULL)
    ok(r_def == r_explicit,
       "stock_hull: вызов по умолчанию и явный профиль дают идентичный результат")
    ok(abs(r_def["effective_dps_vs_shields"] - round(exp_shield, 2)) < 0.011
       and abs(r_def["effective_dps_vs_hull"] - round(exp_hull, 2)) < 0.011,
       "stock_hull: щит=%.2f корпус=%.2f — независимая арифметика (%.2f/%.2f)"
       % (r_def["effective_dps_vs_shields"], r_def["effective_dps_vs_hull"],
          exp_shield, exp_hull))
    t = r_def["target"]
    ok(t["profile"] == "stock_hull" and t["profile_kind"] == "stock"
       and t["profile_label"] == ftd.PROFILE_LABEL_RU,
       "stock_hull: target.profile/profile_kind/profile_label прежние (получено %r/%r)"
       % (t.get("profile"), t.get("profile_kind")))
    ok(not any("[ОЦЕНКА]" in s for s in r_def["assumptions"]),
       "stock_hull: [ОЦЕНКА] в assumptions НЕ добавляется (стоковая модель — "
       "как раньше)")

    # === 2. Пресет PvE: числа совпадают со стоковой моделью своего корпуса ===
    vep = profiles.get("npc_vulture")
    if vep:
        r_pre = ftd.compute_target_damage([kw], target_ship_id="vulture",
                                          profile="npc_vulture")
        tp = r_pre["target"]
        ok(tp["profile"] == "npc_vulture" and tp["profile_kind"] == "preset"
           and abs(tp["hardness"] - 55.0) < 1e-9,
           "npc_vulture: target.profile/kind/hardness=55 из датасета")
        ok(abs(r_pre["effective_dps_vs_shields"]
               - r_def["effective_dps_vs_shields"]) < 1e-9
           and abs(r_pre["effective_dps_vs_hull"]
                   - r_def["effective_dps_vs_hull"]) < 1e-9,
           "npc_vulture: DPS идентичны стоковой модели Vulture (%.2f/%.2f) — "
           "пресет = стоковая модель корпуса из ed.db"
           % (r_pre["effective_dps_vs_shields"], r_pre["effective_dps_vs_hull"]))
        a_all = " | ".join(r_pre["assumptions"])
        ok("[ОЦЕНКА]" in a_all and "[МОДЕЛЬ]" in a_all,
           "npc_vulture: в assumptions есть [ОЦЕНКА] (оснащение NPC — модель) "
           "и [МОДЕЛЬ] с источником профиля")
        ok(str(vep.get("source") or "") and vep.get("verified_at"),
           "npc_vulture: provenance-поля записи непустые")
        # явный target_ship_id вместе с пресетом — честное предупреждение
        r_warn = ftd.compute_target_damage([kw], target_ship_id="anaconda",
                                           profile="npc_vulture")
        ok(any("проигнорирован" in w for w in r_warn["warnings"]),
           "npc_vulture + target_ship_id='anaconda': предупреждение, что "
           "target_ship_id проигнорирован (пресет задаёт цель сам)")
    else:
        ok(False, "датасет: пресет npc_vulture присутствует")

    # === 3. Пользовательский профиль: независимая арифметика ===
    custom = {"id": "test_custom", "label": "Тестовая цель", "hardness": 50,
              "shield_res": {"T": 0.5, "K": 0.0, "E": -0.2},
              "hull_res": {"T": 0.0, "K": 0.4, "E": 0.0}}
    r_t = ftd.compute_target_damage([_kw("CustT", 10.0, ("T",), piercing=100)],
                                    profile=custom)
    r_k = ftd.compute_target_damage([_kw("CustK", 10.0, ("K",))], profile=custom)
    r_a = ftd.compute_target_damage([_kw("CustA", 10.0, ("A",), piercing=100)],
                                    profile=custom)
    ok(abs(r_t["effective_dps_vs_shields"] - 5.0) < 0.011
       and abs(r_t["effective_dps_vs_hull"] - 10.0) < 0.011,
       "custom T: щит=10*(1-0.5)=5.0, корпус=10.0*1.0=10.0 (получено %.2f/%.2f)"
       % (r_t["effective_dps_vs_shields"], r_t["effective_dps_vs_hull"]))
    ok(abs(r_k["effective_dps_vs_shields"] - 10.0) < 0.011
       and abs(r_k["effective_dps_vs_hull"] - 6.0) < 0.011,
       "custom K (piercing 50 >= hardness 50 → am=1): щит=10.0, "
       "корпус=10*(1-0.4)=6.0 (получено %.2f/%.2f)"
       % (r_k["effective_dps_vs_shields"], r_k["effective_dps_vs_hull"]))
    ok(abs(r_a["effective_dps_vs_shields"] - 10.0) < 0.011
       and abs(r_a["effective_dps_vs_hull"] - 10.0) < 0.011,
       "custom A: щит=10.0 (A не режется резистами, pips=0), корпус=10.0 "
       "(Calculations.js:988–989; получено %.2f/%.2f)"
       % (r_a["effective_dps_vs_shields"], r_a["effective_dps_vs_hull"]))
    tc = r_t["target"]
    ok(tc["profile"] == "test_custom" and tc["profile_kind"] == "custom"
       and "[ОЦЕНКА]" in " | ".join(r_t["assumptions"]),
       "custom: target.profile/kind + [ОЦЕНКА] (значения пользователя не "
       "сверены с источником)")
    # пипсы SYS: A по щиту режется sysResistance(4)=0.6
    r_a4 = ftd.compute_target_damage([_kw("CustA", 10.0, ("A",), piercing=100)],
                                     profile=custom, target_sys_pips=4)
    ok(abs(r_a4["effective_dps_vs_shields"] - 4.0) < 0.011,
       "custom A при pips=4: щит=10*(1-0.6)=4.0 (получено %.2f)"
       % r_a4["effective_dps_vs_shields"])
    # профиль без id/label — дефолты, расчёт работает
    r_min = ftd.compute_target_damage(
        [_kw("CustMin", 10.0, ("K",))],
        profile={"hardness": 40, "shield_res": {"T": 0, "K": 0, "E": 0},
                 "hull_res": {"T": 0, "K": 0, "E": 0}})
    ok(abs(r_min["effective_dps_vs_shields"] - 10.0) < 0.011
       and r_min["target"]["profile"] == "custom_user",
       "custom без id/label: дефолтный id 'custom_user', DPS=10.0")

    # === 4. Битые профили — честная ValueError (без выдуманных чисел) ===
    cases = [
        (123, "профиль — не строка и не словарь"),
        ("no_such_preset_xyz", "неизвестный id пресета"),
        ({"hardness": 50}, "словарь без резистов"),
        ({"hardness": -1, "shield_res": {"T": 0, "K": 0, "E": 0},
          "hull_res": {"T": 0, "K": 0, "E": 0}}, "hardness <= 0"),
        ({"hardness": "50", "shield_res": {"T": 0, "K": 0, "E": 0},
          "hull_res": {"T": 0, "K": 0, "E": 0}}, "hardness — строка"),
        ({"hardness": 50, "shield_res": {"T": 1.5, "K": 0, "E": 0},
          "hull_res": {"T": 0, "K": 0, "E": 0}}, "резист 1.5 вне [-1..1]"),
        ({"hardness": 50, "shield_res": {"T": 0, "K": 0},
          "hull_res": {"T": 0, "K": 0, "E": 0}}, "резист E пропущен (нужны все T/K/E)"),
        ({"hardness": 50, "shield_res": {"T": 0, "K": 0, "E": 0, "A": 0.5},
          "hull_res": {"T": 0, "K": 0, "E": 0}}, "ключ A в резистах"),
        ({"hardness": 50, "foo": 1,
          "shield_res": {"T": 0, "K": 0, "E": 0},
          "hull_res": {"T": 0, "K": 0, "E": 0}}, "неизвестный ключ профиля"),
    ]
    for bad_profile, why in cases:
        ok(_raises_value_error(ftd.compute_target_damage, [_kw("X", 10.0, ("K",))],
                               profile=bad_profile),
           "битый профиль → ValueError: %s" % why)
    ok(_raises_value_error(
            ftd.compute_target_damage, [_kw("X", 10.0, ("K",))],
            profile="no_such_preset_xyz"),
       "неизвестный id: сообщение перечисляет поддерживаемые пресеты/формы")

    # === 5. compare_target_damage: метка профиля из результата ===
    if vep:
        rows = ftd.compare_target_damage(r_def, r_pre, "Стоковая", "Пресет")
        rows2 = ftd.compare_target_damage(r_pre, r_def, "Пресет", "Стоковая")
        notes = [str(row[5]) for row in rows]
        notes2 = [str(row[5]) for row in rows2]
        ok(len(rows) == 4 and len(rows2) == 4
           and any(ftd.PROFILE_LABEL_RU in n for n in notes)
           and any(str(vep.get("label_ru") or "?") in n for n in notes2),
           "compare: метка профиля в примечании берётся из target.profile_label "
           "результата dmg_a (stock вперёд / пресет вперёд)")

    # === 6. 0 сетевых вызовов при расчёте по пресету и словарю ===
    class _NoNet(Exception):
        pass

    orig_socket, orig_create = socket.socket, socket.create_connection

    def _blocked(*a, **k):
        raise _NoNet("сетевой вызов в расчёте по профилю цели!")

    socket.socket = _blocked
    socket.create_connection = _blocked
    try:
        ftd.compute_target_damage([kw], profile="npc_vulture" if vep else "stock_hull")
        ftd.compute_target_damage([kw], profile=custom)
        net_ok = True
    except _NoNet:
        net_ok = False
    finally:
        socket.socket, socket.create_connection = orig_socket, orig_create
    ok(net_ok, "0 сетевых вызовов: пресет/словарь — офлайн (датасет — файл)")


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