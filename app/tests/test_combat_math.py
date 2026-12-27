"""Тесты app/combat_math.py — сырой агрегации DPS (06B волна 5B, пункт 19;
карточка № 19 в instructions/2026-12-28/reports/06-functional-consensus.md).

Фикстуры — синтетические модули с полями damagedist/damage/fireint/clip/reload
(структура как в каталоге DataLayer/ed.db) + один прогон на РЕАЛЬНОМ fit
(combat_pve на Python из knowledge/ed.db, mode=ro). Проверяются: формула
sustained-DPS, пометка «без учёта брони/резистов противника», честный пустой
агрегат (оружие не из фита / без damagedist — DPS не выдумывается).

Запуск: python app/tests/test_combat_math.py — без сети, без записи данных.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
_TMP = tempfile.TemporaryDirectory(prefix="ed_combat_math_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "ud")
os.environ["ED_JOURNAL_DIR"] = str(Path(_TMP.name) / "j_empty")
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

from app import combat_math  # noqa: E402

FAILURES = []


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def _pos(name, damage, extra, cls=2, rating="E", kind="hardpoint", fitted=True,
         symbol=None):
    """Синтетическая позиция фита в формате fit_engine.build_fit."""
    return {"key": "w_%s" % name, "label": name, "kind": kind, "fitted": fitted,
            "cls": cls, "rating": rating, "symbol": symbol or ("hpt_test_%s" % name),
            "module": {"name": name, "damage": damage, "extra": extra}}


def run():
    # === формула снарядного оружия: damage*clip/(clip*fireint+reload) ===
    mc = _pos("Multi-Cannon", 2.0,
              {"damagedist": {"K": 1}, "fireint": 0.1, "clip": 10, "reload": 4})
    s = combat_math.aggregate_dps([mc])
    # 2.0 * 10 / (10*0.1 + 4) = 20/5 = 4.0
    ok(abs(s.per_type["K"] - 4.0) < 1e-9 and abs(s.total - 4.0) < 1e-9,
       "снарядное: 2.0 урона, clip=10, fireint=0.1, reload=4 -> K=4.0 DPS (получено %.2f)"
       % s.per_type["K"])
    ok(len(s.per_weapon) == 1 and s.per_weapon[0][1] == 4.0 and s.per_weapon[0][2] == "K",
       "per_weapon: (name, dps=4.0, type='K')")

    # === непрерывное оружие без fireint: damage уже DPS (ловушка D7) ===
    bl = _pos("Beam Laser", 9.8, {"damagedist": {"T": 1}})
    s = combat_math.aggregate_dps([bl])
    ok(abs(s.per_type["T"] - 9.8) < 1e-9,
       "луч без fireint: damage=9.8 — это уже DPS -> T=9.8 (получено %.2f)"
       % s.per_type["T"])

    # === fireint без clip/reload: dps = damage / fireint ===
    pl = _pos("Pulse Laser", 2.05, {"damagedist": {"T": 1}, "fireint": 0.26})
    s = combat_math.aggregate_dps([pl])
    ok(abs(s.per_type["T"] - 2.05 / 0.26) < 0.005,  # per_type округляется до 0.01
       "fireint без clip: 2.05/0.26 = %.2f DPS (получено %.2f)"
       % (2.05 / 0.26, s.per_type["T"]))

    # === несколько типов: {E:1, X:1} — сырое применение + предупреждение ===
    ax = _pos("AX Missile Rack", 64.0,
              {"damagedist": {"E": 1, "X": 1}, "fireint": 2.0, "reload": 5})
    s = combat_math.aggregate_dps([ax])
    ok(s.per_type["E"] > 0 and s.per_type.get("X", 0) > 0,
       "мульти-тип {E:1,X:1}: оба типа агрегированы сыро (E=%.1f, X=%.1f)"
       % (s.per_type["E"], s.per_type.get("X", 0.0)))
    ok(any("кроме T/K/E" in w for w in s.warnings),
       "мульти-тип: предупреждение о ключах кроме T/K/E")
    ok(s.per_weapon[0][2] == "E+X", "тип строки оружия: 'E+X' (сырая склейка)")

    # === ОБЯЗАТЕЛЬНАЯ пометка (карточка 19, п. «д») ===
    ok("БЕЗ учёта брони/резистов противника" in s.note
       and "БЕЗ учёта брони/резистов противника" in combat_math.format_dps_text(s),
       "пометка «без учёта брони/резистов противника» в note и в тексте")

    # === оружие не из фита / без damagedist — честно пусто ===
    s = combat_math.aggregate_dps([])
    ok(s.per_type == {"T": 0.0, "K": 0.0, "E": 0.0} and s.total == 0.0
       and s.per_weapon == [],
       "пустой список позиций: T/K/E=0.0, total=0, per_weapon=[] (честно пусто)")
    ok(any("не агрегирован" in w or "нет оружия" in w for w in s.warnings),
       "пустой агрегат снабжён честным предупреждением")
    ok("не агрегирован" in combat_math.format_dps_text(s),
       "формат пустого агрегата говорит правду")

    sg = _pos("Shield Generator", 0.0, {"shieldboost": 1.05}, kind="internal")
    s = combat_math.aggregate_dps([sg])
    ok(s.per_weapon == [] and s.total == 0.0,
       "не-оружейная позиция (internal без damagedist) в агрегат не попала")

    hp_nodata = _pos("Mine Launcher", 10.0, {"clip": 1}, kind="hardpoint")
    s = combat_math.aggregate_dps([hp_nodata])
    ok(s.per_weapon == [] and any("damagedist" in w for w in s.warnings),
       "hardpoint без damagedist: предупреждение, DPS не выдуман")

    hp_nodmg = _pos("Cannon (no damage)", None,
                    {"damagedist": {"K": 1}, "fireint": 0.1}, kind="hardpoint")
    s = combat_math.aggregate_dps([hp_nodmg])
    ok(s.per_weapon == [] and any("damage" in w for w in s.warnings),
       "оружие без колонки damage: честный пропуск с предупреждением")

    # === fitted=False (снятая позиция) не агрегируется ===
    s = combat_math.aggregate_dps([mc, _pos("MC2", 2.0,
                                            {"damagedist": {"K": 1}, "fireint": 0.1},
                                            fitted=False)])
    ok(len(s.per_weapon) == 1,
       "позиция fitted=False в агрегат не включена")

    # === ключи T/K/E всегда присутствуют в per_type ===
    s = combat_math.aggregate_dps([bl])
    ok(set(s.per_type) >= {"T", "K", "E"},
       "per_type всегда содержит T/K/E (K/E = 0 при отсутствии)")

    # === битый db_path не роняет добор по symbol ===
    pos_sym = {"key": "w1", "label": "Laser", "kind": "hardpoint", "fitted": True,
               "cls": 1, "rating": "E", "symbol": "hpt_laser_small",
               "module": {"name": "Pulse Laser I", "damage": None, "extra": None}}
    s = combat_math.aggregate_dps([pos_sym], db_path=str(Path(_TMP.name) / "no_such.db"))
    ok(isinstance(s.warnings, tuple) and s.per_weapon == [],
       "недоступный db_path: без исключения, честный пропуск")

    # === РЕАЛЬНЫЙ данные: combat_pve-фит на Python из ed.db (mode=ro) ===
    from app import fit_engine as fe
    from app.data_layer import DataLayer
    cat = DataLayer().get_equipment_catalog()
    ships = {sh["id"]: sh for sh in cat["ships"]}
    fit = fe.build_fit("combat_pve", ships["python"], cat["modules"])
    s = combat_math.aggregate_dps(fit["positions"])
    ok(len(s.per_weapon) >= 1,
       "реальный fit combat_pve/Python: %d орудий агрегировано из ed.db" % len(s.per_weapon))
    ok(s.total > 0 and all(isinstance(t, tuple) and len(t) == 3 for t in s.per_weapon),
       "реальный агрегат: total=%.1f > 0, per_weapon [(name, dps, type)]" % s.total)
    ok(abs(s.total - round(sum(s.per_type.values()), 2)) < 0.05,
       "total == сумма per_type (округление до 0.05)")
    txt = combat_math.format_dps_text(s)
    ok("БЕЗ учёта брони/резистов противника" in txt and "DPS" in txt,
       "формат реального агрегата содержит обязательную пометку")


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