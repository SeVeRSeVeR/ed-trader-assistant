"""Импорт живого рынка текущей станции из игрового файла Market.json.

Elite Dangerous при открытии экрана рынка пишет Market.json в папку журнала:
настоящие Stock (остаток на складе станции), Demand, BuyPrice (покупка игроком)
и SellPrice (продажа игроком), а также локализованные названия. Это точнее и
свежее сторонних баз — и содержит только реальный рынок клиента.

Защиты:
- freshness_issue(): не подменяем станцию старым Market.json — если по журналу
  игрок уже пришвартован на ДРУГОЙ станции или последнее событие положения новее
  Market.json более чем на 60 с, возвращаем текст причины (импорт не выполнять,
  пользователю — подсказка открыть экран рынка в игре).
- в кэш станции попадают только АКТИВНЫЕ позиции (Stock>0 ИЛИ Demand>0), иначе
  «спящие» строки без стока со справочными ценами снова попадут в сделки.
- запись в кэш идёт атомарно (.tmp -> os.replace) и обновляет market_store.db
  (склад догоняется при следующем (region)-синке).
- импорт пишет ТОЛЬКО anchor-ключ region_<slug>_anchor.json (контракт
  market_import_anchor_key_only; r-ключ не создаётся — радиус импорту не
  известен). Сторона поиска видит импорт через fallback чтения
  sync_service.load_region_cache_any: при отсутствии r-ключ region-кэша
  источником становится anchor-кэш с маркером
  meta["fallback_source"]="anchor_import" (вердикт 04, DEF-017).
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from app import i18n, journal_tracker
from app.paths import project_root
from app.sync_service import _region_slug, region_cache_dir


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(v) -> datetime | None:
    if not isinstance(v, str) or not v.strip():
        return None
    try:
        dt = datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def market_json_path() -> Path | None:
    d = journal_tracker.default_journal_dir()
    return (d / "Market.json") if d is not None else None


def load_market_json(path=None) -> dict | None:
    p = Path(path) if path is not None else market_json_path()
    if p is None or not p.is_file():
        return None
    try:
        # utf-8-sig (BOM-толерантно) — как чтение Status/Cargo.json в
        # journal_tracker.read_json_file: игровые файлы могут прийти с BOM
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("Items"), list):
        return None
    if not data.get("StationName") or not data.get("StarSystem"):
        return None
    return data


def freshness_issue(market: dict, loc: dict | None = None) -> str | None:
    """None — Market.json относится к текущей станции игрока и свежий; иначе
    человеческое объяснение, почему нельзя подменять рынок текущей станции."""
    if loc is None:
        loc = journal_tracker.read_current_location()
    m_sys = str(market.get("StarSystem") or "").strip()
    m_st = str(market.get("StationName") or "").strip()
    if loc:
        l_sys = str(loc.get("system") or "").strip()
        l_st = str(loc.get("station") or "").strip()
        if l_st and (l_st.lower() != m_st.lower() or l_sys.lower() != m_sys.lower()):
            return ("Market.json записан для «%s» (%s), а сейчас вы пришвартованы "
                    "на другой станции «%s» (%s). Откройте в игре экран рынка на "
                    "текущей станции — клиент обновит Market.json, и повторите."
                    % (m_st, m_sys, l_st, l_sys))
        md, ld = _parse_iso(market.get("timestamp")), _parse_iso(loc.get("timestamp"))
        if md and ld and (ld - md).total_seconds() > 60:
            return ("Market.json обновлён %s, а последнее событие положения в игре — "
                    "%s: файл уже старше вашего перемещения. Откройте в игре экран "
                    "рынка текущей станции и повторите импорт."
                    % (market.get("timestamp"), loc.get("timestamp")))
    return None


def station_record_from_market(market: dict,
                               existing: dict | None = None) -> tuple[dict, int]:
    """Market.json -> (запись станции схемы fetch_region, число пропущенных позиций
    без сопоставленного символа)."""
    existing = existing or {}
    ts = str(market.get("timestamp") or _utcnow_iso())
    coms, unmapped = [], 0
    for it in market.get("Items") or []:
        if not isinstance(it, dict):
            continue
        stock = int(it.get("Stock") or 0)
        demand = int(it.get("Demand") or 0)
        if stock <= 0 and demand <= 0:
            continue  # мёртвая/скрытая в игре позиция без стока и спроса
        fid = it.get("id")
        entry = i18n.by_fdev_id(int(fid)) if isinstance(fid, int) else None
        if entry is None:
            unmapped += 1
            continue
        coms.append({
            "symbol": entry["symbol"],
            "name": entry.get("en") or entry["symbol"],
            "category": entry.get("category") or "",
            "buy_price": int(it.get("BuyPrice") or 0),
            "sell_price": int(it.get("SellPrice") or 0),
            "supply": stock,
            "demand": demand,
        })
    sid = existing.get("id") if isinstance(existing.get("id"), int) \
        else int(market.get("MarketID") or 0)
    rec = {
        "id": sid,
        "name": str(market.get("StationName")),
        "type": existing.get("type") or market.get("StationType"),
        "landing_pads": existing.get("landing_pads"),
        "market_update_time": ts,
        "data_date": ts,
        "distance_to_arrival_ls": existing.get("distance_to_arrival_ls"),
        "body_name": existing.get("body_name"),
        "prohibited_commodities": existing.get("prohibited_commodities"),
        "source": "game_Market.json",
        "commodities": coms,
    }
    return rec, unmapped


def _load_tools_store():
    sys_dir = str(Path(project_root()) / "tools" / "sync")
    if sys_dir not in sys.path:
        sys.path.insert(0, sys_dir)
    import market_store  # noqa: E402
    return market_store


def import_into_user_cache(market: dict) -> dict:
    """Записать/обновить станцию в пользовательском only-anchor кэше системы и
    общем складе рынков (атомарно). Возвращает статистику для UI."""
    sys_name = str(market["StarSystem"]).strip()
    cache_path = region_cache_dir() / ("region_%s_anchor.json" % _region_slug(sys_name))
    cache = None
    if cache_path.is_file():
        try:
            cand = json.loads(cache_path.read_text(encoding="utf-8"))
            meta = cand.get("meta") or {}
            if meta.get("only_anchor") and meta.get("anchor") == sys_name:
                cache = cand
        except (OSError, json.JSONDecodeError):
            cache = None
    now_iso = _utcnow_iso()
    sysrec = None
    if cache is not None:
        for s in cache.get("systems") or []:
            if str(s.get("name") or "").lower() == sys_name.lower():
                sysrec = s
                break
    else:
        cache = {
            "meta": {"anchor": sys_name, "radius_ly": 1, "only_anchor": True,
                     "source": "game", "market_source": "game_Market.json",
                     "ttl_h": 6.0, "generated_at": now_iso},
            "anchor": {"name": sys_name, "coords": None, "distance_ly": 0.0},
            "systems": [],
        }
    if sysrec is None:
        sysrec = {"name": sys_name, "id64": None, "coords": None,
                  "distance_ly": 0.0, "fetched_at": now_iso, "stations": []}
        cache["systems"].append(sysrec)
        cache["anchor"] = {"name": sys_name, "coords": sysrec.get("coords"),
                           "distance_ly": 0.0}
    existing = next((s for s in sysrec.get("stations") or []
                     if str(s.get("name") or "").lower()
                     == str(market["StationName"]).lower()), None)
    st_rec, unmapped = station_record_from_market(market, existing)
    others = [s for s in sysrec.get("stations") or [] if s is not existing]
    sysrec["stations"] = others + [st_rec]
    sysrec["fetched_at"] = now_iso
    cache["meta"]["generated_at"] = now_iso

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False,
                              separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, cache_path)
    try:
        _load_tools_store().upsert_systems(
            cache_path.parent / "market_store.db", [sysrec])
    except Exception:  # noqa: BLE001 — склад догонится при следующем синке
        pass
    return {"station": st_rec["name"], "system": sys_name,
            "n_commodities": len(st_rec["commodities"]),
            "n_total_stations_in_system": len(sysrec["stations"]),
            "n_unmapped_skipped": unmapped,
            "timestamp": st_rec["data_date"], "cache_path": str(cache_path)}
