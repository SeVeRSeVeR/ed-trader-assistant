"""Тесты app/system_scan.py (заказ W4-J1, волна 4).

Только временные канареечные журналы в tempfile.TemporaryDirectory — настоящий
журнал игры не читается. Сеть запрещена: отдельный тест патчит socket.socket
падающим моком. Запуск: из корня проекта
    PYTHONIOENCODING=utf-8 python app/tests/test_system_scan.py
или через раннер:
    python _scratch/night-fit-tools/run_target_tests.py app/tests/test_system_scan.py
"""
from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.equipment_engine import age_hours_from_iso, format_age_ru  # noqa: E402
from app.system_scan import (UNAVAILABLE_NOTE, create_state, ingest_event,  # noqa: E402
                             missions_for_system, read_system_state,
                             summarize_system)


def _ts(hours_ago: float) -> str:
    dt = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _signal_ev(name, stype, addr=111, ts=None, localised=None,
               system="Test System"):
    ev = {
        "timestamp": ts or _ts(1),
        "event": "FSSSignalDiscovered",
        "SystemAddress": addr,
        "SignalName": name,
        "SignalType": stype,
    }
    if localised is not None:
        ev["SignalName_Localised"] = localised
    return ev


def _location_ev(system="Test System", addr=111, ts=None, **extra):
    ev = {
        "timestamp": ts or _ts(2),
        "event": "Location",
        "StarSystem": system,
        "SystemAddress": addr,
        "Docked": False,
    }
    ev.update(extra)
    return ev


class _JournalCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def write_journal(self, name, events, mtime=None, broken_tail=False):
        path = self.dir / name
        lines = [json.dumps(ev, ensure_ascii=False) for ev in events]
        if broken_tail:
            lines.append("{not json")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def read(self, **kwargs):
        return read_system_state(journal_dir=str(self.dir), **kwargs)


class TestSignalDedupAndGroups(_JournalCase):
    def test_dedup_by_signal_name_keeps_freshest(self):
        ts_old, ts_new = _ts(30), _ts(2)
        self.write_journal("Journal.20260101.000000.01.log", [
            _signal_ev("sig_a", "Generic", ts=ts_old, localised="Старое имя"),
            _signal_ev("sig_a", "Generic", ts=ts_new, localised="Новое имя"),
        ])
        state = self.read(system_address=111, system_name="Test System")
        poi = next(g for g in
                   summarize_system(state)["signals_by_group"]
                   if g["key"] == "poi")
        self.assertEqual(len(poi["items"]), 1)
        item = poi["items"][0]
        self.assertEqual(item["label"], "Новое имя")
        self.assertEqual(item["signal_name"], "sig_a")
        self.assertEqual(item["timestamp"], ts_new)
        expected_age = format_age_ru(age_hours_from_iso(ts_new))
        self.assertEqual(item["age_text"], expected_age)
        self.assertNotEqual(item["age_text"], "нет даты")

    def test_group_distribution_and_uss_caveat(self):
        self.write_journal("Journal.20260101.000000.01.log", [
            _signal_ev("ring_1", "ResourceExtraction"),
            _signal_ev("uss_1", "USS"),
            _signal_ev("outpost_1", "Outpost"),
            _signal_ev("carrier_1", "FleetCarrier"),
            _signal_ev("future_1", "FutureSignalX"),
        ])
        summary = summarize_system(self.read(system_address=111))
        groups = {g["key"]: g for g in summary["signals_by_group"]}
        self.assertEqual([g["key"] for g in summary["signals_by_group"]],
                         ["mining", "poi", "carriers", "uss", "other"])
        self.assertEqual([i["signal_type"] for i in groups["mining"]["items"]],
                         ["ResourceExtraction"])
        self.assertEqual([i["signal_type"] for i in groups["poi"]["items"]],
                         ["Outpost"])
        self.assertEqual(
            [i["signal_type"] for i in groups["carriers"]["items"]],
            ["FleetCarrier"])
        self.assertEqual([i["signal_name"] for i in groups["uss"]["items"]],
                         ["uss_1"])
        self.assertIn("future_1",
                      [i["signal_name"] for i in groups["other"]["items"]])
        caveat = groups["uss"]["caveat"].lower()
        self.assertIn("не гарантированный бой", caveat)
        for group in summary["signals_by_group"]:
            for item in group["items"]:
                self.assertTrue(
                    "distance_ls" not in item or item["distance_ls"] is None)
        notes_text = "\n".join(summary["notes"])
        self.assertIn("световых секундах", notes_text)
        self.assertIn("не подставляет", notes_text)


class TestSystemFilter(_JournalCase):
    def test_foreign_system_address_ignored(self):
        self.write_journal("Journal.20260101.000000.01.log", [
            _signal_ev("mine_1", "ResourceExtraction", addr=222,
                       localised="Чужая система"),
            _signal_ev("mine_2", "ResourceExtraction", addr=111,
                       localised="Своя система"),
        ])
        summary = summarize_system(self.read(system_address=111))
        labels = [i["label"] for g in summary["signals_by_group"]
                  for i in g["items"]]
        self.assertEqual(labels, ["Своя система"])

    def test_system_detected_from_last_location(self):
        self.write_journal("Journal.20260101.000000.01.log", [
            _location_ev(system="Hip 97950", addr=255, ts=_ts(5)),
            _signal_ev("sig_here", "Generic", addr=255, ts=_ts(4)),
            _signal_ev("sig_there", "Generic", addr=999, ts=_ts(3)),
        ])
        state = self.read()
        self.assertEqual(state["system_address"], "255")
        self.assertEqual(state["system_name"], "Hip 97950")
        summary = summarize_system(state)
        labels = [i["signal_name"] for g in summary["signals_by_group"]
                  for i in g["items"]]
        self.assertEqual(labels, ["sig_here"])


class TestFileOrderAndRobustness(_JournalCase):
    def test_old_new_merge_broken_tail(self):
        now = time.time()
        ts_old, ts_new = _ts(50), _ts(1)
        self.write_journal(
            "Journal.20260101.000000.01.log",
            [_signal_ev("sig_a", "Generic", ts=ts_old, localised="Старый лейбл")],
            mtime=now - 10000)
        self.write_journal(
            "Journal.20260102.000000.01.log",
            [
                _signal_ev("sig_a", "Generic", ts=ts_new,
                           localised="Новый лейбл"),
                {"timestamp": ts_new, "event": "FSSAllBodiesFound",
                 "SystemAddress": 111, "Count": 7},
            ],
            mtime=now - 100, broken_tail=True)
        state = self.read(system_address=111)
        self.assertEqual(state["files_read"],
                         ["Journal.20260101.000000.01.log",
                          "Journal.20260102.000000.01.log"])
        summary = summarize_system(state)
        poi = next(g for g in summary["signals_by_group"] if g["key"] == "poi")
        self.assertEqual(len(poi["items"]), 1)
        self.assertEqual(poi["items"][0]["label"], "Новый лейбл")
        self.assertTrue(summary["fss_summary"]["all_bodies_found"])
        self.assertEqual(summary["fss_summary"]["all_bodies_count"], 7)

    def test_missing_dir_is_safe(self):
        state = read_system_state(journal_dir=str(self.dir / "no_such_dir"))
        self.assertEqual(state["files_read"], [])
        self.assertEqual(state["unavailable_note"], UNAVAILABLE_NOTE)
        summary = summarize_system(state)
        for group in summary["signals_by_group"]:
            self.assertEqual(group["items"], [])
        self.assertIn("не найдены", "\n".join(summary["notes"]))

    def test_empty_dir_is_safe(self):
        state = self.read()
        self.assertEqual(state["files_read"], [])
        self.assertEqual(state["unavailable_note"], UNAVAILABLE_NOTE)


class TestCanaryBodyEvents(_JournalCase):
    def test_fssbodyscan_and_saascan_complete(self):
        ts1, ts2 = _ts(10), _ts(5)
        self.write_journal("Journal.20260101.000000.01.log", [
            {"timestamp": ts1, "event": "FSSBodyScan",
             "SystemAddress": 111, "BodyName": "Body A"},
            {"timestamp": ts2, "event": "FSSBodyScan",
             "SystemAddress": 111, "BodyName": "Body A"},
            {"timestamp": ts2, "event": "SAAScanComplete",
             "SystemAddress": 111, "BodyName": "Body B"},
        ])
        state = self.read(system_address=111)
        summary = summarize_system(state)
        self.assertEqual(summary["scanned_bodies"], ["Body A"])
        self.assertEqual(summary["dss_completed_bodies"], ["Body B"])
        notes_text = "\n".join(summary["notes"])
        self.assertIn("не встречались", notes_text)
        self.assertIn("канареечных", notes_text)

    def test_no_body_scan_means_empty_lists(self):
        self.write_journal("Journal.20260101.000000.01.log", [
            _signal_ev("sig_a", "Generic"),
        ])
        summary = summarize_system(self.read(system_address=111))
        self.assertEqual(summary["scanned_bodies"], [])
        self.assertEqual(summary["dss_completed_bodies"], [])


class TestStationsAndMissions(_JournalCase):
    def test_missions_for_system_format(self):
        missions = [
            {"mission_id": 1, "destination_system": "Leestjauy"},
            {"mission_id": 2, "destination_system": "  leeSTJAUy "},
            {"mission_id": 3, "destination_system": "Other"},
            {"mission_id": 4, "destination_system": None},
            "не словарь",
        ]
        picked = missions_for_system(missions, "leestjauy")
        self.assertEqual([m["mission_id"] for m in picked], [1, 2])
        self.assertEqual(missions_for_system([], "Leestjauy"), [])
        self.assertEqual(missions_for_system(None, "Leestjauy"), [])
        self.assertEqual(missions_for_system(missions, None), [])

    def test_summarize_missions_none_vs_list(self):
        self.write_journal("Journal.20260101.000000.01.log", [
            _location_ev(system="Leestjauy", addr=111),
        ])
        state = self.read()
        summary_none = summarize_system(state, active_missions=None)
        self.assertIsNone(summary_none["missions"])
        self.assertIsNone(summary_none["missions_count"])
        self.assertIn("не передан", summary_none["missions_note"])
        missions = [
            {"mission_id": 1, "destination_system": "Leestjauy"},
            {"mission_id": 2, "destination_system": "Hip 97950"},
        ]
        summary = summarize_system(state, active_missions=missions)
        self.assertEqual(summary["missions_count"], 1)
        self.assertEqual(summary["missions"][0]["mission_id"], 1)
        summary_empty = summarize_system(state, active_missions=[])
        self.assertEqual(summary_empty["missions"], [])
        self.assertEqual(summary_empty["missions_count"], 0)

    def test_stations_none_vs_list(self):
        self.write_journal("Journal.20260101.000000.01.log", [
            _location_ev(system="Leestjauy", addr=111),
        ])
        state = self.read()
        summary_none = summarize_system(state)
        self.assertIsNone(summary_none["known_stations"])
        self.assertIsNone(summary_none["stations_count"])
        self.assertEqual(summary_none["stations_source_note"],
                         "данные списка станций не переданы")
        stations = [
            {"StarSystem": "Leestjauy", "Name": "Своя станция"},
            {"StarSystem": "Hip 97950", "Name": "Чужая станция"},
        ]
        summary = summarize_system(state, known_stations=stations,
                                   stations_source_note="мой кэш")
        self.assertEqual(summary["stations_count"], 1)
        self.assertEqual(summary["known_stations"][0]["Name"],
                         "Своя станция")
        self.assertEqual(summary["stations_source_note"], "мой кэш")


class TestQuickOverviewAndNetworkBan(_JournalCase):
    def test_quick_fields_from_location(self):
        self.write_journal("Journal.20260101.000000.01.log", [
            {"timestamp": _ts(3), "event": "SupercruiseEntry",
             "StarSystem": "Test System", "SystemAddress": 111},
            _location_ev(system="Test System", addr=111, ts=_ts(2),
                         SystemGovernment="Dictatorship",
                         SystemGovernment_Localised="Диктатура",
                         SystemSecurity_Localised="Низкий",
                         SystemEconomy_Localised="Туризм",
                         SystemAllegiance="Federation",
                         Population=1234567,
                         Docked=True, StationName="Test Port",
                         StationType="Orbis", DistFromStarLS=300.0),
            _signal_ev("sig_a", "Generic"),
        ])
        state = self.read(system_address=111)
        summary = summarize_system(state)
        fields = {f["field"]: f for f in
                  summary["quick_overview"]["fields"]}
        self.assertEqual(fields["government"]["value"], "Диктатура")
        self.assertIn("Location", fields["government"]["source"])
        self.assertEqual(fields["security"]["value"], "Низкий")
        self.assertEqual(fields["economy"]["value"], "Туризм")
        self.assertEqual(fields["population"]["value"], 1234567)
        self.assertEqual(fields["station"]["value"], "Test Port")
        self.assertEqual(fields["dist_from_star_ls"]["value"], 300.0)
        self.assertIn("supercruise_entry", fields)
        for field in fields.values():
            self.assertTrue(field["source"])

    def test_state_helpers_pure(self):
        state = create_state()
        self.assertIsNone(state["system_address"])
        ingest_event(state, _signal_ev("sig_a", "USS", addr=111))
        self.assertIn("sig_a", state["signals_by_name"])
        ingest_event(state, None)
        ingest_event(None, _signal_ev("sig_b", "USS"))

    def test_no_network_used(self):
        self.write_journal("Journal.20260101.000000.01.log", [
            _location_ev(system="Test System", addr=111,
                         SystemGovernment_Localised="Диктатура"),
            _signal_ev("sig_a", "ResourceExtraction"),
            {"timestamp": _ts(1), "event": "FSSDiscoveryScan",
             "SystemAddress": 111, "Progress": 100.0, "BodyCount": 5,
             "NonBodyCount": 3},
        ])
        with mock.patch("socket.socket",
                        side_effect=AssertionError("сеть запрещена")):
            state = read_system_state(journal_dir=str(self.dir),
                                      system_address=111)
            summary = summarize_system(
                state,
                known_stations=[{"StarSystem": "Test System"}],
                active_missions=[{"mission_id": 1,
                                  "destination_system": "Test System"}])
        self.assertEqual(summary["fss_summary"]["progress_pct"], 100.0)
        self.assertTrue(summary["fss_summary"]["has_scan"])
        self.assertEqual(summary["missions_count"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)