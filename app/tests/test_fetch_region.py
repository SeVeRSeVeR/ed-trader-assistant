"""Тесты tools/sync/fetch_region.py (постановка night-12 A2).

ЖИВЫХ ЗАПРОСОВ НЕТ: весь IO — через инъекции (http/sleep/monotonic/log/mark)
и временные каталоги. Форматы ответов смоделированы по фактически
проверенным источникам: sphere-systems (name/coords/distance, id64 НЕТ —
Q1/Q2 живых проб 2026-12-27), api-system-v1/stations + /stations/market
(sources.md №41, night-10a); "{}" — тихий ответ рынка без данных (Q3).
Запуск: из корня `python app/tests/test_fetch_region.py` или run_all.py.
"""
from __future__ import annotations

import json
import sys
import tempfile
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "sync"))

import fetch_region as fr  # noqa: E402

NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------- мок-инфра

def _mk_httperror(url, code):
    return urllib.error.HTTPError(url, code, "HTTP %d" % code, {}, None)


class MockHttp:
    """Роутер по путям EDSM + Spansh dump. stations_map/market_map ключуются
    (система, станция) или системой; отсутствующий market -> "{}" (тихий ответ
    EDSM). id64_map: система -> id64 системы в ответе /stations (нет/0 — id64
    отсутствует); spansh: id64 -> дамп (night-19)."""

    def __init__(self, sphere=None, stations=None, markets=None,
                 anchor_sys=None, errors=None, id64_map=None, spansh=None):
        self.sphere = sphere or []
        self.stations = stations or {}
        self.markets = markets or {}
        self.anchor_sys = anchor_sys
        self.errors = errors or {}   # url-подстрока -> список кодов (поpop)
        self.id64_map = id64_map or {}
        self.spansh = spansh or {}
        self.calls: list[str] = []

    def __call__(self, url, timeout=40):
        self.calls.append(url)
        for sub, codes in self.errors.items():
            if sub in url and codes:
                raise _mk_httperror(url, codes.pop(0))
        if url.startswith("https://spansh.co.uk/api/dump/"):
            id64 = int(url.rsplit("/", 1)[-1])
            if id64 not in self.spansh:
                raise AssertionError("нет дампа для id64 %d" % id64)
            return self.spansh[id64]
        path = urllib.parse.urlparse(url).path
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        if path.endswith("/api-v1/sphere-systems"):
            return self.sphere
        if path.endswith("/api-v1/system"):
            return self.anchor_sys or {}
        if path.endswith("/api-system-v1/stations/market"):
            key = (qs.get("systemName", [""])[0], qs.get("stationName", [""])[0])
            if key in self.markets:
                return self.markets[key]
            return {}
        if path.endswith("/api-system-v1/stations"):
            sys_name = qs.get("systemName", [""])[0]
            # РЕАЛЬНАЯ форма EDSM (живая проверка 2026-12-27): dict со
            # ключом "stations", а не массив; id64 — из id64_map (0 = нет)
            return {"id": 1, "id64": self.id64_map.get(sys_name, 0),
                    "name": sys_name,
                    "stations": self.stations.get(sys_name, [])}
        raise AssertionError("неожиданный URL: %s" % url)

    def count(self, substr):
        return sum(1 for u in self.calls if substr in u)


class Clock:
    """Инъекция monotonic: последовательность значений, последнее — зациклено."""

    def __init__(self, values):
        self.values = list(values)
        self.i = 0

    def __call__(self):
        v = self.values[min(self.i, len(self.values) - 1)]
        self.i += 1
        return v


def _com(name, buy, sell, stock=0, demand=0, symbol=None, cat=None):
    c = {"name": name, "buyPrice": buy, "sellPrice": sell,
         "stock": stock, "demand": demand}
    if symbol:
        c["symbol"] = symbol
    if cat:
        c["category"] = cat
    return c


def _market_payload(*coms, updated="2026-12-27T10:00:00Z"):
    return {"updatedAt": updated, "commodities": list(coms)}


def _sphere_entry(name, x, y, z, dist):
    return {"name": name, "coords": {"x": x, "y": y, "z": z},
            "coordsLocked": True, "distance": dist, "bodyCount": 5}


# --- форматы night-19: дамп Spansh (снимок sol_10477373803.json) ---

def _spansh_dump(sys_name, id64, stations, date="2026-12-27T03:35:56Z"):
    return {"system": {"date": date, "id64": id64, "name": sys_name,
                       "stations": stations}}


def _spansh_com(name, buy, sell, demand=0, supply=0, symbol=None, cat=None):
    c = {"name": name, "buyPrice": buy, "sellPrice": sell,
         "demand": demand, "supply": supply}
    if symbol:
        c["symbol"] = symbol
    if cat:
        c["category"] = cat
    return c


def _spansh_station(name, coms, upd="2026-12-26T23:06:08Z", st_upd=None,
                    dta=None, pads=None, prohibited=None, sid=1,
                    stype="Orbis Starport"):
    st = {"id": sid, "name": name, "type": stype,
          "market": {"updateTime": upd,
                     "prohibitedCommodities": (prohibited
                                               if prohibited is not None
                                               else []),
                     "commodities": coms}}
    if st_upd:
        st["updateTime"] = st_upd
    if dta is not None:
        st["distanceToArrival"] = dta
    if pads is not None:
        st["landingPads"] = pads
    return st


def _run(tmp, anchor="Alpha", radius=25.0, http=None, sleep=None,
         monotonic=None, force=False, timeout_s=fr.REGION_TIMEOUT_S):
    sleeps = []
    logs = []
    marks = []
    result = fr.fetch_region(
        anchor, radius,
        http=http or MockHttp(),
        sleep=sleeps.append if sleep is None else sleep,
        monotonic=monotonic or (lambda: 0.0),
        log=lambda msg, level="INFO": logs.append((level, msg)),
        mark=lambda status, **kw: marks.append((status, kw)),
        out=str(Path(tmp) / ("region_%s_%g.json" % (anchor, radius))),
        force=force, timeout_s=timeout_s, now=NOW)
    return result, sleeps, logs, marks


def main() -> int:
    checks = 0

    def ok(cond: bool, msg: str) -> None:
        nonlocal checks
        assert cond, f"FAIL: {msg}"
        checks += 1

    # ================= валидация радиуса =================
    ok(fr.validate_radius(100.0) == 100.0, "radius 100 — граница допустима")
    ok(fr.validate_radius(25.5) == 25.5, "radius 25.5 ok")
    for bad in (100.1, 0, -5, "25", None):
        try:
            fr.validate_radius(bad)
            ok(False, "radius %r должен отклоняться" % bad)
        except fr.RegionFetchError:
            ok(True, "radius %r -> RegionFetchError" % bad)
    # fetch_region отклоняет >100 ДО сети (http-мок запрещает вызовы)
    class Forbidden:
        def __call__(self, *a, **kw):
            raise AssertionError("сеть дёрнута при невалидном радиусе")
    try:
        fr.fetch_region("Alpha", 150, http=Forbidden())
        ok(False, "radius 150 -> ошибка до сети")
    except fr.RegionFetchError:
        ok(True, "radius 150 -> RegionFetchError до сетевого вызова")

    # ================= нормализация имени кэша =================
    p = fr.cache_path("Alpha Centauri", 25.0)
    ok(p.name == "region_alpha_centauri_25.json", "имя кэша slug+_radius: %s" % p.name)
    ok(fr.cache_path("X", 7.5).name == "region_x_7.5.json", "radius 7.5 -> '7.5'")
    ok(fr.cache_path("A", 5.0, out="/tmp/z.json") == Path("/tmp/z.json"),
       "out переопределяет путь")

    # ================= парсеры =================
    parsed = fr.parse_sphere([_sphere_entry("Sol", 0, 0, 0, 0.0),
                              _sphere_entry("Hip 10559", 12, 3, -4, 13.0),
                              _sphere_entry("Sol", 0, 0, 0, 0.0)])
    ok(len(parsed) == 2, "parse_sphere: дубликаты отсекаются (%d)" % len(parsed))
    ok(parsed[1]["distance_ly"] == 13.0 and parsed[1]["coords"]["z"] == -4.0,
       "parse_sphere: distance/coords")
    try:
        fr.parse_sphere({"error": "x"})
        ok(False, "sphere не-массив -> ошибка")
    except fr.RegionFetchError:
        ok(True, "sphere не-массив -> RegionFetchError")
    ok(fr.parse_market({}) is None, "parse_market('{}') -> None")
    # parse_stations: РЕАЛЬНАЯ форма EDSM (dict {stations:[...]}) — регресс
    # бага «ok=0 empty=200» (личная проверка ГА 2026-12-27: мок кодировал
    # массив вместо dict; живой ответ Alpha Centauri = dict)
    st_list = [{"id": 1, "name": "A1", "marketId": 5}]
    ok(fr.parse_stations({"id": 9, "id64": 123, "name": "X",
                          "stations": st_list}) == st_list,
       "parse_stations: dict {stations:[...]} (реальная форма EDSM)")
    ok(fr.parse_stations({"id": 9, "name": "X"}) == [],
       "parse_stations: dict без stations -> []")
    ok(fr.parse_stations(st_list) == st_list,
       "parse_stations: список станций (fallback) -> как есть")
    ok(fr.parse_stations({}) == [] and fr.parse_stations(None) == [],
       "parse_stations: пустой dict/None -> []")
    ok(fr.parse_market({"commodities": []}) is None, "пустые commodities -> None")
    m = fr.parse_market(_market_payload(_com("Gold", 100, 150)))
    ok(m is not None and m[1] == "2026-12-27T10:00:00Z", "parse_market -> (coms, updated)")
    c = fr.normalize_commodity(_com("Gold", 100, 150, stock=7))
    ok(c["symbol"] == "Gold" and c["supply"] == 7 and c["category"] == "",
       "normalize_commodity: symbol<-name, supply<-stock, category '' (%s)" % c)
    c2 = fr.normalize_commodity(_com("Золото", 1, 2, symbol="Gold", cat="Metals"))
    ok(c2["symbol"] == "Gold" and c2["category"] == "Metals",
       "normalize_commodity: symbol/category из источника")
    ok(fr.normalize_pads({"name": "x"}) is None, "pads нет -> None")
    ok(fr.normalize_pads({"landingPads": {"large": 2, "medium": 0}})
       == {"large": True, "medium": False, "small": None}, "pads counts -> bools")

    # ================= полный прогон (мок) =================
    http = MockHttp(
        sphere=[_sphere_entry("Alpha", 0, 0, 0, 0.0),
                _sphere_entry("Beta", 15, 0, 0, 15.0),
                _sphere_entry("Gamma", 30, 0, 0, 30.0)],
        stations={"Alpha": [{"id": 101, "name": "Alpha Station 1",
                             "type": "Orbis", "marketId": 555}],
                  "Beta": [{"id": 202, "name": "Beta Station 1",
                            "marketId": 556}],
                  "Gamma": [{"id": 303, "name": "Gamma Station 1",
                             "marketId": 557}]},
        markets={("Alpha", "Alpha Station 1"):
                     _market_payload(_com("Gold", 100, 150, stock=0)),
                 ("Beta", "Beta Station 1"):
                     _market_payload(_com("Gold", 100, 160, demand=50))},
    )
    with tempfile.TemporaryDirectory() as tmp:
        result, sleeps, logs, marks = _run(tmp, http=http)
        ok(result["status"] == "ok", "статус ok (%s)" % result["status"])
        cache = result["cache"]
        meta = cache["meta"]
        ok(meta["anchor"] == "Alpha" and meta["radius_ly"] == 25.0,
           "meta anchor/radius")
        ok(meta["source"] == "edsm" and meta["ttl_h"] == 6.0,
           "meta source/ttl_h")
        st = meta["stats"]
        ok(st["systems_total"] == 3 and st["systems_ok"] == 2
           and st["systems_empty"] == 1 and st["errors"] == [],
           "stats: total/ok/empty/errors (%s)" % st)
        ok(st["requests"] == 7, "запросов = 1 sphere + 3 stations + 3 market = 7 "
           "(получено %d)" % st["requests"])
        ok(cache["anchor"]["name"] == "Alpha"
           and cache["anchor"]["coords"] == {"x": 0.0, "y": 0.0, "z": 0.0},
           "anchor coords из sphere")
        gamma = next(s for s in cache["systems"] if s["name"] == "Gamma")
        ok(gamma["stations"] == [], "система без рынков: stations == [] (empty)")
        beta = next(s for s in cache["systems"] if s["name"] == "Beta")
        com = beta["stations"][0]["commodities"][0]
        ok(com["symbol"] == "Gold" and com["buy_price"] == 100
           and com["sell_price"] == 160 and com["demand"] == 50,
           "Beta commodity нормализован (%s)" % com)
        ok(beta["distance_ly"] == 15.0, "distance_ly из sphere")
        ok(Path(result["path"]).exists(), "файл кэша записан")
        on_disk = json.loads(Path(result["path"]).read_text(encoding="utf-8"))
        ok(on_disk["meta"]["generated_at"] == NOW.strftime("%Y-%m-%dT%H:%M:%SZ"),
           "generated_at на диске")
        ok(any("estimated: 3 systems" in m for _, m in logs),
           "оценка 'estimated: 3 systems' до экономики (D2.4)")
        ok(any("прогресс: 3/3" in m for _, m in logs), "прогресс 3/3 залогирован")
        ok(marks and marks[-1][0] == "ok", "mark(status=ok) вызван")
        ok(marks[-1][1].get("anchor") == "Alpha", "mark несёт anchor/radius")
        # pacing: все паузы >= 2 с (PAUSE_S); backoff в этом прогоне нет
        ok(sleeps and all(s >= fr.PAUSE_S for s in sleeps),
           "pacing: все паузы >= %.1f с (%s)" % (fr.PAUSE_S, sleeps))
        ok(len(sleeps) == st["requests"] - 1,
           "pacer: пауза между каждым запросом (%d пауз / %d запросов)"
           % (len(sleeps), st["requests"]))

        # ================= TTL: cache hit без сети =================
        class Forbidden2:
            def __call__(self, *a, **kw):
                raise AssertionError("сеть дёрнута при свежем кэше")
        result2 = fr.fetch_region(
            "Alpha", 25.0, http=Forbidden2(),
            log=lambda m, level="INFO": None, mark=lambda s, **kw: None,
            out=result["path"], now=NOW + timedelta(hours=1))
        ok(result2["status"] == "cache_hit", "свежий кэш (<6 ч) -> cache_hit")
        ok(result2["cache"]["meta"]["anchor"] == "Alpha", "cache_hit несёт кэш")
        # --force игнорирует кэш (сеть дёрнута — мок разрешает)
        result3, _, _, _ = _run(tmp, http=http, force=True)
        ok(result3["status"] == "ok", "force=True — повторный сетевой прогон")
        # устаревший кэш -> перезапись (сеть дёргается)
        result4 = fr.fetch_region(
            "Alpha", 25.0, http=MockHttp(
                sphere=[_sphere_entry("Alpha", 0, 0, 0, 0.0)],
                stations={"Alpha": [{"id": 101, "name": "A1", "marketId": 1}]},
                markets={("Alpha", "A1"): _market_payload(_com("Gold", 1, 2))}),
            log=lambda m, level="INFO": None, mark=lambda s, **kw: None,
            out=result["path"], now=NOW + timedelta(hours=7))
        ok(result4["status"] == "ok", "кэш старше TTL -> перезапись сетью")

    # ================= backoff на 429 =================
    http_b = MockHttp(
        sphere=[_sphere_entry("Alpha", 0, 0, 0, 0.0),
                _sphere_entry("Beta", 15, 0, 0, 15.0)],
        stations={"Alpha": [{"id": 1, "name": "A1", "marketId": 1}],
                  "Beta": [{"id": 2, "name": "B1", "marketId": 2}]},
        markets={("Alpha", "A1"): _market_payload(_com("Gold", 1, 2)),
                 ("Beta", "B1"): _market_payload(_com("Gold", 1, 3))},
        errors={"/stations/market": [429, 429]},
    )
    with tempfile.TemporaryDirectory() as tmp:
        result, sleeps, logs, _ = _run(tmp, http=http_b)
        ok(result["status"] == "ok", "после двух 429 — успех (backoff)")
        ok(2.0 in sleeps and 4.0 in sleeps,
           "backoff-паузы 2 и 4 с присутствуют (%s)" % sleeps)
        ok(http_b.count("/stations/market") == 4,
           "рынок: 2 неудачи + 1 успех + второй рынок = 4 вызова "
           "(%d)" % http_b.count("/stations/market"))
        ok(any("backoff 2 с" in m for _, m in logs), "backoff залогирован")

    # ================= 404 — без повторов, partial =================
    http_4 = MockHttp(
        sphere=[_sphere_entry("Alpha", 0, 0, 0, 0.0),
                _sphere_entry("Beta", 15, 0, 0, 15.0)],
        stations={"Alpha": [{"id": 1, "name": "A1", "marketId": 1}],
                  "Beta": [{"id": 2, "name": "B1", "marketId": 2}]},
        markets={("Beta", "B1"): _market_payload(_com("Gold", 1, 3))},
        errors={"/api-system-v1/stations": [404]},
    )
    with tempfile.TemporaryDirectory() as tmp:
        result, _, logs, marks = _run(tmp, http=http_4)
        ok(result["status"] == "partial", "404 на станциях Alpha -> partial")
        ok(result["cache"]["meta"]["stats"]["errors"] == ["Alpha"],
           "errors == ['Alpha']")
        ok(http_4.count("/api-system-v1/stations?systemName=Alpha") == 1,
           "404 (не 429/5xx) — повтор НЕ выполняется (%d)"
           % http_4.count("/api-system-v1/stations?systemName=Alpha"))

    # ================= якорь не в sphere-ответе =================
    http_na = MockHttp(
        sphere=[_sphere_entry("Beta", 15, 0, 0, 15.0)],
        stations={"Alpha": [{"id": 1, "name": "A1", "marketId": 1}],
                  "Beta": [{"id": 2, "name": "B1", "marketId": 2}]},
        markets={("Alpha", "A1"): _market_payload(_com("Gold", 1, 2)),
                 ("Beta", "B1"): _market_payload(_com("Gold", 1, 3))},
        anchor_sys={"name": "Alpha", "coords": {"x": 0, "y": 0, "z": 0}},
    )
    with tempfile.TemporaryDirectory() as tmp:
        result, _, _, _ = _run(tmp, http=http_na)
        ok(result["status"] == "ok", "якорь вне sphere — докоординирован")
        ok(result["cache"]["anchor"]["coords"] == {"x": 0.0, "y": 0.0, "z": 0.0},
           "anchor coords из api-v1/system")
        ok(http_na.count("/api-v1/system?") == 1, "один доп. запрос за coords якоря")
        alpha = next(s for s in result["cache"]["systems"] if s["name"] == "Alpha")
        ok(alpha["distance_ly"] == 0.0, "якорная система добавлена, distance 0")

    # ================= все рынки пусты -> error =================
    http_e = MockHttp(
        sphere=[_sphere_entry("Alpha", 0, 0, 0, 0.0)],
        stations={"Alpha": [{"id": 1, "name": "A1", "marketId": 1}]},
        markets={},
    )
    with tempfile.TemporaryDirectory() as tmp:
        result, _, _, marks = _run(tmp, http=http_e)
        ok(result["status"] == "error", "ни одного рынка -> error (громкий отказ)")
        ok(result["cache"] is None, "error -> кэш не записан")
        ok(marks and marks[-1][0] == "error", "mark(error)")

    # ================= timeout -> частичный кэш =================
    http_t = MockHttp(
        sphere=[_sphere_entry("Alpha", 0, 0, 0, 0.0),
                _sphere_entry("Beta", 15, 0, 0, 15.0),
                _sphere_entry("Gamma", 30, 0, 0, 30.0)],
        stations={"Alpha": [{"id": 1, "name": "A1", "marketId": 1}],
                  "Beta": [{"id": 2, "name": "B1", "marketId": 2}],
                  "Gamma": [{"id": 3, "name": "G1", "marketId": 3}]},
        markets={("Alpha", "A1"): _market_payload(_com("Gold", 1, 2)),
                 ("Beta", "B1"): _market_payload(_com("Gold", 1, 3)),
                 ("Gamma", "G1"): _market_payload(_com("Gold", 1, 4))},
    )
    with tempfile.TemporaryDirectory() as tmp:
        result, _, logs, _ = _run(tmp, http=http_t,
                                  monotonic=Clock([0.0, 0.1, 0.6, 1.0]),
                                  timeout_s=0.5)
        ok(result["status"] == "timeout", "исчерпан таймаут -> статус timeout")
        ok(len(result["cache"]["systems"]) == 1, "частичный кэш: 1 из 3 систем")
        ok(any("таймаут" in m for _, m in logs), "таймаут залогирован")

    # ===== Инкрементальный прогон + per-system fetched_at (спека §6.2, night-18) =====
    ok(fr.REGION_CACHE_TTL_H == 6.0
       and fr.REGION_TTL_S == fr.REGION_CACHE_TTL_H * 3600,
       "TTL-константа: REGION_CACHE_TTL_H=6.0, REGION_TTL_S производна (%s)"
       % fr.REGION_TTL_S)

    def _iso(dt):
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    def _old_cache(systems_recs):
        """Кэш «старого» прогона: cache-level generated_at устарел (7 ч);
        per-system fetched_at — у кого задан."""
        return {
            "meta": {"anchor": "Alpha", "radius_ly": 25.0,
                     "generated_at": _iso(NOW - timedelta(hours=7)),
                     "source": "edsm", "ttl_h": 6.0,
                     "stats": {"systems_total": 2, "systems_ok": 2,
                               "systems_empty": 0, "errors": [],
                               "requests": 5, "elapsed_s": 1.0}},
            "anchor": {"name": "Alpha",
                       "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                       "distance_ly": 0.0},
            "systems": systems_recs,
        }

    def _sys_rec(name, fetched_hours_ago=None, with_market=True):
        rec = {"name": name, "id64": None,
               "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
               "distance_ly": 1.0, "stations": []}
        if fetched_hours_ago is not None:
            rec["fetched_at"] = _iso(NOW - timedelta(hours=fetched_hours_ago))
        if with_market:
            rec["stations"] = [{"id": 1, "name": "%s Station" % name,
                                "type": "Orbis", "landing_pads": None,
                                "market_update_time": None, "data_date": None,
                                "commodities": [_com("Gold", 100, 150)]}]
        return rec

    sphere3 = [_sphere_entry("Alpha", 0, 0, 0, 0.0),
               _sphere_entry("Beta", 15, 0, 0, 15.0),
               _sphere_entry("Gamma", 30, 0, 0, 30.0)]
    stations3 = {"Alpha": [{"id": 101, "name": "Alpha Station 1",
                            "marketId": 555}],
                 "Beta": [{"id": 202, "name": "Beta Station 1",
                           "marketId": 556}],
                 "Gamma": [{"id": 303, "name": "Gamma Station 1",
                            "marketId": 557}]}
    markets3 = {("Alpha", "Alpha Station 1"):
                    _market_payload(_com("Gold", 100, 150)),
                ("Beta", "Beta Station 1"):
                    _market_payload(_com("Gold", 100, 160)),
                ("Gamma", "Gamma Station 1"):
                    _market_payload(_com("Titanium", 200, 260))}

    with tempfile.TemporaryDirectory() as tmp:
        out_path = Path(tmp) / "region_Alpha_25.json"

        # (а) skip fresh: Alpha свежа (fetched_at 2 ч) -> пропуск БЕЗ запросов;
        # Beta без fetched_at (вектор = generated_at 7 ч -> устарела) ->
        # перезагрузка; Gamma нет в старом кэше -> догрузка
        old = _old_cache([_sys_rec("Alpha", 2.0), _sys_rec("Beta")])
        out_path.write_text(json.dumps(old, ensure_ascii=False),
                            encoding="utf-8")
        http_inc = MockHttp(sphere=sphere3, stations=stations3,
                            markets=markets3)
        result, sleeps, logs, marks = _run(tmp, http=http_inc)
        st = result["cache"]["meta"]["stats"]
        ok(result["status"] == "ok", "инкремент: статус ok")
        ok(st["systems_fresh_skipped"] == 1 and st["systems_fetched"] == 2,
           "инкремент: skipped=1 (Alpha), fetched=2 (Beta+Gamma): %s" % st)
        ok(http_inc.count("/api-system-v1/stations?systemName=Alpha") == 0,
           "инкремент: stations Alpha НЕ запрашивались (skip fresh)")
        ok(http_inc.count("systemName=Beta") >= 1
           and http_inc.count("systemName=Gamma") >= 1,
           "инкремент: Beta/Gamma догружены")
        alpha_new = next(s for s in result["cache"]["systems"]
                         if s["name"] == "Alpha")
        ok(alpha_new["stations"] == old["systems"][0]["stations"],
           "инкремент: данные Alpha перенесены без изменений")
        ok(alpha_new.get("fetched_at") == old["systems"][0]["fetched_at"],
           "инкремент: fetched_at Alpha сохранён (свежесть от момента догрузки)")
        ok(any("skipped: 1 fresh, догружаем 2" in m for _, m in logs),
           "лог «skipped: 1 fresh, догружаем 2»: %s"
           % [m for _, m in logs if "skipped" in m])
        ok(all(s.get("fetched_at") for s in result["cache"]["systems"]
               if s["name"] != "Alpha"),
           "инкремент: у догруженных систем есть fetched_at")
        on_disk = json.loads(out_path.read_text(encoding="utf-8"))
        ok(on_disk["meta"]["generated_at"] == _iso(NOW),
           "инкремент: cache-level generated_at — время записи")

        # (б) старый кэш БЕЗ per-system fetched_at (фоновый прогон r=30 —
        # легитимный вход): вектор возраста — generated_at (7 ч) -> все
        # системы устарели -> полный сетевой прогон (обратная совместимость)
        old2 = _old_cache([_sys_rec("Alpha"), _sys_rec("Beta")])
        out_path.write_text(json.dumps(old2, ensure_ascii=False),
                            encoding="utf-8")
        http_old = MockHttp(sphere=sphere3, stations=stations3,
                            markets=markets3)
        # изолируем общий склад прошлого субтеста: здесь проверяется fallback
        # именно legacy-файла кэша без per-system fetched_at
        Path(tmp, "market_store.db").unlink(missing_ok=True)
        result2, _, _, _ = _run(tmp, http=http_old)
        st2 = result2["cache"]["meta"]["stats"]
        ok(st2["systems_fresh_skipped"] == 0 and st2["systems_fetched"] == 3,
           "старый кэш без fetched_at: fallback generated_at -> все догружены")
        ok(http_old.count("/api-system-v1/stations?systemName=Alpha") == 1,
           "старый кэш: Alpha перезагружена (fallback не fresh)")

        # (в) --force: полный перезапуск — инкремент-пропуск выключен
        # (Alpha свежа по fetched_at, но force перезагружает всё)
        old3 = _old_cache([_sys_rec("Alpha", 2.0), _sys_rec("Beta", 1.0)])
        out_path.write_text(json.dumps(old3, ensure_ascii=False),
                            encoding="utf-8")
        http_f = MockHttp(sphere=sphere3, stations=stations3,
                          markets=markets3)
        result3, _, _, _ = _run(tmp, http=http_f, force=True)
        st3 = result3["cache"]["meta"]["stats"]
        ok(st3["systems_fresh_skipped"] == 0 and st3["systems_fetched"] == 3,
           "--force: инкремент-пропуск выключен, все системы догружены")
        ok(http_f.count("/api-system-v1/stations?systemName=Alpha") == 1,
           "--force: Alpha перезагружена, несмотря на свежий fetched_at")

        # (г) все системы свежи -> только sphere-запрос, экономики НЕ дёргаются
        old4 = _old_cache([_sys_rec("Alpha", 1.0), _sys_rec("Beta", 2.0),
                           _sys_rec("Gamma", 3.0)])
        out_path.write_text(json.dumps(old4, ensure_ascii=False),
                            encoding="utf-8")
        http_all = MockHttp(sphere=sphere3, stations=stations3,
                            markets=markets3)
        result4, _, logs4, _ = _run(tmp, http=http_all)
        st4 = result4["cache"]["meta"]["stats"]
        ok(result4["status"] == "ok", "все свежие: статус ok")
        ok(st4["systems_fresh_skipped"] == 3 and st4["systems_fetched"] == 0
           and st4["requests"] == 1,
           "все свежие: skipped=3, fetched=0, запросов=1 (только sphere): %s"
           % st4)
        ok(http_all.count("/api-system-v1/") == 0,
           "все свежие: ни одного запроса экономик")
        ok(any("skipped: 3 fresh, догружаем 0" in m for _, m in logs4),
           "все свежие: лог «skipped: 3 fresh, догружаем 0»")

    # ===== sphere_only (зонд покрытия, спека §6.3) =====
    http_s = MockHttp(sphere=sphere3)
    entries = fr.sphere_only("Alpha", 25.0, http=http_s,
                             sleep=lambda s: None,
                             log=lambda m, level="INFO": None)
    ok([e["name"] for e in entries] == ["Alpha", "Beta", "Gamma"],
       "sphere_only: список систем радиуса: %s" % entries)
    ok(http_s.count("/api-v1/sphere-systems") == 1
       and http_s.count("/api-system-v1/") == 0,
       "sphere_only: РОВНО один sphere-запрос, экономик нет")
    try:
        fr.sphere_only("Alpha", 150.0, http=Forbidden(),
                       sleep=lambda s: None,
                       log=lambda m, level="INFO": None)
        ok(False, "sphere_only: радиус >100 -> ошибка до сети")
    except fr.RegionFetchError:
        ok(True, "sphere_only: радиус >100 -> RegionFetchError")

    # ===== night-19: парсеры Spansh-источника (юнит) =====
    ok(fr.parse_system_id64({"id64": 123, "stations": []}) == 123,
       "parse_system_id64: int")
    ok(fr.parse_system_id64({"id64": "456"}) == 456,
       "parse_system_id64: числовая строка")
    ok(fr.parse_system_id64({"id64": 0}) is None, "parse_system_id64: 0 -> None")
    ok(fr.parse_system_id64({"name": "x"}) is None,
       "parse_system_id64: нет поля -> None")
    ok(fr.parse_system_id64([{"id": 1}]) is None,
       "parse_system_id64: список -> None")
    ok(fr.parse_system_id64({"id64": True}) is None,
       "parse_system_id64: bool -> None")
    mapped = fr.map_spansh_dump({"system": {"date": "2026-12-27T00:00:00Z",
                                            "stations": [
        {"name": "S1", "distanceToArrival": 12.5,
         "market": {"updateTime": "2026-12-26T10:00:00Z",
                    "prohibitedCommodities": ["Slaves"],
                    "commodities": [{"name": "Gold", "buyPrice": 1,
                                     "sellPrice": 2}]}},
        {"name": "S2"},                                        # нет market
        {"name": "S3", "market": {"commodities": []}},         # пустой рынок
        {"name": "S4", "market": {                             # без updateTime
            "commodities": [{"name": "Silver", "buyPrice": 3,
                             "sellPrice": 4}]}},
    ]}})
    ok(len(mapped) == 2, "map_spansh_dump: станции с рынками только (%d)"
       % len(mapped))
    ok(mapped[0]["source"] == "spansh"
       and mapped[0]["distance_to_arrival_ls"] == 12.5
       and mapped[0]["prohibited_commodities"] == ["Slaves"],
       "map_spansh_dump: source/distance/prohibited (%s)" % mapped[0])
    ok(mapped[0]["data_date"] == "2026-12-26T10:00:00Z",
       "map_spansh_dump: data_date <- market.updateTime")
    ok(mapped[0]["commodities"][0]["symbol"] == "Gold"
       and mapped[0]["commodities"][0]["sell_price"] == 2,
       "map_spansh_dump: commodity нормализован")
    ok(mapped[1]["data_date"] == "2026-12-27T00:00:00Z"
       and mapped[1]["prohibited_commodities"] is None,
       "map_spansh_dump: data_date fallback system.date, prohibited=None")
    ok(fr.map_spansh_dump({"system": {"stations": []}}) == [],
       "map_spansh_dump: дамп без рынков -> []")
    try:
        fr.map_spansh_dump(["x"])
        ok(False, "map_spansh_dump: не-dict -> ошибка")
    except fr.RegionFetchError:
        ok(True, "map_spansh_dump: не-dict -> RegionFetchError")

    # ===== исключение carrier-станций (решение ГА 2026-12-27) =====
    # основание: live-прогон r=30 — carrier-рынки (Drake-Class Carrier) дали
    # 125x спреды и возраст 10 000+ ч; канон ed.db (Sol) — только стационары
    ok(fr._is_carrier({"type": "Drake-Class Carrier"}) is True,
       "_is_carrier: Drake-Class Carrier -> True")
    ok(fr._is_carrier({"type": "Orbis Starport"}) is False
       and fr._is_carrier({}) is False and fr._is_carrier(None) is False,
       "_is_carrier: стационарные/None -> False")
    _c_skipped = []
    _mapped_c = fr.map_spansh_dump(
        {"system": {"date": "2026-12-27T00:00:00Z", "stations": [
            _spansh_station("Normal", [_spansh_com("Gold", 1, 2)], sid=1),
            _spansh_station("B4Z-LQY", [_spansh_com("Gold", 1, 999)],
                            stype="Drake-Class Carrier", sid=2),
        ]}}, _c_skipped)
    ok(len(_mapped_c) == 1 and _mapped_c[0]["name"] == "Normal",
       "map_spansh_dump: carrier исключён (%d)" % len(_mapped_c))
    ok(_c_skipped == ["B4Z-LQY"],
       "map_spansh_dump: счётчик исключённых carriers (%s)" % _c_skipped)
    # e2e: carriers в SPANSH-дампе и в EDSM fallback исключаются; stats верен
    http_car = MockHttp(
        sphere=[_sphere_entry("Alpha", 0, 0, 0, 0.0),
                _sphere_entry("Beta", 15, 0, 0, 15.0)],
        stations={"Alpha": [{"id": 101, "name": "Alpha Station 1",
                             "marketId": 555}],
                  "Beta": [{"id": 202, "name": "Beta Station 1",
                            "marketId": 556},
                           {"id": 900, "name": "B4Z-LQY", "marketId": 901,
                            "type": "Drake-Class Carrier"}]},
        markets={("Beta", "Beta Station 1"):
                     _market_payload(_com("Gold", 100, 160))},
        id64_map={"Alpha": 111},   # Beta: id64 нет -> fallback EDSM per-station
        spansh={111: _spansh_dump("Alpha", 111, [
            _spansh_station("Alpha Station 1",
                            [_spansh_com("Gold", 100, 160)], sid=101),
            _spansh_station("CAR-1", [_spansh_com("Gold", 1, 2)],
                            stype="Drake-Class Carrier", sid=901)])}
    )
    with tempfile.TemporaryDirectory() as tmp:
        result_c, _, _, _ = _run(tmp, http=http_car)
        stc = result_c["cache"]["meta"]["stats"]
        alpha_c = next(s for s in result_c["cache"]["systems"]
                       if s["name"] == "Alpha")
        beta_c = next(s for s in result_c["cache"]["systems"]
                      if s["name"] == "Beta")
        ok([s["name"] for s in alpha_c["stations"]] == ["Alpha Station 1"],
           "e2e: carrier в spansh-дампе исключён")
        ok([s["name"] for s in beta_c["stations"]] == ["Beta Station 1"],
           "e2e: carrier в EDSM fallback исключён")
        ok(stc["carriers_skipped"] == 2,
           "e2e: stats carriers_skipped=2 (%s)" % stc["carriers_skipped"])
        ok(http_car.count("B4Z-LQY") == 0 and http_car.count("CAR-1") == 0,
           "e2e: market-запросы для carrier-станций НЕ делались")

    # ===== (а)+(г) успешный Spansh-дамп + смешанный радиус =====
    dump_alpha = _spansh_dump(
        "Alpha", 111,
        [_spansh_station("Alpha Station 1",
                         [_spansh_com("Gold", 100, 160, demand=50,
                                      symbol="gold", cat="Metals")],
                         upd="2026-12-26T23:06:08Z",
                         st_upd="2026-12-27T03:35:05Z", dta=230.24,
                         pads={"large": 6, "medium": 13, "small": 10},
                         prohibited=["Narcotics", "Slaves"], sid=101),
         _spansh_station("No Market", [], sid=102)],  # без данных рынка -> пропуск
        date="2026-12-27T03:35:56Z")
    http_sp = MockHttp(
        sphere=[_sphere_entry("Alpha", 0, 0, 0, 0.0),
                _sphere_entry("Beta", 15, 0, 0, 15.0)],
        stations={"Alpha": [{"id": 101, "name": "Alpha Station 1",
                             "marketId": 555}],
                  "Beta": [{"id": 202, "name": "Beta Station 1",
                            "marketId": 556}]},
        markets={("Beta", "Beta Station 1"):
                     _market_payload(_com("Gold", 100, 160))},
        id64_map={"Alpha": 111},   # Beta: id64 нет -> fallback EDSM per-station
        spansh={111: dump_alpha})
    with tempfile.TemporaryDirectory() as tmp:
        result, sleeps, logs, _ = _run(tmp, http=http_sp)
        st = result["cache"]["meta"]["stats"]
        ok(result["status"] == "ok", "spansh+fallback: статус ok")
        ok(st["systems_spansh"] == 1 and st["systems_edsm_fallback"] == 1,
           "смешанный радиус: stats spansh=1 edsm_fallback=1 (%s)" % st)
        alpha = next(s for s in result["cache"]["systems"]
                     if s["name"] == "Alpha")
        ok(alpha["id64"] == 111, "system.id64 записан из EDSM /stations")
        ok(len(alpha["stations"]) == 1,
           "станция без рынка из дампа пропущена")
        stn = alpha["stations"][0]
        ok(stn["source"] == "spansh", "станция source=spansh")
        ok(stn["distance_to_arrival_ls"] == 230.24,
           "distance_to_arrival_ls из дампа (%s)" % stn["distance_to_arrival_ls"])
        ok(stn["prohibited_commodities"] == ["Narcotics", "Slaves"],
           "prohibited_commodities из дампа")
        ok(stn["landing_pads"] == {"large": True, "medium": True,
                                   "small": True},
           "landing_pads из дампа (normalize_pads)")
        ok(stn["data_date"] == "2026-12-26T23:06:08Z",
           "data_date <- market.updateTime")
        ok(stn["market_update_time"] == "2026-12-27T03:35:05Z",
           "market_update_time <- updateTime станции (приоритет)")
        com = stn["commodities"][0]
        ok(com["symbol"] == "gold" and com["buy_price"] == 100
           and com["sell_price"] == 160 and com["demand"] == 50
           and com["category"] == "Metals",
           "commodity из дампа нормализован (%s)" % com)
        ok(http_sp.count("/api-system-v1/stations/market?systemName=Alpha") == 0,
           "spansh-система: per-station EDSM-рынки НЕ запрашивались")
        beta = next(s for s in result["cache"]["systems"]
                    if s["name"] == "Beta")
        ok(beta["id64"] is None and beta["stations"][0]["source"] == "edsm",
           "Beta (id64 нет): id64=None, source=edsm")
        ok(beta["stations"][0]["prohibited_commodities"] is None,
           "edsm fallback: prohibited_commodities=None")
        # запросов: 1 sphere + 1 stations Alpha + 1 dump + 1 stations Beta
        #          + 1 market Beta = 5
        ok(st["requests"] == 5, "запросов = 5 (получено %d)" % st["requests"])
        ok(any("Spansh dump (id64=111" in m for _, m in logs),
           "лог: источник системы (spansh) залогирован")
        ok(any("id64 нет" in m for _, m in logs),
           "лог: причина fallback Beta (id64 нет) залогирована")

    # ===== (в) ошибка Spansh (429 -> ретраи -> упало) -> fallback EDSM =====
    http_err = MockHttp(
        sphere=[_sphere_entry("Alpha", 0, 0, 0, 0.0)],
        stations={"Alpha": [{"id": 1, "name": "A1", "marketId": 1}]},
        markets={("Alpha", "A1"): _market_payload(_com("Gold", 1, 2))},
        id64_map={"Alpha": 111},
        spansh={111: dump_alpha},
        errors={"spansh.co.uk/api/dump": [429, 429, 429]})
    with tempfile.TemporaryDirectory() as tmp:
        result, sleeps, logs, _ = _run(tmp, http=http_err)
        st = result["cache"]["meta"]["stats"]
        ok(result["status"] == "ok",
           "spansh упал -> fallback: статус ok (НЕ partial)")
        ok(st["errors"] == [], "fallback после ретраев — не ошибка системы")
        ok(st["systems_edsm_fallback"] == 1 and st["systems_spansh"] == 0,
           "stats: edsm_fallback=1, spansh=0")
        ok(http_err.count("spansh.co.uk/api/dump") == 3,
           "dump: 3 попытки (RETRIES), затем fallback (%d)"
           % http_err.count("spansh.co.uk/api/dump"))
        ok(2.0 in sleeps and 4.0 in sleeps, "backoff 2 и 4 с присутствуют")
        ok(result["cache"]["systems"][0]["stations"][0]["source"] == "edsm",
           "рынки получены через EDSM per-station fallback")
        ok(any(lvl == "WARN" and "fallback EDSM per-station" in m
               for lvl, m in logs), "WARN-лог fallback залогирован")

    # ===== (д-1) дамп получен, но без рынков -> fallback =====
    http_empty = MockHttp(
        sphere=[_sphere_entry("Alpha", 0, 0, 0, 0.0)],
        stations={"Alpha": [{"id": 1, "name": "A1", "marketId": 1}]},
        markets={("Alpha", "A1"): _market_payload(_com("Gold", 1, 2))},
        id64_map={"Alpha": 111},
        spansh={111: _spansh_dump("Alpha", 111, [])})
    with tempfile.TemporaryDirectory() as tmp:
        result, _, logs, _ = _run(tmp, http=http_empty)
        ok(result["status"] == "ok", "дамп без рынков -> fallback: ok")
        ok(result["cache"]["systems"][0]["stations"][0]["source"] == "edsm",
           "рынки через EDSM fallback")
        ok(any(lvl == "WARN" and "без рынков" in m for lvl, m in logs),
           "WARN-лог «дамп без рынков» залогирован")

    # ===== (д) обратная совместимость: старый кэш БЕЗ новых полей =====
    with tempfile.TemporaryDirectory() as tmp:
        out_path = Path(tmp) / "region_Alpha_25.json"
        old = _old_cache([_sys_rec("Alpha", 2.0)])  # записи без source/distance/
        out_path.write_text(json.dumps(old, ensure_ascii=False),
                            encoding="utf-8")
        http_compat = MockHttp(sphere=sphere3, stations=stations3,
                               markets=markets3)
        result, _, _, _ = _run(tmp, http=http_compat)
        ok(result["status"] == "ok", "старый кэш без новых полей: прогон ok")
        alpha_c = next(s for s in result["cache"]["systems"]
                       if s["name"] == "Alpha")
        stn_c = alpha_c["stations"][0]
        ok("source" not in stn_c
           and "distance_to_arrival_ls" not in stn_c
           and "prohibited_commodities" not in stn_c,
           "перенесённая запись: новых полей НЕТ (легитимна, не тронута)")
        beta_c = next(s for s in result["cache"]["systems"]
                      if s["name"] == "Beta")
        ok(beta_c["stations"][0].get("source") == "edsm"
           and "distance_to_arrival_ls" in beta_c["stations"][0],
           "новые записи: поля source/distance_to_arrival_ls присутствуют")

    # ================= режим «только система якоря» =================
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "only.json"
        http_oa = MockHttp(
            sphere=[_sphere_entry("Alpha", 0, 0, 0, 0),
                    _sphere_entry("Beta", 5, 0, 0, 5)],
            anchor_sys={"name": "Alpha", "coords": {"x": 0, "y": 0, "z": 0}},
            stations={"Alpha": [{"id": 1, "name": "A1", "marketId": 1}],
                      "Beta": [{"id": 2, "name": "B1", "marketId": 2}]},
            markets={("Alpha", "A1"): _market_payload(_com("Gold", 1, 2)),
                     ("Beta", "B1"): _market_payload(_com("Gold", 1, 3))})
        r_oa = fr.fetch_region(
            "Alpha", 25.0, http=http_oa, sleep=lambda s: None,
            monotonic=lambda: 0.0, log=lambda m, level="INFO": None,
            mark=lambda s, **kw: None, out=str(p), now=NOW, only_anchor=True)
        ok(r_oa["status"] == "ok", "only_anchor: статус ok: %s" % r_oa["status"])
        ok(http_oa.count("sphere-systems") == 0,
           "only_anchor: sphere-systems НЕ запрашивается")
        ok(all("systemName=Alpha" in u or "systemName=" not in u
               for u in http_oa.calls),
           "only_anchor: рынки только для Alpha: %s" % http_oa.calls)
        ok([s["name"] for s in r_oa["cache"]["systems"]] == ["Alpha"]
           and r_oa["cache"]["meta"].get("only_anchor") is True,
           "only_anchor: в кэше ровно одна система и флаг meta.only_anchor")
        # раздельное хранение и защита от подмены режимов
        def _noop_log(*_a):
            pass
        ok(fr.load_incremental_cache(p, "Alpha", 25, _noop_log,
                                     only_anchor=False) is None,
           "обычный загрузчик не принимает only_anchor-кэш")
        ok(fr.load_incremental_cache(p, "Alpha", 999, _noop_log,
                                     only_anchor=True) is not None,
           "only_anchor-загрузчик принимает свой кэш независимо от радиуса")
        ok("region_alpha_anchor.json" == fr.cache_path(
            "Alpha", 25, only_anchor=True).name
           and fr.cache_path("Alpha", 25, only_anchor=True).name
           != fr.cache_path("Alpha", 25).name,
           "имя файла only_anchor отдельное от файла радиуса")
        args_oa = fr.build_arg_parser().parse_args(
            ["--anchor", "Alpha", "--only-anchor"])
        ok(args_oa.only_anchor is True, "CLI-флаг --only-anchor парсится")

    # ============ добор станций EDSM вне дампа Spansh (Chamberlain's Rest) ============
    with tempfile.TemporaryDirectory() as tmp:
        st_dump = _spansh_station("S1", [_spansh_com("Gold", 100, 200)], sid=900)
        http_gap = MockHttp(
            sphere=[_sphere_entry("Alpha", 0, 0, 0, 0.0)],
            id64_map={"Alpha": 555},
            stations={"Alpha": [
                {"id": 1, "name": "S1", "type": "Outpost", "marketId": 900},
                {"id": 2, "name": "Chamberlain's Rest", "type": "Planetary Port",
                 "marketId": 321,
                 "updateTime": {"market": "2026-12-27 07:45:42"}},
                {"id": 3, "name": "Carry X", "type": "Fleet Carrier",
                 "marketId": 777},
                {"id": 4, "name": "Settle Y", "type": "Odyssey Settlement",
                 "marketId": 888},
            ]},
            markets={("Alpha", "Chamberlain's Rest"): {
                # реальная форма EDSM per-station: НЕТ updatedAt и НЕТ symbol
                "commodities": [{"name": "Advanced Catalysers", "buyPrice": 1789,
                                 "sellPrice": 1788, "stock": 5, "demand": 0}]}},
            spansh={555: _spansh_dump("Alpha", 555, [st_dump])})
        res_gap, _, _, _ = _run(tmp, anchor="Alpha", radius=5.0, http=http_gap)
        ok(res_gap["status"] == "ok", "gap-fill: статус ok")
        sys_rec = res_gap["cache"]["systems"][0]
        names_gap = [s["name"] for s in sys_rec["stations"]]
        ok(names_gap == ["S1", "Chamberlain's Rest"],
           "gap-fill: S1 из дампа без дубля + Chamberlain добрана; carrier и "
           "Odyssey Settlement пропущены: %s" % names_gap)
        ch = sys_rec["stations"][1]
        ok(ch["source"] == "edsm"
           and ch["market_update_time"] == "2026-12-27T07:45:42Z"
           and ch["data_date"] == "2026-12-27T07:45:42Z"
           and ch["commodities"][0]["symbol"] == "AdvancedCatalysers",
           "gap-fill: корректные ISO-дата из updateTime.market и symbol без "
           "пробелов: %s" % {k: ch[k] for k in ("market_update_time", "data_date")})
        ok(res_gap["cache"]["meta"]["stats"].get("edsm_gap_stations") == 1,
           "gap-fill: stats.edsm_gap_stations == 1")

    # ============ общий склад рынков: межрадиусное и межрежимное переиспользование ============
    with tempfile.TemporaryDirectory() as tmp:
        # 1) прогон «только якорь» для Beta в tmp/only.json — заполняет склад рынков
        http_s1 = MockHttp(
            anchor_sys={"name": "Beta", "coords": {"x": 15.0, "y": 0.0, "z": 0.0}},
            stations={"Beta": [{"id": 21, "name": "B1", "marketId": 2}]},
            markets={("Beta", "B1"): _market_payload(_com("Gold", 1, 3))})
        r1, _, _, _ = _run(tmp, anchor="Beta", radius=5.0, http=http_s1)
        ok(r1["status"] == "ok", "склад: первичный only-anchor прогон ok")

        # 2) ДРУГОЙ файл кэша (якорь Alpha, радиус 25, out=region_alpha_25.json):
        # Beta (15 ly от Alpha) уже в складу свежая -> запросов /stations для Beta НЕТ,
        # а distance_ly пересчитан от Alpha (15.0), Alpha догружена с сети
        http_s2 = MockHttp(
            sphere=[_sphere_entry("Alpha", 0, 0, 0, 0.0),
                    _sphere_entry("Beta", 15, 0, 0, 15.0)],
            stations={"Alpha": [{"id": 101, "name": "A1", "marketId": 1}]},
            markets={("Alpha", "A1"): _market_payload(_com("Gold", 1, 2))})
        out2 = str(Path(tmp) / "region_alpha_25.json")
        r2 = fr.fetch_region(
            "Alpha", 25.0, http=http_s2, sleep=lambda s: None,
            monotonic=lambda: 0.0, log=lambda m, level="INFO": None,
            mark=lambda s, **kw: None, out=out2, now=NOW + timedelta(minutes=5))
        ok(r2["status"] == "ok" and r2["cache"]["meta"]["stats"]["systems_from_store"] == 1,
           "склад: Beta переиспользована из общего склада (%s)" % r2["cache"]["meta"]["stats"])
        ok(http_s2.count("systemName=Beta") == 0
           and http_s2.count("systemName=Alpha") >= 1,
           "склад: для Beta не было запросов рынков/станций, Alpha загружена")
        beta_out = next(s for s in r2["cache"]["systems"] if s["name"] == "Beta")
        ok(beta_out["distance_ly"] == 15.0 and len(beta_out["stations"]) == 1,
           "склад: distance_ly пересчитана от нового якоря (15 ly), станции на месте")

        # 3) refresh=True: общий файл out2 свежий (<TTL), но early cache_hit не берётся;
        # per-system свежие системы Beta/Alpha при этом переносятся по инкременту
        http_s3 = MockHttp(sphere=[
            _sphere_entry("Alpha", 0, 0, 0, 0.0),
            _sphere_entry("Beta", 15, 0, 0, 15.0)])
        r3 = fr.fetch_region(
            "Alpha", 25.0, http=http_s3, sleep=lambda s: None,
            monotonic=lambda: 0.0, log=lambda m, level="INFO": None,
            mark=lambda s, **kw: None, out=out2, now=NOW + timedelta(minutes=10),
            refresh=True)
        ok(r3["status"] == "ok"
           and http_s3.count("sphere-systems") == 1
           and http_s3.count("/api-system-v1/stations?") == 0
           and http_s3.count("stations/market") == 0
           and r3["cache"]["meta"]["stats"]["systems_fresh_skipped"] == 2,
           "refresh=True: только сфера, рынки/станции не запрашиваются (инкремент)")

    print(f"OK test_fetch_region: {checks} checks")
    return 0


if __name__ == "__main__":
    sys.exit(main())