"""Тесты app/journal_materials.py (заказ W1-J3, DOD п.2–3).

ТОЛЬКО временные канареечные журналы (tempfile + Journal.20990101.000000.log,
стробируется из заранее сформированных словарей-событий): настоящий профиль и журнал
не трогаются, ED_JOURNAL_DIR изолируется на папку теста. Проверяются: последнее
событие Materials (значение последнего, не сумма), токен shielddensityreports →
Untypical Shield Scans, битая последняя строка, отсутствующая папка →
available=False/counts=None/shortage unknown, Count=0, EngineerProgress
Known/Invited без выдуманного грейда, unmatched → 'unknown' (защита от ложного
дефицита).

Самостоятельный скрипт (как app/tests/test_fit_cost.py): FAILURES-счётчик, sys.exit
в __main__. Изоляция: ED_TRADER_USER_DATA и ED_JOURNAL_DIR — временные папки,
выставляются ДО импортов app. Запуск: из корня
`python _scratch/night-fit-tools/run_target_tests.py app/tests/test_journal_materials.py`
или `python app/tests/test_journal_materials.py`."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_tmpdir = tempfile.TemporaryDirectory(prefix="ed_w1j3_jm_")
os.environ["ED_TRADER_USER_DATA"] = _tmpdir.name
os.environ["ED_JOURNAL_DIR"] = str(Path(_tmpdir.name) / "empty_journal")

if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app import journal_materials  # noqa: E402

FAILURES: list[str] = []
JOURNAL_NAME = "Journal.20990101.000000.log"


def _write_journal(tmp: Path, events: list[dict], broken_tail: bool = False) -> Path:
    """Канареечный журнал: строки JSON из словарей + опционально битый хвост."""
    d = tmp / "journal"
    d.mkdir(parents=True, exist_ok=True)
    path = d / JOURNAL_NAME
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"timestamp": "2099-01-01T00:00:00Z",
                             "event": "Fileheader"}, ensure_ascii=False) + "\n")
        for ev in events:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
        if broken_tail:
            fh.write("{broken json")
    return d


def _materials_event(ts: str, raw=None, manufactured=None, encoded=None) -> dict:
    ev = {"timestamp": ts, "event": "Materials"}
    if raw is not None:
        ev["Raw"] = raw
    if manufactured is not None:
        ev["Manufactured"] = manufactured
    if encoded is not None:
        ev["Encoded"] = encoded
    return ev


def test_last_snapshot_wins_not_sum():
    """Два события Materials подряд: берётся значение ПОСЛЕДНЕГО (не сумма)."""
    with tempfile.TemporaryDirectory() as tmp:
        d = _write_journal(Path(tmp), [
            _materials_event("2099-01-01T00:00:01Z",
                             raw=[{"Name": "iron", "Count": 5}],
                             encoded=[]),
            _materials_event("2099-01-01T00:00:02Z",
                             raw=[{"Name": "iron", "Name_Localised": "Железо",
                                   "Count": 12}],
                             encoded=[]),
        ])
        snap = journal_materials.read_journal_snapshot(d)
        assert snap["available"] is True
        assert snap["unavailable_reason"] is None
        assert snap["counts_by_canonical_name"]["Iron"] == 12
        assert snap["timestamp"] == "2099-01-01T00:00:02Z"
        assert snap["source_file_name"] == JOURNAL_NAME
        assert snap["raw_count_entries"] == 1
        assert snap["encoded_count_entries"] == 0
        assert "Iron" in snap["by_category"]["Raw"]


def test_shielddensityreports_token_mapped():
    """Токен shielddensityreports → Untypical Shield Scans, Count и подпись
    Name_Localised сохранены."""
    with tempfile.TemporaryDirectory() as tmp:
        d = _write_journal(Path(tmp), [
            _materials_event("2099-01-01T00:00:01Z",
                             encoded=[{"Name": "shielddensityreports",
                                       "Name_Localised": "Нетипичные данные "
                                                          "сканирования щитов",
                                       "Count": 9}]),
        ])
        snap = journal_materials.read_journal_snapshot(d)
        counts = snap["counts_by_canonical_name"]
        assert counts["Untypical Shield Scans"] == 9
        assert snap["localized_labels"]["Untypical Shield Scans"] \
            == "Нетипичные данные сканирования щитов"
        assert "Untypical Shield Scans" in snap["by_category"]["Encoded"]
        assert snap["encoded_count_entries"] == 1
        assert snap["unmatched"] == []
        r = journal_materials.compute_material_shortage(
            {"Untypical Shield Scans": 9}, snap)
        assert r["status"] == "ok" and r["label_ru"] == "хватает"


def test_broken_last_line_tolerated():
    """Битая недописанная последняя строка '{broken json' не роняет парсер."""
    with tempfile.TemporaryDirectory() as tmp:
        d = _write_journal(Path(tmp), [
            _materials_event("2099-01-01T00:00:01Z",
                             raw=[{"Name": "iron", "Count": 7}]),
        ], broken_tail=True)
        snap = journal_materials.read_journal_snapshot(d)
        assert snap["available"] is True
        assert snap["counts_by_canonical_name"]["Iron"] == 7


def test_missing_dir_available_false():
    """Отсутствующая папка → available=False, counts=None, причина на русском,
    shortage 'unknown' с missing=None (не «не хватает всего»)."""
    missing = Path(tempfile.gettempdir()) / "ed_w1j3_no_such_dir_xyz"
    snap = journal_materials.read_journal_snapshot(missing)
    assert snap["available"] is False
    assert snap["counts_by_canonical_name"] is None
    assert "журнал" in snap["unavailable_reason"].lower()
    r = journal_materials.compute_material_shortage({"Iron": 5}, snap)
    assert r["status"] == "unknown"
    assert r["missing"] is None and r["have"] is None


def test_no_materials_event_in_journal():
    """Журнал есть, но событий Materials нет → available=False с явной причиной,
    counts=None (нули как факт остатков запрещены)."""
    with tempfile.TemporaryDirectory() as tmp:
        d = _write_journal(Path(tmp), [
            {"timestamp": "2099-01-01T00:00:01Z", "event": "LoadGame",
             "Commander": "Canary"},
        ])
        snap = journal_materials.read_journal_snapshot(d)
        assert snap["available"] is False
        assert snap["counts_by_canonical_name"] is None
        assert "Materials" in snap["unavailable_reason"]


def test_count_zero_not_stock():
    """Count=0 не считается доступным запасом → shortage, missing=all."""
    with tempfile.TemporaryDirectory() as tmp:
        d = _write_journal(Path(tmp), [
            _materials_event("2099-01-01T00:00:01Z",
                             raw=[{"Name": "iron", "Count": 0}]),
        ])
        snap = journal_materials.read_journal_snapshot(d)
        assert snap["counts_by_canonical_name"]["Iron"] == 0
        r = journal_materials.compute_material_shortage({"Iron": 1}, snap)
        assert r["status"] == "shortage"
        assert r["missing"] == {"Iron": 1} and r["have"] == {"Iron": 0}


def test_unmatched_forces_unknown():
    """Непустой unmatched → 'unknown' даже при достатке сопоставленных материалов
    (защита от ложного дефицита, DOD п.2)."""
    with tempfile.TemporaryDirectory() as tmp:
        d = _write_journal(Path(tmp), [
            _materials_event("2099-01-01T00:00:01Z",
                             raw=[{"Name": "iron", "Count": 50}],
                             encoded=[{"Name": "causticshard",
                                       "Name_Localised": "Едкий осколок",
                                       "Count": 3}]),
        ])
        snap = journal_materials.read_journal_snapshot(d)
        assert snap["counts_by_canonical_name"]["Iron"] == 50
        assert len(snap["unmatched"]) == 1
        assert snap["unmatched"][0]["name"] == "causticshard"
        assert snap["unmatched"][0]["count"] == 3
        assert snap["warnings"], "предупреждение об unmatched обязательно"
        r = journal_materials.compute_material_shortage({"Iron": 5}, snap)
        assert r["status"] == "unknown"
        assert r["missing"] is None
        assert r["unmatched_count"] == 1


def test_engineer_progress_no_invented_grade():
    """EngineerProgress: последнее событие, Known/Invited как есть, grade=None."""
    with tempfile.TemporaryDirectory() as tmp:
        d = _write_journal(Path(tmp), [
            {"timestamp": "2099-01-01T00:00:01Z", "event": "EngineerProgress",
             "Engineers": [{"Engineer": "Old", "EngineerID": 1,
                            "Progress": "Known"}]},
            {"timestamp": "2099-01-01T00:00:02Z", "event": "EngineerProgress",
             "Engineers": [
                 {"Engineer": "Felicity Farseer", "EngineerID": 300100,
                  "Progress": "Known"},
                 {"Engineer": "Lei Chey", "EngineerID": 300300,
                  "Progress": "Invited"}]},
        ])
        snap = journal_materials.read_journal_snapshot(d)
        assert snap["has_engineer_progress"] is True
        assert [e["name"] for e in snap["engineers"]] \
            == ["Felicity Farseer", "Lei Chey"]
        assert snap["engineers"][0]["engineer_id"] == 300100
        assert snap["engineers"][0]["progress"] == "Known"
        assert snap["engineers"][1]["progress"] == "Invited"
        assert all(e["grade"] is None for e in snap["engineers"])
        assert snap["engineers"][0]["timestamp"] == "2099-01-01T00:00:02Z"


def test_engineer_progress_absent_flag():
    """Нет события EngineerProgress → engineers=None, has_engineer_progress=False."""
    with tempfile.TemporaryDirectory() as tmp:
        d = _write_journal(Path(tmp), [
            _materials_event("2099-01-01T00:00:01Z", raw=[]),
        ])
        snap = journal_materials.read_journal_snapshot(d)
        assert snap["has_engineer_progress"] is False
        assert snap["engineers"] is None


def test_ed_journal_dir_isolation():
    """Изоляция: ED_JOURNAL_DIR указывает во временную папку теста — читается
    ТОЛЬКО канареечный журнал, реальный профиль не используется."""
    old = os.environ.get("ED_JOURNAL_DIR")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            d = _write_journal(Path(tmp), [
                _materials_event("2099-01-01T00:00:01Z",
                                 raw=[{"Name": "nickel", "Count": 4}]),
            ])
            os.environ["ED_JOURNAL_DIR"] = str(d)
            snap = journal_materials.read_journal_snapshot()
            assert snap["available"] is True
            assert snap["source_file_name"] == JOURNAL_NAME
            assert snap["counts_by_canonical_name"]["Nickel"] == 4
    finally:
        if old is None:
            os.environ.pop("ED_JOURNAL_DIR", None)
        else:
            os.environ["ED_JOURNAL_DIR"] = old


def main() -> int:
    tests = [(k, v) for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for name, t in tests:
        try:
            t()
            print("ok:", name)
        except Exception as exc:  # noqa: BLE001
            FAILURES.append(name)
            print(f"FAIL: {name}: {exc}")
    try:
        _tmpdir.cleanup()
    except OSError:
        pass
    if FAILURES:
        print(f"JOURNAL MATERIALS: FAIL — {len(FAILURES)} из {len(tests)}: "
              + ", ".join(FAILURES))
        return 1
    print("JOURNAL MATERIALS: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())