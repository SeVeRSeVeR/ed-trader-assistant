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
                check(wait_until(lambda: not win._region_running),
                      "offline-поиск завершился синхронно (воркер не нужен)")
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


def _seed_fast_cache(td, systems):
    from app import cache_db
    db = sync_service.local_cache_db_path()
    db.parent.mkdir(parents=True, exist_ok=True)
    cache_db.upsert_fast_prices(db, systems, source="spansh_station")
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


# ---------------------------------------------------------------- запуск


def main():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])

    test_price_ts_age_filter()
    test_contraband_default_off()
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

    print("OK test_ui_economy_modes: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())