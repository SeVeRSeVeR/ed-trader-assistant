"""Тесты app/loadout_fit.py (06B волна 3B, пункт P1 №2 «Мой корабль одним кликом»,
семантика (a)): Loadout журнала как basis фита — установленные модули становятся
позициями «Уже стоит» со статусами ВЫКЛЮЧЕН/повреждён; пресет не мутируется;
корабль журнала ≠ выбранный — честный mismatch; нет Loadout — ok=False.

Символы модулей — реальные из knowledge/ed.db (таблица modules, чтение mode=ro);
журнал — временные каталоги tmp (реальный журнал игрока НЕ читается; настройки
и data/sync_state.json не трогаются — все каталоги и пути передаются явно).

Запуск: из корня `python -m pytest app/tests/test_loadout_fit.py -q`
или `python app/tests/test_loadout_fit.py` (run_all.py)."""
from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import fit_engine, loadout_fit  # noqa: E402

# Реальные символы ed.db (проверено запросом к modules на 2026-12-28):
# Prospector Size1 Class5 — то, что pc1 пресета laser_mining реально ставит;
# Shield Generator Size2 Class1 — то, что sg1 реально ставит для Hauler;
# Mining Laser Fixed Small — единственный хардпоинт Hauler (ml1).
PROSPECTOR = "Int_DroneControl_Prospector_Size1_Class5"
SHIELD = "Int_ShieldGenerator_Size2_Class1"
LASER = "Hpt_MiningLaser_Fixed_Small"
HULL_REINFORCEMENT = "Int_HullReinforcement_Size1_Class1"  # grp 'hr' — вне пресета
CARGO_RACK = "Int_CargoRack_Size3_Class1"                  # filler не занят
POWER_PLANT = "Int_Powerplant_Size2_Class1"                # standard — вне фита
UNKNOWN = "int_test_unknown_module"                        # нет в ed.db


def _write_journal(dir_path: Path, modules: list, ship: str = "hauler",
                   ship_name: str = "Test Hauler") -> None:
    ev = {"timestamp": "2026-12-28T20:00:00Z", "event": "Loadout",
          "Ship": ship, "Modules": modules}
    if ship_name:
        ev["ShipName"] = ship_name
    (dir_path / "Journal.2026-12-28T200000.01.log").write_text(
        json.dumps(ev, ensure_ascii=False) + "\n", encoding="utf-8")


def _fixture_modules() -> list:
    """Установленные модули: 3 совпадут с раскладкой (один ВЫКЛЮЧЕН, один
    повреждён), плюс модуль вне пресета, трюм filler-размера, стандартный
    модуль и заведомо неизвестный символ."""
    return [
        {"Item": PROSPECTOR, "On": False, "Health": 1.0},
        {"Item": SHIELD, "On": True, "Health": 0.6},
        {"Item": LASER, "On": True, "Health": 1.0},
        {"Item": HULL_REINFORCEMENT, "On": True, "Health": 1.0},
        {"Item": CARGO_RACK, "On": True, "Health": 1.0},
        {"Item": POWER_PLANT, "On": True, "Health": 1.0},
        {"Item": UNKNOWN, "On": True, "Health": 1.0},
    ]


def _run(tmp_modules=None, **kw):
    with tempfile.TemporaryDirectory(prefix="ed_loadout_fit_") as td:
        d = Path(td)
        _write_journal(d, _fixture_modules() if tmp_modules is None else tmp_modules,
                       **{k: v for k, v in kw.items() if k in ("ship", "ship_name")})
        return loadout_fit.build_loadout_basis(journal_dir=d, **kw)


def _row(r, symbol):
    for b in r["basis_rows"]:
        if b["symbol"] == symbol.lower():
            return b
    return None


def _mm(r, symbol):
    for m in r["mismatches"]:
        if m["kind"] == "module" and m["symbol"] == symbol.lower():
            return m
    return None


def test_no_loadout_event_ok_false():
    # пустой каталог журнала -> честное сообщение, без исключений
    with tempfile.TemporaryDirectory() as td:
        r = loadout_fit.build_loadout_basis(journal_dir=td)
    assert r["ok"] is False
    assert r["message"] == loadout_fit.NO_LOADOUT_MESSAGE == "Loadout не найден в журнале игры"
    assert r["basis_rows"] == [] and r["summary"] is None
    # журнал есть, но события Loadout в нём нет (только Other)
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "Journal.2026-12-28T200000.01.log").write_text(
            json.dumps({"timestamp": "2026-12-28T20:00:00Z", "event": "FSDJump",
                        "StarSystem": "Sol"}) + "\n", encoding="utf-8")
        r2 = loadout_fit.build_loadout_basis(journal_dir=d)
    assert r2["ok"] is False and r2["message"] == loadout_fit.NO_LOADOUT_MESSAGE


def test_loadout_without_ship_field_ok_false():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "Journal.2026-12-28T200000.01.log").write_text(json.dumps(
            {"timestamp": "2026-12-28T20:00:00Z", "event": "Loadout",
             "Modules": [{"Item": LASER}]} , ensure_ascii=False) + "\n",
            encoding="utf-8")
        r = loadout_fit.build_loadout_basis(journal_dir=d)
    assert r["ok"] is False
    assert "Ship" in r["message"]


def test_unknown_preset_ok_false():
    r = _run(preset_key="no_such_preset")
    assert r["ok"] is False and "неизвестный пресет" in r["message"]


def test_basis_is_installed_with_statuses():
    r = _run()
    assert r["ok"] is True
    assert r["ship_symbol"] == "hauler"
    assert r["ship_name"] == "Hauler"
    assert r["installed_total"] == 7
    # basis = установленные: 3 совпавших позиции «Уже стоит»
    assert len(r["basis_rows"]) == 3
    pros = _row(r, PROSPECTOR)
    shield = _row(r, SHIELD)
    laser = _row(r, LASER)
    assert pros is not None and shield is not None and laser is not None
    # статусы ВЫКЛЮЧЕН/повреждён из журнала сохраняются (семантика (a))
    assert pros["status"] == "Уже стоит (ВЫКЛЮЧЕН)"
    assert pros["on"] is False
    assert shield["status"] == "Уже стоит (повреждён 40%)"
    assert shield["health"] == 0.6
    assert laser["status"] == "Уже стоит"
    # у каждой basis-строки есть подпись позиции и слот раскладки
    assert all(b["position"] and b["slot_label"] and b["name"] for b in r["basis_rows"])
    # сводка «X из Y позиций уже стоит» согласована с числами
    m = re.match(r"^(\d+) из (\d+) позиций уже стоит$", r["summary"])
    assert m and int(m.group(1)) == len(r["basis_rows"]) == 3
    assert int(m.group(2)) == r["positions_total"] > 3


def test_preset_not_modified():
    before = json.dumps(fit_engine.PRESETS, sort_keys=True, ensure_ascii=False)
    ids_before = {k: id(v) for k, v in fit_engine.PRESETS.items()}
    r = _run()
    assert r["ok"] is True
    after = json.dumps(fit_engine.PRESETS, sort_keys=True, ensure_ascii=False)
    assert before == after
    assert all(id(fit_engine.PRESETS[k]) == ids_before[k] for k in ids_before)


def test_mismatches_honest_list():
    r = _run()
    # модуль вне пресета — честная причина
    hr = _mm(r, HULL_REINFORCEMENT)
    assert hr is not None and "отсутствует в пресете" in hr["reason"]
    # неизвестный символ — не выдумываем имя, честно «нет в локальном каталоге»
    unk = _mm(r, UNKNOWN)
    assert unk is not None and unk["name"] == UNKNOWN
    assert "нет в локальном каталоге" in unk["reason"]
    # трюм размера 3: filler занял размер 1 — раскладка не совпала (честно)
    cr = _mm(r, CARGO_RACK)
    assert cr is not None and "раскладка не заняла" in cr["reason"]
    # стандартный модуль корабля в mismatches НЕ дублируется, но считается честно
    assert _mm(r, POWER_PLANT) is None
    std_warn = [w for w in r["warnings"] if "standard" in w]
    assert std_warn and "1 шт." in std_warn[0]
    # basis-символы не дублируются в mismatches
    assert all(_mm(r, b["symbol"]) is None for b in r["basis_rows"])


def test_duplicate_modules_counted_per_item():
    # один и тот же модуль 3 раза: 1 позиция «Уже стоит», остаток 2 — с ×2
    mods = [{"Item": PROSPECTOR, "On": True, "Health": 1.0}] * 3
    r = _run(tmp_modules=mods)
    assert r["ok"] is True and r["installed_total"] == 3
    assert sum(1 for b in r["basis_rows"] if b["symbol"] == PROSPECTOR.lower()) == 1
    mm = _mm(r, PROSPECTOR)
    assert mm is not None and mm["reason"].endswith("×2")


def test_journal_ship_differs_from_selected_combo():
    # корабль журнала (hauler) ≠ выбранный в комбо (python) — честно в mismatches
    r = _run(ship_symbol="python")
    assert r["ok"] is True
    assert r["ship_symbol"] == "hauler"  # basis ВСЕГДА по кораблю журнала
    ship_mm = [m for m in r["mismatches"] if m["kind"] == "ship"]
    assert len(ship_mm) == 1
    assert ship_mm[0]["symbol"] == "python" and ship_mm[0]["name"] == "Python"
    assert "другой корабль" in ship_mm[0]["reason"] and "Hauler" in ship_mm[0]["reason"]
    assert any("отличается" in w for w in r["warnings"])
    # basis при этом построен по кораблю журнала (установленные остались basis)
    assert len(r["basis_rows"]) == 3
    # совпадающий комбо-корабль mismatch НЕ даёт
    r_same = _run(ship_symbol="hauler")
    assert not [m for m in r_same["mismatches"] if m["kind"] == "ship"]


def test_last_loadout_event_wins():
    # в журнале два Loadout — basis по ПОСЛЕДНЕМУ (другой корабль)
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "Journal.2026-12-28T200000.01.log").write_text("\n".join([
            json.dumps({"timestamp": "2026-12-28T20:00:00Z", "event": "Loadout",
                        "Ship": "python", "ShipName": "Old", "Modules": []}),
            json.dumps({"timestamp": "2026-12-28T20:05:00Z", "event": "Loadout",
                        "Ship": "adder", "ShipName": "New",
                        "Modules": [{"Item": LASER, "On": True, "Health": 1.0}]}),
        ]), encoding="utf-8")
        r = loadout_fit.build_loadout_basis(journal_dir=d)
    assert r["ok"] is True and r["ship_symbol"] == "adder"


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("ok:", t.__name__)
    print("LOADOUT FIT: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())