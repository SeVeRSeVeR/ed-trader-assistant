"""Тесты app/age_scale.py (06B волна 2A, пункт 4): пороги 6/24 ч, формулировки
«что за время показано» на всех source_kind, неизвестная метка -> unknown.

Запуск: из корня `python -m pytest app/tests/test_age_scale.py -q` или
`python app/tests/test_age_scale.py` (run_all.py)."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.age_scale import (AGE_LABELS, FRESH_LIMIT_H, SOURCE_DOWNLOAD,  # noqa: E402
                           SOURCE_DUMP_DATE, SOURCE_FAST_TTL, SOURCE_KINDS,
                           SOURCE_MARKET_PRICE, SOURCE_REGION_SYNC,
                           SOURCE_TIME_DESC, STALE_LIMIT_H,
                           age_flag, age_label, age_text, age_tooltip)

NOW = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)


def _ts(hours_ago: float) -> str:
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_thresholds():
    assert FRESH_LIMIT_H == 6.0 and STALE_LIMIT_H == 24.0
    assert age_flag(None) == "unknown"
    assert age_flag(0.0) == "fresh"
    assert age_flag(5.9) == "fresh"          # < 6 ч — свежие
    assert age_flag(6.0) == "aged"           # граница 6 ч — возможно устарело
    assert age_flag(23.9) == "aged"
    assert age_flag(24.0) == "aged"          # граница 24 ч — ещё возможно
    assert age_flag(24.1) == "stale"         # > 24 ч — устарело


def test_labels_on_all_source_kinds():
    expected = {"fresh": "свежие", "aged": "возможно устарело",
                "stale": "устарело"}
    cases = [(0.5, "fresh"), (12.0, "aged"), (30.0, "stale")]
    for kind in SOURCE_KINDS:
        for hours, flag in cases:
            a = age_label(kind, _ts(hours), NOW)
            assert a.source_kind == kind
            assert a.flag == flag, (kind, hours, a.flag)
            assert a.label == expected[flag] == AGE_LABELS[flag]
            assert a.age_hours is not None \
                and abs(a.age_hours - hours) < 0.01
            # тултип содержит формулировку «что за время показано» И возраст
            assert SOURCE_TIME_DESC[kind] in a.tooltip
            assert "%s назад" % _fmt_h(hours) in a.tooltip


def _fmt_h(hours: float) -> str:
    from app.equipment_engine import format_age_ru
    return format_age_ru(hours)


def test_tooltip_wording_per_source():
    assert "price_ts" in age_tooltip(SOURCE_MARKET_PRICE)
    assert "скачивания" in age_tooltip(SOURCE_DOWNLOAD)
    assert "синхронизации региона" in age_tooltip(SOURCE_REGION_SYNC)
    assert "fast-TTL" in age_tooltip(SOURCE_FAST_TTL)
    # Вердикт 05 §3.2 п.1: явный якорь на новый вид SOURCE_DUMP_DATE
    # (строки из локальной базы — время снимка данных Spansh).
    assert SOURCE_DUMP_DATE in SOURCE_KINDS
    assert "снимка данных Spansh" in age_tooltip(SOURCE_DUMP_DATE)
    assert "когда Spansh выгрузил цены" in SOURCE_TIME_DESC[SOURCE_DUMP_DATE]
    for kind in SOURCE_KINDS:
        assert len(SOURCE_TIME_DESC[kind]) > 10


def test_unknown_and_broken_ts():
    for kind in SOURCE_KINDS:
        a_none = age_label(kind, None, NOW)
        assert a_none.flag == "unknown" and a_none.label == "возраст неизвестен"
        assert a_none.age_hours is None
        assert "отсутствует или не разобрана" in a_none.tooltip
        a_bad = age_label(kind, "не время", NOW)
        assert a_bad.flag == "unknown"
        a_empty = age_label(kind, "   ", NOW)
        assert a_empty.flag == "unknown"


def test_age_text():
    t = age_text(SOURCE_MARKET_PRICE, _ts(3.0), NOW)
    assert t.startswith("свежие, ")
    assert age_text(SOURCE_REGION_SYNC, None, NOW) == "возраст неизвестен"
    assert age_text(SOURCE_FAST_TTL, _ts(30.0), NOW).startswith("устарело, ")


def test_unknown_source_kind_rejected():
    for bad in ("", "market", "PRICE_TS", None):
        try:
            age_label(bad, _ts(1.0), NOW)
            raise AssertionError("ожидался ValueError для %r" % (bad,))
        except ValueError:
            pass


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("ok:", t.__name__)
    print("AGE SCALE: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())