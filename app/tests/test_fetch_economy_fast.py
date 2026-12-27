"""Self-check тесты tools/sync/fetch_economy_fast.py + fast_* в app/cache_db.py
(задача 2A). Сеть — ТОЛЬКО моки (никаких реальных HTTP в run_all.py).

Проверяет (вердикт 01 §1.2/§1.10/§1.12, минимальный список тестов 2A):
  - POST /api/trade/loops -> 202 + job -> polling -> терминал 'completed'
    (НЕ 'ready'; 'ready'/'queued' — не терминалы, кап JOB_TIMEOUT_S=30 с);
  - таймаут job / состояние error / отказ API -> структурированная ошибка;
  - нормализация MarketID (ints vs strings; мусор -> ошибка);
  - разбор обёртки 'record' GET /api/station (commodity без symbol ->
    маппинг через commodity.csv; buy_price=0; prohibited_commodities;
    market_updated_at ISO; system_x/y/z);
  - EDSM-фолбэк станции, отсутствующей в Spansh: price_ts=NULL (дат в
    EDSM market НЕТ), мёртвые позиции отсекаются;
  - рантайм-гард бюджета доверки (арбитраж C): «проверено N из K систем»;
  - price_ts НЕ затирается fetched_at: цена 2025 г. не становится «свежей»
    от сегодняшнего скачивания (фильтр max_age_h, возраст по price_ts);
  - upsert/query/prune/stats fast_* (вердикт §1.4 API-1..6);
  - FIX-2a (QA-plan-02-r1): sync-воркеры через _run_tracked — Popen-трекинг
    живых подпроцессов, таймаут убивает процесс, мок-путь run-fallback
    сохранён, terminate_active() доступна (подробно — test_sync_terminate.py).

Инъекции: http(url, timeout, method, data) -> (status, body_bytes),
sleep/monotonic — часы-фикстуа (образец test_fetch_region.py).
"""
import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
SYNC_DIR = ROOT / "tools" / "sync"
sys.path.insert(0, str(SYNC_DIR))

import fetch_economy_fast as fef  # noqa: E402

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


class MockHttp:
    """Очередь ответов (status, obj|bytes|str|Exception) + журнал вызовов."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, timeout=30, method="GET", data=None):
        self.calls.append({"url": url, "method": method, "data": data})
        if not self.responses:
            return (404, b"{}")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        status, obj = item
        if isinstance(obj, (dict, list)):
            obj = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        elif isinstance(obj, str):
            obj = obj.encode("utf-8")
        return (status, obj)

    def count(self, substr):
        return sum(1 for c in self.calls if substr in c["url"])


class Clock:
    """Фиктивные часы: sleep двигает время, monotonic его отдаёт."""

    def __init__(self, start=0.0):
        self.t = float(start)

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += float(s)


def _station(market_id, system, x=-100.0, y=-30.0, z=90.0):
    return {"market_id": market_id, "station": "Station %d" % market_id,
            "system": system, "x": x, "y": y, "z": z,
            "market_updated_at": 1798375456,
            "distance_to_arrival": 100}


def _hop(src_mid, dst_mid, system_a="Sys A", system_b="Sys B",
         profit=1000, commodity="Platinum"):
    return {"commodity": {"name": commodity, "profit": profit},
            "source": _station(src_mid, system_a),
            "destination": _station(dst_mid, system_b),
            "distance": 10.0, "profit": profit}


def _loop(*pairs):
    """Петля из пар (src, dst) — по одной лега на пару."""
    hops = [_hop(a, b) for a, b in pairs]
    return {"profit": sum(h["profit"] for h in hops), "hops": hops,
            "average_profit": 500, "total_distance": 20.0}


def _record(mid=111, name="Hoffman Installation",
            updated="2026-12-27T15:17:49Z", coms=None,
            prohibited=("Narcotics",)):
    if coms is None:
        coms = [
            {"buy_price": 100, "sell_price": 200, "demand": 1000,
             "supply": 5000, "category": "Minerals", "commodity": "Platinum"},
            {"buy_price": 0, "sell_price": 0, "demand": 500, "supply": 0,
             "category": "Technology", "commodity": "Advanced Catalysers"},
        ]
    return {"record": {
        "name": name, "market_id": mid, "type": "Outpost",
        "system_name": "HIP 97950", "system_id64": 2557619442410,
        "large_pads": True, "medium_pads": False, "small_pads": True,
        "system_x": -91.34, "system_y": -32.63, "system_z": 99.84,
        "market_updated_at": updated,
        "prohibited_commodities": list(prohibited),
        "market": coms}}


def _run(mock, clock, **kw):
    kw.setdefault("log", lambda msg: None)
    return fef.run(http=mock, sleep=clock.sleep, monotonic=clock, **kw)


def test_loops_202_then_poll_completed():
    """POST -> 202 + job -> polling -> 'completed' (терминал НЕ 'ready')."""
    clock = Clock()
    loops = [_loop((111, 222)), _loop((111, 222))]
    mock = MockHttp([
        (202, {"job": "JOB1", "status": "queued"}),          # POST loops
        (200, {"state": "queued"}),                          # poll 1
        (200, {"state": "completed", "result": {"loops": loops}}),  # poll 2
        (200, _record(111)),                                 # station 111
        (200, _record(222, name="Chamberlain's Rest")),      # station 222
    ])
    res = _run(mock, clock, near_market_id=3221821952, within=25.0,
               verify_count=5)
    check(res["status"] == "ok", "статус ok: %r" % res.get("detail"))
    check(res["loops"]["n"] == 2, "2 петли")
    check(res["verify"]["done"] == 2, "доверено 2 станции")
    check(res["verify"]["attempted"] == 2, "попытки = кандидаты")
    # порядок запросов: POST loops первым, form-urlencoded
    post = mock.calls[0]
    check(post["method"] == "POST" and "/trade/loops" in post["url"],
          "первый запрос — POST /trade/loops")
    body = post["data"].decode("ascii")
    check("near_market_id=3221821952" in body, "near_market_id в теле")
    check("max_price_age=86400" in body,
          "max_price_age=86400 — константа (арбитраж D)")
    check("allow_prohibited=0" in body, "allow_prohibited=0 жёстко (§1.6)")
    check("loop_size=3" in body and "top=20" in body,
          "loop_size=3, top=20 (вердикт §1.10)")
    # polling шёл по /results/{job}
    check(mock.count("/api/results/JOB1") >= 2, "polling /results/{job}")
    # кап и типичное время: при шаге sleep 3с+2с готовность на 2-м poll'е
    check(clock.t < fef.JOB_TIMEOUT_S,
          "готовность до капa 30 с (clock=%.1f)" % clock.t)
    st = res["verify"]["stations"][0]
    check(st["source"] == "spansh_station", "source spansh_station")
    check(st["system_name"] == "HIP 97950",
          "system_name в срезе (для группировки систем при upsert)")
    check(st["market_update_time"] == "2026-12-27T15:17:49Z",
          "price_ts из record.market_updated_at (ISO)")
    check(st["x"] == -91.34 and st["z"] == 99.84,
          "координаты из record.system_x/y/z")
    check(st["prohibited_commodities"] == ["Narcotics"],
          "prohibited_commodities разобраны")
    check(st["landing_pads"] == {"large": True, "medium": False,
                                 "small": True}, "пады разобраны")
    syms = {c["symbol"]: c for c in st["commodities"]}
    check("Platinum" in syms, "Platinum смаплен")
    check("AdvancedCatalysers" in syms,
          "'Advanced Catalysers' -> symbol 'AdvancedCatalysers' (csv)")
    check(syms["AdvancedCatalysers"]["buy_price"] == 0,
          "buy_price=0 сохранён (честная семантика)")


def test_ready_is_not_terminal():
    """Состояние 'ready' НЕ является терминалом (арбитраж F): job continues
    до капa JOB_TIMEOUT_S -> структурированная ошибка, не traceback."""
    clock = Clock()
    loops = [_loop((111, 222))]
    responses = [(202, {"job": "JOB2"}),
                 (200, {"state": "ready"})]
    mock = MockHttp(responses)
    res = _run(mock, clock, near_market_id=123, verify_count=3,
               top=1, loop_size=2)
    check(res["status"] == "error", "'ready' не терминал -> кап -> error")
    check("кап" in (res["loops_error"] or "").lower()
          or "не готов" in (res["loops_error"] or ""),
          "ошибка про кап: %r" % res["loops_error"])
    check(clock.t >= fef.JOB_TIMEOUT_S, "кап 30 с выдержан (t=%.1f)" % clock.t)
    check(mock.count("/api/results/JOB2") >= 5,
          "polling продолжался до капa")


def test_job_error_state():
    clock = Clock()
    mock = MockHttp([
        (202, {"job": "JOB3"}),
        (200, {"state": "error", "error": "internal"}),
    ])
    res = _run(mock, clock, near_market_id=123, verify_count=3)
    check(res["status"] == "error", "state=error -> error")
    check("error" in (res["loops_error"] or "").lower(),
          "loops_error содержит состояние: %r" % res["loops_error"])


def test_api_failure_post_5xx():
    """Отказ API (500 на POST, ретраи 3) -> структурированный error,
    без исключений наружу."""
    clock = Clock()
    mock = MockHttp([(500, b"oops"), (500, b"oops"), (500, b"oops")])
    res = _run(mock, clock, near_market_id=123, verify_count=3)
    check(res["status"] == "error", "отказ API -> error")
    check(res["loops_error"], "loops_error заполнен")
    check(mock.count("/trade/loops") == 3, "3 попытки (RETRIES)")


def test_market_id_normalization():
    clock = Clock()
    mock = MockHttp([])
    res = _run(mock, clock, near_market_id="3221821952", verify_count=3,
               top=1)
    check(res["params"]["near_market_id"] == 3221821952,
          "digit-str нормализован в int")
    check(mock.calls and mock.calls[0]["data"] is not None
          and b"near_market_id=3221821952" in mock.calls[0]["data"],
          "в POST ушёл int MarketID")
    res2 = _run(MockHttp([]), Clock(), near_market_id="abc", verify_count=3)
    check(res2["status"] == "error", "мусорный MarketID -> error")
    res3 = _run(MockHttp([]), Clock(), near_market_id=None, verify_count=3)
    check(res3["status"] == "error", "None MarketID -> error")


def test_empty_loops_ok():
    """Пустой loops на периферии — НЕ ошибка (вердикт §1.7 плашка 3 —
    решение UI; скрипт честно отдаёт ok с 0 петель)."""
    clock = Clock()
    mock = MockHttp([
        (202, {"job": "JOB4"}),
        (200, {"state": "completed", "result": {"loops": []}}),
    ])
    res = _run(mock, clock, near_market_id=3221821952, verify_count=5)
    check(res["status"] == "ok", "0 петель — статус ok: %r" % res["detail"])
    check(res["loops"]["n"] == 0, "0 петель")
    check(res["verify"]["attempted"] == 0, "кандидатов нет — доверка пуста")
    check(mock.count("/api/station/") == 0, "запросов к станциям не было")


def test_budget_guard_runtime():
    """арбитраж C: K=10 при бюджете 20 с -> N урезается до 5 с меткой
    «проверено 5 из 10 систем»; K=3 — без урезания."""
    clock = Clock()
    pairs = [(100 + i, 200 + i) for i in range(5)]  # 10 уникальных станций
    loops = [_loop(*pairs[i * 2:(i + 1) * 2]) for i in range(5)]
    responses = [(202, {"job": "JOB5"}),
                 (200, {"state": "completed", "result": {"loops": loops}})]
    responses += [(200, _record(100 + i)) for i in range(5)]
    mock = MockHttp(responses)
    res = _run(mock, clock, near_market_id=123, verify_count=10)
    check(res["verify"]["requested"] == 10, "requested=10")
    check(res["verify"]["attempted"] == 5, "attempted урезан до 5")
    check(res["verify"]["note"] and "5" in res["verify"]["note"]
          and "10" in res["verify"]["note"],
          "метка «проверено 5 из 10»: %r" % res["verify"]["note"])
    # K=3: 3×3.7=11.1 <= 20 — без урезания, без метки
    clock2 = Clock()
    loops3 = [_loop((111, 222))]
    mock2 = MockHttp([(202, {"job": "J"}),
                      (200, {"state": "completed",
                             "result": {"loops": loops3}}),
                      (200, _record(111)), (200, _record(222))])
    res2 = _run(mock2, clock2, near_market_id=123, verify_count=3)
    check(res2["verify"]["attempted"] == 2, "K=3: все 2 кандидата")
    check(res2["verify"]["note"] is None, "K=3: метки нет")


def test_edsm_fallback_price_ts_null():
    """Станции нет в Spansh (404) -> EDSM-фолбэк: source='edsm',
    price_ts=NULL (дат в EDSM market НЕТ), мёртвые позиции отсекаются."""
    clock = Clock()
    loops = [_loop((111, 222))]
    mock = MockHttp([
        (202, {"job": "JOB6"}),
        (200, {"state": "completed", "result": {"loops": loops}}),
        (404, b"{}"),                                        # station 111
        (200, {"commodities": [
            {"id": 1, "name": "Platinum", "buyPrice": 100,
             "sellPrice": 150, "stock": 1000, "demand": 0,
             "stockBracket": 1},
            # мёртвая позиция (stock=0, demand=0) — должна быть отсечена
            {"id": 2, "name": "Benitoite", "buyPrice": 34153,
             "sellPrice": 0, "stock": 0, "demand": 0}]}),
        (404, b"{}"),                                        # station 222
        (200, b"{}"),                                        # EDSM 222 пуст
    ])
    res = _run(mock, clock, near_market_id=123, verify_count=5)
    check(res["status"] == "partial", "частичный: %r" % res["detail"])
    check(res["verify"]["done"] == 1, "доверена 1 станция")
    st = res["verify"]["stations"][0]
    check(st["source"] == "edsm", "source='edsm'")
    check(st["system_name"] == "Sys A",
          "system_name EDSM-фолбэка из кандидата петли")
    check(st["market_update_time"] is None,
          "price_ts=NULL: дат в EDSM market нет (честно)")
    check(len(st["commodities"]) == 1, "мёртвая позиция отсечена")
    check(st["commodities"][0]["symbol"] == "Platinum"
          and st["commodities"][0]["buy_price"] == 100
          and st["commodities"][0]["supply"] == 1000,
          "EDSM commodity нормализован (stock->supply)")
    check(res["verify"]["errors"] and "222" in str(res["verify"]["errors"]),
          "пустой рынок 222 — в errors: %r" % res["verify"]["errors"])
    check(mock.count("/stations/market") >= 1, "EDSM-фолбэк вызван")


def test_price_ts_2025_not_refreshed():
    """Цена 2025 г. из источника остаётся 2025-й: market_update_time в
    срезе — дата ИСТОЧНИКА, а не момент скачивания."""
    clock = Clock()
    loops = [_loop((111, 222))]
    mock = MockHttp([
        (202, {"job": "JOB7"}),
        (200, {"state": "completed", "result": {"loops": loops}}),
        (200, _record(111, updated="2025-03-15T13:39:14Z")),
        (200, _record(222, updated="2025-03-15T13:39:14Z")),
    ])
    res = _run(mock, clock, near_market_id=123, verify_count=5)
    for st in res["verify"]["stations"]:
        check(st["market_update_time"] == "2025-03-15T13:39:14Z",
              "price_ts — дата источника (2025), не сегодня")# ---------------------------------------------------------------- cache_db
from app import cache_db  # noqa: E402


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso_hours_ago(h):
    dt = datetime.now(timezone.utc) - timedelta(hours=h)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _db_systems(price_ts="2025-03-15 13:39:14", mid=128981216,
                name="Chamberlain's Rest", sysname="HIP 97950"):
    """Система в форме region_cache (вход upsert_fast_prices): станция с
    ценой 2025 г. в НАИВНОМ формате EDSM ('YYYY-MM-DD HH:MM:SS')."""
    return [{"name": sysname, "id64": 2557619442410,
             "stations": [{
                 "id": mid, "name": name, "type": "Planetary Port",
                 "landing_pads": {"large": True, "medium": False,
                                  "small": True},
                 "market_update_time": price_ts,
                 "prohibited_commodities": None,
                 "x": -91.34, "y": -32.63, "z": 99.84,
                 "commodities": [
                     {"symbol": "Platinum", "name": "Platinum",
                      "category": "Minerals", "buy_price": 100,
                      "sell_price": 150, "demand": 0, "supply": 1000},
                     {"symbol": "Gold", "name": "Gold", "category": "Metals",
                      "buy_price": 0, "sell_price": 0, "demand": 500,
                      "supply": 0}]}]}]


def test_cache_db_upsert_price_ts_vs_fetched(tmp: Path):
    """price_ts (время рынка ИСТОЧНИКА) != fetched_at (время скачивания):
    цена 2025 г. НЕ становится «свежей» от сегодняшнего скачивания."""
    db = tmp / "local_cache.db"
    fetched = _now_iso()
    out = cache_db.upsert_fast_prices(db, _db_systems(), fetched_at=fetched,
                                      source="edsm")
    check(out == {"markets": 1, "prices": 2}, "счётчики upsert: %r" % out)
    rows = cache_db.query_fast_prices(db)
    check(len(rows) == 2, "2 строки цен")
    check(rows[0]["price_ts"] == "2025-03-15T13:39:14Z",
          "наивная метка EDSM нормализована в ISO Z: %r" % rows[0]["price_ts"])
    check(rows[0]["fetched_at"] == fetched, "fetched_at — время скачивания")
    check(rows[0]["price_ts"] != rows[0]["fetched_at"],
          "price_ts НИКОГДА не подменён fetched_at")
    check(rows[0]["market_id"] == 128981216, "market_id — int из источника")
    # фильтр возраста: цена 2025 г. НЕ проходит 24 ч
    check(cache_db.query_fast_prices(db, max_age_h=24) == [],
          "цена 2025 г. отсеяна фильтром max_age_h=24")
    check(cache_db.query_fast_prices(db, max_age_h=24 * 366 * 2) != [],
          "тот же фильтр с большим допуском проходит")
    age_h = cache_db.fast_market_age_hours(db, "HIP 97950",
                                           "Chamberlain's Rest")
    check(age_h is not None and age_h > 8000,
          "возраст по price_ts — большой (честный): %r" % age_h)
    # регистронезависимый поиск системы
    check(cache_db.fast_market_age_hours(db, "hip 97950") is not None,
          "fast_market_age_hours регистронезависим")
    # symbol-фильтр и лимит
    check(len(cache_db.query_fast_prices(db, symbols=["Gold"])) == 1,
          "фильтр по symbol")
    check(len(cache_db.query_fast_prices(db, limit=1)) == 1, "limit")
    check(len(cache_db.query_fast_prices(db, market_ids=["128981216"])) == 2,
          "фильтр по market_id (digit-str нормализован)")


def test_cache_db_price_ts_guard(tmp: Path):
    """price_ts обновляется только НОВЕЙШЕМ (guard >= / старое NULL)."""
    db = tmp / "guard.db"
    cache_db.upsert_fast_prices(db, _db_systems(price_ts="2026-12-27T10:00:00Z"),
                                fetched_at=_now_iso(), source="spansh_station")
    # старее — НЕ затирает
    cache_db.upsert_fast_prices(
        db, _db_systems(price_ts="2024-01-01T00:00:00Z"),
        fetched_at=_now_iso(), source="edsm")
    rows = cache_db.query_fast_prices(db)
    check(rows[0]["price_ts"] == "2026-12-27T10:00:00Z",
          "старая метка не затёрла новую: %r" % rows[0]["price_ts"])
    check(rows[0]["fetched_at"] is not None and rows[0]["source"] == "edsm",
          "fetched_at/source — всегда новые")
    # NULL — не затирает известную метку
    cache_db.upsert_fast_prices(db, _db_systems(price_ts=None),
                                fetched_at=_now_iso(), source="edsm")
    rows = cache_db.query_fast_prices(db)
    check(rows[0]["price_ts"] == "2026-12-27T10:00:00Z",
          "NULL source не затирает метку")
    # NULL -> известная: заполняется
    cache_db.upsert_fast_prices(db, _db_systems(price_ts="2020-05-05T00:00:00Z"),
                                fetched_at=_now_iso())
    # (после NULL-записи метка осталась 2026 — новая 2020 старее, не проходит)
    rows = cache_db.query_fast_prices(db)
    check(rows[0]["price_ts"] == "2026-12-27T10:00:00Z",
          "2020 старее 2026 — guard держит")


def test_cache_db_no_header_without_market(tmp: Path):
    """Шапка станции БЕЗ рынка НЕ пишется (вердикт §1.4 правило 3)."""
    db = tmp / "empty.db"
    systems = _db_systems()
    systems[0]["stations"][0]["commodities"] = []
    out = cache_db.upsert_fast_prices(db, systems)
    check(out == {"markets": 0, "prices": 0}, "пустой рынок — пропуск")
    check(cache_db.fast_stats(db)["markets"] == 0, "fast_markets пуста")


def test_cache_db_market_id_from_string(tmp: Path):
    db = tmp / "mid.db"
    systems = _db_systems(mid="128981216")
    cache_db.upsert_fast_prices(db, systems, fetched_at=_now_iso())
    rows = cache_db.query_fast_prices(db)
    check(rows[0]["market_id"] == 128981216,
          "digit-str market_id нормализован в int")


def test_cache_db_find_fresh(tmp: Path):
    db = tmp / "fresh.db"
    cache_db.upsert_fast_prices(db, _db_systems(), fetched_at=_now_iso(),
                                source="spansh_station")
    fresh = cache_db.find_fresh_fast_system(db, "hip 97950", ttl_s=1800)
    check(isinstance(fresh, dict) and fresh["markets"] == 1,
          "свежая система найдена: %r" % fresh)
    cache_db.upsert_fast_prices(db, _db_systems(sysname="Old System"),
                                fetched_at=_iso_hours_ago(2), source="edsm")
    stale = cache_db.find_fresh_fast_system(db, "Old System", ttl_s=1800)
    check(stale is None, "2-часовая запись не свежа при TTL 30 мин")


def test_cache_db_prune_and_stats(tmp: Path):
    db = tmp / "prune.db"
    cache_db.upsert_fast_prices(db, _db_systems(),
                                fetched_at=_iso_hours_ago(8 * 24),
                                source="edsm")
    out = cache_db.prune_fast_cache(db, max_age_s=7 * 24 * 3600)
    check(out["deleted_markets"] >= 1 and out["rows_left"] == 0,
          "prune удалил запись старше 7 суток: %r" % out)
    check(out["vacuumed"] is False, "VACUUM не срабатывает на малой чистке")
    # лимит строк: 2 станции при max_rows=1 — старые батчи удаляются
    cache_db.upsert_fast_prices(db, _db_systems(name="A", sysname="S1"),
                                fetched_at=_now_iso())
    cache_db.upsert_fast_prices(db, _db_systems(name="B", sysname="S2"),
                                fetched_at=_iso_hours_ago(1))
    out2 = cache_db.prune_fast_cache(db, max_age_s=30 * 24 * 3600,
                                     max_rows=1)
    check(out2["rows_left"] <= 1, "лимит строк соблюдён: %r" % out2)
    stats = cache_db.fast_stats(db)
    check(stats["markets"] >= 0 and stats["prices"] >= 0
          and "oldest_fetched_at" in stats, "fast_stats: %r" % stats)


# ------------------------------------------------ FIX-2a: Popen-трекинг
# (QA-plan-02-r1 FIX-2): sync-воркеры запускаются через _run_tracked —
# живой подпроцесс в реестре, terminate_active() убивает все живые.
# Моки: фейковый модуль subprocess с ОРИГИНАЛЬНЫМ run (identity — форс
# Popen-пути) и фейковым Popen; реальные процессы НЕ запускаются.

import types  # noqa: E402
import subprocess as _real_subprocess  # noqa: E402

from app import sync_service as ss  # noqa: E402


class _FakePopen:
    """Фейк Popen: не запускает процесс; журнал трекинга/убийства."""
    instances = []
    mode_timeout = False

    def __init__(self, cmd, **kw):
        self.cmd = [str(c) for c in cmd]
        self.kw = kw
        self.pid = 90000 + len(_FakePopen.instances)
        self.returncode = None
        self.terminated = False
        self.killed = False
        self.live_during_communicate = None
        _FakePopen.instances.append(self)

    def communicate(self, timeout=None):
        self.live_during_communicate = ss.live_proc_count()
        if _FakePopen.mode_timeout:
            raise _real_subprocess.TimeoutExpired(cmd=self.cmd,
                                                  timeout=timeout)
        self.returncode = 0
        return ("{}", "")

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        if self.returncode is None:
            self.returncode = -15

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


def _fake_popen_module():
    """Фейк-модуль subprocess, форсирующий Popen-путь _run_tracked:
    run — ОРИГИНАЛЬНАЯ функция (identity со _ORIG_SUBPROC_RUN),
    Popen/PIPE/TimeoutExpired/CompletedProcess — реальные/фейковые."""
    return types.SimpleNamespace(
        run=_real_subprocess.run, Popen=_FakePopen,
        PIPE=_real_subprocess.PIPE,
        TimeoutExpired=_real_subprocess.TimeoutExpired,
        CompletedProcess=_real_subprocess.CompletedProcess)


def _drain_registry():
    ss.terminate_active()
    _FakePopen.instances.clear()
    _FakePopen.mode_timeout = False


def test_sync_service_popen_tracking():
    """fetch_economy_fast идёт Popen-путём: процесс в реестре во время
    communicate и снят после завершения; cmd содержит MarketID."""
    _drain_registry()
    orig = ss.subprocess
    ss.subprocess = _fake_popen_module()
    try:
        res = ss.fetch_economy_fast(128981216, within_ly=25.0,
                                    verify_count=3, timeout_s=5.0)
        check(res["status"] in ("ok", "partial"),
              "результат через Popen: %s" % res["status"])
        check(len(_FakePopen.instances) == 1, "Popen вызван один раз")
        p = _FakePopen.instances[0]
        check("--near-market-id" in p.cmd and "128981216" in p.cmd,
              "cmd содержит MarketID: %s" % p.cmd[:4])
        check(p.live_during_communicate == 1,
              "процесс в реестре во время communicate: %s"
              % p.live_during_communicate)
        check(ss.live_proc_count() == 0 and not ss._ACTIVE_PROCS,
              "реестр пуст после завершения")
    finally:
        ss.subprocess = orig
        _drain_registry()


def test_sync_service_popen_timeout_kill():
    """Таймаут communicate: процесс убит (terminate), fetch_economy_fast
    вернул error-статус (не падение), реестр пуст, _FAST_ECONOMY_RUNNING
    сброшен."""
    _drain_registry()
    orig = ss.subprocess
    ss.subprocess = _fake_popen_module()
    _FakePopen.mode_timeout = True
    try:
        res = ss.fetch_economy_fast(128981216, timeout_s=1.0)
        check(res["status"] == "error", "таймаут -> error: %s"
              % res["status"])
        check("таймаут" in res["detail"],
              "detail содержит таймаут: %s" % res["detail"][:120])
        check(len(_FakePopen.instances) == 1
              and _FakePopen.instances[0].terminated,
              "процесс terminated по таймауту")
        check(ss.live_proc_count() == 0, "реестр пуст после таймаута")
        check(ss._FAST_ECONOMY_RUNNING is False,
              "_FAST_ECONOMY_RUNNING сброшен")
    finally:
        ss.subprocess = orig
        _drain_registry()


def test_run_tracked_wrappers_use_popen():
    """_run_subprocess/_run_build/_default_runner — Popen-путь;
    кортежные возвраты (rc, out, err) сохранены."""
    _drain_registry()
    orig = ss.subprocess
    ss.subprocess = _fake_popen_module()
    try:
        rc, out, err = ss._run_subprocess(Path("script.py"), 5)
        check((rc, out, err) == (0, "{}", ""),
              "_run_subprocess кортеж: %r" % ((rc, out, err),))
        rc2, out2, err2 = ss._run_build(5)
        check((rc2, out2, err2) == (0, "{}", ""), "_run_build кортеж")
        rc3, out3, err3 = ss._default_runner(["cmd"], 5)
        check((rc3, out3, err3) == (0, "{}", ""), "_default_runner кортеж")
        check(len(_FakePopen.instances) == 3,
              "3 запуска Popen: %d" % len(_FakePopen.instances))
        check(ss.live_proc_count() == 0, "реестр пуст")
    finally:
        ss.subprocess = orig
        _drain_registry()


def test_run_tracked_run_fallback_for_mocks():
    """Мок-модуль БЕЗ Popen (контракт FakeSubprocess/ss.subprocess.run=):
    fallback на run с ТЕМИ ЖЕ kwargs; Popen не вызывается."""
    calls = []

    def fake_run(cmd, **kw):
        calls.append((list(cmd), kw))
        return types.SimpleNamespace(returncode=0, stdout="o", stderr="e")

    fake_mod = types.SimpleNamespace(run=fake_run)
    orig = ss.subprocess
    ss.subprocess = fake_mod
    try:
        proc = ss._run_tracked(["a", "b"], 7)
        check((proc.returncode, proc.stdout, proc.stderr) == (0, "o", "e"),
              "run-fallback результат")
        check(len(calls) == 1, "run вызван один раз")
        cmd, kw = calls[0]
        check(cmd == ["a", "b"] and kw.get("timeout") == 7
              and kw.get("capture_output") is True and kw.get("text") is True
              and kw.get("encoding") == "utf-8" and kw.get("cwd") == str(ss.ROOT),
              "run-fallback kwargs совпадают с subprocess.run: %s" % kw)
    finally:
        ss.subprocess = orig


def test_all_workers_use_run_tracked():
    """Контракт FIX-2a: ВСЕ sync-воркеры запускают подпроцессы через
    _run_tracked (прямого subprocess.run( в телах функций нет)."""
    import inspect
    fns = (ss._run_subprocess, ss._run_build, ss._default_runner,
           ss.fetch_mining_data, ss.fetch_equipment_data,
           ss.fetch_region_data, ss.fetch_economy_fast)
    for fn in fns:
        src = inspect.getsource(fn)
        check("_run_tracked" in src,
              "%s: использует _run_tracked" % fn.__name__)
        check("subprocess.run(" not in src,
              "%s: нет прямого subprocess.run(" % fn.__name__)


def main() -> int:
    script_tests = [test_loops_202_then_poll_completed,
                    test_ready_is_not_terminal, test_job_error_state,
                    test_api_failure_post_5xx,
                    test_market_id_normalization, test_empty_loops_ok,
                    test_budget_guard_runtime,
                    test_edsm_fallback_price_ts_null,
                    test_price_ts_2025_not_refreshed]
    db_tests = [test_cache_db_upsert_price_ts_vs_fetched,
                test_cache_db_price_ts_guard,
                test_cache_db_no_header_without_market,
                test_cache_db_market_id_from_string,
                test_cache_db_find_fresh,
                test_cache_db_prune_and_stats]
    fix2a_tests = [test_sync_service_popen_tracking,
                   test_sync_service_popen_timeout_kill,
                   test_run_tracked_wrappers_use_popen,
                   test_run_tracked_run_fallback_for_mocks,
                   test_all_workers_use_run_tracked]
    for fn in script_tests:
        fn()
        print("PASS %s" % fn.__name__)
    with tempfile.TemporaryDirectory(prefix="ed_tests_fastdb_") as td:
        tmp = Path(td)
        for fn in db_tests:
            fn(tmp)
            print("PASS %s" % fn.__name__)
    for fn in fix2a_tests:
        fn()
        print("PASS %s" % fn.__name__)
    print("test_fetch_economy_fast: %d checks OK" % CHECKS)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print("FAIL: %s" % e)
        sys.exit(1)