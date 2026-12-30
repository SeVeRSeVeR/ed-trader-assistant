"""Тесты точечного обновления цен маршрута (волна 2B, N4-4/P1):
tools/sync/fetch_route_prices.py + app/refresh_service.py + воркер
sync_service.fetch_route_prices.

ЖИВЫХ ЗАПРОСОВ НЕТ: весь IO — через инъекции (http/sleep/log/mark/spawn) и
временные каталоги; подпроцессы — мок _run_tracked (сеть запрещена).
STATE_FILE подменяется во временный каталог (урок ночи 2026-12-28: в реальный
data/sync_state.json не писать — гонка с внешним писателем).
Запуск: `python -m pytest app/tests/test_refresh_route_prices.py -q` или из
корня `python app/tests/test_refresh_route_prices.py` (run_all.py обнаруживает
файл по маске test_*.py).
"""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "sync"))

import fetch_route_prices as frp  # noqa: E402

from app import cache_db, refresh_service as rs, sync_service  # noqa: E402
from app.chain_engine import ChainConfig, build_chains  # noqa: E402

NOW = datetime(2026, 12, 28, 6, 0, 0, tzinfo=timezone.utc)
OLD_ISO = "2026-12-24T06:00:00Z"       # ровно 96 ч до NOW
REFRESHED_ISO = "2026-12-28T05:30:00Z"  # 0.5 ч до NOW


# ------------------------------------------------------- фикстуры/моки скрипта

def _record(mid, buy=100, sell=190, station="Station A", system="Alpha",
            updated=REFRESHED_ISO, market=None):
    if market is None:
        market = [{"commodity": "gold", "name": "Gold", "category": "Metals",
                   "buy_price": buy, "sell_price": sell,
                   "demand": 100, "supply": 50}]
    return {"record": {"market_id": mid, "name": station,
                       "system_name": system, "type": "Outpost",
                       "large_pads": True, "medium_pads": False,
                       "small_pads": True, "market_updated_at": updated,
                       "system_x": 0.0, "system_y": 0.0, "system_z": 0.0,
                       "system_id64": 111,
                       "prohibited_commodities": ["Leather"],
                       "market": market}}


class ScriptHttp:
    """Мок http для скрипта: (status, body_bytes); calls/sleeps — счётчики."""

    def __init__(self, records=None, codes=None):
        self.records = records or {}   # mid -> record
        self.codes = codes or {}       # mid -> status (перебивает records)
        self.calls = []
        self.sleeps = []

    def __call__(self, url, timeout=None, method="GET", data=None):
        self.calls.append(url)
        mid = int(url.rsplit("/", 1)[-1])
        if mid in self.codes:
            return self.codes[mid], b"{}"
        if mid in self.records:
            return 200, json.dumps(self.records[mid]).encode("utf-8")
        return 404, b"{}"

    def run(self, ids, **kw):
        return frp.run(ids, http=self, sleep=self.sleeps.append,
                       log=lambda m: None, sym_map={"gold": "gold"},
                       now_iso=lambda: REFRESHED_ISO, **kw)


def _slice(mid, buy=100, sell=250, updated=REFRESHED_ISO):
    """Срез станции схемы region_cache (как output fetch_route_prices)."""
    return {"id": mid, "name": "Station %s" % mid, "system_name": "?",
            "type": "Outpost",
            "landing_pads": {"large": True, "medium": False, "small": True},
            "market_update_time": updated, "data_date": updated,
            "prohibited_commodities": ["Leather"],
            "source": "spansh_station",
            "commodities": [{"symbol": "gold", "name": "Gold",
                             "category": "Metals", "buy_price": buy,
                             "sell_price": sell, "demand": 100, "supply": 50}]}


def _region_cache():
    """Region-кэш: 2 системы (Alpha 0,0,0 / Beta 10,0,0), по 1 станции;
    Gold: A покупает 100 / продаёт 190, B покупает 50 / продаёт 250."""

    def _st(mid, buy, sell):
        # DEF-024 (контракт 04 §2, санкция п.7): buy-строкам supply=1000 —
        # утверждения теста оперируют data_age_h и от объёма не зависят
        return {"id": mid, "name": "Station %d" % mid, "type": "Outpost",
                "landing_pads": {"large": True, "medium": False,
                                 "small": True},
                "market_update_time": OLD_ISO, "data_date": OLD_ISO,
                "source": "edsm",
                "commodities": [{"symbol": "gold", "name": "Gold",
                                 "category": "Metals", "buy_price": buy,
                                 "sell_price": sell, "demand": 0,
                                 "supply": (1000 if buy > 0 else 0)}]}

    return {
        "meta": {"source": "test", "anchor": "Alpha", "radius_ly": 30.0,
                 "generated_at": OLD_ISO, "systems_total": 2},
        "anchor": {"name": "Alpha"},
        "systems": [
            {"name": "Alpha", "id64": 111,
             "coords": {"x": 0.0, "y": 0.0, "z": 0.0}, "distance_ly": 0.0,
             "fetched_at": OLD_ISO, "stations": [_st(100, 100, 190)]},
            {"name": "Beta", "id64": 222,
             "coords": {"x": 10.0, "y": 0.0, "z": 0.0}, "distance_ly": 10.0,
             "fetched_at": OLD_ISO, "stations": [_st(200, 50, 250)]},
        ],
    }


def _cfg():
    return ChainConfig(anchor_station_id=100, n_legs=2, closed=True,
                       cargo_max_t=30.0, capital_cr=1_000_000)


def _ok_worker_result():
    return {"status": "ok",
            "result": {"status": "ok", "detail": "обновлено 2 из 2 рынков",
                       "markets": {"100": _slice(100), "200": _slice(200)},
                       "errors": {},
                       "meta": {"source": "spansh_station", "requested": 2,
                                "ok": 2, "fetched_at": REFRESHED_ISO}},
            "detail": "", "duration_s": 0.1}


class _TmpSync:
    """Изоляция sync_service: ROOT/STATE_FILE во временный каталог (образец
    _isolated_sync в test_ui_economy_modes.py — в реальный sync_state не пишем)."""

    def __init__(self, td):
        self.td = td
        self._orig = (sync_service.ROOT, sync_service.STATE_FILE)

    def __enter__(self):
        sync_service.ROOT = Path(self.td)
        sync_service.STATE_FILE = Path(self.td) / "sync_state.json"
        return self

    def __exit__(self, *exc):
        sync_service.ROOT, sync_service.STATE_FILE = self._orig
        return False


def _seed_region_cache(td, cache=None):
    """Файл region-кэша на диске в <td>/data/economy (корень sync_service
    подменён) — путь и имя как у sync_service.region_cache_path."""
    econ = Path(td) / "data" / "economy"
    econ.mkdir(parents=True, exist_ok=True)
    path = sync_service.region_cache_path("Alpha", 30.0)
    path.write_text(json.dumps(cache or _region_cache(), ensure_ascii=False),
                    encoding="utf-8")
    return path


# ------------------------------------------------------------------ скрипт

def test_script_cap_over_10():
    """>10 MarketID — честная ошибка exit 1, сеть НЕ трогается."""
    h = ScriptHttp()
    ids_raw = ",".join(str(100000 + i) for i in range(11))
    rc = frp.main(["--market-ids", ids_raw], http=h, sleep=lambda s: None,
                  log=lambda m: None, mark=lambda *a, **k: None)
    assert rc == 1, rc
    assert h.calls == []


def test_script_ok_pacing_and_slice():
    """Happy path: срезы с commodities/timestamp, pacing >= 2 с между запросами."""
    h = ScriptHttp(records={100: _record(100),
                            200: _record(200, station="Station B",
                                         system="Beta")})
    res = h.run([100, 200])
    assert res["status"] == "ok" and res["meta"]["ok"] == 2
    assert set(res["markets"]) == {"100", "200"}
    sl = res["markets"]["100"]
    assert sl["id"] == 100 and sl["system_name"] == "Alpha"
    assert sl["commodities"][0]["symbol"] == "gold"
    assert sl["commodities"][0]["buy_price"] == 100
    assert sl["data_date"] == REFRESHED_ISO
    assert sl["prohibited_commodities"] == ["Leather"]
    # _Pacer: пауза PAUSE_S (>=2 с) только МЕЖДУ запросами (2 запроса -> 1 пауза)
    assert len(h.calls) == 2 and len(h.sleeps) == 1 and h.sleeps[0] >= 2.0
    assert h.calls[0].endswith("/api/station/100")
    assert h.calls[1].endswith("/api/station/200")


def test_script_partial_on_404():
    """404 по одной станции — partial (exit 2), ошибка зафиксирована честно."""
    h = ScriptHttp(records={100: _record(100)}, codes={200: 404})
    res = h.run([100, 200])
    assert res["status"] == "partial"
    assert "100" in res["markets"] and "200" in res["errors"]
    rc = frp.main(["--market-ids", "100,200"], http=h, sleep=lambda s: None,
                  log=lambda m: None, mark=lambda *a, **k: None)
    assert rc == 2, rc


def test_script_all_fail_is_error():
    h = ScriptHttp(codes={100: 404, 200: 404})
    res = h.run([100, 200])
    assert res["status"] == "error" and not res["markets"]
    assert res["meta"]["requested"] == 2 and res["meta"]["ok"] == 0


def test_script_parse_dedup_and_junk():
    ids, errors = frp.parse_market_ids("100, 100, x, 200, -5")
    assert ids == [100, 200]
    assert errors  # мусорные токены зафиксированы, не молча отброшены


# ------------------------------------------------------- refresh_service юнит

def test_collect_route_market_ids():
    legs = [SimpleNamespace(station_id=100), {"station_id": "200"},
            SimpleNamespace(station_id=100),        # дедуп
            SimpleNamespace(station_id=None),       # мусор
            SimpleNamespace(station_id=0),
            SimpleNamespace(station_id="x")]
    assert rs.collect_route_market_ids(legs) == [100, 200]
    assert rs.collect_route_market_ids([]) == []
    assert rs.collect_route_market_ids(None) == []


def test_plate_text():
    t = rs.plate_text(3, 5, "2026-12-28T06:00:00Z", 12.0)
    assert t == ("Цены лег обновлены: 3 из 5 рынков "
                 "(Spansh, 2026-12-28T06:00:00Z); остальные — из базы "
                 "(возраст до 12 ч)")
    assert "возраст неизвестен" in rs.plate_text(3, 5, None, None)


def test_merge_market_slices_region_only():
    """Слияние — в station-записи region-кэша; исходник не мутируется;
    system-level fetched_at НЕ трогается."""
    cache = _region_cache()
    new_cache, k = rs.merge_market_slices(
        cache, {100: _slice(100), 200: _slice(200)},
        refreshed_at=REFRESHED_ISO)
    assert k == 2
    st_a = new_cache["systems"][0]["stations"][0]
    st_b = new_cache["systems"][1]["stations"][0]
    assert st_a["commodities"][0]["sell_price"] == 250
    assert st_a["data_date"] == REFRESHED_ISO
    assert st_a["route_refreshed_at"] == REFRESHED_ISO
    assert st_a["source"] == rs.SOURCE_MARKER
    assert st_b["route_refreshed_at"] == REFRESHED_ISO
    # system-level fetched_at — НЕ тронут (иначе ложная свежесть системы)
    assert new_cache["systems"][0]["fetched_at"] == OLD_ISO
    assert new_cache["meta"]["route_refreshed_at"] == REFRESHED_ISO
    # исходный кэш не мутирован
    assert cache["systems"][0]["stations"][0]["data_date"] == OLD_ISO
    assert cache["systems"][0]["stations"][0]["commodities"][0]["sell_price"] == 190
    assert "route_refreshed_at" not in cache["meta"]
    # несуществующий MarketID — честно 0, кэш не меняется структурно
    _, k2 = rs.merge_market_slices(cache, {999: _slice(999)})
    assert k2 == 0


def test_max_other_age_h():
    cache = _region_cache()
    age = rs.max_other_age_h(cache, {100}, NOW)
    assert age is not None and abs(age - 96.0) < 0.01
    assert rs.max_other_age_h(cache, {100, 200}, NOW) is None


# -------------------------------------------------- воркер sync_service (моки)

def test_worker_offline_zero_subprocess():
    """offline — 0 запусков подпроцессов при ЛЮБОМ состоянии."""
    def boom(*a, **k):
        raise AssertionError("offline: подпроцесс запущен")
    orig = sync_service._run_tracked
    sync_service._run_tracked = boom
    try:
        res = sync_service.fetch_route_prices([100], economy_mode="offline")
        assert res["status"] == "offline"
        assert res["result"] is None
    finally:
        sync_service._run_tracked = orig


def test_worker_cap_and_invalid_ids():
    calls = []
    def fake_run_tracked(cmd, timeout):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="{}", stderr="")
    orig = sync_service._run_tracked
    sync_service._run_tracked = fake_run_tracked
    try:
        r1 = sync_service.fetch_route_prices([100000 + i for i in range(11)])
        assert r1["status"] == "error" and calls == []   # кап: без спавна
        r2 = sync_service.fetch_route_prices(["x", None, 0])
        assert r2["status"] == "error" and calls == []   # мусор: без спавна
    finally:
        sync_service._run_tracked = orig


def test_worker_unlock_in_finally():
    """Разблокировка в finally: после ошибки запуска флаг освобождён —
    следующий вызов снова спавнит (висящих блокировок нет)."""
    calls = []

    def fake_run_tracked(cmd, timeout):
        calls.append(cmd)
        raise OSError("boom")

    orig = sync_service._run_tracked
    sync_service._run_tracked = fake_run_tracked
    try:
        r1 = sync_service.fetch_route_prices([100])
        r2 = sync_service.fetch_route_prices([100])
        assert r1["status"] == "error" and r2["status"] == "error"
        assert len(calls) == 2, "флаг не освобождён в finally"
    finally:
        sync_service._run_tracked = orig


# ------------------------------------------------- perform_route_refresh e2e

def test_perform_offline_and_no_markets():
    def boom(*a, **k):
        raise AssertionError("spawn не должен вызываться")
    res = rs.perform_route_refresh(
        "Alpha", 30.0, [SimpleNamespace(station_id=100)],
        economy_mode="offline", spawn=boom)
    assert res["status"] == "offline" and res["plate"] is None
    res = rs.perform_route_refresh(
        "Alpha", 30.0, [SimpleNamespace(station_id=None)],
        economy_mode="hybrid", spawn=boom)
    assert res["status"] == "no_markets"


def test_perform_cap_error_no_spawn():
    calls = []
    def spawn(ids, timeout_s=None, economy_mode=None):
        calls.append(ids)
        return _ok_worker_result()
    legs = [SimpleNamespace(station_id=100000 + i) for i in range(11)]
    res = rs.perform_route_refresh("Alpha", 30.0, legs,
                                   economy_mode="hybrid", spawn=spawn)
    assert res["status"] == "error" and calls == []


def test_perform_end_to_end_merge_and_chains():
    """E2E (моки): спавн -> слияние В region-файл (fast_* не тронуты) ->
    пересчёт цепочек (data_age_h снизился) -> плашка. Сеть запрещена."""
    orig_up = cache_db.upsert_fast_prices

    def boom_fast(*a, **k):
        raise AssertionError("fast_* не должен писаться при refresh")

    cache_db.upsert_fast_prices = boom_fast
    try:
        with tempfile.TemporaryDirectory() as td:
            with _TmpSync(td):
                path = _seed_region_cache(td)
                files_before = set(p.name for p in path.parent.iterdir())
                before = build_chains(_region_cache(), _cfg(), NOW)
                assert before and before[0].legs[0].data_age_h > 90.0
                spawn_calls = []

                def spawn(ids, timeout_s=None, economy_mode=None):
                    spawn_calls.append((list(ids), economy_mode))
                    return _ok_worker_result()

                legs = [SimpleNamespace(station_id=100),
                        SimpleNamespace(station_id=200)]
                res = rs.perform_route_refresh("Alpha", 30.0, legs,
                                               economy_mode="hybrid",
                                               cfg=_cfg(), spawn=spawn,
                                               now=NOW)
                assert res["status"] == "ok", res
                assert res["markets_ok"] == 2 and res["markets_total"] == 2
                assert spawn_calls == [([100, 200], "hybrid")]
                assert res["plate"] and "2 из 2 рынков" in res["plate"]
                assert REFRESHED_ISO in res["plate"]
                # пересчёт цепочек: возраст лег снизился (96 ч -> 0.5 ч)
                assert res["chains"] is not None
                new_age = res["chains"][0].legs[0].data_age_h
                assert new_age < before[0].legs[0].data_age_h
                assert new_age < 1.0
                # на диске: region-файл слит, system fetched_at НЕ тронут,
                # в каталоге кэшей новых файлов нет (fast_* не тронуты)
                on_disk = json.loads(path.read_text(encoding="utf-8"))
                assert on_disk["systems"][0]["stations"][0]["route_refreshed_at"] \
                    == REFRESHED_ISO
                assert on_disk["systems"][0]["fetched_at"] == OLD_ISO
                assert on_disk["systems"][1]["stations"][0]["data_date"] \
                    == REFRESHED_ISO
                assert set(p.name for p in path.parent.iterdir()) == files_before
    finally:
        cache_db.upsert_fast_prices = orig_up


def test_perform_mode_change_discarded():
    """Смена режима во время выполнения -> результат отброшен, кэш НЕ записан."""
    with tempfile.TemporaryDirectory() as td:
        with _TmpSync(td):
            path = _seed_region_cache(td)
            before_bytes = path.read_bytes()
            spawn_calls = []

            def spawn(ids, timeout_s=None, economy_mode=None):
                spawn_calls.append(list(ids))
                return _ok_worker_result()

            res = rs.perform_route_refresh(
                "Alpha", 30.0,
                [SimpleNamespace(station_id=100), SimpleNamespace(station_id=200)],
                economy_mode="hybrid", get_mode=lambda: "offline",
                spawn=spawn, now=NOW)
            assert res["status"] == "discarded", res
            assert spawn_calls == [[100, 200]]   # запуск состоялся — результат отброшен
            assert path.read_bytes() == before_bytes
            # тот же режим — проверка проходит, слияние происходит
            def spawn_one(ids, timeout_s=None, economy_mode=None):
                r = _ok_worker_result()
                r["result"]["markets"] = {"100": _slice(100)}
                r["result"]["meta"]["ok"] = 1
                return r

            res2 = rs.perform_route_refresh(
                "Alpha", 30.0,
                [SimpleNamespace(station_id=100)],
                economy_mode="hybrid", get_mode=lambda: "hybrid",
                spawn=spawn_one, now=NOW)
            assert res2["status"] in ("ok", "partial"), res2
            assert res2["markets_ok"] == 1
            assert "1 из 1 рынков" in res2["plate"]
            assert path.read_bytes() != before_bytes


def test_perform_spawn_exception_is_error():
    """Исключение spawn (подпроцесс не запустился) -> status error, без записи."""
    with tempfile.TemporaryDirectory() as td:
        with _TmpSync(td):
            path = _seed_region_cache(td)
            before_bytes = path.read_bytes()

            def boom(ids, timeout_s=None, economy_mode=None):
                raise OSError("интерпретатор недоступен")

            res = rs.perform_route_refresh(
                "Alpha", 30.0, [SimpleNamespace(station_id=100)],
                economy_mode="hybrid", spawn=boom, now=NOW)
            assert res["status"] == "error"
            assert path.read_bytes() == before_bytes


# ------------------------------------------------------------------- запуск

def main():
    tests = [(k, v) for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    failed = []
    for name, fn in tests:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            failed.append(name)
            print("FAIL %s: %s" % (name, exc))
        else:
            print("PASS %s" % name)
    if failed:
        print("RESULT: FAIL — %d из %d: %s" % (len(failed), len(tests),
                                               ", ".join(failed)))
        return 1
    print("RESULT: OK — %d tests" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())