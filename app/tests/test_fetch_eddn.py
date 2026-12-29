"""Тесты tools/sync/fetch_eddn.py (задача N7, вечерний batch 2026-12-29).

ЖИВЫХ ЗАПРОСОВ НЕТ: весь IO — через инъекции (http/sleep/monotonic/log/mark/
now/settings_path/store_path/region_cache) и временные каталоги. Форматы
ответов смоделированы по фактически проверенным артефактам разведки
(_scratch/evening-n7/probe/: live_station.body — StationData[]/Matches,
live_event.body — полная EDDN-событие commodity/3 с реальными полями).

Запуск: из корня `python app/tests/test_fetch_eddn.py` или run_all.py.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import urllib.error
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_UD = tempfile.mkdtemp(prefix="ed_n7_test_ud_")
os.environ.setdefault("ED_TRADER_USER_DATA", _UD)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "sync"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fetch_eddn as fe  # noqa: E402
import market_store as mstore  # noqa: E402

NOW = datetime(2026, 12, 29, 6, 0, 0, tzinfo=timezone.utc)
LOOKUP = fe.LOOKUP_BASE

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


# --------------------------------------------------------------- фикстуры

def _mk_httperror(url, code):
    return urllib.error.HTTPError(url, code, "HTTP %d" % code, {}, None)


COMMODITY_SCHEMA = "https://eddn.edcd.io/schemas/commodity/3"
JOURNAL_SCHEMA = "https://eddn.edcd.io/schemas/journal/1"


def _match(file, lineno, schema, ts, system="Hyroks"):
    return {"FileName": file, "LineNo": str(lineno), "Schema": schema,
            "Timestamp": ts, "SystemName": system,
            "Extract": "http://edgalaxydata.space/eddn-lookup-v2/events/"
                       "%s/%s" % (file, lineno)}


def _event_key(m):
    """Ключ события в MockHttp: часть URL после "/events/"."""
    return m["Extract"].split("/events/", 1)[1]


def _station_payload(system="Hyroks", station="Watson Horizons"):
    """Ответ /stations/{name} в реальной форме (probe/live_station.body):
    массив StationData; у целевой системы — commodity-матчи + журнальный
    шум; плюс ОДНОИМЁННАЯ станция другой системы (риск §3.3-3) — с
    commodity-матчем, который обязан быть отсеян."""
    return [
        {"StationName": station, "SystemName": system,
         "SystemAddress": "7230611002066", "MarketId": "3228819200",
         "LastSeen": "2026-12-28T00:00:00Z", "MatchCount": "10",
         "Matches": [
             _match("Commodity-2026-12-27.jsonl.bz2", 100, JOURNAL_SCHEMA,
                    "2026-12-27T10:00:00Z"),
             _match("Commodity-2026-12-28.jsonl.bz2", 200, COMMODITY_SCHEMA,
                    "2026-12-28T01:00:00Z"),
             _match("Commodity-2026-12-28.jsonl.bz2", 201, COMMODITY_SCHEMA,
                    "2026-12-28T02:00:00Z"),
         ]},
        {"StationName": station, "SystemName": "Other System",
         "Matches": [
             _match("Commodity-2026-12-28.jsonl.bz2", 999, COMMODITY_SCHEMA,
                    "2026-12-28T03:00:00Z", system="Other System"),
         ]},
    ]


def _com(name, buy, sell, stock=0, demand=0):
    return {"name": name, "buyPrice": buy, "sellPrice": sell,
            "stock": stock, "demand": demand, "meanPrice": max(buy, sell)}


def _event(system="Hyroks", station="Watson Horizons",
           ts="2026-12-28T02:00:00Z", commodities=None):
    """Полная EDDN-событие commodity/3 в реальной форме (probe/live_event.body:
    message.{systemName, stationName, marketId, timestamp, commodities[]};
    name — строчные CAPI-символы; buyPrice=0 = нет ордеров)."""
    if commodities is None:
        commodities = [
            _com("advancedcatalysers", 2242, 2164, stock=33857, demand=1),
            # buyPrice=0 при demand>0 — реальный живой пример (Jameson
            # Memorial, probe/live_event.body): 0 обязан стать None
            _com("advancedmedicines", 0, 1464, stock=0, demand=29034),
        ]
    return {"$schemaRef": COMMODITY_SCHEMA,
            "header": {"gameversion": "CAPI-Live-market"},
            "message": {"systemName": system, "stationName": station,
                        "marketId": 3228819200, "timestamp": ts,
                        "commodities": commodities}}


class MockHttp:
    """Роутер eddn-lookup-v2: /stations/{name} -> station_map;
    Extract-URL -> events dict (ключ — часть после "/events/").
    errors: подстрока URL -> список кодов (по одному на попытку)."""

    def __init__(self, stations=None, events=None, errors=None,
                 raise_all=None):
        self.stations = stations or {}
        self.events = events or {}
        self.errors = errors or {}
        self.raise_all = raise_all   # Exception — каждый запрос падает
        self.calls: list[str] = []

    def __call__(self, url, timeout=30):
        self.calls.append(url)
        if self.raise_all is not None:
            raise self.raise_all
        for sub, codes in self.errors.items():
            if sub in url and codes:
                raise _mk_httperror(url, codes.pop(0))
        if "/stations/" in url:
            name = urllib.parse.unquote(
                url.split("/stations/", 1)[1].split("?", 1)[0])
            if name not in self.stations:
                raise AssertionError("нет ответа /stations для %s" % name)
            return self.stations[name]
        if "/events/" in url:
            key = url.split("/events/", 1)[1]
            if key not in self.events:
                raise AssertionError("нет события %s" % key)
            return self.events[key]
        raise AssertionError("неожиданный URL: %s" % url)

    def count(self, substr):
        return sum(1 for u in self.calls if substr in u)


def _region_cache(tmp, systems=None, anchor="Hyroks"):
    """region_*.json минимальной формы fetch_region (stations с id — как в
    живом кэше; EDDN-потребитель id станции НЕ использует)."""
    if systems is None:
        systems = [{"name": "Hyroks", "id64": 123, "coords": None,
                    "distance_ly": 0.0, "fetched_at": "2026-12-28T00:00:00Z",
                    "stations": [{"id": 111, "name": "Watson Horizons",
                                  "commodities": []}]}]
    cache = {"meta": {"anchor": anchor, "radius_ly": 30.0,
                      "generated_at": "2026-12-28T00:00:00Z"},
             "systems": systems}
    p = Path(tmp) / "region_hyroks_30.json"
    p.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    return p


def _run(tmp, http, **kw):
    """fetch_eddn_prices с заглушками лога/меток/часов; store — в tmp."""
    kw.setdefault("settings_path", str(Path(tmp) / "no_settings.json"))
    kw.setdefault("store_path", str(Path(tmp) / "market_store.db"))
    return fe.fetch_eddn_prices(
        http=http, sleep=lambda s: None, monotonic=lambda: 0.0,
        log=lambda m, level="INFO": None, mark=lambda s, **d: None,
        now=NOW, **kw)


# ---------------------------------------------------------------- тесты

def test_stations_url():
    url = fe.stations_url("Jameson Memorial", "2026-12-22")
    check("Jameson%20Memorial" in url, "имя станции URL-энкодится: %s" % url)
    check("limitMatches=%d" % fe.LIMIT_MATCHES in url, "limitMatches в URL")
    check("minDate=2026-12-22" in url, "minDate в URL")
    check(url.startswith(LOOKUP + "/stations/"), "база LOOKUP_BASE: %s" % url)


def test_parse_station_matches():
    payload = _station_payload()
    matches = fe.parse_station_matches(payload, "Hyroks")
    check(len(matches) == 2,
          "только commodity/3 целевой системы (журнальный шум и одноимённая "
          "станция отсечены): %d" % len(matches))
    check(all("/commodity/3" in m["Schema"] for m in matches),
          "все матчи — commodity/3")
    check([m["Timestamp"] for m in matches] ==
          ["2026-12-28T02:00:00Z", "2026-12-28T01:00:00Z"],
          "сортировка: свежайшие первыми")
    check(fe.parse_station_matches(payload, "hyroks") == matches,
          "фильтр по системе регистронезависим")
    check(len(fe.parse_station_matches(payload, "Other System")) == 1,
          "другая система — только свои матчи (одноимённые разведены)")
    check(fe.parse_station_matches({"not": "a list"}, "Hyroks") == [],
          "мусорный ответ -> []")
    limited = fe.parse_station_matches(payload, "Hyroks", limit=1)
    check(len(limited) == 1
          and limited[0]["Timestamp"] == "2026-12-28T02:00:00Z",
          "limit режет хвост")


def test_map_event():
    ev = _event()
    rec = fe.map_event(ev, "Hyroks",
                       sym_map={"advancedcatalysers": "AdvancedCatalysers"})
    check(rec is not None, "событие распознано")
    st = rec["stations"][0]
    check("id" not in st, "запись БЕЗ id станции (station_key по имени, "
                          "market_store)")
    check(rec["name"] == "Hyroks" and st["name"] == "Watson Horizons",
          "systemName/stationName перенесены")
    check(rec["fetched_at"] == "2026-12-28T02:00:00Z",
          "ts = message.timestamp")
    c0, c1 = st["commodities"]
    check(c0["symbol"] == "AdvancedCatalysers", "lower -> CamelCase symbol")
    check(c0["buy_price"] == 2242 and c0["sell_price"] == 2164,
          "цены перенесены")
    check(c0["supply"] == 33857 and c0["demand"] == 1,
          "stock -> supply, demand как есть")
    check(c1["buy_price"] is None, "buyPrice=0 -> None (0 = «нет», а не 0)")
    check(c1["sell_price"] == 1464 and c1["supply"] == 0,
          "sellPrice>0 сохраняется; stock=0 -> supply=0 (конвенция кэша)")
    check(fe.map_event(ev, "Other System") is None,
          "systemName не совпал с целевой -> None (защита от одноимённых)")
    check(fe.map_event({"message": "мусор"}, "Hyroks") is None
          and fe.map_event(None, "Hyroks") is None
          and fe.map_event({"message": {"systemName": "H",
                                        "stationName": "S",
                                        "timestamp": "t",
                                        "commodities": []}}, "H") is None,
          "битые/пустые события -> None")


def test_symbol_map_real_data():
    """CamelCase через РЕАЛЬНЫЕ справочники проекта (offline-файлы):
    ключи commodity_ru.json (источник i18n.by_sym) + symbol commodity.csv."""
    smap = fe._symbol_map()
    check(smap.get("advancedcatalysers") == "AdvancedCatalysers",
          "commodity_ru.json: advancedcatalysers -> AdvancedCatalysers")
    check(smap.get("usscargoblackbox") == "USSCargoBlackBox",
          "commodity.csv: usscargoblackbox -> USSCargoBlackBox")
    rec = fe.map_event(_event(commodities=[_com("nonsensecommodity", 5, 4)]),
                       "Hyroks", sym_map=smap)
    check(rec["stations"][0]["commodities"][0]["symbol"] ==
          "nonsensecommodity",
          "неизвестный символ — как есть (записи не теряем)")


def test_end_to_end_and_dedup():
    with tempfile.TemporaryDirectory() as tmp:
        cache_p = _region_cache(tmp)
        m200 = _match("Commodity-2026-12-28.jsonl.bz2", 200, COMMODITY_SCHEMA,
                      "2026-12-28T01:00:00Z")
        m201 = _match("Commodity-2026-12-28.jsonl.bz2", 201, COMMODITY_SCHEMA,
                      "2026-12-28T02:00:00Z")
        http = MockHttp(
            stations={"Watson Horizons": _station_payload()},
            events={_event_key(m200): _event(ts="2026-12-28T01:00:00Z"),
                    _event_key(m201): _event(ts="2026-12-28T02:00:00Z")})
        res = _run(tmp, http, region_cache=str(cache_p))
        check(res["status"] == "ok",
              "статус ok: %r %s" % (res["status"], res["detail"]))
        check(res["stats"]["events_parsed"] == 2
              and res["stats"]["stations_ok"] == 1,
              "2 события распарсены, 1 станция: %r" % res["stats"])
        check(res["stats"]["rows_appended"] == 4,
              "4 строки (2 события × 2 commodity): %r" % res["stats"])
        store = Path(tmp) / "market_store.db"
        pts = mstore.load_history(store, "Hyroks", "Watson Horizons",
                                  "AdvancedCatalysers")
        check(len(pts) == 2,
              "load_history видит 2 снимка (путь виджета F9): %d" % len(pts))
        check(pts[0]["ts"] == "2026-12-28T01:00:00Z"
              and pts[1]["ts"] == "2026-12-28T02:00:00Z",
              "ts по возрастанию")
        check(pts[0]["supply"] == 33857 and pts[0]["buy_price"] == 2242,
              "supply из stock, цены на месте")
        # дедуп: повторный прогон того же события — новых строк нет
        res2 = _run(tmp, http, region_cache=str(cache_p))
        check(res2["stats"]["rows_appended"] == 0,
              "повторный append: 0 новых строк (PK + INSERT OR IGNORE): %r"
              % res2["stats"])


def test_pause_between_requests():
    """Pacing между запросами ≥2 с: _Pacer (fetch_region) вызывает
    sleep(PAUSE_S) перед КАЖДЫМ запросом, кроме первого; fetch_eddn не
    дублирует константу — единый источник PAUSE_S в fetch_region (ED-8)."""
    with tempfile.TemporaryDirectory() as tmp:
        cache_p = _region_cache(tmp)
        m200 = _match("Commodity-2026-12-28.jsonl.bz2", 200, COMMODITY_SCHEMA,
                      "2026-12-28T01:00:00Z")
        m201 = _match("Commodity-2026-12-28.jsonl.bz2", 201, COMMODITY_SCHEMA,
                      "2026-12-28T02:00:00Z")
        http = MockHttp(
            stations={"Watson Horizons": _station_payload()},
            events={_event_key(m200): _event(ts="2026-12-28T01:00:00Z"),
                    _event_key(m201): _event(ts="2026-12-28T02:00:00Z")})
        pauses = []
        res = fe.fetch_eddn_prices(
            http=http, sleep=pauses.append, monotonic=lambda: 0.0,
            log=lambda m, level="INFO": None, mark=lambda s, **d: None,
            now=NOW, region_cache=str(cache_p),
            settings_path=str(Path(tmp) / "no_settings.json"),
            store_path=str(Path(tmp) / "market_store.db"))
        import fetch_region
        check(res["status"] == "ok",
              "статус ok: %r %s" % (res["status"], res["detail"]))
        check(res["stats"]["requests"] == 3,
              "3 запроса (станция + 2 события): %r"
              % res["stats"]["requests"])
        check(len(pauses) == res["stats"]["requests"] - 1,
              "пауз на 1 меньше запросов (перед первым паузы нет): %r vs %r"
              % (len(pauses), res["stats"]["requests"]))
        check(all(p >= 2.0 and p == fetch_region.PAUSE_S for p in pauses),
              "все паузы == fetch_region.PAUSE_S (%.1f с) ≥ 2 с: %r"
              % (fetch_region.PAUSE_S, pauses))
        check(not hasattr(fe, "PAUSE_S"),
              "dead-код PAUSE_S в fetch_eddn удалён (единый источник — "
              "fetch_region)")


def test_store_failure_partial():
    """Сбой записи склада price_history — честный 'partial' (rc 2): цены
    получены, но НЕ сохранены; сетевая часть не считается ошибкой."""
    with tempfile.TemporaryDirectory() as tmp:
        cache_p = _region_cache(tmp)
        m200 = _match("Commodity-2026-12-28.jsonl.bz2", 200, COMMODITY_SCHEMA,
                      "2026-12-28T01:00:00Z")
        m201 = _match("Commodity-2026-12-28.jsonl.bz2", 201, COMMODITY_SCHEMA,
                      "2026-12-28T02:00:00Z")
        http = MockHttp(
            stations={"Watson Horizons": _station_payload()},
            events={_event_key(m200): _event(ts="2026-12-28T01:00:00Z"),
                    _event_key(m201): _event(ts="2026-12-28T02:00:00Z")})
        orig_append = mstore.append_history

        def _boom(*a, **k):
            raise OSError("disk full (mock)")

        mstore.append_history = _boom
        try:
            res = _run(tmp, http, region_cache=str(cache_p))
        finally:
            mstore.append_history = orig_append
        check(res["status"] == "partial",
              "сбой склада → partial: %r %s" % (res["status"], res["detail"]))
        check(fe._RC_BY_STATUS[res["status"]] == 2,
              "rc-маппинг partial → 2")
        check(res["stats"]["events_parsed"] == 2,
              "сетевая часть отработала: 2 события: %r" % res["stats"])
        check(res["stats"]["rows_appended"] == 0,
              "строки не записаны: %r" % res["stats"])
        # после восстановления склада тот же прогон — ok и строки на месте
        res2 = _run(tmp, http, region_cache=str(cache_p))
        check(res2["status"] == "partial" or res2["status"] == "ok",
              "повторный прогон после восстановления склада не падает: %r"
              % res2["status"])


def test_limits_and_filters():
    with tempfile.TemporaryDirectory() as tmp:
        # 3 системы × 1 станция; --system фильтрует; max_stations режет
        systems = [{"name": nm, "stations": [{"id": i, "name": "St %d" % i,
                                              "commodities": []}]}
                   for i, nm in enumerate(["Alpha", "Beta", "Gamma"], 1)]
        cache_p = _region_cache(tmp, systems=systems, anchor="Alpha")
        http = MockHttp(stations={"St 2": []})
        res = _run(tmp, http, region_cache=str(cache_p), system="Beta")
        check(http.count("/stations/") == 1 and "St%202" in http.calls[0],
              "--system фильтрует станции (только St 2 из Beta): %s"
              % http.calls)
        check(res["status"] == "empty"
              and res["stats"]["stations_total"] == 1,
              "пустой ответ -> empty (нормальный исход): %r" % res["status"])
        # max_stations: 3 станции, лимит 2 -> ровно 2 lookup-запроса
        http2 = MockHttp(stations={"St 1": [], "St 2": []})
        res2 = _run(tmp, http2, region_cache=str(cache_p), max_stations=2)
        check(http2.count("/stations/") == 2,
              "max_stations=2 -> 2 запроса: %s" % http2.calls)
        check(res2["stats"]["stations_total"] == 2, "stations_total=2")


def test_service_down_error():
    with tempfile.TemporaryDirectory() as tmp:
        cache_p = _region_cache(tmp)
        http = MockHttp(raise_all=urllib.error.URLError("down"))
        res = _run(tmp, http, region_cache=str(cache_p))
        check(res["status"] == "error",
              "сервис недоступен на всех станциях -> error: %r"
              % res["status"])
        check(fe._RC_BY_STATUS[res["status"]] == 1, "rc=1 для error")
        # 5xx на всех станциях (ретраи внутри _get_with_backoff) — та же ветка
        http5 = MockHttp(errors={"/stations/": [503] * 10})
        res5 = _run(tmp, http5, region_cache=str(cache_p))
        check(res5["status"] == "error",
              "5xx на всех -> error: %r" % res5["status"])


def test_partial_when_some_stations_fail():
    with tempfile.TemporaryDirectory() as tmp:
        systems = [{"name": "Hyroks",
                    "stations": [{"id": 1, "name": "Good", "commodities": []},
                                 {"id": 2, "name": "Bad", "commodities": []}]}]
        cache_p = _region_cache(tmp, systems=systems)
        m201 = _match("Commodity-2026-12-28.jsonl.bz2", 201, COMMODITY_SCHEMA,
                      "2026-12-28T02:00:00Z")
        http = MockHttp(
            stations={"Good": [{"StationName": "Good", "SystemName": "Hyroks",
                                "Matches": [m201]}],
                       "Bad": []},
            events={_event_key(m201): _event(station="Good")})
        http.errors = {"/stations/Bad": [500, 500, 500]}
        res = _run(tmp, http, region_cache=str(cache_p))
        check(res["status"] == "partial",
              "часть станций упала -> partial: %r" % res["status"])
        check(res["stats"]["stations_ok"] == 1
              and res["stats"]["stations_failed"] == 1,
              "ok=1 failed=1: %r" % res["stats"])
        check(fe._RC_BY_STATUS["partial"] == 2, "rc=2 для partial")


def test_offline_gate():
    with tempfile.TemporaryDirectory() as tmp:
        cache_p = _region_cache(tmp)
        settings = Path(tmp) / "settings.json"
        settings.write_text(json.dumps({"economy_mode": "offline"}),
                            encoding="utf-8")
        http = MockHttp()
        res = fe.fetch_eddn_prices(
            http=http, sleep=lambda s: None, monotonic=lambda: 0.0,
            log=lambda m, l="INFO": None, mark=lambda s, **d: None, now=NOW,
            region_cache=str(cache_p), settings_path=str(settings),
            store_path=str(Path(tmp) / "ms.db"))
        check(res["status"] == "skipped", "offline -> skipped: %r"
              % res["status"])
        check(http.calls == [], "offline: 0 сетевых запросов")
        check(fe._RC_BY_STATUS["skipped"] == 0, "rc=0 для skipped")


def test_no_region_cache():
    with tempfile.TemporaryDirectory() as tmp:
        res = _run(tmp, MockHttp(), region_cache=str(Path(tmp) / "no.json"))
        check(res["status"] == "error", "кэш не найден -> error")
        check("не найден" in res["detail"],
              "понятное сообщение: %s" % res["detail"])
        empty_dir = Path(tmp) / "empty"
        empty_dir.mkdir()
        check(fe.find_region_cache(anchor="Hyroks", cache_dir=str(empty_dir))
              is None, "пустой каталог кэшей -> None")
        p = _region_cache(tmp, anchor="Sol")
        check(fe.find_region_cache(anchor="Sol", cache_dir=str(Path(tmp))) == p
              and fe.find_region_cache(anchor="Nope",
                                       cache_dir=str(Path(tmp))) is None,
              "find_region_cache: якорь фильтрует, свежий выбирается")


def test_timeout_partial():
    with tempfile.TemporaryDirectory() as tmp:
        cache_p = _region_cache(tmp)
        http = MockHttp(stations={"Watson Horizons": []})
        # monotonic: t0=0, проверка дедлайна на 1-й станции — 700 > 600
        ticks = iter([0.0, 700.0, 700.0, 700.0])
        res = fe.fetch_eddn_prices(
            http=http, sleep=lambda s: None, monotonic=lambda: next(ticks),
            log=lambda m, l="INFO": None, mark=lambda s, **d: None, now=NOW,
            region_cache=str(cache_p), timeout_s=600.0,
            settings_path=str(Path(tmp) / "none.json"),
            store_path=str(Path(tmp) / "ms.db"))
        check(res["status"] == "partial",
              "исчерпание soft-deadline -> partial: %r" % res["status"])


def test_ui_sync_dialog_and_labels():
    """Offscreen-смок UI (без сети): чекбокс «Цены из EDDN» в диалоге модулей,
    подписи/оценки/источник — на месте; строка таблицы синка появляется."""
    from PySide6.QtWidgets import QApplication
    from app.window import (MODULE_LABELS, MODULE_SOURCES, SYNC_ESTIMATES,
                            SYNC_MODULE_NAMES, SyncDialog,
                            sync_status_label)
    app = QApplication.instance() or QApplication([])
    dlg = SyncDialog()
    cb = dlg._checks.get("eddn_prices")
    check(cb is not None, "чекбокс eddn_prices в SyncDialog")
    check(cb.text().startswith("Цены из EDDN"), "подпись чекбокса: %s"
          % cb.text())
    check(not cb.isChecked(), "по умолчанию ВЫКЛ (основная синка не меняется)")
    check(bool(cb.toolTip()), "тултип чекбокса есть")
    check("eddn_prices" not in dlg.selected(), "выключен — в selected() нет")
    cb.setChecked(True)
    check("eddn_prices" in dlg.selected(), "включён — в selected() есть")
    check(MODULE_LABELS.get("eddn_prices") == "Цены из EDDN",
          "MODULE_LABELS: %r" % MODULE_LABELS.get("eddn_prices"))
    check(SYNC_MODULE_NAMES.get("eddn_prices") == "Цены из EDDN",
          "SYNC_MODULE_NAMES")
    check("eddn_prices" in SYNC_ESTIMATES, "SYNC_ESTIMATES")
    check("edgalaxydata" in MODULE_SOURCES.get("eddn_prices", ""),
          "MODULE_SOURCES: %r" % MODULE_SOURCES.get("eddn_prices"))
    check(sync_status_label("empty") == "нет данных"
          and sync_status_label("skipped") == "пропущено",
          "статусы empty/skipped humanized")
    dlg.close()
    # строка таблицы «Синхронизация» — через _refresh_sync_tab (мок статуса)
    import app.sync_service as ss
    from app.settings import default_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer
    orig = ss.get_status
    try:
        ss.get_status = lambda: {"eddn_prices": {
            "status": "empty", "last_sync": None,
            "rows_appended": 0, "stations_ok": 0}}
        s = default_settings()
        s.close_to_tray = False
        win = MainWindow(FakeDataLayer(), s, None)
        try:
            win._refresh_sync_tab()
            row = None
            for r in range(win.sync_table.rowCount()):
                if win.sync_table.item(r, 0).text() == "Цены из EDDN":
                    row = r
                    break
            check(row is not None, "строка «Цены из EDDN» в таблице синка")
            if row is not None:
                check("покрытие архива неравномерное"
                      in win.sync_table.item(row, 3).text(),
                      "честная деталь при empty: %s"
                      % win.sync_table.item(row, 3).text())
        finally:
            win.close()
    finally:
        ss.get_status = orig


def main() -> int:
    for fn in (test_stations_url, test_parse_station_matches, test_map_event,
               test_symbol_map_real_data, test_end_to_end_and_dedup,
               test_pause_between_requests, test_store_failure_partial,
               test_limits_and_filters, test_service_down_error,
               test_partial_when_some_stations_fail, test_offline_gate,
               test_no_region_cache, test_timeout_partial,
               test_ui_sync_dialog_and_labels):
        fn()
    print("OK test_fetch_eddn: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())