"""app/refresh_service.py — оркестрация точечного обновления цен леги
маршрута (этап 06B, карточка N4-4/P1; арбитраж ГЧ п.1 — decision-log
2026-12-28).

Границы слоя (волна 2B):
- НЕТ Qt, НЕТ HTTP, НЕТ прямых сетевых вызовов: сеть — только в подпроцессе
  tools/sync/fetch_route_prices.py, который запускает воркер
  sync_service.fetch_route_prices (_run_tracked, таймаут, защита от двойного
  запуска, разблокировка флага в finally);
- слияние — В region-JSON-кэш того же якоря/радиуса (НЕ fast_*): записи
  станций (commodities + market_update_time/data_date + пады/запрещёнки/
  источник); system-level fetched_at НЕ трогается (иначе ложная свежесть
  всей системы); доп. поле станции route_refreshed_at допустимо — consumer'ы
  обязаны терпеть доп. поля (контракт схемы region_cache);
- check-and-discard: снимок economy_mode до запуска; если режим сменился
  во время выполнения (get_mode callable) — результат отбрасывается, кэш
  НЕ пишется;
- запись region-кэша атомарная (temp + os.replace); local_cache.db
  подхватит файл при следующем чтении (mtime-синхронизация
  cache_db.sync_region_file) — в БД этот модуль НЕ пишет.

Публичный API (интегратору window.py):
- collect_route_market_ids(legs) -> list[int]
- merge_market_slices(cache, slices, refreshed_at=None) -> (cache, k_ok)
- max_other_age_h(cache, refreshed_ids, now) -> float | None
- plate_text(ok, total, ts, max_age_h) -> str
- perform_route_refresh(anchor, radius_ly, legs, *, economy_mode=None,
      cfg=None, get_mode=None, spawn=None, now=None, timeout_s=None) -> dict
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from app import sync_service

MAX_ROUTE_MARKETS = 10   # синхронно с fetch_route_prices.MAX_MARKETS (арбитраж)
SOURCE_MARKER = "spansh_route"   # provenance-метка станции после обновления


# ------------------------------------------------------------------ MarketID

def collect_route_market_ids(legs) -> list[int]:
    """MarketID лег маршрута: уникальные, в порядке следования лег, заведомо
    <= числа лег. Элемент лега — объект с полем station_id (ChainLeg) или
    dict. Мусор/None/<=0 пропускаются честно."""
    ids: list[int] = []
    for leg in legs or []:
        if isinstance(leg, dict):
            sid = leg.get("station_id")
        else:
            sid = getattr(leg, "station_id", None)
        if isinstance(sid, bool):
            n = None
        elif isinstance(sid, int):
            n = sid if sid > 0 else None
        elif isinstance(sid, float) and float(sid).is_integer():
            n = int(sid) if int(sid) > 0 else None
        elif isinstance(sid, str) and sid.strip().isdigit():
            n = int(sid.strip()) or None
        else:
            n = None
        if n and n not in ids:
            ids.append(n)
    return ids


def _mid_of(v):
    """Ключ markets-словаря (JSON-ключи — строки) -> положительный int | None."""
    if isinstance(v, str) and v.strip().isdigit():
        n = int(v.strip())
        return n if n > 0 else None
    if isinstance(v, int) and not isinstance(v, bool):
        return v if v > 0 else None
    return None


# ------------------------------------------------------------------- слияние

def _merge_station(st: dict, sl: dict, refreshed_at: str | None) -> dict:
    """Запись станции region-кэша + срез Spansh -> новая запись (исходник НЕ
    мутируется). Пустые/отсутствующие поля среза не затирают известное."""
    out = dict(st)
    if isinstance(sl.get("commodities"), list):
        out["commodities"] = sl["commodities"]
    for key in ("market_update_time", "data_date"):
        v = sl.get(key)
        if isinstance(v, str) and v.strip():
            out[key] = v
    prov = sl.get("prohibited_commodities")
    if isinstance(prov, list):
        out["prohibited_commodities"] = prov
    pads = sl.get("landing_pads")
    if isinstance(pads, dict) and pads:
        out["landing_pads"] = pads
    for key in ("name", "type"):
        v = sl.get(key)
        if isinstance(v, str) and v.strip():
            out[key] = v
    out["source"] = SOURCE_MARKER
    if refreshed_at:
        out["route_refreshed_at"] = refreshed_at
    return out


def merge_market_slices(cache: dict, slices: dict, refreshed_at: str | None = None):
    """Слиять срезы рынков В region-кэш (НЕ fast_*): station-записи с
    совпадающим id (MarketID). Возврат (new_cache, k_ok) — копия кэша
    (structural copy затронутых словарей, исходник не мутируется); k_ok —
    число слитых станций. System-level fetched_at НЕ трогается."""
    if not isinstance(cache, dict) or not isinstance(slices, dict):
        return cache, 0
    remaining = {k: v for k, v in slices.items() if isinstance(v, dict)}
    new_systems = []
    k_ok = 0
    for sysrec in cache.get("systems") or []:
        if not isinstance(sysrec, dict):
            new_systems.append(sysrec)
            continue
        stations = sysrec.get("stations") or []
        hit = False
        new_stations = []
        for st in stations:
            if isinstance(st, dict):
                sid = st.get("id")
                if isinstance(sid, int) and not isinstance(sid, bool) \
                        and sid in remaining:
                    new_stations.append(
                        _merge_station(st, remaining.pop(sid), refreshed_at))
                    hit = True
                    k_ok += 1
                    continue
            new_stations.append(st)
        if hit:
            sysrec = dict(sysrec)
            sysrec["stations"] = new_stations
        new_systems.append(sysrec)
    new_cache = dict(cache)
    new_cache["systems"] = new_systems
    if refreshed_at:
        meta = dict(cache.get("meta") or {})
        meta["route_refreshed_at"] = refreshed_at
        new_cache["meta"] = meta
    return new_cache, k_ok


def _parse_iso(s):
    if not isinstance(s, str) or not s.strip():
        return None
    try:
        return datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    except ValueError:
        return None


def max_other_age_h(cache, refreshed_ids, now: datetime):
    """Возраст (ч) станций, НЕ вошедших в обновление (максимум по доступным
    data_date/market_update_time) — для честного «возраст до X ч» в плашке.
    None — возраст не вычислим (нет таких станций или у них нет дат)."""
    refreshed = set(refreshed_ids or ())
    ages = []
    for sysrec in (cache or {}).get("systems") or []:
        if not isinstance(sysrec, dict):
            continue
        for st in sysrec.get("stations") or []:
            if not isinstance(st, dict):
                continue
            sid = st.get("id")
            if isinstance(sid, int) and not isinstance(sid, bool) \
                    and sid in refreshed:
                continue
            dt = _parse_iso(st.get("data_date") or st.get("market_update_time"))
            if dt is None:
                continue
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            ages.append(max(0.0, (now - dt).total_seconds() / 3600.0))
    return max(ages) if ages else None


def plate_text(ok: int, total: int, ts, max_age_h) -> str:
    """Фиксированный текст плашки (карточка № 3 консенсуса 06B):
    «Цены лег обновлены: K из N рынков (Spansh, <время>); остальные — из базы
    (возраст до X ч)». Возраст не вычислим — честный вариант «возраст
    неизвестен» (выдуманного X нет)."""
    ts_s = str(ts or "").strip() or "?"
    if max_age_h is None:
        rest = "остальные — из базы (возраст неизвестен)"
    else:
        rest = "остальные — из базы (возраст до %.0f ч)" % max_age_h
    return ("Цены лег обновлены: %d из %d рынков (Spansh, %s); %s"
            % (ok, total, ts_s, rest))


# ------------------------------------------------------------------ запись

def _write_region_atomic(path, cache: dict) -> None:
    """Атомарная запись region-кэша: temp-файл в том же каталоге + os.replace.
    В local_cache.db НЕ пишем — sync_region_file подхватит файл по mtime."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cache, fh, ensure_ascii=False)
    os.replace(tmp, path)


def _default_spawn(market_ids, timeout_s=None, economy_mode=None):
    """Дефолтный spawn — воркер sync_service.fetch_route_prices (подпроцесс
    tools/sync/fetch_route_prices.py через _run_tracked). В тестах инъекция
    spawn подменяется мок-функцией с той же сигнатурой."""
    kwargs = {"economy_mode": economy_mode}
    if timeout_s is not None:
        kwargs["timeout_s"] = timeout_s
    return sync_service.fetch_route_prices(list(market_ids), **kwargs)


# -------------------------------------------------------------- оркестрация

def perform_route_refresh(anchor, radius_ly, legs, *, economy_mode=None,
                          cfg=None, get_mode=None, spawn=None, now=None,
                          timeout_s=None) -> dict:
    """Синхронная оркестрация обновления: MarketID лег -> подпроцесс
    (spawn) -> слияние в region-кэш -> пересчёт цепочек -> текст плашки.
    Вызывать из worker-потока UI (QThreadPool/QRunnable); блокировок не
    держит (разблокировка — в finally воркера sync_service).

    Возврат: {"status": "ok"|"partial"|"error"|"offline"|"discarded"|
    "no_markets", "plate": str|None, "markets_ok": int, "markets_total": int,
    "chains": list|None, "cache": dict|None, "detail": str,
    "duration_s": float}
    - "offline"    — режим экономики offline: 0 сетевых запусков (инвариант 0);
    - "no_markets" — у лег нет MarketID (station_id) — запускать нечего;
    - "discarded"  — режим сменился во время выполнения (check-and-discard):
                     результат отброшен, кэш НЕ записан;
    - "error"      — запуск/слияние не удались; кэш НЕ записан.
    cfg — ChainConfig для пересчёта build_chains; None — chains=None.
    get_mode — callable текущего режима экономики (снимок до запуска —
    аргумент economy_mode); None — проверка смени не выполняется.
    spawn — инъекция запуска (сигнатура (market_ids, timeout_s=, economy_mode=)
    -> результат воркера); по умолчанию _default_spawn (sync_service)."""
    t0 = time.monotonic()

    def _done(status, ok=0, total=0, plate=None, chains=None, cache=None,
              detail=""):
        return {"status": status, "plate": plate, "markets_ok": ok,
                "markets_total": total, "chains": chains, "cache": cache,
                "detail": detail, "duration_s": time.monotonic() - t0}

    mode = str(economy_mode or "").strip().lower()
    ids = collect_route_market_ids(legs)
    if mode == "offline":
        return _done("offline", total=len(ids),
                     detail="режим экономики 'offline': сетевые запросы "
                            "не выполняются")
    if not ids:
        return _done("no_markets",
                     detail="у лег маршрута нет MarketID (station_id) — "
                            "обновлять нечего")
    if len(ids) > MAX_ROUTE_MARKETS:
        return _done("error", total=len(ids),
                     detail="рынков в маршруте %d > капа %d — обновите "
                            "укороченный маршрут" % (len(ids), MAX_ROUTE_MARKETS))
    if spawn is None:
        spawn = _default_spawn
    try:
        res = spawn(ids, timeout_s=timeout_s, economy_mode=mode) or {}
    except Exception as exc:  # noqa: BLE001 — сбой запуска не роняет поток UI
        return _done("error", total=len(ids),
                     detail="запуск обновления не удался: %s" % exc)
    status = str(res.get("status") or "error")
    if status == "offline":
        return _done("offline", total=len(ids),
                     detail=str(res.get("detail") or ""))
    if status not in ("ok", "partial"):
        return _done("error", total=len(ids),
                     detail=str(res.get("detail") or "обновление не выполнено"))
    if get_mode is not None:
        current = str(get_mode() or "").strip().lower()
        if current != mode:
            return _done("discarded", total=len(ids),
                         detail="режим экономики сменился (%s -> %s) во время "
                                "обновления — результат отброшен, кэш не "
                                "записан" % (mode or "?", current or "?"))
    result = res.get("result") if isinstance(res.get("result"), dict) else {}
    markets = result.get("markets") if isinstance(result.get("markets"), dict) \
        else {}
    slices = {}
    for key, sl in markets.items():
        mid = _mid_of(key)
        if mid is not None:
            slices[mid] = sl
    if not slices:
        return _done("error", total=len(ids),
                     detail="обновление не дало срезов рынков: %s"
                            % (result.get("detail") or res.get("detail") or ""))
    cache = sync_service.load_region_cache_any(anchor, radius_ly)
    if not isinstance(cache, dict):
        return _done("error", total=len(ids),
                     detail="region-кэш '%s' r=%g не найден — сначала "
                            "загрузите регион" % (anchor, float(radius_ly)))
    meta = result.get("meta") if isinstance(result.get("meta"), dict) else {}
    refreshed_at = str(meta.get("fetched_at") or "").strip() or \
        datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    new_cache, k_ok = merge_market_slices(cache, slices,
                                          refreshed_at=refreshed_at)
    if k_ok == 0:
        return _done("error", total=len(ids),
                     detail="ни один MarketID из списка не найден среди "
                            "станций region-кэша '%s'" % anchor)
    path = sync_service.region_cache_path(anchor, radius_ly)
    try:
        _write_region_atomic(path, new_cache)
    except OSError as exc:
        return _done("error", total=len(ids),
                     detail="запись region-кэша не удалась: %s" % exc)
    now_dt = now or datetime.now(timezone.utc)
    chains = None
    if cfg is not None:
        from app.chain_engine import build_chains
        chains = build_chains(new_cache, cfg, now_dt)
    max_age = max_other_age_h(new_cache, set(slices), now_dt)
    plate = plate_text(k_ok, len(ids), refreshed_at, max_age)
    detail = str(result.get("detail") or "")
    errs = result.get("errors") or {}
    if errs:
        detail = (detail + "; " if detail else "") + \
            "ошибки: %s" % json.dumps(errs, ensure_ascii=False)
    return {"status": "ok" if status == "ok" else "partial", "plate": plate,
            "markets_ok": k_ok, "markets_total": len(ids), "chains": chains,
            "cache": new_cache, "detail": detail[:2000],
            "duration_s": time.monotonic() - t0}