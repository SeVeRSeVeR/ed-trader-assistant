"""Тесты app/engineer_tracker.py + идемпотентности сборки
tools/knowledge/build_engineer_requirements.py (заказ F2-A).

ТОЛЬКО временные канареечные журналы (образец — app/tests/test_journal_materials.py:
tempfile + Journal.20990101.000000.log) и временные выходы сборщика; настоящий
профиль/журнал не трогаются, ED_JOURNAL_DIR/ED_TRADER_USER_DATA изолируются
на папки теста ДО импортов app. 0 реальной сети (сборщик офлайн). Проверяются:
полнота датасета (38 = 25 ship + 13 on-foot, provenance, permit-флаги),
идемпотентность и совпадение побитово с data/engineer_requirements.json,
честный 'нет данных журнала' (unknown ≠ 0), прогресс/дефицит из журнала
(unmatched-токен → approximate, не ложный дефицит), get_engineer по id/имени
с вариантами кавычек, fail-fast на битом датасете.

Самостоятельный скрипт (как test_journal_materials.py): FAILURES-счётчик,
sys.exit в __main__. Запуск: из корня
`python app/tests/test_engineer_tracker.py` или
`PYTHONIOENCODING=utf-8 python tools/tests/run_target_tests.py app/tests/test_engineer_tracker.py`."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_tmpdir = tempfile.TemporaryDirectory(prefix="ed_f2a_et_")
os.environ["ED_TRADER_USER_DATA"] = _tmpdir.name
os.environ["ED_JOURNAL_DIR"] = str(Path(_tmpdir.name) / "empty_journal")

if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app import engineer_tracker  # noqa: E402

FAILURES: list[str] = []
JOURNAL_NAME = "Journal.20990101.000000.log"
DATASET_PATH = _ROOT / "data" / "engineer_requirements.json"
BUILD_SCRIPT = _ROOT / "tools" / "knowledge" / "build_engineer_requirements.py"


def _write_journal(tmp: Path, events: list[dict]) -> Path:
    d = tmp / "journal"
    d.mkdir(parents=True, exist_ok=True)
    with open(d / JOURNAL_NAME, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"timestamp": "2099-01-01T00:00:00Z",
                             "event": "Fileheader"}, ensure_ascii=False)
                 + "\n")
        for ev in events:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
    return d


def _materials_event(ts, raw=None, manufactured=None, encoded=None):
    ev = {"timestamp": ts, "event": "Materials"}
    if raw is not None:
        ev["Raw"] = raw
    if manufactured is not None:
        ev["Manufactured"] = manufactured
    if encoded is not None:
        ev["Encoded"] = encoded
    return ev


def _engineer_event(ts, pairs):
    return {"timestamp": ts, "event": "EngineerProgress",
            "Engineers": [{"Engineer": n, "EngineerID": i, "Progress": p}
                          for n, i, p in pairs]}


def _entry(name, items):
    return next(e for e in items if e["name"] == name)


def test_dataset_complete_and_provenance():
    req = engineer_tracker.load_requirements()
    engineers = req["engineers"]
    assert len(engineers) == 38
    ship = [e for e in engineers if e["kind"] == "ship"]
    foot = [e for e in engineers if e["kind"] == "onfoot"]
    assert (len(ship), len(foot)) == (25, 13)
    ids = [e["id"] for e in engineers]
    assert len(set(ids)) == 38
    permits = {e["name"] for e in engineers
               if e["location"]["requires_permit"]}
    assert permits == {"Marco Qwent", "Colonel Bris Dekker", "Bill Turner",
                       "Lori Jameson", "Tiana Fortune"}
    for e in engineers:
        prov = e["provenance"]
        assert prov["source"] and prov["verified_at"] == "2027-01-02"
        assert e["location"]["system"] and e["location"]["station"]
        assert e["invite_requirement_ru"]
        assert e["specializations"], e["name"]
    # known_from_start: 5 ship (04a §1.1) + 6 on-foot (04a §3.1: Domino
    # Green, Hero Ferrari, Jude Navarro, Baltanos, Eleanor Bresa, Rosa
    # Dayette) = 11
    assert sum(1 for e in engineers if e["known_from_start"]) == 11


def test_build_idempotent_and_matches_dataset():
    with tempfile.TemporaryDirectory() as tmp:
        outs = []
        for i in range(2):
            out = Path(tmp) / ("eng_%d.json" % i)
            env = dict(os.environ, PYTHONIOENCODING="utf-8")
            r = subprocess.run(
                [sys.executable, str(BUILD_SCRIPT), "--output", str(out)],
                cwd=str(_ROOT), env=env, capture_output=True)
            assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
            outs.append(out.read_bytes())
        assert outs[0] == outs[1], "сборка не идемпотентна"
        committed = DATASET_PATH.read_bytes()
        assert outs[0] == committed, (
            "data/engineer_requirements.json разошёлся с выводом сборщика — "
            "датасет правят руками вместо tools/knowledge/"
            "build_engineer_requirements.py")


def test_no_journal_honest_status():
    missing = Path(tempfile.gettempdir()) / "ed_f2a_no_such_dir"
    lst = engineer_tracker.list_engineers(journal_dir=missing)
    assert len(lst) == 38
    far = _entry("Felicity Farseer", lst)
    assert far["progress"]["state"] == "no_journal_data"
    assert far["progress"]["rank"] is None
    ram = _entry("Ram Tah", lst)
    m = ram["unlock_materials"][0]
    assert m["status"] == "unknown" and m["have"] is None
    assert m["deficit"] is None, "unknown ≠ 0: дефицит не заявляется"
    assert "неизвестен" in far["next_step_ru"].lower()


def test_progress_and_materials_from_journal():
    with tempfile.TemporaryDirectory() as tmp:
        d = _write_journal(Path(tmp), [
            _materials_event("2099-01-01T00:00:01Z",
                             raw=[{"Name": "iron", "Count": 5},
                                  {"Name": "soontillrelics",
                                   "Name_Localised": "Реликвии Сунтилла",
                                   "Count": 2}],
                             encoded=[{"Name": "ScanDatabanks",
                                       "Name_Localised": "Такси "
                                       "секретных скан-данных",
                                       "Count": 30}]),
            _engineer_event("2099-01-01T00:00:02Z", [
                ("Felicity Farseer", 300100, "Unlocked"),
                ("Elvira Martuuk", 300160, "Invited"),
            ]),
        ])
        lst = engineer_tracker.list_engineers(journal_dir=d)
        far = _entry("Felicity Farseer", lst)
        assert far["progress"]["state"] == "unlocked"
        assert far["progress"]["rank"] is None
        assert "Grade 2–5" in far["next_step_ru"]
        assert "[ОЦЕНКА" in far["next_step_ru"]
        martuuk = _entry("Elvira Martuuk", lst)
        assert martuuk["progress"]["state"] == "invited"
        m = martuuk["unlock_materials"][0]
        assert m["name"] == "Soontill Relics" and m["count"] == 3
        # вне каталога, но есть в unmatched-токенах → approximate
        assert m["status"] == "shortage" and m["have"] == 2 \
            and m["deficit"] == 1
        # Ram Tah: не в журнале (not_in_journal), но материал резолвится
        ram = _entry("Ram Tah", lst)
        assert ram["progress"]["state"] == "not_in_journal"
        rm = ram["unlock_materials"][0]
        assert rm["status"] == "shortage" and rm["have"] == 30 \
            and rm["deficit"] == 20
        assert ram["unlock_materials_overall"]["status"] == "shortage"


def test_not_tracked_no_false_shortage():
    """Материал вне каталога И отсутствующий в снимке (без unmatched-
    токена) → not_tracked/unknown, дефицит НЕ заявляется."""
    with tempfile.TemporaryDirectory() as tmp:
        d = _write_journal(Path(tmp), [
            _materials_event("2099-01-01T00:00:01Z",
                             raw=[{"Name": "iron", "Count": 500}]),
        ])
        lst = engineer_tracker.list_engineers(journal_dir=d)
        lei = _entry("Lei Cheung", lst)  # Gold ×200 — вне material.csv
        m = lei["unlock_materials"][0]
        assert m["status"] == "not_tracked"
        assert m["have"] is None and m["deficit"] is None
        assert lei["unlock_materials_overall"]["status"] == "unknown"


def test_get_engineer_by_id_and_name_variants():
    req = engineer_tracker.load_requirements()
    lst = engineer_tracker.list_engineers(requirements=req)
    by_id = engineer_tracker.get_engineer(300260, requirements=req)
    by_name1 = engineer_tracker.get_engineer(
        "Tod 'The Blaster' McQuinn", requirements=req)
    by_name2 = engineer_tracker.get_engineer(
        'tod "the blaster" mcquinn', requirements=req)
    assert by_id["id"] == 300260
    assert by_name1["id"] == by_name2["id"] == 300260
    assert by_name2["kind"] == "ship"
    assert engineer_tracker.get_engineer("NoSuch Engineer",
                                         requirements=req) is None
    assert _entry("Felicity Farseer", lst)["id"] == 300100


def test_include_onfoot_flag_and_build_tracker():
    with tempfile.TemporaryDirectory() as tmp:
        d = _write_journal(Path(tmp), [
            _engineer_event("2099-01-01T00:00:01Z", [
                ("Domino Green", 400002, "Known"),
            ]),
        ])
        ships_only = engineer_tracker.list_engineers(
            journal_dir=d, include_onfoot=False)
        assert len(ships_only) == 25
        assert all(e["kind"] == "ship" for e in ships_only)
        t = engineer_tracker.build_tracker(journal_dir=d)
        assert t["journal_available"] is False  # событий Materials нет
        assert t["has_engineer_progress"] is True
        assert t["summary_by_state"].get("known") == 1
        assert t["summary_by_state"].get("no_journal_data", 0) == 0
        domino = _entry("Domino Green", t["engineers"])
        assert domino["progress"]["state"] == "known"
        assert domino["unlock_materials"][0]["status"] == "unknown"
        assert t["grade_rules"]["required_profit_cr"]["5"] == 16000000
        assert t["grade_rules"]["ship_mod_cr_costs"] is None


def test_voucher_and_disputed_unlocks():
    req = engineer_tracker.load_requirements()
    lst = engineer_tracker.list_engineers(requirements=req)
    dweller = _entry("The Dweller", lst)
    assert dweller["unlock"]["credits_cr"] == 500000
    assert "500 000 CR" in dweller["next_step_ru"]
    dekker = _entry("Colonel Bris Dekker", lst)
    assert dekker["disputed"], "расхождение S1/S5 должно быть зафиксировано"
    assert dekker["location"]["requires_permit"] is True
    sedesi = _entry("Chloe Sedesi", lst)
    assert "Witch Head" in sedesi["location"]["region"]
    assert sedesi["disputed"]


def test_broken_dataset_failfast():
    with tempfile.TemporaryDirectory() as tmp:
        broken = Path(tmp) / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        try:
            engineer_tracker.load_requirements(broken)
            raise AssertionError("битый датасет должен ронять загрузку")
        except ValueError:
            pass
        try:
            engineer_tracker.load_requirements(Path(tmp) / "no_such.json")
            raise AssertionError("отсутствующий датасет должен ронять "
                                 "загрузку")
        except ValueError:
            pass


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
        print(f"ENGINEER TRACKER: FAIL — {len(FAILURES)} из {len(tests)}: "
              + ", ".join(FAILURES))
        return 1
    print("ENGINEER TRACKER: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())