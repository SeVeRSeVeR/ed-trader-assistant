"""Синхронизация региона от якоря: EDSM (+Spansh-дампы рынков) ->
%LOCALAPPDATA%\\EDTraderAssistant\\data\\economy\\region_<anchor>_<radius>.json
(пользовательский каталог sync_common.region_cache_dir — вне dist).

Основание: спека v2 «Лучшие контракты от текущей точки» (docs/interstellar-spec.md
§2 слой 2, §3.1, §4 решения Q1/Q4) + дизайн-ревью night-11 (D2, риски R1–R8).

Цепочка (выбор id64-варианта — живой бюджет ≤3 запроса, 2026-12-27, исполнитель A):
  1. EDSM GET api-v1/sphere-systems?systemName=<якорь>&radius=<ly>&showCoordinates=1
     — ОДИН запрос, радиус ≤100 ly (жёстко отклоняется >100); ответ: системы с
     name/coords/distance, БЕЗ id64 (сверено лично ГА 2026-12-27).
  2. Резолв id64 — ЖИВЫЕ ПРОВЕРКИ (pacing ≥2 с между запросами):
     Q1 POST api-v1/systems {"systemName": ["Sol","Alpha Centauri"]} -> 200,
        элементы ТОЛЬКО {"name": ...} — id64 НЕТ;
     Q2 тот же батч с showCoordinates=1&showPrimaryKey=1 -> 200,
        {"name","coords","coordsLocked"} — id64 ВСЁ ЕЩЁ НЕТ => вариант (а) ОТКЛОНЁН;
     Q3 GET api-system-v1/stations/market?systemName=Alpha%20Centauri (без
        stationName) -> 200, тело "{}" (2 байта) — рынок по ОДНОЙ строке
        systemName не отдаётся => рынки запрашиваются ПОСТАНЦИОННО с stationName
        (формат подтверждён night-10a: 41 commodity с buy/sell/demand/stock,
        docs/sources.md №41). ВАРИАНТ (б) был выбран на night-12 (EDSM-рынки);
     night-19 перевёл основной источник рынков на Spansh-дампы (см. ниже).
     Spansh /api/dump/{id64} (метод v1 fetch_economy) — БОЛЕЕ БОГАТЫЕ данные
     (pads/category/updateTime/prohibited) и рынки всей системы одним
     запросом; id64 системы приходит из ответа EDSM /stations (см. п.3) —
     выбран как основной источник рынков (решение ГА night-19).
  3. Догрузка экономик (night-19: ОСНОВНОЙ источник — Spansh-дамп системы):
     api-system-v1/stations?systemName=X — список станций + id64 СИСТЕМЫ
     (реальная форма dict {id, id64, name, stations, url}, живая проверка
     2026-12-27, Alpha Centauri); если id64 есть -> рынки ВСЕЙ системы
     ОДНИМ запросом: Spansh GET https://spansh.co.uk/api/dump/{id64}
     (формат дампа — снимок data/economy/snapshots/2026-12-27/
     sol_10477373803.json; конвенции нормализации — fetch_economy.py).
     FALLBACK на прежний путь EDSM per-station (source="edsm"): (а) у
     системы нет id64; (б) Spansh-запрос упал после ретраев; (в) дамп
     получен, но без рынков: api-system-v1/stations/market?systemName=X
     &stationName=Y по каждой станции (если в ответе /stations есть поле
     marketId — станции без него пропускаются); пустой ответ рынка "{}"
     -> у станции нет данных рынка (пропуск, не ошибка).
     Pacing ≥2 с (PAUSE_S) между ВСЕМИ запросами (тот же pacer у Spansh —
     ED-8), backoff 2/4/8 с на 429/5xx (образец fetch_coords.py).
  4. ЗАПИСЬ — ТОЛЬКО в отдельный кэш data/economy/region_<anchor>_<radius>.json
     (имя нормализуется slug'ом fetch_economy). НЕ трогает: systems.json,
     latest.txt, snapshots/, существующие ключи sync_state (риски R3/R5–R7).
     Статус — НОВЫЙ ключ sync_state "edsm_region" (имя отражает источник EDSM;
     дизайн-ревью предлагало "spansh_region" под вариант (а) — он не выбран).
     TTL-кэш 6 ч (REGION_TTL_S, sources.md №28): повторный запуск при свежем
     кэше того же якоря/радиуса — без сети (--force — игнорировать кэш).
     Инкрементальный прогон (спека interstellar §6.2, night-18): кэш того же
     якоря/радиуса устарел -> системы с пер-системным fetched_at свежее TTL
     ПРОПУСКАЮТСЯ (данные переносятся в новый кэш без запросов; лог
     «skipped: N fresh, догружаем M»); у записей БЕЗ fetched_at вектором
     считается cache-level generated_at (обратная совместимость: старый кэш
     фонового прогона — легитимный вход). --force — полный перезапуск
     (инкремент-пропуск выключен).
  5. Логирование в logs/sync.log (sc.log) + прогресс каждые PROGRESS_EVERY
     систем; строка "estimated: N systems" до экономики (D2.4/R8).
  6. Таймаут: REGION_TIMEOUT_S по умолчанию — оценка с night-19: 2 запроса
     на систему (EDSM /stations + Spansh-дамп) × (PAUSE_S + накладные ~0.2 с)
     ≈ 4.4 с/систему; r=30 (~290 систем) ≈ 21 мин, r=100 (~2000+ систем)
     ≈ 2.5 ч — ПРЕВЫШАЕТ REGION_TIMEOUT_S (90 мин): на экстремальных
     радиусах при исчерпании soft-deadline пишется ЧАСТИЧНЫЙ кэш со
     статусом timeout (R2), код возврата 2.

Схема кэша (контракт для trade_engine v2 — find_interstellar_offers):
  {"meta": {"anchor", "radius_ly", "generated_at", "source": "edsm",
            "endpoints": {...}, "ttl_h", "timeout_s",
            "stats": {"systems_total", "systems_ok", "systems_empty",
                      "systems_fetched", "systems_fresh_skipped",
                      "systems_spansh", "systems_edsm_fallback",
                      "carriers_skipped",
                      "errors": [...], "requests", "elapsed_s"}},
   "anchor": {"name", "coords": {"x","y","z"}, "distance_ly": 0.0},
   "systems": [{"name", "id64": int|None (из EDSM /stations; None — нет),
                "coords": {...}|None, "distance_ly": float|None,
                "fetched_at": str (момент догрузки системы; в старом кэше
                              отсутствует — вектором служит generated_at),
                "stations": [{"id", "name", "type", "landing_pads": dict|None,
                              "market_update_time": str|None, "data_date": str|None,
                              # ДОПОЛНИТЕЛЬНЫЕ поля night-19 (обратимо: в старых
                              # записях отсутствуют — consumer'ы обязаны терпеть):
                              "source": "spansh"|"edsm",
                              "distance_to_arrival_ls": float|None,
                              "prohibited_commodities": list[str]|None,
                              "commodities": [{"symbol","name","category",
                                               "buy_price","sell_price",
                                               "supply","demand"}]}]}]}
Поля id64/landing_pads/category могут отсутствовать в источнике —
тогда None/""; consumer'ы обязаны это терпеть.

Тестируемость: все IO — через инъекции http(url, timeout)->JSON, sleep(s),
monotonic(), log(msg, level), mark(status, **details); живых запросов в тестах нет.
Коды возврата: 0 — ok/cache_hit; 2 — partial/timeout; 1 — error (ни одна
система не загружена / параметры).
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sync_common as sc
import market_store as mstore
from fetch_economy import slug

SOURCE = "edsm_region"          # НОВЫЙ ключ sync_state; существующие НЕ трогаем
EDSM_V1 = "https://www.edsm.net/api-v1"
EDSM_SYS_V1 = "https://www.edsm.net/api-system-v1"
SPANSH_DUMP = "https://spansh.co.uk/api/dump"   # /{id64} — дамп системы
CACHE_DIR = sc.DATA / "economy"

MAX_RADIUS_LY = 100.0           # лимит EDSM sphere-systems (спека Q4)
DEFAULT_RADIUS_LY = 30.0        # спека Q4: дефолт 2 прыжка (~15 ly/прыжок)
PAUSE_S = 2.0                   # pacing между запросами (ED-8)
RETRIES = 3                     # попыток на запрос при 429/5xx/сетевых
BACKOFF_BASE = 2.0              # backoff: 2, 4, 8 с (образец fetch_coords.py)
REQUEST_TIMEOUT = 40            # сек на один HTTP-запрос
PROGRESS_EVERY = 10             # прогресс в лог каждые N систем
# Единый источник TTL «живого кэша» региона (спека interstellar §6.1: 6 ч —
# порог fresh; sources.md №28). sync_service.REGION_CACHE_TTL_H импортируется
# ОТСЮДА (единый источник для скрипта и моста, задача night-18).
REGION_CACHE_TTL_H = 6.0
REGION_TTL_S = REGION_CACHE_TTL_H * 3600   # TTL кэша региона, с
# Оценка прогона (night-19): 2 запроса/систему (EDSM /stations + Spansh-дамп)
# × ~2.2 с => ~4.4 с/систему; r=30 (~290 систем) ≈ 21 мин; r=100 (~2000+)
# ≈ 2.5 ч — за пределами REGION_TIMEOUT_S (частичный кэш, статус timeout).
REGION_TIMEOUT_S = 10800.0      # 3 ч — покрывает худший случай r=100 ly (~2.5 ч,
                                # 2 запроса/систему × pacing 2 с); partial+инкремент —
                                # запасной путь при обрыве (решение ГА night-19)
REGION_CONFIRM_LY = 60.0        # порог диалога подтверждения в UI (спека Q4;
#                                константа для задачи B — здесь только значение)


class RegionFetchError(RuntimeError):
    """Сетевая/парсинговая ошибка региона (текст — для лога и статуса)."""


def _default_http(url, timeout=REQUEST_TIMEOUT):
    req = urllib.request.Request(url, headers={"User-Agent": sc.UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


class _Pacer:
    """Пауза PAUSE_S между последовательными запросами (перед каждым, кроме
    первого). Backoff-паузы — дополнительно, поверх пейсинга."""

    def __init__(self, sleep):
        self._sleep = sleep
        self._first = True

    def wait(self):
        if not self._first:
            self._sleep(PAUSE_S)
        self._first = False


def _get_with_backoff(http, url, label, pacer, logfn):
    """Один GET с backoff на 429/5xx/сетевые ошибки (стиль fetch_coords.py):
    остальные 4xx — сразу наружу (повтор бессмысленен)."""
    pacer.wait()
    last = None
    for attempt in range(RETRIES):
        try:
            return http(url, timeout=REQUEST_TIMEOUT)
        except urllib.error.HTTPError as e:
            last = e
            if e.code != 429 and e.code < 500:
                raise RegionFetchError("%s: HTTP %d — повтор не выполняется"
                                       % (label, e.code)) from e
            if attempt < RETRIES - 1:
                pause = BACKOFF_BASE * (2 ** attempt)
                logfn("%s: HTTP %d — backoff %.0f с" % (label, e.code, pause),
                      "WARN")
                pacer._sleep(pause)
        except Exception as e:  # URLError, timeout, битый JSON — ретраим
            last = e
            if attempt < RETRIES - 1:
                pause = BACKOFF_BASE * (2 ** attempt)
                logfn("%s: %s — backoff %.0f с" % (label, e, pause), "WARN")
                pacer._sleep(pause)
    raise RegionFetchError("%s: %s (после %d попыток)" % (label, last, RETRIES)) \
        from last


def validate_radius(radius_ly):
    """Радиус (0, 100] ly; >100 — жёсткий отказ (лимит EDSM sphere, спека Q4)."""
    if not isinstance(radius_ly, (int, float)) or isinstance(radius_ly, bool):
        raise RegionFetchError("radius-ly должен быть числом, получено %r"
                               % (radius_ly,))
    if radius_ly <= 0:
        raise RegionFetchError("радиус должен быть > 0 ly (получено %s)"
                               % radius_ly)
    if radius_ly > MAX_RADIUS_LY:
        raise RegionFetchError(
            "радиус %s ly превышает лимит EDSM sphere-systems %.0f ly — "
            "уменьшите радиус (спека v2 Q4: верхняя граница 100 ly)"
            % (radius_ly, MAX_RADIUS_LY))
    return float(radius_ly)


def cache_path(anchor, radius_ly, out=None, only_anchor=False):
    """data/economy/region_<anchor>_<radius>.json (имя нормализуется slug'ом);
    only_anchor=True — отдельный файл region_<anchor>_anchor.json (1 система,
    радиус не влияет), чтобы односистемный кэш не подменял полный регион.
    out — явный путь (CLI --out / тесты)."""
    if out is not None:
        return Path(out)
    cdir = sc.region_cache_dir()
    if only_anchor:
        return cdir / ("region_%s_anchor.json" % slug(anchor))
    return cdir / ("region_%s_%s.json" % (slug(anchor), ("%g" % radius_ly)))


def _parse_ts_iso(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def load_incremental_cache(path, anchor, radius_ly, logfn, only_anchor=False):
    """Кэш того же якоря/радиуса (или only_anchor-кэша того же якоря) ЛЮБОГО
    возраста; None — файла нет/битый/другой якорь, режим или радиус."""
    if not path.exists():
        return None
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        logfn("кэш %s не разобран (%s)" % (path.name, e), "WARN")
        return None
    meta = cache.get("meta") or {}
    if meta.get("anchor") != anchor:
        return None
    if only_anchor:
        if not meta.get("only_anchor"):
            return None
    elif meta.get("only_anchor") or float(meta.get("radius_ly", -1)) \
            != float(radius_ly):
        return None
    return cache


def load_fresh_cache(path, anchor, radius_ly, now, logfn, only_anchor=False):
    """TTL-кэш: файл есть, якорь/режим/радиус совпадают, generated_at свежее
    TTL — вернуть распарсенный кэш; иначе None (нужен сетевой прогон)."""
    cache = load_incremental_cache(path, anchor, radius_ly, logfn,
                                   only_anchor=only_anchor)
    if cache is None:
        return None
    generated = _parse_ts_iso((cache.get("meta") or {}).get("generated_at"))
    if generated is None:
        return None
    age_s = (now - generated).total_seconds()
    if age_s < 0 or age_s >= REGION_TTL_S:
        logfn("кэш %s устарел (возраст %.1f ч ≥ TTL %.0f ч) — перезаписываю"
              % (path.name, age_s / 3600.0, REGION_TTL_S / 3600.0))
        return None
    logfn("кэш %s свежий (возраст %.1f ч < TTL %.0f ч) — сеть не дёргается"
          % (path.name, age_s / 3600.0, REGION_TTL_S / 3600.0))
    return cache


def record_fresh(rec, generated_old, now):
    """Пер-системная свежесть (спека interstellar §6.2): fetched_at записи;
    при его отсутствии (старый кэш без per-system меток) — вектором служит
    cache-level generated_at. Свежа, если 0 <= возраст < REGION_TTL_S."""
    if not isinstance(rec, dict):
        return False
    vec = _parse_ts_iso(rec.get("fetched_at"))
    if vec is None:
        vec = generated_old
    if vec is None:
        return False
    age_s = (now - vec).total_seconds()
    return 0 <= age_s < REGION_TTL_S
# ---------------------------------------------------------------- парсинг

import math


def parse_sphere(payload):
    """Ответ sphere-systems -> список систем {name, coords, distance_ly}.
    Формат (сверено night-10a/ГА): массив объектов name/coords/coordsLocked/
    distance/bodyCount; id64 НЕТ. Невалидный ответ -> RegionFetchError."""
    if not isinstance(payload, list):
        raise RegionFetchError("sphere-systems вернул не массив (%s)"
                               % type(payload).__name__)
    out = []
    seen = set()
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if not name or name in seen:
            continue
        seen.add(name)
        coords = entry.get("coords") or {}
        coords_out = None
        if all(isinstance(coords.get(k), (int, float)) for k in ("x", "y", "z")):
            coords_out = {"x": float(coords["x"]), "y": float(coords["y"]),
                          "z": float(coords["z"])}
        dist = entry.get("distance")
        out.append({"name": name, "coords": coords_out,
                    "distance_ly": float(dist) if isinstance(dist, (int, float))
                    else None})
    return out


def parse_stations(payload):
    """Ответ api-system-v1/stations -> список словарей станций.
    РЕАЛЬНАЯ форма (живая проверка 2026-12-27, Alpha Centauri): dict
    {id, id64, name, url, stations: [...]} — НЕ массив; defensive: список
    станций (старые моки) -> как есть; не dict/нет stations -> []."""
    if isinstance(payload, dict):
        payload = payload.get("stations")
    if not isinstance(payload, list):
        return []
    return [st for st in payload if isinstance(st, dict) and st.get("name")]


def parse_market(payload):
    """Ответ api-system-v1/stations/market -> (commodities, updated_at) или
    None, если данных рынка нет ("{}" — тихий ответ EDSM, sources №41;
    живой проверкой Q3 2026-12-27 установлено: без stationName ответ пустой)."""
    if not isinstance(payload, dict) or not payload:
        return None
    coms = payload.get("commodities")
    if not isinstance(coms, list) or not coms:
        return None
    updated = None
    for key in ("updatedAt", "updateTime", "lastUpdated", "date"):
        if payload.get(key):
            updated = str(payload[key])
            break
    return coms, updated


def normalize_commodity(raw):
    """Commodity EDSM -> схема кэша. Поля источника defensive: symbol может
    отсутствовать (тогда имя), supply — из 'stock' (семантика EDSM/EDDN:
    stock = запас станции), category может отсутствовать."""
    name = str(raw.get("name") or raw.get("symbol") or "")
    # symbol в EDSM per-station рынке отсутствует — канонический symbol FDEV
    # без пробелов ("Advanced Catalysers" -> "AdvancedCatalysers"), иначе
    # символы EDSM-станций не сойдутся с symbol Spansh при сопоставлении сделок
    symbol = str(raw.get("symbol") or name.replace(" ", ""))

    def _int(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return 0
    supply = raw.get("supply")
    if supply is None:
        supply = raw.get("stock")
    raw_dem = raw.get("demand")
    # demand=None («неизвестно») сохраняем отдельно от явного demand=0 —
    # при strict_demand движок отличает неизвестный спрос от нулевого
    demand = None if raw_dem is None else _int(raw_dem)
    return {"symbol": symbol, "name": name,
            "category": str(raw.get("category") or ""),
            "buy_price": _int(raw.get("buyPrice") or raw.get("buy_price")),
            "sell_price": _int(raw.get("sellPrice") or raw.get("sell_price")),
            "supply": _int(supply), "demand": demand}


def normalize_pads(raw):
    """Палы станции -> {"large","medium","small": bool|None} или None (нет
    данных). EDSM /stations палы, как правило, НЕ отдаёт (sources №41) —
    consumer фильтрует по палам только когда данные есть (постановка A3)."""
    pads = raw.get("landingPads") or raw.get("pads")
    if not isinstance(pads, dict):
        return None
    out = {}
    for size in ("large", "medium", "small"):
        v = pads.get(size)
        if isinstance(v, bool):
            out[size] = v
        elif isinstance(v, (int, float)):
            out[size] = bool(v > 0)
        else:
            out[size] = None
    return out or None


def _station_id(raw):
    for key in ("id", "marketId", "stationId"):
        v = raw.get(key)
        if isinstance(v, int):
            return v
        if isinstance(v, str) and v.isdigit():
            return int(v)
    return None


def parse_system_id64(payload):
    """id64 СИСТЕМЫ из сырого ответа EDSM api-system-v1/stations.
    Реальная форма (живая проверка 2026-12-27, Alpha Centauri): dict
    {id, id64, name, stations, url} — id64 относится к системе.
    Отсутствует/0/нечисловой -> None (нет id64 -> fallback EDSM per-station).
    Список станций (старые моки/защита) -> None."""
    if not isinstance(payload, dict):
        return None
    v = payload.get("id64")
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v if v > 0 else None
    if isinstance(v, str) and v.isdigit() and int(v) > 0:
        return int(v)
    return None


def _dist_ls(raw):
    """distanceToArrival (ls) -> float|None; defensивно (не числа/bool -> None).
    Поле есть и в дампе Spansh, и в ответе EDSM /stations (sources №41)."""
    v = raw.get("distanceToArrival")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def _edsm_ts(st, market_updated=None, fallback=None):
    """Метка времени рынка станции EDSM -> ISO 'YYYY-MM-DDTHH:MM:SSZ'.

    В реальном /api-system-v1/stations поле updateTime — СЛОВАРЬ
    {'market': '2026-12-27 07:45:42', ...}; market_updated из per-station
    ответа может быть None. Возвращает строку (fallback не-None), не dict/None.
    """
    raw = st.get("updateTime") if isinstance(st, dict) else None
    if isinstance(raw, dict):
        raw = raw.get("market")
    for cand in (raw, market_updated, fallback):
        if isinstance(cand, str) and cand.strip():
            s = cand.strip().replace(" ", "T")
            if not s.endswith("Z") and "+" not in s[10:]:
                s += "Z"
            return s
    return ""


def _needs_edsm_gap_fill(st, present_names):
    """Станция из EDSM /stations, которую стоит добрать вне Spansh-дампа:
    нет в уже собранном списке (по имени без регистра), не Fleet Carrier,
    не Odyssey Settlement (посадка корабля невозможна, у EDSM haveMarket=True
    у них всех), рынок не запрещён явно (marketId присутствует и falsy)."""
    name = str(st.get("name") or "").strip()
    if not name or name.lower() in present_names:
        return False
    if _is_carrier(st):
        return False
    if str(st.get("type") or "") == "Odyssey Settlement":
        return False
    if "marketId" in st and not st.get("marketId"):
        return False
    return True


_FDEV_CAT_MAP: dict | None = None


def _fd_category_map() -> dict:
    """symbol (нижний регистр, без пробелов) -> англ. category из FDEV CSV
    (для per-station рынка EDSM, где поле category отсутствует)."""
    global _FDEV_CAT_MAP
    if _FDEV_CAT_MAP is not None:
        return _FDEV_CAT_MAP
    import csv as _csv
    out = {}
    p = sc.data_read_path("fdevids/commodity.csv")
    try:
        with open(p, encoding="utf-8", newline="") as fh:
            for r in _csv.DictReader(fh):
                sym = (r.get("symbol") or "").replace(" ", "").lower()
                if sym and r.get("category"):
                    out.setdefault(sym, r["category"])
    except OSError as exc:
        # Вердикт 05 §6.1 место 14: сбой чтения CSV виден (канал sc.log —
        # конвенция файла; RESULT_JSON в fetch_region не печатается,
        # stdout главного потока свободен по контракту). Формат CSV и
        # выдача НЕ меняются.
        sc.log(SOURCE, "WARNING: commodity.csv категорий не прочитан (%s): %s"
               % (exc, p), "WARNING")
    _FDEV_CAT_MAP = out
    return out


def _edsm_market_commodities(coms) -> list[dict]:
    """Комодити per-station EDSM -> схема кэша, БЕЗ мёртвых справочных позиций.

    Реальный ответ EDSM (366–372 строки) включает ~280 позиций с 'id', stock=0 и
    demand=0 — станция их НЕ торгует (Consumer/Producer=False в Market.json,
    клиент игры их не показывает), а buyPrice у них — старая справочная цена
    (пример: Benitoite 34 153 при stock=0 на Chamberlain's Rest — купить в игре
    нельзя). Такие строки отсекаем. Строки без ключа 'id' (тестовые фикстуры и
    иные формы) и активные (stock>0 ИЛИ demand>0) проходят как раньше.
    Пустую category добиваем из FDEV CSV по symbol.
    """
    cat_map = _fd_category_map()
    out = []
    for c in coms:
        if not isinstance(c, dict):
            continue
        if ("id" in c and (c.get("stock") or 0) == 0
                and (c.get("demand") or 0) == 0):
            continue
        nc = normalize_commodity(c)
        if not nc["category"]:
            key = nc["symbol"].replace(" ", "").lower()
            nc["category"] = cat_map.get(key, "")
        out.append(nc)
    return out


def _fetch_edsm_station(st, sys_name, counted, pacer, log, now_str):
    """Один рынок станции через EDSM /stations/market -> dict записи кэша
    (схема fetch_region) или None, если рынок пуст/недоступен."""
    sname = st["name"]
    market_url = ("%s/stations/market?systemName=%s&stationName=%s"
                  % (EDSM_SYS_V1, urllib.parse.quote(sys_name),
                     urllib.parse.quote(sname)))
    parsed = parse_market(_get_with_backoff(
        counted, market_url, "market/%s/%s" % (sys_name, sname), pacer, log))
    if parsed is None:
        return None
    coms, updated = parsed
    ts = _edsm_ts(st, updated, now_str)
    return {
        "id": _station_id(st), "name": sname,
        "type": st.get("type"),
        "landing_pads": normalize_pads(st),
        "market_update_time": ts,
        "data_date": ts,
        "distance_to_arrival_ls": _dist_ls(st),
        "body_name": ((st.get("body") or {}).get("name")
                      if isinstance(st.get("body"), dict) else None),
        "prohibited_commodities": None,
        "source": "edsm",
        "commodities": _edsm_market_commodities(coms),
    }


def _is_carrier(st):
    """Carrier-станция (Drake-Class Carrier и пр.) — ИСКЛЮЧАЕТСЯ из кэша
    (решение ГА 2026-12-27): перемещаемые, данные устаревают/аномальны
    (live-прогон r=30: 125x спреды и возраст 10 000+ ч у carrier-рынков);
    канон ed.db (Sol) содержит только стационарные станции."""
    return "carrier" in str((st or {}).get("type") or "").lower()


def map_spansh_dump(payload, carrier_skipped=None, body_by_name=None):
    """Список станций СХЕМЫ кэша из дампа Spansh /api/dump/{id64}.

    Формат дампа (снимок data/economy/snapshots/2026-12-27/sol_10477373803.json,
    конвенции fetch_economy.py): {"system": {date, id64, name, stations: [{
    name, type, distanceToArrival, updateTime, landingPads, market:
    {updateTime, prohibitedCommodities, commodities: [{name, symbol, category,
    buyPrice, sellPrice, demand, supply}]}}, ...]}, ...}.

    Станции без market/с пустыми commodities ПРОПУСКАЮТСЯ (семантика "{}"
    EDSM: у станции нет данных рынка). Комодити — через normalize_commodity
    (те же конвенции, что EDSM-путь: symbol<-symbol|name, supply<-supply|stock).
    data_date: market.updateTime станции, fallback system.date (свежесть
    дампа в целом). Возвращает список (может быть пустым — дамп без рынков
    -> вызывающая сторона делает fallback на EDSM per-station)."""
    if not isinstance(payload, dict):
        raise RegionFetchError("spansh dump: не dict (%s)"
                               % type(payload).__name__)
    system = payload.get("system")
    if not isinstance(system, dict):
        system = {}
    stations = system.get("stations")
    if not isinstance(stations, list):
        stations = []
    sys_date = system.get("date")
    sys_date = str(sys_date) if sys_date else None
    out = []
    for st in stations:
        if not isinstance(st, dict) or not st.get("name"):
            continue
        if _is_carrier(st):
            if carrier_skipped is not None:
                carrier_skipped.append(st.get("name"))
            continue  # carrier-станция исключается (решение ГА 2026-12-27)
        market = st.get("market")
        if not isinstance(market, dict):
            continue
        coms = market.get("commodities")
        if not isinstance(coms, list) or not coms:
            continue  # станция без данных рынка — пропуск (семантика "{}")
        updated = market.get("updateTime")
        updated = str(updated) if updated else None
        prohibited = market.get("prohibitedCommodities")
        out.append({
            "id": _station_id(st), "name": st["name"],
            "type": st.get("type"),
            "landing_pads": normalize_pads(st),
            "market_update_time": st.get("updateTime") or updated,
            "data_date": updated or sys_date,
            "distance_to_arrival_ls": _dist_ls(st),
            "body_name": ((body_by_name or {}).get(str(st.get("name") or "")
                                                .strip().lower())),
            "prohibited_commodities": ([str(c) for c in prohibited]
                                       if isinstance(prohibited, list) else None),
            "source": "spansh",
            "commodities": [normalize_commodity(c) for c in coms
                            if isinstance(c, dict)],
        })
    return out


def _euclid(a, b):
    return math.sqrt(sum((a[k] - b[k]) ** 2 for k in ("x", "y", "z")))# ---------------------------------------------------------------- основной поток

def fetch_region(anchor, radius_ly, *, http=None, sleep=time.sleep,
                 monotonic=time.monotonic, log=None, mark=None, out=None,
                 force=False, timeout_s=REGION_TIMEOUT_S, now=None,
                 only_anchor=False, refresh=False, store_path=None):
    """Загрузка региона. Возвращает dict:
    {"status": ok|cache_hit|partial|timeout|error, "cache": dict|None,
     "path": Path|None, "stats": dict}. Сетевые ошибки отдельной системы не
    фатальны — фиксируются в stats.errors; фатальны ошибки sphere/якоря и
    ситуация «ни одна система не загружена»."""
    http = http or _default_http
    if log is None:
        def log(msg, level="INFO"):
            sc.log(SOURCE, msg, level)
    if mark is None:
        def mark(status, **details):
            sc.mark(SOURCE, status, **details)
    if now is None:
        now = datetime.now(timezone.utc)
    radius_ly = validate_radius(radius_ly)
    path = cache_path(anchor, radius_ly, out, only_anchor=only_anchor)
    store_db = (Path(store_path) if store_path is not None
                else (Path(path).parent / "market_store.db"))
    t0 = monotonic()
    stats = {"requests": 0}

    old_cache = None
    if not force:
        # refresh=True: не брать общий TTL-кэш целиком, но СОХРАНИТЬ per-system
        # инкрементальный пропуск свежих систем (old_cache ниже) и склад store_db
        if not refresh:
            cached = load_fresh_cache(path, anchor, radius_ly, now, log,
                                      only_anchor=only_anchor)
            if cached is not None:
                return {"status": "cache_hit", "cache": cached, "path": path,
                        "stats": dict((cached.get("meta") or {}).get("stats") or {})}
        # Инкрементальный прогон (спека interstellar §6.2): кэш того же
        # якоря/радиуса устарел — системы со свежим per-system fetched_at
        # переносятся в новый кэш БЕЗ запросов; --force этот путь выключает.
        old_cache = load_incremental_cache(path, anchor, radius_ly, log,
                                           only_anchor=only_anchor)
    old_by_name = {}
    generated_old = None
    if old_cache is not None:
        generated_old = _parse_ts_iso(
            (old_cache.get("meta") or {}).get("generated_at"))
        for rec in old_cache.get("systems") or []:
            if isinstance(rec, dict) and rec.get("name"):
                old_by_name[str(rec["name"])] = rec

    pacer = _Pacer(sleep)

    def counted(url, timeout=REQUEST_TIMEOUT):
        stats["requests"] += 1
        return http(url, timeout=timeout)

    # 1) sphere — ОДИН запрос на регион (при only_anchor сфера НЕ запрашивается:
    # систем ровно одна — якорь; запрос ниже — только coords якоря)
    if only_anchor:
        systems = []
        log("режим «только система якоря»: сфера не запрашивается, цель — "
            "только '%s'" % anchor)
    else:
        sphere_url = ("%s/sphere-systems?systemName=%s&radius=%s&showCoordinates=1"
                      % (EDSM_V1, urllib.parse.quote(anchor), ("%g" % radius_ly)))
        try:
            systems = parse_sphere(
                _get_with_backoff(counted, sphere_url, "sphere-systems", pacer, log))
        except RegionFetchError as e:
            log("sphere-systems: %s" % e, "ERROR")
            mark("error", anchor=anchor, radius_ly=radius_ly,
                 error=sc.flat(str(e)))
            return {"status": "error", "cache": None, "path": path, "stats": stats}
        log("sphere: %d систем в радиусе %.4g ly от '%s'"
            % (len(systems), radius_ly, anchor))

    # Инкрементальный пропуск (спека §6.2): системы радиуса, чьи записи в
    # старом кэше свежи (fetched_at, fallback generated_old), — БЕЗ запросов.
    skip = set()
    if old_by_name:
        for s in systems:
            if record_fresh(old_by_name.get(s["name"]), generated_old, now):
                skip.add(s["name"])
        if record_fresh(old_by_name.get(anchor), generated_old, now):
            skip.add(anchor)

    # 2) якорь: coords из sphere-ответа или один дополнительный запрос
    #    (fresh-пропуск якоря: coords берутся из переносимой записи)
    anchor_entry = next((s for s in systems if s["name"] == anchor), None)
    anchor_coords = anchor_entry["coords"] if anchor_entry else None
    if anchor_coords is None and anchor in skip:
        rec_coords = (old_by_name.get(anchor) or {}).get("coords")
        if isinstance(rec_coords, dict):
            anchor_coords = rec_coords
    if anchor_coords is None and anchor not in skip:
        try:
            coords_url = ("%s/system?systemName=%s&showCoordinates=1"
                          % (EDSM_V1, urllib.parse.quote(anchor)))
            data = _get_with_backoff(counted, coords_url, "anchor-system",
                                     pacer, log)
            coords = (data or {}).get("coords") or {}
            if all(isinstance(coords.get(k), (int, float))
                   for k in ("x", "y", "z")):
                anchor_coords = {"x": float(coords["x"]),
                                 "y": float(coords["y"]),
                                 "z": float(coords["z"])}
            else:
                log("якорь '%s': coords не получены" % anchor, "WARN")
        except RegionFetchError as e:
            log("якорь '%s': %s" % (anchor, e), "WARN")
    if anchor_entry is None:
        anchor_entry = {"name": anchor, "coords": anchor_coords,
                        "distance_ly": 0.0}
        systems.append(anchor_entry)
    else:
        anchor_entry["coords"] = anchor_coords
        anchor_entry["distance_ly"] = 0.0
    if anchor_coords is None:
        log("координаты якоря недоступны — дистанции систем не вычислить",
            "ERROR")
    # Общий per-system склад рынков (market_store.db): системы, уже свежие по
    # fetched_at в складу (из ЛЮБОГО прошлого синка — другого радиуса или
    # режима «только якорь»), переиспользуются БЕЗ сетевых запросов.
    store_reused_n = 0
    if not force:
        fresh_store = mstore.load_fresh(
            store_db, [s["name"] for s in systems if s["name"] not in skip],
            now, REGION_TTL_S)
        for s in systems:
            nm = s["name"]
            if nm not in skip and nm.lower() in fresh_store:
                old_by_name[nm] = fresh_store[nm.lower()]
                skip.add(nm)
                store_reused_n += 1
        if store_reused_n:
            log("общий склад рынков: переиспользовано свежих систем без "
                "запросов — %d" % store_reused_n)

    if skip:
        log("инкрементально: skipped: %d fresh, догружаем %d"
            % (len(skip), len(systems) - len(skip)))

    # оценка до экономической фазы (D2.4/R8; night-19: 2 запроса/систему —
    # EDSM /stations + Spansh-дамп; fallback добавляет per-station запросы)
    est_min = len(systems) * 2 * (PAUSE_S + 0.2) / 60.0
    log("estimated: %d systems, оценка ~%.0f мин (2 запроса/систему, "
        "pacing %.1f с)" % (len(systems), est_min, PAUSE_S))

    # 3) экономики по системам (night-19: основной источник — Spansh-дамп
    #    системы, fallback — EDSM per-station); инкрементально: системы из
    #    skip переносятся из старого кэша БЕЗ запросов
    ok_n = empty_n = 0
    errors = []
    out_systems = []
    timed_out = False
    fresh_skipped = 0
    fetched_n = 0
    spansh_n = edsm_fb_n = 0
    carrier_n = 0                          # исключённых carrier-станций (решение ГА 2026-12-27)
    edsm_gap_n = [0]                       # добрано станций EDSM вне дампа Spansh
    now_str = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    for i, sysrec in enumerate(systems, 1):
        if monotonic() - t0 > timeout_s:
            timed_out = True
            log("таймаут %.0f с — прерываю на системе %d/%d (частичный кэш)"
                % (timeout_s, i, len(systems)), "WARN")
            break
        name = sysrec["name"]
        if name in skip:
            # fresh-пропуск (спека §6.2): запись переносится из старого кэша
            # как есть — fetched_at сохраняется (свежесть от момента догрузки)
            rec_out = dict(old_by_name[name])
            if name == anchor:
                rec_out["distance_ly"] = 0.0
                if anchor_coords:
                    rec_out["coords"] = anchor_coords
            elif anchor_coords and isinstance(rec_out.get("coords"), dict):
                rec_out["distance_ly"] = _euclid(anchor_coords, rec_out["coords"])
            stations_old = [s for s in (rec_out.get("stations") or [])
                            if isinstance(s, dict)]
            n_com = sum(len(s.get("commodities") or []) for s in stations_old)
            if stations_old and n_com > 0:
                ok_n += 1
            else:
                empty_n += 1
            fresh_skipped += 1
            out_systems.append(rec_out)
        else:
            fetched_n += 1
            try:
                stations_url = ("%s/stations?systemName=%s"
                                % (EDSM_SYS_V1, urllib.parse.quote(name)))
                stations_raw = _get_with_backoff(
                    counted, stations_url, "stations/%s" % name, pacer, log)
                sys_id64 = parse_system_id64(stations_raw)
                stations = parse_stations(stations_raw)
                body_by_name = {
                    str(s.get("name")).strip().lower(): (s.get("body") or {}).get("name")
                    for s in stations if isinstance(s, dict) and s.get("name")
                    and isinstance(s.get("body"), dict)}
                # основной источник: дамп ВСЕЙ системы одним Spansh-запросом
                station_out = None
                if sys_id64 is not None:
                    dump_url = "%s/%d" % (SPANSH_DUMP, sys_id64)
                    dump_ok = False
                    try:
                        dump = _get_with_backoff(
                            counted, dump_url, "spansh-dump/%s" % name,
                            pacer, log)
                        carriers_sys = []
                        station_out = map_spansh_dump(
                            dump, carriers_sys, body_by_name)
                        carrier_n += len(carriers_sys)
                        dump_ok = True
                    except RegionFetchError as e:
                        log("%s: Spansh dump: %s — fallback EDSM per-station"
                            % (name, e), "WARN")
                    if station_out:
                        spansh_n += 1
                        log("%s: рынки -> Spansh dump (id64=%d, станций=%d)"
                            % (name, sys_id64, len(station_out)))
                        # Добор станций, которые есть в EDSM с рынком, но
                        # отсутствуют в дампе Spansh (напр. Chamberlain's Rest
                        # в HIP 97950 — свежий рынок EDSM, в дампе её нет).
                        present = {str(s.get("name") or "").strip().lower()
                                   for s in station_out}
                        missing = [st for st in stations
                                   if _needs_edsm_gap_fill(st, present)]
                        gap_n = 0
                        for st in missing:
                            if monotonic() - t0 > timeout_s:
                                timed_out = True
                                break
                            entry = _fetch_edsm_station(
                                st, name, counted, pacer, log, now_str)
                            if entry is not None:
                                station_out.append(entry)
                                gap_n += 1
                                present.add(entry["name"].strip().lower())
                        if gap_n:
                            edsm_gap_n[0] += gap_n
                            log("%s: добрано из EDSM вне дампа Spansh станций "
                                "с рынком: %d (всего станций %d)"
                                % (name, gap_n, len(station_out)))
                    elif dump_ok:
                        log("%s: Spansh dump без рынков — "
                            "fallback EDSM per-station" % name, "WARN")
                if not station_out:
                    # fallback: прежний путь EDSM per-station (night-12)
                    edsm_fb_n += 1
                    if sys_id64 is None:
                        log("%s: id64 нет в ответе EDSM /stations — "
                            "рынки EDSM per-station" % name)
                    has_market_field = any("marketId" in st for st in stations)
                    station_out = []
                    for st in stations:
                        if _is_carrier(st):
                            carrier_n += 1
                            continue  # carrier-станция исключается (решение ГА)
                        if has_market_field and not st.get("marketId"):
                            continue  # станция без рынка (поле присутствует и пусто)
                        entry = _fetch_edsm_station(
                            st, name, counted, pacer, log, now_str)
                        if entry is not None:
                            station_out.append(entry)
                dist = sysrec.get("distance_ly")
                if dist is None and anchor_coords and sysrec.get("coords"):
                    dist = _euclid(anchor_coords, sysrec["coords"])
                if name == anchor:
                    dist = 0.0
                n_com = sum(len(s["commodities"]) for s in station_out)
                if station_out and n_com > 0:
                    ok_n += 1
                else:
                    empty_n += 1  # Q4(в): системы без рынков отбрасывает ранжир
                out_systems.append({
                    "name": name, "id64": sys_id64,  # night-19: из EDSM /stations
                    "coords": sysrec.get("coords"),
                    "distance_ly": dist,
                    # момент догрузки системы (спека §6.2; гранулярность —
                    # старт прогона, достаточна для TTL 6 ч)
                    "fetched_at": now_str,
                    "stations": station_out,
                })
            except RegionFetchError as e:
                errors.append(name)
                log("%s: error %s" % (name, e), "ERROR")
        if i % PROGRESS_EVERY == 0 or i == len(systems):
            log("прогресс: %d/%d систем (ok=%d empty=%d errors=%d skipped=%d,"
                " запросов=%d)"
                % (i, len(systems), ok_n, empty_n, len(errors), fresh_skipped,
                   stats["requests"]))

    if ok_n == 0:
        mark("error", anchor=anchor, radius_ly=radius_ly,
             error=sc.flat("ни одна система не загружена (errors=%d, skipped=%d)"
                           % (len(errors), fresh_skipped)),
             systems_total=len(systems), systems_fresh_skipped=fresh_skipped,
             systems_fetched=fetched_n)
        log("error: не загружена ни одна система из %d (skipped=%d)"
            % (len(systems), fresh_skipped), "ERROR")
        return {"status": "error", "cache": None, "path": path,
                "stats": dict(stats, systems_total=len(systems),
                              systems_fresh_skipped=fresh_skipped,
                              systems_fetched=fetched_n, errors=errors,
                              systems_spansh=spansh_n,
                              systems_edsm_fallback=edsm_fb_n,
                              carriers_skipped=carrier_n)}

    status = "timeout" if timed_out else ("partial" if errors else "ok")
    cache = {
        "meta": {
            "anchor": anchor, "radius_ly": radius_ly,
            "only_anchor": bool(only_anchor),
            "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "source": "edsm",   # скелет региона — EDSM; рынки — см. market_source
            "market_source": "spansh_dump_primary+edsm_per_station_fallback",
            "endpoints": {"sphere": EDSM_V1 + "/sphere-systems",
                          "stations": EDSM_SYS_V1 + "/stations",
                          "market": EDSM_SYS_V1 + "/stations/market",
                          "spansh_dump": SPANSH_DUMP + "/{id64}"},
            "ttl_h": REGION_TTL_S / 3600.0,
            "timeout_s": timeout_s,
            "pacing_s": PAUSE_S,
            "retries": RETRIES,
            "backoff_base_s": BACKOFF_BASE,
            "stats": {"systems_total": len(systems), "systems_ok": ok_n,
                      "systems_empty": empty_n,
                      "systems_fetched": fetched_n,
                      "systems_fresh_skipped": fresh_skipped,
                      "systems_from_store": store_reused_n,
                      "systems_spansh": spansh_n,
                      "systems_edsm_fallback": edsm_fb_n,
                      "carriers_skipped": carrier_n,
                      "edsm_gap_stations": edsm_gap_n[0],
                      "errors": errors,
                      "requests": stats["requests"],
                      "elapsed_s": round(monotonic() - t0, 1)},
        },
        "anchor": {"name": anchor, "coords": anchor_coords,
                   "distance_ly": 0.0},
        "systems": out_systems,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, ensure_ascii=False,
                               separators=(",", ":")), encoding="utf-8")
    try:
        mstore.upsert_systems(store_db, out_systems)
        # Фича F9 (пакет 2026-12-29): накопление истории цен + обрезка
        # (keep=14 снимков / 30 дней). Сбой накопления НЕ отменяет ни
        # склад, ни кэш региона, ни синк — только WARN в лог.
        mstore.append_history(store_db, out_systems)
        mstore.prune_history(store_db)
    except Exception as e:  # noqa: BLE001 — сбой склада не отменяет кэш региона
        log("склад рынков/история цен %s не обновлены (%s)" % (store_db, e),
            "WARN")
    mark(status, anchor=anchor, radius_ly=radius_ly, systems_ok=ok_n,
         systems_empty=empty_n, systems_fetched=fetched_n,
         systems_fresh_skipped=fresh_skipped, systems_spansh=spansh_n,
         systems_edsm_fallback=edsm_fb_n, carriers_skipped=carrier_n,
         errors=errors,
         path=str(path), ttl_h=cache["meta"]["ttl_h"])
    log("%s: %d/%d систем ok (empty=%d, errors=%d, skipped=%d, spansh=%d,"
        " edsm=%d, carriers_skipped=%d) -> %s"
        % (status, ok_n, len(systems), empty_n, len(errors), fresh_skipped,
           spansh_n, edsm_fb_n, carrier_n, path))
    return {"status": status, "cache": cache, "path": path,
            "stats": cache["meta"]["stats"]}


def sphere_only(anchor, radius_ly, *, http=None, sleep=time.sleep, log=None):
    """--sphere-only (зонд покрытия, спека interstellar §6.3, night-18):
    список систем радиуса (parse_sphere) — вызывающая сторона читает его из
    stdout. БЕЗ догрузки экономик, БЕЗ записи кэша, БЕЗ mark (sync_state не
    загрязняется). Служебные логи — только в stderr (stdout занят JSON)."""
    if log is None:
        def log(msg, level="INFO"):
            print("%s: %s" % (level, msg), file=sys.stderr)
    http = http or _default_http
    radius_ly = validate_radius(radius_ly)
    pacer = _Pacer(sleep)
    sphere_url = ("%s/sphere-systems?systemName=%s&radius=%s&showCoordinates=1"
                  % (EDSM_V1, urllib.parse.quote(anchor), ("%g" % radius_ly)))
    return parse_sphere(_get_with_backoff(
        http, sphere_url, "sphere-systems", pacer, log))


def build_arg_parser():
    p = argparse.ArgumentParser(
        description="Загрузка региона экономик от якоря (EDSM; спека v2, слой 2)")
    p.add_argument("--anchor", required=True, help="система-якорь (напр. Sol)")
    p.add_argument("--radius-ly", type=float, default=DEFAULT_RADIUS_LY,
                   help="радиус в ly (0 < r <= %.0f; дефолт %.0f — спека Q4: "
                        "2 прыжка)" % (MAX_RADIUS_LY, DEFAULT_RADIUS_LY))
    p.add_argument("--timeout", type=float, default=REGION_TIMEOUT_S,
                   help="soft-deadline прогона, с (дефолт %.0f — "
                        "REGION_TIMEOUT_S)" % REGION_TIMEOUT_S)
    p.add_argument("--out", default=None,
                   help="путь кэша (дефолт data/economy/"
                        "region_<anchor>_<radius>.json)")
    p.add_argument("--force", action="store_true",
                   help="полный перезапуск: игнорировать и свежий TTL-кэш "
                        "(по умолчанию < %.0f ч — cache hit без сети), и "
                        "инкрементальный пропуск свежих систем"
                        % (REGION_TTL_S / 3600.0))
    p.add_argument("--only-anchor", action="store_true",
                   help="только система-якорь без соседних систем сферы (сфера "
                        "не запрашивается; кэш region_<anchor>_anchor.json)")
    p.add_argument("--refresh", action="store_true",
                   help="не возвращать общий TTL-кэш файл (без cache_hit на "
                        "уровне файла), но сохранить инкрементальный пропуск "
                        "свежих per-system записей и общего склада рынков")
    p.add_argument("--store", default=None,
                   help="путь общего склада рынков SQLite (дефолт market_store.db "
                        "рядом с файлом кэша региона)")
    p.add_argument("--sphere-only", action="store_true",
                   help="зонд покрытия (спека §6.3): только список систем "
                        "радиуса (JSON в stdout), без догрузки экономик и "
                        "записи кэша")
    return p


def main(argv=None):
    args = build_arg_parser().parse_args(argv)
    if args.sphere_only:
        try:
            entries = sphere_only(args.anchor, args.radius_ly)
        except RegionFetchError as e:
            print("error: %s" % e, file=sys.stderr)
            return 1
        print(json.dumps(entries, ensure_ascii=False))
        return 0
    try:
        result = fetch_region(args.anchor, args.radius_ly, force=args.force,
                              timeout_s=args.timeout, out=args.out,
                              only_anchor=args.only_anchor,
                              refresh=args.refresh, store_path=args.store)
    except RegionFetchError as e:
        sc.log(SOURCE, "error: %s" % e, "ERROR")
        # Вердикт 05 §2.1: поле error в sync_state — однострочная свёртка ≤300
        sc.mark(SOURCE, "error", error=sc.flat(str(e)))
        return 1
    return {"ok": 0, "cache_hit": 0, "partial": 2, "timeout": 2}.get(
        result["status"], 1)


if __name__ == "__main__":
    sys.exit(main())