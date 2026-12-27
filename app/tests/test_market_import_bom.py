"""Юнит-тест R72-4 (этап 07): Market.json читается с encoding="utf-8-sig" —
файл И С BOM, и без BOM парсится load_market_json (гигиена как у чтения
Status/Cargo.json в journal_tracker.read_json_file, тоже utf-8-sig).

Без сети; файлы — tmp. Запуск из корня проекта:
    python app/tests/test_market_import_bom.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_MARKET = {
    "timestamp": "2026-12-27T09:00:00Z",
    "StationName": "Test Port",
    "StarSystem": "TestSys",
    "MarketID": 123456,
    "Items": [
        {"id": 128671854, "Name": "Gold", "BuyPrice": 100, "SellPrice": 0,
         "Stock": 10, "Demand": 0},
    ],
}


def main() -> int:
    checks = 0

    def ok(cond, msg):
        nonlocal checks
        assert cond, "FAIL: %s" % msg
        checks += 1

    from app import market_import

    with tempfile.TemporaryDirectory() as td:
        raw = json.dumps(_MARKET, ensure_ascii=False).encode("utf-8")

        p_bom = Path(td) / "Market_bom.json"
        p_bom.write_bytes(b"\xef\xbb\xbf" + raw)
        data_bom = market_import.load_market_json(p_bom)
        ok(data_bom is not None
           and data_bom.get("StationName") == "Test Port"
           and data_bom.get("StarSystem") == "TestSys"
           and isinstance(data_bom.get("Items"), list)
           and len(data_bom["Items"]) == 1,
           "R72-4: Market.json С BOM парсится (utf-8-sig): StationName/Items "
           "прочитаны корректно")

        p_plain = Path(td) / "Market_plain.json"
        p_plain.write_bytes(raw)
        data_plain = market_import.load_market_json(p_plain)
        ok(data_plain is not None
           and data_plain.get("StationName") == "Test Port",
           "Market.json БЕЗ BOM парсится так же (обратная совместимость)")

        p_broken = Path(td) / "Market_broken.json"
        p_broken.write_bytes(b"\xef\xbb\xbf{not json")
        ok(market_import.load_market_json(p_broken) is None,
           "битый JSON (даже с BOM) -> None, без исключения")

    print("OK test_market_import_bom: %d checks" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())