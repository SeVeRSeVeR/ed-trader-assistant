"""Быстрый режим экономики (этап 02, задача 2A) — ЕДИНСТВЕННОЕ место HTTP
быстрых режимов поиска (вердикт этапа 01, §1.3: сеть только в tools/sync/
подпроцессом; app/quick_check.py — оркестратор без http-импортов).

Конвейер (вердикт §1.2, параметры — §1.10):
  1. Spansh POST /api/trade/loops (application/x-www-form-urlencoded, НЕ JSON):
     near_market_id, within, loop_size=3, top=20, max_price_age=86400
     (КонСТАНТА модуля — арбитраж D, не настраивается), allow_prohibited=0
     ЖЁСТКО (§1.6), requires_large_pad по кораблю. Ответ 202 + job;
  2. polling GET /api/results/{job} каждые POLL_INTERVAL_S с; терминальное
     состояние job'а — 'completed' (НЕ 'ready' — арбитраж F); кап ожидания
     JOB_TIMEOUT_S=30 с от момента POST;
  3. доверка станций GET /api/station/{marketId} (~1.7 с/станция + pacing):
     ответ — обёртка верхний ключ 'record' (грабли парсера): record.market —
     позиции snake_case БЕЗ поля symbol (маппинг имени -> symbol через
     data/fdevids/commodity.csv; немаппящееся имя пишется КАК ЕСТЬ),
     record.market_updated_at — ISO, record.prohibited_commodities — ЕСТЬ,
     record.system_x/y/z — координаты системы;
  4. фолбэк станции, отсутствующей в Spansh: EDSM
     GET /api-system-v1/stations/market?systemName=..&stationName=.. — в
     commodities НЕТ дат обновления -> price_ts=NULL (честно; fetched_at
     под свежесть НИКОГДА не подставляется).

Результат loops/ROUTE — частичные данные (1–3 товара на станцию в hop'е):
в fast_* НЕ пишутся (инвариант E2-r2 §1 — REPLACE-семантика стёрла бы полный
рынок); в выходном JSON живут как КАНДИДАТЫ ( loops[].hops[].source/destination
с market_id/system/station/x/y/z/market_updated_at).

Рантайм-гард бюджета доверки (арбитраж C): если K × STATION_COST_S >
VERIFY_BUDGET_S — берётся минимально допустимое N >= VERIFY_MIN и в выход
ставится метка «проверено N из K систем» (поле verify.note).

Выход: структурированный JSON в stdout (или --out файл); прогресс/ошибки —
ТОЛЬКО stderr (stdout занят JSON). Коды возврата: 0 — ok; 2 — partial
(часть станций не доверена / loops не отработал, но данные есть); 1 — error.

Тестируемость: все IO через инъекции http(url, timeout, method, data) ->
(status, body_bytes), sleep(s), monotonic(), log(msg) — живых запросов в
тестах нет (образец test_fetch_region.py).

Пары запросов (pacing): PAUSE_S >= 2 с между ВСЕМИ последовательными
запросами (ED-8; rate-limit Spansh не документирован — GAPS §5.2).
Polling: POLL_INTERVAL_S=3 с между итерациями + PAUSE_S пейсера => фактический
интервал запросов ~5 с (диапазон вердикта «каждые 3–5 с»).
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

# Инцидент 28.12.2026 (packaged): подпроцесс запускается sync_service'ом
# с декодированием stdout/stderr как UTF-8; консольная кодировка Windows
# (cp866/cp1251) ломала печать «≥»/«→» (UnicodeEncodeError → rc=1).
# Модуль самодостаточен (sync_common не импортирует), поэтому guard дублируется.
for _stdio in (sys.stdout, sys.stderr):
    try:
        _stdio.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parents[2]

SPANSH_API = "https://spansh.co.uk/api"
EDSM_SYS_V1 = "https://www.edsm.net/api-system-v1"
UA = "EliteDangerous-project-sync/1.0"

# --- константы вердикта §1.10 (НЕ настройки пользователя) -------------------
PAUSE_S = 2.0               # pacing между ВСЕМИ запросами (ED-8)
POLL_INTERVAL_S = 3.0       # интервал итераций polling (+PAUSE_S => ~5 с запросов)
JOB_TIMEOUT_S = 30.0        # кап ожидания job'а от момента POST (жёсткий)
TERMINAL_STATE = "completed"   # терминал job'а — НЕ 'ready' (арбитраж F)
MAX_PRICE_AGE_S = 86400     # серверный фильтр возраста (арбитраж D): константа
DEFAULT_WITHIN_LY = 25.0    # периферия >= 20 ly (замеры E1 r1/r2)
DEFAULT_LOOP_SIZE = 3
DEFAULT_TOP = 20
STATION_COST_S = 3.7        # ~1.7 с запрос /api/station + pacing 2 с (§1.10)
VERIFY_BUDGET_S = 20.0      # бюджет доверки (§1.10)
VERIFY_MIN = 3              # рантайм-гард: минимально допустимое N (арбитраж C)
REQUEST_TIMEOUT = 30        # сек на один HTTP-запрос
RETRIES = 3                 # попыток на запрос при 429/5xx/сетевых
BACKOFF_BASE = 2.0          # backoff 2/4/8 с (образец fetch_region.py)


# --------------------------------------------------------------------- утилиты
def _to_int(v):
    """Нормализация MarketID (ints vs strings — вердикт §1.2 п.1/тест 2A):
    int/digit-str/целый float -> int; мусор/bool -> None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v if v > 0 else None
    if isinstance(v, float) and float(v).is_integer():
        return int(v) if int(v) > 0 else None
    if isinstance(v, str) and v.strip().isdigit():
        n = int(v.strip())
        return n if n > 0 else None
    return None


def _epoch_iso(v):
    """epoch-сек (market_updated_at в loops/route) -> ISO Z; мусор -> None."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
        return None
    try:
        return datetime.fromtimestamp(float(v), tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OSError, OverflowError):
        return None


def _norm_ts(v):
    """Метка времени источника -> ISO Z (формат вердикта §1.4 правило 2).
    Spansh market_updated_at уже ISO; EDSM 'YYYY-MM-DD HH:MM:SS' -> ISO Z.
    Непарсимое/пустое -> None (честная метка «время рынка неизвестно»)."""
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    if " " in s and "T" not in s:
        s = s.replace(" ", "T", 1)
    if not s.endswith("Z") and "+" not in s[10:]:
        s += "Z"
    try:
        datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return s


def _load_symbol_map(log=None) -> dict:
    """Имя товара (lower) -> канонический symbol FDEV (data/fdevids/commodity.csv,
    270 строк; покрытие 109/109 позиций /api/station проверено E2-r2). В frozen-
    сборке файл может отсутствовать — тогда пустая карта: немаппящееся имя
    пойдёт в symbol КАК ЕСТЬ (правило вердикта §1.2: строка НЕ отбрасывается).
    log — канал вывода предупреждения (вердикт 05 §6.1 место 13); по умолчанию
    _default_log (STDERR — stdout занят JSON-результатом)."""
    m: dict = {}
    p = ROOT / "data" / "fdevids" / "commodity.csv"
    try:
        with open(p, encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                name = str(r.get("name") or "").strip()
                sym = str(r.get("symbol") or "").strip()
                if name and sym:
                    m[name.lower()] = sym
    except OSError as exc:
        (log or _default_log)("WARNING: commodity.csv не прочитан (%s) — "
                              "symbol-карта пуста, имена пойдут как есть: %s"
                              % (exc, p))
    return m


def _symbol_for(name: str, sym_map: dict) -> str:
    name = str(name or "").strip()
    if not name:
        return ""
    return sym_map.get(name.lower()) or name.replace(" ", "")


def _default_log(msg: str) -> None:
    """Прогресс/ошибки — ТОЛЬКО stderr (stdout занят JSON-результатом)."""
    print(msg, file=sys.stderr)


# ---------------------------------------------------------------------- HTTP
def _default_http(url, timeout=REQUEST_TIMEOUT, method="GET", data=None):
    """(status, body_bytes); НЕ бросает на 4xx/5xx — решение о ретрае/фолбэке
    принимает вызывающая сторона. Сетевые исключения (URLError/timeout) —
    бросаются наружу (их ретраит _request_with_backoff)."""
    headers = {"User-Agent": UA}
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class _Pacer:
    """PAUSE_S между последовательными запросами (перед каждым, кроме первого);
    backoff-паузы — дополнительно, поверх пейсинга (образец fetch_region.py)."""

    def __init__(self, sleep):
        self._sleep = sleep
        self._first = True

    def wait(self):
        if not self._first:
            self._sleep(PAUSE_S)
        self._first = False


def _request_with_backoff(http, url, label, pacer, log, method="GET", data=None):
    """Один запрос с ретраями на 429/5xx/сетевые (backoff 2/4/8). Возвращает
    (status, body_bytes); прочее 4xx — сразу наружу (повтор бессмысленен)."""
    pacer.wait()
    last = None
    for attempt in range(RETRIES):
        try:
            status, body = http(url, timeout=REQUEST_TIMEOUT, method=method,
                                data=data)
            if status != 429 and status < 500:
                return status, body
            last = "HTTP %d" % status
        except Exception as e:  # noqa: BLE001 — URLError/timeout/битый сокет
            last = "%s: %s" % (type(e).__name__, e)
        if attempt < RETRIES - 1:
            pause = BACKOFF_BASE * (2 ** attempt)
            log("%s: %s — backoff %.0f с" % (label, last, pause))
            pacer._sleep(pause)
    raise RuntimeError("%s: %s (после %d попыток)" % (label, last, RETRIES))


def _json_or_none(body):
    try:
        return json.loads(body.decode("utf-8"))
    except (ValueError, AttributeError, UnicodeDecodeError):
        return None


# ------------------------------------------------------------- slices станций
def _pads_from_record(record: dict) -> dict | None:
    """Пады record -> {"large","medium","small": bool|None} (типы полей
    [не проверено] — defensivamente: bool/число -> bool, прочее -> None)."""
    out = {}
    for size, key in (("large", "large_pads"), ("medium", "medium_pads"),
                      ("small", "small_pads")):
        v = record.get(key)
        if isinstance(v, bool):
            out[size] = v
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            out[size] = bool(v > 0)
        else:
            out[size] = None
    return out or None


def _prohibited_names(record: dict) -> list:
    """record.prohibited_commodities -> список ИМЁН (строк). Элементы могут
    быть строками или dict'ами ([формат elements не проверялся живьём] —
    defensivamente: dict -> name|symbol)."""
    raw = record.get("prohibited_commodities")
    if not isinstance(raw, list):
        return []
    out = []
    for x in raw:
        if isinstance(x, dict):
            n = str(x.get("name") or x.get("symbol") or "").strip()
        else:
            n = str(x or "").strip()
        if n:
            out.append(n)
    return out


def _record_to_slice(record: dict, sym_map: dict) -> dict:
    """GET /api/station/{marketId} -> срез станции СХЕМЫ region_cache
    (вход upsert_fast_prices; поля fast_prices без name/category —
    cache_db их не пишет). price_ts = record.market_updated_at (ISO)."""
    coms = []
    for c in record.get("market") or []:
        if not isinstance(c, dict):
            continue
        name = str(c.get("commodity") or c.get("name") or "").strip()
        coms.append({
            "symbol": _symbol_for(name, sym_map),
            "name": name,
            "category": str(c.get("category") or ""),
            "buy_price": c.get("buy_price"),
            "sell_price": c.get("sell_price"),
            "demand": c.get("demand"),
            "supply": c.get("supply"),
        })
    return {
        "id": _to_int(record.get("market_id")),
        "name": str(record.get("name") or "").strip(),
        # system_name — для группировки станций в систему при upsert_fast_prices
        # (оркестратор 2B строит из срезов systems[].stations[])
        "system_name": str(record.get("system_name") or "").strip(),
        "type": record.get("type"),
        "landing_pads": _pads_from_record(record),
        "market_update_time": _norm_ts(record.get("market_updated_at")),
        "data_date": _norm_ts(record.get("market_updated_at")),
        "x": record.get("system_x"), "y": record.get("system_y"),
        "z": record.get("system_z"),
        "system_id64": _to_int(record.get("system_id64")),
        "prohibited_commodities": _prohibited_names(record),
        "source": "spansh_station",
        "commodities": coms,
    }


def _edsm_market_to_slice(cands: dict, coms_raw: list, sym_map: dict) -> dict:
    """EDSM /stations/market -> срез станции. ДАТ ОБНОВЛЕНИЯ В ОТВЕТЕ НЕТ
    (подтверждено E1 r1 P2 / сверкой ГЧ) -> market_update_time=None (честно;
    fetched_at под свежесть НИКОГДА). Мёртвые позиции (id + stock=0 +
    demand=0) отсекаются (образец fetch_region._edsm_market_commodities)."""
    coms = []
    for c in coms_raw:
        if not isinstance(c, dict):
            continue
        if ("id" in c and (c.get("stock") or 0) == 0
                and (c.get("demand") or 0) == 0):
            continue
        name = str(c.get("name") or c.get("symbol") or "").strip()
        coms.append({
            "symbol": str(c.get("symbol") or "").strip()
                      or _symbol_for(name, sym_map),
            "name": name,
            "category": "",
            "buy_price": c.get("buyPrice"),
            "sell_price": c.get("sellPrice"),
            "demand": c.get("demand"),
            "supply": c.get("stock"),
        })
    return {
        "id": _to_int(cands.get("market_id")),
        "name": str(cands.get("station_name") or "").strip(),
        "system_name": str(cands.get("system_name") or "").strip(),
        "type": None,
        "landing_pads": None,
        "market_update_time": None,
        "data_date": None,
        "x": cands.get("x"), "y": cands.get("y"), "z": cands.get("z"),
        "system_id64": None,
        "prohibited_commodities": None,
        "source": "edsm",
        "commodities": coms,
    }


# ------------------------------------------------------------------- конвейер
def _post_loops(http, pacer, log, params) -> tuple:
    """POST /api/trade/loops (form-urlencoded). Возвращает (job_id|None,
    error|None, immediate_result|None)."""
    fields = {
        "near_market_id": params["near_market_id"],
        "within": params["within"],
        "loop_size": params["loop_size"],
        "top": params["top"],
        "max_price_age": MAX_PRICE_AGE_S,     # константа (арбитраж D)
        "allow_prohibited": 0,                # ЖЁСТКО (вердикт §1.6 п.1)
        "requires_large_pad": 1 if params.get("requires_large_pad") else 0,
    }
    data = urllib.parse.urlencode(fields).encode("ascii")
    url = SPANSH_API + "/trade/loops"
    try:
        status, body = _request_with_backoff(
            http, url, "loops POST", pacer, log, method="POST", data=data)
    except RuntimeError as e:
        return None, str(e), None
    obj = _json_or_none(body)
    if status not in (200, 202) or not isinstance(obj, dict):
        return None, "loops POST: HTTP %d, тело не JSON/не объект" % status, None
    if "job" in obj:
        return str(obj["job"]), None, None
    if obj.get("state") == TERMINAL_STATE:
        return None, None, obj          # синхронный ответ (не наблюдался)
    return None, "loops POST: в ответе нет поля job (%s)" % str(obj)[:200], None


def _poll_job(http, pacer, log, job_id, t_post, monotonic,
              sleep=time.sleep) -> tuple:
    """Polling GET /api/results/{job}. Терминал — 'completed' (НЕ 'ready':
    арбитраж F; 'ready'/'queued'/'started' — не терминалы, продолжаем опрос).
    Интервал итераций POLL_INTERVAL_S + PAUSE_S пейсера => фактический интервал
    запросов ~5 с (диапазон вердикта «каждые 3–5 с»). Кап JOB_TIMEOUT_S от
    момента POST. Возвращает (result_dict|None, error|None)."""
    url = SPANSH_API + "/results/%s" % urllib.parse.quote(job_id)
    last_state = None
    while True:
        sleep(POLL_INTERVAL_S)
        if monotonic() - t_post >= JOB_TIMEOUT_S:
            return None, ("job %s не готов за кап %.0f с (последнее состояние: "
                          "%s)" % (job_id, JOB_TIMEOUT_S, last_state or "?"))
        try:
            _status, body = _request_with_backoff(
                http, url, "results poll", pacer, log)
        except RuntimeError as e:
            return None, str(e)
        obj = _json_or_none(body)
        if not isinstance(obj, dict):
            return None, "results poll: тело не JSON"
        last_state = obj.get("state")
        if last_state == TERMINAL_STATE:
            return obj, None
        if last_state in ("error", "failed"):
            return None, "job %s: состояние %s (%s)" % (
                job_id, last_state, str(obj.get("error") or "")[:200])
        # 'queued'/'started'/любое иное (в т.ч. 'ready' — НЕ терминал) — продолжаем


def _collect_candidates(loops: list) -> list:
    """Уникальные станции hop'ов петель в порядке появления (loops уже
    отсортированы Spansh по прибыли — порядок используется только для
    приоритета ДОВЕРКИ, не для финального ранжира: ранжир всегда локальный)."""
    cands = []
    seen = set()
    for loop in loops or []:
        if not isinstance(loop, dict):
            continue
        for hop in loop.get("hops") or []:
            if not isinstance(hop, dict):
                continue
            for side in ("source", "destination"):
                st = hop.get(side)
                if not isinstance(st, dict):
                    continue
                mid = _to_int(st.get("market_id"))
                if mid is None or mid in seen:
                    continue
                seen.add(mid)
                cands.append({
                    "market_id": mid,
                    "station_name": str(st.get("station") or "").strip(),
                    "system_name": str(st.get("system") or "").strip(),
                    "x": st.get("x"), "y": st.get("y"), "z": st.get("z"),
                    "price_ts_hint": _epoch_iso(st.get("market_updated_at")),
                })
    return cands


def _verify_station(http, pacer, log, cand: dict, sym_map: dict) -> tuple:
    """Доверка одной станции: Spansh /api/station -> срез; 404/отсутствие —
    EDSM-фолбэк. Возвращает (slice|None, error|None)."""
    mid = cand["market_id"]
    try:
        status, body = _request_with_backoff(
            http, SPANSH_API + "/station/%d" % mid,
            "station %d" % mid, pacer, log)
    except RuntimeError as e:
        return None, str(e)
    if status == 200:
        obj = _json_or_none(body)
        record = obj.get("record") if isinstance(obj, dict) else None
        if isinstance(record, dict) and record.get("name"):
            return _record_to_slice(record, sym_map), None
        return None, "station %d: ответ без record.name" % mid
    if status != 404:
        return None, "station %d: HTTP %d" % (mid, status)
    # 404 — станции нет в Spansh -> EDSM-фолбэк (нужны имена системы/станции)
    sys_name = cand.get("system_name")
    st_name = cand.get("station_name")
    if not sys_name or not st_name:
        return None, ("station %d: нет в Spansh (404) и нет имён для "
                      "EDSM-фолбэка" % mid)
    url = ("%s/stations/market?systemName=%s&stationName=%s"
           % (EDSM_SYS_V1, urllib.parse.quote(sys_name),
              urllib.parse.quote(st_name)))
    try:
        status, body = _request_with_backoff(
            http, url, "edsm market %s/%s" % (sys_name, st_name), pacer, log)
    except RuntimeError as e:
        return None, str(e)
    if status != 200:
        return None, "station %d: EDSM-фолбэк HTTP %d" % (mid, status)
    obj = _json_or_none(body)
    coms = obj.get("commodities") if isinstance(obj, dict) else None
    if not isinstance(coms, list) or not coms:
        # тихий 200 {} — у станции нет данных рынка (семантика EDSM)
        return None, ("station %d ('%s'): рынок пуст в обоих источниках"
                      % (mid, st_name))
    return _edsm_market_to_slice(cand, coms, sym_map), None


def run(near_market_id, within=DEFAULT_WITHIN_LY,
        loop_size=DEFAULT_LOOP_SIZE, top=DEFAULT_TOP,
        verify_count=5, verify_ids=None, requires_large_pad=False,
        compact=False, http=None, sleep=time.sleep,
        monotonic=time.monotonic, log=None) -> dict:
    """Полный конвейер быстрого режима. Возвращает dict-результат (схема
    выходного JSON — см. шапку файла и отчёт 02-task-2A-report.md)."""
    http = http or _default_http
    if log is None:
        log = _default_log
    pacer = _Pacer(sleep)
    sym_map = _load_symbol_map(log=log)
    t_start = monotonic()
    requests_n = [0]

    def counted_http(url, timeout=REQUEST_TIMEOUT, method="GET", data=None):
        requests_n[0] += 1
        return http(url, timeout=timeout, method=method, data=data)

    params = {"near_market_id": _to_int(near_market_id),
              "within": float(within), "loop_size": int(loop_size),
              "top": int(top), "requires_large_pad": bool(requires_large_pad)}
    if params["near_market_id"] is None:
        return {"status": "error",
                "detail": "near_market_id не является корректным MarketID: %r"
                          % (near_market_id,),
                "params": params, "loops": {"n": 0, "items": []},
                "loops_error": "invalid market id", "verify": _empty_verify(),
                "meta": {"elapsed_s": 0.0, "requests": 0}}

    # 1) loops POST + polling
    t_post = monotonic()
    job_id, loops_error, immediate = _post_loops(
        counted_http, pacer, log, params)
    loops_raw = None
    if immediate is not None:
        loops_raw = (immediate.get("result") or {}).get("loops")
    elif job_id:
        result, poll_error = _poll_job(counted_http, pacer, log, job_id,
                                       t_post, monotonic, sleep)
        if poll_error:
            loops_error = poll_error
            log("loops: %s" % loops_error)
        elif isinstance(result, dict):
            loops_raw = (result.get("result") or {}).get("loops")
    else:
        loops_error = loops_error or "loops: job не получен"
        log("loops: %s" % loops_error)
    loops = loops_raw if isinstance(loops_raw, list) else []
    if loops_raw is None and not loops_error:
        loops_error = "loops: результат не содержит списка loops"

    # 2) кандидаты на доверку: станции петель + явные --verify-ids
    cands = _collect_candidates(loops)
    for vid in verify_ids or []:
        mid = _to_int(vid)
        if mid is None or any(c["market_id"] == mid for c in cands):
            continue
        cands.append({"market_id": mid, "station_name": "",
                      "system_name": "", "x": None, "y": None, "z": None,
                      "price_ts_hint": None})
    k = int(verify_count) if isinstance(verify_count, int) else 5
    note = None
    if k < VERIFY_MIN:
        k = VERIFY_MIN
        note = "запрошено N<%d — взято минимум %d" % (VERIFY_MIN, VERIFY_MIN)
    if k * STATION_COST_S > VERIFY_BUDGET_S:
        k_eff = max(VERIFY_MIN, int(VERIFY_BUDGET_S // STATION_COST_S))
        k_eff = min(k_eff, k)
        if k_eff < verify_count:
            note = "проверено %d из %d систем" % (k_eff, verify_count)
        k = k_eff
    cands = cands[:k]

    # 3) доверка станций
    stations = []
    errors = []
    for cand in cands:
        sl, err = _verify_station(counted_http, pacer, log, cand, sym_map)
        if sl is None:
            errors.append(err or "station %s: неизвестная ошибка"
                            % cand.get("market_id"))
            log("verify: %s" % errors[-1])
        else:
            stations.append(sl)

    # 4) статус
    if loops_error and not stations:
        status = "error"
        detail = "loops не отработал и станций не доверено: %s" % loops_error
    elif errors or loops_error:
        status = "partial"
        detail = ("частичный результат: loops=%s, доверено %d из %d, "
                  "ошибок %d" % ("ok" if not loops_error else "нет",
                                 len(stations), len(cands), len(errors)))
    else:
        status = "ok"
        detail = "loops=%d петель, доверено %d станций" % (len(loops),
                                                           len(stations))
    elapsed = round(monotonic() - t_start, 2)
    out_loops = loops if not compact else _compact_loops(loops)
    if compact:
        stations = [{**s, "commodities": s["commodities"][:5],
                     "n_commodities": len(s["commodities"])} for s in stations]
    return {
        "status": status,
        "detail": detail,
        "params": params,
        "loops": {"n": len(loops), "within": params["within"],
                  "items": out_loops},
        "loops_error": loops_error,
        "verify": {"requested": verify_count, "attempted": len(cands),
                   "done": len(stations), "note": note,
                   "stations": stations, "errors": errors},
        "meta": {"elapsed_s": elapsed, "requests": requests_n[0],
                 "max_price_age_s": MAX_PRICE_AGE_S,
                 "job_timeout_s": JOB_TIMEOUT_S},
    }


def _empty_verify() -> dict:
    return {"requested": 0, "attempted": 0, "done": 0, "note": None,
            "stations": [], "errors": []}


def _compact_loops(loops: list) -> list:
    """Сжатый вид петель для --compact (диагностика/живые промеры): без
    полных commodity-блоков, только имена/прибыль/станции."""
    out = []
    for loop in loops or []:
        if not isinstance(loop, dict):
            continue
        hops = []
        for hop in loop.get("hops") or []:
            if not isinstance(hop, dict):
                continue
            hops.append({
                "commodity": (hop.get("commodity") or {}).get("name"),
                "profit": hop.get("profit"),
                "source": (hop.get("source") or {}).get("station"),
                "destination": (hop.get("destination") or {}).get("station"),
            })
        out.append({"profit": loop.get("profit"), "hops": hops})
    return out


# ----------------------------------------------------------------------- CLI
def build_arg_parser():
    p = argparse.ArgumentParser(
        description="Быстрый режим экономики: Spansh loops + доверка станций "
                    "(вердикт этапа 01 §1.2/§1.10)")
    p.add_argument("--near-market-id", required=True,
                   help="MarketID якорной станции (журнал Docked.MarketID; "
                        "ints/strings нормализуются)")
    p.add_argument("--within", type=float, default=DEFAULT_WITHIN_LY,
                   help="радиус петель, ly (периферия >= 20; дефолт %g)"
                        % DEFAULT_WITHIN_LY)
    p.add_argument("--loop-size", type=int, default=DEFAULT_LOOP_SIZE)
    p.add_argument("--top", type=int, default=DEFAULT_TOP)
    p.add_argument("--verify-count", type=int, default=5,
                   help="число станций онлайн-доверки (settings."
                        "quick_check_count; рантайм-гард N>=%d — арбитраж C)"
                        % VERIFY_MIN)
    p.add_argument("--verify-ids", default=None,
                   help="доп. MarketID кандидатов через запятую (локальный "
                        "top-N — 2B)")
    p.add_argument("--requires-large-pad", action="store_true",
                   help="только станции с большой посадочной площадкой")
    p.add_argument("--compact", action="store_true",
                   help="сжатый вывод (диагностика): петли без commodity-"
                        "блоков, у станций первые 5 позиций")
    p.add_argument("--out", default=None,
                   help="путь JSON-результата (по умолчанию — stdout)")
    return p


def main(argv=None) -> int:
    args = build_arg_parser().parse_args(argv)
    verify_ids = [x.strip() for x in (args.verify_ids or "").split(",")
                  if x.strip()]
    result = run(args.near_market_id, within=args.within,
                 loop_size=args.loop_size, top=args.top,
                 verify_count=args.verify_count, verify_ids=verify_ids,
                 requires_large_pad=args.requires_large_pad,
                 compact=args.compact)
    text = json.dumps(result, ensure_ascii=False, indent=1)
    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    else:
        print(text)
    return {"ok": 0, "partial": 2, "error": 1}.get(result["status"], 1)


if __name__ == "__main__":
    sys.exit(main())