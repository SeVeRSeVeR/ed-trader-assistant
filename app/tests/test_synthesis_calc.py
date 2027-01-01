"""Тесты app/synthesis_calc.py (W3-J2, DOD п.3 файла WAVE-3.md §1.2).

Изоляция (стиль test_fit_cost.py): ED_TRADER_USER_DATA/ED_JOURNAL_DIR —
временные папки ДО импортов приложения; knowledge/ed.db читается только
mode=ro (тесты БД пропускаются при его отсутствии); битые JSON-справочники —
только в tempfile. Сеть не используется (проверяется отдельным тестом).
Запуск: python _scratch/night-fit-tools/run_target_tests.py
app/tests/test_synthesis_calc.py"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="ed_synthesis_tests_")
os.environ.setdefault("ED_TRADER_USER_DATA", str(Path(_TMP) / "userdata"))
os.environ.setdefault("ED_JOURNAL_DIR", str(Path(_TMP) / "journal"))

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import synthesis_calc  # noqa: E402

ED_DB = ROOT / "knowledge" / "ed.db"
REAL_JSON = ROOT / "data" / "synthesis" / "synthesis_recipes.json"

# ФАКТИЧЕСКИЕ symbol из ed.db (SQL-чтение mode=ro 02.01.2027, не на память):
#   Hpt_MultiCannon_Fixed_Small (mc, ammo=2100),
#   Hpt_MultiCannon_Fixed_Small_Advanced (advmc, ammo=2100),
#   Hpt_ATMultiCannon_Fixed_Medium (axmc, ammo=2100),
#   Hpt_ATMultiCannon_Gimbal_Large (axmce), Hpt_Cannon_Fixed_Small (c, 120),
#   Hpt_Slugshot_Fixed_Small (fc, 180 — Fragment Cannon в БД),
#   Hpt_Railgun_Fixed_Small (rg, 80), Hpt_PlasmaAccelerator_Fixed_Large (pa, 100),
#   Hpt_PlasmaAccelerator_Fixed_Large_Advanced (pa, 300),
#   Hpt_Guardian_GaussCannon_Fixed_Small (ggc, 80),
#   Hpt_Guardian_ShardCannon_Fixed_Small (gsc, 180),
#   Hpt_Guardian_PlasmaLauncher_Fixed_Small (gpc, 200),
#   Hpt_FlakMortar_Fixed_Medium (rfl, 32),
#   Hpt_FlechetteLauncher_Fixed_Medium (tbrfl, 72),
#   Hpt_PlasmaShockCannon_Fixed_Small (tbsc, 880),
#   Hpt_Mining_SeismChrgWarhd_Fixed_Medium (scl, 72),
#   Hpt_Mining_SubSurfDispMisle_Fixed_Medium (sdm, 96),
#   Hpt_CausticMissile_Fixed_Medium (tbem, 64),
#   Hpt_DumbfireMissileRack_Fixed_Small (mr, 16),
#   Hpt_DumbfireMissileRack_Fixed_Small_Advanced (amr, 64),
#   Hpt_ATDumbfireMissile_Fixed_Medium (axmr, 64),
#   Hpt_MineLauncher_Fixed_Small (nl, 36), Hpt_AdvancedTorpPylon_Fixed_Small (tp, 1),
#   Int_Repairer_Size3_Class3 (am), Int_LifeSupport_Size6_Class3 (ls),
#   Hpt_ChaffLauncher_Tiny (ch, 10), Hpt_HeatSinkLauncher_Turret_Tiny (hs, 3),
#   Hpt_CausticSinkLauncher_Turret_Tiny (csl, 5),
#   Hpt_BeamLaser_Fixed_Small (bl, ammo=None),
#   Hpt_PulseLaser_Fixed_Small (pl, None), Hpt_PulseLaserBurst_Fixed_Small (ul, None).
# ammo в точечных тестах передан явно (значения выше сверены с БД), поэтому
# эти тесты не зависят от наличия ed.db.


def _info(grp, symbol, ammo=..., category="hardpoint"):
    d = {"grp": grp, "symbol": symbol, "category": category}
    if ammo is not ...:
        d["ammo"] = ammo
    return d


def test_load_real_json_integrity():
    data = synthesis_calc.load_synthesis_recipes(REAL_JSON)
    assert data["ok"], data["error"]
    assert len(data["recipes"]) == 28
    assert len(data["recipe_list"]) == 28
    assert len(set(r["key"] for r in data["recipe_list"])) == 28
    for rec in data["recipe_list"]:
        assert isinstance(rec.get("variants"), dict), rec["key"]
        assert isinstance(rec.get("bonuses"), dict), rec["key"]
    sc = data["recipes"]["small_calibre_munitions"]
    assert [(i["name"], i["count"]) for i in sc["variants"]["Basic"]] == \
        [("Iron", 2), ("Nickel", 1), ("Sulphur", 2)]
    assert len(sc["variants"]["Standard"]) == 5
    assert len(sc["variants"]["Premium"]) == 6
    ls = data["recipes"]["life_support"]
    assert [(i["name"], i["count"]) for i in ls["variants"]["Basic"]] == \
        [("Iron", 2), ("Nickel", 1)]
    assert ls["variants"]["Standard"] is None
    assert ls["variants"]["Premium"] is None


def test_load_broken_or_missing_gives_clean_flag():
    tmp = Path(tempfile.mkdtemp())
    missing = tmp / "no_such.json"
    data = synthesis_calc.load_synthesis_recipes(missing)
    assert data["ok"] is False
    assert "справочник синтеза недоступен" in data["error"]
    assert "резервная копия" in data["error"]
    assert data["recipes"] == {}

    broken = tmp / "broken.json"
    broken.write_text("{not json!!", encoding="utf-8")
    data = synthesis_calc.load_synthesis_recipes(broken)
    assert data["ok"] is False
    assert "справочник синтеза недоступен" in data["error"]

    wrong = tmp / "wrong.json"
    wrong.write_text(json.dumps({"recipes": {"no": 1}}), encoding="utf-8")
    data = synthesis_calc.load_synthesis_recipes(wrong)
    assert data["ok"] is False
    assert "справочник синтеза недоступен" in data["error"]


def test_recipe_key_module_recipes():
    # модульные рецепты по проверенным grp (am/ls/ch/hs/csl)
    assert synthesis_calc.recipe_key_for_module(
        _info("am", "Int_Repairer_Size3_Class3", 3600, "internal")) == "afm_refill"
    assert synthesis_calc.recipe_key_for_module(
        _info("ls", "Int_LifeSupport_Size6_Class3", None, "internal")) == "life_support"
    # ch/hs/csl — hardpoint, но НЕ оружие: модульные рецепты, не боеприпасы
    assert synthesis_calc.recipe_key_for_module(
        _info("ch", "Hpt_ChaffLauncher_Tiny", 10)) == "chaff"
    assert synthesis_calc.recipe_key_for_module(
        _info("hs", "Hpt_HeatSinkLauncher_Turret_Tiny", 3)) == "heat_sink"
    assert synthesis_calc.recipe_key_for_module(
        _info("csl", "Hpt_CausticSinkLauncher_Turret_Tiny", 5)) == "caustic_sinks"
    # Guardian Plasma Charger: target «for a single module», но оружие с ammo
    assert synthesis_calc.recipe_key_for_module(
        _info("gpc", "Hpt_Guardian_PlasmaLauncher_Fixed_Small", 200)) == \
        "guardian_plasma_charger_munitions"


def test_recipe_key_weapon_recipes_point_checks():
    cases = [
        (("mc", "Hpt_MultiCannon_Fixed_Small", 2100), "small_calibre_munitions"),
        (("advmc", "Hpt_MultiCannon_Fixed_Small_Advanced", 2100),
         "configurable_small_calibre_munitions"),
        (("axmc", "Hpt_ATMultiCannon_Fixed_Medium", 2100), "ax_small_calibre_munitions"),
        (("axmce", "Hpt_ATMultiCannon_Gimbal_Large", 2100), "ax_small_calibre_munitions"),
        (("c", "Hpt_Cannon_Fixed_Small", 120), "large_calibre_munitions"),
        (("fc", "Hpt_Slugshot_Fixed_Small", 180), "large_calibre_munitions"),
        (("rg", "Hpt_Railgun_Fixed_Small", 80), "high_velocity_munitions"),
        (("pa", "Hpt_PlasmaAccelerator_Fixed_Large", 100), "plasma_munitions"),
        (("pa", "Hpt_PlasmaAccelerator_Fixed_Large_Advanced", 300), "plasma_munitions"),
        (("ggc", "Hpt_Guardian_GaussCannon_Fixed_Small", 80),
         "guardian_gauss_cannon_munitions"),
        (("gsc", "Hpt_Guardian_ShardCannon_Fixed_Small", 180),
         "guardian_shard_cannon_munitions"),
        (("rfl", "Hpt_FlakMortar_Fixed_Medium", 32), "ax_remote_flak_munitions"),
        (("tbrfl", "Hpt_FlechetteLauncher_Fixed_Medium", 72),
         "flechette_launcher_munitions"),
        (("tbsc", "Hpt_PlasmaShockCannon_Fixed_Small", 880), "shock_cannon_munitions"),
        (("scl", "Hpt_Mining_SeismChrgWarhd_Fixed_Medium", 72),
         "seismic_charge_munitions"),
        (("sdm", "Hpt_Mining_SubSurfDispMisle_Fixed_Medium", 96),
         "sub_surface_displacement_munitions"),
        (("tbem", "Hpt_CausticMissile_Fixed_Medium", 64), "enzyme_missile_munitions"),
        (("mr", "Hpt_DumbfireMissileRack_Fixed_Small", 16), "explosives_munitions"),
        (("nl", "Hpt_MineLauncher_Fixed_Small", 36), "explosives_munitions"),
        (("tp", "Hpt_AdvancedTorpPylon_Fixed_Small", 1), "explosives_munitions"),
        (("amr", "Hpt_DumbfireMissileRack_Fixed_Small_Advanced", 64),
         "configurable_explosive_munitions"),
        (("axmr", "Hpt_ATDumbfireMissile_Fixed_Medium", 64), "ax_explosive_munitions"),
    ]
    for (grp, symbol, ammo), expected in cases:
        got = synthesis_calc.recipe_key_for_module(_info(grp, symbol, ammo))
        assert got == expected, "%s %s: %r != %r" % (grp, symbol, got, expected)


def test_priority_specific_over_generic():
    # Правило (docstring модуля): специфичный AX/Advanced-рецепт важнее общего
    # «Missile and Mine». AX-ракетница получает ТОЛЬКО ax_explosive_munitions.
    ax = synthesis_calc.recipe_key_for_module(
        _info("axmr", "Hpt_ATDumbfireMissile_Fixed_Medium", 64))
    assert ax == "ax_explosive_munitions"
    assert ax != "explosives_munitions"
    adv = synthesis_calc.recipe_key_for_module(
        _info("advmc", "Hpt_MultiCannon_Fixed_Small_Advanced", 2100))
    assert adv == "configurable_small_calibre_munitions"
    assert adv != "small_calibre_munitions"
    # обычный Missile Rack получает общий рецепт
    assert synthesis_calc.recipe_key_for_module(
        _info("mr", "Hpt_DumbfireMissileRack_Fixed_Small", 16)) == "explosives_munitions"


def test_energy_weapons_never_get_ammunition():
    for grp, symbol in (("bl", "Hpt_BeamLaser_Fixed_Small"),
                        ("pl", "Hpt_PulseLaser_Fixed_Small"),
                        ("ul", "Hpt_PulseLaserBurst_Fixed_Small")):
        assert synthesis_calc.recipe_key_for_module(_info(grp, symbol, None)) is None
    # жёсткая защита: любой grp с ammo=None/0 не получает «single weapon» рецепт
    for grp in ("mc", "c", "rg", "mr", "amr", "axmr", "tp"):
        assert synthesis_calc.recipe_key_for_module(
            _info(grp, "Hpt_Dummy", None)) is None
        assert synthesis_calc.recipe_key_for_module(
            _info(grp, "Hpt_Dummy", 0)) is None


def test_sdm_extraction_missile_is_explicit_exception():
    # Hpt_Human_Extraction (Extraction Missile, ammo=96) — осознанное исключение
    assert synthesis_calc.recipe_key_for_module(
        _info("sdm", "Hpt_Human_Extraction_Fixed_Medium", 96)) is None


def test_db_invariant_no_weapon_recipe_for_ammo_none():
    if not ED_DB.exists():
        return  # БД на машине проверяющего может не быть — тест не блокирует
    con = sqlite3.connect(ED_DB.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT symbol, grp, extra_json FROM modules "
            "WHERE category='hardpoint'").fetchall()
    finally:
        con.close()
    recipes = synthesis_calc.load_synthesis_recipes()["recipes"]
    violations = []
    for symbol, grp, ex_j in rows:
        try:
            ammo = (json.loads(ex_j or "{}") or {}).get("ammo")
        except (ValueError, TypeError):
            ammo = None
        info = {"grp": grp, "symbol": symbol, "category": "hardpoint",
                "ammo": ammo}
        key = synthesis_calc.recipe_key_for_module(info, db_path=ED_DB)
        if key:
            target = str((recipes.get(key) or {}).get("target") or "")
            if synthesis_calc.target_scope(target) == "weapon":
                ok_ammo = isinstance(ammo, (int, float)) \
                    and not isinstance(ammo, bool) and ammo > 0
                if not ok_ammo:
                    violations.append((symbol, grp, ammo, key))
    assert not violations, \
        "модулям с ammo=None/0 приписан боеприпасный рецепт: %r" % violations[:10]


def test_db_unmapped_ammo_exceptions_are_known():
    if not ED_DB.exists():
        return
    con = sqlite3.connect(ED_DB.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT symbol, grp, extra_json FROM modules "
            "WHERE category='hardpoint'").fetchall()
    finally:
        con.close()
    unmapped = set()
    for symbol, grp, ex_j in rows:
        try:
            ammo = (json.loads(ex_j or "{}") or {}).get("ammo")
        except (ValueError, TypeError):
            ammo = None
        info = {"grp": grp, "symbol": symbol, "category": "hardpoint",
                "ammo": ammo}
        if synthesis_calc.recipe_key_for_module(info, db_path=ED_DB) is None:
            if isinstance(ammo, (int, float)) and not isinstance(ammo, bool) \
                    and ammo > 0:
                unmapped.add(grp)
    # Осознанные исключения (docstring модуля): Point Defence, Guardian
    # Nanite Torpedo Pylon, Extraction Missile (sdm/Hpt_Human_Extraction_*).
    assert unmapped == {"po", "ntp", "sdm"}


def _snap(counts, unmatched=None):
    return {"available": True, "counts_by_canonical_name": dict(counts),
            "unmatched": list(unmatched or []), "timestamp": None}


def test_plan_totals_repeats_and_notes():
    p1 = synthesis_calc.synthesis_plan_for("small_calibre_munitions", "Basic", 1)
    assert p1["ingredients_total"] == {"Iron": 2, "Nickel": 1, "Sulphur": 2}
    assert p1["available_variant"] is True
    p4 = synthesis_calc.synthesis_plan_for("small_calibre_munitions", "Basic", 4)
    assert p4["ingredients_total"] == {"Iron": 8, "Nickel": 4, "Sulphur": 8}
    joined = " ".join(p4["notes"])
    assert ("отдельно" in joined) or ("каждый" in joined)
    for bad in (0, -1, True, 1.5, "2"):
        try:
            synthesis_calc.synthesis_plan_for("small_calibre_munitions", "Basic", bad)
        except ValueError:
            pass
        else:
            raise AssertionError("repeats=%r должен давать ValueError" % (bad,))


def test_plan_unavailable_variant_is_honest():
    p = synthesis_calc.synthesis_plan_for("life_support", "Premium")
    assert p["available_variant"] is False
    assert p["ingredients_per_single"] == []
    assert "недоступен" in p["variant_note"]
    assert p["shortage"] is None
    assert p["bonus_text"] == "вариант недоступен"  # bonuses['Premium'] == 'N/A'
    pb = synthesis_calc.synthesis_plan_for("life_support", "Basic")
    assert pb["bonus_text"] == "без дополнительного бонуса (только пополнение)"


def test_damage_boost_note_excludes_from_dps():
    p = synthesis_calc.synthesis_plan_for("ax_explosive_munitions", "Standard")
    assert "Damage Boost" in p["bonus_text"]
    joined = " ".join(p["notes"])
    assert "DPS" in joined and "НЕ включён" in joined


def test_shortage_statuses_via_canary_snapshot():
    enough = _snap({"Iron": 50, "Nickel": 50, "Sulphur": 50})
    p = synthesis_calc.synthesis_plan_for("small_calibre_munitions", "Basic", 1,
                                          materials_snapshot=enough)
    assert p["shortage"]["status"] == "ok"
    assert p["shortage"]["missing"] is None

    little = _snap({"Iron": 1, "Nickel": 50, "Sulphur": 50})
    p = synthesis_calc.synthesis_plan_for("small_calibre_munitions", "Basic", 1,
                                          materials_snapshot=little)
    assert p["shortage"]["status"] == "shortage"
    assert p["shortage"]["missing"]["Iron"] == 1

    p = synthesis_calc.synthesis_plan_for("small_calibre_munitions", "Basic", 1,
                                          materials_snapshot=None)
    assert p["shortage"]["status"] == "unknown"
    assert p["shortage"]["missing"] is None

    # непустой unmatched — защита от ложного дефицита: честно 'unknown'
    dirty = _snap({"Iron": 99, "Nickel": 99, "Sulphur": 99},
                  unmatched=[{"name": "SomeToken", "count": 3}])
    p = synthesis_calc.synthesis_plan_for("small_calibre_munitions", "Basic", 1,
                                          materials_snapshot=dirty)
    assert p["shortage"]["status"] == "unknown"
    assert p["shortage"]["missing"] is None

    # Thargoid-материалы без токена: caustic_sinks + unmatched -> 'unknown'
    th = _snap({}, unmatched=[{"name": "Caustic_Shard_Token", "count": 4}])
    p = synthesis_calc.synthesis_plan_for("caustic_sinks", "Basic", 1,
                                          materials_snapshot=th)
    assert p["shortage"]["status"] == "unknown"
    joined = " ".join(p["notes"])
    assert "токен" in joined and "Caustic Shard" in joined


def test_fsd_and_limpets_notes():
    p = synthesis_calc.synthesis_plan_for("fsd_injection", "Basic")
    joined = " ".join(p["notes"])
    assert "следующий гиперпрыжок" in joined
    assert "FSD Boost" in joined
    p = synthesis_calc.synthesis_plan_for("limpets", "Basic")
    joined = " ".join(p["notes"])
    assert "уточните в игре" in joined
    assert p["ingredients_total"] == {"Iron": 10, "Nickel": 10}


def test_all_refit_bonuses_summary():
    items = synthesis_calc.all_refit_bonuses_summary(REAL_JSON)
    keys = {i["recipe_key"] for i in items}
    assert {"fsd_injection", "limpets", "srv_ammo_restock", "srv_refuel",
            "srv_repair", "life_support"} <= keys
    for item in items:
        assert set(item["bonuses"]) == {"Basic", "Standard", "Premium"}
        assert item["note"]


def test_no_network_and_unknown_recipe():
    src = (ROOT / "app" / "synthesis_calc.py").read_text(encoding="utf-8")
    for bad in ("urllib", "requests", "http.client", "socket"):
        assert bad not in src
    try:
        synthesis_calc.synthesis_plan_for("no_such_recipe")
    except ValueError as exc:
        assert "не найден" in str(exc)
    else:
        raise AssertionError("неизвестный рецепт должен давать ValueError")


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("ok:", t.__name__)
    print("SYNTHESIS CALC: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())
