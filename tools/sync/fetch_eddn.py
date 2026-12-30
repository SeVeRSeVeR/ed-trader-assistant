"""Цены из EDDN: точечная догрузка свежих commodity-сообщений в price_history.

Задача N7 (вечерний batch 2026-12-29; план — _expert_reports/evening-n7-analysis.md §4).
Факты источника (живая разведка 2026-12-29, артефакты _scratch/evening-n7/probe/):
  - у EDDN НЕТ публичного хранилища истории (freedesktop-хосты вымерли — GAPS ED-3);
    рабочий GET-путь — community-архив edgalaxydata.space, EDDN Index Lookup v2
    (OpenAPI: GET /stations/{name}?minDate=&limitMatches= -> StationData[] с
    Matches[{Schema, Timestamp, Extract, ...}]; GET /events/<file>/<lineno> ->
    полная EDDN-событие {header, message}).
  - схема commodity/3 (GitHub ECD... schemas, снимок probe/commodity-v3.0.json):
    message = {systemName, stationName, marketId, timestamp, commodities[]};
    commodity = {name (строчные CAPI-символы), buyPrice, sellPrice, stock,
    demand, meanPrice, ...}; buyPrice=0/stock=0 = «нет» (нет ордеров/стока).
  - capture-файлы архива (~242 МБ/сутки commodity) НЕ качаются — только
    точечные извлечения по Extract-URL матча.

Маппинг commodity/3 -> строки price_history (анализ §3.1):
  system_key   <- message.systemName (lower, как везде);
  station_key  <- БЕЗ id станции (marketId НЕ используется как id): записи без
                  'id' -> station_key = lower(stationName) (market_store.py
                  append_history), load_history найдёт их по station_name_key —
                  виджет F9 работает без правок market_store;
  symbol       <- commodity.name (строчные) -> CamelCase проекта через словари
                  data/fdevids/commodity_ru.json + commodity.csv (источники
                  i18n.by_sym); неизвестный символ — как есть (symbol — сырое
                  поле, записи не теряем);
  ts           <- message.timestamp (ISO 8601, как есть); fetched_at записи =
                  timestamp сообщения;
  buy_price/sell_price <- buyPrice/sellPrice, НО 0 -> None (0 = «нет», а не
                  «бесплатно» — иначе в истории появятся нулевые «цены»);
  demand       <- demand (как есть); supply <- stock (сток = сколько можно
                  ПРОДАТЬ станции — конвенция fetch_region).
Дедупликация — естественная: PK (system_key, station_key, symbol, ts) +
INSERT OR IGNORE (market_store.append_history). Таблицу systems НЕ трогаем
(её владелец — fetch_region; свежесть региона остаётся на Spansh/EDSM).

Фильтрация (анализ §3.3): StationData.SystemName обязан совпадать с целевой
системой из region-кэша (одноимённые станции в других системах — prices чужой
системы не попадут в историю);Matches — только Schema '/commodity/3', свежайшие
по Timestamp, не более MAX_EVENTS_PER_STATION на станцию.

Пайплон: --anchor/--region-cache (системы+станции из последнего region_*.json;
без аргументов — самый свежий кэш) либо --system (фильтр одной системы);
лимит станций на прогон --max-stations (дефолт 25 — риск §3.3-8: полный проход
региона = тысячи запросов). Pacing PAUSE_S=2.0 между ВСЕМИ запросами,
ретраи/backoff 2/4/8 — общий механизм fetch_region (_Pacer/_get_with_backoff).
Soft-deadline прогона EDDN_TIMEOUT_S (600 с); по исчерпании — частичный
результат (status partial, rc 2).

Честная обработка исходов (задача N7, п.3):
  - режим экономики 'offline' (settings.json) — 0 сети, status 'skipped', rc 0;
  - сервис недоступен/таймаут на ВСЕХ станциях — status 'error', rc 1, понятное
    сообщение в sync_state (ключ eddn_prices) и лог;
  - сервис работает, но commodity-событий нет (покрытие архива неравномерное —
    тихие станции могут не иметь ни одного) — status 'empty', rc 0, это НОРМАЛЬНЫЙ
    исход, а не ошибка; EDDN — ДОПОЛНЕНИЕ к Spansh/EDSM-синке, не замена.
  - цены получены, но запись склада price_history упала — status 'partial', rc 2
    (данные НЕ сохранены; сетевая часть при этом не считается ошибкой).

Статус — НОВЫЙ ключ sync_state "eddn_prices" (существующие НЕ трогаем); лог —
logs/sync.log (sc.log). Коды возврата: 0 — ok/empty/skipped; 2 — partial;
1 — error.

Тестируемость: все IO — через инъекции http(url, timeout)->JSON, sleep(s),
monotonic(), log(msg, level), mark(status, **details), now, settings_path,
store_path, region_cache; живых запросов в тестах нет.

За рамками v1 (анализ §4): ZeroMQ live-listener (pyzmq), поллинг истории
(242 МБ/сутки), фоновый автозапуск по расписанию, eddb2.io/Inara (нужны ключи),
merge EDDN-цен с ценами Spansh в единую «текущую» цену станции.
"""
import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sync_common as sc
import market_store as mstore
from fetch_region import (RegionFetchError, _Pacer, _get_with_backoff,
                          _parse_ts_iso)

SOURCE = "eddn_prices"          # НОВЫЙ ключ sync_state; существующие НЕ трогаем
LOOKUP_BASE = "https://edgalaxydata.space/eddn-lookup-v2"
COMMODITY_SCHEMA = "/commodity/3"   # Schema матча: https://eddn.edcd.io/schemas/commodity/3

# PAUSE_S здесь НЕ дублируется: пейсер _Pacer (fetch_region) держит свою
# PAUSE_S=2.0 между ВСЕМИ запросами (ED-8) — единый источник значения.
LIMIT_MATCHES = 100             # лимит Matches на станцию (дефолт API — 100)
MAX_EVENTS_PER_STATION = 5      # извлечений /events на станцию (анализ §4: ≤3-5)
MIN_DATE_DAYS = 7               # окно поиска свежих сообщений (minDate = now-Nd)
DEFAULT_MAX_STATIONS = 25       # лимит станций на прогон (риск §3.3-8)
EDDN_TIMEOUT_S = 600.0          # soft-deadline прогона ≤10 мин (анализ §4)
# rc-маппинг статусов: empty/skipped — НЕ ошибка (честный исход покрытия);
# partial — часть станций с ошибками, но данные собраны; error — провал.
_RC_BY_STATUS = {"ok": 0, "empty": 0, "skipped": 0, "partial": 2, "error": 1}
_ECONOMY_MODES = ("hybrid", "offline", "sync_first")


def _default_http(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": sc.UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


# ---------------------------------------------------------------- справочник symbol

_SYM_MAP: dict | None = None


def _symbol_map():
    """lower(CAPI-символ) -> CamelCase-символ проекта. Источники (те же, что
    у i18n.by_sym / нормализации fetch_region): keys data/fdevids/commodity_ru.json
    (CamelCase из игрового Market.json) + колонка symbol data/fdevids/commodity.csv.
    Сбой чтения справочников не фатален: пустая карта -> символы пишутся как есть
    (symbol — сырое поле price_history, записи не теряются)."""
    global _SYM_MAP
    if _SYM_MAP is not None:
        return _SYM_MAP
    out: dict = {}
    ru_path = sc.data_read_path("fdevids/commodity_ru.json")
    try:
        data = json.loads(ru_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for k in data:
                if isinstance(k, str) and k.strip():
                    out.setdefault(k.strip().lower(), k.strip())
    except (OSError, ValueError) as exc:
        sc.log(SOURCE, "WARNING: commodity_ru.json не прочитан (%s) — "
               "symbol-карта неполная" % exc, "WARNING")
    csv_path = sc.data_read_path("fdevids/commodity.csv")
    try:
        import csv as _csv
        with open(csv_path, encoding="utf-8", newline="") as fh:
            for r in _csv.DictReader(fh):
                s = (r.get("symbol") or "").strip()
                if s:
                    out.setdefault(s.lower(), s)
    except OSError as exc:
        sc.log(SOURCE, "WARNING: commodity.csv не прочитан (%s) — "
               "symbol-карта неполная" % exc, "WARNING")
    _SYM_MAP = out
    return out


# ---------------------------------------------------------------- парсинг

def _price_or_none(value):
    """Цена EDDN -> int; 0/None/нечисло -> None (0 = «нет ордеров», а не
    «бесплатно» — анализ §3.1/§3.3-5)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    n = int(value)
    return n if n > 0 else None


def _int_or_none(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def stations_url(station_name, min_date):
    """GET /stations/{name}: имя URL-энкодится; minDate — 'YYYY-MM-DD'
    (формат подтверждён живым замером #25 разведки, 200)."""
    return ("%s/stations/%s?limitMatches=%d&minDate=%s"
            % (LOOKUP_BASE, urllib.parse.quote(str(station_name)),
               LIMIT_MATCHES, min_date))


def parse_station_matches(payload, system_name,
                          limit=MAX_EVENTS_PER_STATION):
    """Ответ /stations/{name} -> MatchEntry commodity/3 целевой системы.
    Фильтры (анализ §3.3): StationData.SystemName == system_name (отсечение
    одноимённых станций ДРУГИХ систем; записи без SystemName — чужие/журнальные
    — отсекаются), Schema содержит '/commodity/3', Extract-URL присутствует.
    Сортировка: свежайшие по Timestamp первыми; не более limit штук."""
    if not isinstance(payload, list):
        return []
    target = str(system_name or "").strip().lower()
    if not target:
        return []
    out = []
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("SystemName") or "").strip().lower() != target:
            continue
        for m in entry.get("Matches") or []:
            if not isinstance(m, dict):
                continue
            if COMMODITY_SCHEMA not in str(m.get("Schema") or "").lower():
                continue
            if not str(m.get("Extract") or "").strip():
                continue
            out.append(m)
    out.sort(key=lambda m: str(m.get("Timestamp") or ""), reverse=True)
    return out[:max(0, int(limit))]


def map_event(payload, target_system, sym_map=None):
    """EDDN commodity/3-событие -> запись формата append_history (системная
    запись кэша region БЕЗ 'id' станции — station_key по имени станции,
    market_store.py append_history/load_history). None — не commodity-событие,
    пустые commodities или systemName не совпал с целевой системой
    (защита от одноимённых станций, §3.3-3)."""
    if not isinstance(payload, dict):
        return None
    msg = payload.get("message")
    if not isinstance(msg, dict):
        return None
    sys_name = str(msg.get("systemName") or "").strip()
    st_name = str(msg.get("stationName") or "").strip()
    ts = str(msg.get("timestamp") or "").strip()
    coms = msg.get("commodities")
    if not sys_name or not st_name or not ts or not isinstance(coms, list):
        return None
    if target_system and sys_name.lower() != str(target_system).strip().lower():
        return None
    smap = _symbol_map() if sym_map is None else sym_map
    out_coms = []
    for c in coms:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        out_coms.append({
            "symbol": smap.get(name.lower(), name),
            "buy_price": _price_or_none(c.get("buyPrice")),
            "sell_price": _price_or_none(c.get("sellPrice")),
            "demand": _int_or_none(c.get("demand")),
            "supply": _int_or_none(c.get("stock")),
        })
    if not out_coms:
        return None
    return {"name": sys_name, "fetched_at": ts,
            "stations": [{"name": st_name, "commodities": out_coms}]}


def collect_stations(cache, system=None):
    """Пары (system_name, station_name) из region-кэша: дедуп без регистра,
    system — фильтр по имени системы (None — все). Carrier-станций в кэше нет
    (fetch_region их исключает)."""
    seen = set()
    out = []
    target = str(system or "").strip().lower()
    for rec in (cache or {}).get("systems") or []:
        if not isinstance(rec, dict):
            continue
        sys_name = str(rec.get("name") or "").strip()
        if not sys_name:
            continue
        if target and sys_name.lower() != target:
            continue
        for st in rec.get("stations") or []:
            if not isinstance(st, dict):
                continue
            st_name = str(st.get("name") or "").strip()
            if not st_name:
                continue
            key = (sys_name.lower(), st_name.lower())
            if key in seen:
                continue
            seen.add(key)
            out.append((sys_name, st_name))
    return out


def find_region_cache(anchor=None, cache_dir=None):
    """Самый свежий region_*.json (по meta.generated_at) в каталоге кэшей
    (sc.region_cache_dir); anchor — фильтр по meta.anchor (без регистра).
    None — файла нет/битых только/нет совпадений по якорю."""
    cdir = Path(cache_dir) if cache_dir else sc.region_cache_dir()
    if not cdir.exists():
        return None
    best = None
    best_ts = None
    target = str(anchor or "").strip().lower()
    for p in sorted(cdir.glob("region_*.json")):
        try:
            meta = json.loads(p.read_text(encoding="utf-8")).get("meta") or {}
        except (OSError, ValueError):
            continue
        if not isinstance(meta, dict):
            continue
        if target and str(meta.get("anchor") or "").strip().lower() != target:
            continue
        ts = _parse_ts_iso(meta.get("generated_at"))
        if ts is None:
            continue
        if best_ts is None or ts > best_ts:
            best, best_ts = p, ts
    return best


def _economy_mode(settings_path=None):
    """Режим экономики из settings.json (%LOCALAPPDATA%\\EDTraderAssistant,
    формула sc.user_data_root). Offline-гейт скрипта: в режиме «только
    сохранённые данные» сеть НЕ используется вообще (инвариант 0 сети).
    Файла нет/мусор — 'hybrid' (дефолт приложения)."""
    p = (Path(settings_path) if settings_path
         else sc.user_data_root() / "settings.json")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "hybrid"
    mode = str((data or {}).get("economy_mode") or "hybrid").strip().lower()
    return mode if mode in _ECONOMY_MODES else "hybrid"


# ---------------------------------------------------------------- основной поток

def fetch_eddn_prices(*, http=None, sleep=time.sleep, monotonic=time.monotonic,
                      log=None, mark=None, now=None, region_cache=None,
                      anchor=None, system=None,
                      max_stations=DEFAULT_MAX_STATIONS,
                      min_date_days=MIN_DATE_DAYS, store_path=None,
                      timeout_s=EDDN_TIMEOUT_S, settings_path=None):
    """Догрузка цен EDDN в price_history. Возвращает
    {"status": ok|empty|partial|error|skipped, "detail": str, "stats": dict}.
    Сетевые ошибки отдельной станции/события не фатальны (stats.errors);
    фатальны: offline-режим (skipped), отсутствие region-кэша, провал
    ВСЕХ станций (error)."""
    http = http or _default_http
    if log is None:
        def log(msg, level="INFO"):
            sc.log(SOURCE, msg, level)
    if mark is None:
        def mark(status, **details):
            sc.mark(SOURCE, status, **details)
    if now is None:
        now = datetime.now(timezone.utc)
    t0 = monotonic()
    stats = {"requests": 0, "errors": []}

    def counted(url, timeout=30):
        stats["requests"] += 1
        return http(url, timeout=timeout)

    # 1) offline-гейт: 0 сети при режиме «только сохранённые данные»
    mode = _economy_mode(settings_path)
    if mode == "offline":
        detail = ("режим экономики 'offline': сеть не используется — "
                  "цены EDDN не загружались")
        log(detail)
        mark("skipped", reason=sc.flat(detail))
        return {"status": "skipped", "detail": detail, "stats": dict(stats)}

    # 2) region-кэш: системы+станции берём ОТТОГДА (якорь/путь — вход,
    #    иначе самый свежий кэш каталога)
    cache_path = None
    if region_cache:
        cache_path = Path(region_cache)
        if not cache_path.exists():
            detail = "region-кэш не найден: %s" % cache_path
            log(detail, "ERROR")
            mark("error", error=sc.flat(detail))
            return {"status": "error", "detail": detail, "stats": dict(stats)}
    else:
        cache_path = find_region_cache(anchor=anchor)
        if cache_path is None:
            detail = ("region-кэш не найден%s — сначала синхронизируйте "
                      "экономику региона"
                      % (" для якоря «%s»" % anchor if anchor else ""))
            log(detail, "ERROR")
            mark("error", error=sc.flat(detail))
            return {"status": "error", "detail": detail, "stats": dict(stats)}
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        detail = "region-кэш %s не разобран (%s)" % (cache_path.name, e)
        log(detail, "ERROR")
        mark("error", error=sc.flat(detail))
        return {"status": "error", "detail": detail, "stats": dict(stats)}

    stations = collect_stations(cache, system=system)
    if not stations:
        detail = ("в region-кэше %s нет станций%s — нечего запрашивать"
                  % (cache_path.name,
                     " (система «%s»)" % system if system else ""))
        log(detail, "WARN")
        mark("empty", reason=sc.flat(detail), cache=str(cache_path))
        return {"status": "empty", "detail": detail,
                "stats": dict(stats, stations_total=0, cache=str(cache_path))}
    truncated = len(stations) > max(0, int(max_stations))
    if truncated:
        log("станций в кэше %d — лимит прогона %d (остальные в следующий раз "
            "или --max-stations)" % (len(stations), int(max_stations)))
        stations = stations[:int(max_stations)]

    min_date = (now - timedelta(days=int(min_date_days))).strftime("%Y-%m-%d")
    pacer = _Pacer(sleep)
    sym_map = _symbol_map()
    records = []
    st_ok = st_empty = st_failed = 0
    ev_parsed = ev_failed = 0
    timed_out = False
    log("EDDN: %d станций, minDate=%s, лимит извлечений %d/станцию"
        % (len(stations), min_date, MAX_EVENTS_PER_STATION))

    for i, (sys_name, st_name) in enumerate(stations, 1):
        if monotonic() - t0 > timeout_s:
            timed_out = True
            log("таймаут %.0f с — прерываю на станции %d/%d (частичный "
                "результат)" % (timeout_s, i, len(stations)), "WARN")
            break
        label = "%s/%s" % (sys_name, st_name)
        try:
            payload = _get_with_backoff(
                counted, stations_url(st_name, min_date),
                "stations/%s" % label, pacer, log)
        except RegionFetchError as e:
            st_failed += 1
            stats["errors"].append("%s: %s" % (label, e))
            log("%s: %s" % (label, e), "WARN")
            continue
        matches = parse_station_matches(payload, sys_name)
        if not matches:
            st_empty += 1
            continue  # покрытие: у станции нет свежих commodity-сообщений
        station_records = 0
        for m in matches:
            if monotonic() - t0 > timeout_s:
                timed_out = True
                break
            try:
                ev = _get_with_backoff(
                    counted, str(m["Extract"]).strip(),
                    "events/%s" % label, pacer, log)
            except RegionFetchError as e:
                ev_failed += 1
                stats["errors"].append("%s: %s" % (label, e))
                log("%s: %s" % (label, e), "WARN")
                continue
            rec = map_event(ev, sys_name, sym_map)
            if rec is None:
                ev_failed += 1
                continue
            records.append(rec)
            ev_parsed += 1
            station_records += 1
        if station_records:
            st_ok += 1
        else:
            st_empty += 1
        if i % 10 == 0 or i == len(stations):
            log("прогресс: %d/%d станций (ok=%d empty=%d failed=%d, "
                "событий=%d, запросов=%d)"
                % (i, len(stations), st_ok, st_empty, st_failed,
                   ev_parsed, stats["requests"]))

    # 3) запись в склад (append_history + prune — паттерн fetch_region);
    #    сбой склада ПОНЖАЕТ итоговый статус до 'partial' (данные не
    #    сохранены), сетевую часть прогона не роняет.
    rows = 0
    store_db = (Path(store_path) if store_path is not None
                else cache_path.parent / "market_store.db")
    store_failed = False
    if records:
        try:
            rows = mstore.append_history(store_db, records)
            mstore.prune_history(store_db)
        except Exception as e:  # noqa: BLE001 — сбой склада не роняет прогон
            store_failed = True
            stats["errors"].append("склад: %s" % e)
            log("склад price_history %s не обновлён (%s)" % (store_db, e),
                "WARN")

    elapsed = round(monotonic() - t0, 1)
    stats.update({
        "stations_total": len(stations), "stations_ok": st_ok,
        "stations_empty": st_empty, "stations_failed": st_failed,
        "events_parsed": ev_parsed, "events_failed": ev_failed,
        "rows_appended": rows, "cache": str(cache_path),
        "min_date": min_date, "elapsed_s": elapsed,
    })
    if (timed_out is False and st_failed == len(stations)
            and st_failed > 0 and not records):
        # ВСЕ станции упали на сетевом уровне — сервис недоступен (честный
        # error; частичные исходы ниже)
        status = "error"
        detail = ("сервис EDDN-архива недоступен для всех %d станций "
                  "(см. sync_state/logs)" % st_failed)
        mark("error", error=sc.flat(detail), **stats)
        log(detail, "ERROR")
        return {"status": status, "detail": detail, "stats": stats}
    if timed_out:
        status = "partial"
        detail = ("частичный результат: таймаут %.0f с, добавлено %d %s цен"
                  % (timeout_s, rows, _plural_prices(rows)))
    elif st_failed:
        status = "partial"
        detail = ("частично: станций с ошибкой %d из %d, добавлено %d %s цен"
                  % (st_failed, len(stations), rows, _plural_prices(rows)))
    elif not records:
        status = "empty"
        detail = ("EDDN-архив не содержит свежих commodity-сообщений по "
                  "выбранным станциям за %d дней — покрытие архива "
                  "неравномерное, это нормальный исход" % int(min_date_days))
    elif store_failed:
        status = "partial"
        detail = ("частично: цены получены (%d %s), но склад price_history "
                  "не обновлён — см. WARN в логах"
                  % (rows, _plural_prices(rows)))
    else:
        status = "ok"
        detail = ("добавлено %d %s цен с %d станций (%d событий)"
                  % (rows, _plural_prices(rows), st_ok, ev_parsed))
    mark(status, **stats)
    log("%s: %s" % (status, detail))
    return {"status": status, "detail": detail, "stats": stats}


def _plural_prices(n):
    """русский плюрал для «запись/записи/записей цен»."""
    n = int(n)
    if n % 10 == 1 and n % 100 != 11:
        return "запись"
    if 2 <= n % 10 <= 4 and (n % 100 < 10 or n % 100 >= 20):
        return "записи"
    return "записей"


def build_arg_parser():
    p = argparse.ArgumentParser(
        description="Точечная догрузка цен EDDN (community-архив "
                    "edgalaxydata.space) в price_history")
    p.add_argument("--anchor", default=None,
                   help="якорь для поиска region-кэша (по умолчанию — самый "
                        "свежий кэш каталога)")
    p.add_argument("--region-cache", default=None,
                   help="явный путь region_*.json (системы+станции)")
    p.add_argument("--system", default=None,
                   help="фильтр: обрабатывать только эту систему")
    p.add_argument("--max-stations", type=int, default=DEFAULT_MAX_STATIONS,
                   help="лимит станций на прогон (дефолт %d)"
                        % DEFAULT_MAX_STATIONS)
    p.add_argument("--min-date-days", type=int, default=MIN_DATE_DAYS,
                   help="окно свежести сообщений, дней (дефолт %d)"
                        % MIN_DATE_DAYS)
    p.add_argument("--store", default=None,
                   help="путь склада market_store.db (по умолчанию — рядом с "
                        "region-кэшем)")
    p.add_argument("--timeout", type=float, default=EDDN_TIMEOUT_S,
                   help="soft-deadline прогона, с (дефолт %.0f)"
                        % EDDN_TIMEOUT_S)
    return p


def main(argv=None):
    args = build_arg_parser().parse_args(argv)
    try:
        result = fetch_eddn_prices(
            region_cache=args.region_cache, anchor=args.anchor,
            system=args.system, max_stations=args.max_stations,
            min_date_days=args.min_date_days, store_path=args.store,
            timeout_s=args.timeout)
    except RegionFetchError as e:
        sc.log(SOURCE, "error: %s" % e, "ERROR")
        sc.mark(SOURCE, "error", error=sc.flat(str(e)))
        return 1
    return _RC_BY_STATUS.get(result["status"], 1)


if __name__ == "__main__":
    sys.exit(main())