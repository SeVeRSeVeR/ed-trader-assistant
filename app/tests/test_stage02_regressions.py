"""Регресс-тесты задачи 2C этапа 02 (минимальный список 1–8, вердикт §1.8).

Закрывает дыры покрытия, оставленные тестами 2A/2B (их хелперы — только
чтение/импорт, файлы 2A/2B НЕ меняются):
  1. offline + ПРОСРОЧЕННЫЙ региональный кэш (30 дней): 0 сетевых
     подпроцессов, возраст данных показан честно, кнопка восстановлена
     (п.2 списка; якорный тест 2B проверял пустой и СВЕЖИЙ кэш);
  2. §1.8 п.3 (арбитраж E): смена трюма на вкладке «Сложные маршруты» —
     повторный build_chains БЕЗ сети (0 подпроцессов), честная метка
     «пересчитано по новым параметрам без сети», объём лёг ограничен трюмом;
  3. chain_engine.py — ЧИСТАЯ функция: http/urllib/socket/subprocess-импортов
     в исходнике нет (скан); прибыль цикла ровно пропорциональна трюму,
     когда объём ограничен трюмом (не капитаном/складом);
  4. quick_check.normalize_loops — ЛОКАЛЬНЫЙ пересчёт loops-кандидатов:
     прибыль и объём пропорциональны трюму, сеть не нужна.

Сеть — ТОЛЬКО моки: счётчик подпроцессов sync_service + мок fetch_region_data.
Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_stage02_regressions.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen и временные
ED_TRADER_USER_DATA/ED_JOURNAL_DIR до импорта PySide6/app).
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ISOLATION_TMP = tempfile.mkdtemp(prefix="ed_stage02_reg_")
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


# Хелперы тестов 2A/2B — ТОЛЬКО импорт (чужие файлы не меняются):
#   wait_until/_settings/_isolated_sync/_synth_loops — test_ui_economy_modes
#   synth_cache/_chain_params — test_ui_region_chains
#   golden_region/_cfg/NOW — test_chain_engine
from test_ui_economy_modes import (wait_until, _settings, _isolated_sync,
                                   _synth_loops)
from test_ui_region_chains import synth_cache, _chain_params
from test_chain_engine import golden_region, _cfg, NOW
from app import sync_service


def _stale_cache_iso(days: int) -> str:
    return (datetime.now(timezone.utc)
            - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------- 1. offline + стухший кэш (п.2)


def test_offline_stale_region_cache_zero_subprocess(bridge):
    """Offline при ПРОСРОЧЕННОМ кэше региона (30 дней): данные всё равно
    берутся С ДИСКА (load_region_cache_any — возраст любой), сети 0, возраст
    показан честно («синк …»), кнопка поиска восстановлена."""
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        win = None
        try:
            old = _stale_cache_iso(30)
            cache = {
                "meta": {"anchor": "Sol", "radius_ly": 30.0,
                         "generated_at": old, "source": "edsm",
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
                                   "market_update_time": old,
                                   "data_date": old,
                                   "commodities": [
                                       {"symbol": "platinum",
                                        "name": "Platinum",
                                        "category": "metals",
                                        "buy_price": 30000, "sell_price": 0,
                                        "demand": 0, "supply": 500},
                                       {"symbol": "silver", "name": "Silver",
                                        "category": "metals",
                                        "buy_price": 10000,
                                        "sell_price": 12500,
                                        "demand": 0, "supply": 900}]}]},
                    {"name": "Alpha Centauri", "id64": None,
                     "coords": {"x": 4.4, "y": 0.0, "z": 0.0},
                     "distance_ly": 4.4,
                     "stations": [{"id": 2, "name": "Daedalus",
                                   "type": "Coriolis",
                                   "landing_pads": {"large": True,
                                                    "medium": True,
                                                    "small": True},
                                   "market_update_time": old,
                                   "data_date": old,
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
                ],
            }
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
                      "offline-поиск по стухшему кэшу отрендерил результаты")
                check(not calls,
                      "offline + кэш 30 дней: 0 сетевых подпроцессов: %s"
                      % calls)
                check(len(win._region_offers) > 0,
                      "контракты из стухшего кэша показаны: %d"
                      % len(win._region_offers))
                note = win.region_note_label.text().lower()
                check("сохранённые данные" in note,
                      "честная метка источника: %s" % note[:140])
                # Этап 08 (T5/U3-5): «синк» → «синхронизация» в пользовательских
                # строках — проверка синхронно с кодом
                check("синхронизация" in note,
                      "возраст данных показан честно: %s" % note[:140])
                check(win.region_search_btn.isEnabled(),
                      "кнопка поиска восстановлена")
            finally:
                win.close()
        finally:
            restore()


# --------------------- 2. смена трюма -> пересчёт ЦЕПОЧЕК без сети (§1.8 п.3)


def test_chains_cargo_recalc_without_network(bridge):
    """Вкладка «Сложные маршруты»: после построения цепочек смена трюма
    (spin 30 -> 15) запускает ПОВТОРНЫЙ build_chains по уже загруженному
    кэшу — 0 подпроцессов, прибыль убывает, объём лёг <= нового трюма,
    честная метка автопересчёта."""
    from app.window import MainWindow
    from test_ui_smoke import FakeDataLayer

    with tempfile.TemporaryDirectory() as td:
        calls, restore = _isolated_sync(td)
        try:
            s = _settings(economy_mode="sync_first")
            win = MainWindow(FakeDataLayer(), s, bridge)
            try:
                win.show()
                check(wait_until(lambda: not win._search_running),
                      "первичный поиск v1 завершился")
                # кэша региона нет -> цепочка запоминается как pending
                win._last_region = None
                win._last_region_params = None
                win._start_chain_build(dict(_chain_params()))
                check(win._pending_chain is not None,
                      "нет кэша -> pending-цепочка запомнена")
                # региональный поиск (мок fetch_region_data) -> автопостроение
                orig_fetch = sync_service.fetch_region_data
                sync_service.fetch_region_data = \
                    lambda anchor, radius_ly, timeout_s=sync_service.REGION_TIMEOUT_S: {
                        "status": "ok", "cache": synth_cache(),
                        "detail": "", "duration_s": 0.0}
                try:
                    win.run_region_search()
                    check(wait_until(
                        lambda: not win._region_running
                        and not win._chain_running, timeout=15),
                        "регион-синк + первичное построение цепочек")
                    check(win._chains and win._chains[0].total_profit_cr > 0,
                          "цепочки построены (прибыль %s)"
                          % (win._chains[0].total_profit_cr
                             if win._chains else 0))
                    check(not calls,
                          "0 подпроцессов после первичного построения: %s"
                          % calls)
                    profit0 = win._chains[0].total_profit_cr
                    # смена трюма 30 -> 15 т: дебаунс-автопересчёт ЛОКАЛЬНО
                    win.search_cargo_spin.setValue(15)
                    win._recalc_timer.stop()
                    win._auto_rerun_filtered()
                    check(wait_until(lambda: not win._chain_running,
                                     timeout=15),
                          "пересчёт цепочек по новому трюму завершился")
                    profit1 = win._chains[0].total_profit_cr
                    check(0 < profit1 < profit0,
                          "прибыль уменьшилась при трюме 15 т: %s -> %s"
                          % (profit0, profit1))
                    vols = [leg.volume_t for leg in win._chains[0].legs]
                    check(all(v <= 15 for v in vols),
                          "объём лёг ограничен трюмом: %s" % vols)
                    check(not calls,
                          "пересчёт БЕЗ сети: подпроцессов %d" % len(calls))
                    check("пересчитано по новым параметрам без сети"
                          in win.chain_age_label.text(),
                          "честная метка автопересчёта: %s"
                          % win.chain_age_label.text()[:160])
                    check(win.tabs.currentWidget() is win.chains_tab,
                          "остались на вкладке «Сложные маршруты»")
                    check(win.chain_copy_btn.isEnabled(),
                          "кнопка копирования активна")
                finally:
                    sync_service.fetch_region_data = orig_fetch
            finally:
                win.close()
        finally:
            restore()


# ------------------- 3. chain_engine — чистая функция + пропорциональность


def test_chain_engine_pure_and_cargo_proportional():
    """Скан исходника: chain_engine.py без http/socket/subprocess-импортов.
    Числа: profit цикла ровно пропорциональна трюму, когда объём ограничен
    трюмом (golden-регион: 4200 CR при 30 т -> 2100 CR при 15 т)."""
    import re
    src = (ROOT / "app" / "chain_engine.py").read_text(encoding="utf-8")
    for banned in ("import urllib", "import requests", "import socket",
                   "import http.client", "import subprocess",
                   "from urllib", "from requests", "from socket",
                   "from http", "from subprocess"):
        check(banned not in src,
              "chain_engine.py: нет «%s» (чистая функция)" % banned)
    check(not re.search(r"[\u4e00-\u9fff\u3040-\u30ff]", src),
          "chain_engine.py: CJK-символов нет")

    from app.chain_engine import build_chains
    region = golden_region()
    full = build_chains(region, _cfg(n_legs=3, cargo_max_t=30.0,
                                     capital_cr=10_000_000), NOW)
    half = build_chains(region, _cfg(n_legs=3, cargo_max_t=15.0,
                                     capital_cr=10_000_000), NOW)
    check(full and half, "обе конфигурации дали цепочки")
    p_full = full[0].total_profit_cr
    p_half = half[0].total_profit_cr
    check(p_full == 4200, "golden-петля 30 т: 4200 CR (получено %s)" % p_full)
    check(abs(p_half * 2 - p_full) <= 2,
          "прибыль пропорциональна трюму: %s -> %s" % (p_full, p_half))
    check(abs(full[0].total_time_min - half[0].total_time_min) < 0.01,
          "время не зависит от трюма: %s vs %s мин"
          % (full[0].total_time_min, half[0].total_time_min))
    vols = [leg.volume_t for leg in half[0].legs]
    check(all(v <= 15 for v in vols),
          "объём лёг <= трюма 15 т: %s" % vols)
    check(any(v == 15 for v in vols),
          "хотя бы одна лега упёрлась в трюм: %s" % vols)


# ---------------- 4. normalize_loops — локальный пересчёт петель (п.6)


def test_normalize_loops_cargo_proportional():
    """quick_check.normalize_loops: volume=min(трюм, capital//buy, …) —
    прибыль и объём пропорциональны трюму; функция локальна (сети нет)."""
    from app import quick_check
    from app.trade_engine import TradeConfig

    loops = _synth_loops()
    cfg30 = TradeConfig(ship_name="T", cargo_max_t=30, pad_size="M",
                        capital_cr=1_000_000)
    cfg15 = TradeConfig(ship_name="T", cargo_max_t=15, pad_size="M",
                        capital_cr=1_000_000)
    out30 = quick_check.normalize_loops(loops, cfg30)
    out15 = quick_check.normalize_loops(loops, cfg15)
    check(out30["rows"] and out15["rows"],
          "обе конфигурации дали строки петель")
    o30 = out30["rows"][0][0]
    o15 = out15["rows"][0][0]
    check(o30.volume_t == 30 and o15.volume_t == 15,
          "объём = трюм (не капитан/склад): %s vs %s"
          % (o30.volume_t, o15.volume_t))
    check(o30.profit_cr == 2 * o15.profit_cr,
          "прибыль пропорциональна трюму: %s vs %s"
          % (o30.profit_cr, o15.profit_cr))
    check(o30.profit_cr == 30 * (6500 - 5000),
          "прибыль = volume*(sell-buy) без учёта profit Spansh: %s"
          % o30.profit_cr)


# ---------------------------------------------------------------- запуск


def main():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])

    test_chain_engine_pure_and_cargo_proportional()
    test_normalize_loops_cargo_proportional()

    from app.main import SyncBridge
    bridge = SyncBridge(app)
    test_offline_stale_region_cache_zero_subprocess(bridge)
    test_chains_cargo_recalc_without_network(bridge)

    print("OK test_stage02_regressions: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())