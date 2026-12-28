"""Синхронизация статики модулей и реестров ID.

Источники:
  1. EDCD/coriolis-data (ветка develop, zip) -> data/coriolis/{modules,ships}/
     Характеристики модулей (cost/mass/power/damage/range...) и слоты кораблей.
     Данные — собственность Frontier Developments (лицензия NOASSERTION, GAPS ED-6).
  2. EDCD/FDevIDs (master, raw CSV) -> data/fdevids/
     Реестры: outfitting.csv, shipyard.csv, commodity.csv, economy.csv.
"""
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sync_common as sc

SOURCE = "coriolis_modules"
ZIP_URL = "https://github.com/EDCD/coriolis-data/archive/refs/heads/develop.zip"
DEST = sc.DATA / "coriolis"

FDEVIDS_SOURCE = "fdevids_csv"
FDEVIDS_RAW = "https://raw.githubusercontent.com/EDCD/FDevIDs/master/"
FDEVIDS_FILES = ["outfitting.csv", "shipyard.csv", "commodity.csv", "economy.csv"]
FDEVIDS_DEST = sc.DATA / "fdevids"


def sync_coriolis():
    sc.log(SOURCE, "start: download zip " + ZIP_URL)
    with tempfile.TemporaryDirectory() as tmp:
        zpath = Path(tmp) / "coriolis.zip"
        size = sc.http_download(ZIP_URL, zpath)
        sc.log(SOURCE, "zip downloaded: %.1f MiB" % (size / 1048576))
        with zipfile.ZipFile(zpath) as z:
            names = z.namelist()
            root = names[0].split("/")[0] + "/"
            wanted = [n for n in names if n.startswith(root + "modules/") or n.startswith(root + "ships/")]
            if not wanted:
                raise ValueError("в архиве не найдены modules/ или ships/")
            z.extractall(Path(tmp) / "x", members=wanted)
        src_root = Path(tmp) / "x" / root
        if DEST.exists():
            shutil.rmtree(DEST)
        DEST.mkdir(parents=True)
        counts = {}
        for sub in ("modules", "ships"):
            s = src_root / sub
            if s.is_dir():
                shutil.copytree(s, DEST / sub)
                counts[sub] = sum(1 for p in (DEST / sub).rglob("*") if p.is_file())
            else:
                counts[sub] = 0
    sc.mark(SOURCE, "ok", modules=counts["modules"], ships=counts["ships"], path=str(DEST.relative_to(sc.ROOT)))
    sc.log(SOURCE, "ok: modules=%d ships=%d -> %s" % (counts["modules"], counts["ships"], DEST.relative_to(sc.ROOT)))


def sync_fdevids():
    sc.log(FDEVIDS_SOURCE, "start: download CSV from " + FDEVIDS_RAW)
    FDEVIDS_DEST.mkdir(parents=True, exist_ok=True)
    total = 0
    for name in FDEVIDS_FILES:
        raw = sc.http_get(FDEVIDS_RAW + name, timeout=60)
        (FDEVIDS_DEST / name).write_bytes(raw)
        rows = raw.decode("utf-8").count("\n") - 1
        total += rows
        sc.log(FDEVIDS_SOURCE, "%s: %d строк" % (name, rows))
    sc.mark(FDEVIDS_SOURCE, "ok", files=len(FDEVIDS_FILES), rows=total, path=str(FDEVIDS_DEST.relative_to(sc.ROOT)))
    sc.log(FDEVIDS_SOURCE, "ok: %d файлов, %d строк" % (len(FDEVIDS_FILES), total))


def main():
    rc = 0
    try:
        sync_coriolis()
    except Exception as e:
        sc.mark(SOURCE, "error", error=sc.flat(str(e)))
        sc.log(SOURCE, "error: %s" % e, "ERROR")
        rc = 1
    try:
        sync_fdevids()
    except Exception as e:
        sc.mark(FDEVIDS_SOURCE, "error", error=sc.flat(str(e)))
        sc.log(FDEVIDS_SOURCE, "error: %s" % e, "ERROR")
        rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())