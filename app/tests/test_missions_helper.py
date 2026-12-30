"""WM1-A: чистые функции app/missions_helper.py — чтение активных заданий из
журнала игры, сводка, пассажирские места, честные статусы.

Контракт: instructions/2026-12-30/reports/04-fix-consensus-addendum.md, §6.
Тесты БЕЗ Qt и БЕЗ сети; журналы игрока — только во временной папке;
knowledge/ed.db — только mode=ro.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen PYTHONIOENCODING=utf-8 \
        python -m pytest app/tests/test_missions_helper.py -q
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
_UD = ROOT / "_scratch" / "night30-lab" / "profiles" / "wm1a" / "helper"
_UD.mkdir(parents=True, exist_ok=True)
os.environ["ED_TRADER_USER_DATA"] = str(_UD)
os.environ["ED_JOURNAL_DIR"] = str(_UD / "journal_empty")
Path(os.environ["ED_JOURNAL_DIR"]).mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

ED_DB = ROOT / "knowledge" / "ed.db"

NOW = datetime(2026, 12, 30, 23, 30, 0, tzinfo=timezone.utc)


def _ev(event, **kw):
    out = {"timestamp": NOW.isoformat().replace("+00:00", "Z"), "event": event}
    out.update(kw)
    return out


def _write_journal(dirpath, name, events):
    p = Path(dirpath) / name
    with open(p, "w", encoding="utf-8") as fh:
        for ev in events:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
    return p


def _tmp_journal(events, tag):
    d = tempfile.mkdtemp(prefix="ed_wm1a_%s_" % tag)
    _write_journal(d, "Journal.2026-12-30T233000.01.log", events)
    return d


def test_module_is_pure_no_qt():
    """Модуль не тянет Qt и не создаёт виджетов (волна WM1-A, UI — WM2/WM3)."""
    import app.missions_helper as mh
    src = Path(mh.__file__).read_text(encoding="utf-8")
    for bad in ("PySide6", "PyQt5", "PyQt6", "QApplication", "QWidget"):
        assert bad not in src, "в missions_helper обнаружен Qt-импорт: %s" % bad
    assert mh.BOARD_NOTE.strip(), "обязательная честная строка пуста"
    assert "досок заданий" in mh.BOARD_NOTE.lower()
    assert "не обещается" in mh.BOARD_NOTE.lower()


def test_read_active_missions_snapshot_replaces_and_events_apply():
    """Снимок Missions.Active задаёт список; затем применяются события."""
    import app.missions_helper as mh
    events = [
        _ev("MissionAccepted", MissionID=101, Name="Mission_A_name",
            LocalisedName="Доставка медикаментов", DestinationSystem="HIP 97950",
            DestinationSettlement="Hausdorff Hub", Reward=100000,
            Expiry="2026-12-31T06:00:00Z"),
        _ev("MissionAccepted", MissionID=102, Name="Mission_B_name",
            LocalisedName="Перевозка золота", DestinationSystem="Ross 154",
            Reward=50000, Expiry="2026-12-31T08:00:00Z"),
        _ev("Missions", Active=[
            {"Expires": 3600, "MissionID": 101,
             "Name": "Mission_A_name", "PassengerMission": False}],
            Complete=[], Failed=[]),
        _ev("MissionRedirected", MissionID=101, Name="Mission_A_name",
            LocalisedName="Доставка медикаментов",
            OldDestinationSystem="HIP 97950", NewDestinationSystem="Ross 154",
            OldDestinationStation="Hausdorff Hub",
            NewDestinationStation="Ross Depot"),
        _ev("MissionCompleted", MissionID=102, Name="Mission_B_name",
            LocalisedName="Перевозка золота", Reward=50000),
    ]
    res = mh.read_active_missions(journal_dir=_tmp_journal(events, "snap"),
                                  now_utc=NOW)
    ids = sorted(m["mission_id"] for m in res["missions"])
    assert ids == [101], "ожидался только 101, получено %r" % (ids,)
    m = res["missions"][0]
    assert m["destination_system"] == "Ross 154", \
        "MissionRedirected должен менять цель: %r" % m["destination_system"]
    assert m["reward_cr"] == 100000, "обогащение по MissionID потерялось"
    assert m["name"] == "Доставка медикаментов"
    assert res["snapshot_seen"] is True
    assert res["read_ms"] < 500, "чтение медленнее ассерта контракта"


def test_read_active_missions_failed_and_abandoned_remove():
    """MissionFailed и MissionAbandoned удаляют задание (есть в реальных логах)."""
    import app.missions_helper as mh
    events = [
        _ev("MissionAccepted", MissionID=201, LocalisedName="А", Reward=1000),
        _ev("MissionAccepted", MissionID=202, LocalisedName="Б", Reward=2000),
        _ev("MissionAccepted", MissionID=203, LocalisedName="В", Reward=3000),
        _ev("MissionFailed", MissionID=201, Name="n", LocalisedName="А"),
        _ev("MissionAbandoned", MissionID=202, Name="n", LocalisedName="Б"),
    ]
    res = mh.read_active_missions(journal_dir=_tmp_journal(events, "rm"),
                                  now_utc=NOW)
    assert sorted(m["mission_id"] for m in res["missions"]) == [203]


def test_read_active_missions_expired_event_not_parsed():
    """События MissionExpired в схеме нет — оно не должно влиять на список."""
    import app.missions_helper as mh
    events = [
        _ev("MissionAccepted", MissionID=301, LocalisedName="А", Reward=1000),
        _ev("MissionExpired", MissionID=301, Name="n", LocalisedName="А"),
    ]
    res = mh.read_active_missions(journal_dir=_tmp_journal(events, "exp"),
                                  now_utc=NOW)
    assert [m["mission_id"] for m in res["missions"]] == [301], \
        "MissionExpired вне схемы — задание не должно удаляться"


def test_read_active_missions_deadline_prefers_expiry():
    """Дедлайн: Expiry из MissionAccepted приоритетнее timestamp + Expires."""
    import app.missions_helper as mh
    events = [
        _ev("MissionAccepted", MissionID=401, LocalisedName="А", Reward=1000,
            Expiry="2026-12-31T06:00:00Z"),
        _ev("Missions", Active=[
            {"Expires": 7200, "MissionID": 401, "Name": "n",
             "PassengerMission": False}], Complete=[], Failed=[]),
    ]
    res = mh.read_active_missions(journal_dir=_tmp_journal(events, "dl"),
                                  now_utc=NOW)
    m = res["missions"][0]
    assert m["deadline_utc"] == datetime(2026, 12, 31, 6, 0,
                                         tzinfo=timezone.utc), \
        "приоритет у Expiry: %r" % (m["deadline_utc"],)
    assert m["expiry_source"] == "Expiry"

    events2 = [
        _ev("Missions", Active=[
            {"Expires": 3600, "MissionID": 402, "Name": "n",
             "PassengerMission": True}], Complete=[], Failed=[]),
    ]
    res2 = mh.read_active_missions(journal_dir=_tmp_journal(events2, "dl2"),
                                   now_utc=NOW)
    m2 = res2["missions"][0]
    assert m2["deadline_utc"] == NOW + timedelta(seconds=3600)
    assert m2["expiry_source"] == "Expires"
    assert m2["passenger_mission"] is True


def test_read_active_missions_empty_dir_is_honest():
    """Пустой каталог — честный статус без исключения."""
    import app.missions_helper as mh
    d = tempfile.mkdtemp(prefix="ed_wm1a_empty_")
    res = mh.read_active_missions(journal_dir=d, now_utc=NOW)
    assert res["missions"] == []
    assert res["files_read"] == 0
    assert "журнал" in res["status"].lower()
    assert res["error"] is None


def test_read_active_missions_missing_dir_is_honest():
    import app.missions_helper as mh
    res = mh.read_active_missions(
        journal_dir=str(Path(tempfile.gettempdir()) / "ed_wm1a_no_such_dir"),
        now_utc=NOW)
    assert res["missions"] == []
    assert res["error"] is None


def test_read_active_missions_no_snapshot_marks_estimate():
    """Задания только по MissionAccepted — честная пометка о полноте."""
    import app.missions_helper as mh
    events = [_ev("MissionAccepted", MissionID=501, LocalisedName="А",
                  Reward=1000)]
    res = mh.read_active_missions(journal_dir=_tmp_journal(events, "nosnap"),
                                  now_utc=NOW)
    assert res["snapshot_seen"] is False
    assert "сверьте с игрой" in res["status"].lower()


def test_read_active_missions_file_limit_and_budget():
    """Не более MAX_JOURNAL_FILES файлов; бюджет чтения не превышается."""
    import app.missions_helper as mh
    d = tempfile.mkdtemp(prefix="ed_wm1a_many_")
    for i in range(14):
        _write_journal(d, "Journal.2026-12-30T%06d.01.log" % i,
                       [_ev("MissionAccepted", MissionID=600 + i,
                            LocalisedName="З%d" % i, Reward=100)])
    res = mh.read_active_missions(journal_dir=d, now_utc=NOW)
    assert res["files_read"] <= mh.MAX_JOURNAL_FILES
    assert res["files_read"] == mh.MAX_JOURNAL_FILES
    assert res["bytes_read"] <= mh.JOURNAL_BUDGET_BYTES
    assert len(res["missions"]) <= mh.MAX_JOURNAL_FILES


def test_read_active_missions_speed():
    """Ассерт контракта: синхронное чтение быстрое (read_ms < 500)."""
    import app.missions_helper as mh
    events = [_ev("MissionAccepted", MissionID=700, LocalisedName="А",
                  Reward=1000)]
    t0 = time.perf_counter()
    res = mh.read_active_missions(journal_dir=_tmp_journal(events, "speed"),
                                  now_utc=NOW)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert res["read_ms"] < 500, "read_ms = %.1f" % res["read_ms"]
    assert elapsed_ms < 5000, "внешнее время %.1f мс" % elapsed_ms


def test_summarize_missions_counts_and_cargo():
    import app.missions_helper as mh
    missions = [
        {"mission_id": 1, "name": "А", "reward_cr": 100000, "cargo_t": 12,
         "deadline_utc": NOW + timedelta(hours=1),
         "destination_system": "HIP 97950"},
        {"mission_id": 2, "name": "Б", "reward_cr": 50000, "cargo_t": 8,
         "deadline_utc": NOW + timedelta(hours=6),
         "destination_system": "Ross 154"},
        {"mission_id": 3, "name": "В", "reward_cr": None, "cargo_t": None,
         "deadline_utc": None, "destination_system": None},
    ]
    s = mh.summarize_missions(missions, cargo_capacity_t=30.0, now_utc=NOW)
    assert s["count"] == 3
    assert s["total_cargo_t"] == 20
    assert s["expiring_soon"] == 1, "порог EXPIRY_WARN_H = %.1f ч" % mh.EXPIRY_WARN_H
    assert s["with_destination"] == 2
    assert s["total_reward_cr"] == 150000


def test_summarize_missions_overhold_is_soft():
    """Превышение трюма — мягкий текст, без категоричных утверждений."""
    import app.missions_helper as mh
    missions = [{"mission_id": 1, "name": "А", "reward_cr": 0, "cargo_t": 50,
                 "deadline_utc": None, "destination_system": None}]
    s = mh.summarize_missions(missions, cargo_capacity_t=30.0, now_utc=NOW)
    assert "больше одного рейса" in s["note"]
    assert "не сможете" not in s["note"].lower()


def test_summarize_missions_empty_no_zero_division():
    import app.missions_helper as mh
    s = mh.summarize_missions([], cargo_capacity_t=None, now_utc=NOW)
    assert s["count"] == 0
    assert s["total_cargo_t"] == 0


def test_passenger_cabin_slots_trap_pc_is_zero():
    """ЛОВУШКА: grp='pc' — Prospector Limpet Controller, мест не даёт."""
    import app.missions_helper as mh
    if not ED_DB.is_file():
        return
    assert mh.passenger_cabin_slots(
        ["Int_DroneControl_Prospector_Size1_Class1"], ED_DB) == 0
    assert mh.passenger_cabin_slots(["pc"], ED_DB) == 0
    assert mh.passenger_cabin_slots(
        ["Prospector Limpet Controller"], ED_DB) == 0


def test_passenger_cabin_slots_real_edb():
    """Реальные каюты ed.db (mode=ro) дают места; несколько кают суммируются."""
    import app.missions_helper as mh
    if not ED_DB.is_file():
        return
    assert mh.passenger_cabin_slots(
        ["Int_PassengerCabin_Size2_Class1"], ED_DB) == 2
    assert mh.passenger_cabin_slots(
        ["Int_PassengerCabin_Size2_Class1",
         "Int_PassengerCabin_Size6_Class1"], ED_DB) == 34
    assert mh.passenger_cabin_slots(
        ["Int_PassengerCabin_Size3_Class2"], ED_DB) == 3
    assert mh.passenger_cabin_slots(
        ["Int_PassengerCabin_Size4_Class3"], ED_DB) == 3
    assert mh.passenger_cabin_slots(
        ["Int_PassengerCabin_Size5_Class4"], ED_DB) == 4


def test_passenger_cabin_slots_empty_and_unknown():
    import app.missions_helper as mh
    assert mh.passenger_cabin_slots([], ED_DB) == 0
    assert mh.passenger_cabin_slots(None, ED_DB) == 0
    assert mh.passenger_cabin_slots(["Int_PassengerCabin_Size2_Class1"],
                                    Path(tempfile.gettempdir()) / "no.db") == 0


def test_passenger_seats_by_class_breakdown():
    import app.missions_helper as mh
    if not ED_DB.is_file():
        return
    b = mh.passenger_seats_by_class(
        ["Int_PassengerCabin_Size2_Class1",
         "Int_PassengerCabin_Size3_Class2",
         "Int_DroneControl_Prospector_Size1_Class1"], ED_DB)
    assert b["economy"] == 2
    assert b["business"] == 3
    assert b["first"] == 0
    assert b["luxury"] == 0
    assert b["total"] == 5


def test_cabin_groups_constant_excludes_pc():
    import app.missions_helper as mh
    assert set(mh.CABIN_GROUPS) == {"pce", "pci", "pcm", "pcq", "pcemkii",
                                    "pcimkii"}
    assert "pc" not in mh.CABIN_GROUPS


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for fn in tests:
        fn()
    print("OK test_missions_helper: %d tests" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())