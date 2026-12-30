"""DEF-026 (контракт 04 §4): поиск последнего Loadout последовательно в
нескольких последних по mtime файлах Journal.*.log (хвост и начало каждого);
read_game_snapshot добавляет в ship ключ journal_file, позиция — по-прежнему
из самого нового файла. Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python -m pytest app/tests/test_journal_loadout_fallback.py -q
или python app/tests/test_journal_loadout_fallback.py"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import journal_tracker as jt  # noqa: E402

NOW = time.time()


def _loadout(ship="type6", cap=50, jr=13.378673, ts="2026-12-30T10:00:00Z"):
    return json.dumps({"timestamp": ts, "event": "Loadout", "Ship": ship,
                       "ShipName": "", "CargoCapacity": cap,
                       "MaxJumpRange": jr}, ensure_ascii=False)


def _loc(system="Sol", station=None, ts="2026-12-30T11:00:00Z"):
    ev = {"timestamp": ts, "event": "Location", "StarSystem": system,
          "Docked": bool(station)}
    if station:
        ev["StationName"] = station
    return json.dumps(ev, ensure_ascii=False)


def _write(path: Path, lines, mtime: float):
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.utime(path, (mtime, mtime))


def test_loadout_in_previous_file():
    """Loadout не в новейшем файле — поиск уходит в предыдущий по mtime;
    позиция остаётся из новейшего."""
    assert hasattr(jt, "read_last_loadout"), \
        "FAIL: DEF-026 — read_last_loadout не реализован"
    with tempfile.TemporaryDirectory() as d:
        old = Path(d) / "Journal.2026-12-29T080000.01.log"
        new = Path(d) / "Journal.2026-12-30T100000.01.log"
        _write(old, [_loc(station="Galileo"), _loadout()], NOW - 7200)
        _write(new, [_loc()], NOW)
        ship = jt.read_last_loadout(journal_dir=d)
        assert ship is not None, "FAIL: Loadout из предыдущего файла не найден"
        assert ship["ship_id"] == "type6"
        assert ship["cargo_capacity_t"] == 50.0
        assert abs(ship["max_jump_range_ly"] - 13.378673) < 1e-9
        assert ship["journal_file"] == old.name
        snap = jt.read_game_snapshot(journal_dir=d)
        assert snap is not None and snap["ship"] is not None, \
            "FAIL: read_game_snapshot не вернул ship из предыдущего файла"
        assert snap["ship"]["journal_file"] == old.name
        assert snap["location"]["system"] == "Sol"
        assert snap["location"]["journal_file"] == new.name


def test_no_loadout_anywhere():
    """Loadout нет ни в одном файле — ship None (без ложной подстановки)."""
    assert hasattr(jt, "read_last_loadout"), \
        "FAIL: DEF-026 — read_last_loadout не реализован"
    with tempfile.TemporaryDirectory() as d:
        _write(Path(d) / "Journal.2026-12-30T100000.01.log", [_loc()], NOW)
        assert jt.read_last_loadout(journal_dir=d) is None
        snap = jt.read_game_snapshot(journal_dir=d)
        assert snap is not None
        assert snap["ship"] is None, "FAIL: ship должен быть None без Loadout"
    with tempfile.TemporaryDirectory() as d:
        assert jt.read_last_loadout(journal_dir=d) is None
        assert jt.read_game_snapshot(journal_dir=d) is None


def test_backward_compat_loadout_in_newest_tail():
    """Совместимость: Loadout в хвосте новейшего файла — как раньше."""
    assert hasattr(jt, "read_last_loadout"), \
        "FAIL: DEF-026 — read_last_loadout не реализован"
    with tempfile.TemporaryDirectory() as d:
        name = "Journal.2026-12-30T100000.01.log"
        _write(Path(d) / name,
               [_loc(station="Galileo"), _loadout(cap=14, jr=11.62,
                                                  ship="hauler",
                                                  ts="2026-12-30T09:00:00Z")],
               NOW)
        ship = jt.read_last_loadout(journal_dir=d)
        assert ship is not None and ship["journal_file"] == name
        assert ship["ship_id"] == "hauler"
        assert ship["cargo_capacity_t"] == 14.0
        assert abs(ship["max_jump_range_ly"] - 11.62) < 1e-9
        snap = jt.read_game_snapshot(journal_dir=d)
        assert snap["ship"]["journal_file"] == name
        assert snap["location"]["station"] == "Galileo"


def test_loadout_in_head_of_big_file():
    """Файл > 512 КБ: Loadout в начале — найден через чтение начала."""
    assert hasattr(jt, "read_last_loadout"), \
        "FAIL: DEF-026 — read_last_loadout не реализован"
    with tempfile.TemporaryDirectory() as d:
        name = "Journal.2026-12-30T100000.01.log"
        lines = [_loadout(ts="2026-12-30T08:00:00Z")]
        # набивка ~700 КБ: хвостовые 512 КБ не содержат Loadout
        for i in range(12000):
            lines.append(json.dumps(
                {"timestamp": "2026-12-30T08:%02d:%02dZ" % (i // 60, i % 60),
                 "event": "PaddingEvent", "n": i}, ensure_ascii=False))
        lines.append(_loc(ts="2026-12-30T11:00:00Z"))
        _write(Path(d) / name, lines, NOW)
        size = (Path(d) / name).stat().st_size
        assert size > 512 * 1024, "FAIL: тестовый файл должен быть > 512 КБ"
        ship = jt.read_last_loadout(journal_dir=d)
        assert ship is not None, \
            "FAIL: Loadout из начала большого файла не найден"
        assert ship["journal_file"] == name
        snap = jt.read_game_snapshot(journal_dir=d)
        assert snap["ship"] is not None
        assert snap["location"]["system"] == "Sol"


def test_scan_limit_five_files():
    """Охват поиска — 5 последних файлов (LOADOUT_SCAN_FILES)."""
    assert hasattr(jt, "read_last_loadout"), \
        "FAIL: DEF-026 — read_last_loadout не реализован"
    assert getattr(jt, "LOADOUT_SCAN_FILES", None) == 5, \
        "FAIL: охват поиска Loadout — 5 файлов"
    with tempfile.TemporaryDirectory() as d:
        # 7 файлов; Loadout только в 6-м снизу (старше 5 последних по mtime)
        for i in range(7):
            lines = [_loc(ts="2026-12-30T11:00:00Z")]
            if i == 1:
                lines.append(_loadout())
            _write(Path(d) / ("Journal.2026-12-30T%02d0000.0%d.log" % (i, i % 10)),
                   lines, NOW - (6 - i) * 60)
        assert jt.read_last_loadout(journal_dir=d) is None, \
            "FAIL: Loadout в 6-м файле не должен находиться (охват 5)"


def test_recent_journal_paths_order():
    """recent_journal_paths — сортировка по mtime (новые первые) и лимит."""
    assert hasattr(jt, "recent_journal_paths"), \
        "FAIL: DEF-026 — recent_journal_paths не реализован"
    with tempfile.TemporaryDirectory() as d:
        names = ["Journal.a.log", "Journal.b.log", "Journal.c.log"]
        for i, n in enumerate(names):
            _write(Path(d) / n, [_loc()], NOW + i * 10)
        got = [p.name for p in jt.recent_journal_paths(d)]
        assert got == ["Journal.c.log", "Journal.b.log", "Journal.a.log"], \
            "FAIL: порядок по mtime (новые первые): %s" % got
        got2 = [p.name for p in jt.recent_journal_paths(d, limit=2)]
        assert got2 == ["Journal.c.log", "Journal.b.log"], \
            "FAIL: лимит выборки: %s" % got2
    assert jt.recent_journal_paths(Path(tempfile.gettempdir()) / "no-such-dir") == []


def main() -> int:
    tests = [(k, v) for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("PASS %s" % name)
        except AssertionError as exc:
            failed += 1
            print("FAIL %s: %s" % (name, exc))
    print("%s test_journal_loadout_fallback: %d/%d" %
          ("OK" if not failed else "FAILED", len(tests) - failed, len(tests)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())