"""Self-check smoke-тест UI-слоя (пакет C, 06a §2): offscreen, БЕЗ реального GUI.

Запуск из корня проекта:
    QT_QPA_PLATFORM=offscreen python app/tests/test_ui_smoke.py
(тест сам выставляет QT_QPA_PLATFORM=offscreen до импорта PySide6 — headless-safe).

Проверяется: окно рендерит таблицу на синтетических контрактах (сортировка по
CR/час, цветовая маркировка возраста M2), дисклеймер M5, состояния
loading/error/empty не падают, меню трея строится (иконка — runtime QPixmap),
вкладка «Синхронизация» и «Настройки» живут, SyncBridge не блокирует,
в UI-файлах нет сетевых импортов (offline-first).

Данные — фейковый DataLayer (duck-typing по фактическим сигнатурам app/data_layer;
датаклассы берутся НАПРЯМУЮ из app.data_layer — сигнатуры гарантированно верны).
Реальный app/settings.json НЕ трогается (save_settings патчится).
"""
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

CHECKS = 0


def check(cond, msg):
    global CHECKS
    assert cond, "FAIL: %s" % msg
    CHECKS += 1


def wait_until(cond, timeout=10.0):
    """Прокачиваем событийный цикл до cond или таймаута (воркеры в QThreadPool)."""
    from PySide6.QtWidgets import QApplication
    t0 = time.time()
    while not cond() and time.time() - t0 < timeout:
        QApplication.processEvents()
        time.sleep(0.01)
    return cond()


# --- синтетические данные (свежие: возраст <6 ч -> age_flag 'fresh') ---

DATA_DATE = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime(
    "%Y-%m-%dT%H:%M:%SZ")


def _station(station_id, name):
    from app.data_layer import StationInfo
    return StationInfo(
        station_id=station_id, system_id64=100, station_name=name,
        station_type="Orbis",
        pads_large=True, pads_medium=True, pads_small=True,
        market_update_time=DATA_DATE, update_time_valid=True,
        data_date=DATA_DATE, source="test", verified_at=DATA_DATE)


def _row(station_id, station_name, symbol, commodity, category,
         buy_price, sell_price, supply, demand):
    from app.data_layer import MarketRow
    return MarketRow(
        system_id64=100, station_id=station_id, station_name=station_name,
        symbol=symbol, commodity_name=commodity, category=category,
        buy_price=buy_price, sell_price=sell_price, supply=supply,
        demand=demand, data_date=DATA_DATE, source="test",
        verified_at=DATA_DATE)


def fake_rows():
    A, B = _station(1, "Alpha Hub"), _station(2, "Beta Port")
    rows = [
        # прибыльные: Platinum (supply/demand = 0 -> ∞), Silver, Gold
        _row(1, "Alpha Hub", "Platinum", "Platinum", "Metals",
             30000, 0, 0, 0),
        _row(2, "Beta Port", "Platinum", "Platinum", "Metals",
             0, 40000, 0, 0),
        _row(1, "Alpha Hub", "Silver", "Silver", "Metals",
             10000, 0, 100, 0),
        _row(2, "Beta Port", "Silver", "Silver", "Metals",
             0, 12000, 0, 100),
        _row(1, "Alpha Hub", "Gold", "Gold", "Metals",
             5000, 0, 50, 0),
        _row(2, "Beta Port", "Gold", "Gold", "Metals",
             0, 6500, 0, 50),
        # убыточная пара — должна отсеяться движком
        _row(1, "Alpha Hub", "Copper", "Copper", "Metals",
             900, 0, 10, 0),
        _row(2, "Beta Port", "Copper", "Copper", "Metals",
             0, 800, 0, 10),
    ]
    return A, B, rows


def unprofitable_rows():
    A, B = _station(1, "Alpha Hub"), _station(2, "Beta Port")
    rows = [
        _row(1, "Alpha Hub", "Silver", "Silver", "Metals",
             10000, 0, 10, 0),
        _row(2, "Beta Port", "Silver", "Silver", "Metals",
             0, 9000, 0, 10),
    ]
    return A, B, rows


class FakeDataLayer:
    """Duck-typed DataLayer: те же методы, что у app.data_layer.DataLayer."""

    def __init__(self, rows_factory=fake_rows, fail_on_search=False):
        self._rows_factory = rows_factory
        self._fail_on_search = fail_on_search
        self.closed = False

    def get_ships(self):
        from app.data_layer import ShipInfo
        return [ShipInfo("Adder", "S", 30, 72_000, "test", DATA_DATE),
                ShipInfo("Type-6 Transporter", "M", 34, 724_900, "test",
                         DATA_DATE)]

    def get_ship(self, name):
        return next((s for s in self.get_ships() if s.name == name), None)

    def get_commodity_categories(self):
        return ["Metals"]

    def get_systems(self):
        from app.data_layer import SystemInfo
        return [SystemInfo(100, "Sol", None, None, None, "High Security",
                           DATA_DATE, "test", DATA_DATE)]

    def get_stations(self, system_id64=None):
        a, b, _ = self._rows_factory()
        return [a, b]

    def get_market_rows(self, system_id64=None):
        if self._fail_on_search:
            from app.data_layer import DataLayerError
            raise DataLayerError("имитация отказа ed.db — выполните sync")
        _, _, rows = self._rows_factory()
        return rows

    def get_stations_with_bad_update_time(self):
        return []

    def get_sync_state(self):
        return {}

    def get_economy_data_date(self):
        return DATA_DATE

    def get_system_names(self):
        return ["Sol"]

    def close(self):
        self.closed = True


def main():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])

    from app.data_layer import DataLayerError  # noqa: F401 (проверка импорта)
    from app.settings import default_settings
    from app.window import AGE_COLORS, MainWindow

    # --- 1. loading-состояние до первого поиска ---
    settings = default_settings()
    data = FakeDataLayer()
    from app.main import SyncBridge
    bridge = SyncBridge(app)
    win = MainWindow(data, settings, bridge)
    check(win.states.currentWidget() is win._busy_page,
          "начальное состояние — loading (спиннер «Читаем ed.db…»)")
    tabs = [win.tabs.tabText(i) for i in range(win.tabs.count())]
    check(tabs == ["Поиск контрактов", "Синхронизация", "Настройки"],
          "три вкладки на месте: %s" % tabs)

    # --- 2. показать окно -> автопоиск -> таблица на синтетике ---
    win.show()
    check(wait_until(lambda: not win._search_running),
          "поиск в QThreadPool завершился (UI не блокировался)")
    check(win.states.currentWidget() is win._results_page,
          "после поиска — страница результатов")
    check(win.results_table.rowCount() == 3,
          "3 прибыльных контракта (убыточная пара отсеялась), получено %d"
          % win.results_table.rowCount())
    first_commodity = win.results_table.item(0, 1).text()
    check("Platinum" in first_commodity,
          "сортировка по CR/час: Platinum (300 000 CR) первый: %s"
          % first_commodity)
    age_item = win.results_table.item(0, 7)
    check(age_item.foreground().color().name() == AGE_COLORS["fresh"],
          "цветовая маркировка возраста fresh (M2): %s"
          % age_item.foreground().color().name())
    check("свежие" in age_item.text(), "подпись возраста: %s" % age_item.text())

    # --- 3. дисклеймер M5 ---
    disc = win.disclaimer.text()
    check(DATA_DATE in disc, "дисклеймер содержит data_date: %s" % disc[:80])
    check("синхронизированные системы (1)" in disc,
          "дисклеймер «вся вселенная» = синхронизированные системы")

    # --- 4. детали контракта (двойной клик -> формула с подстановкой) ---
    offer = win._offers[0]
    details = MainWindow._offer_details_text(offer)
    check("300000" in details and "CR/час" in details,
          "детали: формула с числами (%d CR)" % offer.profit_cr)
    check("test" in details and DATA_DATE in details,
          "детали: provenance (source/data_date)")

    # --- 5. вкладка «Синхронизация» ---
    win.tabs.setCurrentIndex(1)
    check(win.sync_table.rowCount() == 6,
          "таблица модулей: 6 строк статусов")
    check("Возраст данных экономики" in win.economy_age_label.text()
          or "синхронизацию" in win.economy_age_label.text(),
          "возраст экономики отображён: %s" % win.economy_age_label.text())
    check("Фоновая синхронизация" in win.bg_status_label.text(),
          "статус фонового потока: %s" % win.bg_status_label.text())
    info = bridge.background_info()
    check(set(info) == {"due", "running"} and info["running"] is False,
          "SyncBridge.background_info(): %s" % info)
    check(bridge.check_background() is False or bridge.is_busy,
          "check_background без due -> False (синк не запущен)")

    # --- 6. вкладка «Настройки»: поля + сохранение (save_settings патчится) ---
    win.tabs.setCurrentIndex(2)
    check(win.set_ship_edit.text() == "Adder", "поле корабля из settings")
    check(win.set_capital_edit.text() == str(settings.capital_cr),
          "поле капитала из settings")
    saved = {}
    import app.window as window_module
    original_save = window_module.save_settings
    window_module.save_settings = lambda s, path=None: saved.update(
        ship=s.ship_name, capital=s.capital_cr)
    try:
        win.set_capital_edit.setText("500000")
        win._save_settings()
    finally:
        window_module.save_settings = original_save
    check(saved.get("capital") == 500000,
          "сохранение настроек вызвано (капитал=%s)" % saved.get("capital"))
    check("сохранены" in win.settings_status.text(),
          "статус сохранения: %s" % win.settings_status.text())

    # --- 7. состояние error: DataLayerError при поиске ---
    win_err = MainWindow(FakeDataLayer(fail_on_search=True), settings, bridge)
    win_err.show()
    check(wait_until(lambda: not win_err._search_running),
          "поиск с отказом ed.db завершился")
    check(win_err.states.currentWidget() is win_err._error_page,
          "DataLayerError -> состояние error")
    check("выполните sync" in win_err._error_label.text().lower(),
          "error-текст понятный: %s" % win_err._error_label.text()[:100])

    # --- 8. состояние error: данные вообще недоступны (data=None) ---
    win_nodata = MainWindow(None, settings, bridge)
    check(win_nodata.states.currentWidget() is win_nodata._error_page,
          "data=None -> состояние error сразу")
    win_nodata.run_search()  # не должен упасть
    check(True, "run_search при data=None не падает")

    # --- 9. состояние empty: прибыльных контрактов нет ---
    win_empty = MainWindow(FakeDataLayer(rows_factory=unprofitable_rows),
                           settings, bridge)
    win_empty.show()
    check(wait_until(lambda: not win_empty._search_running),
          "поиск на убыточной синтетике завершился")
    check(win_empty.states.currentWidget() is win_empty._empty_page,
          "пустой результат -> empty-состояние")
    check("systems.json" in win_empty._empty_label.text(),
          "empty-текст предлагает расширить systems.json")

    win.close()
    win_err.close()
    win_nodata.close()
    win_empty.close()

    # --- 10. трей: иконка (runtime QPixmap) + меню ---
    from app.tray import TrayController, make_tray_icon
    icon = make_tray_icon()
    check(not icon.isNull(), "иконка трея сгенерирована в runtime")
    tray_win = FakeDataLayer()
    tray_settings = default_settings()
    tray_settings.notify_threshold_cr_per_h = None
    win2 = MainWindow(tray_win, tray_settings, bridge)
    controller = TrayController(app, win2, bridge, tray_settings)
    texts = [a.text() for a in controller.menu.actions()]
    for expected in ("Синхронизация данных", "Синхронизировать…",
                     "Поиск контрактов", "Открыть гайд", "Выход"):
        check(any(expected in t for t in texts),
              "меню трея содержит «%s»: %s" % (expected, texts))
    check(any("Экономика (Spansh)" in t for t in texts),
          "статус sync-модуля экономики в меню: ok/partial/error + возраст")
    controller.tray.hide()

    # --- 11. CR-4: max_price_age_h=None в настройках не роняет MainWindow ---
    settings_null_age = default_settings()
    settings_null_age.max_price_age_h = None
    win_null = MainWindow(FakeDataLayer(), settings_null_age, bridge)
    check(win_null.age_check.isChecked() is True
          and win_null.age_edit.value() == 0.0,
          "CR-4: max_price_age_h=None -> чекбокс «не фильтровать», без TypeError")
    win_null.close()

    # --- 12. CR-9: модальный диалог — только ошибки пользовательского синка ---
    import app.window as window_module
    from app.sync_service import SyncResult
    box_calls = []

    class FakeBox:
        @staticmethod
        def information(*a, **k):
            box_calls.append(("information", a))

        @staticmethod
        def warning(*a, **k):
            box_calls.append(("warning", a))

        @staticmethod
        def critical(*a, **k):
            box_calls.append(("critical", a))

    orig_box = window_module.QMessageBox
    window_module.QMessageBox = FakeBox
    try:
        res_ok = SyncResult(module="economy", rc=0, status="ok",
                            detail="", duration_s=1.0)
        res_err = SyncResult(module="economy", rc=1, status="error",
                             detail="", duration_s=1.0)
        bridge.last_sync_background = True
        win._on_sync_finished(res_ok)
        win._on_sync_finished(res_err)
        check(not box_calls,
              "CR-9: фоновый синк (успех и ошибка) — БЕЗ модального диалога")
        bridge.last_sync_background = False
        win._on_sync_finished(res_ok)
        check(not box_calls, "CR-9: успех пользовательского синка — без модалки")
        win._on_sync_finished(res_err)
        check(len(box_calls) == 1 and box_calls[0][0] == "warning",
              "CR-9: ошибка пользовательского синка — модальный warning")
    finally:
        window_module.QMessageBox = orig_box

    # --- 13. M3-пробел: дисклеймер про permits + поле запрещённых товаров ---
    check("Permits" in win.disclaimer.text()
          and "НЕ проверяются" in win.disclaimer.text(),
          "M3: дисклеймер «Permits и репутация фракций НЕ проверяются»")
    saved_forbidden = {}
    orig_save2 = window_module.save_settings

    def _capture_save(s, path=None):
        saved_forbidden["forbidden"] = list(s.forbidden_commodities)

    window_module.save_settings = _capture_save
    try:
        win.set_forbidden_edit.setText("Silver, Gold")
        win._save_settings()
    finally:
        window_module.save_settings = orig_save2
    check(saved_forbidden.get("forbidden") == ["Silver", "Gold"],
          "M3: поле «Запрещённые товары» -> cfg.forbidden_symbols, получено: %s"
          % saved_forbidden.get("forbidden"))

    # --- 14. CR-8: занятый bridge — очередь модулей не теряется молча ---
    from PySide6.QtCore import QObject, Signal as _Signal
    import app.tray as tray_module

    class FakeBusyBridge(QObject):
        sync_started = _Signal(str)
        sync_finished = _Signal(object)

        def __init__(self):
            super().__init__()
            self.calls = []

        def sync(self, module, background=False):
            self.calls.append(module)
            return False  # bridge занят (идёт фоновый синк)

    scheduled = []

    class FakeTimer:
        @staticmethod
        def singleShot(ms, cb):
            scheduled.append((ms, cb))

    balloons = []
    orig_timer = tray_module.QTimer
    tray_module.QTimer = FakeTimer
    busy_bridge = FakeBusyBridge()
    win_busy = MainWindow(FakeDataLayer(), default_settings(), busy_bridge)
    controller = TrayController(app, win_busy, busy_bridge, default_settings())
    orig_show = controller.tray.showMessage
    controller.tray.showMessage = lambda *a, **k: balloons.append(a)
    try:
        controller._launch_modules(["economy", "modules"])
    finally:
        tray_module.QTimer = orig_timer
        controller.tray.showMessage = orig_show
    check(busy_bridge.calls == ["economy"],
          "CR-8: при занятом bridge очередь не запускается молча: %s"
          % busy_bridge.calls)
    check(balloons, "CR-8: пользователь уведомлён баллуном")
    check(len(scheduled) == 1 and scheduled[0][0] == 30_000,
          "CR-8: повтор очереди запланирован (30 с), получено: %s" % scheduled)
    # повтор тоже при занятом bridge — баллун, БЕЗ бесконечного перепланирования
    scheduled.clear()
    balloons.clear()
    controller.tray.showMessage = lambda *a, **k: balloons.append(a)
    controller._launch_modules(["economy"], _retried=True)
    check(not scheduled and balloons,
          "CR-8: повтор без ._retried — только баллун, без нового повтора")
    controller.tray.hide()
    win_busy.close()

    # --- 15. CR-10: naive-метка в _parse_iso считается UTC ---
    from app.window import _parse_iso as win_parse_iso
    dt_naive = win_parse_iso("2026-12-27T12:00:00")
    check(dt_naive is not None and dt_naive.tzinfo is not None,
          "CR-10: window._parse_iso naive -> tz-aware UTC")

    # --- 16. offline-first: в UI-файлах нет сетевых импортов ---
    for name in ("main.py", "window.py", "tray.py"):
        src = (ROOT / "app" / name).read_text(encoding="utf-8")
        for banned in ("import urllib", "import requests", "import socket",
                       "import http.client"):
            check(banned not in src,
                  "%s: нет «%s» (offline-first)" % (name, banned))

    print("OK test_ui_smoke: %d checks" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())