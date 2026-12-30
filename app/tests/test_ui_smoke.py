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
Реальный app/settings.json НЕ трогается (save_settings патчится); при автономном
запуске (вне run_all.py) тест сам изолирует профиль пользовательских данных
во временный каталог (ED_TRADER_USER_DATA/ED_JOURNAL_DIR) — реальные настройки
и кэши регионов на UI не попадают.
"""
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Самодостаточная изоляция профиля (автономный запуск `python
# app/tests/test_ui_smoke.py` из корня): run_all.py выставляет
# ED_TRADER_USER_DATA/ED_JOURNAL_DIR сам, но при прямом запуске их НЕТ —
# и UI читает РЕАЛЬНЫЙ профиль %LOCALAPPDATA% (настройки системы-якоря и
# кэши регионов), из-за чего U5 «Станция игрока» получает реальные станции
# вместо тестовых FakeDataLayer. setdefault сохраняет окружение run_all.
if not os.environ.get("ED_TRADER_USER_DATA"):
    import atexit
    import shutil
    import tempfile as _tf
    _UD = _tf.mkdtemp(prefix="ed_ui_smoke_ud_")
    os.environ["ED_TRADER_USER_DATA"] = _UD
    _JDIR = Path(_UD) / "empty_journal"
    _JDIR.mkdir(parents=True, exist_ok=True)
    os.environ["ED_JOURNAL_DIR"] = str(_JDIR)
    atexit.register(shutil.rmtree, _UD, ignore_errors=True)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

# Санкция ГЧ 2026-12-30 (волна W3, межволновой конфликт W1-B/W1-F): под
# изоляцией get_status() читает ТОЛЬКО профильный STATE_FILE (repo-fallback
# рантайм-состояния убран). Строка «Детали» («49 кораблей») — каноническая
# марка репозиторного sync_state. Посев профиля копией репозиторного
# sync_state.json, если профильное состояние отсутствует/пусто (чужие
# записи профиля — run_all: общий профиль — НЕ перезаписываются).
# Прецедент: test_cli.py (санкция W1-F, docs/decision-log.md).
import json as _json

_repo_state = ROOT / "data" / "sync_state.json"
_profile_state = (Path(os.environ["ED_TRADER_USER_DATA"])
                  / "data" / "sync_state.json")
if _repo_state.is_file():
    _cur = None
    if _profile_state.is_file():
        try:
            _cur = _json.loads(_profile_state.read_text(encoding="utf-8"))
        except Exception:
            _cur = None
    if not (isinstance(_cur, dict) and _cur):
        _profile_state.parent.mkdir(parents=True, exist_ok=True)
        _profile_state.write_bytes(_repo_state.read_bytes())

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
        # прибыльные: Platinum (остаток на складе > 0, чтобы проходить
        # включённую по умолчанию «Только в наличии»; объём ограничен трюмом 30),
        # Silver, Gold
        _row(1, "Alpha Hub", "Platinum", "Platinum", "Metals",
             30000, 0, 500, 0),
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


def aged_profitable_rows():
    """U8: прибыльная пара, но данные старше 6 ч — фильтр возраста её убирает
    (stale_hint > 0 при включённом фильтре)."""
    import dataclasses
    A, B = _station(1, "Alpha Hub"), _station(2, "Beta Port")
    old = (datetime.now(timezone.utc) - timedelta(hours=10)).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    rows = [
        dataclasses.replace(
            _row(1, "Alpha Hub", "Silver", "Silver", "Metals",
                 10000, 0, 100, 0), data_date=old),
        dataclasses.replace(
            _row(2, "Beta Port", "Silver", "Silver", "Metals",
                 0, 12000, 0, 100), data_date=old),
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

    def get_market_rows(self, system_id64=None, liquid_only=False):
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

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QSpinBox
    from app.data_layer import DataLayerError  # noqa: F401 (проверка импорта)
    from app.settings import default_settings
    from app.window import (AGE_COLORS, MainWindow, economy_age_level,
                            fmt_data_date)

    # --- 0. Пороги баннера возраста канон-экономики (спека §6.4, night-18):
    # 5 ч — баннера нет, 7 ч — маркер (>6 ч), 25 ч — предупреждение (>24 ч) ---
    check(economy_age_level(5.0) == "fresh",
          "баннер: 5 ч -> fresh (маркер не показывается)")
    check(economy_age_level(7.0) == "marker",
          "баннер: 7 ч -> marker (> 6 ч)")
    check(economy_age_level(25.0) == "warning",
          "баннер: 25 ч -> warning (> 24 ч)")
    check(economy_age_level(None) is None
          and economy_age_level(6.0) == "marker"
          and economy_age_level(24.0) == "marker",
          "баннер: границы 6/24 ч inclusive (aged), None -> None")

    # --- 1. loading-состояние до первого поиска ---
    settings = default_settings()
    data = FakeDataLayer()
    from app.main import SyncBridge
    bridge = SyncBridge(app)
    win = MainWindow(data, settings, bridge)
    check(win.states.currentWidget() is win._busy_page,
          "начальное состояние — loading (спиннер «Читаем локальную базу данных…»)")
    tabs = [win.tabs.tabText(i) for i in range(win.tabs.count())]
    check(tabs == ["Поиск контрактов", "Синхронизация", "Настройки",
                   "Сложные маршруты", "Добыча", "Где купить",
                   "Оснащение (фит)", "Помощь"],
          "восемь вкладок на месте (первые 5 прежние + две новые + «Помощь» в конце): %s" % tabs)
    # U6: фильтр возраста по умолчанию ВЫКЛЮЧЕН; U12: спинбокс «6 ч», шаг 1
    check(win.age_check.isChecked() is False,
          "U6: чекбокс «фильтровать по возрасту» по умолчанию выключен")
    check(win.age_check.text() == "фильтровать по возрасту",
          "U6: подпись чекбокса инвертирована: %s" % win.age_check.text())
    check(win.age_edit.singleStep() == 1 and win.age_edit.suffix() == " ч"
          and isinstance(win.age_edit, QSpinBox),
          "U12: спинбокс возраста — целый, шаг 1 ч, формат «6 ч»")
    # U14: номера строк убраны; U7: кнопка сброса к настройкам на месте
    check(not win.results_table.verticalHeader().isVisible(),
          "U14: колонка номеров строк убрана (vertical header скрыт)")
    check(win.reset_btn.text() == "Сбросить к настройкам",
          "U9: кнопка «Сбросить к настройкам» на вкладке поиска")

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
    age_item = win.results_table.item(0, 9)
    check(age_item.foreground().color().name() == AGE_COLORS["fresh"],
          "цветовая маркировка возраста fresh (M2): %s"
          % age_item.foreground().color().name())
    check("свежие" in age_item.text(), "подпись возраста: %s" % age_item.text())
    # D8: маршрут — нейтральный цвет (зелёный только за статусами свежести)
    route_item = win.results_table.item(0, 0)
    check(route_item.foreground().color().name() != AGE_COLORS["fresh"],
          "D8: текст маршрута не зелёный")
    # U1/D12: полный маршрут в ячейке + тултип с полным значением
    check("Alpha Hub" in route_item.text() and "Beta Port" in route_item.text(),
          "U1: полный маршрут без усечения станций: %s" % route_item.text())
    check(route_item.toolTip() == route_item.text(),
          "U1: тултип ячейки маршрута = полное значение")
    # U2: колонки «Хопов»/«Ly» — intra-system
    check(win.results_table.item(0, 7).text() == "0 (в системе)",
          "U2: «Хопов» intra-system: %s" % win.results_table.item(0, 7).text())
    check(win.results_table.item(0, 8).text() == "—",
          "U2: «Ly» intra-system: %s" % win.results_table.item(0, 8).text())
    check("внутри одной системы" in win.results_table
          .horizontalHeaderItem(7).toolTip(),
          "U3/п.10: тултип «Хопов» поясняет v1 intra-only")
    # U11/U14: тултипы заголовков маржи + стрелка сортировки CR/час desc
    check("цена продажи минус цена покупки" in win.results_table
          .horizontalHeaderItem(2).toolTip(),
          "U11: тултип «Маржа/т, CR»")
    check("спред к цене покупки" in win.results_table
          .horizontalHeaderItem(3).toolTip(),
          "U11: тултип «Маржа, %»")
    # U14/D16: стрелка сортировки — текстовая на заголовке активной колонки
    hdr6 = win.results_table.horizontalHeaderItem(6).text()
    check(hdr6 == "CR/час ▼",
          "U14/D16: текстовая стрелка на CR/час desc: %r" % hdr6)
    # U14: клик по заголовку сортирует (обратно CR/час -> маржа/т desc)
    win._on_header_clicked(2)
    hdr2 = win.results_table.horizontalHeaderItem(2).text()
    hdr6b = win.results_table.horizontalHeaderItem(6).text()
    check(hdr2 == "Маржа/т, CR ▼" and hdr6b == "CR/час",
          "U14/D16: стрелка переехала на Маржа/т: %r / %r" % (hdr2, hdr6b))
    profits = [float(win.results_table.item(r, 2).text().replace(" ", ""))
               for r in range(win.results_table.rowCount())]
    check(profits == sorted(profits, reverse=True),
          "U14: сортировка по «Маржа/т, CR» desc: %s" % profits)
    win._on_header_clicked(6)  # вернуть сортировку по CR/час desc (дефолт)

    # --- 3. дисклеймер M5 (D11/U4: дата по-человечески, без сырого ISO) ---
    disc = win.disclaimer.text()
    date_human = fmt_data_date(DATA_DATE).split(" (")[0]  # «27.12.2026 … UTC»
    check(date_human in disc,
          "дисклеймер: человеческая дата %s: %s" % (date_human, disc[:80]))
    check(DATA_DATE not in disc,
          "D11/U4: в дисклеймере нет сырой ISO-метки с T/Z")
    check("синхронизированные системы (1 система)" in disc,
          "дисклеймер «вся вселенная» = синхронизированные системы")

    # --- 4. детали контракта (двойной клик -> формула с подстановкой) ---
    offer = win._offers[0]
    details = MainWindow._offer_details_text(offer)
    check("300000" in details and "CR/час" in details,
          "детали: формула с числами (%d CR)" % offer.profit_cr)
    check("test" in details, "детали: источник (source)")
    check(date_human in details, "детали: дата данных человеческим текстом")
    # D9/U10/п.22: без жаргона и внутренних имён
    check("Источник данных:" in details and "Provenance" not in details,
          "D9: «Provenance:» -> «Источник данных:»")
    check("переходов:" in details and "hop'ов" not in details,
          "D9: «hop'ов» -> «переходов»")
    check("цена продажи на станции B" in details and "sell_B" not in details,
          "U10: формула без «sell_B − buy_A»")
    check("минимум из: трюм" in details and "min(" not in details
          and "supply" not in details,
          "U10: формула объёма человеческим текстом")
    check("t_intra" not in details and "t_dock" not in details,
          "U10: в деталях нет внутренних имён t_intra/t_dock")
    # U7: детали discoverable — обработчики на месте
    check(hasattr(win, "_on_results_context_menu")
          and win.results_table.contextMenuPolicy()
          == Qt.ContextMenuPolicy.CustomContextMenu,
          "U7: контекстное меню строки («Детали расчёта…»)")

    # --- 5. вкладка «Синхронизация» ---
    win.tabs.setCurrentIndex(1)
    check(win.sync_table.rowCount() == 9,
          "таблица модулей: 9 строк статусов (6 + edsm_region, GA-1 "
          "2026-12-27 + fast_economy, этап 02 §1.5 п.3 + eddn_prices, "
          "задача N7 вечернего batch 2026-12-29)")
    check("Возраст данных экономики" in win.economy_age_label.text()
          or "синхронизацию" in win.economy_age_label.text(),
          "возраст экономики отображён: %s" % win.economy_age_label.text())
    check("Фоновая синхронизация" in win.bg_status_label.text(),
          "статус фонового потока: %s" % win.bg_status_label.text())
    # D6/U4/п.15: без ссылки на economy_update_cadence §4
    check("economy_update_cadence" not in win.bg_status_label.text()
          and "§" not in win.bg_status_label.text(),
          "D6: в статусе фонового синка нет внутренних ссылок")
    # D1/U13: ширины колонок «Модуль» ~200, «Последняя синхронизация» ~180
    check(win.sync_table.columnWidth(0) == 200
          and win.sync_table.columnWidth(2) == 180,
          "D1: ширины колонок синхронизации (200/180)")
    # U10: статусы человеческие; п.16: «Детали» — человеческий список
    check(win.sync_table.item(0, 1).text() in ("готово", "частично", "ошибка",
                                               "нет данных"),
          "U10: статус человеческий: %s" % win.sync_table.item(0, 1).text())
    ships_detail = win.sync_table.item(0, 3).text()
    check("корабл" in ships_detail and "кораблей:" not in ships_detail,
          "U10/п.16: «Детали» — «49 кораблей»: %s" % ships_detail)
    import re
    sync_text = "".join(win.sync_table.item(r, c).text()
                        for r in range(win.sync_table.rowCount())
                        for c in range(4))
    check(not re.search(r"\d{4}-\d{2}-\d{2}T", sync_text),
          "U4: в таблице синхронизации нет сырых ISO-меток")
    info = bridge.background_info()
    check(set(info) == {"due", "running"} and info["running"] is False,
          "SyncBridge.background_info(): %s" % info)
    check(bridge.check_background() is False or bridge.is_busy,
          "check_background без due -> False (синк не запущен)")

    # --- 6. вкладка «Настройки»: поля + сохранение (save_settings патчится) ---
    win.tabs.setCurrentIndex(2)
    check(win.set_ship_combo.currentText() == "Adder", "поле корабля из settings")
    ship_items = [win.set_ship_combo.itemText(i)
                  for i in range(win.set_ship_combo.count())]
    check(win.set_ship_combo.isEditable()
          and "Adder" in ship_items and "Type-6 Transporter" in ship_items,
          "корабль в настройках — выпадающий список кораблей из БД: %s" % ship_items)
    check(win.set_capital_edit.text() == str(settings.capital_cr),
          "поле капитала из settings")
    # U5: «Станция игрока» — дропдаун станций системы игрока (не текстовый ID)
    station_names = [win.set_station_combo.itemText(i)
                     for i in range(win.set_station_combo.count())]
    check("Alpha Hub" in station_names and "Beta Port" in station_names,
          "U5: дропдаун станций системы игрока: %s" % station_names)
    check(not hasattr(win, "set_min_profit"),
          "U9/п.9: «Мин. прибыль» — только на вкладке поиска (в настройках дубля нет)")
    # D13: секции с подзаголовками
    from PySide6.QtWidgets import QGroupBox, QLabel
    group_titles = [g.title() for g in win.findChildren(QGroupBox)]
    for expected in ("Игрок", "Корабль и капитал", "Временные модели [ОЦЕНКА]",
                     "Уведомления", "Запрещённые товары"):
        check(expected in group_titles,
              "D13: секция «%s»: %s" % (expected, group_titles))
    # U10/п.20: подписи временных параметров человеческие (без t_intra/t_dock)
    all_text = " ".join(lbl.text() for lbl in win.findChildren(QLabel))
    check("t_intra" not in all_text and "t_dock" not in all_text,
          "U10: в подписках настроек нет t_intra/t_dock")
    check("Время на перелёт между станциями" in all_text
          and "Время на посадку и торговлю" in all_text,
          "U10/п.20: подписи «Время на перелёт…»/«Время на посадку…»")
    # D7/U4/п.18: подсказка без «(app-spec §5.3)»
    check(any("Временные параметры — оценки" in lbl.text()
              for lbl in win.findChildren(QLabel))
          and not any("app-spec" in lbl.text()
                      for lbl in win.findChildren(QLabel)),
          "D7/U4: подсказка без ссылок на внутренние документы")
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

    # --- 9. состояние empty: причина + действия (U8/п.7) ---
    win_empty = MainWindow(FakeDataLayer(rows_factory=unprofitable_rows),
                           settings, bridge)
    win_empty.show()
    check(wait_until(lambda: not win_empty._search_running),
          "поиск на убыточной синтетике завершился")
    check(win_empty.states.currentWidget() is win_empty._empty_page,
          "пустой результат -> empty-состояние")
    empty_txt = win_empty._empty_label.text()
    check("Синхронизировано систем: 1" in empty_txt,
          "U8: число синхронизированных систем: %s" % empty_txt)
    check(win_empty._empty_sync_btn.text() == "Синхронизировать экономику/системы",
          "U8: кнопка «Синхронизировать экономику/системы»")
    check(win_empty._empty_age_btn.isHidden(),
          "U8: «Снять фильтр возраста» скрыт, когда фильтр выключен")
    # U8: причина — возраст, названа явно (данные 10 ч, фильтр 6 ч)
    win_age_empty = MainWindow(FakeDataLayer(rows_factory=aged_profitable_rows),
                               settings, bridge)
    win_age_empty.age_check.setChecked(True)
    win_age_empty.age_edit.setValue(6)
    win_age_empty.show()
    check(wait_until(lambda: not win_age_empty._search_running),
          "поиск с фильтром возраста на устаревших данных завершился")
    check(win_age_empty.states.currentWidget() is win_age_empty._empty_page,
          "фильтр возраста убрал единственную пару -> empty")
    aged_txt = win_age_empty._empty_label.text()
    check("фильтр возраста" in aged_txt.lower()
          and "без фильтра нашлось бы 1 контракт" in aged_txt,
          "U8: причина «возраст» названа явно: %s" % aged_txt)
    check(not win_age_empty._empty_age_btn.isHidden(),
          "U8: кнопка «Снять фильтр возраста» видна при включённом фильтре")
    win_age_empty._empty_age_btn.click()  # действие из пустого состояния
    check(wait_until(lambda: not win_age_empty._search_running),
          "«Снять фильтр возраста» -> повторный поиск завершился")
    check(win_age_empty.states.currentWidget() is win_age_empty._results_page
          and win_age_empty.results_table.rowCount() == 1,
          "U8: после снятия фильтра пара найдена (помечена «возможно "
          "устарело», не скрыта)")
    check("возможно устарело" in win_age_empty.results_table.item(0, 9).text(),
          "U6: строка >6 ч помечена «возможно устарело», а не скрыта")
    win_age_empty.close()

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
                     "Синхронизировать регион «",
                     "Поиск контрактов", "Открыть гайд", "Выход"):
        check(any(expected in t for t in texts),
              "меню трея содержит «%s»: %s" % (expected, texts))
    check(any("Экономика" in t for t in texts),
          "статус sync-модуля экономики в меню: готово/частично/ошибка + возраст")
    reg_item = next(a for a in controller.menu.actions()
                    if a.text().startswith("Синхронизировать регион"))
    win2.region_anchor_combo.setCurrentText("HIP 97950")
    win2.region_radius_spin.setValue(7)
    controller._rebuild_menu()
    reg_item = next(a for a in controller.menu.actions()
                    if a.text().startswith("Синхронизировать регион"))
    check("HIP 97950" in reg_item.text() and "r=7 ly" in reg_item.text(),
          "подпись пункта трея показывает якорь и радиус: %s" % reg_item.text())
    shown = []
    orig_show = controller.tray.showMessage
    controller.tray.showMessage = lambda t, m, *a, **kw: shown.append((t, m))
    win2.region_tray_message.emit("Тест", "Тело уведомления")
    controller.tray.showMessage = orig_show
    check(shown == [("Тест", "Тело уведомления")],
          "сигнал region_tray_message окна приходит в баллун трея: %s" % shown)
    controller.tray.hide()

    # --- 11. CR-4/U6: max_price_age_h=None — фильтр выключен, без TypeError ---
    settings_null_age = default_settings()
    settings_null_age.max_price_age_h = None
    win_null = MainWindow(FakeDataLayer(), settings_null_age, bridge)
    check(win_null.age_check.isChecked() is False
          and win_null.age_edit.value() == 6,
          "CR-4/U6: max_price_age_h=None -> чекбокс «фильтровать по возрасту» "
          "выключен, спинбокс держит 6 ч")
    win_null.close()
    # U6/U9: settings = дефолты — числовое значение включает фильтр
    settings_age = default_settings()
    settings_age.max_price_age_h = 12.0
    win_age = MainWindow(FakeDataLayer(), settings_age, bridge)
    check(win_age.age_check.isChecked() is True
          and win_age.age_edit.value() == 12,
          "U6/U9: max_price_age_h=12 -> фильтр включён, спинбокс 12 ч")
    # U9: «Сбросить к настройкам» возвращает поля фильтров к значениям settings
    win_age.capital_edit.setText("1")
    win_age.min_margin_edit.setValue(50.0)
    win_age._reset_filters_to_settings()
    check(win_age.capital_edit.text() == str(settings_age.capital_cr)
          and win_age.min_margin_edit.value() == settings_age.min_margin_pct,
          "U9: сброс фильтров к настройкам")
    win_age.close()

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
    check("permits" in win.disclaimer.text()
          and "не проверяются" in win.disclaimer.text(),
          "M3: дисклеймер «permits и репутация фракций не проверяются»")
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