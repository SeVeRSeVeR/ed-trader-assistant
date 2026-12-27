"""Тесты расширения app/jump_range.py — laden-вариант + SCO-маркер
(06B волна 2A, пункт 5).

Изоляция: ed.db — временная SQLite-копия минимальной схемы ships (моки
cargo_max_t/native_sco_optimised), Cargo.json и журнал — временный каталог.
Данные coriolis (data/) читаются настоящие (как test_jump_range.py), только
чтение. Проверяется: laden < пустой при том же FSD; SCO-маркер ТОЛЬКО по
флагу ed.db (без расчётной модели); возраст Cargo.json в тексте; при
отсутствии Cargo.json — только пустой вариант.

Запуск: из корня `python -m pytest app/tests/test_jump_range_laden.py -q`
или `python app/tests/test_jump_range_laden.py` (run_all.py)."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.jump_range import (SCO_MARKER_TEXT, compute_laden_jump_range,  # noqa: E402
                            ship_edb_info)


def _tmp_db(rows) -> Path:
    """Временная ed.db-копия: минимальная схема таблицы ships."""
    fd, name = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    path = Path(name)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE ships (id TEXT, journal_symbol TEXT, "
                "cargo_max_t INTEGER, fuel_tank_t REAL, "
                "native_sco_optimised INTEGER)")
    con.executemany("INSERT INTO ships VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return path


def _cargo_json(dirpath: Path, count, ts=None) -> None:
    ts = ts or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    inv = [{"Name": "Gold", "Name_Localised": "Золото", "Count": count}] \
        if count > 0 else []
    (dirpath / "Cargo.json").write_text(
        '{"timestamp": "%s", "Count": %d, "Inventory": %s}'
        % (ts, count, json.dumps(inv)), encoding="utf-8")


# --- груз из Cargo.json: laden < пустой при том же FSD -----------------------

def test_laden_less_than_empty_with_cargo_json():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        _cargo_json(d, 20)
        r = compute_laden_jump_range("adder", journal_dir=d,
                                     db_path=d / "нет.db")
        assert r.empty is not None and r.laden is not None
        assert r.laden.jump_range_ly < r.empty.jump_range_ly
        assert abs(r.laden.mass_t - (r.empty.mass_t + 20.0)) < 1e-9
        assert r.cargo_t == 20.0 and r.cargo_source == "cargo_json"
        # возраст Cargo.json показывается
        assert r.cargo_age_text and "Cargo.json" in r.cargo_age_text
        assert r.cargo_age_hours is not None and r.cargo_age_hours < 1.0
        assert any("Cargo.json" in w for w in r.laden.warnings)
        # масса laden — оценка (internal-модули пустого корабля не учтены)
        assert r.empty.mass_is_estimate and r.laden.mass_is_estimate


def test_no_cargo_json_only_empty():
    with tempfile.TemporaryDirectory() as td:
        r = compute_laden_jump_range("adder", journal_dir=Path(td),
                                     db_path=Path(td) / "нет.db")
        assert r.empty is not None
        assert r.laden is None
        assert r.cargo_t is None and r.cargo_source is None
        assert r.cargo_age_text is None


def test_empty_cargo_json_uses_max_from_edb():
    rows = [("adder", "Adder", 30, 8.0, 0)]
    db = _tmp_db(rows)
    try:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _cargo_json(d, 0)  # Cargo.json есть, трюм пуст
            r = compute_laden_jump_range("adder", journal_dir=d, db_path=db)
            assert r.laden is not None
            assert r.cargo_source == "cargo_max" and r.cargo_t == 30.0
            assert r.laden.jump_range_ly < r.empty.jump_range_ly
            assert any("МАКСИМАЛЬНОМУ грузу" in w for w in r.warnings)
    finally:
        db.unlink(missing_ok=True)


def test_user_cargo_override():
    with tempfile.TemporaryDirectory() as td:
        r = compute_laden_jump_range("adder", journal_dir=Path(td),
                                     cargo_t=15.0,
                                     db_path=Path(td) / "нет.db")
        assert r.cargo_source == "user" and r.cargo_t == 15.0
        assert r.laden is not None \
            and r.laden.jump_range_ly < r.empty.jump_range_ly
        # без Cargo.json возраст не показывается (честно)
        assert r.cargo_age_text is None


def test_user_cargo_zero_rejected():
    from app.jump_range import JumpRangeError
    with tempfile.TemporaryDirectory() as td:
        try:
            compute_laden_jump_range("adder", cargo_t=0, journal_dir=Path(td))
        except JumpRangeError:
            return
    raise AssertionError("ожидался JumpRangeError для cargo_t=0")


# --- SCO: ТОЛЬКО маркер по флагу ed.db ---------------------------------------

def test_sco_marker_by_edb_flag():
    rows = [("cobramkv", "CobraMkV", 110, 16.0, 1),
            ("adder", "Adder", 30, 8.0, 0)]
    db = _tmp_db(rows)
    try:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            # SCO-корабль: маркер есть
            r = compute_laden_jump_range("Cobra Mk V", journal_dir=d,
                                         db_path=db)
            assert r.sco_optimised is True
            assert r.sco_marker == SCO_MARKER_TEXT == "FSD SCO-оптимизирован"
            # НЕ-SCO корабль: маркера нет
            r2 = compute_laden_jump_range("adder", journal_dir=d, db_path=db)
            assert r2.sco_optimised is False and r2.sco_marker is None
    finally:
        db.unlink(missing_ok=True)


def test_sco_no_db_no_marker():
    with tempfile.TemporaryDirectory() as td:
        info = ship_edb_info("adder", db_path=Path(td) / "нет.db")
        assert info.found is False
        assert info.cargo_max_t is None and info.native_sco_optimised is None
        r = compute_laden_jump_range("adder", journal_dir=Path(td),
                                     db_path=Path(td) / "нет.db")
        assert r.sco_optimised is None and r.sco_marker is None


def test_edb_matching_key_and_journal_symbol():
    # матчинг по coriolis-ключу/ed_commons-id ('cobramkv')
    rows = [("cobramkv", "CobraMkV", 110, 16.0, 1)]
    db = _tmp_db(rows)
    try:
        for ship in ("cobramkv", "Cobra Mk V"):
            info = ship_edb_info(ship, db_path=db)
            assert info.found is True, ship
            assert info.cargo_max_t == 110 and info.native_sco_optimised is True
    finally:
        db.unlink(missing_ok=True)
    # fallback: id в БД «чужой» — срабатывает ветка journal_symbol ed_commons
    db2 = _tmp_db([("some_other_id", "CobraMkV", 110, 16.0, 1)])
    try:
        info = ship_edb_info("Cobra Mk V", db_path=db2)
        assert info.found is True and info.cargo_max_t == 110
    finally:
        db2.unlink(missing_ok=True)


def test_real_edb_readonly_if_present():
    db = ROOT / "knowledge" / "ed.db"
    if not db.is_file():
        return  # БД нет — тест пропускается (само-изоляция)
    info = ship_edb_info("anaconda2", db_path=db)
    assert info.found is True
    assert info.native_sco_optimised is True
    assert info.cargo_max_t == 718
    info2 = ship_edb_info("cobramkv", db_path=db)
    assert info2.found is True and info2.native_sco_optimised is True


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("ok:", t.__name__)
    print("JUMP RANGE LADEN: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())