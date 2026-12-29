"""Тесты задачи 2B этапа 02: логика режимов экономики в UI (вердикт §1.5/§1.7).

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_ui_economy_modes.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen и временные ED_TRADER_USER_DATA/
ED_JOURNAL_DIR до импорта PySide6/app — изоляция как у run_all.py).

Покрытие (ЗАДАЧА 2B, п. H):
  1. персистентность economy_mode/quick_check_count/quick_check_ttl_min/
     player_market_id; смена режима НЕ сбрасывает корабль/трюм/капитал/позицию;
  2. offline-режим: 0 сетевых подпроцессов при ЛЮБОМ состоянии кэша +
     честное пустое состояние с мостом к ручному синку (N-12);
  3. hybrid: поиск НЕ запускает автоматически fetch_region.py (инвариант 2),
     зонд покрытия пропускается (N-10);
  4. возраст по ЧЕСТНОМУ price_ts: цена с market_update_time 2025 г.
     отсекается фильтром возраста; сегодняшний fetched_at НЕ делает её свежей;
  5. ошибка API -> fallback-плашка точного текста §1.7 п.1 + кнопка поиска
     НЕ остаётся disabled (инвариант 6), без голых traceback;
  6. смена трюма пересчитывает прибыль ЛОКАЛЬНО (0 сетевых вызовов),
     прибыль пропорциональна ограничению;
  7. контрабанда: лега с товаром из prohibited_json станции ПРОДАЖИ
     отсекается по умолчанию; список неизвестен (None) — лега остаётся
     с пометкой «контрабанда неизвестна» (§1.6 п.2);
  8. приёмочный скан: app/quick_check.py без http-импортов (арбитраж A);
     режим виден в интерфейсе поиска; строка fast_economy на вкладке
     «Синхронизация» (§1.5 п.3).

Сеть — ТОЛЬКО моки (подпроцессы/HTTP не запускаются).
"""
import json
import os
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATION_TMP = tempfile.mkdtemp(prefix="ed_eco_modes_")
os.environ.setdefault("ED_TRADER_USER_DATA", _ISOLATION_TMP)
_JDIR = Path(_ISOLATION_TMP) / "empty_journal"
_JDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ED_JOURNAL_DIR", str(_JDIR))

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def wait_until(cond, timeout=10.0):
    from PySide6.QtWidgets import QApplication
    t0 = time.time()
    while not cond() and time.time() - t0 < timeout:
        QApplication.processEvents()
        time.sleep(0.01)
    return cond()


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _settings(**over):
    from app.settings import default_settings
    s = default_settings()
    for k, v in over.items():
        setattr(s, k, v)
    return s


# Зонд покрытия радиуса — глобально БЕЗ сети (как в test_ui_region_chains)
from app import sync_service as _ss  # noqa: E402

_ss.sphere_systems = lambda anchor, radius_ly, **kw: []


class _CountingSubprocess:
    """Модуль-заглушка sync_service.subprocess: любой вызов = networks call.
    raise — чтобы случайный сетевой запуск упал громко, а не тихо."""
    PIPE = -1
    STDOUT = -1

    def __init__(self, counter):
        self._counter = counter

    def run(self, *a, **k):
        self._counter.append(("run", a[:2]))
        raise AssertionError("сетевой подпроцесс вызван: %s" % (a[:2],))

    def Popen(self, *a, **k):
        self._counter.append(("Popen", a[:2]))
        raise AssertionError("Popen вызван: %s" % (a[:2],))


def _isolated_sync(td):
    """Подмена ROOT/STATE_FILE/subprocess на временные (прецедент
    test_ui_region_chains). Возвращает (counter, restore_fn)."""
    calls = []
    orig = (sync_service.ROOT, sync_service.STATE_FILE, sync_service.subprocess)
    sync_service.ROOT = Path(td)
    sync_service.STATE_FILE = Path(td) / "sync_state.json"
    sync_service.subprocess = _CountingSubprocess(calls)

    def restore():
        sync_service.ROOT, sync_service.STATE_FILE, sync_service.subprocess = orig
    return calls, restore


from app import sync_service  # noqa: E402  (тот же модуль, что _ss)


# ---------------------------------------------------------------- 1. режимы


def test_mode_persistence(bridge):
    """§1.1: переключатель персистентен; смена режима НЕ сбрасывает
    корабль/трюм/капитал/позицию игрока."""
    from app.settings import load_settings, save_settings
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "settings.json"
        s = _settings(economy_mode="offline", ship_name="Adder",
                      capital_cr=555_000, cargo_capacity_t=24.0,
                      player_system="Sol", player_market_id=128981216,
                      quick_check_count=7, quick_check_ttl_min=60)
        save_settings(s, path)
        s2, warns = load_settings(path)
        check(s2.economy_mode == "offline" and s2.quick_check_count == 7
              and s2.quick_check_ttl_min == 60
              and s2.player_market_id == 128981216,
              "economy-ключи персистентны в settings.json: %r" % (warns,))
        check(not warns, "валидный файл грузится без warnings: %s" % warns)

        win = MainWindow(FakeDataLayer(), s2, bridge)
        try:
            check(win.set_economy_combo.currentData() == "offline",
                  "комбо показывает режим из settings: %s"
                  % win.set_economy_combo.currentData())
            check("Только сохранённые данные" in win.economy_mode_label.text(),
                  "режим виден в интерфейсе поиска: %s"
                  % win.economy_mode_label.text())
            check("128981216" in win.player_market_label.text(),
                  "player_market_id в метке: %s" % win.player_market_label.text())
            # Смена режима комбо -> сохранение economy-полей; остальное НЕ трогается
            import app.window as wm
            recorded = {}
            orig_save = wm.save_settings

            def fake_save(st, pth=None):
                recorded.update(
                    economy_mode=st.economy_mode,
                    quick_check_count=st.quick_check_count,
                    quick_check_ttl_min=st.quick_check_ttl_min,
                    ship_name=st.ship_name, capital_cr=st.capital_cr,
                    cargo_capacity_t=st.cargo_capacity_t,
                    player_system=st.player_system,
                    player_market_id=st.player_market_id)
            wm.save_settings = fake_save
            try:
                idx = win.set_economy_combo.findData("hybrid")
                win.set_economy_combo.setCurrentIndex(idx)
            finally:
                wm.save_settings = orig_save
            check(recorded.get("economy_mode") == "hybrid",
                  "смена комбо сохранила режим: %s" % recorded)
            check(recorded.get("ship_name") == "Adder"
                  and recorded.get("capital_cr") == 555_000
                  and recorded.get("cargo_capacity_t") == 24.0
                  and recorded.get("player_system") == "Sol"
                  and recorded.get("player_market_id") == 128981216,
                  "смена режима НЕ сбросила корабль/трюм/капитал/позицию: %s"
                  % recorded)
            check(win._settings.ship_name == "Adder"
                  and win._settings.capital_cr == 555_000,
                  "settings в памяти не сброшен сменой режима")
            check("Быстрый: поиск" in win.economy_mode_label.text(),
                  "метка режима обновилась: %s" % win.economy_mode_label.text())
        finally:
            win.close()


# ------------------------------------------------------------- 2. offline


def test_offline_zero_subprocess(bridge):
    """§1.5 offline: 0 сетевых подпроцессов при ЛЮБОМ состоянии кэша;
    честное пустое состояние + мост к ручному синку (N-12)."""
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        orig_fetch = sync_service.fetch_region_data
        sync_service.fetch_region_data = lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("offline: fetch_region_data вызван"))
        try:
            s = _settings(economy_mode="offline", player_market_id=128981216)
            win = MainWindow(FakeDataLayer(), s, bridge)
            try:
                win.show()
                check(wait_until(lambda: not win._search_running),
                      "первичный поиск v1 завершился")
                win.run_region_search()
                # R1-P2-1 (ревью 05): чтение кэша — в воркере; _region_running
                # поднят синхронно, wait_until ловит завершение обработчика
                check(wait_until(lambda: not win._region_running),
                      "offline-поиск завершился (чтение кэша — в воркере)")
                check(not calls, "offline: 0 сетевых подпроцессов: %s" % calls)
                check(win.states.currentWidget() is win._empty_page,
                      "offline без кэша -> честное пустое состояние")
                check("Нет сохранённых данных" in win._empty_label.text(),
                      "текст предлагает синк: %s"
                      % win._empty_label.text()[:120])
                check(win._empty_sync_btn.isEnabled()
                      and "Синхронизировать регион" in win._empty_sync_btn.text(),
                      "мост к ручному синку на месте")
                check(win.region_search_btn.isEnabled()
                      and not win._region_running,
                      "кнопка поиска НЕ зависла disabled (инвариант 6)")
            finally:
                win.close()
        finally:
            sync_service.fetch_region_data = orig_fetch
            restore()


def test_offline_uses_disk_cache(bridge):
    """offline с сохранённым регион-кэшем: результаты из ДИСКА, сети 0."""
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        try:
            # региональный кэш «Sol r=30» на диске (схема fetch_region)
            date = _now_iso()
            cache = {
                "meta": {"anchor": "Sol", "radius_ly": 30.0,
                         "generated_at": date, "source": "edsm",
                         "stats": {"systems_total": 2, "systems_ok": 2}},
                "anchor": {"name": "Sol",
                           "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                           "distance_ly": 0.0},
                "systems": [
                    {"name": "Sol", "id64": None,
                     "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                     "distance_ly": 0.0,
                     "stations": [{"id": 1, "name": "Abraham Station",
                                   "type": "Orbis",
                                   "landing_pads": {"large": True,
                                                    "medium": True,
                                                    "small": True},
                                   "market_update_time": date,
                                   "data_date": date,
                                   "commodities": [
                                       {"symbol": "platinum",
                                        "name": "Platinum",
                                        "category": "metals",
                                        "buy_price": 30000, "sell_price": 0,
                                        "demand": 0, "supply": 500},
                                       {"symbol": "silver", "name": "Silver",
                                        "category": "metals",
                                        "buy_price": 10000, "sell_price": 12500,
                                        "demand": 0, "supply": 900}]}]},
                    {"name": "Alpha Centauri", "id64": None,
                     "coords": {"x": 4.4, "y": 0.0, "z": 0.0},
                     "distance_ly": 4.4,
                     "stations": [{"id": 2, "name": "Daedalus",
                                   "type": "Coriolis",
                                   "landing_pads": {"large": True,
                                                    "medium": True,
                                                    "small": True},
                                   "market_update_time": date,
                                   "data_date": date,
                                   "commodities": [
                                       {"symbol": "platinum",
                                        "name": "Platinum",
                                        "category": "metals",
                                        "buy_price": 0, "sell_price": 40000,
                                        "demand": 300, "supply": 0},
                                       {"symbol": "silver", "name": "Silver",
                                        "category": "metals",
                                        "buy_price": 10500, "sell_price": 0,
                                        "demand": 0, "supply": 700}]}]},
                ]}
            db = Path(td) / "data" / "local_cache.db"
            db.parent.mkdir(parents=True, exist_ok=True)
            # sync_service.load_region_cache_any читает кэш региона с диска
            p = sync_service.region_cache_path("Sol", 30.0)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(cache), encoding="utf-8")
            s = _settings(economy_mode="offline", player_market_id=128981216)
            win = MainWindow(FakeDataLayer(), s, bridge)
            try:
                win.show()
                check(wait_until(lambda: not win._search_running),
                      "первичный поиск v1 завершился")
                win.run_region_search()
                check(wait_until(lambda: not win._region_running
                                 and win.states.currentWidget()
                                 is win._region_results_page, timeout=15),
                      "offline-поиск по дисковому кэшу отрендерил результаты")
                check(not calls, "offline: 0 сетевых подпроцессов: %s" % calls)
                check(len(win._region_offers) > 0,
                      "контракты из сохранённых данных: %d"
                      % len(win._region_offers))
                check("сохранённые данные" in win.region_note_label.text().lower()
                      or win.region_note_label.isVisible(),
                      "возраст данных показан (метка): %s"
                      % win.region_note_label.text()[:120])
                check(win.region_search_btn.isEnabled(),
                      "кнопка восстановлена")
            finally:
                win.close()
        finally:
            restore()


# -------------------------------------------------------------- 3. hybrid


def test_hybrid_no_auto_fetch_region(bridge):
    """Инвариант 2: в hybrid клик поиска НЕ запускает fetch_region.py
    автоматически; зонд покрытия пропускается (N-10)."""
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    sphere_calls = []
    _ss.sphere_systems = lambda anchor, radius_ly, **kw: (
        sphere_calls.append((anchor, radius_ly)), [])[1]
    orig_fetch = sync_service.fetch_region_data
    orig_fe = sync_service.fetch_economy_fast
    fetch_calls = []
    sync_service.fetch_region_data = lambda *a, **k: (
        fetch_calls.append(a),
        (_ for _ in ()).throw(AssertionError(
            "hybrid: fetch_region_data вызван автоматически")))[1]
    sync_service.fetch_economy_fast = lambda *a, **k: {
        "status": "error", "detail": "мок: сервер не ответил",
        "result": None, "duration_s": 0.0}
    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        try:
            s = _settings(economy_mode="hybrid", player_market_id=128981216)
            win = MainWindow(FakeDataLayer(), s, bridge)
            try:
                win.show()
                check(wait_until(lambda: not win._search_running),
                      "первичный поиск v1 завершился")
                win.run_region_search()
                check(wait_until(
                    lambda: not win._region_running
                    and not win._quick_running, timeout=15),
                    "hybrid-поиск (фазы 0+1) завершился")
                check(not fetch_calls,
                      "hybrid: fetch_region_data НЕ вызван (инвариант 2)")
                check(not calls, "hybrid без локальных данных: 0 подпроцессов "
                                 "(мок fetch_economy_fast): %s" % calls)
                check(not sphere_calls,
                      "hybrid: зонд покрытия НЕ запускался (N-10): %s"
                      % sphere_calls)
                check(win.region_search_btn.isEnabled()
                      and not win._region_running,
                      "кнопка не зависла disabled (инвариант 6)")
            finally:
                win.close()
        finally:
            sync_service.fetch_region_data = orig_fetch
            sync_service.fetch_economy_fast = orig_fe
            restore()


# --------------------------------------------------- 4. возраст price_ts


def test_price_ts_age_filter():
    """Инвариант 4: возраст — по ЧЕСТНОМУ price_ts (время рынка в источнике),
    НИКОГДА по fetched_at. Цена с market_update_time 2025 г. отсекается
    фильтром возраста; сегодняшний fetched_at её НЕ делает свежей."""
    from app import cache_db, quick_check

    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "fast.db"
        old = [{
            "name": "Old Sys", "id64": 1, "x": 0.0, "y": 0.0, "z": 0.0,
            "stations": [{
                "id": 11, "name": "Old Port", "type": "Orbis",
                "landing_pads": {"large": True, "medium": True, "small": True},
                "market_update_time": "2025-01-01T00:00:00Z",
                "data_date": None, "prohibited_commodities": [],
                "source": "spansh_station",
                "commodities": [{"symbol": "gold", "name": "Gold",
                                 "category": "metals", "buy_price": 100,
                                 "sell_price": 200, "demand": 10,
                                 "supply": 10}]}]}]
        cache_db.upsert_fast_prices(db, old, source="spansh_station")
        rows = cache_db.query_fast_prices(db, max_age_h=24)
        check(len(rows) == 0,
              "price_ts 2025 отсекается фильтром возраста (24 ч): %d" % len(rows))
        rows_all = cache_db.query_fast_prices(db)
        check(len(rows_all) == 1 and rows_all[0].get("fetched_at"),
              "данные есть, fetched_at = сегодня (скачивание свежее)")
        age_h = cache_db.fast_market_age_hours(db, "Old Sys", "Old Port")
        check(age_h is not None and age_h > 24 * 300,
              "возраст по price_ts >> 24 ч (НЕ по fetched_at): %s" % age_h)
        cache = quick_check.load_fast_region_cache("Old Sys", max_age_h=24,
                                                   db=db)
        check(cache is None,
              "нормализатор с max_age_h=24 станции с 2025 ценой не отдаёт: %s"
              % cache)
        cache_all = quick_check.load_fast_region_cache("Old Sys",
                                                       max_age_h=None, db=db)
        check(cache_all is not None
              and cache_all["systems"][0]["stations"][0]["commodities"],
              "без фильтра возраста станция доступна (помечается, не скрывается)")
        max_age, unknown = quick_check.fast_overall_age_h(db)
        check(max_age is not None and max_age > 24 and unknown == 0,
              "общий возраст по price_ts: %s" % max_age)
        # свежая станция проходит фильтр 24 ч
        fresh = [{
            "name": "Fresh Sys", "id64": 2, "x": 1.0, "y": 1.0, "z": 1.0,
            "stations": [{
                "id": 22, "name": "Fresh Port", "type": "Orbis",
                "landing_pads": {"large": True, "medium": True, "small": True},
                "market_update_time": _now_iso(), "data_date": None,
                "prohibited_commodities": ["Slaves"],
                "source": "spansh_station",
                "commodities": [{"symbol": "gold", "name": "Gold",
                                 "category": "metals", "buy_price": 100,
                                 "sell_price": 200, "demand": 10,
                                 "supply": 10}]}]}]
        cache_db.upsert_fast_prices(db, fresh, source="spansh_station")
        cache24 = quick_check.load_fast_region_cache("Fresh Sys",
                                                     max_age_h=24, db=db)
        check(cache24 is not None
              and cache24["systems"][0]["stations"][0]["name"] == "Fresh Port",
              "свежая станция проходит фильтр 24 ч")
        check(cache24["systems"][0]["stations"][0]["prohibited_commodities"]
              == ["Slaves"],
              "prohibited_json станции прочитан (spansh-источник)")


# ------------------------------------------------- 5. fallback-плашка


def _seed_fast_cache(td, systems, fetched_age_h=2.0):
    """Сид fast_* с ДАВНИМ fetched_at (> TTL quick_check_ttl_min по умолчанию
    30 мин): TTL-шлюз FIX-1 считает данные устаревшими -> онлайн-фаза
    выполняется. Возраст по price_ts (рынок) при этом свежий — фазa 0
    рендерит данные, а фильтр возраста их не отсекает."""
    from app import cache_db
    db = sync_service.local_cache_db_path()
    db.parent.mkdir(parents=True, exist_ok=True)
    fetched_at = (datetime.now(timezone.utc)
                  - timedelta(hours=fetched_age_h)).strftime(
                      "%Y-%m-%dT%H:%M:%SZ")
    cache_db.upsert_fast_prices(db, systems, fetched_at=fetched_at,
                                source="spansh_station")
    return db


def _two_system_fast(seed_date):
    """Системы в форме срезов verify.stations (fetch_economy_fast):
    x/y/z — НА СРЕЗЕ СТАНЦИИ (координаты системы; upsert_fast_prices читает
    именно их — cache_db §1.4)."""
    return [{
        "name": "Sol", "id64": 100, "x": 0.0, "y": 0.0, "z": 0.0,
        "stations": [{
            "id": 1, "name": "Abraham Station", "type": "Orbis",
            "landing_pads": {"large": True, "medium": True, "small": True},
            "market_update_time": seed_date, "data_date": seed_date,
            "prohibited_commodities": [], "source": "spansh_station",
            "x": 0.0, "y": 0.0, "z": 0.0,
            "commodities": [
                {"symbol": "platinum", "name": "Platinum",
                 "category": "metals", "buy_price": 30000, "sell_price": 0,
                 "demand": 0, "supply": 500},
                {"symbol": "silver", "name": "Silver", "category": "metals",
                 "buy_price": 10000, "sell_price": 12500, "demand": 0,
                 "supply": 900}]}]},
        {"name": "Alpha Centauri", "id64": 200, "x": 4.4, "y": 0.0, "z": 0.0,
         "stations": [{
             "id": 2, "name": "Daedalus", "type": "Coriolis",
             "landing_pads": {"large": True, "medium": True, "small": True},
             "market_update_time": seed_date, "data_date": seed_date,
             "prohibited_commodities": [], "source": "spansh_station",
             "x": 4.4, "y": 0.0, "z": 0.0,
             "commodities": [
                 {"symbol": "platinum", "name": "Platinum",
                  "category": "metals", "buy_price": 0, "sell_price": 40000,
                  "demand": 300, "supply": 0},
                 {"symbol": "silver", "name": "Silver", "category": "metals",
                  "buy_price": 10500, "sell_price": 0, "demand": 0,
                  "supply": 700}]}]}]


def test_fallback_plate_and_button(bridge):
    """§1.7 плашка 1: ошибка API -> жёлтая плашка ТОЧного текста + кнопки;
    кнопка поиска НЕ остаётся disabled; голых traceback в UI нет."""
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    orig_fe = sync_service.fetch_economy_fast
    sync_service.fetch_economy_fast = lambda *a, **k: {
        "status": "error", "detail": "connection timeout при loops POST",
        "result": None, "duration_s": 0.0}
    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        try:
            _seed_fast_cache(td, _two_system_fast(_now_iso()))
            s = _settings(economy_mode="hybrid", player_market_id=128981216)
            win = MainWindow(FakeDataLayer(), s, bridge)
            try:
                win.show()
                check(wait_until(lambda: not win._search_running),
                      "первичный поиск v1 завершился")
                win.run_region_search()
                check(wait_until(
                    lambda: not win._region_running and not win._quick_running,
                    timeout=15), "гибрид (фаза 0 + ошибка онлайн) завершился")
                check(win.states.currentWidget() is win._region_results_page
                      and win._region_offers,
                      "фаза 0 отрендерила сохранённые данные: %d"
                      % len(win._region_offers))
                check(win.quick_plate.isVisible(), "плашка 1 видима")
                txt = win.quick_plate_label.text()
                check("Онлайн-проверка не удалась (таймаут)" in txt,
                      "плашка 1 точный текст (§1.7 п.1): %s" % txt)
                check("Показаны сохранённые данные — возраст до" in txt,
                      "плашка 1 — возраст по price_ts: %s" % txt)
                btns = [win.quick_plate_btns.itemAt(i).widget().text()
                        for i in range(win.quick_plate_btns.count())]
                check(btns == ["Повторить онлайн-проверку",
                               "Полная синхронизация региона"],
                      "кнопки плашки 1 — реальные действия: %s" % btns)
                check(win.region_search_btn.isEnabled()
                      and not win._region_running,
                      "кнопка поиска восстановлена (инвариант 6)")
                check(not calls, "ошибка API — без сетевых подпроцессов: %s"
                      % calls)
                # Кнопка «Повторить онлайн-проверку» — реальный повторный поиск
                retry_btn = win.quick_plate_btns.itemAt(0).widget()
                retry_btn.click()
                check(wait_until(
                    lambda: not win._region_running and not win._quick_running,
                    timeout=15), "повтор онлайн-проверки завершился")
                check(win.quick_plate.isVisible()
                      and "Онлайн-проверка не удалась"
                      in win.quick_plate_label.text(),
                      "повтор показал ту же плашку (мок по-прежнему ошибается)")
            finally:
                win.close()
        finally:
            sync_service.fetch_economy_fast = orig_fe
            restore()


def test_fallback_empty_state_no_saved(bridge):
    """Ошибка онлайн-проверки при НУЛЕ сохранённых данных: честное пустое
    состояние с текстом плашки 1 и мостом к синку (N-12 + §1.7)."""
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    orig_fe = sync_service.fetch_economy_fast
    sync_service.fetch_economy_fast = lambda *a, **k: {
        "status": "error", "detail": "нет сети (DNS)", "result": None,
        "duration_s": 0.0}
    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        try:
            s = _settings(economy_mode="hybrid", player_market_id=128981216)
            win = MainWindow(FakeDataLayer(), s, bridge)
            try:
                win.show()
                check(wait_until(lambda: not win._search_running),
                      "первичный поиск v1 завершился")
                win.run_region_search()
                check(wait_until(
                    lambda: not win._region_running and not win._quick_running,
                    timeout=15), "гибрид завершился")
                check(win.states.currentWidget() is win._empty_page,
                      "нет сохранённых данных -> пустое состояние")
                check("Онлайн-проверка не удалась (нет сети)"
                      in win._empty_label.text(),
                      "текст плашки 1 в пустом состоянии: %s"
                      % win._empty_label.text()[:140])
                check("Синхронизировать регион" in win._empty_sync_btn.text(),
                      "мост к полной синхронизации")
                check(win.region_search_btn.isEnabled(),
                      "кнопка не зависла disabled")
            finally:
                win.close()
        finally:
            sync_service.fetch_economy_fast = orig_fe
            restore()


# --------------------------------------- 6. пересчёт трюма БЕЗ сети


def _synth_loops():
    """loops-кандидат в схеме Spansh (арбитраж F: distance НЕ используется)."""
    epoch = int(datetime.now(timezone.utc).timestamp())
    return [{"profit": 999, "average_profit": 500, "hops": [
        {"commodity": {"name": "Gold"},
         "source": {"station": "Abraham Station", "system": "Sol",
                    "market_id": 1, "market_updated_at": epoch,
                    "system_id64": 100, "x": 0.0, "y": 0.0, "z": 0.0,
                    "source_commodity": {"name": "Gold", "buy_price": 5000,
                                         "sell_price": 6000, "supply": 100000,
                                         "demand": 0}},
         "destination": {"station": "Daedalus", "system": "Alpha Centauri",
                         "market_id": 2, "market_updated_at": epoch,
                         "system_id64": 200, "x": 4.4, "y": 0.0, "z": 0.0,
                         "destination_commodity": {"name": "Gold",
                                                   "buy_price": 6000,
                                                   "sell_price": 6500,
                                                   "supply": 0, "demand":
                                                   50000}},
         "distance": 999.0, "profit": 500}]}]


def test_cargo_recalc_without_network(bridge):
    """Инвариант 5 / §1.8: смена трюма пересчитывает прибыль ЛОКАЛЬНО
    (0 сетевых вызовов); прибыль пропорциональна ограничению."""
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    orig_fe = sync_service.fetch_economy_fast
    fe_calls = []

    def fake_fe(*a, **k):
        fe_calls.append(a)
        return {"status": "ok",
                "detail": "мок",
                "duration_s": 0.1,
                "result": {"status": "ok", "detail": "",
                           "loops": {"n": 1, "within": 30,
                                     "items": _synth_loops()},
                           "loops_error": None,
                           "verify": {"requested": 0, "attempted": 0,
                                      "done": 0, "note": None,
                                      "stations": [], "errors": []},
                           "meta": {}}}
    sync_service.fetch_economy_fast = fake_fe
    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        try:
            s = _settings(economy_mode="hybrid", player_market_id=128981216,
                          capital_cr=1_000_000)
            win = MainWindow(FakeDataLayer(), s, bridge)
            try:
                win.show()
                check(wait_until(lambda: not win._search_running),
                      "первичный поиск v1 завершился")
                win.run_region_search()
                check(wait_until(
                    lambda: not win._region_running and not win._quick_running,
                    timeout=15), "гибрид с loops завершился")
                # FIX 2026-12-30: охват «Покупка в системе-якоре» сохраняет
                # таблицу фазы 0 — показ петель теперь явным кликом.
                win._quick_show_loops_clicked()
                check(win.states.currentWidget() is win._region_results_page
                      and win._region_offers,
                      "фаза 2 отрендерила петли: %d" % len(win._region_offers))
                check(len(fe_calls) == 1, "онлайн-проверка вызвана 1 раз")
                profit0 = win._region_offers[0].offer.profit_cr
                cargo0 = int(win.search_cargo_spin.value())
                check(cargo0 > 0 and profit0 > 0,
                      "исходные profit=%s cargo=%d" % (profit0, cargo0))
                # Смена трюма -> дебаунс-автопересчёт ЛОКАЛЬНО
                win.search_cargo_spin.setValue(max(1, cargo0 // 2))
                win._recalc_timer.stop()
                win._auto_rerun_filtered()
                profit1 = win._region_offers[0].offer.profit_cr
                check(abs(profit1 - profit0 / 2) <= 1,
                      "прибыль пропорциональна трюму: %s -> %s" % (profit0,
                                                                  profit1))
                check(len(fe_calls) == 1 and not calls,
                      "пересчёт БЕЗ сети: fetch_economy_fast %d, подпроцессы %d"
                      % (len(fe_calls), len(calls)))
                check("пересчитано по новым параметрам без сети"
                      in win.region_note_label.text(),
                      "честная метка пересчёта: %s"
                      % win.region_note_label.text()[:140])
                check(win.region_search_btn.isEnabled(),
                      "кнопка восстановлена")
            finally:
                win.close()
        finally:
            sync_service.fetch_economy_fast = orig_fe
            restore()


# ------------------------------------------------------ 7. контрабанда


def test_contraband_default_off():
    """§1.6: allow_prohibited выключен по умолчанию — лега с товаром из
    prohibited_json станции ПРОДАЖИ отсекается; список неизвестен (None) —
    лега остаётся с пометкой («неизвестно» ≠ «чисто»)."""
    from app import quick_check
    from app.trade_engine import TradeConfig

    check(quick_check.ALLOW_PROHIBITED is False,
          "ALLOW_PROHIBITED выключен ЖЁСТКО (нет пользовательского ключа)")
    cfg = TradeConfig(ship_name="T", cargo_max_t=10, pad_size="M",
                      capital_cr=100_000)
    loops = [{"hops": [
        {"commodity": {"name": "Slaves"},
         "source": {"station": "A Port", "system": "Sys1",
                    "x": 0.0, "y": 0.0, "z": 0.0,
                    "source_commodity": {"name": "Slaves", "buy_price": 5000,
                                         "sell_price": 6000, "supply": 100,
                                         "demand": 5000}},
         "destination": {"station": "B Port", "system": "Sys2",
                         "x": 10.0, "y": 0.0, "z": 0.0,
                         "destination_commodity": {"name": "Slaves",
                                                   "buy_price": 6000,
                                                   "sell_price": 8000,
                                                   "supply": 50000,
                                                   "demand": 0}},
         "distance": 10.0}]}]
    pmap_list = {("sys2", "b port"): ["Slaves"]}
    out = quick_check.normalize_loops(loops, cfg, prohibited_map=pmap_list,
                                      anchor_coords={"x": 0, "y": 0, "z": 0})
    check(out["excluded_prohibited"] == 1 and not out["rows"],
          "лега с контрабандой (известный список) отсеяна: %s" % out)
    pmap_none = {("sys2", "b port"): None}
    out2 = quick_check.normalize_loops(loops, cfg, prohibited_map=pmap_none,
                                       anchor_coords={"x": 0, "y": 0, "z": 0})
    check(len(out2["rows"]) == 1 and out2["unknown_prohibited"] == 1
          and out2["excluded_prohibited"] == 0,
          "список неизвестен — лега остаётся с пометкой: unknown=%s"
          % (out2["unknown_prohibited"],))
    check("контрабанда неизвестна" in out2["rows"][0][0].category,
          "построчная метка «контрабанда неизвестна»: %s"
          % out2["rows"][0][0].category)
    pmap_clean = {("sys2", "b port"): []}
    out3 = quick_check.normalize_loops(loops, cfg, prohibited_map=pmap_clean,
                                       anchor_coords={"x": 0, "y": 0, "z": 0})
    check(len(out3["rows"]) == 1 and out3["excluded_prohibited"] == 0
          and out3["unknown_prohibited"] == 0,
          "известный ЧИСТЫЙ список — лега проходит без пометок")


def test_prohibited_null_semantics():
    """Follow-up ревью 05 (дыра R2-01/R2-02; вердикт §1.6 п.2): fast_*
    различает «список не предоставлен» (prohibited_json='null' —
    «неизвестно») и «явный пустой список» ('[]' — чисто). Читатель:
    'null'/отсутствие/битый JSON -> None («неизвестно») для ЛЮБОГО
    источника; '[]' -> []; список -> список; edsm -> None как прежде.
    End-to-end: станция region-слайса БЕЗ prohibited -> supplement ->
    читатель -> движок contraband='unknown' -> рендер «контрабанда
    неизвестна»."""
    import json as _json
    import sqlite3

    from app import cache_db, quick_check, trade_engine

    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "fast_null.db"
        date = _now_iso()

        def _mk_st(name, sid, prov):
            st = {"id": sid, "name": name, "type": "Orbis",
                  "landing_pads": {"large": True, "medium": True,
                                   "small": True},
                  "market_update_time": date, "data_date": date,
                  "commodities": [{"symbol": "gold", "name": "Gold",
                                   "category": "metals", "buy_price": 100,
                                   "sell_price": 200, "demand": 10,
                                   "supply": 10}]}
            if prov != "__absent__":
                st["prohibited_commodities"] = prov
            return st

        systems = [
            {"name": "Sys None", "id64": 1, "x": 0.0, "y": 0.0, "z": 0.0,
             "stations": [_mk_st("Port None", 11, None)]},
            {"name": "Sys Empty", "id64": 2, "x": 1.0, "y": 0.0, "z": 0.0,
             "stations": [_mk_st("Port Empty", 12, [])]},
            {"name": "Sys List", "id64": 3, "x": 2.0, "y": 0.0, "z": 0.0,
             "stations": [_mk_st("Port List", 13, ["Slaves"])]},
            {"name": "Sys Absent", "id64": 4, "x": 3.0, "y": 0.0, "z": 0.0,
             "stations": [_mk_st("Port Absent", 14, "__absent__")]},
        ]
        cache_db.upsert_fast_prices(db, systems, source="spansh_station")
        con = sqlite3.connect(str(db))
        try:
            vals = dict(con.execute(
                "SELECT station_name, prohibited_json FROM fast_markets"))
        finally:
            con.close()
        check(vals["Port None"] == "null",
              "None -> 'null' в БД: %r" % vals["Port None"])
        check(vals["Port Empty"] == "[]",
              "явный [] -> '[]': %r" % vals["Port Empty"])
        check(_json.loads(vals["Port List"]) == ["Slaves"],
              "список -> json: %r" % vals["Port List"])
        check(vals["Port Absent"] == "null",
              "отсутствие поля -> 'null': %r" % vals["Port Absent"])

        def _prov_of(sys_name):
            # читатель отдаёт ВСЕ системы кэша (anchor — только метаданные) —
            # ищем запись системы по имени
            cache = quick_check.load_fast_region_cache(sys_name, db=db)
            assert cache is not None, "читатель вернул None: %s" % sys_name
            rec = next(s for s in cache["systems"]
                       if str(s.get("name")).lower() == sys_name.lower())
            return rec["stations"][0]["prohibited_commodities"]

        check(_prov_of("Sys None") is None,
              "'null' -> None («неизвестно»), источник не edsm")
        check(_prov_of("Sys Absent") is None,
              "отсутствие поля -> None («неизвестно»)")
        check(_prov_of("Sys Empty") == [],
              "'[]' -> [] (чисто)")
        check(_prov_of("Sys List") == ["Slaves"], "список -> список")

        # edsm — None как прежде (списков не отдаёт; даже если в БД список)
        db_edsm = Path(td) / "fast_edsm.db"
        cache_db.upsert_fast_prices(
            db_edsm,
            [{"name": "Edsm Sys", "id64": 5, "x": 0.0, "y": 0.0, "z": 0.0,
              "stations": [_mk_st("Edsm Port", 15, ["Slaves"])]}],
            source="edsm")
        cache = quick_check.load_fast_region_cache("Edsm Sys", db=db_edsm)
        check(cache is not None
              and cache["systems"][0]["stations"][0]["prohibited_commodities"]
              is None,
              "edsm -> None как прежде (даже при списке в БД)")

        # Битый JSON -> «неизвестно» (безопасная сторона)
        con = sqlite3.connect(str(db))
        try:
            con.execute("UPDATE fast_markets SET prohibited_json='{broken'"
                        " WHERE station_name='Port None'")
            con.commit()
        finally:
            con.close()
        check(_prov_of("Sys None") is None, "битый JSON -> None")

        # End-to-end дыры R2-01: region-слайс БЕЗ prohibited -> supplement
        # -> 'null' в БД -> читатель None -> движок 'unknown' -> рендер.
        db2 = Path(td) / "fast_e2e.db"
        region_cache = {
            "meta": {"anchor": "Sol", "radius_ly": 30.0,
                     "generated_at": date, "source": "edsm",
                     "stats": {"systems_total": 2, "systems_ok": 2}},
            "anchor": {"name": "Sol",
                       "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                       "distance_ly": 0.0},
            "systems": [
                {"name": "Sol", "id64": None,
                 "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                 "distance_ly": 0.0,
                 "stations": [{"id": 1, "name": "Abraham Station",
                               "type": "Orbis",
                               "landing_pads": {"large": True, "medium": True,
                                                "small": True},
                               "market_update_time": date,
                               "data_date": date,
                               "commodities": [
                                   {"symbol": "silver", "name": "Silver",
                                    "category": "metals", "buy_price": 10000,
                                    "sell_price": 0, "demand": 0,
                                    "supply": 900}]}]},
                {"name": "Alpha Centauri", "id64": None,
                 "coords": {"x": 4.4, "y": 0.0, "z": 0.0},
                 "distance_ly": 4.4,
                 "stations": [{"id": 2, "name": "Daedalus",
                               "type": "Coriolis",
                               "landing_pads": {"large": True, "medium": True,
                                                "small": True},
                               "market_update_time": date,
                               "data_date": date,
                               "commodities": [
                                   {"symbol": "silver", "name": "Silver",
                                    "category": "metals", "buy_price": 0,
                                    "sell_price": 12500, "demand": 700,
                                    "supply": 0}]}]},
            ]}
        sup = quick_check.supplement_fast_from_region_cache(region_cache,
                                                            db=db2)
        check(sup["error"] is None and sup["markets"] == 2,
              "supplement выполнен: %s" % sup)
        con = sqlite3.connect(str(db2))
        try:
            nulls = con.execute(
                "SELECT COUNT(*) FROM fast_markets "
                "WHERE prohibited_json='null'").fetchone()[0]
        finally:
            con.close()
        check(nulls == 2,
              "станция без prohibited -> 'null' (не '[]'): %d/2" % nulls)
        cache = quick_check.load_fast_region_cache("Sol", db=db2)
        check(cache is not None, "читатель отдал доуполненные данные")
        cfg = trade_engine.TradeConfig(
            ship_name="Adder", cargo_max_t=30, pad_size="S",
            capital_cr=10_000_000, max_price_age_h=100.0)
        offers = trade_engine.find_interstellar_offers(cache, cfg)
        silver = [o for o in offers if o.symbol == "silver"]
        check(silver
              and all(o.contraband == trade_engine.CONTRABAND_UNKNOWN
                      for o in silver),
              "движок: contraband='unknown' (списка у станции продажи нет): "
              "%s" % [(o.symbol, o.contraband) for o in offers])
        from app.window import _contraband_mark
        check(all(_contraband_mark(o.contraband) == "контрабанда неизвестна"
                  for o in silver),
              "рендер UI: «контрабанда неизвестна» в выдаче")


# ------------------------------------- 8. вкладка «Синхронизация» + скан


def test_sync_tab_fast_row(bridge):
    """§1.5 п.3: строка fast_economy в keys-tuple + серая метка
    «Недавно обновлённые рынки (быстрый режим)»."""
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    with tempfile.TemporaryDirectory() as td:
        _calls, restore = _isolated_sync(td)
        try:
            s = _settings(economy_mode="hybrid")
            win = MainWindow(FakeDataLayer(), s, bridge)
            try:
                win.tabs.setCurrentIndex(1)
                labels = [win.sync_table.item(r, 0).text()
                          for r in range(win.sync_table.rowCount())]
                check("Быстрое обновление цен" in labels,
                      "строка fast_economy в таблице: %s" % labels)
                check("ещё не использовались" in win.fast_economy_label.text(),
                      "серая метка до первого быстрого поиска: %s"
                      % win.fast_economy_label.text())
                # состояние fast_economy в sync_state -> метка обновляется
                ts = (datetime.now(timezone.utc)
                      - timedelta(minutes=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
                Path(sync_service.STATE_FILE).parent.mkdir(parents=True,
                                                           exist_ok=True)
                Path(sync_service.STATE_FILE).write_text(json.dumps({
                    "fast_economy": {"mode": "quick", "anchor": "Sol",
                                     "within_ly": 30.0, "stations_ok": 5,
                                     "status": "ok", "ts": ts,
                                     "last_sync": ts}}), encoding="utf-8")
                win._refresh_sync_tab()
                txt = win.fast_economy_label.text()
                check("5 станций" in txt and "от «Sol»" in txt
                      and "мин назад" in txt,
                      "метка fast_economy: %s" % txt)
                check("Возраст данных экономики" in win.economy_age_label.text()
                      or "синхронизирован" in win.economy_age_label.text(),
                      "economy_age_label НЕ пересчитан от fast_* (§1.5 п.3)")
            finally:
                win.close()
        finally:
            restore()


def test_acceptance_scans():
    """Приёмочные сканы (вердикт §1.12): quick_check.py — БЕЗ http-импортов
    (арбитраж A); CJK-символов в новых файлах нет."""
    import re
    src = (ROOT / "app" / "quick_check.py").read_text(encoding="utf-8")
    for banned in ("import urllib", "import requests", "import socket",
                   "import http.client", "from urllib", "from requests",
                   "from socket", "from http"):
        check(banned not in src, "quick_check.py: нет «%s» (арбитраж A)"
              % banned)
    for name in ("quick_check.py", "window.py"):
        s = (ROOT / "app" / name).read_text(encoding="utf-8")
        check(not re.search(r"[\u4e00-\u9fff\u3040-\u30ff]", s),
              "%s: CJK-символов нет (N-7)" % name)


def _verify_stations(seed_date):
    """Плоские срезы verify.stations (контракт 2A: station-слайсы с
    system_name/system_id64/x/y/z) из _two_system_fast."""
    out = []
    for sysrec in _two_system_fast(seed_date):
        for st in sysrec["stations"]:
            sl = dict(st)
            sl["system_name"] = sysrec["name"]
            sl["system_id64"] = sysrec["id64"]
            out.append(sl)
    return out


# ------------------------------------- FIX-1: TTL-шлюз повторной проверки


def test_ttl_second_search_no_network(bridge):
    """FIX-1 (§1.9, вердикт §1.12 test_ttl_second_search_no_network): два
    hybrid-поиска подряд в пределах quick_check_ttl_min — ВТОРОЙ без
    сетевых вызовов (0/1 вызовов fetch_economy_fast), результаты из кэша."""
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    orig_fe = sync_service.fetch_economy_fast
    fe_calls = []
    seed_date = _now_iso()

    def fake_fe(*a, **k):
        fe_calls.append(a)
        return {"status": "ok", "detail": "мок", "duration_s": 0.1,
                "result": {"status": "ok", "detail": "",
                           "loops": {"n": 0, "within": 30, "items": []},
                           "loops_error": None,
                           "verify": {"requested": 2, "attempted": 2,
                                      "done": 2, "note": None,
                                      "stations": _verify_stations(seed_date),
                                      "errors": []},
                           "meta": {}}}
    sync_service.fetch_economy_fast = fake_fe
    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        try:
            s = _settings(economy_mode="hybrid", player_market_id=128981216,
                          quick_check_ttl_min=30)
            win = MainWindow(FakeDataLayer(), s, bridge)
            try:
                win.show()
                check(wait_until(lambda: not win._search_running),
                      "первичный поиск v1 завершился")
                # Поиск №1: fast-кэш пуст -> онлайн-проверка состояется
                win.run_region_search()
                check(wait_until(
                    lambda: not win._region_running and not win._quick_running,
                    timeout=15), "поиск №1 (онлайн) завершился")
                check(len(fe_calls) == 1,
                      "поиск №1: онлайн-проверка вызвана 1 раз: %d"
                      % len(fe_calls))
                check(not calls, "поиск №1: без сетевых подпроцессов: %s" % calls)
                # Поиск №2 в пределах TTL: подпроцесс/сеть НЕ запускаются
                win.run_region_search()
                check(wait_until(
                    lambda: not win._region_running and not win._quick_running,
                    timeout=15), "поиск №2 (TTL-шлюз) завершился")
                check(len(fe_calls) == 1,
                      "поиск №2 в пределах TTL: fetch_economy_fast НЕ вызван "
                      "повторно (итого %d)" % len(fe_calls))
                check(not calls, "поиск №2: 0 сетевых подпроцессов: %s" % calls)
                check("Без сети" in win.region_note_label.text(),
                      "поиск №2 — выдача по сохранённым данным с честной "
                      "меткой: %s" % win.region_note_label.text()[:160])
                check(win._region_offers,
                      "результаты №2 из кэша fast_*: %d"
                      % len(win._region_offers))
                check(win.region_search_btn.isEnabled(),
                      "кнопка восстановлена после TTL-пропуска")
                # Смена якоря вне TTL-данных -> онлайн снова разрешён
                win.region_anchor_combo.setCurrentText("Other Anchor")
                win.run_region_search()
                check(wait_until(
                    lambda: not win._region_running and not win._quick_running,
                    timeout=15), "поиск №3 (другой якорь) завершился")
                check(len(fe_calls) == 2,
                      "другой якорь — онлайн-проверка выполнена: %d"
                      % len(fe_calls))
            finally:
                win.close()
        finally:
            sync_service.fetch_economy_fast = orig_fe
            restore()


# ------------------------------------- FIX-2b: terminate при aboutToQuit


def test_terminate_on_about_quit():
    """FIX-2b (§1.7, вердикт §1.12 test_terminate_on_about_quit): при
    aboutToQuit окно вызывает SyncService.terminate_active() ДО остановки
    таймеров (контракт FIX-2a: без аргументов, идемпотентный, не бросает)."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    term_calls = []
    timer_state = {}
    win_holder = {}

    def fake_terminate():
        # порядок: terminate ДО остановки таймеров
        w = win_holder.get("win")
        timer_state["journal_active"] = (w._journal_timer.isActive()
                                         if w is not None else None)
        term_calls.append(1)

    orig_term = getattr(sync_service, "terminate_active", None)
    sync_service.terminate_active = fake_terminate
    try:
        win = MainWindow(FakeDataLayer(),
                         _settings(economy_mode="offline"), None)
        win_holder["win"] = win
        win._journal_timer.start()  # авто-поллинг мог не стартовать в env
        app.aboutToQuit.emit()
        check(term_calls, "aboutToQuit -> terminate_active вызван")
        check(timer_state.get("journal_active") is True,
              "terminate вызван ДО остановки таймеров: %s" % timer_state)
        check(not win._journal_timer.isActive()
              and not win._recalc_timer.isActive()
              and not win._bg_timer.isActive(),
              "таймеры остановлены при aboutToQuit")
        # идемпотентность повторного вызова (контракт FIX-2a)
        n0 = len(term_calls)
        win._stop_timers_on_quit()
        check(len(term_calls) == n0 + 1,
              "повторный вызов не падает и не дублирует(side-эффекты)")
        win.close()
    finally:
        if orig_term is None:
            try:
                del sync_service.terminate_active
            except AttributeError:
                pass
        else:
            sync_service.terminate_active = orig_term


# ------------------------- FIX-4: R5 — hybrid пишет ТОЛЬКО в fast_*


def test_hybrid_writes_fast_tables_only(bridge):
    """FIX-4 (§1.12 test_hybrid_writes_fast_tables_only, изоляция R5):
    быстрый прогон пишет fast_markets/fast_prices и fast_economy; регион-
    JSON, market_store, ключ edsm_region НЕ изменены; ed.db НЕ пересобирается."""
    from app import cache_db, quick_check as quick_check_mod
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    orig_fe = sync_service.fetch_economy_fast
    seed_date = _now_iso()
    sync_service.fetch_economy_fast = lambda *a, **k: {
        "status": "ok", "detail": "мок", "duration_s": 0.1,
        "result": {"status": "ok", "detail": "",
                   "loops": {"n": 0, "within": 30, "items": []},
                   "loops_error": None,
                   "verify": {"requested": 2, "attempted": 2, "done": 2,
                              "note": None,
                              "stations": _verify_stations(seed_date),
                              "errors": []},
                   "meta": {}}}
    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        try:
            # СЕНТИНЕЛЫ: регион-JSON + sync_state (edsm_region и верхний ключ)
            region_path = sync_service.region_cache_path("Sol", 30.0)
            region_path.parent.mkdir(parents=True, exist_ok=True)
            region_sentinel = '{"meta": {"sentinel": "region", "anchor": "Sol"}}'
            region_path.write_text(region_sentinel, encoding="utf-8")
            state_path = Path(sync_service.STATE_FILE)
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_sentinel = {"edsm_region": {"status": "ok",
                                              "last_sync": "2026-01-01T00:00:00Z",
                                              "systems_ok": 7},
                              "sentinel_top": 1}
            state_path.write_text(json.dumps(state_sentinel), encoding="utf-8")
            before = {p.relative_to(td).as_posix()
                      for p in Path(td).rglob("*") if p.is_file()}
            s = _settings(economy_mode="hybrid", player_market_id=128981216)
            win = MainWindow(FakeDataLayer(), s, bridge)
            try:
                win.show()
                check(wait_until(lambda: not win._search_running),
                      "первичный поиск v1 завершился")
                win.run_region_search()
                check(wait_until(
                    lambda: not win._region_running and not win._quick_running,
                    timeout=15), "гибрид-прогон завершился")
                # fast_* ЗАПИСАНЫ
                db = sync_service.local_cache_db_path()
                check(db.exists(), "local_cache.db создан")
                heads = quick_check_mod._fast_markets_rows(db)
                check(len(heads) == 2,
                      "fast_markets: 2 станции: %d" % len(heads))
                check(all(h["source"] == "spansh_station" for h in heads),
                      "provenance source='spansh_station' честная")
                prices = cache_db.query_fast_prices(db)
                check(len(prices) >= 2, "fast_prices записаны: %d" % len(prices))
                # fast_economy в sync_state; edsm_region НЕ тронут
                state = json.loads(state_path.read_text(encoding="utf-8"))
                fe = state.get("fast_economy") or {}
                check(fe.get("stations_ok") == 2 and fe.get("anchor") == "Sol"
                      and fe.get("mode") == "quick",
                      "ключ fast_economy записан: %s" % fe)
                check(state.get("edsm_region") == state_sentinel["edsm_region"],
                      "ключ edsm_region НЕ изменён (арбитраж B)")
                check(state.get("sentinel_top") == 1, "прочие ключи целы")
                # регион-JSON НЕ тронут
                check(region_path.read_text(encoding="utf-8") == region_sentinel,
                      "регион-JSON не перезаписан быстрым прогоном")
                # НОВЫЕ файлы — только fast-БД (market_store не создан)
                after = {p.relative_to(td).as_posix()
                         for p in Path(td).rglob("*") if p.is_file()}
                new_files = after - before
                allowed = ("data/local_cache.db", "data/local_cache.db-wal",
                           "data/local_cache.db-shm",
                           "data/local_cache.db-journal")
                check(all(n.startswith(allowed) for n in new_files),
                      "новые файлы — только fast-БД: %s" % sorted(new_files))
                # ed.db НЕ пересобирался (R5)
                check(not win._db_rebuild_running and not win._db_rebuild_pending,
                      "ed.db не пересобирался (fast_* — не источник пересборки)")
                check(not calls, "прогон без сетевых подпроцессов: %s" % calls)
            finally:
                win.close()
        finally:
            sync_service.fetch_economy_fast = orig_fe
            restore()


# --------------------- FIX-4: дистанция петли до якоря (арбитраж F)


def test_loop_anchor_distance_shown(bridge):
    """FIX-4 (§1.12 test_loop_anchor_distance_shown, арбитраж F): строка/
    заметка петли содержит расстояние до якоря — ЛОКАльный 3D-евклид по
    x/y/z; пер-хоп `distance` Spansh (999.0) НЕ используется."""
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    class _FakeDataLayerCoords(FakeDataLayer):
        """FakeDataLayer с СИСТЕМОЙ-ЯКОРЕМ И КООРДИНАТАМИ (не фикция 0/0/0)."""

        def get_systems(self):
            from app.data_layer import SystemInfo
            return [SystemInfo(777, "Test Anchor", 10.0, 20.0, 5.0,
                               "High Security", _now_iso(), "test",
                               _now_iso())]

    orig_fe = sync_service.fetch_economy_fast
    loops = [{"profit": 0, "average_profit": 0, "hops": [
        {"commodity": {"name": "Gold"},
         "source": {"station": "Near Port", "system": "Sys3",
                    "market_id": 11, "market_updated_at":
                    int(datetime.now(timezone.utc).timestamp()),
                    "system_id64": 3, "x": 14.0, "y": 20.0, "z": 5.0,
                    "source_commodity": {"name": "Gold", "buy_price": 5000,
                                         "sell_price": 6000, "supply": 100000,
                                         "demand": 0}},
         "destination": {"station": "Far Port", "system": "Sys2",
                         "market_id": 22,
                         "market_updated_at":
                         int(datetime.now(timezone.utc).timestamp()),
                         "system_id64": 2, "x": 20.0, "y": 20.0, "z": 5.0,
                         "destination_commodity": {"name": "Gold",
                                                   "buy_price": 6000,
                                                   "sell_price": 6500,
                                                   "supply": 0, "demand": 50000}},
         "distance": 999.0, "profit": 500}]}]
    sync_service.fetch_economy_fast = lambda *a, **k: {
        "status": "ok", "detail": "мок", "duration_s": 0.1,
        "result": {"status": "ok", "detail": "",
                   "loops": {"n": 1, "within": 30, "items": loops},
                   "loops_error": None,
                   "verify": {"requested": 0, "attempted": 0, "done": 0,
                              "note": None, "stations": [], "errors": []},
                   "meta": {}}}
    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        try:
            s = _settings(economy_mode="hybrid", player_market_id=128981216)
            win = MainWindow(_FakeDataLayerCoords(), s, bridge)
            try:
                win.show()
                check(wait_until(lambda: not win._search_running),
                      "первичный поиск v1 завершился")
                win.region_anchor_combo.setCurrentText("Test Anchor")
                win.run_region_search()
                check(wait_until(
                    lambda: not win._region_running and not win._quick_running,
                    timeout=15), "гибрид с петлями завершился")
                # FIX 2026-12-30: охват «Покупка в системе-якоре» больше не
                # подменяет таблицу межзвёздными петлями автоматически —
                # петли показываются явным действием пользователя.
                win._quick_show_loops_clicked()
                check(win._region_offers, "петля отрендерена")
                offer = win._region_offers[0].offer
                # лега: euclid((14,20,5),(20,20,5)) = 6 ly; НЕ 999 (Spansh)
                check(abs(offer.distance_ly - 6.0) < 1e-6,
                      "дистанция леги — локальный евклид 6 ly: %s"
                      % offer.distance_ly)
                note = win.region_note_label.text()
                # якорь (10,20,5): source в 4 ly, destination в 10 ly
                check("Ближайшая петля в 4 ly от якоря" in note,
                      "расстояние петли до якоря показано: %s" % note[:160])
                check("999" not in note,
                      "пер-хоп distance Spansh НЕ протёк в выдачу")
                check(win._quick_last is not None,
                      "_quick_last сохранён для офлайн-пересчёта")
            finally:
                win.close()
        finally:
            sync_service.fetch_economy_fast = orig_fe
            restore()


# ------------------ FIX-4: thin-выдача предлагает реальные действия


def test_thin_loops_offers_suggestions(bridge):
    """FIX-4 (§1.12 test_thin_loops_offers_suggestions, правка B): тонкий
    список петель -> плашка 3 с набором кнопок [Радиус +10 ly]
    [Синхронизировать регион] [Только сохранённые данные];
    [Без фильтра возраста] — ТОЛЬКО при включённом age_check; R3-2
    (ревью 05): короткие подписи + полные тултипы; кнопка поиска не
    зависает disabled."""
    from app import window as window_module
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    orig_fe = sync_service.fetch_economy_fast
    sync_service.fetch_economy_fast = lambda *a, **k: {
        "status": "ok", "detail": "мок", "duration_s": 0.1,
        "result": {"status": "ok", "detail": "",
                   "loops": {"n": 0, "within": 30, "items": []},
                   "loops_error": None,
                   "verify": {"requested": 0, "attempted": 0, "done": 0,
                              "note": None, "stations": [], "errors": []},
                   "meta": {}}}
    orig_save = window_module.save_settings
    window_module.save_settings = lambda s, path=None: None
    try:
        with tempfile.TemporaryDirectory() as td:
            calls, restore = _isolated_sync(td)
            try:
                _seed_fast_cache(td, _two_system_fast(_now_iso()))
                s = _settings(economy_mode="hybrid",
                              player_market_id=128981216)
                win = MainWindow(FakeDataLayer(), s, bridge)
                try:
                    win.show()
                    check(wait_until(lambda: not win._search_running),
                          "первичный поиск v1 завершился")
                    # age_check ВЫКЛ -> ровно 3 кнопки
                    check(not win.age_check.isChecked(), "age_check по умолчанию выкл")
                    win.run_region_search()
                    check(wait_until(
                        lambda: not win._region_running
                        and not win._quick_running, timeout=15),
                        "thin-поиск завершился")
                    check(win.quick_plate.isVisible()
                          and "онлайн-петель не найдено"
                          in win.quick_plate_label.text(),
                          "плашка 3 видима: %s" % win.quick_plate_label.text()[:140])
                    btns = [win.quick_plate_btns.itemAt(i).widget()
                            for i in range(win.quick_plate_btns.count())]
                    labels = [b.text() for b in btns]
                    # R3-2: короткие подписи (полные тексты — в тултипах)
                    check(labels == ["Радиус +10 ly (до 40)",
                                     "Синхронизировать регион",
                                     "Только сохранённые данные"],
                          "набор кнопок плашки 3 (age_check выкл): %s" % labels)
                    check(all(b.isEnabled() for b in btns),
                          "кнопки плашки не disabled")
                    check(all(b.toolTip().strip() for b in btns),
                          "N-1: у кнопок плашки непустые тултипы")
                    check(win.region_search_btn.isEnabled(),
                          "кнопка поиска НЕ зависла disabled (инвариант 6)")
                    # [Радиус +10 ly (до 40)] — реальное действие
                    btns[0].click()
                    check(int(win.region_radius_spin.value()) == 40,
                          "радиус расширен до 40 ly: %d"
                          % win.region_radius_spin.value())
                    check(wait_until(
                        lambda: not win._region_running and not win._quick_running,
                        timeout=15), "поиск с расширенным радиусом завершился")
                    check(win.quick_plate.isVisible()
                          and "Радиус +10 ly (до 50)"
                          in [win.quick_plate_btns.itemAt(i).widget().text()
                              for i in range(win.quick_plate_btns.count())],
                          "повторная плашка 3 с новым радиусом (50)")
                    win.region_radius_spin.setValue(30)
                    # age_check ВКЛ -> опциональная кнопка ДОБАВЛЯЕТСЯ
                    win.age_check.setChecked(True)
                    win.run_region_search()
                    check(wait_until(
                        lambda: not win._region_running and not win._quick_running,
                        timeout=15), "thin-поиск с age_check завершился")
                    labels2 = [win.quick_plate_btns.itemAt(i).widget().text()
                               for i in range(win.quick_plate_btns.count())]
                    check(labels2 == ["Радиус +10 ly (до 40)",
                                      "Синхронизировать регион",
                                      "Только сохранённые данные",
                                      "Без фильтра возраста"],
                          "4-я кнопка только при age_check ВКЛ: %s" % labels2)
                    btn4 = win.quick_plate_btns.itemAt(3).widget()
                    check(btn4.isEnabled(),
                          "опциональная кнопка активна при age_check")
                    btn4.click()
                    check(not win.age_check.isChecked(),
                          "клик снял фильтр возраста")
                    check(wait_until(
                        lambda: not win._region_running and not win._quick_running,
                        timeout=15), "поиск без фильтра возраста завершился")
                    check(win.region_search_btn.isEnabled(),
                          "кнопка поиска снова активна")
                    # [Только сохранённые данные] — переключение режима
                    idx_mode = next((i for i in range(win.quick_plate_btns.count())
                                     if win.quick_plate_btns.itemAt(i).widget().text()
                                     == "Только сохранённые данные"),
                                    None)
                    if idx_mode is None:
                        win.run_region_search()
                        check(wait_until(
                            lambda: not win._region_running
                            and not win._quick_running, timeout=15),
                            "thin-поиск для кнопки режима завершился")
                        idx_mode = next((i for i in range(win.quick_plate_btns.count())
                                         if win.quick_plate_btns.itemAt(i).widget().text()
                                         == "Только сохранённые данные"),
                                        None)
                    check(idx_mode is not None, "кнопка перехода в offline на месте")
                    win.quick_plate_btns.itemAt(idx_mode).widget().click()
                    check(win._settings.economy_mode == "offline",
                          "режим переключён на offline")
                    check("Только сохранённые данные"
                          in win.economy_mode_label.text(),
                          "метка режима обновлена: %s"
                          % win.economy_mode_label.text())
                    check(not win.quick_plate.isVisible(),
                          "плашка скрыта после действия")
                    check(not calls, "thin-сценарий без сетевых подпроцессов: %s"
                          % calls)
                finally:
                    win.close()
            finally:
                restore()
    finally:
        window_module.save_settings = orig_save
        sync_service.fetch_economy_fast = orig_fe


# ---------------- FIX-4: смена режима во время прогона (R2)


def _ok_loops_fe_mock():
    return {"status": "ok", "detail": "мок", "duration_s": 0.1,
            "result": {"status": "ok", "detail": "",
                       "loops": {"n": 1, "within": 30, "items": _synth_loops()},
                       "loops_error": None,
                       "verify": {"requested": 0, "attempted": 0, "done": 0,
                                  "note": None, "stations": [], "errors": []},
                       "meta": {}}}


def test_mode_switch_during_job_poll(bridge):
    """FIX-4 (§1.12 test_mode_switch_during_job_poll, R2): смена режима
    во время онлайн-проверки — результат ОТБРАСЫВАЕТСЯ (check-and-discard
    по снимку режима), в выдачу не применяется, окно не падает; поллинг
    на стороне подпроцесса (владение sync_service/fetch-скрипта)."""
    from app import window as window_module
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    started = threading.Event()
    gate = threading.Event()
    orig_fe = sync_service.fetch_economy_fast

    def slow_fe(*a, **k):
        started.set()
        gate.wait(timeout=15)
        return _ok_loops_fe_mock()

    sync_service.fetch_economy_fast = slow_fe
    orig_save = window_module.save_settings
    window_module.save_settings = lambda s, path=None: None
    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        try:
            s = _settings(economy_mode="hybrid", player_market_id=128981216)
            win = MainWindow(FakeDataLayer(), s, bridge)
            try:
                win.show()
                check(wait_until(lambda: not win._search_running),
                      "первичный поиск v1 завершился")
                win.run_region_search()
                # R1-P2-1 (ревью 05): фаза 0 — асинхронная (RegionCacheRead
                # Worker), запуск QuickCheckWorker — в queued-обработчике;
                # wait_until обрабатывает события Qt (сырой Event.wait блокировал бы UI-поток)
                check(wait_until(lambda: started.is_set(), timeout=10),
                      "онлайн-проверка началась (job «опрашивается»)")
                # СМЕНА РЕЖИМА во время прогона
                idx = win.set_economy_combo.findData("offline")
                win.set_economy_combo.setCurrentIndex(idx)
                check(win._settings.economy_mode == "offline",
                      "режим сменился во время прогона")
                gate.set()
                check(wait_until(
                    lambda: not win._quick_running and not win._region_running,
                    timeout=15), "воркеры завершились после смены режима")
                check("не будет применён к новому режиму"
                      in win.region_note_label.text(),
                      "результат отброшен (R2): %s"
                      % win.region_note_label.text()[:160])
                check(win._quick_last is None,
                      "loops НЕ применены к _quick_last")
                check(not win._region_offers,
                      "таблица результатов НЕ обновлена отброшенным прогоном")
                check(win.region_search_btn.isEnabled(),
                      "кнопка восстановлена, окно живо")
            finally:
                win.close()
        finally:
            window_module.save_settings = orig_save
            sync_service.fetch_economy_fast = orig_fe
            restore()


def test_mode_switch_during_running_sync(bridge):
    """FIX-4 (§1.12 test_mode_switch_during_running_sync, R2): смена
    режима во время ИДУЩЕГО синка региона — результат синка применяется
    к UI, окно не падает; terminate-путь (terminate_active — контракт
    FIX-2a, реализация E1) мокается и вызывается во время синка."""
    from app import window as window_module
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    started = threading.Event()
    gate = threading.Event()
    term_calls = []
    orig_fetch = sync_service.fetch_region_data
    orig_term = getattr(sync_service, "terminate_active", None)

    def fake_terminate():
        term_calls.append(1)

    def blocking_fetch(anchor, radius_ly, **kw):
        started.set()
        gate.wait(timeout=15)
        return {"status": "ok", "detail": "", "duration_s": 0.1,
                "cache": {"meta": {"anchor": anchor, "radius_ly": radius_ly,
                                   "generated_at": _now_iso(),
                                   "source": "edsm",
                                   "stats": {"systems_total": 0,
                                             "systems_ok": 0}},
                          "anchor": {"name": anchor}, "systems": []}}

    sync_service.terminate_active = fake_terminate
    sync_service.fetch_region_data = blocking_fetch
    orig_save = window_module.save_settings
    window_module.save_settings = lambda s, path=None: None
    tray = []
    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        try:
            s = _settings(economy_mode="sync_first",
                          player_market_id=128981216)
            win = MainWindow(FakeDataLayer(), s, bridge)
            try:
                win.show()
                check(wait_until(lambda: not win._search_running),
                      "первичный поиск v1 завершился")
                win.region_tray_message.connect(lambda *a: tray.append(a))
                check(win.sync_region() is True, "синк региона запущен")
                check(started.wait(timeout=10), "синк идёт (fetch блокирован)")
                # СМЕНА РЕЖИМА во время running-синка + terminate-путь (мок)
                idx = win.set_economy_combo.findData("offline")
                win.set_economy_combo.setCurrentIndex(idx)
                sync_service.terminate_active()
                check(term_calls == [1],
                      "terminate_active вызван во время синка (мок): %s"
                      % term_calls)
                gate.set()
                check(wait_until(lambda: not win._region_sync_running,
                                 timeout=15),
                      "синк завершился после смены режима")
                check("Только сохранённые данные"
                      in win.economy_mode_label.text(),
                      "метка режима — offline: %s"
                      % win.economy_mode_label.text()[:120])
                check(tray, "результат синка применён к UI (трей-сообщение)")
                check(not win._region_sync_running and not win._region_running,
                      "состояние не зависло")
                check(win.region_search_btn.isEnabled(),
                      "кнопка поиска активна")
            finally:
                win.close()
        finally:
            window_module.save_settings = orig_save
            sync_service.fetch_region_data = orig_fetch
            if orig_term is None:
                try:
                    del sync_service.terminate_active
                except AttributeError:
                    pass
            else:
                sync_service.terminate_active = orig_term
            restore()


# ===== Правки ревью 05 (E3): R2-01, R2-02, R3-2, R3-3, R1-P2-1,
#       R3-1/R3-5, R1-P2-2 (instructions/2026-12-28/reports/05-review-verdicts.md)


def test_sync_first_supplements_fast_cache(bridge):
    """R2-01 (ревью 05; вердикт 01 §1.5 sync_first + N-11): после успешного
    синка региона в sync_first fast_* ЛОКАЛЬНО доуполняются из region-кэша
    (0 сети) + prune ровно один раз за прогон; cache_hit — не прогон;
    режим, отличный от sync_first, доуполнение не запускает."""
    import sqlite3

    from app import cache_db
    from app import window as window_module
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    prune_calls = []
    orig_prune = cache_db.prune_fast_cache

    def fake_prune(db_path, *a, **k):
        prune_calls.append(db_path)
        return orig_prune(db_path, *a, **k)

    cache_db.prune_fast_cache = fake_prune
    orig_save = window_module.save_settings
    window_module.save_settings = lambda s, path=None: None
    try:
        with tempfile.TemporaryDirectory() as td:
            calls, restore = _isolated_sync(td)
            try:
                date = _now_iso()
                # region-кэш в схеме fetch_region: 2 системы; source станций
                # 'spansh'/'edsm' -> честная provenance в fast_*
                region_cache = {
                    "meta": {"anchor": "Sol", "radius_ly": 30.0,
                             "generated_at": date, "source": "edsm",
                             "stats": {"systems_total": 2, "systems_ok": 2}},
                    "anchor": {"name": "Sol",
                               "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                               "distance_ly": 0.0},
                    "systems": [
                        {"name": "Sol", "id64": 100,
                         "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                         "distance_ly": 0.0, "fetched_at": date,
                         "stations": [{
                             "id": 1, "name": "Abraham Station",
                             "type": "Orbis",
                             "landing_pads": {"large": True, "medium": True,
                                              "small": True},
                             "market_update_time": date, "data_date": date,
                             "source": "spansh",
                             "prohibited_commodities": [],
                             "commodities": [
                                 {"symbol": "gold", "name": "Gold",
                                  "category": "metals", "buy_price": 100,
                                  "sell_price": 0, "demand": 0,
                                  "supply": 500}]}]},
                        {"name": "Alpha Centauri", "id64": 200,
                         "coords": {"x": 4.4, "y": 0.0, "z": 0.0},
                         "distance_ly": 4.4, "fetched_at": date,
                         "stations": [{
                             "id": 2, "name": "Daedalus",
                             "type": "Coriolis",
                             "landing_pads": {"large": True, "medium": True,
                                              "small": True},
                             "market_update_time": date, "data_date": date,
                             "source": "edsm",
                             "prohibited_commodities": None,
                             "commodities": [
                                 {"symbol": "gold", "name": "Gold",
                                  "category": "metals", "buy_price": 0,
                                  "sell_price": 190, "demand": 300,
                                  "supply": 0}]}]},
                    ]}
                s = _settings(economy_mode="sync_first",
                              player_market_id=128981216)
                win = MainWindow(FakeDataLayer(), s, bridge)
                try:
                    win.show()
                    check(wait_until(lambda: not win._search_running),
                          "первичный поиск v1 завершился")
                    result = {"status": "ok", "anchor": "Sol",
                              "radius_ly": 30.0, "cache": region_cache,
                              "duration_s": 0.1, "detail": "",
                              "only_anchor": False}
                    win._on_region_sync_finished(dict(result))
                    db = sync_service.local_cache_db_path()
                    check(db.exists(), "local_cache.db создана")
                    con = sqlite3.connect(str(db))
                    try:
                        n_mkt = con.execute(
                            "SELECT COUNT(*) FROM fast_markets").fetchone()[0]
                        n_price = con.execute(
                            "SELECT COUNT(*) FROM fast_prices").fetchone()[0]
                        srcs = sorted(r[0] for r in con.execute(
                            "SELECT DISTINCT source FROM fast_markets"))
                        coords_ok = con.execute(
                            "SELECT COUNT(*) FROM fast_markets "
                            "WHERE x IS NOT NULL").fetchone()[0]
                    finally:
                        con.close()
                    check(n_mkt == 2, "fast_markets: 2 рынка: %d" % n_mkt)
                    check(n_price == 2, "fast_prices: 2 цены: %d" % n_price)
                    check(srcs == ["edsm", "spansh_station"],
                          "provenance per-станция ('spansh'->'spansh_station')"
                          ": %s" % srcs)
                    check(coords_ok == 2,
                          "координаты системы смаплены в срез станции: %d/2"
                          % coords_ok)
                    check(len(prune_calls) == 1
                          and all(p == db for p in prune_calls),
                          "prune ровно 1 раз за прогон по доуполненной БД: %s"
                          % prune_calls)
                    # повторный прогон: prune СНОВА ровно один раз
                    win._on_region_sync_finished(dict(result))
                    check(len(prune_calls) == 2,
                          "второй прогон — prune ровно один раз: %s"
                          % len(prune_calls))
                    # cache_hit — не прогон: ни доуполнения, ни prune
                    win._on_region_sync_finished(
                        {"status": "cache_hit", "anchor": "Sol",
                         "radius_ly": 30.0, "cache": region_cache,
                         "duration_s": 0.0, "detail": "",
                         "only_anchor": False})
                    check(len(prune_calls) == 2,
                          "cache_hit — без prune: %s" % len(prune_calls))
                    # режим, отличный от sync_first — ветка не срабатывает
                    idx = win.set_economy_combo.findData("hybrid")
                    win.set_economy_combo.setCurrentIndex(idx)
                    win._on_region_sync_finished(dict(result))
                    check(len(prune_calls) == 2,
                          "hybrid — без доуполнения sync_first-ветвью: %s"
                          % len(prune_calls))
                    check(not calls, "доуполнение локальное: 0 подпроцессов: "
                          "%s" % calls)
                finally:
                    win.close()
            finally:
                window_module.save_settings = orig_save
                cache_db.prune_fast_cache = orig_prune
                restore()
    finally:
        pass


def test_contraband_mark_in_region_table(bridge):
    """R2-02 (ревью 05; вердикт §1.6 п.2): таблица регионального поиска
    помечает оффер с неизвестным статусом контрабанды (у станции ПРОДАЖИ
    нет списка запрещёнок) — «контрабанда неизвестна» в ячейке и тултипе;
    хелперы и детали леги — 'prohibited'/'unknown'/'ok'."""
    from types import SimpleNamespace

    from app.window import MainWindow, _contraband_mark, _contraband_note
    from test_ui_smoke import FakeDataLayer

    # Хелперы: статус -> пометка
    check(_contraband_mark("unknown") == "контрабанда неизвестна",
          "mark('unknown')")
    check(_contraband_mark("prohibited") == "контрабанда",
          "mark('prohibited')")
    check(_contraband_mark("ok") == "" and _contraband_mark(None) == "",
          "mark('ok'/None) — пусто")
    check("отсутствие списка" in _contraband_note("unknown"),
          "note('unknown') — пояснение")
    check("списке запрещённых" in _contraband_note("prohibited"),
          "note('prohibited') — пояснение")
    check(_contraband_note("ok") == "", "note('ok') — пусто")

    # Детали леги цепочки (путь «Сложных маршрутов»)
    leg = SimpleNamespace(step=1, commodity_name="Silver",
                          station_name="Daedalus",
                          system_name="Alpha Centauri", buy_price=10000,
                          sell_price=12500, unit_margin_cr=2500,
                          volume_t=100, profit_cr=250000, distance_ly=4.4,
                          hops=1, time_min=5.0, data_age_h=1.0,
                          age_flag="fresh", source="fast:loops", note=None,
                          contraband="unknown")
    txt = MainWindow._chain_leg_details_text(leg, 1, "Sol", "Abraham Station")
    check("контрабанда неизвестна" in txt,
          "детали леги: 'unknown' помечен: %s" % txt[-160:])
    check("отсутствие списка ≠ разрешение" in txt,
          "детали леги: пояснение «неизвестно ≠ чисто»")
    leg.contraband = "prohibited"
    txt2 = MainWindow._chain_leg_details_text(leg, 1, "Sol", "Abraham Station")
    check("списке запрещённых" in txt2, "детали леги: 'prohibited' помечен")
    leg.contraband = "ok"
    txt3 = MainWindow._chain_leg_details_text(leg, 1, "Sol", "Abraham Station")
    check("контрабанда" not in txt3, "детали леги: 'ok' — без пометки")

    # End-to-end: offline-поиск по кэшу с EDSM-станцией без списка запрещёнок
    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        try:
            date = _now_iso()
            cache = {
                "meta": {"anchor": "Sol", "radius_ly": 30.0,
                         "generated_at": date, "source": "edsm",
                         "stats": {"systems_total": 2, "systems_ok": 2}},
                "anchor": {"name": "Sol",
                           "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                           "distance_ly": 0.0},
                "systems": [
                    {"name": "Sol", "id64": None,
                     "coords": {"x": 0.0, "y": 0.0, "z": 0.0},
                     "distance_ly": 0.0,
                     "stations": [{"id": 1, "name": "Abraham Station",
                                   "type": "Orbis",
                                   "landing_pads": {"large": True,
                                                    "medium": True,
                                                    "small": True},
                                   "market_update_time": date,
                                   "data_date": date,
                                   "prohibited_commodities": ["gold"],
                                   "commodities": [
                                       {"symbol": "silver", "name": "Silver",
                                        "category": "metals",
                                        "buy_price": 10000, "sell_price": 0,
                                        "demand": 0, "supply": 900}]}]},
                    {"name": "Alpha Centauri", "id64": None,
                     "coords": {"x": 4.4, "y": 0.0, "z": 0.0},
                     "distance_ly": 4.4,
                     "stations": [{"id": 2, "name": "Daedalus",
                                   "type": "Coriolis",
                                   "landing_pads": {"large": True,
                                                    "medium": True,
                                                    "small": True},
                                   "market_update_time": date,
                                   "data_date": date,
                                   "commodities": [
                                       {"symbol": "silver", "name": "Silver",
                                        "category": "metals",
                                        "buy_price": 0, "sell_price": 12500,
                                        "demand": 700, "supply": 0}]}]},
                ]}
            p = sync_service.region_cache_path("Sol", 30.0)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(cache), encoding="utf-8")
            s = _settings(economy_mode="offline", player_market_id=128981216)
            win = MainWindow(FakeDataLayer(), s, bridge)
            try:
                win.show()
                check(wait_until(lambda: not win._search_running),
                      "первичный поиск v1 завершился")
                win.run_region_search()
                check(wait_until(
                    lambda: not win._region_running
                    and win.states.currentWidget()
                    is win._region_results_page, timeout=15),
                    "offline-поиск отрендерил результаты")
                cells = [win.region_table.item(r, 2)
                         for r in range(win.region_table.rowCount())]
                texts = [c.text() for c in cells]
                check(any("контрабанда неизвестна" in t for t in texts),
                      "пометка в ячейке (у станции продажи нет списка): %s"
                      % texts)
                tips = [c.toolTip() for c in cells]
                check(any("отсутствие списка" in t for t in tips),
                      "тултип содержит пояснение: %s"
                      % [t[-60:] for t in tips])
                check(not calls, "0 подпроцессов: %s" % calls)
            finally:
                win.close()
        finally:
            restore()


def test_plate3_fits_window(bridge):
    """R3-2 (ревью 05): плашка 3 — сетка до 2 колонок; 4 короткие кнопки
    НЕ выходят за ширину окна (offscreen-замер); тултипы непустые
    (полные тексты действий), слоты живые."""
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        try:
            s = _settings(economy_mode="offline")
            win = MainWindow(FakeDataLayer(), s, bridge)
            try:
                win.resize(1100, 720)
                win.show()
                check(wait_until(lambda: not win._search_running),
                      "первичный поиск v1 завершился")
                ticks = []
                buttons = [
                    ("Радиус +10 ly (до 40)",
                     lambda: ticks.append("radius"), "Тултип радиуса"),
                    ("Синхронизировать регион",
                     lambda: ticks.append("sync"), "Тултип синка"),
                    ("Только сохранённые данные",
                     lambda: ticks.append("mode"), "Тултип режима"),
                    ("Без фильтра возраста",
                     lambda: ticks.append("age"), "Тултип возраста"),
                ]
                # плашка живёт НАД таблицей региональных результатов —
                # видимость корректна только на активной странице v2
                win.states.setCurrentWidget(win._region_results_page)
                win._show_quick_plate("warn", "тест", buttons=buttons)
                check(win.quick_plate.isVisible(), "плашка видима")
                check(win.quick_plate_btns.count() == 4,
                      "4 кнопки на плашке: %d" % win.quick_plate_btns.count())
                # Два ряда: кнопки 0/1 — строка 0, кнопки 2/3 — строка 1
                pos = [win.quick_plate_btns.getItemPosition(i)
                       for i in range(4)]
                check(pos[0][0] == 0 and pos[1][0] == 0
                      and pos[2][0] == 1 and pos[3][0] == 1,
                      "раскладка 2×2: %s" % [(p[0], p[1]) for p in pos])
                # Замер: ширина сетки кнопок влезает в окно (старый
                # горизонтальный ряд 4 длинных подписей — ~2360 px)
                grid_w = win.quick_plate_btns.sizeHint().width()
                check(grid_w + 12 < win.width(),
                      "сетка кнопок %d px + отступы < окно %d px"
                      % (grid_w, win.width()))
                btns = [win.quick_plate_btns.itemAt(i).widget()
                        for i in range(4)]
                check(all(b.toolTip().strip() for b in btns),
                      "у кнопок непустые тултипы")
                check(btns[0].toolTip() == "Тултип радиуса"
                      and btns[3].toolTip() == "Тултип возраста",
                      "явный тултип из кортежа (3-й элемент): %s / %s"
                      % (btns[0].toolTip(), btns[3].toolTip()))
                btns[0].click()
                btns[3].click()
                check(ticks == ["radius", "age"], "слоты кнопок живые: %s"
                      % ticks)
                check(not calls, "плашка — без подпроцессов: %s" % calls)
            finally:
                win.close()
        finally:
            restore()


def test_text_dialog_text_color():
    """R3-3 (ревью 05): просмотрщик текста задаёт явный цвет текста
    (#2b2e33 фон без цвета — чёрный текст в светлой палитре не читается).
    Этап 08 (U5-4): QSS вынесен в хелпер _styled_text_edit/_DIALOG_TEXT_QSS —
    проверка следует за переносом (константа модуля)."""
    from app import window as window_module
    qss = window_module._DIALOG_TEXT_QSS
    check("color:" in qss, "в стиле QTextEdit есть цвет текста")
    check("#e8e8e8" in qss, "конкретное значение цвета на месте")
    check("#2b2e33" in qss and "#565c63" in qss,
          "фон и рамка терминального блока на месте")


def test_cache_read_off_ui_thread(bridge):
    """R1-P2-1 (ревью 05): чтение кэша offline (load_region_cache_any) и
    hybrid-фазы 0 (load_fast_region_cache) — в потоке воркера; UI-поток
    тяжёлого парсинга не делает (идентичность потока)."""
    from app import quick_check
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    main_ident = threading.main_thread().ident
    read_idents = {"offline": [], "fast": []}
    orig_load_any = sync_service.load_region_cache_any
    orig_load_fast = quick_check.load_fast_region_cache
    orig_fe = sync_service.fetch_economy_fast

    def fake_load_any(anchor, radius_ly, **kw):
        read_idents["offline"].append(threading.current_thread().ident)
        return None  # пустое состояние — расчёт не запускается

    def fake_load_fast(anchor, max_age_h=None, **kw):
        read_idents["fast"].append(threading.current_thread().ident)
        return None

    sync_service.load_region_cache_any = fake_load_any
    quick_check.load_fast_region_cache = fake_load_fast
    sync_service.fetch_economy_fast = lambda *a, **k: {
        "status": "ok", "detail": "мок", "duration_s": 0.1,
        "result": {"status": "ok", "detail": "",
                   "loops": {"n": 0, "within": 30, "items": []},
                   "loops_error": None,
                   "verify": {"requested": 0, "attempted": 0, "done": 0,
                              "note": None, "stations": [], "errors": []},
                   "meta": {}}}
    try:
        with tempfile.TemporaryDirectory() as td:
            calls, restore = _isolated_sync(td)
            try:
                # offline-фаза: чтение кэша региона — ВНЕ UI-потока
                s = _settings(economy_mode="offline",
                              player_market_id=128981216)
                win = MainWindow(FakeDataLayer(), s, bridge)
                try:
                    win.show()
                    check(wait_until(lambda: not win._search_running),
                          "первичный поиск v1 завершился")
                    win.run_region_search()
                    check(wait_until(lambda: not win._region_running,
                                     timeout=15),
                          "offline-поиск завершился")
                    check(read_idents["offline"],
                          "чтение кэша offline состоялось")
                    check(all(i != main_ident for i in read_idents["offline"]),
                          "чтение offline — НЕ в UI-потоке: %s"
                          % read_idents["offline"])
                    check(win.states.currentWidget() is win._empty_page,
                          "кэш None -> пустое состояние")
                finally:
                    win.close()
                # hybrid-фаза 0: чтение fast_* — ВНЕ UI-потока
                s2 = _settings(economy_mode="hybrid",
                               player_market_id=128981216)
                win2 = MainWindow(FakeDataLayer(), s2, bridge)
                try:
                    win2.show()
                    check(wait_until(lambda: not win2._search_running),
                          "первичный поиск v1 (hybrid) завершился")
                    win2.run_region_search()
                    check(wait_until(
                        lambda: not win2._region_running
                        and not win2._quick_running, timeout=15),
                        "hybrid-поиск завершился")
                    check(read_idents["fast"],
                          "чтение fast-кэша hybrid состоялось")
                    check(all(i != main_ident for i in read_idents["fast"]),
                          "чтение fast — НЕ в UI-потоке: %s"
                          % read_idents["fast"])
                finally:
                    win2.close()
                check(not calls, "0 сетевых подпроцессов: %s" % calls)
            finally:
                restore()
    finally:
        sync_service.load_region_cache_any = orig_load_any
        quick_check.load_fast_region_cache = orig_load_fast
        sync_service.fetch_economy_fast = orig_fe


def test_sync_error_dialog_detail():
    """R3-1/R3-5 (ревью 05): диалог ошибки синка модуля содержит
    result.detail (обрезанный до 300 символов) + отсылку к логу; без
    detail — прежний текст."""
    from types import SimpleNamespace

    from app import window as window_module
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    shown = []

    class FakeMessageBox:
        @staticmethod
        def warning(parent, title, text):
            shown.append((title, text))

    orig_mb = window_module.QMessageBox
    window_module.QMessageBox = FakeMessageBox
    try:
        with tempfile.TemporaryDirectory() as td:
            calls, restore = _isolated_sync(td)
            try:
                s = _settings()
                win = MainWindow(FakeDataLayer(), s, None)
                try:
                    win._on_sync_finished(SimpleNamespace(
                        module="spansh_economy", status="error", rc=-1,
                        duration_s=1.0,
                        detail="Python не найден в PATH: 'python'"))
                    check(shown, "диалог ошибки показан")
                    _, text = shown[-1]
                    check("Python не найден в PATH" in text,
                          "detail в тексте диалога: %s" % text)
                    check("logs/app.log" in text,
                          "отсылка к логу сохранена")
                    # длинный detail — обрезка до 300 символов
                    shown.clear()
                    win._on_sync_finished(SimpleNamespace(
                        module="spansh_economy", status="error", rc=1,
                        duration_s=1.0, detail="x" * 500))
                    _, text2 = shown[-1]
                    check("x" * 300 in text2 and "x" * 301 not in text2,
                          "detail обрезан до 300 символов")
                    # без detail — прежний текст (rc + лог)
                    shown.clear()
                    win._on_sync_finished(SimpleNamespace(
                        module="spansh_economy", status="error", rc=2,
                        duration_s=1.0, detail=None))
                    _, text3 = shown[-1]
                    check("rc=2" in text3 and "logs/app.log" in text3
                          and "None" not in text3,
                          "без detail — прежний текст: %s" % text3)
                    check(not calls, "диалог — без подпроцессов: %s" % calls)
                finally:
                    win.close()
            finally:
                restore()
    finally:
        window_module.QMessageBox = orig_mb


def test_mark_app_quitting_before_terminate():
    """R1-P2-2 (ревью 05): при остановке по aboutToQuit окно вызывает
    sync_service.mark_app_quitting() ПЕРЕД terminate_active() (контракт:
    без аргументов, идемпотентный, не бросает; механизм — E5)."""
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    order = []
    orig_term = getattr(sync_service, "terminate_active", None)
    orig_mark = getattr(sync_service, "mark_app_quitting", None)

    def fake_term():
        order.append("terminate_active")

    def fake_mark():
        order.append("mark_app_quitting")

    sync_service.terminate_active = fake_term
    sync_service.mark_app_quitting = fake_mark
    try:
        win = MainWindow(FakeDataLayer(),
                         _settings(economy_mode="offline"), None)
        try:
            win._stop_timers_on_quit()
            check(order == ["mark_app_quitting", "terminate_active"],
                  "порядок: mark_app_quitting ПЕРЕД terminate_active: %s"
                  % order)
        finally:
            win.close()
    finally:
        if orig_term is None:
            try:
                del sync_service.terminate_active
            except AttributeError:
                pass
        else:
            sync_service.terminate_active = orig_term
        if orig_mark is None:
            try:
                del sync_service.mark_app_quitting
            except AttributeError:
                pass
        else:
            sync_service.mark_app_quitting = orig_mark


# ---------------------------------------------------------------- запуск


def main():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])

    test_price_ts_age_filter()
    test_contraband_default_off()
    test_prohibited_null_semantics()  # follow-up ревью 05 (дыра R2-01/R2-02)
    test_acceptance_scans()

    from app.main import SyncBridge
    bridge = SyncBridge(app)
    test_mode_persistence(bridge)
    test_offline_zero_subprocess(bridge)
    test_offline_uses_disk_cache(bridge)
    test_hybrid_no_auto_fetch_region(bridge)
    test_fallback_plate_and_button(bridge)
    test_fallback_empty_state_no_saved(bridge)
    test_cargo_recalc_without_network(bridge)
    test_sync_tab_fast_row(bridge)
    # FIX-1/2b/4 (QA-plan-02-r1): TTL-шлюз, terminate при aboutToQuit,
    # регрессионные якоря §1.12
    test_ttl_second_search_no_network(bridge)
    test_hybrid_writes_fast_tables_only(bridge)
    test_loop_anchor_distance_shown(bridge)
    test_thin_loops_offers_suggestions(bridge)
    test_mode_switch_during_job_poll(bridge)
    test_mode_switch_during_running_sync(bridge)
    # Правки ревью 05 (E3): R2-01/R2-02/R3-2/R3-3/R1-P2-1/R3-1/R1-P2-2
    test_sync_first_supplements_fast_cache(bridge)
    test_contraband_mark_in_region_table(bridge)
    test_plate3_fits_window(bridge)
    test_text_dialog_text_color()
    test_cache_read_off_ui_thread(bridge)
    test_sync_error_dialog_detail()
    test_mark_app_quitting_before_terminate()
    # aboutToQuit-эмиссия — последней (задевает все созданные окна)
    test_terminate_on_about_quit()

    print("OK test_ui_economy_modes: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())