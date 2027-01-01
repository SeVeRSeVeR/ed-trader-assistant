"""Синхронизация наличия кораблей (shipyard) и модулей (outfitting) на станциях Spansh.

Запуск CLI:
  python tools/sync/fetch_equipment.py --anchor "HIP 97950" --radius 20 --pages 25
  python tools/sync/fetch_equipment.py --anchor "HIP 97950" --only-system --force

Источник (проверен живыми запросами и OpenAPI 2026-12-27, см. docs/equipment_market_and_fits.md):
- GET https://spansh.co.uk/api/search/systems?q=... — координаты системы-якоря
  (только точное совпадение имени без учёта регистра);
- POST https://spansh.co.uk/api/stations/search — станции со списками `modules`
  и `ships` и временами подтверждения `outfitting_updated_at` / `shipyard_updated_at`.
  Размер страницы до 200 проверен живьём (size=200 возвращает 200 записей);
  пагинация 0-индексная (page=0 — первая страница). Поле `count` у Spansh упирается
  в потолок 10000 (Elasticsearch), поэтому цикл останавливается по фактическому
  числу возвращённых строк (< size или пустая страница), а не по `count`.

Два серверных фильтра (замер живьём 2026-12-27 в сфере 20 ly от HIP 97950):
- фаза 1 `has_outfitting=True`: 235 станций с магазином (верфь на Spansh обычно
  идёт вместе с outfitting — их списки `ships` берутся из тех же строк). Выгрузка
  только нужных станций вместо ВСЕХ станций сферы (~1250 станций, 7 страниц,
  ~163 с живьём) резко сокращает скачивание (~30 МБ JSON и 2 страницы);
- фаза 2 `has_shipyard=True, has_outfitting=False`: редкие станции с верфью, но
  без магазина модулей (в тестовой сфере 0 шт., запрос ~0.5 с). Объединённые
  строки дедуплицируются по `market_id`, затем нормализуются extract_stations.

Сеть — ТОЛЬКО в этом скрипте. Приложение вызывает его подпроцессом через
sync_service.fetch_equipment_data и сохраняет срез в local_cache.db.

Поле `services` станции (Material Trader, W3-J3, разведка 2027-01-02, 5
запросов к spansh.co.uk из 6 разрешённых): в ответах POST /api/stations/search
записи станций НЕ содержат поля services (зафиксированы ключи записи), а
неизвестные ключи фильтров Spansh молча игнорируются (HTTP 200, count без
изменений — контрольный запрос с заведомо ложным ключом). Серверный фильтр по
услуге поэтому НЕ подтверждён и не используется: `services` нормализуется
defensively (список строк -> строки; список словарей -> ключ name/service;
иное/отсутствие -> []), фильтрация по услуге выполняется локально по полю
`services` возвращённых станций (app/material_trader.py).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sync_common as sc  # noqa: E402

SOURCE = "equipment_spansh"
SPANSH = "https://spansh.co.uk"
PAUSE_S = 2.0
REQUEST_TIMEOUT_S = 60
CACHE_TTL_S = 24 * 3600
MAX_SIZE = 200


class EquipmentFetchError(Exception):
    pass


def _default_http(url, payload=None):
    headers = {"User-Agent": sc.UA}
    method = "GET"
    data = None
    if payload is not None:
        method = "POST"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
        headers["Origin"] = SPANSH
        headers["Referer"] = SPANSH + "/stations"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_S) as r:
        body = r.read().decode("utf-8", errors="replace")
        return json.loads(body)


def _with_retries(fn, label, sleep, retries=3, log=None):
    last = None
    for attempt in range(1, retries + 1):
        try:
            return fn()
        except (urllib.error.URLError, urllib.error.HTTPError,
                TimeoutError, json.JSONDecodeError) as e:
            last = e
            if log:
                log("%s: попытка %d/%d не удалась (%s)" % (label, attempt, retries, e),
                    "WARN")
            if isinstance(e, urllib.error.HTTPError) and e.code == 400:
                break
            if attempt < retries:
                sleep(2.0 * attempt)
    raise EquipmentFetchError("%s: %s" % (label, last))


def resolve_system_coords(anchor, http, sleep, log=None):
    import urllib.parse
    q = urllib.parse.quote(anchor.strip())
    url = "%s/api/search/systems?q=%s" % (SPANSH, q)
    data = _with_retries(lambda: http(url, None), "spansh search/systems", sleep, log=log)
    results = (data or {}).get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        raise EquipmentFetchError("spansh search/systems: неожиданный формат ответа")
    want = anchor.strip().lower()
    for r in results:
        if isinstance(r, dict) and str(r.get("name") or "").strip().lower() == want:
            if all(isinstance(r.get(k), (int, float)) for k in ("x", "y", "z")):
                return {"name": r["name"], "x": float(r["x"]), "y": float(r["y"]),
                        "z": float(r["z"]), "id64": r.get("id64")}
    raise EquipmentFetchError(
        "система «%s» не найдена на Spansh (нет точного совпадения имени с координатами)" % anchor)


def build_search_payload(coords, radius_ly, size=MAX_SIZE, page=0,
                         only_system=False, anchor_name=None, extra_filters=None):
    if only_system:
        filters = {"system_name": {"value": str(anchor_name or coords.get("name") or "").strip()}}
    else:
        filters = {"distance": {"min": 0, "max": float(radius_ly)}}
    if extra_filters:
        filters.update(extra_filters)
    return {
        "filters": filters,
        "sort": [{"distance": {"direction": "asc"}}],
        "size": min(MAX_SIZE, max(1, int(size))),
        "page": int(page),
        "reference_coords": {"x": coords["x"], "y": coords["y"], "z": coords["z"]},
    }


def _pos_int(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
        return int(round(v))
    return None


def _opt_int(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
        return int(round(v))
    return None


def services_list(raw):
    """Нормализация списка услуг станции Spansh -> список строк названий.
    Список строк -> строки; список словарей -> значение ключа name/service,
    если строка; иное/отсутствие (в т.ч. None) -> []. Не падает."""
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        elif isinstance(item, dict):
            v = item.get('name') or item.get('service')
            if isinstance(v, str) and v.strip():
                out.append(v.strip())
    return out


def _economy_str(row):
    pe = row.get("primary_economy")
    if isinstance(pe, str) and pe.strip():
        return pe.strip()
    ec = row.get("economies")
    if isinstance(ec, list) and ec:
        e0 = ec[0]
        if isinstance(e0, str):
            return e0
        if isinstance(e0, dict) and e0.get("name"):
            return str(e0["name"])
    return None


def extract_stations(rows, only_system_name=None):
    """Нормализация станций Spansh -> плоские записи с модулями/кораблями.

    Оставляем только станции с outfitting или shipyard (или непустыми списками).
    Модули без price сохраняются с price=None (приложение покажет каталожную с
    пометкой, не выдумывая цену станции). Броня конкретного корпуса получает
    ship_restriction и не участвует в общем поиске модулей."""
    out = []
    want_sys = (only_system_name or "").strip().lower()
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        mid = _opt_int(r.get("market_id")) or r.get("market_id")
        sname = str(r.get("name") or "").strip()
        sysname = str(r.get("system_name") or "").strip()
        if mid is None or not sname or not sysname:
            continue
        if want_sys and sysname.lower() != want_sys:
            continue
        mods_raw = r.get("modules") if isinstance(r.get("modules"), list) else []
        ships_raw = r.get("ships") if isinstance(r.get("ships"), list) else []
        has_o = 1 if r.get("has_outfitting") else 0
        has_s = 1 if r.get("has_shipyard") else 0
        if not (has_o or has_s or mods_raw or ships_raw):
            continue
        mods = []
        for m in mods_raw:
            if not isinstance(m, dict):
                continue
            sym = str(m.get("ed_symbol") or "").strip() or None
            mname = str(m.get("name") or "").strip() or None
            if not sym and not mname:
                continue
            cls_v = _opt_int(m.get("class"))
            rating = str(m.get("rating") or "").strip() or None
            mods.append({
                "symbol": sym, "name": mname, "cls": cls_v, "rating": rating,
                "price": _pos_int(m.get("price")), "arc_price": None,
                "category": m.get("category"),
                "ship_restriction": (str(m.get("ship")).strip()
                                     if m.get("ship") else None),
            })
        ships = []
        for sh in ships_raw:
            if not isinstance(sh, dict) or not sh.get("name"):
                continue
            ships.append({
                "name": str(sh.get("name")).strip(),
                "symbol": (str(sh.get("symbol")).strip() if sh.get("symbol") else None),
                "price": _pos_int(sh.get("price")),
            })
        out.append({
            "market_id": mid, "name": sname, "system_name": sysname,
            "system_id64": r.get("system_id64") if isinstance(r.get("system_id64"), int) else None,
            "x": r.get("system_x") if isinstance(r.get("system_x"), (int, float)) else None,
            "y": r.get("system_y") if isinstance(r.get("system_y"), (int, float)) else None,
            "z": r.get("system_z") if isinstance(r.get("system_z"), (int, float)) else None,
            "distance_ls": r.get("distance_to_arrival")
            if isinstance(r.get("distance_to_arrival"), (int, float)) else None,
            "body_name": str(r.get("body_name")) if r.get("body_name") else None,
            "station_type": str(r.get("type")) if r.get("type") else None,
            "is_planetary": (1 if r.get("is_planetary") else 0)
            if r.get("is_planetary") is not None else None,
            "large_pads": _opt_int(r.get("large_pads")),
            "medium_pads": _opt_int(r.get("medium_pads")),
            "small_pads": _opt_int(r.get("small_pads")),
            "has_outfitting": has_o, "has_shipyard": has_s,
            "economy": _economy_str(r),
            "services": services_list(r.get("services")),
            "outfitting_updated_at": r.get("outfitting_updated_at"),
            "shipyard_updated_at": r.get("shipyard_updated_at"),
            "replace_modules": True, "replace_ships": True,
            "modules": mods, "ships": ships,
        })
    return out


def _query_hash(params):
    blob = json.dumps(params, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha1(blob).hexdigest()[:12]


def cache_file_for(params, cache_dir=None, out=None):
    if out is not None:
        return Path(out)
    d = Path(cache_dir) if cache_dir is not None else (sc.region_cache_dir().parent / "equip")
    return d / ("equip_%s.json" % _query_hash(params))


def load_fresh_cache(path, ph, now, ttl_s=CACHE_TTL_S):
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    meta = (raw or {}).get("meta") or {}
    if meta.get("params_hash") != ph:
        return None
    ts = meta.get("generated_at")
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age = (now - dt).total_seconds()
        if 0 <= age < ttl_s:
            return raw
    except (ValueError, TypeError):
        return None
    return None


PHASE_FILTERS = (
    {"has_outfitting": {"value": True}},
    {"has_shipyard": {"value": True}, "has_outfitting": {"value": False}},
)


def fetch_equipment(anchor, radius_ly=20.0, size=MAX_SIZE, max_pages=25,
                    only_system=False, force=False, cache_dir=None, out=None,
                    http=None, sleep=time.sleep, log=None, mark=None, now=None):
    http = http or _default_http
    log = log or (lambda m, level="INFO": sc.log(SOURCE, m, level))
    mark = mark or (lambda status, **kw: sc.mark(SOURCE, status, **kw))
    now = now or datetime.now(timezone.utc)
    radius_ly = float(radius_ly)
    if radius_ly <= 0:
        raise EquipmentFetchError("radius_ly должен быть > 0")
    size = min(MAX_SIZE, max(1, int(size)))
    max_pages = max(1, min(100, int(max_pages)))
    params = {"anchor": anchor.strip(), "radius_ly": radius_ly,
              "only_system": bool(only_system), "size": size}
    ph = _query_hash(params)
    path = cache_file_for(params, cache_dir, out)
    if not force and not only_system:
        cached = load_fresh_cache(path, ph, now)
        if cached is not None:
            log("кэш станций наличия свежий (TTL 24 ч) — без сети -> %s" % path.name)
            return {"status": "cache_hit", "data": cached, "path": path}

    t0 = time.monotonic()
    coords = resolve_system_coords(anchor, http, sleep, log)
    anchor_exact = coords.get("name") or anchor.strip()
    raw_by_mid = {}
    pages_done = 0
    for pf in PHASE_FILTERS:
        phase_rows = []
        for p in range(max_pages):
            if sleep:
                sleep(PAUSE_S)
            payload = build_search_payload(
                coords, radius_ly, size, p, only_system=only_system,
                anchor_name=anchor_exact if only_system else None, extra_filters=pf)
            page_data = _with_retries(
                lambda pl=payload: http("%s/api/stations/search" % SPANSH, pl),
                "spansh stations/search page %d (%s)" % (p, pf), sleep, log=log)
            rows = (page_data or {}).get("results") or []
            pages_done += 1
            phase_rows.extend(r for r in rows if isinstance(r, dict))
            if len(rows) < size:
                break
        for r in phase_rows:
            mid = r.get("market_id")
            if mid is not None:
                raw_by_mid[mid] = r
        # Межфазовая пауза, если следующая фаза будет делать сетевой запрос
        if pf is not PHASE_FILTERS[-1] and sleep:
            sleep(PAUSE_S)

    stations = extract_stations(list(raw_by_mid.values()),
                                only_system_name=anchor_exact if only_system else None)
    payload_out = {
        "meta": {
            "anchor": anchor.strip(), "anchor_exact": anchor_exact,
            "anchor_coords": coords, "radius_ly": radius_ly,
            "only_system": bool(only_system), "params_hash": ph,
            "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "source": "spansh /api/stations/search",
            "attribution": "Наличие кораблей и модулей на станциях: Spansh (https://spansh.co.uk), репорты игроков",
            "raw_unique_stations": len(raw_by_mid),
            "pages_fetched": pages_done,
            "stations_with_services": len(stations),
            "elapsed_s": round(time.monotonic() - t0, 1),
            "ttl_h": CACHE_TTL_S / 3600.0,
        },
        "stations": stations,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload_out, ensure_ascii=False,
                              separators=(",", ":")), encoding="utf-8")
    Path(tmp).replace(path)
    mark("ok", anchor=anchor.strip(), radius_ly=radius_ly, only_system=bool(only_system),
         stations=len(stations), path=str(path))
    log("готово: %d станций с услугами в наличии (страниц %d) -> %s"
        % (len(stations), pages_done, path.name))
    return {"status": "ok", "data": payload_out, "path": path}


def main(argv=None):
    p = argparse.ArgumentParser(description="Синхронизация shipyard/outfitting станций Spansh")
    p.add_argument("--anchor", required=True, help="система-точка отсчёта")
    p.add_argument("--radius", type=float, default=20.0, help="радиус сферы поиска станций, ly")
    p.add_argument("--size", type=int, default=MAX_SIZE, help="размер страницы (до 200)")
    p.add_argument("--pages", type=int, default=25, help="максимум страниц на фазу за один запуск")
    p.add_argument("--only-system", action="store_true",
                   help="только станции внутри системы-якоря (без соседних систем)")
    p.add_argument("--force", action="store_true", help="обойти файловый кэш и скачать заново")
    p.add_argument("--out", default=None)
    args = p.parse_args(argv)
    try:
        r = fetch_equipment(args.anchor, radius_ly=args.radius, size=args.size,
                            max_pages=args.pages, only_system=args.only_system,
                            force=args.force, out=args.out)
        print("RESULT_JSON " + json.dumps(
            {"status": r["status"], "path": str(r.get("path") or "")}))
        return 0 if r["status"] in ("ok", "cache_hit") else 1
    except EquipmentFetchError as e:
        sc.log(SOURCE, str(e), "ERROR")
        sc.mark(SOURCE, "error", error=sc.flat(str(e)))
        print("error: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
