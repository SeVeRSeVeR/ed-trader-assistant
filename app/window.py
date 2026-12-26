"""app/window.py — главное окно приложения-помощника (PySide6).

Три вкладки (app-spec §7): «Поиск контрактов», «Синхронизация», «Настройки».
Тяжёлая работа — ТОЛЬКО в QThreadPool/QRunnable-воркерах (SearchWorker/_SyncWorker
в main.py), UI-поток не блокируется. Сетевых вызовов нет (offline-first): вся
сеть — в подпроцессах tools/sync через SyncBridge.

Состояния вкладки поиска (app-spec §7): loading (спиннер «Читаем ed.db…»),
error (понятный текст + кнопка «Синхронизировать данные»), empty (предложение
расширить systems.json / выполнить sync). Дисклеймер M5 внизу вкладки поиска.

UI-тексты — на русском. Цветовая маркировка возраста данных (M2, пороги 6/24 ч
из trade_engine; рекомендация economy_update_cadence §4 — записи старше 6 ч
помечать как ненадёжные).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from PySide6.QtCore import QObject, QRunnable, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFont, QIntValidator
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QGridLayout,
    QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QSpinBox, QStackedWidget, QTabWidget, QTableWidget,
    QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget,
)

from app import sync_service
from app.data_layer import DataLayerError
from app.settings import AppSettings, save_settings, to_trade_config
# CR-13/ж: пороги свежести — ЕДИНЫЙ источник (trade_engine); хардкод 6 ч в UI
# рассинхронизировался бы при изменении порогов движка.
from app.trade_engine import (FRESH_LIMIT_H, STALE_LIMIT_H, TradeConfig,
                              find_trades, rank_offers)

log = logging.getLogger("app.ui")

# Подписи модулей синхронизации для UI (ключи — как в data/sync_state.json).
MODULE_LABELS = {
    "ed_commons_ships": "Корабли (EDCommons)",
    "coriolis_modules": "Модули (coriolis-data)",
    "fdevids_csv": "Реестры ID (FDevIDs)",
    "spansh_economy": "Экономика (Spansh)",
    "system_coords": "Координаты (EDSM)",
    "ed_db": "База данных (ed.db)",
    "ships": "Корабли",
    "modules": "Модули",
    "economy": "Экономика",
    "coords": "Координаты",
    "all": "Всё",
}

# Колонки таблицы результатов (порядок фиксирован; сортировка — по CR/ч, M1).
RESULT_COLUMNS = ("Маршрут", "Товар", "Маржа/т, CR", "Маржа, %", "Объём, т",
                  "Прибыль, CR", "CR/час", "Возраст данных")

# Цвета возрастной маркировки (M2): fresh <6 ч, aged 6–24 ч, stale >24 ч,
# unknown — битый market_update_time станции.
AGE_COLORS = {
    "fresh": "#1b7e2a",
    "aged": "#b07d00",
    "stale": "#b00020",
    "unknown": "#607080",
}
AGE_LABELS = {
    "fresh": "свежие",
    "aged": "возможно устарело",
    "stale": "устарело",
    "unknown": "возраст неизвестен",
}


def fmt_hours(h: float | None) -> str:
    """'15,3 ч назад' / '<1 ч назад'; None -> '—'."""
    if h is None:
        return "—"
    if h < 1.0:
        return "<1 ч назад"
    if h < 48.0:
        return "%.1f ч назад" % h
    return "%.1f дн назад" % (h / 24.0)


def age_flag_label(age_h: float, flag: str) -> str:
    """Подпись возраста для ячейки таблицы: '<flag>, N ч'."""
    label = AGE_LABELS.get(flag, flag)
    if flag == "unknown":
        return label
    return "%s, %.1f ч" % (label, age_h)


def _parse_iso(ts: str | None) -> datetime | None:
    """ISO-метка -> aware datetime; naive-метка (без Z) считается UTC (CR-10) —
    иначе вычитание aware-now − naive бросает TypeError (третьё/tray/status)."""
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


class SearchWorker(QRunnable, QObject):
    """Поиск контрактов в пуле потоков (UI не блокируется).

    pad_filter — доп. фильтр «класс палы станции» (M3): строка 'S'/'M'/'L'
    или None. Реализован как пост-фильтр по станциям (can_land из trade_engine),
    т.к. TradeConfig фильтрует по пале корабля, а не пале станции.
    """

    finished = Signal(list, str)   # (offers, error_message); error='' при успехе

    def __init__(self, rows, cfg: TradeConfig, stations, pad_filter: str | None):
        super().__init__()
        QObject.__init__(self)  # PySide6 6.12: база QObject инициализировать явно
        self._rows = rows
        self._cfg = cfg
        self._stations = stations
        self._pad_filter = pad_filter

    def run(self):
        try:
            offers = find_trades(self._rows, self._cfg, self._stations)
            if self._pad_filter is not None:
                by_id = {st.station_id: st for st in self._stations}
                from app.trade_engine import can_land
                offers = [o for o in offers
                          if can_land(self._pad_filter, by_id.get(o.buy_station_id))
                          and can_land(self._pad_filter, by_id.get(o.sell_station_id))]
            self.finished.emit(offers, "")
        except Exception as exc:  # noqa: BLE001 — любая ошибка -> состояние error
            log.exception("SearchWorker: ошибка поиска")
            self.finished.emit([], str(exc))


class SyncDialog(QDialog):
    """Диалог выбора модулей синхронизации (меню трея «Синхронизировать…»
    и вкладка «Синхронизация»): ships / modules / economy (+ coords)."""

    def __init__(self, parent=None, available=("ships", "modules", "economy", "coords")):
        super().__init__(parent)
        self.setWindowTitle("Синхронизация данных")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Выберите модули для синхронизации:"))
        self._checks: dict[str, QCheckBox] = {}
        names = {"ships": "Корабли (EDCommons)",
                 "modules": "Модули (coriolis-data + FDevIDs)",
                 "economy": "Экономика (Spansh; системы из systems.json)",
                 "coords": "Координаты систем (EDSM)"}
        for m in available:
            cb = QCheckBox(names.get(m, m))
            cb.setChecked(m == "economy")
            self._checks[m] = cb
            layout.addWidget(cb)
        btns = QHBoxLayout()
        ok = QPushButton("Синхронизировать")
        ok.clicked.connect(self.accept)
        cancel = QPushButton("Отмена")
        cancel.clicked.connect(self.reject)
        btns.addStretch()
        btns.addWidget(ok)
        btns.addWidget(cancel)
        layout.addLayout(btns)

    def selected(self) -> list[str]:
        return [m for m, cb in self._checks.items() if cb.isChecked()]


class MainWindow(QMainWindow):
    """Главное окно: вкладки «Поиск контрактов», «Синхронизация», «Настройки».

    data — DataLayer (или duck-typed фейк с теми же методами); None = данные
    недоступны (DataLayerError при создании) -> вкладка поиска в состоянии error.
    bridge — SyncBridge из main.py (сигналы sync_started/sync_finished,
    sync(), background_info()); duck-typing допустим (тесты).
    """

    new_offers_found = Signal(list)   # список offer'ов после успешного поиска (S4)
    sync_requested = Signal(str)      # модуль -> запросить синхронизацию через bridge

    def __init__(self, data, settings: AppSettings, bridge) -> None:
        super().__init__()
        self._data = data
        self._settings = settings
        self._bridge = bridge
        self._offers: list = []
        self._initial_done = False
        self._search_running = False
        self._active_workers: list = []

        self.setWindowTitle("Помощник торговца — Elite Dangerous")
        self.resize(1100, 720)

        tabs = QTabWidget(self)
        self.setCentralWidget(tabs)
        self.tabs = tabs
        self._build_search_tab()
        self._build_sync_tab()
        self._build_settings_tab()

        if bridge is not None:
            bridge.sync_finished.connect(self._on_sync_finished)
        self._bg_timer = QTimer(self)
        self._bg_timer.setInterval(60_000)
        self._bg_timer.timeout.connect(self._bg_tick)
        self._bg_timer.start()
        self._update_bg_status()

        self._load_filters()
        self._load_settings_tab()
        if data is None:
            self._set_error("Данные недоступны: выполните синхронизацию "
                            "(кнопка «Синхронизировать данные» или вкладка "
                            "«Синхронизация»).")

    # ------------------------------------------------------------------ search

    def _build_search_tab(self):
        page = QWidget()
        root = QVBoxLayout(page)

        filters = QGroupBox("Фильтры")
        grid = QGridLayout(filters)
        self.system_combo = QComboBox()
        self.station_combo = QComboBox()
        self.ship_combo = QComboBox()
        self.capital_edit = QLineEdit()
        # CR-16/и: капитал — только цифры (иначе «-500000» дал бы пустую
        # выдачу без объяснения, «1 000 000» — «настройки некорректны»)
        self.capital_edit.setValidator(QIntValidator(0, 2_000_000_000))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("петли A→B→A", "loops")
        self.mode_combo.addItem("от станции", "from_station")
        self.age_edit = QDoubleSpinBox()
        self.age_edit.setRange(0.0, 168.0)
        self.age_edit.setSingleStep(0.5)
        self.age_edit.setSuffix(" ч")
        self.age_check = QCheckBox("не фильтровать по возрасту")
        self.min_profit_edit = QSpinBox()
        self.min_profit_edit.setRange(0, 2_000_000_000)
        self.min_profit_edit.setSingleStep(10_000)
        self.min_margin_edit = QDoubleSpinBox()
        self.min_margin_edit.setRange(0.0, 1000.0)
        self.min_margin_edit.setSingleStep(0.5)
        self.min_margin_edit.setSuffix(" %")
        self.pad_combo = QComboBox()
        self.pad_combo.addItem("любая", None)
        self.pad_combo.addItem("Small (S)", "S")
        self.pad_combo.addItem("Medium (M)", "M")
        self.pad_combo.addItem("Large (L)", "L")
        self.search_btn = QPushButton("Найти контракты")
        self.search_btn.clicked.connect(self.run_search)

        grid.addWidget(QLabel("Система игрока"), 0, 0)
        grid.addWidget(self.system_combo, 0, 1)
        grid.addWidget(QLabel("Станция игрока"), 0, 2)
        grid.addWidget(self.station_combo, 0, 3)
        grid.addWidget(QLabel("Корабль"), 1, 0)
        grid.addWidget(self.ship_combo, 1, 1)
        grid.addWidget(QLabel("Капитал, CR"), 1, 2)
        grid.addWidget(self.capital_edit, 1, 3)
        grid.addWidget(QLabel("Режим"), 2, 0)
        grid.addWidget(self.mode_combo, 2, 1)
        grid.addWidget(QLabel("Макс. возраст данных"), 2, 2)
        age_row = QHBoxLayout()
        age_row.addWidget(self.age_edit)
        age_row.addWidget(self.age_check)
        grid.addLayout(age_row, 2, 3)
        grid.addWidget(QLabel("Мин. прибыль, CR"), 3, 0)
        grid.addWidget(self.min_profit_edit, 3, 1)
        grid.addWidget(QLabel("Мин. маржа"), 3, 2)
        grid.addWidget(self.min_margin_edit, 3, 3)
        grid.addWidget(QLabel("Класс палы станций"), 4, 0)
        grid.addWidget(self.pad_combo, 4, 1)
        grid.addWidget(self.search_btn, 4, 3)
        root.addWidget(filters)

        # Состояния: busy (loading) / error / empty / results.
        self.states = QStackedWidget()
        busy = QWidget()
        busy_layout = QVBoxLayout(busy)
        busy_layout.addStretch()
        busy_label = QLabel("Читаем ed.db…")
        busy_label.setAlignment(Qt.AlignCenter)
        busy_layout.addWidget(busy_label)
        busy_layout.addStretch()
        self._busy_page = busy

        err = QWidget()
        err_layout = QVBoxLayout(err)
        err_layout.addStretch()
        self._error_label = QLabel("Ошибка загрузки данных")
        self._error_label.setAlignment(Qt.AlignCenter)
        self._error_label.setWordWrap(True)
        err_layout.addWidget(self._error_label)
        err_btn = QPushButton("Синхронизировать данные")
        err_btn.clicked.connect(lambda: self._start_sync("all"))
        err_layout.addWidget(err_btn, 0, Qt.AlignCenter)
        err_layout.addStretch()
        self._error_page = err

        empty = QWidget()
        empty_layout = QVBoxLayout(empty)
        empty_layout.addStretch()
        self._empty_label = QLabel("Контракты не найдены")
        self._empty_label.setAlignment(Qt.AlignCenter)
        self._empty_label.setWordWrap(True)
        empty_layout.addWidget(self._empty_label)
        empty_layout.addStretch()
        self._empty_page = empty

        self.results_table = QTableWidget(0, len(RESULT_COLUMNS))
        self.results_table.setHorizontalHeaderLabels(RESULT_COLUMNS)
        self.results_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Interactive)
        self.results_table.horizontalHeader().setStretchLastSection(True)
        self.results_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows)
        self.results_table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers)
        self.results_table.doubleClicked.connect(self._on_row_double_clicked)
        self._results_page = self.results_table

        self.states.addWidget(busy)
        self.states.addWidget(err)
        self.states.addWidget(empty)
        self.states.addWidget(self._results_page)
        root.addWidget(self.states, 1)

        self.disclaimer = QLabel("")
        self.disclaimer.setWordWrap(True)
        root.addWidget(self.disclaimer)
        self._update_disclaimer()
        self.search_tab = page
        self.tabs.addTab(page, "Поиск контрактов")

    def _update_disclaimer(self):
        """Дисклеймер M5: данные от <data_date>; цены могут отличаться;
        «вся вселенная» = синхронизированные системы."""
        data_date = None
        n_systems = 0
        if self._data is not None:
            try:
                data_date = self._data.get_economy_data_date()
            except Exception:  # noqa: BLE001
                data_date = None
            try:
                n_systems = len(self._data.get_systems())
            except Exception:  # noqa: BLE001
                n_systems = 0
        date_txt = data_date if data_date else "нет данных"
        self.disclaimer.setText(
            "Данные от %s. Цены в игре могут отличаться от показанных. "
            "«Вся вселенная» = синхронизированные системы (%d). "
            "Расчёт времени — модель [ОЦЕНКА], настраивается в «Настройках». "
            # M3-пробел: данных о permits/репутации в проекте НЕТ — честно
            # говорим об этом вместо молчаливого «всё проверено».
            "Permits и репутация фракций станций НЕ проверяются "
            "(нет данных в проекте)."
            % (date_txt, n_systems))

    def _load_filters(self):
        """Заполнение комбо из DataLayer (или фейка). Данные могут быть
        недоступны — тогда комбо пустые, состояние error."""
        if self._data is None:
            return
        try:
            systems = self._data.get_systems()
        except DataLayerError:
            systems = []
        for sys_info in systems:
            self.system_combo.addItem(sys_info.name, sys_info.id64)
        try:
            ships = self._data.get_ships()
        except DataLayerError:
            ships = []
        for ship in ships:
            self.ship_combo.addItem(ship.name, ship)
        self._populate_stations()
        s = self._settings
        idx = self.ship_combo.findData(s.ship_name)
        if idx >= 0:
            self.ship_combo.setCurrentIndex(idx)
        sys_idx = self.system_combo.findText(s.player_system)
        if sys_idx >= 0:
            self.system_combo.setCurrentIndex(sys_idx)
        self.capital_edit.setText(str(s.capital_cr))
        mode_idx = self.mode_combo.findData(s.mode)
        if mode_idx >= 0:
            self.mode_combo.setCurrentIndex(mode_idx)
        # CR-4: max_price_age_h=None — легальное значение («не фильтровать»),
        # но setValue(None) в PySide6 бросает TypeError — проверяем ДО setValue.
        if s.max_price_age_h is None:
            self.age_check.setChecked(True)
            self.age_edit.setValue(0.0)
        else:
            self.age_edit.setValue(float(s.max_price_age_h))
            self.age_check.setChecked(False)
        self.min_profit_edit.setValue(s.min_profit_cr)
        self.min_margin_edit.setValue(s.min_margin_pct)

    def _populate_stations(self):
        """Комбо станций: «любая» + станции всех синхронизированных систем
        (id64 станции — в data; подпись — имя станции)."""
        self.station_combo.clear()
        self.station_combo.addItem("любая", None)
        if self._data is None:
            return
        try:
            stations = self._data.get_stations()
        except DataLayerError:
            return
        for st in stations:
            self.station_combo.addItem(st.station_name, st.station_id)
        sel = self.station_combo.findData(self._settings.player_station_id)
        if sel >= 0:
            self.station_combo.setCurrentIndex(sel)

    @Slot()
    def run_search(self):
        if self._data is None:
            self._set_error("Данные недоступны: выполните синхронизацию.")
            return
        if self._search_running:
            return
        try:
            rows = self._data.get_market_rows()
            stations = self._data.get_stations()
        except DataLayerError as exc:
            self._set_error(str(exc))
            return
        ship = self.ship_combo.currentData()
        if ship is None:
            self._set_error("Корабль не выбран — уточните данные (вкладка "
                            "«Синхронизация»).")
            return
        mode = self.mode_combo.currentData()
        home_station_id = self.station_combo.currentData()
        if mode == "from_station" and home_station_id is None:
            QMessageBox.warning(self, "Режим «от станции»",
                                "Выберите станцию игрока — режим «от станции» "
                                "требует её указания.")
            return
        age_h = None if self.age_check.isChecked() else self.age_edit.value()
        try:
            # Текущие настройки (запрещёнки, категории, временная модель) +
            # значения фильтров с формы — replace, чтобы не потерять поля.
            from dataclasses import replace
            cfg = to_trade_config(replace(
                self._settings,
                player_system=self.system_combo.currentText(),
                player_station_id=home_station_id,
                ship_name=ship.name,
                capital_cr=int(self.capital_edit.text() or 0),
                mode=mode,
                max_price_age_h=age_h,
                min_profit_cr=self.min_profit_edit.value(),
                min_margin_pct=self.min_margin_edit.value(),
            ), ship)
        except Exception as exc:  # noqa: BLE001
            self._set_error("Настройки поиска некорректны: %s" % exc)
            return
        self._search_running = True
        self.search_btn.setEnabled(False)
        self.states.setCurrentWidget(self._busy_page)
        worker = SearchWorker(rows, cfg, stations, self.pad_combo.currentData())
        worker.finished.connect(self._on_search_finished)
        # Ссылка держит воркер живым до завершения (иначе GC удалит QObject
        # и сигнал исчезнет — PySide6 ownership).
        self._active_workers.append(worker)
        worker.finished.connect(lambda *a: self._active_workers.remove(worker))
        from PySide6.QtCore import QThreadPool
        QThreadPool.globalInstance().start(worker)

    @Slot(list, str)
    def _on_search_finished(self, offers, error: str):
        self._search_running = False
        self.search_btn.setEnabled(True)
        if error:
            self._set_error("Поиск завершился ошибкой: %s" % error)
            return
        ranked = rank_offers(offers)
        self._offers = ranked
        self._populate_results(ranked)
        self.new_offers_found.emit(ranked)
        log.info("Поиск: %d контрактов (ранжирование по CR/час)", len(ranked))

    def _populate_results(self, offers):
        self.results_table.setRowCount(len(offers))
        for row, o in enumerate(offers):
            route = "%s → %s" % (o.buy_station_name, o.sell_station_name)
            if o.legs == 2:
                route += " → %s (петля)" % o.buy_station_name
            values = (route,
                      "%s (%s)" % (o.commodity_name, o.category),
                      "{:,}".format(o.unit_margin_cr).replace(",", " "),
                      "%.1f" % o.margin_pct,
                      str(o.volume_t),
                      "{:,}".format(o.profit_cr).replace(",", " "),
                      "{:,.0f}".format(o.cr_per_h).replace(",", " "),
                      age_flag_label(o.data_age_h, o.age_flag))
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                if col == 0:
                    item.setForeground(QColor(AGE_COLORS.get(o.age_flag, "#000000")))
                    item.setData(Qt.UserRole, o)
                elif col == 7:
                    item.setForeground(QColor(AGE_COLORS.get(o.age_flag, "#000000")))
                self.results_table.setItem(row, col, item)
        if offers:
            self.states.setCurrentWidget(self._results_page)
        else:
            n = 0
            if self._data is not None:
                try:
                    n = len(self._data.get_systems())
                except Exception:  # noqa: BLE001
                    n = 0
            self._empty_label.setText(
                "Контракты не найдены.\nСинхронизировано систем: %d. "
                "Расширьте список систем (data/economy/systems.json) и выполните "
                "синхронизацию экономики, ослабьте фильтры (возраст данных, "
                "мин. прибыль/маржа) или смените режим поиска." % n)
            self.states.setCurrentWidget(self._empty_page)

    def _set_error(self, message: str):
        self._error_label.setText("Ошибка.\n%s" % message)
        self.states.setCurrentWidget(self._error_page)

    def _on_row_double_clicked(self, index):
        row = index.row()
        if row < 0 or row >= len(self._offers):
            return
        o = self._offers[row]
        dlg = QDialog(self)
        dlg.setWindowTitle("Детали контракта")
        dlg.resize(640, 480)
        layout = QVBoxLayout(dlg)
        text = QTextEdit(dlg)
        text.setReadOnly(True)
        text.setFont(QFont("Consolas"))
        text.setPlainText(self._offer_details_text(o))
        layout.addWidget(text)
        close_btn = QPushButton("Закрыть")
        close_btn.clicked.connect(dlg.accept)
        layout.addWidget(close_btn, 0, Qt.AlignRight)
        dlg.exec()

    @staticmethod
    def _offer_details_text(o) -> str:
        """Формула расчёта с подстановкой чисел + provenance (app-spec §7)."""
        lines = [
            "Маршрут: %s → %s%s" % (
                o.buy_station_name, o.sell_station_name,
                " → %s (петля A→B→A)" % o.buy_station_name if o.legs == 2 else ""),
            "Товар: %s (%s, символ %s)" % (o.commodity_name, o.category, o.symbol),
            "",
            "Формула расчёта (подстановка чисел):",
            "  маржа/т   = sell_B − buy_A = %d CR" % o.unit_margin_cr,
            "  маржа, %%  = %d CR/т" % o.unit_margin_cr,
            "  объём     = min(трюм, капитал//цена, supply, demand) = %d т"
            % o.volume_t,
            "  прибыль   = объём × маржа/т = %d × %d = %d CR"
            % (o.volume_t, o.unit_margin_cr, o.profit_cr),
            "  время     = %.1f мин (ног: %d, %s)"
            % (o.time_min, o.legs,
               "[ОЦЕНКА] t_intra/t_dock — см. «Настройки»"),
            "  CR/час    = %d CR / %.1f мин × 60 = %s CR/час"
            % (o.profit_cr, o.time_min,
               "{:,.0f}".format(o.cr_per_h).replace(",", " ")),
            "",
            "Provenance:",
            "  источник: %s" % o.source,
            "  data_date: %s" % o.data_date,
            "  возраст данных: %.1f ч (%s)" % (o.data_age_h,
                                               AGE_LABELS.get(o.age_flag, o.age_flag)),
            "  hop'ов: %d; дистанция: %s"
            % (o.hops, "%.1f ly" % o.distance_ly if o.distance_ly is not None
               else "нет данных (intra-system, координат нет)"),
        ]
        return "\n".join(lines)

    # ------------------------------------------------------------------- sync

    def _build_sync_tab(self):
        page = QWidget()
        root = QVBoxLayout(page)
        self.sync_table = QTableWidget(0, 4)
        self.sync_table.setHorizontalHeaderLabels(
            ("Модуль", "Статус", "Последняя синхронизация", "Детали"))
        self.sync_table.horizontalHeader().setStretchLastSection(True)
        self.sync_table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers)
        root.addWidget(self.sync_table, 1)
        self.economy_age_label = QLabel("")
        self.economy_age_label.setWordWrap(True)
        root.addWidget(self.economy_age_label)
        self.bg_status_label = QLabel("")
        self.bg_status_label.setWordWrap(True)
        root.addWidget(self.bg_status_label)
        btns = QHBoxLayout()
        for module, title in (("ships", "Синхронизировать корабли"),
                              ("modules", "Синхронизировать модули"),
                              ("economy", "Синхронизировать экономику"),
                              ("all", "Синхронизировать всё")):
            b = QPushButton(title)
            b.clicked.connect(lambda _=False, m=module: self._start_sync(m))
            btns.addWidget(b)
        btns.addStretch()
        refresh = QPushButton("Обновить статусы")
        refresh.clicked.connect(self._refresh_sync_tab)
        btns.addWidget(refresh)
        root.addLayout(btns)
        self._refresh_sync_tab()
        self.sync_tab = page
        self.tabs.addTab(page, "Синхронизация")

    def _start_sync(self, module: str):
        log.info("Запрошена синхронизация: %s", module)
        if self._bridge is not None and hasattr(self._bridge, "sync"):
            self._bridge.sync(module)
        else:
            self.sync_requested.emit(module)

    @Slot(object)
    def _on_sync_finished(self, result):
        self._refresh_sync_tab()
        label = MODULE_LABELS.get(result.module, result.module)
        # CR-9/г: модальный диалог — ТОЛЬКО для ошибок синка, запущенного
        # пользователем. Фоновый эконом-синк (~12 ч) — только лог (уведомление
        # уже даёт трей-баллун, tray.py); успех пользовательского синка — лог.
        background = bool(getattr(self._bridge, "last_sync_background", False))
        if background:
            log.info("Фоновая синхронизация '%s' завершена: статус %s "
                     "(%.0f с) — уведомление через трей",
                     label, result.status, result.duration_s)
            return
        if result.status == "error":
            QMessageBox.warning(
                self, "Ошибка синхронизации",
                "Модуль «%s»: статус error (rc=%d).\n"
                "Подробности — logs/app.log."
                % (label, result.rc))
        else:
            log.info("Синхронизация '%s' завершена: статус %s (%.0f с)",
                     label, result.status, result.duration_s)

    def _refresh_sync_tab(self):
        try:
            state = sync_service.get_status()
        except Exception:  # noqa: BLE001
            state = {}
        rows = []
        for key in ("ed_commons_ships", "coriolis_modules", "fdevids_csv",
                    "spansh_economy", "system_coords", "ed_db"):
            entry = state.get(key) or {}
            label = MODULE_LABELS.get(key, key)
            status = entry.get("status", "нет данных")
            last = entry.get("last_sync")
            age_h = None
            dt = _parse_iso(last)
            if dt is not None:
                age_h = max(0.0, (datetime.now(timezone.utc) - dt).total_seconds()
                            / 3600.0)
            detail_parts = []
            if key == "spansh_economy":
                if entry.get("data_date"):
                    detail_parts.append("данные: %s" % entry["data_date"])
                if entry.get("systems_ok") is not None:
                    detail_parts.append("систем ok: %s" % entry["systems_ok"])
                failed = entry.get("systems_failed") or []
                if failed:
                    detail_parts.append("систем с ошибкой: %d" % len(failed))
            elif key == "ed_commons_ships" and entry.get("ships") is not None:
                detail_parts.append("кораблей: %s" % entry["ships"])
            elif key == "coriolis_modules":
                detail_parts.append("модулей: %s" % entry.get("modules", "?"))
            elif key == "ed_db" and entry.get("rows"):
                detail_parts.append("таблиц: %d" % len(entry["rows"]))
            rows.append((label, status,
                         fmt_hours(age_h) if last else "никогда",
                         "; ".join(detail_parts)))
        self._update_disclaimer()
        self.sync_table.setRowCount(len(rows))
        status_colors = {"ok": "#1b7e2a", "partial": "#b07d00",
                         "error": "#b00020"}
        for r, (label, status, age_txt, detail) in enumerate(rows):
            for col, text in enumerate((label, status, age_txt, detail)):
                item = QTableWidgetItem(text)
                if col == 1:
                    item.setForeground(QColor(status_colors.get(status,
                                                                "#607080")))
                self.sync_table.setItem(r, col, item)
        try:
            age_h = sync_service.economy_age_hours(state)
        except Exception:  # noqa: BLE001
            age_h = None
        if age_h is None:
            self.economy_age_label.setText(
                "Возраст данных экономики: нет данных (выполните синхронизацию "
                "экономики).")
            self.economy_age_label.setStyleSheet("color: #b00020;")
        else:
            # CR-13/ж: пороги — из trade_engine (единый источник), не хардкод
            if age_h < FRESH_LIMIT_H:
                color, note = "#1b7e2a", "свежие"
            elif age_h <= STALE_LIMIT_H:
                color, note = "#b07d00", "возможно устарело (>%.0f ч)" % FRESH_LIMIT_H
            else:
                color, note = "#b00020", "устарело (>%.0f ч)" % STALE_LIMIT_H
            self.economy_age_label.setText(
                "Возраст данных экономики: %s — %s." % (fmt_hours(age_h), note))
            self.economy_age_label.setStyleSheet("color: %s;" % color)
        self._update_bg_status()

    def _update_bg_status(self):
        """Статус фонового потока экономики (BackgroundEconomySync.due())."""
        if self._bridge is None or not hasattr(self._bridge, "background_info"):
            self.bg_status_label.setText("")
            return
        try:
            info = self._bridge.background_info()
        except Exception as exc:  # noqa: BLE001
            self.bg_status_label.setText("Фоновая синхронизация: ошибка "
                                         "проверки (%s)." % exc)
            return
        due_txt = "требуется (интервал ~12 ч прошёл)" if info["due"] \
            else "не требуется (следующая через <12 ч)"
        running = " — ИДЁТ СИНХРОНИЗАЦИЯ" if info.get("running") else ""
        self.bg_status_label.setText(
            "Фоновая синхронизация экономики (интервал ~12 ч, порог 6 ч — "
            "economy_update_cadence §4): %s%s." % (due_txt, running))

    @Slot()
    def _bg_tick(self):
        """QTimer ~раз в минуту: только обновление статуса фонового потока.
        Решение о запуске принимает main.py (QTimer -> SyncBridge.
        check_background), чтобы учёт состояний BackgroundEconomySync жил в
        месте (контракт 06a §1.3: планировщик — sync_service, потоки — UI)."""
        self._update_bg_status()

    # -------------------------------------------------------------- settings

    def _build_settings_tab(self):
        page = QWidget()
        form = QFormLayout(page)
        self.set_system_edit = QLineEdit()
        self.set_station_edit = QLineEdit()
        self.set_ship_edit = QLineEdit()
        self.set_capital_edit = QLineEdit()
        self.set_capital_edit.setValidator(QIntValidator(0, 2_000_000_000))  # CR-16/и
        # M3-пробел: запрещённые товары есть в TradeConfig.forbidden_symbols и
        # settings.json, но UI-контрола не было — добавляем (данные не парсятся).
        self.set_forbidden_edit = QLineEdit()
        self.set_forbidden_edit.setPlaceholderText(
            "символы через запятую, напр. Silver, Gold")
        self.set_t_intra = QDoubleSpinBox()
        self.set_t_intra.setRange(0.0, 600.0)
        self.set_t_intra.setSingleStep(0.5)
        self.set_t_intra.setSuffix(" мин")
        self.set_t_dock = QDoubleSpinBox()
        self.set_t_dock.setRange(0.0, 600.0)
        self.set_t_dock.setSingleStep(0.5)
        self.set_t_dock.setSuffix(" мин")
        self.set_min_profit = QSpinBox()
        self.set_min_profit.setRange(0, 2_000_000_000)
        self.set_min_profit.setSingleStep(10_000)
        self.set_notify = QLineEdit()
        self.set_notify.setPlaceholderText("пусто = уведомления выключены")
        self.save_btn = QPushButton("Сохранить")
        self.save_btn.clicked.connect(self._save_settings)
        self.settings_status = QLabel("")
        form.addRow("Система игрока", self.set_system_edit)
        form.addRow("ID станции игрока", self.set_station_edit)
        form.addRow("Корабль", self.set_ship_edit)
        form.addRow("Капитал, CR", self.set_capital_edit)
        form.addRow("Запрещённые товары (символы, через запятую)",
                    self.set_forbidden_edit)
        form.addRow("t_intra (перелёт между станциями) [ОЦЕНКА]",
                   self.set_t_intra)
        form.addRow("t_dock (посадка/торговля) [ОЦЕНКА]", self.set_t_dock)
        form.addRow("Мин. прибыль, CR", self.set_min_profit)
        form.addRow("Порог уведомления, CR/час", self.set_notify)
        form.addRow("", self.save_btn)
        form.addRow("", self.settings_status)
        note = QLabel("Временные параметры — оценки [ОЦЕНКА] (app-spec §5.3); "
                      "изменение пересчитывает CR/час.")
        note.setWordWrap(True)
        form.addRow(note)
        self.settings_tab = page
        self.tabs.addTab(page, "Настройки")

    def _load_settings_tab(self):
        s = self._settings
        self.set_system_edit.setText(s.player_system or "")
        self.set_station_edit.setText(
            "" if s.player_station_id is None else str(s.player_station_id))
        self.set_ship_edit.setText(s.ship_name or "")
        self.set_capital_edit.setText(str(s.capital_cr))
        self.set_forbidden_edit.setText(", ".join(s.forbidden_commodities))
        self.set_t_intra.setValue(s.t_intra_min)
        self.set_t_dock.setValue(s.t_dock_min)
        self.set_min_profit.setValue(s.min_profit_cr)
        self.set_notify.setText(
            "" if s.notify_threshold_cr_per_h is None
            else str(s.notify_threshold_cr_per_h))

    @Slot()
    def _save_settings(self):
        s = self._settings
        s.player_system = self.set_system_edit.text().strip() or s.player_system
        station_txt = self.set_station_edit.text().strip()
        if station_txt:
            try:
                s.player_station_id = int(station_txt)
            except ValueError:
                self.settings_status.setText(
                    "ID станции — число (пусто = не задана).")
                return
        else:
            s.player_station_id = None
        s.ship_name = self.set_ship_edit.text().strip() or s.ship_name
        try:
            s.capital_cr = int(self.set_capital_edit.text().strip() or 0)
        except ValueError:
            self.settings_status.setText("Капитал — целое число CR.")
            return
        # M3-пробел: проброс запрещёнок в settings -> cfg.forbidden_symbols
        s.forbidden_commodities = [
            t.strip() for t in self.set_forbidden_edit.text().split(",") if t.strip()]
        s.t_intra_min = self.set_t_intra.value()
        s.t_dock_min = self.set_t_dock.value()
        s.min_profit_cr = self.set_min_profit.value()
        notify_txt = self.set_notify.text().strip()
        if notify_txt:
            try:
                s.notify_threshold_cr_per_h = float(notify_txt)
            except ValueError:
                self.settings_status.setText(
                    "Порог уведомления — число CR/час (пусто = выкл).")
                return
        else:
            s.notify_threshold_cr_per_h = None
        try:
            save_settings(s)
        except OSError as exc:
            self.settings_status.setText("Не удалось сохранить: %s" % exc)
            return
        self.settings_status.setText("Настройки сохранены (app/settings.json).")
        log.info("Настройки сохранены")
        self._load_filters()
        if self.tabs.currentWidget() is self.search_tab:
            self.run_search()

    # ------------------------------------------------------------------ misc

    def showEvent(self, event):
        super().showEvent(event)
        if not self._initial_done:
            self._initial_done = True
            if self._data is not None:
                self.run_search()

    def closeEvent(self, event):
        self._bg_timer.stop()
        if self._data is not None and hasattr(self._data, "close"):
            try:
                self._data.close()
            except Exception:  # noqa: BLE001
                pass
        log.info("Окно закрыто")
        super().closeEvent(event)