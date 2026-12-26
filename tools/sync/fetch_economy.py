"""Синхронизация экономики: Spansh API -> data/economy/snapshots/<дата>/.

API (проверено 2026-12-27, GAPS/sources.md №2):
  GET /api/search/systems?q=<имя>   -> id64 системы
  GET /api/dump/{id64}              -> system: stations[].market.commodities
                                       (buyPrice/sellPrice/demand/supply),
                                       factions, primaryEconomy; поле date = свежесть данных.
Системы для загрузки — список имён в data/economy/systems.json (создаётся с ["Sol"],
расширяйте по мере необходимости). Пауза между системами 2 с (rate-limit не документирован,
GAPS ED-8). Снимки по правилам docs/db-rules.md: snapshots/<дата>/ + latest.txt.
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sync_common as sc

SOURCE = "spansh_economy"
BASE = "https://spansh.co.uk/api"
SYSTEMS_FILE = sc.DATA / "economy" / "systems.json"
SNAPSHOTS = sc.DATA / "economy" / "snapshots"
LATEST = sc.DATA / "economy" / "latest.txt"
PAUSE_S = 2.0
STALE_DAYS = 2


def slug(name):
    return "".join(c if c.isalnum() else "_" for c in name).strip("_").lower()


def default_systems():
    SYSTEMS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SYSTEMS_FILE.write_text(json.dumps(["Sol"], ensure_ascii=False, indent=2), encoding="utf-8")
    sc.log(SOURCE, "создан список систем по умолчанию: %s" % SYSTEMS_FILE.relative_to(sc.ROOT))
    return ["Sol"]


def load_systems():
    if not SYSTEMS_FILE.exists():
        return default_systems()
    try:
        names = json.loads(SYSTEMS_FILE.read_text(encoding="utf-8"))
        if not isinstance(names, list) or not names:
            raise ValueError("systems.json должен быть непустым списком имён")
        return names
    except Exception as e:
        sc.log(SOURCE, "systems.json некорректен (%s), использую [Sol]" % e, "WARN")
        return ["Sol"]


def fetch_system(name, snap_date):
    res = sc.http_get_json("%s/search/systems?q=%s" % (BASE, name.replace(" ", "%20")))
    results = res.get("results") or []
    match = next((r for r in results if r.get("name") == name), None)
    if match is None and results:
        match = results[0]
        sc.log(SOURCE, "'%s': точного совпадения нет, беру '%s'" % (name, match.get("name")), "WARN")
    if match is None:
        raise ValueError("система '%s' не найдена в поиске Spansh" % name)
    id64 = match["id64"]
    dump = sc.http_get_json("%s/dump/%d" % (BASE, id64), timeout=90)
    system = dump.get("system") or {}
    stations = system.get("stations") or []
    n_commodities = sum(len((s.get("market") or {}).get("commodities") or []) for s in stations)
    out_dir = SNAPSHOTS / snap_date
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / ("%s_%d.json" % (slug(name), id64))
    out_file.write_text(json.dumps(dump, ensure_ascii=False), encoding="utf-8")
    data_date = system.get("date", "")
    return {
        "name": name, "id64": id64, "stations": len(stations),
        "commodities": n_commodities, "data_date": data_date,
        "file": str(out_file.relative_to(sc.ROOT)),
    }


def main():
    systems = load_systems()
    snap_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    sc.log(SOURCE, "start: %d систем, снимок %s" % (len(systems), snap_date))
    ok, errors, dates = 0, [], []
    for i, name in enumerate(systems):
        try:
            info = fetch_system(name, snap_date)
            ok += 1
            if info["data_date"]:
                dates.append(info["data_date"])
            sc.log(SOURCE, "%s: станции=%d commodities=%d данные от %s -> %s"
                   % (name, info["stations"], info["commodities"], info["data_date"], info["file"]))
            if i < len(systems) - 1:
                import time
                time.sleep(PAUSE_S)
        except Exception as e:
            errors.append(name)
            sc.log(SOURCE, "%s: error %s" % (name, e), "ERROR")
    if ok:
        latest_date = max(dates) if dates else snap_date
        LATEST.parent.mkdir(parents=True, exist_ok=True)
        LATEST.write_text(latest_date + "\n", encoding="utf-8")
        stale = (datetime.now(timezone.utc) - datetime.fromisoformat(latest_date.replace("Z", "+00:00"))).days
        if stale > STALE_DAYS:
            sc.log(SOURCE, "данные устарели: %s (%d дн.)" % (latest_date, stale), "WARN")
        status = "ok" if not errors else "partial"
        sc.mark(SOURCE, status, systems_ok=ok, systems_failed=errors,
                snapshot=snap_date, data_date=latest_date,
                path=str(SNAPSHOTS.relative_to(sc.ROOT)))
        sc.log(SOURCE, "%s: %d/%d систем, данные от %s" % (status, ok, len(systems), latest_date))
        return 0 if not errors else 2
    sc.mark(SOURCE, "error", error="все системы не загружены")
    sc.log(SOURCE, "error: не загружена ни одна система", "ERROR")
    return 1


if __name__ == "__main__":
    sys.exit(main())