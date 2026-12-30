"""app/quick_check.py — оркестратор быстрых режимов экономики (задача 2B).

Вердикт этапа 01 §1.3 (арбитраж A): МОДУЛЬ БЕЗ HTTP-ИМПОРТОВ (urllib/requests/
http/socket) — приёмочный скан импортов в app/. Вся сеть быстрых режимов —
только подпроцессом tools/sync/fetch_economy_fast.py через
sync_service.fetch_economy_fast (этот модуль её только вызывает).

Обязанности (вердикт §1.2/§1.3/§1.5, отчёт 2A §6 «передача 2B»):
  - запуск конвейера «loops -> доверка станций» (sync_service.fetch_economy_fast);
  - запись ПОЛНЫХ срезов доверенных станций в fast_markets/fast_prices
    (cache_db.upsert_fast_prices; частичные данные loops в fast_* НЕ пишутся —
    инвариант E2-r2 §1) + prune_fast_cache после успешного upsert (N-11);
  - ключ sync_state `fast_economy` (арбитраж B; ключ `edsm_region` НЕ трогается):
    {mode:"quick", anchor, within_ly, stations_ok, ts, last_sync, status};
  - нормализация loops-кандидатов в ЛОКАЛЬНЫЙ пересчёт CR/час нашей моделью
    (estimate_time_min + volume + rank; profit/average_profit Spansh игнорируются,
    вердикт §1.2 п.3; пер-хоп `distance` из ответа НЕ используется — арбитраж F:
    дистанции только локальный 3D-евклид по x/y/z);
  - «нормализатор fast_* -> схема region-кэша» (load_fast_region_cache) —
    движки find_interstellar_offers/find_area_offers не меняются под режимы
    (вердикт §1.2 «Движки и нормализация»);
  - offline-режим: 0 сетевых подпроцессов при любом состоянии кэша
    (run_quick_check возвращает status="offline" ДО любых вызовов).

Контракт возраста (инвариант 4): возраст бытых данных — по ЧЕСТНОМУ price_ts
(время рынка в источнике), НИКОГДА по fetched_at (время скачивания).
"""
from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from app import cache_db, sync_service
from app.trade_engine import (CONTRABAND_OK, CONTRABAND_UNKNOWN,
                              FRESH_LIMIT_H, STALE_LIMIT_H, TradeConfig,
                              estimate_time_min)

log = logging.getLogger("app.quick_check")

# Вердикт §1.6 п.1: allow_prohibited по умолчанию ВЫКЛ — жёстко. Пользовательского
# ключа в вердикте §1.1 НЕТ; серверный loops всегда с allow_prohibited=0 (2A).
ALLOW_PROHIBITED = False

ECONOMY_MODES = ("hybrid", "offline", "sync_first")


# ------------------------------------------------------------------ утилиты

def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _euclid(a, b):
    """3D-евклид по coords {x,y,z}; None если coords неполные (арбитраж F:
    дистанция 0 НЕ подставляется)."""
    try:
        return math.sqrt(sum((float(a[k]) - float(b[k])) ** 2
                             for k in ("x", "y", "z")))
    except (KeyError, TypeError, ValueError):
        return None


def _ts_to_dt(v):
    """Метка времени рынка в источнике -> aware datetime. Принимает epoch-сек
    (market_updated_at в loops — число) и ISO-строки; мусор -> None."""
    if v is None:
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
        try:
            return datetime.fromtimestamp(float(v), tz=timezone.utc)
        except (ValueError, OSError, OverflowError):
            return None
    s = str(v).strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _coords_of(d) -> dict | None:
    if not isinstance(d, dict):
        return None
    if all(isinstance(d.get(k), (int, float)) and not isinstance(d.get(k), bool)
           for k in ("x", "y", "z")):
        return {k: float(d[k]) for k in ("x", "y", "z")}
    return None


def _age_flag_of(age_h: float | None) -> str:
    """Флаг возраста по порогам trade_engine (единый источник 6/24 ч).
    Эквивалентно _age_flag trade_engine при едином timestamp price_ts;
    7-дневный downgrade недостижим (доказательство эквивалентности —
    вердикт 05, E2-r2 §2.1). Поведение НЕ менять (вердикт 05 §2.6 п.3 —
    comment-only уточнение; расхождение в UI-тексты НЕ выносится —
    режимы не показываются одновременно)."""
    if age_h is None:
        return "unknown"
    if age_h < FRESH_LIMIT_H:
        return "fresh"
    if age_h <= STALE_LIMIT_H:
        return "aged"
    return "stale"


def fast_ttl_s(settings) -> float:
    """TTL повторной онлайн-доверки станции, с (settings.quick_check_ttl_min)."""
    minutes = int(getattr(settings, "quick_check_ttl_min", 30) or 30)
    return minutes * 60.0


def local_db() -> Path:
    return sync_service.local_cache_db_path()


# ------------------------------------------------------------ sync_state mark

def mark_fast_economy(anchor: str | None, within_ly: float | None,
                      stations_ok: int, status: str,
                      error: str | None = None) -> None:
    """Ключ `fast_economy` в data/sync_state.json (арбитраж B): ОТДЕЛЬНЫЙ
    верхнеуровневый ключ; `edsm_region` НЕ трогается. Атомарная запись
    (tmp + os.replace — образец settings.save_settings).

    Вердикт 05 §2.6 п.1: при status=="error" пишется ПОЛЕ `error` —
    однострочная причина из результата сервиса (result["detail"]/detail,
    свёртка ≤300), иначе «Детали» строки молчат при ошибке; при status
    != "error" остаточный `error` убирается (симметрично sc.mark, §2.5)."""
    state = {}
    try:
        if sync_service.STATE_FILE.exists():
            state = json.loads(
                sync_service.STATE_FILE.read_text(encoding="utf-8"))
            if not isinstance(state, dict):
                state = {}
    except (OSError, ValueError):
        state = {}
    ts = _now_iso()
    entry = dict(state.get("fast_economy") or {})
    entry.update({"mode": "quick", "anchor": anchor or None,
                  "within_ly": float(within_ly) if within_ly else None,
                  "stations_ok": int(stations_ok), "status": status,
                  "ts": ts, "last_sync": ts})
    if status == "error":
        entry["error"] = sync_service._one_line_cause(
            error or "быстрое обновление цен не выполнено", 300)
    else:
        entry.pop("error", None)
    state["fast_economy"] = entry
    path = sync_service.STATE_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, str(path))
    except OSError as exc:
        log.warning("fast_economy: sync_state не записан: %s", exc)


def fast_economy_state() -> dict | None:
    """Запись `fast_economy` из sync_state (вкладка «Синхронизация»); None."""
    try:
        state = sync_service.get_status()
    except Exception:  # noqa: BLE001 — состояние не критично
        return None
    entry = state.get("fast_economy")
    return entry if isinstance(entry, dict) else None


# --------------------------------------------------------------- запуск (UI)

def run_quick_check(settings, within_ly: float,
                    requires_large_pad: bool = False,
                    anchor_system: str | None = None) -> dict:
    """Полный гибрид-конвейер: подпроцесс -> запись fast_* -> prune -> mark ->
    нормализованные loops-кандидаты для локального пересчёта в UI.

    Вызывается ТОЛЬКО из воркера (QThreadPool/QRunnable): sync_service
    блокируется на время подпроцесса. Возврат — summary-словарь для плашек
    вердикта §1.7 (UI-слой строит тексты по полям, НЕ по исключениям):
    {"status": ok|partial|error|offline, "detail", "loops_items", "loops_n",
     "stations_ok", "stations_attempted", "verify_requested", "verify_note",
     "errors", "persisted": {"markets","prices"}, "prohibited_map",
     "duration_s"}."""
    mode = str(getattr(settings, "economy_mode", "hybrid") or "hybrid").lower()
    if mode == "offline":
        # Инвариант 0 сети (вердикт §1.5): 0 подпроцессов при любом состоянии.
        return {"status": "offline", "detail": "офлайн-режим: сеть не используется",
                "loops_items": [], "loops_n": 0, "stations_ok": 0,
                "stations_attempted": 0, "verify_requested": 0,
                "verify_note": None, "errors": [], "persisted": None,
                "prohibited_map": {}, "duration_s": 0.0}
    mid = sync_service._fast_market_id(
        getattr(settings, "player_market_id", None))
    if mid is None:
        # E4-r2 §5: тихой подмены другим market НЕТ — честная плашка.
        return {"status": "error",
                "detail": "MarketID станции игрока не задан — сядьте на станцию "
                          "или обновите журнал (кнопка «Определить позицию из "
                          "игры сейчас»)",
                "loops_items": [], "loops_n": 0, "stations_ok": 0,
                "stations_attempted": 0, "verify_requested": 0,
                "verify_note": None, "errors": [], "persisted": None,
                "prohibited_map": {}, "duration_s": 0.0}
    res = sync_service.fetch_economy_fast(
        mid, within_ly=float(within_ly),
        verify_count=int(getattr(settings, "quick_check_count", 5) or 5),
        requires_large_pad=bool(requires_large_pad),
        economy_mode=mode)
    base = {"loops_items": [], "loops_n": 0, "stations_ok": 0,
            "stations_attempted": 0, "verify_requested": 0,
            "verify_note": None, "errors": [], "persisted": None,
            "prohibited_map": {}, "duration_s": res.get("duration_s", 0.0)}
    if res.get("status") in ("offline", "error") or not isinstance(
            res.get("result"), dict):
        base["status"] = res.get("status", "error")
        base["detail"] = res.get("detail", "")
        if base["status"] == "ok":
            base["status"] = "error"
        if base["status"] == "error":
            # Вердикт 05 §2.6 п.1: причина ошибки сервиса — в поле error
            # ключа fast_economy (иначе «Детали» строки молчат при ошибке)
            try:
                mark_fast_economy(anchor_system, within_ly, 0, "error",
                                  error=base["detail"])
            except Exception:  # noqa: BLE001 — mark не критичен
                log.exception("fast_economy: mark ошибки не выполнен")
        return base
    result = res["result"]
    base.update(process_result(result, anchor_system=anchor_system,
                               within_ly=within_ly))
    base["status"] = res.get("status", "ok")
    base["detail"] = str(result.get("detail") or res.get("detail") or "")
    return base


def process_result(result: dict, anchor_system: str | None = None,
                   within_ly: float | None = None) -> dict:
    """Запись доверенных полных срезов в fast_* + prune (N-11: после успешного
    upsert) + mark `fast_economy`; loops-кандидаты возвратом как есть
    (нормализация в CR/час — normalize_loops, вызывается UI с текущими
    трюмом/капиталом). Partial-статус не блокирует запись (что доверено —
    то и пишем)."""
    verify = result.get("verify") or {}
    stations = [s for s in (verify.get("stations") or [])
                if isinstance(s, dict)]
    loops = result.get("loops") or {}
    loops_items = [l for l in (loops.get("items") or [])
                   if isinstance(l, dict)]
    persisted = None
    db = local_db()
    if stations:
        try:
            persisted = _persist_stations(stations, db)
        except Exception as exc:  # noqa: BLE001 — сбой записи не роняет поиск
            log.exception("fast_*: сбой записи доверенных срезов")
            persisted = {"markets": 0, "prices": 0, "error": str(exc)}
        else:
            # N-11 QA-plan-r1: триггер prune — после успешного upsert
            # (в offline не запускается: выше ранний выход).
            try:
                cache_db.prune_fast_cache(db)
            except Exception:  # noqa: BLE001
                log.exception("fast_*: prune не выполнен (не критично)")
    try:
        # Вердикт 05 §2.6 п.2: «ok» — ТОЛЬКО при stations_ok > 0; при нуле
        # доверенных станций вкладка показывала бы «готово» без данных —
        # «partial» (UI-рендер «частично» существует, window.py:7750-7751)
        mark_status = ("ok" if stations
                       and not (verify.get("errors") or [])
                       else "partial")
        mark_fast_economy(anchor_system, within_ly, len(stations),
                          mark_status)
    except Exception:  # noqa: BLE001
        log.exception("fast_economy: mark не выполнен (не критично)")
    return {"loops_items": loops_items, "loops_n": len(loops_items),
            "stations_ok": len(stations),
            "stations_attempted": int(verify.get("attempted") or 0),
            "verify_requested": int(verify.get("requested") or 0),
            "verify_note": verify.get("note"),
            "errors": list(verify.get("errors") or []),
            "persisted": persisted,
            "prohibited_map": _prohibited_map(stations)}


def _persist_stations(stations: list, db: Path,
                      fetched_at: str | None = None) -> dict:
    """Срезы станций -> системы формы region_cache -> upsert_fast_prices.
    Источник per-source: slices 'spansh_station' и 'edsm' записываются РАЗНЫМИ
    вызовами (у каждого свой source — честная provenance-колонка).
    fetched_at — момент скачивания ДАННЫХ (R2-01: доуполнение из region-кэша
    передаёт generated_at региона); None — время записи (как раньше)."""
    by_source: dict[str, list] = {}
    for st in stations:
        src = str(st.get("source") or "spansh_station")
        if src not in ("spansh_station", "edsm"):
            src = "spansh_station"
        by_source.setdefault(src, []).append(st)
    total = {"markets": 0, "prices": 0}
    for src, slices in by_source.items():
        systems = _group_by_system(slices)
        if not systems:
            continue
        res = cache_db.upsert_fast_prices(db, systems,
                                          fetched_at=fetched_at, source=src)
        total["markets"] += int(res.get("markets") or 0)
        total["prices"] += int(res.get("prices") or 0)
    return total


def _group_by_system(slices: list) -> list:
    """Срезы станций -> [{name, id64, x, y, z, stations:[срез]}] (вход
    upsert_fast_prices — форма region_cache)."""
    systems: dict[str, dict] = {}
    for st in slices:
        sname = str(st.get("system_name") or "").strip()
        if not sname:
            continue
        rec = systems.setdefault(sname, {"name": sname, "id64": None,
                                         "x": None, "y": None, "z": None,
                                         "stations": []})
        if rec["id64"] is None and st.get("system_id64") is not None:
            rec["id64"] = st.get("system_id64")
        if rec["x"] is None:
            rec["x"], rec["y"], rec["z"] = (st.get("x"), st.get("y"),
                                            st.get("z"))
        rec["stations"].append(st)
    return list(systems.values())


def supplement_fast_from_region_cache(cache: dict | None,
                                      db: Path | None = None) -> dict:
    """R2-01 (ревью 05; вердикт 01 §1.5 sync_first + N-11): ЛОКАЛЬНО (без
    сети) доуполнить скелет fast_* из region-кэша после успешного прогона
    fetch_region в режиме sync_first — тот же срез, что и быстрый путь.
    Провенанс честный per-станция: source 'spansh' -> 'spansh_station',
    'edsm' -> 'edsm' (нормализация внутри _persist_stations); fetched_at —
    generated_at региона (момент скачивания ДАННЫХ, не момент копирования).
    Возврат: {"markets", "prices", "systems", "error"}; error != None —
    доуполнение не выполнено (запись не критична, вызывающий логирует)."""
    base = {"markets": 0, "prices": 0, "systems": 0, "error": None}
    if not isinstance(cache, dict):
        base["error"] = "region-кэш пуст"
        return base
    systems = [s for s in (cache.get("systems") or []) if isinstance(s, dict)]
    if not systems:
        base["error"] = "в region-кэше нет систем"
        return base
    db_path = db if db is not None else local_db()
    fetched_at = str((cache.get("meta") or {}).get("generated_at") or "") \
        or None
    try:
        slices = []
        for sysrec in systems:
            sname = str(sysrec.get("name") or "").strip()
            if not sname:
                continue
            coords = sysrec.get("coords") or {}
            base["systems"] += 1
            for st in sysrec.get("stations") or []:
                if not isinstance(st, dict):
                    continue
                sl = dict(st)
                sl["system_name"] = sname
                if sl.get("system_id64") is None:
                    sl["system_id64"] = sysrec.get("id64")
                # upsert_fast_prices читает координаты из среза станции;
                # в region-кэше они на уровне системы (coords)
                sl.setdefault("x", coords.get("x"))
                sl.setdefault("y", coords.get("y"))
                sl.setdefault("z", coords.get("z"))
                slices.append(sl)
        if not slices:
            base["error"] = "в region-кэше нет станций"
            return base
        res = _persist_stations(slices, db_path, fetched_at=fetched_at)
        base["markets"] = int(res.get("markets") or 0)
        base["prices"] = int(res.get("prices") or 0)
    except Exception as exc:  # noqa: BLE001 — сбой записи не роняет синк
        log.exception("fast_*: доуполнение из region-кэша не удалось")
        base["error"] = str(exc)
    return base


def _prohibited_map(stations: list) -> dict:
    """(система.lower(), станция.lower()) -> prohibited list | None.
    None — список НЕИЗВЕСТЕН (EDSM-путь запрещёнок не отдаёт): «неизвестно»
    ≠ «чисто» (вердикт §1.6 п.2)."""
    out = {}
    for st in stations:
        sname = str(st.get("system_name") or "").strip().lower()
        stname = str(st.get("name") or "").strip().lower()
        if not sname or not stname:
            continue
        prov = st.get("prohibited_commodities")
        out[(sname, stname)] = ([str(x) for x in prov]
                                if isinstance(prov, list) else None)
    return out


# --------------------------------------------- нормализатор fast_* -> кэш

def _fast_markets_rows(db: Path) -> list:
    """Шапки fast_markets (query_fast_prices отдаёт не все колонки схемы
    region_cache — читаем шапки напрямую, только чтение)."""
    con = sqlite3.connect(str(db), timeout=30.0)
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute(
            "SELECT system_name, station_name, market_id, system_id64, "
            "station_type, pads_large, pads_medium, pads_small, x, y, z, "
            "price_ts, fetched_at, source, prohibited_json FROM fast_markets")]
    finally:
        con.close()


def load_fast_region_cache(anchor_name: str | None, max_age_h: float | None = None,
                           db: Path | None = None) -> dict | None:
    """Нормализатор «fast_* -> схема region-кэша» (вердикт §1.2): результаты
    find_interstellar_offers/find_area_offers работают БЕЗ изменений под
    режимы. Возраст: market_update_time/data_date станции = price_ts (время
    РЫНКА в источнике); max_age_h отсекает станции с неизвестным price_ts
    (честная семантика «свежесть неизвестна», как query_fast_prices).
    None — данных нет."""
    db = db or local_db()
    if not Path(db).exists():
        return None
    try:
        heads = _fast_markets_rows(db)
        prices = cache_db.query_fast_prices(db, max_age_h=max_age_h)
    except sqlite3.Error as exc:
        log.warning("fast_*: чтение не удалось: %s", exc)
        return None
    if not heads and not prices:
        return None
    now = datetime.now(timezone.utc)
    # Станции с price_ts NULL/древним отсеиваются ниже по Шапкам (честный
    # фильтр возраста по market-времени, инвариант 4).
    by_sys: dict[str, dict] = {}
    anchor_coords = None
    for h in heads:
        sname = str(h.get("system_name") or "").strip()
        stname = str(h.get("station_name") or "").strip()
        if not sname or not stname:
            continue
        if max_age_h is not None:
            age = _ts_to_dt(h.get("price_ts"))
            if age is None or (now - age).total_seconds() / 3600.0 > max_age_h:
                continue
        sysrec = by_sys.setdefault(sname, {"name": sname, "id64": None,
                                           "coords": None, "stations": []})
        if sysrec["id64"] is None and h.get("system_id64") is not None:
            sysrec["id64"] = h["system_id64"]
        if sysrec["coords"] is None:
            sysrec["coords"] = _coords_of({"x": h.get("x"), "y": h.get("y"),
                                           "z": h.get("z")})
        # prohibited (follow-up ревью 05, вердикт §1.6 п.2): литерал 'null'/
        # отсутствие — «список не предоставлен» = «неизвестно» ДЛЯ ЛЮБОГО
        # источника («неизвестно ≠ чисто», безопасная сторона); '[]' — явный
        # пустой список (чисто); битый JSON/не-список — «неизвестно».
        # edsm — None как прежде (списков не отдаёт).
        prov = None
        if str(h.get("source") or "") != "edsm":
            raw_prov = h.get("prohibited_json")
            try:
                parsed = json.loads(raw_prov) \
                    if raw_prov is not None else None
                if isinstance(parsed, list):
                    prov = [str(x) for x in parsed]
            except ValueError:
                prov = None  # битый JSON — «неизвестно» (безопасно)
        pads = None
        if any(h.get(k) is not None for k in ("pads_large", "pads_medium",
                                              "pads_small")):
            pads = {"large": (True if h.get("pads_large") == 1 else
                              False if h.get("pads_large") == 0 else None),
                    "medium": (True if h.get("pads_medium") == 1 else
                               False if h.get("pads_medium") == 0 else None),
                    "small": (True if h.get("pads_small") == 1 else
                              False if h.get("pads_small") == 0 else None)}
        by_sys_st = sysrec["stations"]
        by_sys_st.append({
            "id": h.get("market_id"), "name": stname,
            "type": h.get("station_type"), "landing_pads": pads,
            "market_update_time": h.get("price_ts"),
            "data_date": h.get("price_ts"),
            "prohibited_commodities": prov,
            "commodities": [],  # заполняется из prices ниже
            "_prices": [],
        })
    if not by_sys:
        return None
    # Цены -> commodities станций.
    price_rows: dict[tuple, list] = {}
    for p in prices:
        key = (str(p.get("system_name") or "").lower(),
               str(p.get("station_name") or "").lower())
        price_rows.setdefault(key, []).append(p)
    for rec in by_sys.values():
        for st in rec["stations"]:
            rows = price_rows.get((rec["name"].lower(), st["name"].lower())) \
                or []
            st["commodities"] = [{
                "symbol": str(p.get("symbol") or ""),
                "name": str(p.get("symbol") or ""),
                "category": "",
                "buy_price": p.get("buy_price"),
                "sell_price": p.get("sell_price"),
                "demand": p.get("demand"),
                "supply": p.get("supply"),
            } for p in rows if p.get("symbol")]
            st.pop("_prices", None)
        # Шапки fast_markets без цен (пустой срез) в схему НЕ включаем —
        # правило 3 вердикта §1.4 действует и на чтении.
        rec["stations"] = [s for s in rec["stations"] if s["commodities"]]
    by_sys = {k: v for k, v in by_sys.items() if v["stations"]}
    if not by_sys:
        return None
    systems = [{"name": rec["name"], "id64": rec["id64"],
                "coords": rec["coords"], "stations": rec["stations"]}
               for rec in by_sys.values()]
    anchor = str(anchor_name or "").strip()
    anchor_sys = next((s for s in systems
                       if s["name"].lower() == anchor.lower()), None) if anchor \
        else None
    return {
        "meta": {"anchor": anchor or None, "radius_ly": None,
                 "generated_at": _now_iso(), "source": "fast",
                 "stats": {"systems_total": len(systems),
                           "systems_ok": len(systems)}},
        "anchor": {"name": anchor or (systems[0]["name"] if systems else ""),
                   "coords": (anchor_sys or {}).get("coords")},
        "systems": systems,
    }


def fast_overall_age_h(db: Path | None = None) -> tuple[float | None, int]:
    """(макс. возраст по ЧЕСТНОМУ price_ts в часах, число станций с
    неизвестным временем рынка). None, если данных нет. fetched_at в расчёт
    НЕ входит (инвариант 4)."""
    db = db or local_db()
    if not Path(db).exists():
        return None, 0
    try:
        heads = _fast_markets_rows(db)
    except sqlite3.Error:
        return None, 0
    if not heads:
        return None, 0
    now = datetime.now(timezone.utc)
    max_age = None
    unknown = 0
    for h in heads:
        age = _ts_to_dt(h.get("price_ts"))
        if age is None:
            unknown += 1
            continue
        h_age = max(0.0, (now - age).total_seconds() / 3600.0)
        if max_age is None or h_age > max_age:
            max_age = h_age
    return max_age, unknown


# ------------------------------------------- loops -> ЛОКАЛЬНЫЙ пересчёт

def _time_config(cargo_max_t: int, capital_cr: int, time_model: dict) -> TradeConfig:
    """TradeConfig только для estimate_time_min (единая временная модель —
    вердикт §1.2: режим НЕ вводит своих констант; параметры из settings)."""
    return TradeConfig(
        ship_name="", cargo_max_t=int(cargo_max_t), pad_size="S",
        capital_cr=int(capital_cr),
        t_intra_min=float(time_model.get("t_intra_min", 3.0)),
        t_jump_min=float(time_model.get("t_jump_min", 4.0)),
        t_dock_min=float(time_model.get("t_dock_min", 3.0)),
        jump_range_ly=float(time_model.get("jump_range_ly", 15.0)),
        sco_multiplier=float(time_model.get("sco_multiplier", 0.5)),
        sco_threshold_ly=float(time_model.get("sco_threshold_ly", 15.0)),
        scouting=bool(time_model.get("scouting", False)),
        mode="loops")


def normalize_loops(loops_items: list, cfg: TradeConfig,
                    prohibited_map: dict | None = None,
                    anchor_coords: dict | None = None,
                    max_hops: int | None = None) -> dict:
    """ЛОКАЛЬНЫЙ пересчёт loops-кандидатов (вердикт §1.2 п.3, арбитраж F):

      volume = min(cargo, capital//buy_price, supply|inf, demand|inf)
      profit = volume*(sell-buy); время леги — estimate_time_min([dist], 1)
      (dist — ЛОКАЛЬНЫЙ 3D-евклид по x/y/z; пер-хоп `distance` Spansh НЕ
      используется); cr_per_h = profit/time*60; ранжир —
      rank_interstellar_offers (cr_per_h DESC).

      profit/average_profit Spansh игнорируются. Контрабанда (§1.6): лега
      отсекается, если товар ∈ prohibited станции ПРОДАЖИ (список известен);
      список неизвестен (None) — лега остаётся с пометкой «запрещёнка
      неизвестна». Travel-время «игрок -> начало петли» в cr_per_h НЕ
      включается; расстояние до петли — отдельно (summary["min_anchor_dist"]).

    Возврат: {"rows": [(InterstellarOffer, buy_price, sell_price), ...],
              "loops": [сводки петель], "n_legs", "excluded_prohibited",
              "unknown_prohibited", "def024_skipped_n" (WM2-E: число лег,
              отсеянных DEF-024 — 0 по умолчанию), "min_anchor_dist"}."""
    from app.trade_engine import InterstellarOffer
    prohibited_map = prohibited_map or {}
    now = datetime.now(timezone.utc)
    forbidden = {str(s).lower() for s in (cfg.forbidden_symbols or ())}
    rows = []
    loop_summaries = []
    excluded_prohibited = 0
    unknown_prohibited = 0
    def024_skipped = 0
    min_anchor_dist = None
    for loop in loops_items or []:
        if not isinstance(loop, dict):
            continue
        hops = [h for h in (loop.get("hops") or []) if isinstance(h, dict)]
        leg_rows = []
        loop_profit = 0
        loop_time = 0.0
        route_names = []
        loop_anchor_dist = None
        for hop in hops:
            src = hop.get("source") if isinstance(hop.get("source"), dict) \
                else {}
            dst = hop.get("destination") if isinstance(hop.get("destination"),
                                                        dict) else {}
            com = hop.get("commodity") if isinstance(hop.get("commodity"),
                                                     dict) else {}
            sc = src.get("source_commodity") or com.get("source_commodity") \
                or com
            dc = dst.get("destination_commodity") or com.get(
                "destination_commodity") or com
            name = str(com.get("name") or sc.get("name")
                       or dc.get("name") or "").strip()
            buy_p = _int_or(sc.get("buy_price"), 0)
            sell_p = _int_or(dc.get("sell_price"), 0)
            src_sys = str(src.get("system") or "").strip()
            dst_sys = str(dst.get("system") or "").strip()
            src_st = str(src.get("station") or "").strip()
            dst_st = str(dst.get("station") or "").strip()
            if not name or buy_p <= 0 or sell_p <= 0:
                continue  # семантика нулей v1: 0 = не продаётся/не покупается
            if name.lower() in forbidden or src_st.lower() in forbidden:
                continue
            # Контрабанда (§1.6): запрещён ли товар на станции ПРОДАЖИ.
            prov = prohibited_map.get((dst_sys.lower(), dst_st.lower()),
                                      "absent")
            if isinstance(prov, list) and name.lower() in {
                    str(x).lower() for x in prov}:
                if not ALLOW_PROHIBITED:
                    excluded_prohibited += 1
                    continue
            is_unknown = prov == "absent" or prov is None
            # Дистанция леги — ТОЛЬКО локальная (арбитраж F).
            src_c = _coords_of(src)
            dst_c = _coords_of(dst)
            if src_sys and src_sys == dst_sys:
                dist = None
            else:
                dist = _euclid(src_c, dst_c) if src_c and dst_c else None
            hops_n = math.ceil(dist / cfg.jump_range_ly) \
                if dist and dist > 0 else 0
            if max_hops is not None and hops_n > max_hops:
                continue
            supply = _int_or(sc.get("supply"), 0)
            demand = _int_or(dc.get("demand"), 0)
            # DEF-024 (контракт 04 §2): sc — строка ПОКУПКИ, dc — ПРОДАЖИ;
            # demand buy-строки читаем сырым: _int_or к None не применяем
            # (None — «неизвестно», правило молчит)
            _bd = sc.get("demand")
            if (supply == 0 and _bd is not None
                    and _int_or(_bd, 0) == 0):
                def024_skipped += 1
                continue  # рынок не торгует товаром — лег не строится
            if cfg.strict_stock and supply == 0:
                continue
            if cfg.strict_demand and demand == 0:
                continue
            volume = cfg.cargo_max_t
            if buy_p > 0:
                volume = min(volume, cfg.capital_cr // buy_p)
            if supply > 0:
                volume = min(volume, supply)
            if demand > 0:
                volume = min(volume, demand)
            if volume <= 0:
                continue
            unit_margin = sell_p - buy_p
            if unit_margin <= 0:
                continue
            margin_pct = unit_margin / buy_p * 100.0
            if margin_pct < cfg.min_margin_pct:
                continue
            profit = int(volume * unit_margin)
            if profit < cfg.min_profit_cr:
                continue
            time_min = estimate_time_min([dist], 1, cfg)
            age_dt = _ts_to_dt(src.get("market_updated_at"))
            if age_dt is None:
                age_dt = _ts_to_dt(dst.get("market_updated_at"))
            age_h = max(0.0, (now - age_dt).total_seconds() / 3600.0) \
                if age_dt else None
            offer = InterstellarOffer(
                buy_station_id=sync_service._fast_market_id(
                    src.get("market_id")),
                buy_station_name=src_st or "?",
                buy_system_name=src_sys or "?",
                buy_system_id64=None,
                sell_station_id=sync_service._fast_market_id(
                    dst.get("market_id")),
                sell_station_name=dst_st or "?",
                sell_system_name=dst_sys or "?",
                sell_system_id64=None,
                symbol=name, commodity_name=name,
                # §1.6 п.2: список запрещёнок станции продажи НЕИЗВЕСТЕН —
                # лега остаётся с построчной пометкой («неизвестно» ≠ «чисто»)
                category=("контрабанда неизвестна" if is_unknown else ""),
                # R2-02 (ревью 05): выставляем и contraband-поле — UI-рендер
                # пометки читает его в regional/chain-путях (category оставлена
                # для совместимости быстрого пути)
                contraband=(CONTRABAND_UNKNOWN if is_unknown
                            else CONTRABAND_OK),
                unit_margin_cr=unit_margin, margin_pct=margin_pct,
                volume_t=volume, profit_cr=profit,
                hops=hops_n,
                distance_ly=float(dist) if dist else 0.0,
                time_min=time_min,
                cr_per_h=profit / time_min * 60.0 if time_min > 0 else 0.0,
                legs=1, data_age_h=age_h if age_h is not None else 0.0,
                data_date="", source="fast:loops",
                age_flag=_age_flag_of(age_h),
            )
            leg_rows.append((offer, buy_p, sell_p, is_unknown))
            loop_profit += profit
            loop_time += time_min
            if not route_names:
                route_names.append(src_st or src_sys or "?")
            route_names.append(dst_st or dst_sys or "?")
            # Расстояние петли от якоря — локально (anchor_coords -> системы
            # хопов петли).
            if anchor_coords:
                for c in (src_c, dst_c):
                    if not c:
                        continue
                    d = _euclid(anchor_coords, c)
                    if d is not None and (loop_anchor_dist is None
                                          or d < loop_anchor_dist):
                        loop_anchor_dist = d
        if not leg_rows:
            continue
        for offer, bp, sp, is_unknown in leg_rows:
            if is_unknown:
                unknown_prohibited += 1
            rows.append((offer, bp, sp))
        loop_summaries.append({
            "route": " → ".join(route_names), "profit_cr": loop_profit,
            "time_min": loop_time,
            "cr_per_h": loop_profit / loop_time * 60.0
            if loop_time > 0 else 0.0,
            "anchor_dist": loop_anchor_dist,
            "legs": len(leg_rows),
        })
        if loop_anchor_dist is not None and (min_anchor_dist is None
                                             or loop_anchor_dist
                                             < min_anchor_dist):
            min_anchor_dist = loop_anchor_dist
    # Ранжир — ТОЛЬКО локальный CR/час (вердикт: чужой ранг не протёк).
    rows.sort(key=lambda r: (-r[0].cr_per_h, -r[0].profit_cr,
                             r[0].hops, r[0].distance_ly))
    loop_summaries.sort(key=lambda s: (-s["cr_per_h"], -s["profit_cr"]))
    return {"rows": rows, "loops": loop_summaries,
            "n_legs": len(rows), "excluded_prohibited": excluded_prohibited,
            "unknown_prohibited": unknown_prohibited,
            "def024_skipped_n": def024_skipped,
            "min_anchor_dist": min_anchor_dist}


def _int_or(v, default: int) -> int:
    if isinstance(v, bool) or v is None:
        return default
    if isinstance(v, (int, float)):
        return int(v)
    try:
        return int(str(v).strip())
    except ValueError:
        return default