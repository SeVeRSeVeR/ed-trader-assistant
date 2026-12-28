"""Синхронизация статики кораблей: EDCommons facts/ships.json -> data/ed_commons/.

Источник: https://github.com/uruskan/EDCommons (raw, main).
Внимание: у репозитория нет LICENSE-файла (GAPS ED-6) — данные использовать
с осторожностью; при появлении условий использования зафиксировать в docs/sources.md.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sync_common as sc

SOURCE = "ed_commons_ships"
URL = "https://raw.githubusercontent.com/uruskan/EDCommons/main/facts/ships.json"
DEST = sc.DATA / "ed_commons" / "ships.json"
REQUIRED_FIELDS = {"id", "name", "manufacturer", "pad_size", "hull_mass_t"}


def main():
    sc.log(SOURCE, "start: download " + URL)
    try:
        raw = sc.http_get(URL, timeout=60)
        ships = json.loads(raw.decode("utf-8"))
        if not isinstance(ships, list):
            raise ValueError("ожидался список кораблей, получен %s" % type(ships).__name__)
        missing = [f for f in REQUIRED_FIELDS if f not in ships[0]]
        if missing:
            raise ValueError("отсутствуют поля: %s" % missing)
        DEST.parent.mkdir(parents=True, exist_ok=True)
        DEST.write_bytes(raw)
        sc.mark(SOURCE, "ok", path=str(DEST.relative_to(sc.ROOT)), ships=len(ships))
        sc.log(SOURCE, "ok: %d кораблей -> %s" % (len(ships), DEST.relative_to(sc.ROOT)))
        return 0
    except Exception as e:
        sc.mark(SOURCE, "error", error=sc.flat(str(e)))
        sc.log(SOURCE, "error: %s" % e, "ERROR")
        return 1


if __name__ == "__main__":
    sys.exit(main())