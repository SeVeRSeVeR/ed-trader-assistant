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
    """Роутер по путям EDSM. stations_map/market_map ключуются (система, станция)
    или системой; отсутствующий market -> "{}" (тихий ответ EDSM)."""

    def __init__(self, sphere=None, stations=None, markets=None,
                 anchor_sys=None, errors=None):
        self.sphere = sphere or []
        self.stations = stations or {}
        self.markets = markets or {}
        self.anchor_sys = anchor_sys
        self.errors = errors or {}   # url-подстрока -> список кодов (поpop)
        self.calls: list[str] = []

    def __call__(self, url, timeout=40):
        self.calls.append(url)
        for sub, codes in self.errors.items():
            if sub in url and codes:
                raise _mk_httperror(url, codes.pop(0))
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
            # ключом "stations", а не массив
            return {"id": 1, "id64": 0, "name": sys_name,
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

    print(f"OK test_fetch_region: {checks} checks")
    return 0


if __name__ == "__main__":
    sys.exit(main())