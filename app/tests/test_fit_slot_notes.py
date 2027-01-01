"""Тесты app/fit_slot_notes.py (W3-J2, DOD п.3 файла WAVE-3.md §1.2).

Изоляция (стиль test_fit_cost.py): ED_TRADER_USER_DATA/ED_JOURNAL_DIR —
временные папки ДО импортов приложения; реальная knowledge/ed.db читается
только mode=ro, тесты, зависящие от неё, пропускаются при её отсутствии;
позиции фита собираются в формате fit_engine.build_fit («positions») по
фактическим строкам ed.db (symbol/name/grp сверены SQL-чтением 02.01.2027:
Hpt_MultiCannon_Fixed_Small/'Multi-Cannon'/mc; Hpt_XenoScannerMk2_Basic_Tiny/
'Enhanced Xeno Scanner'/xs; Hpt_BasicMissileRack_Fixed_Medium/'Drag Seeker'/mr
с preEngineered G1 gradeChangeable=True special_drag_munitions;
Hpt_BeamLaser_Fixed_Small/'Beam Laser'/bl ammo=None;
Int_Hyperdrive_Size6_Class3/'Frame Shift Drive'/fsd). Сеть не используется.
Запуск: python _scratch/night-fit-tools/run_target_tests.py
app/tests/test_fit_slot_notes.py"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="ed_fit_notes_tests_")
os.environ.setdefault("ED_TRADER_USER_DATA", str(Path(_TMP) / "userdata"))
os.environ.setdefault("ED_JOURNAL_DIR", str(Path(_TMP) / "journal"))

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import engineering_calc, engineering_lookup, fit_slot_notes  # noqa: E402
from app.tooltip_utils import normalize_tooltip  # noqa: E402

ED_DB = ROOT / "knowledge" / "ed.db"


def _db_position(symbol: str, name: str | None = None, kind: str = "hardpoint") -> dict:
    """Минимальная позиция фита в формате build_fit по строке реальной БД."""
    con = sqlite3.connect(ED_DB.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        if name:
            row = con.execute(
                "SELECT category, grp, symbol, name FROM modules "
                "WHERE symbol=? AND name=? LIMIT 1", (symbol, name)).fetchone()
        else:
            row = con.execute(
                "SELECT category, grp, symbol, name FROM modules "
                "WHERE symbol=? LIMIT 1", (symbol,)).fetchone()
    finally:
        con.close()
    assert row is not None, "символ %r не найден в ed.db" % symbol
    cat, grp, sym, mod_name = row
    return {
        "key": "t1", "label": "Тестовая позиция", "kind": kind, "grp": grp,
        "fitted": True,
        "module": {"category": cat, "grp": grp, "symbol": sym, "name": mod_name,
                   "cls": 2, "rating": "F", "extra": {}},
        "symbol": sym, "cls": 2, "rating": "F",
    }


def test_multicannon_engineering_note():
    if not ED_DB.exists():
        return
    pos = _db_position("Hpt_MultiCannon_Fixed_Small", "Multi-Cannon")
    note = fit_slot_notes.slot_engineering_note(pos)
    assert note["can_engineer"] is True
    assert note["blueprints_count"] >= 1
    assert isinstance(note["max_grade"], int) and note["max_grade"] > 0
    assert note["suggested_mod_name"]
    assert note["blueprint_titles"]
    assert note["is_preengineered"] is False
    assert note["short_label"].startswith("Инженерия: да")


def test_module_without_blueprints_is_false():
    if not ED_DB.exists():
        return
    pos = _db_position("Hpt_XenoScannerMk2_Basic_Tiny", "Enhanced Xeno Scanner")
    # сверка через саму blueprint_matches_module (DOD: не гадать):
    dataset = engineering_lookup.load_dataset()
    aliases = engineering_calc._merged_aliases(dataset.get("meta") or {})
    module = pos["module"]
    expected = [bp for bp in dataset["blueprints"]
                if "ship_bulkheads" not in (bp.get("eddb_groups") or [])
                and engineering_calc.blueprint_matches_module(bp, module, aliases)]
    note = fit_slot_notes.slot_engineering_note(pos)
    assert note["can_engineer"] == (len(expected) > 0)
    assert note["blueprints_count"] == len(expected)
    # фактический замер 02.01.2027 для этого символа — 0 чертежей
    assert note["can_engineer"] is False
    assert "нет" in note["short_label"]
    assert note["suggested_mod_name"] is None


def test_preengineered_merc_module():
    if not ED_DB.exists():
        return
    pos = _db_position("Hpt_BasicMissileRack_Fixed_Medium", "Drag Seeker")
    note = fit_slot_notes.slot_engineering_note(pos)
    assert note["is_preengineered"] is True
    # значения — из фактического JSON preEngineered этой строки ed.db
    assert note["reengineerable"] is False
    assert note["grade_changeable"] is True
    assert note["grade"] == 1
    assert note["experimental_effects"] == ["special_drag_munitions"]
    assert note["experimental_effect_labels"]
    assert "special_drag_munitions" in note["experimental_effect_labels"][0]
    assert note["short_label"].startswith("Преинженерный (PreEng)")


def test_combined_tooltip_lines():
    if not ED_DB.exists():
        return
    pos = _db_position("Hpt_BasicMissileRack_Fixed_Medium", "Drag Seeker")
    lines = fit_slot_notes.combined_slot_tooltip_addendum(pos)
    assert 2 <= len(lines) <= 4
    joined = "\n".join(lines)
    assert ".py" not in joined and ".md" not in joined
    assert all(len(line) <= 120 for line in lines)
    normalized = normalize_tooltip(joined)
    assert normalized.strip()
    assert len(normalized.splitlines()) >= 2


def test_slot_synthesis_note_contracts():
    if not ED_DB.exists():
        return
    # луч: has_synthesis=False, без утверждений о боеприпасах
    pos_bl = _db_position("Hpt_BeamLaser_Fixed_Small", "Beam Laser")
    note_bl = fit_slot_notes.slot_synthesis_note(pos_bl)
    assert note_bl["has_synthesis"] is False
    assert note_bl["recipe_key"] is None
    assert "не предусмотрен" in note_bl["short_label"]
    assert "патрон" not in note_bl["short_label"].lower()

    # мультикэннон: рецепт боеприпасов одного ствола
    pos_mc = _db_position("Hpt_MultiCannon_Fixed_Small", "Multi-Cannon")
    note_mc = fit_slot_notes.slot_synthesis_note(pos_mc)
    assert note_mc["has_synthesis"] is True
    assert note_mc["recipe_key"] == "small_calibre_munitions"
    assert "одного ствола" in note_mc["target_text"]
    assert note_mc["variants_available"] == ["Basic", "Standard", "Premium"]
    assert note_mc["bonus_summary"] and "Damage Boost" in note_mc["bonus_summary"]
    assert "DPS" in note_mc["bonus_summary"]

    # FSD: флаг судового буста, а не рецепт слота
    pos_fsd = _db_position("Int_Hyperdrive_Size6_Class3", "Frame Shift Drive",
                           kind="core")
    note_fsd = fit_slot_notes.slot_synthesis_note(pos_fsd)
    assert note_fsd["has_synthesis"] is False
    assert note_fsd["ship_wide_boost_available"] is True
    assert "FSD Injection" in note_fsd["short_label"]


def test_no_network():
    src = (ROOT / "app" / "fit_slot_notes.py").read_text(encoding="utf-8")
    for bad in ("urllib", "requests", "http.client", "socket"):
        assert bad not in src


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("ok:", t.__name__)
    print("FIT SLOT NOTES: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())
