"""Тесты app/mining_trade_bridge.py (06B волна 2A, пункт 1, F-MI-3):
предзаполнение «Продать найденный минерал» — товар/система сбыта из MiningOffer,
точка отсчёта из журнала (НЕ комбо настроек); пустой сбыт -> честное сообщение
без перехода. Журнал — временный каталог (реальный журнал не читается).

Запуск: из корня `python -m pytest app/tests/test_mining_trade_bridge.py -q`
или `python app/tests/test_mining_trade_bridge.py` (run_all.py)."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.mining_engine import MiningOffer  # noqa: E402
from app.mining_trade_bridge import (anchor_from_journal,  # noqa: E402
                                     build_sell_prefill, prefill_from_journal)


def _offer(**over) -> MiningOffer:
    base = dict(
        system_name="HIP 97950", planet_name="HIP 97950 A 1",
        ring_name="Ring A", ring_type="Metallic", reserve_level="Pristine",
        distance_ly=12.0, target_mineral="Лепидолит", symbol="Lepidolite",
        hotspot_count=3, x=0.0, y=0.0, z=0.0,
        sell_station_name="Chamberlain's Rest", sell_system_name="HIP 97950",
        sell_price=5200, sell_distance_ly=2.5, demand=1200, volume_t=60.0,
        revenue_cr=312000.0, time_min=45.0, cr_per_h=416000.0,
        sell_jumps=1,
    )
    base.update(over)
    return MiningOffer(**base)


ANCHOR = {"system": "HIP 97950", "station": "Chamberlain's Rest",
          "docked": True, "timestamp": "2026-12-28T08:00:00Z",
          "journal_file": "Journal.2026-12-28T080000.01.log"}


def test_prefill_ok_with_journal_anchor():
    r = build_sell_prefill(_offer(), ANCHOR)
    assert r["ok"] is True
    assert r["commodity"] == "Лепидолит"
    assert r["commodity_symbol"] == "Lepidolite"
    assert r["sell_system"] == "HIP 97950"
    assert r["sell_station"] == "Chamberlain's Rest"
    assert r["sell_price_cr"] == 5200
    assert r["sell_jumps"] == 1
    assert r["anchor"] == ANCHOR
    assert r["anchor_available"] is True
    # точка отсчёта в сообщении — позиция из журнала
    assert "журнал" in r["message"] and "HIP 97950" in r["message"]


def test_empty_sell_no_transition():
    # нет системы сбыта
    r = build_sell_prefill(_offer(sell_system_name=""), ANCHOR)
    assert r["ok"] is False
    assert "сбыт" in r["message"].lower() or "сбытов" in r["message"].lower()
    assert "не выполняется" in r["message"]
    # нет цены сбыта
    r2 = build_sell_prefill(_offer(sell_price=0), ANCHOR)
    assert r2["ok"] is False
    assert "цена" in r2["message"].lower()
    # нет товара
    r3 = build_sell_prefill(_offer(target_mineral="  "), ANCHOR)
    assert r3["ok"] is False
    assert "минерал" in r3["message"].lower()


def test_anchor_optional_but_honest():
    r = build_sell_prefill(_offer(), None)
    assert r["ok"] is True
    assert r["anchor_available"] is False and r["anchor"] is None
    assert "недоступна" in r["message"]


def test_bad_offer_raises():
    try:
        build_sell_prefill(None)
        raise AssertionError("ожидался ValueError")
    except ValueError:
        pass


def test_anchor_from_journal_tmp():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        assert anchor_from_journal(d) is None  # пустой каталог -> None
        journal = d / "Journal.2026-12-28T100000.01.log"
        journal.write_text(json.dumps({
            "timestamp": "2026-12-28T10:00:00Z", "event": "FSDJump",
            "StarSystem": "Alpha Centauri"}) + "\n" + json.dumps({
            "timestamp": "2026-12-28T10:05:00Z", "event": "Docked",
            "StarSystem": "Alpha Centauri", "StationName": "Hamilton Hub",
            "MarketID": 128049284}) + "\n", encoding="utf-8")
        loc = anchor_from_journal(d)
        assert loc is not None
        assert loc["system"] == "Alpha Centauri"
        assert loc["station"] == "Hamilton Hub"
        # мост: точка отсчёта из журнала попадает в предзаполнение
        r = prefill_from_journal(_offer(), journal_dir=d)
        assert r["ok"] is True and r["anchor_available"] is True
        assert r["anchor"]["system"] == "Alpha Centauri"
        # журнал пуст -> предзаполнение без точки отсчёта, но честное сообщение
        with tempfile.TemporaryDirectory() as td2:
            r2 = prefill_from_journal(_offer(), journal_dir=Path(td2))
            assert r2["ok"] is True and r2["anchor_available"] is False


def main() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("ok:", t.__name__)
    print("MINING TRADE BRIDGE: PASS (%d тестов)" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())