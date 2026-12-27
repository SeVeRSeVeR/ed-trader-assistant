"""Тесты app/journal_tracker.py (парсер журнала игры — без реального журнала
пользователя, временные файлы Journal.*.log)."""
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


def _ev(kind, **kw):
    return json.dumps(dict(event=kind, timestamp="2026-12-27T08:00:00Z", **kw),
                      ensure_ascii=False)


def main() -> int:
    checks = 0

    def ok(cond, msg):
        nonlocal checks
        assert cond, "FAIL: %s" % msg
        checks += 1

    lines = [
        _ev("Location", StarSystem="Sol", Docked=True, StationName="Galileo",
            MarketID=123),
        "broken json {",                         # битая строка игнорируется
        _ev("Undocked", StarSystem="Sol"),
        _ev("FSDJump", StarSystem="HIP 97950"),
        _ev("SupercruiseExit", StarSystem="HIP 97950"),
        _ev("Docked", StarSystem="HIP 97950", StationName="Chamberlain's Rest",
            MarketID=128981216),
    ]
    loc = jt.parse_player_location(lines)
    ok(loc["system"] == "HIP 97950" and loc["station"] == "Chamberlain's Rest"
       and loc["docked"] is True and loc["market_id"] == 128981216,
       "Location -> Undocked -> FSDJump -> Docked: итоговая причалена станция")
    loc2 = jt.parse_player_location(lines + [
        _ev("Undocked", StarSystem="HIP 97950"),
        _ev("FSDJump", StarSystem="Sirius"),
    ])
    ok(loc2["system"] == "Sirius" and loc2["station"] is None
       and loc2["docked"] is False and loc2["market_id"] is None,
       "после Undocked/FSDJump станция сброшена, система = система прыжка")
    ok(jt.parse_player_location(["не json"]) is None, "пусто/мусор -> None")
    loc_loc = jt.parse_player_location([
        _ev("Location", StarSystem="Alpha", Docked=False, StationName="Ghost"),
    ])
    ok(loc_loc["station"] is None and loc_loc["docked"] is False,
       "Location с Docked=False не приписывает StationName")

    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        f_old = d / "Journal.2026-12-26T100000.01.log"
        f_old.write_text(_ev("Docked", StarSystem="OldSys", StationName="OldPort"),
                         encoding="utf-8")
        f_new = d / "Journal.2026-12-27T100000.01.log"
        rows = [_ev("FSDJump", StarSystem="MidSys")] * 50 + [
            _ev("Docked", StarSystem="HIP 97950", StationName="Chamberlain's Rest")]
        # последняя строка намеренно обрезана посередине JSON (живой допис журнала)
        f_new.write_text("\n".join(rows) + '\n{"timestamp":"2026-12-27","ev',
                         encoding="utf-8")
        old_t = time.time() - 3600
        os.utime(f_old, (old_t, old_t))
        ok(jt.newest_journal_path(d) == f_new, "выбран самый свежий по mtime журнал")
        got = jt.read_current_location(d)
        ok(got and got["system"] == "HIP 97950"
           and got["station"] == "Chamberlain's Rest"
           and got["journal_file"] == f_new.name,
           "read_current_location игнорирует обрезанную хвостовую строку JSON")
        ok(jt.read_current_location(d / "no_such_dir") is None,
           "несуществующий каталог журналов -> None, без исключения")

    print("OK test_journal_tracker: %d checks" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
