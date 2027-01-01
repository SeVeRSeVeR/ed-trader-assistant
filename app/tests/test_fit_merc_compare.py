"""Тесты app/fit_merc_compare.py (заказ W5-J1, night-fit 2027-01-02).

Изоляция (стиль test_fit_slot_notes.py): ED_TRADER_USER_DATA/ED_JOURNAL_DIR —
временные папки ДО импортов приложения; реальная knowledge/ed.db читается
только mode=ro, тесты, зависящие от неё, пропускаются при её отсутствии.
Сеть не используется (модуль чистый: без Qt и без сети — проверяется
импортом). Позиции фита — в формате fit_engine.build_fit («positions»).

Фактические данные ed.db (сверены SQL-чтением 02.01.2027):
- Int_PowerDistributor_Size6_Class5: базовая строка 'Power Distributor'
  (cost 3475688) И Merc-строка 'Support Focused' (preEngineered.
  availability=MercCoin, mercCoin=550) — дубль symbol;
- Int_ModuleReinforcement_Size5_Class2: 'Module Reinforcement Package'
  (cost 450000) + Merc 'Heavy Duty MRP' (mercCoin=450);
- Hpt_Cannon_Fixed_Huge: 'Cannon' (damage 82.1) + Merc 'Force Impact
  Cannon' (damage 83.1) — Merc лучше по DPS, CR-альтернатива обязательна.

Запуск: python _scratch/night-fit-tools/run_target_tests.py
app/tests/test_fit_merc_compare.py"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="ed_fit_merc_tests_")
os.environ.setdefault("ED_TRADER_USER_DATA", str(Path(_TMP) / "userdata"))
os.environ.setdefault("ED_JOURNAL_DIR", str(Path(_TMP) / "journal"))

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import cache_db, equipment_engine, fit_merc_compare  # noqa: E402

ED_DB = ROOT / "knowledge" / "ed.db"


def _db_position(symbol: str, name: str, kind: str = "internal") -> dict:
    """Минимальная позиция фита в формате build_fit по строке реальной БД
    (без extra — Merc-признак должен находиться через ed.db по symbol)."""
    return {"key": "k1", "label": "Тест", "kind": kind, "fitted": True,
            "symbol": symbol, "module": {"name": name, "symbol": symbol}}


def test_no_qt_and_no_network():
    # Модуль чистый: в исходнике нет импортов Qt/сети.
    src = (ROOT / "app" / "fit_merc_compare.py").read_text(encoding="utf-8")
    for bad in ("PySide6", "import requests", "urllib.request", "socket"):
        assert bad not in src, f"fit_merc_compare не должен импортировать {bad}"


def test_support_focused_pd_vs_base():
    """DOD п.1: Support Focused PD Size 6 — Merc-примечание с дельтой
    и CR-альтернативой (базовый Power Distributor, 3 475 688 CR)."""
    if not ED_DB.exists():
        return
    pos = _db_position("Int_PowerDistributor_Size6_Class5", "Support Focused")
    note = fit_merc_compare.merc_slot_note(pos)
    assert note["is_merc"] is True
    assert note["merc_coins"] == 550
    assert note["cr_alt"] is not None
    assert note["cr_alt"]["name"] == "Power Distributor"
    assert note["cr_alt"]["cost"] == 3475688
    # дельта масса/энергия равна базовой (строки ed.db совпадают)
    assert note["deltas"]["mass"] == 0.0
    assert note["deltas"]["power"] == 0.0
    assert note["verdict"] in ("even", "better", "worse", "mixed")
    # DOD п.2: CR-альтернатива в примечании ВСЕГДА
    assert "CR-альтернатива" in note["note_text"]
    assert "Power Distributor" in note["note_text"]
    assert len(note["short_label"]) <= 120


def test_duplicate_symbol_trap():
    """Ловушка дублей symbol: CR-альтернатива Heavy Duty MRP — базовая
    строка 'Module Reinforcement Package', а не Merc-строка того же symbol."""
    if not ED_DB.exists():
        return
    alt = fit_merc_compare.find_cr_alternative(
        "Int_ModuleReinforcement_Size5_Class2")
    assert alt is not None
    assert alt["name"] == "Module Reinforcement Package"
    assert alt["cost"] == 450000
    pos = _db_position("Int_ModuleReinforcement_Size5_Class2", "Heavy Duty MRP")
    note = fit_merc_compare.merc_slot_note(pos)
    assert note["is_merc"] is True
    assert note["merc_coins"] == 450
    assert note["cr_alt"]["name"] == "Module Reinforcement Package"


def test_weapon_merc_better_cr_alt_still_shown():
    """DOD п.2: Force Impact Cannon лучше базовой Cannon по DPS —
    CR-альтернатива всё равно выводится."""
    if not ED_DB.exists():
        return
    pos = _db_position("Hpt_Cannon_Fixed_Huge", "Force Impact Cannon",
                       kind="hardpoint")
    note = fit_merc_compare.merc_slot_note(pos)
    assert note["is_merc"] is True
    assert note["merc_coins"] == 850
    assert note["cr_alt"]["name"] == "Cannon"
    assert note["cr_alt"]["cost"] == 2700800
    assert note["deltas"]["dps"] is not None and note["deltas"]["dps"] > 0
    assert note["verdict"] == "better"
    assert "CR-альтернатива" in note["note_text"]
    assert "Cannon" in note["note_text"]


def test_non_merc_module_no_note():
    if not ED_DB.exists():
        return
    pos = _db_position("Hpt_BeamLaser_Fixed_Small", "Beam Laser",
                       kind="hardpoint")
    note = fit_merc_compare.merc_slot_note(pos)
    assert note["is_merc"] is False
    assert note["note_text"] is None
    assert note["cr_alt"] is None


def test_synth_merc_without_cr_alt_always_marked():
    """Merc-модуль с маркером в dict (без строки в ed.db): примечание
    всё равно содержит строку о CR-альтернативе (DOD п.2 — всегда)."""
    pos = {"key": "k", "label": "Слот", "kind": "internal", "fitted": True,
           "symbol": "Int_Synthetic_Merc_X",
           "module": {"name": "Synthetic Merc", "symbol": "Int_Synthetic_Merc_X",
                      "extra": {"mercCoin": 400,
                                "preEngineered": {"availability": "MercCoin"}}}}
    note = fit_merc_compare.merc_slot_note(pos, db_path="/nonexistent.db")
    assert note["is_merc"] is True
    assert note["merc_coins"] == 400
    assert note["cr_alt"] is None
    assert "CR-альтернатива" in note["note_text"]


def test_help_report_text():
    """DOD п.3: справка строится без сети — текст механики Operations +
    таблица сравнения по модулям фита."""
    positions = []
    if ED_DB.exists():
        positions.append(_db_position(
            "Int_PowerDistributor_Size6_Class5", "Support Focused"))
    positions.append({"key": "k2", "label": "Пусто", "kind": "internal",
                      "fitted": False, "symbol": None, "module": None})
    text = fit_merc_compare.merc_help_report(positions)
    assert "Operations" in text
    assert "четверг" in text
    assert "Merc Coin" in text
    assert "1000" in text  # кап ~1000/нед
    if ED_DB.exists():
        assert "Support Focused" in text
        assert "CR-альтернатива" in text or "Power Distributor" in text
    empty = fit_merc_compare.merc_help_report([])
    assert "нет" in empty.lower()


def test_plan_shopping_excludes_merc_symbol():
    """DOD п.4: план закупки за CR исключает Merc-символы, в т.ч. без цены
    станции, когда передан catalog_merc_by_symbol (правка equipment_engine
    НЕ требуется — тест-страж существующего поведения equipment_engine.py:
    1049-1056)."""
    pdb = Path(_TMP) / "plan_merc.db"
    cache_db.upsert_equipment_stations(pdb, [
        {"market_id": 1, "name": "MercHub", "system_name": "Anchor",
         "x": 0, "y": 0, "z": 0, "distance_ls": 100,
         "large_pads": 2, "outfitting_updated_at": "2026-12-27T10:00:00Z",
         "modules": [{"symbol": "Int_PowerDistributor_Size6_Class5",
                      "name": "Support Focused", "cls": 6, "rating": "A"}],
         "ships": []},
    ], "2026-12-27T12:00:00Z")
    positions = [{"pos_key": "pd6", "label": "PD #1",
                  "symbol": "Int_PowerDistributor_Size6_Class5", "cost": 0}]
    pl = equipment_engine.plan_shopping(
        positions, pdb, anchor_name="Anchor", anchor_xyz=(0.0, 0.0, 0.0),
        radius_ly=20, catalog_merc_by_symbol={
            "Int_PowerDistributor_Size6_Class5": 550})
    stop_syms = {it["symbol"].lower() for st in pl["stops"]
                 for it in st["items"]}
    assert "int_powerdistributor_size6_class5" not in stop_syms
    assert pl["positions_covered"] == 0
    assert {u["symbol"].lower() for u in pl["uncovered"]} == \
        {"int_powerdistributor_size6_class5"}
    # контроль без каталога Merc: символ без цены станции попадает в план
    # с price_kind='unknown' — поэтому window.py должен передавать
    # catalog_merc_by_symbol (правка ГЧ, ~строка 16580).
    pl2 = equipment_engine.plan_shopping(
        positions, pdb, anchor_name="Anchor", anchor_xyz=(0.0, 0.0, 0.0),
        radius_ly=20)
    items2 = [it for st in pl2["stops"] for it in st["items"]]
    assert len(items2) == 1 and items2[0]["price_kind"] == "unknown"


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    failures = []
    for t in tests:
        print("=== %s ===" % t.__name__)
        try:
            t()
        except AssertionError as e:
            failures.append(t.__name__)
            print("  FAIL: %s" % e)
            import traceback
            traceback.print_exc()
    if failures:
        print("RESULT: FAIL — %s" % "; ".join(failures))
        return 1
    print("RESULT: PASS — %d тестов" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())