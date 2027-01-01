"""Тесты app/fit_damage_base.py — базовое разложение урона по типам (заказ W1-J1,
instructions/2027-01-02-fit-tiers/NIGHT-GOAL-INSTRUCTION.md §4.1, волна 2027-01-02).

Фикстуры — синтетические модули с полями damagedist/damage/fireint/clip/reload
(структура как в каталоге DataLayer/ed.db) + проверки на РЕАЛЬНОМ knowledge/ed.db
(только чтение mode=ro): фактический набор групп добывающих лазеров/сейсмики из
колонки grp, реальный AX Multi-Cannon {'K':1,'X':1}, реальный fit combat_pve
на Python. app/combat_math.py намеренно не трогается: его сырая агрегация
aggregate_dps остаётся зелёной как есть.

Запуск: python app/tests/test_fit_damage_base.py — без сети, без записи данных.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
_TMP = tempfile.TemporaryDirectory(prefix="ed_fit_damage_base_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "ud")
os.environ["ED_JOURNAL_DIR"] = str(Path(_TMP.name) / "j_empty")
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

from app import fit_damage_base as fdb  # noqa: E402

FAILURES = []


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def _pos(name, damage, extra, cls=2, rating="E", kind="hardpoint", fitted=True,
         symbol=None, grp=None):
    """Синтетическая позиция фита в формате fit_engine.build_fit (grp — группа слота)."""
    return {"key": "w_%s" % name, "label": name, "kind": kind, "fitted": fitted,
            "cls": cls, "rating": rating, "grp": grp,
            "symbol": symbol or ("hpt_test_%s" % name),
            "module": {"name": name, "damage": damage, "extra": extra}}


def _read_db():
    """Чтение knowledge/ed.db только mode=ro (None — если БД нет)."""
    db = ROOT / "knowledge" / "ed.db"
    if not db.is_file():
        return None
    return sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)


def run():
    # === 1. Луч без fireint: damage уже DPS (ловушка D7) ===
    bl = _pos("Beam Laser", 9.8, {"damagedist": {"T": 1}}, grp="bl")
    r = fdb.aggregate_damage_base([bl])
    ok(len(r.per_weapon) == 1 and r.per_weapon
       and abs(r.per_weapon[0]["dps"] - 9.8) < 1e-9,
       "луч: damage=9.8 без fireint — DPS 9.8 (получено %s)"
       % (r.per_weapon[0]["dps"] if r.per_weapon else "?"))
    ok(abs(r.per_type["T"] - 9.8) < 1e-9 and abs(r.total_base_dps - 9.8) < 1e-9,
       "луч: T=9.8, total_base_dps=9.8 (получено T=%.2f, total=%.2f)"
       % (r.per_type["T"], r.total_base_dps))

    # === 2. Снарядное с перезарядкой: damage*clip/(clip*fireint+reload) ===
    mc = _pos("Multi-Cannon", 2.0,
              {"damagedist": {"K": 1}, "fireint": 0.1, "clip": 10, "reload": 4}, grp="mc")
    r = fdb.aggregate_damage_base([mc])
    # 2.0 * 10 / (10*0.1 + 4) = 4.0 — перезарядка учтена, а не старый damage/fireint
    ok(abs(r.per_type["K"] - 4.0) < 1e-9 and abs(r.total_base_dps - 4.0) < 1e-9,
       "снарядное: 2.0/clip=10/fireint=0.1/reload=4 -> DPS=4.0, K=4.0 (получено %.2f)"
       % r.per_type["K"])

    # === 3. K+X без удвоения (реальные данные AX Multi-Cannon {'K':1,'X':1}) ===
    kx = _pos("AX Multi-Cannon", 2.0,
              {"damagedist": {"K": 1, "X": 1}, "fireint": 0.1, "clip": 10, "reload": 4},
              grp="axmc")
    r = fdb.aggregate_damage_base([kx])
    ok(abs(r.per_type["K"] - 4.0) < 1e-9,
       "K+X: базовый K = ровно sustained DPS 4.0, НЕ удвоен (получено %.2f)" % r.per_type["K"])
    ok(abs(r.x_component_dps - 4.0) < 1e-9,
       "K+X: X-компонент отдельно x_component_dps=4.0 (получено %.2f)" % r.x_component_dps)
    ok(abs(r.total_base_dps - 4.0) < 1e-9 and "X" not in r.per_type,
       "K+X: X не прибавлен к базовому DPS (total=%.2f, 'X' нет в per_type)" % r.total_base_dps)

    # === 4. A-канал (абсолютный) отдельно и не раздувает базовые доли ===
    a1 = _pos("Pure-A weapon", 9.8, {"damagedist": {"A": 1}}, grp="pa")
    r = fdb.aggregate_damage_base([a1])
    ok(abs(r.per_type["A"] - 9.8) < 1e-9 and r.per_type["T"] == 0.0 and r.per_type["K"] == 0.0
       and r.per_type["E"] == 0.0 and abs(r.total_base_dps - 9.8) < 1e-9,
       "A=1: абсолютный канал 9.8 отдельно, T/K/E=0 (A=%.2f, total=%.2f)"
       % (r.per_type["A"], r.total_base_dps))
    ta = _pos("Mixed T+A", 9.8, {"damagedist": {"T": 0.5, "A": 0.5}}, grp="pa")
    r = fdb.aggregate_damage_base([ta])
    ok(abs(r.per_type["T"] - 9.8) < 1e-9 and abs(r.per_type["A"] - 4.9) < 1e-9
       and abs(r.total_base_dps - 14.7) < 0.01,
       "T=0.5+A=0.5: T нормализован к 9.8, A=4.9 отдельно, total=14.7 "
       "(T=%.2f, A=%.2f, total=%.2f)"
       % (r.per_type["T"], r.per_type["A"], r.total_base_dps))
    # Реальный Guardian Plasma Charger {'A':0.5,'AX':0.5}: неизвестный ключ AX
    g = _pos("Guardian Plasma Charger", 4.0, {"damagedist": {"A": 0.5, "AX": 0.5}}, grp="pc")
    r = fdb.aggregate_damage_base([g])
    ok(abs(r.other_components.get("AX", 0.0) - 2.0) < 1e-9 and any("AX" in w for w in r.warnings),
       "неизвестный ключ 'AX': other_components=%s + предупреждение"
       % r.other_components.get("AX"))
    ok(abs(r.per_type["A"] - 2.0) < 1e-9,
       "Guardian {'A':0.5,'AX':0.5}: A-канал=2.0 (получено %.2f)" % r.per_type["A"])    # === 5. Шахтёрские группы (ml/scl) не входят в боевой DPS, уходят в skipped ===
    ml = _pos("Mining Laser", 5.0, {"damagedist": {"T": 1}}, grp="ml")
    scl = _pos("Seismic Charge Launcher", 3.0, {"damagedist": {"E": 1}}, grp="scl")
    r = fdb.aggregate_damage_base([ml, scl, mc])
    ok(len(r.per_weapon) == 1 and abs(r.total_base_dps - 4.0) < 1e-9,
       "майнинг (ml, scl) не в боевом DPS (оружий=%d, total=%.2f)"
       % (len(r.per_weapon), r.total_base_dps))
    ok(len(r.skipped) == 2 and all(s.get("reason") for s in r.skipped),
       "шахтёрские модули в skipped с причиной: %s" % [s["reason"][:48] for s in r.skipped])
    ok(set(fdb.MINING_NONCOMBAT_GROUPS) == {"ml", "abl", "mvr", "scl", "sdm"},
       "набор шахтёрских/небоевых групп: %s" % (fdb.MINING_NONCOMBAT_GROUPS,))
    con = _read_db()
    if con is not None:
        try:
            for gp in ("ml", "abl", "mvr", "scl", "sdm"):
                n = con.execute("SELECT COUNT(*) FROM modules WHERE grp = ?", (gp,)).fetchone()[0]
                ok(n > 0, "ed.db (mode=ro): группа '%s' — %d строк в modules" % (gp, n))
        finally:
            con.close()
    else:
        print("  SKIP: knowledge/ed.db отсутствует — проверка групп по реальной БД пропущена")

    # === 6. fitted=False и без damagedist не участвуют ===
    off = _pos("MC снят", 2.0, {"damagedist": {"K": 1}, "fireint": 0.1},
               fitted=False, grp="mc")
    nodist = _pos("Пустой хардпоинт", 10.0, {"clip": 1}, grp="mc")
    sg = _pos("Shield Generator", None, {"shieldboost": 1.05}, kind="internal", grp="sg")
    r = fdb.aggregate_damage_base([mc, off, nodist, sg])
    ok(len(r.per_weapon) == 1 and abs(r.total_base_dps - 4.0) < 1e-9,
       "учтён только Multi-Cannon (оружий=%d, total=%.2f)" % (len(r.per_weapon), r.total_base_dps))
    ok(any(off["symbol"] == s.get("symbol") and "fitted" in s["reason"] for s in r.skipped),
       "позиция fitted=False в skipped с причиной")
    ok(any(nodist["symbol"] == s.get("symbol") for s in r.skipped),
       "хардпоинт без damagedist в skipped (DPS не выдуман)")
    ok(any("damagedist" in w for w in r.warnings),
       "хардпоинт без damagedist дал предупреждение")

    # === DAMAGE_TYPE_RU — единый источник русских подписей (E = взрывной!) ===
    ok(fdb.DAMAGE_TYPE_RU == {"T": "термический", "K": "кинетический",
                              "E": "взрывной", "A": "абсолютный"},
       "DAMAGE_TYPE_RU = точный словарь из DOD (E='взрывной', не 'эмпульсный')")
    ok("попадан" in fdb.DAMAGE_BASE_NOTE and "резист" in fdb.DAMAGE_BASE_NOTE,
       "метка модели: расчёт по циклу из каталога, без попаданий/резистов")

    # === 7. Реальная knowledge/ed.db (mode=ro): AX Multi-Cannon + fit combat_pve ===
    con = _read_db()
    if con is None:
        print("  SKIP: knowledge/ed.db отсутствует — интеграционная проверка пропущена")
    else:
        try:
            row = con.execute(
                "SELECT damage, extra_json FROM modules "
                "WHERE symbol = 'Hpt_ATMultiCannon_Fixed_Medium'").fetchone()
        finally:
            con.close()
        ok(row is not None, "ed.db: найден AX Multi-Cannon (Hpt_ATMultiCannon_Fixed_Medium)")
        if row:
            damage, extra = row[0], json.loads(row[1])
            expected = damage * extra["clip"] / (extra["clip"] * extra["fireint"] + extra["reload"])
            pos = _pos("AX Multi-Cannon", damage, extra,
                       symbol="Hpt_ATMultiCannon_Fixed_Medium", grp="axmc")
            r = fdb.aggregate_damage_base([pos])
            ok(abs(r.per_type["K"] - expected) < 0.01
               and abs(r.x_component_dps - expected) < 0.01
               and abs(r.total_base_dps - expected) < 0.01,
               "реальный AX M-C: K=%.2f, X=%.2f, total=%.2f (ожид. %.2f)"
               % (r.per_type["K"], r.x_component_dps, r.total_base_dps, expected))
        from app import fit_engine as fe
        from app.data_layer import DataLayer
        cat = DataLayer().get_equipment_catalog()
        ships = {sh["id"]: sh for sh in cat["ships"]}
        fit = fe.build_fit("combat_pve", ships["python"], cat["modules"])
        r = fdb.aggregate_damage_base(fit["positions"])
        ok(len(r.per_weapon) >= 1 and r.total_base_dps > 0,
           "реальный combat_pve/Python: орудий=%d, total_base_dps=%.1f > 0, без исключений"
           % (len(r.per_weapon), r.total_base_dps))
        ok(all(isinstance(s, dict) and s.get("reason") for s in r.skipped),
           "реальный фит: все записи skipped с причиной (%d шт.)" % len(r.skipped))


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