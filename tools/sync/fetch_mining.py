"""Синхронизация базы хотспотов колец Spansh для вкладки «Добыча».

Запуск CLI:
  python tools/sync/fetch_mining.py --anchor "Sol" --radius 60 \
      --mineral "Low Temperature Diamonds" --ring-type Icy \
      --reserves Pristine,Common,Low --size 50 --pages 2

Источник (проверен живыми запросами 2026-12-27, анализ — knowledge/mining_data_sources.md):
- официальный GET https://spansh.co.uk/api/search/systems?q=... -> results[{name,x,y,z}];
  берётся ТОЛЬКО точное совпадение имени системы без учёта регистра (иначе fuzzy-выдача
  подставит похожую по названию систему);
- внутренний endpoint веб-интерфейса Spansh POST https://spansh.co.uk/api/bodies/search
  (JSON: filters / sort / size / page / reference_coords) — возвращает тела, у которых
  ВСЕ кольца перечислены в `rings`, поэтому клиент отбирает нужные кольца сам по типу и
  наличию сигнала минерала.

Правила:
- сеть только здесь (sync-скрипт); приложение вызывает этот файл подпроцессом;
- кэш по хэшу параметров запроса в каталоге пользователя (TTL 24 ч; --force обходит
  чтение свежего кэша). Повторный запрос тех же параметров без --force идёт без сети;
- атрибуция источника в мете; статус в sync_state.json — отдельный ключ mining_spansh;
- пауза >= PAUSE_S между сетевыми запросами, никакого фонового опроса.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sync_common as sc  # noqa: E402

SOURCE = "mining_spansh"
SPANSH = "https://spansh.co.uk"
PAUSE_S = 2.0
REQUEST_TIMEOUT_S = 40
CACHE_TTL_S = 24 * 3600
MAX_SIZE = 50


class MiningFetchError(Exception):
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
        headers["Referer"] = SPANSH + "/bodies"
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
                break  # ошибка формата запроса повтором не лечится
            if attempt < retries:
                sleep(2.0 * attempt)
    raise MiningFetchError("%s: %s" % (label, last))


def resolve_system_coords(anchor, http, sleep, log=None):
    q = urllib.parse.quote(anchor.strip())
    url = "%s/api/search/systems?q=%s" % (SPANSH, q)
    data = _with_retries(lambda: http(url, None), "spansh search/systems", sleep, log=log)
    results = (data or {}).get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        raise MiningFetchError("spansh search/systems: неожиданный формат ответа")
    want = anchor.strip().lower()
    for r in results:
        if isinstance(r, dict) and str(r.get("name") or "").strip().lower() == want:
            if all(isinstance(r.get(k), (int, float)) for k in ("x", "y", "z")):
                return {"name": r["name"], "x": float(r["x"]), "y": float(r["y"]),
                        "z": float(r["z"]), "id64": r.get("id64")}
    raise MiningFetchError("система «%s» не найдена на Spansh (нет точного совпадения "
                           "имени в выдаче)" % anchor)


def build_search_payload(coords, radius_ly, mineral=None, ring_type=None,
                         reserves=None, size=MAX_SIZE, page=0,
                         only_system=False, anchor_name=None):
    filters = {"distance": {"min": 0, "max": float(radius_ly)}}
    if only_system:
        # Серверный фильтр system_name проверен живьём 2026-12-27: формат {"value": name}
        # (сырая строка даёт HTTP 400); ниже дублируется клиентской проверкой.
        filters["system_name"] = {"value": str(anchor_name or coords.get("name") or "").strip()}
    if mineral:
        filters["ring_signals"] = [{"name": mineral.strip()}]
    if ring_type:
        filters["rings"] = [{"type": ring_type}]
    if reserves:
        filters["reserve_level"] = {"value": list(reserves)}
    return {
        "filters": filters,
        "sort": [{"distance": {"direction": "asc"}}],
        "size": min(MAX_SIZE, max(1, int(size))),
        "page": int(page),
        "reference_coords": {"x": coords["x"], "y": coords["y"], "z": coords["z"]},
    }


def extract_ring_candidates(bodies, mineral=None, ring_type=None,
                            only_system_name=None):
    """Тела ответа -> плоские записи КОЛЕЦ, удовлетворяющих mineral/ring_type.

    Берём только подходящие кольца (у тела может быть несколько колец разных
    типов), сохраняем весь список сигналов кольца — он нужен для честного показа
    соседних минералов и передачи ограничения «нет координат контуров».
    only_system_name — дополнительный строгий фильтр тела по имени его системы
    (без учёта регистра), для режима «скан только в текущей системе»."""
    out = []
    want_min = (mineral or "").strip().lower()
    want_sys = (only_system_name or "").strip().lower()
    for b in bodies or []:
        if not isinstance(b, dict):
            continue
        if want_sys and str(b.get("system_name") or "").strip().lower() != want_sys:
            continue
        rings = b.get("rings") or []
        if not isinstance(rings, list):
            continue
        for rg in rings:
            if not isinstance(rg, dict):
                continue
            if ring_type and str(rg.get("type")) != ring_type:
                continue
            raw_sigs = rg.get("signals") or []
            sigs = [{"name": str(s.get("name")), "count": int(s.get("count") or 0)}
                    for s in raw_sigs
                    if isinstance(s, dict) and s.get("name")]
            if not sigs:
                continue  # кольцо без сигналов минералов — не кандидат на добычу по сигналам
            match = None
            if want_min:
                match = next((s for s in sigs
                              if s["name"].strip().lower() == want_min), None)
                if match is None:
                    continue
            out.append({
                "system_name": str(b.get("system_name") or ""),
                "system_id64": b.get("system_id64"),
                "planet_name": str(b.get("name") or ""),
                "ring_name": str(rg.get("name") or ""),
                "ring_type": rg.get("type"),
                "reserve_level": b.get("reserve_level"),
                "x": b.get("system_x"), "y": b.get("system_y"), "z": b.get("system_z"),
                "distance_ly": b.get("distance"),
                "signals": sigs,
                "signal_count": rg.get("signal_count"),
                "target_mineral": (match["name"] if match else (mineral or None)),
                "hotspot_count": (match["count"] if match else None),
                "signals_updated_at": rg.get("signals_updated_at"),
                "body_updated_at": b.get("updated_at"),
            })
    return out


def _query_hash(params: dict) -> str:
    blob = json.dumps(params, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha1(blob).hexdigest()[:12]


def cache_file_for(params: dict, cache_dir=None, out=None) -> Path:
    if out is not None:
        return Path(out)
    d = Path(cache_dir) if cache_dir is not None else (sc.region_cache_dir().parent / "mining")
    return d / ("mining_%s.json" % _query_hash(params))


def _parse_iso(v):
    try:
        dt = datetime.fromisoformat(str(v or "").replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def load_fresh_mining_cache(path: Path, params_hash: str, now, ttl_s=CACHE_TTL_S):
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    meta = data.get("meta") or {}
    if meta.get("params_hash") != params_hash:
        return None
    ts = _parse_iso(meta.get("generated_at"))
    if ts is None:
        return None
    age = (now - ts).total_seconds()
    if 0 <= age < ttl_s:
        return data
    return None


def fetch_mining(anchor, radius_ly=60.0, mineral=None, ring_type=None,
                 reserves=None, size=MAX_SIZE, max_pages=2, force=False,
                 cache_dir=None, out=None, http=None, sleep=time.sleep,
                 log=None, mark=None, now=None, only_system=False):
    http = http or _default_http
    log = log or (lambda m, level="INFO": sc.log(SOURCE, m, level))
    mark = mark or (lambda status, **kw: sc.mark(SOURCE, status, **kw))
    now = now or datetime.now(timezone.utc)
    radius_ly = float(radius_ly)
    if radius_ly <= 0:
        raise MiningFetchError("radius_ly должен быть > 0")
    size = min(MAX_SIZE, max(1, int(size)))
    max_pages = max(1, min(10, int(max_pages)))
    params = {"anchor": anchor.strip(), "radius_ly": radius_ly, "mineral": mineral,
              "ring_type": ring_type, "reserves": list(reserves) if reserves else None,
              "size": size, "max_pages": max_pages}
    if only_system:
        params["only_system"] = True
    ph = _query_hash(params)
    path = cache_file_for(params, cache_dir, out)
    if not force and not only_system:
        cached = load_fresh_mining_cache(path, ph, now)
        if cached is not None:
            log("кэш сканов колец свежий (TTL 24 ч) — без сети -> %s" % path.name)
            return {"status": "cache_hit", "data": cached, "path": path}

    t0 = time.monotonic()
    coords = resolve_system_coords(anchor, http, sleep, log)
    anchor_exact = coords.get("name") or anchor.strip()
    # В режиме «только текущая система» серверная сфера берётся с запасом 100 ly
    # (компаньон-звёзды могут быть в стороне), но она ограничена серверным фильтром
    # system_name И строгим клиентским отбором по точному имени системы.
    srv_radius = 100.0 if only_system else radius_ly
    if sleep:
        sleep(PAUSE_S)
    sites = []
    total_count = None
    pages_done = 0
    for p in range(max_pages):
        if p > 0 and sleep:
            sleep(PAUSE_S)
        payload = build_search_payload(coords, srv_radius, mineral, ring_type,
                                       reserves, size, p,
                                       only_system=only_system,
                                       anchor_name=anchor_exact if only_system else None)
        page_data = _with_retries(
            lambda pl=payload: http("%s/api/bodies/search" % SPANSH, pl),
            "spansh bodies/search page %d" % p, sleep, log=log)
        bodies = (page_data or {}).get("results") or []
        if total_count is None:
            total_count = (page_data or {}).get("count")
        pages_done += 1
        sites.extend(extract_ring_candidates(
            bodies, mineral, ring_type,
            only_system_name=anchor_exact if only_system else None))
        if len(bodies) < size:
            break  # последняя страница

    payload_out = {
        "meta": {
            "anchor": anchor.strip(), "anchor_coords": coords, "radius_ly": radius_ly,
            "mineral": mineral, "ring_type": ring_type,
            "reserves": list(reserves) if reserves else None,
            "only_system": bool(only_system),
            "server_sphere_ly": srv_radius,
            "params_hash": ph,
            "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "source": "spansh /api/bodies/search",
            "attribution": "Данные сканов колец: Spansh (https://spansh.co.uk)",
            "caveat": ("Координаты контуров хотспотов внутри кольца в базе отсутствуют: "
                       "count — число хотспотов минерала в кольце; присутствие разных "
                       "минералов в кольце не доказывает пересечение их контуров"),
            "count_total_bodies": total_count, "pages_fetched": pages_done,
            "candidates_rings": len(sites), "ttl_h": CACHE_TTL_S / 3600.0,
            "elapsed_s": round(time.monotonic() - t0, 1),
        },
        "sites": sites,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload_out, ensure_ascii=False,
                              separators=(",", ":")), encoding="utf-8")
    Path(tmp).replace(path)
    mark("ok", anchor=anchor.strip(), radius_ly=radius_ly, mineral=mineral,
         rings=len(sites), path=str(path))
    log("готово: %d колец-кандидатов (тел найдено Spansh: %s, страниц: %d) -> %s"
        % (len(sites), total_count, pages_done, path.name))
    return {"status": "ok", "data": payload_out, "path": path}


def main(argv=None):
    p = argparse.ArgumentParser(description="Загрузка хотспотов колец Spansh (sync)")
    p.add_argument("--anchor", required=True, help="система-точка отсчёта")
    p.add_argument("--radius", type=float, default=60.0, help="радиус поиска колец, ly")
    p.add_argument("--mineral", default=None, help="название минерала хотспота (как в Spansh)")
    p.add_argument("--ring-type", default=None, help="тип кольца (Icy / Metal Rich)")
    p.add_argument("--reserves", default=None, help="запасы через запятую: Pristine,Common,Low")
    p.add_argument("--size", type=int, default=MAX_SIZE)
    p.add_argument("--pages", type=int, default=2)
    p.add_argument("--force", action="store_true")
    p.add_argument("--only-system", action="store_true",
                   help="сканировать кольца только внутри системы-якоря (без соседних)")
    p.add_argument("--out", default=None)
    args = p.parse_args(argv)
    reserves = [t.strip() for t in (args.reserves or "").split(",") if t.strip()] or None
    try:
        r = fetch_mining(args.anchor, radius_ly=args.radius, mineral=args.mineral,
                         ring_type=args.ring_type, reserves=reserves,
                         size=args.size, max_pages=args.pages, force=args.force,
                         out=args.out, only_system=args.only_system)
        # машинный ASCII-статус для вызывающего приложения (не зависит от кодировки консоли)
        print("RESULT_JSON " + json.dumps(
            {"status": r["status"], "path": str(r.get("path") or "")}))
        return 0 if r["status"] in ("ok", "cache_hit") else 1
    except MiningFetchError as e:
        sc.log(SOURCE, str(e), "ERROR")
        sc.mark(SOURCE, "error", error=sc.flat(str(e)))
        print("error: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
