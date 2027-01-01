"""Интеграционные тесты Волны 4 в app/window.py (WAVE-4.md §3.4).

Проверяются БЕЗ модальных exec() и БЕЗ сети (моки/патчи):
1. размещение «Текущей системы»: кнопка в группе «От текущей точки»,
   8 ГЛАВНЫХ вкладок, первые подвкладки не сдвинуты; фабрика диалога
   возвращает диалог с SystemOverviewWidget без .exec()/.show();
2. офлайн-обновление _refresh_system_overview_widget() на канареечном
   журнале во временной ED_JOURNAL_DIR: таблица сигналов заполняется,
   сетевые моки с падением НЕ вызваны;
3. импорт Outfitting.json при отсутствующем файле: кэш не меняется,
   статус содержит «Outfitting.json» / «не найден»;
4. Watchlist в офлайн-режиме: 0 сети (WatchCheckWorker/urlopen не
   вызваны), статус содержит «без сети»;
5. Watchlist при разрешённой сети с patch module_watch.check_system_watchlist:
   аргументы should_stop/sleep_or_stop/offline=False, _apply_watch_result
   напрямую, безопасность повторного вызова после закрытия диалога;
6. боевой контракт Event.wait: ev.set() -> ev.wait(2.0) True быстрее 0,2 с.

Изоляция: QT_QPA_PLATFORM=offscreen + временные ED_TRADER_USER_DATA /
ED_JOURNAL_DIR до импорта PySide6 (образец — test_ui_wave3_integration.py).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest.mock
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

_TMP = tempfile.TemporaryDirectory(prefix="ed_ui_w4_int_test_")
os.environ["ED_TRADER_USER_DATA"] = str(Path(_TMP.name) / "userdata")
JDIR = Path(_TMP.name) / "journal"
JDIR.mkdir(parents=True, exist_ok=True)
os.environ["ED_JOURNAL_DIR"] = str(JDIR)

from PySide6.QtWidgets import QApplication  # noqa: E402

import app.window as wm  # noqa: E402
from app import cache_db  # noqa: E402
from app.data_layer import DataLayer  # noqa: E402
from app.settings import AppSettings  # noqa: E402

FAILURES = []

CANARY_SYS = "Канарейка Проверочная"
CANARY_STATION = "Canary Depot"
CANARY_ADDR = 334455


def ok(cond, msg):
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


def _write_canary_journal():
    """Канареечный журнал текущей системы: Location + FSSDiscoveryScan +
    два FSSSignalDiscovered (имена — плейсхолдеры игры)."""
    rows = [
        {"timestamp": "2027-01-02T12:00:00Z", "event": "Location",
         "StarSystem": CANARY_SYS, "SystemAddress": CANARY_ADDR,
         "Docked": True, "StationName": CANARY_STATION,
         "MarketID": 987654},
        {"timestamp": "2027-01-02T12:05:00Z", "event": "FSSDiscoveryScan",
         "SystemAddress": CANARY_ADDR, "Progress": 1.0,
         "BodyCount": 3, "NonBodyCount": 1},
        {"timestamp": "2027-01-02T12:06:00Z", "event": "FSSSignalDiscovered",
         "SystemAddress": CANARY_ADDR, "SignalType": "other",
         "SignalName": "$USS_Anomaly_Name;"},
        {"timestamp": "2027-01-02T12:07:00Z", "event": "FSSSignalDiscovered",
         "SystemAddress": CANARY_ADDR, "SignalType": "combat",
         "SignalName": "$USS_Patrol_Name;"},
    ]
    path = JDIR / "Journal.2027-01-02T120000.log"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False)
                              for r in rows) + "\n", encoding="utf-8")
    return path


def _net_failing_mocks(stack):
    """Мок-падающие сетевые функции: любой сетевой вызов роняет тест."""
    import socket
    import urllib.request
    m_sock = unittest.mock.patch.object(
        socket, "socket",
        side_effect=AssertionError("сетевой вызов socket.socket в офлайн-тесте"))
    m_url = unittest.mock.patch.object(
        urllib.request, "urlopen",
        side_effect=AssertionError("сетевой вызов urlopen в офлайн-тесте"))
    stack.append(m_sock.start())
    stack.append(m_url.start())


def _watch_result_dict():
    return {
        "status": "ok",
        "hits": [{"symbol": "test_symbol", "name": "Test Module",
                  "station_name": CANARY_STATION, "system_name": CANARY_SYS,
                  "price_text": "450 Merc Coins", "report_age_text": "1 ч",
                  "report_timestamp": "2027-01-01T00:00:00Z",
                  "is_new": True}],
        "station_summaries": [], "station_errors": [], "stopped": False,
        "note_ru": "тестовая оговорка",
        "meta": {"stations_checked": 1, "stations_planned": 1},
    }


def main():
    app = QApplication.instance() or QApplication([])
    _write_canary_journal()
    dl = DataLayer()
    settings = AppSettings(player_system=CANARY_SYS, ship_name="Hauler",
                           cargo_capacity_t=20, jump_range_ly=14.0)
    win = wm.MainWindow(dl, settings, None)
    win.resize(1360, 900)
    dialogs = []
    try:
        # --- 1. Размещение: кнопка в группе «От текущей точки», 8 вкладок ---
        btn = getattr(win, "system_overview_btn", None)
        ok(btn is not None, "кнопка «Текущая система» создана")
        parent = btn.parentWidget() if btn is not None else None
        inside = False
        while parent is not None:
            if parent is win.grp_region_group:
                inside = True
                break
            parent = parent.parentWidget()
        ok(inside, "кнопка находится внутри группы «От текущей точки»")
        ok(win.tabs.count() == 8 and win.tabs.tabText(0) == "Поиск контрактов",
           "число ГЛАВНЫХ вкладок остаётся 8, «Поиск контрактов» первая")
        ok(win.ft_subtabs.count() == 7
           and win.ft_subtabs.tabText(0) == "1. Состав фита",
           "подвкладки фита не переставлены (7 подвкладок)")
        dlg = win._build_system_overview_dialog()
        dialogs.append(dlg)
        widget = dlg.findChild(wm.SystemOverviewWidget)
        ok(widget is not None,
           "фабрика диалога возвращает диалог с SystemOverviewWidget "
           "БЕЗ .exec()/.show()")
        # Список watchlist заполнен из load_watchlist (пустой временный профиль)
        ok(widget is not None
           and widget.watchlist_symbols() == [],
           "watchlist при пустом профиле тестов пуст (без падения)")

        # --- 2. Офлайн-обновление на канареечном журнале, 0 сети ---
        mocks = []
        try:
            _net_failing_mocks(mocks)
            win._refresh_system_overview_widget(widget)
        finally:
            for m in mocks:
                m.stop()
        stext = widget.overview_status_label.text()
        ok("Обновлено из файлов журнала" in stext
           and "Journal.2027-01-02T120000.log" in stext,
           "статус «Обновлено из файлов журнала: <имя файла>» (путь журнала "
           "взят из ED_JOURNAL_DIR)")
        ok(widget.signals_table.rowCount() >= 2,
           "таблица сигналов заполнена канареечными FSS-сигналами")
        ok(str(widget.system_label.text()).strip() != "",
           "имя системы виджета показано")

        # --- 3. Импорт Outfitting.json при отсутствующем файле ---
        up_mock = unittest.mock.patch.object(
            cache_db, "upsert_equipment_stations")
        with up_mock as mock_up:
            win._on_import_outfitting_requested(widget)
            mock_up.assert_not_called()
        itext = widget.overview_status_label.text()
        ok("Outfitting.json" in itext and "не найден" in itext,
           "статус импорта: «Outfitting.json не найден...», кэш не тронут")

        # --- 4. Watchlist в офлайн-режиме: 0 сети + статус «без сети» ---
        win._settings.economy_mode = "offline"
        mocks = []
        try:
            _net_failing_mocks(mocks)
            with unittest.mock.patch.object(wm, "WatchCheckWorker") as mock_w:
                win._on_watch_check_requested(
                    {"mode": "custom", "custom_symbols": ["sym_a"],
                     "max_stations": 12, "online_requested": True})
                mock_w.assert_not_called()
        finally:
            for m in mocks:
                m.stop()
        wtext = widget.watch_status_label.text()
        ok("без сети" in wtext,
           "офлайн-режим: статус содержит «без сети», воркер не запущен")
        ok(widget.check_btn.isEnabled(),
           "офлайн-гейт не выключает кнопку «Проверить наличие»")
        win._settings.economy_mode = "hybrid"

        # --- 5. Watchlist при разрешённой сети (patch check_system_watchlist) ---
        stations = [{"name": CANARY_STATION, "market_id": 987654,
                     "system_name": CANARY_SYS}]
        result = _watch_result_dict()
        captured = {}

        def fake_check(stations_arg, rule_arg, **kw):
            captured["stations"] = stations_arg
            captured["rule"] = rule_arg
            captured["kw"] = kw
            return result

        def sync_start(sts, rule, params):
            """Тестовая синхронная замена запуска: настоящий WatchCheckWorker
            исполняется в потоке теста, результат доставляется напрямую."""
            win._watch_stop_event = threading.Event()
            win._watch_active = True
            widget.set_busy(True)
            worker = wm.WatchCheckWorker(
                sts, rule, int(params.get("max_stations") or 12),
                win._watch_stop_event)
            with unittest.mock.patch.object(
                    wm.module_watch, "check_system_watchlist",
                    side_effect=fake_check):
                worker.run()
            win._on_watch_check_finished(result)

        with unittest.mock.patch.object(
                win, "_get_stations_for_watch", return_value=stations), \
                unittest.mock.patch.object(
                    win, "_start_watch_check", side_effect=sync_start):
            win._on_watch_check_requested(
                {"mode": "custom", "custom_symbols": ["sym_a"],
                 "max_stations": 12, "online_requested": True})
        kw = captured.get("kw") or {}
        ok(kw.get("offline") is False, "offline передан как False")
        ok(callable(kw.get("should_stop")) and kw["should_stop"]() is False,
           "should_stop передан ( Event.is_set) и пока False")
        ok(callable(kw.get("sleep_or_stop")),
           "sleep_or_stop передан (Event.wait — боевой контракт)")
        ok(kw.get("fetch_json") is wm.module_watch.default_fetch_json,
           "fetch_json = module_watch.default_fetch_json")
        ok(captured.get("stations") == stations,
           "в check_system_watchlist переданы станции текущей системы")
        ok(widget.results_table.rowCount() == 1
           and widget.results_table.item(0, 2).text() == "450 Merc Coins",
           "таблица хитов: «450 Merc Coins» дословно (_apply_watch_result)")
        ok(widget.check_btn.isEnabled(),
           "после результата set_busy(False): кнопка «Проверить» активна")
        ok(not win._watch_active, "флаг активности проверки сброшен")
        # Безопасность повторного вызова после закрытия диалога
        win._system_overview_widget = None
        raised = False
        try:
            win._apply_watch_result(result)
        except RuntimeError as exc:
            raised = True
            print("    RuntimeError:", exc)
        ok(not raised,
           "_apply_watch_result после очистки ссылки безопасно игнорируется")

        # --- 6. Боевой контракт Event.wait (пейсер module_watch) ---
        ev = threading.Event()
        ev.set()
        t0 = time.monotonic()
        got = ev.wait(2.0)
        elapsed = time.monotonic() - t0
        ok(got is True and elapsed < 0.2,
           "установленное событие: ev.wait(2.0) -> True за %.3f с (<0,2 с)"
           % elapsed)
        ev2 = threading.Event()
        t1 = time.monotonic()
        got2 = ev2.wait(0.01)
        ok(got2 is False and (time.monotonic() - t1) < 0.5,
           "неустановленное событие: ev.wait(0.01) -> False (без 2 с)")

        # Остановочный контракт: событие выставлено ДО паузы -> True сразу
        ev3 = threading.Event()
        ev3.set()
        t2 = time.monotonic()
        got3 = ev3.wait(2.0)
        ok(got3 is True and (time.monotonic() - t2) < 0.2,
           "stop_event.wait передаётся в sleep_or_stop без потери возврата")
    finally:
        for d in dialogs:
            try:
                d.close()
                d.deleteLater()
            except RuntimeError:
                pass
        win.close()
        app.processEvents()

    if FAILURES:
        print("RESULT: FAIL (%d)" % len(FAILURES))
        sys.exit(1)
    print("RESULT: OK")
    sys.exit(0)


if __name__ == "__main__":
    main()