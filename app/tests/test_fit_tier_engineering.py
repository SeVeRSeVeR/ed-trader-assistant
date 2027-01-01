"""Тесты app/fit_tier_engineering.py — инженерные ступени T3a/T3b (заказ W2-J2).

Изоляция: реальные data/engineering/*.json и knowledge/ed.db (mode=ro);
тестовый модуль — реальный Pulse Laser из БД (symbol
'Hpt_PulseLaser_Fixed_Small', класс 1, рейтинг F, damage 2.05 — записано
скриптом чтения mode=ro 2027-01-02) с чертежом Weapon_Overcharged (единственный
совместимый класс чертежей для grp 'pl' — generic_weapon) с однозначным ростом
числовой характеристики (damage +30..40% на G2). Сеть и браузер НЕ
используются; реальный журнал игрока НЕ читается — только канареечные
снимки. Стиль — как app/tests/test_fit_cost.py. Запуск: из корня
`python _scratch/night-fit-tools/run_target_tests.py app/tests/test_fit_tier_engineering.py ...`.
"""
from __future__ import annotations

import copy
import json
import socket
import sqlite3
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import combat_math, engineering_calc, fit_cost  # noqa: E402
from app import fit_tier_engineering as fte  # noqa: E402
from app.paths import project_root  # noqa: E402

DB_PATH = project_root() / "knowledge" / "ed.db"
SHIP = "diamondback"
PRESET = "combat_pve"
TEST_SYMBOL = "Hpt_PulseLaser_Fixed_Small"


def _db_module(symbol=TEST_SYMBOL):
    con = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        r = con.execute(
            "SELECT category, grp, symbol, name, class, rating, mount, cost, "
            "mass, power, integrity, damage, rng, falloff, extra_json "
            "FROM modules WHERE symbol = ? LIMIT 1", (symbol,)).fetchone()
    finally:
        con.close()
    assert r is not None, "реальный модуль %s не найден в ed.db (mode=ro)" % symbol
    return {"category": r["category"], "grp": r["grp"], "symbol": r["symbol"],
            "name": r["name"], "cls": r["class"], "rating": r["rating"],
            "mount": r["mount"], "cost": r["cost"], "mass": r["mass"],
            "power": r["power"], "integrity": r["integrity"],
            "damage": r["damage"], "rng": r["rng"], "falloff": r["falloff"],
            "extra": json.loads(r["extra_json"] or "{}")}


def _position(key, label, module):
    return {"key": key, "label": label, "kind": "hardpoint",
            "grp": module["grp"], "fitted": True, "reason": "",
            "slot_label": "HP fixture", "slot_size": module["cls"],
            "module": copy.deepcopy(module), "symbol": module["symbol"],
            "cls": module["cls"], "rating": module["rating"],
            "cost": int(module["cost"]), "mass": float(module["mass"]),
            "cargo_t": 0, "installed": None, "cost_is_est": False,
            "is_filler": False, "why": ""}


def _fixture_positions(n=2):
    module = _db_module()
    return [_position("pl%d" % (i + 1), "Pulse Laser %d" % (i + 1), module)
            for i in range(n)]


def _build(**kwargs):
    kwargs.setdefault("base_positions", _fixture_positions())
    return fte.build_engineering_tiers(SHIP, preset_key=PRESET, **kwargs)


def _dataset():
    path = project_root().joinpath(*fte.ENGINEERING_DATASET_RELPATH)
    return json.loads(Path(path).read_text(encoding="utf-8"))


def test_real_blueprint_changes_weapon_stat_and_dps():
    """DOD п.8: чертёж Weapon_Overcharged к реальному Pulse Laser из БД
    реально меняет damage модуля и пересчитанный DPS (критический инвариант:
    агрегация видит МОД, а не сток)."""
    stock_positions = _fixture_positions()
    dps_stock = combat_math.aggregate_dps(stock_positions, db_path=DB_PATH).total
    res = _build()
    tier = res["tiers"][1]  # T3b
    det = [d for d in tier["engineering_details"] if d["modified"]]
    assert len(det) == 2, "обе позиции оружия должны быть смодифицированы"
    assert all(d["blueprint"].startswith("Weapon_") for d in det)
    feat = {f["feature"]: f for f in det[0]["modified_features"]}
    assert "damage" in feat, "у Weapon_Overcharged есть фича damage"
    stock_damage = float(_db_module()["damage"])
    assert feat["damage"]["avg"] > stock_damage
    mod_positions = tier["positions"]
    assert mod_positions[0]["module"]["damage"] != stock_damage
    dps_mod = combat_math.aggregate_dps(mod_positions, db_path=DB_PATH).total
    assert dps_mod > dps_stock, \
        "DPS смодифицированного оружия обязан вырасти (сток %g → мод %g)" \
        % (dps_stock, dps_mod)
    assert tier["metrics"]["dps_total"] == dps_mod


def test_incompatible_blueprint_not_applied():
    """DOD п.8: несовместимый чертёж (ShieldGenerator_* к лазеру) не
    применяется — blueprint_matches_module=False и в ступени его нет."""
    dataset = _dataset()
    meta = dataset.get("meta") if isinstance(dataset.get("meta"), dict) else {}
    aliases = engineering_calc._merged_aliases(meta)
    sg_bp = next(b for b in dataset["blueprints"]
                 if b["fdname"] == "ShieldGenerator_Reinforced")
    pl_module = _db_module()
    assert not engineering_calc.blueprint_matches_module(sg_bp, pl_module,
                                                         aliases)
    res = _build()
    for tier in res["tiers"]:
        bps = {d["blueprint"] for d in tier["engineering_details"]
               if d.get("blueprint")}
        assert not any(str(b).startswith("ShieldGenerator") for b in bps)
        assert all(str(b).startswith("Weapon_") for b in bps), \
            "для grp 'pl' совместим только generic_weapon класс чертежей"


def test_t3a_t3b_grades_marks_and_caveat():
    """DOD п.8: T3a — грейды G1–G2, T3b — G3–G5 (максимум чертежа);
    метка [ОЦЕНКА], диапазон [min..max] и engineer_caveat про 81 чертёж."""
    res = _build()
    t3a, t3b = res["tiers"]
    assert t3a["tier"] == "T3a" and t3b["tier"] == "T3b"
    grades_a = [d["grade"] for d in t3a["engineering_details"] if d["modified"]]
    grades_b = [d["grade"] for d in t3b["engineering_details"] if d["modified"]]
    assert grades_a and grades_b
    assert all(1 <= g <= 2 for g in grades_a), grades_a
    assert all(3 <= g <= 5 for g in grades_b), grades_b
    assert max(grades_b) > max(grades_a), "T3b должен целить выше T3a"
    for tier in (t3a, t3b):
        assert "[ОЦЕНКА]" in tier["title_ru"]
        assert tier["metrics"]["estimate_tag"] == "[ОЦЕНКА]"
        assert "81" in tier["engineer_caveat"]
        assert "индивидуальной" in tier["engineer_caveat"]
        for d in tier["engineering_details"]:
            if not d["modified"]:
                continue
            assert d["modified_features"], "у смодифицированной позиции есть фичи"
            for f in d["modified_features"]:
                # диапазон [min..max] и средний ролл внутри него
                assert f["min"] <= f["avg"] <= f["max"]
                rng_txt = "[%g..%g]" % (f["min"], f["max"])
                assert any(rng_txt in s for s in d["side_effects"]) \
                    or f["feature"] not in (
                        "power", "thermload", "mass", "distdraw",
                        "integrity", "piercing") \
                    or f["avg"] == f["base"]
    # ступени в формате fit_tiers (совместимость позиций)
    for tier in res["tiers"]:
        assert tier["title_ru"] and isinstance(tier["positions"], list)
        assert isinstance(tier["metrics"], dict) and isinstance(tier["warnings"], list)


def test_power_side_effect_pp_upgrade_synthetic():
    """DOD п.8: побочный рост потребления (power) учитывается в пересчёте:
    при заведомо малом pgen генератор заменяется на более ёмкий с
    delta_pp_cost_cr; если максимум не покрывает — fits_power=False и текст
    дефицита МВт. Фикстура — синтетические core_modules (тестовая модель)."""
    ship = {"id": "fixture", "core_slots": [2], "hull_mass_t": 100.0}

    def _pp(rating, pgen, cost, mass=5.0):
        return {"grp": "pp", "name": "Power Plant", "cls": 2, "rating": rating,
                "symbol": "pp_fixture_%s" % rating, "cost": cost, "mass": mass,
                "power": 0.0, "extra": {"pgen": pgen}}

    core_modules = [_pp("E", 4.0, 1000), _pp("D", 8.0, 2000),
                    _pp("C", 16.0, 4000), _pp("B", 24.0, 8000),
                    _pp("A", 32.0, 16000)]
    # соглашение DataLayer/fit_tiers: core_by_symbol ключуется lowercase-символом
    core_by_symbol = {m["symbol"].lower(): m for m in core_modules}

    def _pos(power_mw):
        module = {"name": "Fixture Consumer", "grp": "sg", "symbol": "fx",
                  "power": power_mw, "mass": 1.0}
        return [{"key": "fx1", "label": "фикстура", "kind": "internal",
                 "grp": "sg", "fitted": True, "module": module, "mass": 1.0}]

    # Потребление 10 МВт: E (4) и D (8) не покрывают, C (16) покрывает.
    stats, upgrade, warnings = fte._power_after_mods(
        ship, _pos(10.0), core_modules, core_by_symbol, base_pp_rating="E",
        allow_pp_upgrade=True)
    assert stats["power_ok"] is True
    assert upgrade is not None
    assert upgrade["to_rating"] == "C"
    assert upgrade["delta_pp_cost_cr"] == 4000 - 1000 == 3000
    assert upgrade["ppgen_old_mw"] == 4.0 and upgrade["ppgen_new_mw"] == 16.0
    assert any("замена энергоблока" in w for w in warnings)

    # Потребление 40 МВт: максимум A (32) не покрывает — честный дефицит.
    stats2, upgrade2, warnings2 = fte._power_after_mods(
        ship, _pos(40.0), core_modules, core_by_symbol, base_pp_rating="E",
        allow_pp_upgrade=True)
    assert stats2["power_ok"] is False
    assert any("не сходится по генератору" in w and "МВт" in w
               for w in warnings2), warnings2

    # allow_pp_upgrade=False — замена запрещена, дефицит остаётся честным.
    stats3, upgrade3, _w3 = fte._power_after_mods(
        ship, _pos(10.0), core_modules, core_by_symbol, base_pp_rating="E",
        allow_pp_upgrade=False)
    assert upgrade3 is None and stats3["power_ok"] is False


def test_materials_summing_two_identical_positions():
    """DOD п.8: materials_total/full_progression суммируют components
    чертежей; ДВЕ одинаковые позиции — количества складываются."""
    dataset = _dataset()
    res = _build()
    tier = res["tiers"][0]  # T3a, целевой грейд G2
    det = [d for d in tier["engineering_details"] if d["modified"]]
    assert len(det) == 2
    fdname = det[0]["blueprint"]
    bp = next(b for b in dataset["blueprints"] if b["fdname"] == fdname)
    g2 = {str(k): int(v) for k, v in bp["grades"]["2"]["components"].items()}
    g1 = {str(k): int(v) for k, v in bp["grades"]["1"]["components"].items()}
    # финальный крафт G2 по каждой из двух позиций (без прохода грейдов)
    assert tier["final_craft_materials"] == {k: v * 2 for k, v in g2.items()}
    # полный проход G1+G2 от стока по каждой позиции
    expected_prog = {k: v * 2 for k, v in g2.items()}
    for k, v in g1.items():
        expected_prog[k] = expected_prog.get(k, 0) + v * 2
    assert tier["full_progression_materials"] == expected_prog
    assert tier["materials_total"] == expected_prog
    # раздельные подписи по каждой позиции
    assert all(d["materials"] == g2 for d in det)
    assert tier["shortage_info"]["base"].startswith("materials_total")
    assert "репутации" in tier["shortage_info"]["note"]


def test_shortage_ok_shortage_unknown():
    """DOD п.8: канареечные снимки — 'ok' при достатке, 'shortage' с верным
    missing при уменьшении, 'unknown' при None/available=False."""
    need = None
    # 1) достаточный снимок → ok
    res0 = _build()
    need = dict(res0["tiers"][0]["materials_total"])
    assert need, "материалы ступени непусты"
    # снимок «в обрез»: каждого материала ровно столько, сколько нужно → ok
    snap_ok = {"available": True, "unmatched": [],
               "counts_by_canonical_name": dict(need),
               "timestamp": "2027-01-01T12:00:00Z"}
    res = _build(materials_snapshot=snap_ok)
    si = res["tiers"][0]["shortage_info"]
    assert si["status"] == "ok" and si["timestamp"] == "2027-01-01T12:00:00Z"
    # 2) уменьшенный на 1 один материал → shortage с точным missing=1
    short_name = sorted(need)[0]
    snap_short = copy.deepcopy(snap_ok)
    snap_short["counts_by_canonical_name"][short_name] = need[short_name] - 1
    res = _build(materials_snapshot=snap_short)
    si = res["tiers"][0]["shortage_info"]
    assert si["status"] == "shortage"
    assert si["missing"] == {short_name: 1}, si["missing"]
    # 3) None и available=False → unknown (НЕ «не хватает всего»)
    res = _build()
    si = res["tiers"][0]["shortage_info"]
    assert si["status"] == "unknown" and si["missing"] is None
    res = _build(materials_snapshot={"available": False, "timestamp": None})
    si = res["tiers"][0]["shortage_info"]
    assert si["status"] == "unknown" and si["missing"] is None


def test_engineer_suggestions_filter_and_journal_labels():
    """DOD п.8: не советуются инженеры с макс. грейдом специализации ниже
    целевого (The Dweller — Pulse Laser G4 < G5 T3b); метки Known/Invited —
    без превращения в «открыт G5»."""
    res = _build(engineer_progress=[
        {"name": "mel brandon", "progress": "Known"},
        {"name": "The Dweller", "progress": "Invited"},
    ])
    t3a, t3b = res["tiers"]
    sa = [s for s in t3a["engineer_suggestions"] if s.get("engineer")]
    sb = [s for s in t3b["engineer_suggestions"] if s.get("engineer")]
    assert sa and sb
    for s in sa + sb:
        assert s["max_grade"] >= s["target_grade"], s
    assert any(s["engineer"] == "The Dweller" for s in sa), \
        "на G2 Dweller (Pulse Laser G4) допустим"
    assert not any(s["engineer"] == "The Dweller" for s in sb), \
        "на G5 Dweller с макс. G4 советоваться НЕ должен"
    by_name = {s["engineer"]: s for s in sa}
    assert by_name["Mel Brandon"].get("journal_label", "").startswith(
        "по журналу игрока: Known")
    assert by_name["The Dweller"].get("journal_label", "").startswith(
        "по журналу игрока: Invited")
    for s in sa + sb:
        label = s.get("journal_label", "")
        assert "G5" not in label and "открыт" not in label.lower(), \
            "метка журнала не должна превращаться в «открыт G5»: %s" % label
    assert t3a["engineer_caveat"] == fte.ENGINEER_CAVEAT
    assert "справочнику" in t3a["engineer_caveat_ui"]


def test_positions_compatible_and_zero_network():
    """DOD п.8: позиции ступеней совместимы с fit_cost.compute_fit_cost и
    aggregate_dps (вызов без исключения); сетевых вызовов — 0."""
    with mock.patch.object(socket.socket, "connect",
                           side_effect=AssertionError("сетевой вызов")):
        res = _build()
    for tier in res["tiers"]:
        c = fit_cost.compute_fit_cost(res["ship"], tier["positions"],
                                      db_path=DB_PATH)
        assert c.total_fit_cr >= 0
        d = combat_math.aggregate_dps(tier["positions"], db_path=DB_PATH)
        assert isinstance(d.total, float)
        assert d.per_weapon, "оружие фита должно агрегироваться"


def test_wrapper_build_stock_tiers_mode():
    """Обёртка: при base_positions=None ступени строятся от стоковых T0/T1/T2
    fit_tiers.build_stock_tiers (реальный корабль и пресет)."""
    res = fte.build_engineering_tiers(SHIP, preset_key=PRESET)
    assert res["base_tier"] == "T2"
    assert [t["tier"] for t in res["tiers"]] == ["T3a", "T3b"]
    for tier in res["tiers"]:
        assert tier["modified_positions_n"] >= 1
        assert tier["metrics"]["fits_power"] in (True, False)
        # позиции формата fit_tiers: обязательные ключи сохранены
        for p in tier["positions"]:
            for key in ("key", "label", "fitted", "symbol", "cost", "mass"):
                assert key in p


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("ok:", t.__name__)
    print("FIT TIER ENGINEERING: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())