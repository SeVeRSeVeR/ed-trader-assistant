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

from PySide6.QtCore import QEvent, QObject, QRunnable, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFont, QIntValidator
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QGridLayout,
    QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow,
    QMenu, QMessageBox, QPushButton, QSpinBox, QStackedWidget, QTabWidget,
    QTableWidget, QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget,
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
    # U16: имена модулей — человеческие; источник — в тултипе строки
    "ed_commons_ships": "Корабли",
    "coriolis_modules": "Модули",
    "fdevids_csv": "Реестры ID",
    "spansh_economy": "Экономика",
    "system_coords": "Координаты",
    "ed_db": "База данных",
}

MODULE_SOURCES = {
    "ed_commons_ships": "EDCommons",
    "coriolis_modules": "coriolis-data",
    "fdevids_csv": "FDevIDs",
    "spansh_economy": "Spansh",
    "system_coords": "EDSM",
    "ed_db": "локальная БД проекта",
    "ships": "Корабли",
    "modules": "Модули",
    "economy": "Экономика",
    "coords": "Координаты",
    "all": "Всё",
}

# Колонки таблицы результатов (порядок фиксирован; сортировка — по CR/ч, M1).
# «Хопов»/«Ly» — U2: абсолютное усилие поездки (в v1 петли внутри системы).
RESULT_COLUMNS = ("Маршрут", "Товар", "Маржа/т, CR", "Маржа, %", "Объём, т",
                  "Прибыль, CR", "CR/час", "Хопов", "Ly", "Возраст данных")

# Ширины колонок (D2/U1/U14): «Маршрут» — приоритет (Stretch), «Товар» и
# числовые — компактные, «Возраст данных» — сжатая; номера строк убраны
# (vertical header скрыт).
COL_WIDTHS = {1: 150, 2: 100, 3: 90, 4: 80, 5: 110, 6: 100, 7: 90, 8: 40,
              9: 120}

# Тултипы заголовков колонок (U11/U2/U3).
HEADER_HINTS = {
    2: "Маржа на 1 т: цена продажи минус цена покупки",
    3: "Маржа в процентах: спред к цене покупки",
    7: "v1: только петли внутри одной системы (0 переходов)",
    8: "Дистанция между системами в световых годах; «—» — маршрут внутри одной системы",
}

# Ключи сортировки по колонкам таблицы (None — спец-кейс колонки «Ly»).
SORT_COLUMNS = ("buy_station_name", "commodity_name", "unit_margin_cr",
                "margin_pct", "volume_t", "profit_cr", "cr_per_h", "hops",
                None, "data_age_h")

# Статусы синхронизации — человеческий вид (U10); внутренние значения
# (ok/partial/error) остаются в коде и логах.
SYNC_STATUS_LABELS = {"ok": "готово", "partial": "частично", "error": "ошибка"}
SYNC_STATUS_COLORS = {"ok": "#4caf50", "partial": "#b07d00", "error": "#b00020"}


def sync_status_label(status: str) -> str:
    """'ok' -> 'готово' и т.д.; неизвестный статус — как есть."""
    return SYNC_STATUS_LABELS.get(status, status)


def plural(n: int, one: str, few: str, many: str) -> str:
    """Склонение счётных имён: '1 корабль', '2 корабля', '5 кораблей'."""
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return "%d %s" % (n, one)
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return "%d %s" % (n, few)
    return "%d %s" % (n, many)


def _set_left_headers(table: QTableWidget, labels, hints: dict | None = None):
    """Заголовки колонок — по левому краю (D5/U13); тултипы — на заголовках."""
    for col, text in enumerate(labels):
        item = QTableWidgetItem(text)
        item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        if hints and col in hints:
            item.setToolTip(hints[col])
        table.setHorizontalHeaderItem(col, item)


def _sort_key(col: int):
    """Ключ сортировки колонки таблицы результатов (U14)."""
    attr = SORT_COLUMNS[col]
    if attr is None:  # «Ly»: None (нет данных) — в конец списка
        return lambda o: (o.distance_ly is None,
                          o.distance_ly if o.distance_ly is not None else 0.0)
    return lambda o: getattr(o, attr)


# Цвета возрастной маркировки (M2): fresh <6 ч, aged 6–24 ч, stale >24 ч,
# unknown — битый market_update_time станции. Зелёный осветлён (D8) —
# контраст на тёмном фоне; зелёный — ТОЛЬКО за статусами свежести/успеха.
AGE_COLORS = {
    "fresh": "#4caf50",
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


def fmt_data_date(iso: str | None) -> str:
    """Человеческая дата данных (D11/U4): '26.12.2026 21:41 UTC (2.1 ч назад)'.
    Сырой ISO с T/Z в пользовательском тексте не показывается."""
    dt = _parse_iso(iso)
    if dt is None:
        return "нет данных" if not iso else str(iso)
    age_h = max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 3600.0)
    return "%s (%s)" % (dt.strftime("%d.%m.%Y %H:%M UTC"), fmt_hours(age_h))


def _hops_text(o) -> str:
    """Ячейка «Хопов» (U2): intra-system -> '0 (в системе)'; если дистанция
    известна — число переходов."""
    if o.distance_ly is None:
        return "0 (в системе)"
    return str(o.hops)


class SearchWorker(QRunnable, QObject):
    """Поиск контрактов в пуле потоков (UI не блокируется).

    pad_filter — доп. фильтр «класс палы станции» (M3): строка 'S'/'M'/'L'
    или None. Реализован как пост-фильтр по станциям (can_land из trade_engine),
    т.к. TradeConfig фильтрует по пале корабля, а не пале станции.

    Третий элемент сигнала — stale_hint (U8): сколько контрактов нашлось бы
    при ВЫКЛЮЧЕННОМ фильтре возраста (0 — если фильтр уже выключен или всё
    равно пусто); нужно, чтобы пустое состояние явно называло причину.
    """

    finished = Signal(list, str, int)  # (offers, error_message, stale_hint)

    def __init__(self, rows, cfg: TradeConfig, stations, pad_filter: str | None):
        super().__init__()
        QObject.__init__(self)  # PySide6 6.12: база QObject инициализировать явно
        self._rows = rows
        self._cfg = cfg
        self._stations = stations
        self._pad_filter = pad_filter

    def _find(self, cfg: TradeConfig) -> list:
        offers = find_trades(self._rows, cfg, self._stations)
        if self._pad_filter is not None:
            by_id = {st.station_id: st for st in self._stations}
            from app.trade_engine import can_land
            offers = [o for o in offers
                      if can_land(self._pad_filter, by_id.get(o.buy_station_id))
                      and can_land(self._pad_filter, by_id.get(o.sell_station_id))]
        return offers

    def run(self):
        try:
            offers = self._find(self._cfg)
            stale_hint = 0
            if not offers and self._cfg.max_price_age_h is not None:
                try:
                    from dataclasses import replace
                    alt = replace(self._cfg, max_price_age_h=None)
                    stale_hint = len(self._find(alt))
                except Exception:  # noqa: BLE001 — подсказка не критична
                    stale_hint = 0
            self.finished.emit(offers, "", stale_hint)
        except Exception as exc:  # noqa: BLE001 — любая ошибка -> состояние error
            log.exception("SearchWorker: ошибка поиска")
            self.finished.emit([], str(exc), 0)


class SyncDialog(QDialog):
    """Диалог выбора модулей синхронизации (меню трея «Синхронизировать…»
    и вкладка «Синхронизация»): ships / modules / economy (+ coords)."""

    def __init__(self, parent=None, available=("ships", "modules", "economy", "coords")):
        super().__init__(parent)
        self.setWindowTitle("Синхронизация данных")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Выберите модули для синхронизации:"))
        self._checks: dict[str, QCheckBox] = {}
        names = {"ships": "Корабли",
                 "modules": "Модули",
                 "economy": "Экономика",
                 "coords": "Координаты систем"}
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
        self._sort_col: int | None = None      # активная колонка сортировки
        self._sort_order = Qt.DescendingOrder
        self._last_age_filter = (False, 0.0)   # (фильтр вкл?, значение spins)
        self._last_stale_hint = 0              # U8: причина пустого результата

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
        # U12: шаг 1 ч, 0 знаков после запятой — «6 ч» вместо «6,00 ч»
        self.age_edit = QSpinBox()
        self.age_edit.setRange(0, 168)
        self.age_edit.setSingleStep(1)
        self.age_edit.setSuffix(" ч")
        # U6: чекбокс «фильтровать по возрасту» — ВЫКЛЮЧЕН по умолчанию;
        # строки старше порога не скрываются, а помечаются «возможно
        # устарело» (пороги — общие константы trade_engine).
        self.age_check = QCheckBox("фильтровать по возрасту")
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
        # U9: настройки — дефолты; кнопка возвращает поля фильтров к ним
        self.reset_btn = QPushButton("Сбросить к настройкам")
        self.reset_btn.clicked.connect(self._reset_filters_to_settings)

        # D4: сетка 2×N с ровными правыми краями ячеек; чекбокс возраста —
        # отдельной строкой (row 5), выровнен по левому краю ячеек (col 1).
        grid.addWidget(QLabel("Система игрока"), 0, 0)
        grid.addWidget(self.system_combo, 0, 1)
        grid.addWidget(QLabel("Станция игрока"), 0, 2)
        grid.addWidget(self.station_combo, 0, 3)
        grid.addWidget(QLabel("Корабль"), 1, 0)
        grid.addWidget(self.ship_combo, 1, 1)
        grid.addWidget(QLabel("Капитал, CR"), 1, 2)
        grid.addWidget(self.capital_edit, 1, 3)
        grid.addWidget(QLabel("Схема поиска"), 2, 0)
        grid.addWidget(self.mode_combo, 2, 1)
        grid.addWidget(QLabel("Макс. возраст данных"), 2, 2)
        grid.addWidget(self.age_edit, 2, 3)
        grid.addWidget(QLabel("Мин. прибыль, CR"), 3, 0)
        grid.addWidget(self.min_profit_edit, 3, 1)
        grid.addWidget(QLabel("Мин. маржа"), 3, 2)
        grid.addWidget(self.min_margin_edit, 3, 3)
        grid.addWidget(QLabel("Класс палы станций"), 4, 0)
        grid.addWidget(self.pad_combo, 4, 1)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(self.reset_btn)
        btn_row.addWidget(self.search_btn)
        grid.addLayout(btn_row, 4, 3)
        grid.addWidget(self.age_check, 5, 1)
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
        # U8: пустой результат — причина И действия рядом: синхронизация
        # систем и снятие фильтра возраста (видимость — по ситуации).
        empty_btns = QHBoxLayout()
        empty_btns.addStretch()
        self._empty_sync_btn = QPushButton("Синхронизировать экономику/системы")
        self._empty_sync_btn.clicked.connect(
            lambda: self._start_sync("economy"))
        empty_btns.addWidget(self._empty_sync_btn)
        self._empty_age_btn = QPushButton("Снять фильтр возраста")
        self._empty_age_btn.clicked.connect(self._clear_age_filter_and_search)
        empty_btns.addWidget(self._empty_age_btn)
        empty_btns.addStretch()
        empty_layout.addLayout(empty_btns)
        empty_layout.addStretch()
        self._empty_page = empty

        self.results_table = QTableWidget(0, len(RESULT_COLUMNS))
        _set_left_headers(self.results_table, RESULT_COLUMNS, HEADER_HINTS)
        hdr = self.results_table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hdr.setStretchLastSection(False)
        # D2/U1: «Маршрут» — приоритет ширины (тянется вместе с окном)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col, width in COL_WIDTHS.items():
            self.results_table.setColumnWidth(col, width)
        # U14: номера строк убраны
        self.results_table.verticalHeader().setVisible(False)
        self.results_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows)
        self.results_table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers)
        # U7: детали discoverable — двойной клик, Enter, контекстное меню
        self.results_table.doubleClicked.connect(
            lambda index: self._open_details(index.row()))
        self.results_table.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu)
        self.results_table.customContextMenuRequested.connect(
            self._on_results_context_menu)
        self.results_table.installEventFilter(self)
        # U14/D16: стрелка сортировки на активной колонке — текстовая
        # (дефолтная Qt-стрелка у правого края широкой колонки выглядит
        # как отдельный артефакт); дефолт — CR/час desc
        hdr.setSortIndicatorShown(False)
        self._refresh_sort_headers()
        hdr.sectionClicked.connect(self._on_header_clicked)
        self._results_page = self.results_table

        self.states.addWidget(busy)
        self.states.addWidget(err)
        self.states.addWidget(empty)
        self.states.addWidget(self._results_page)
        root.addWidget(self.states, 1)

        # U7: постоянная подсказка, как открыть детали расчёта
        hint = QLabel("Двойной клик или Enter по строке — формула расчёта; "
                      "правый клик — контекстное меню.")
        hint.setStyleSheet("color: #b0b8bf;")
        root.addWidget(hint)
        self.disclaimer = QLabel("")
        self.disclaimer.setWordWrap(True)
        self.disclaimer.setStyleSheet("color: #b0b8bf;")  # D11: светлее серый
        root.addWidget(self.disclaimer)
        self._update_disclaimer()
        self.search_tab = page
        self.tabs.addTab(page, "Поиск контрактов")

    @Slot()
    def _reset_filters_to_settings(self):
        """U9: поля фильтров вкладки поиска — к значениям из настроек."""
        self.pad_combo.setCurrentIndex(0)
        self._load_filters()

    @Slot()
    def _clear_age_filter_and_search(self):
        """U8: действие из пустого состояния — снять фильтр возраста, найти."""
        self.age_check.setChecked(False)
        self.run_search()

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
        # D11/U4: дата по-человечески («26.12.2026 21:41 UTC (N ч назад)»),
        # без сырого ISO с T/Z.
        date_txt = fmt_data_date(data_date) if data_date else "нет данных"
        self.disclaimer.setText(
            "Данные от %s. Цены в игре могут отличаться от показанных. "
            "«Вся вселенная» = синхронизированные системы (%s). "
            "Расчёт времени — модель [ОЦЕНКА], настраивается в «Настройках». "
            # M3-пробел: данных о permits/репутации в проекте НЕТ — честно
            # говорим об этом вместо молчаливого «всё проверено».
            "Разрешения (permits) и репутация фракций станций не проверяются "
            "— нет данных в проекте."
            % (date_txt, plural(n_systems, "система", "системы", "систем")))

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
        # U6/CR-4: max_price_age_h=None — легальное значение («без фильтра»):
        # чекбокс «фильтровать по возрасту» ВЫКЛЮЧЕН; спинбокс держит разумное
        # значение 6 ч на случай, если пользователь включит фильтр. Числовое
        # значение настроек — фильтр включён (настройки = дефолты, U9).
        if s.max_price_age_h is None:
            self.age_check.setChecked(False)
            self.age_edit.setValue(6)
        else:
            self.age_check.setChecked(True)
            self.age_edit.setValue(int(round(s.max_price_age_h)))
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
            QMessageBox.warning(self, "Схема «от станции»",
                                "Выберите станцию игрока — режим «от станции» "
                                "требует её указания.")
            return
        age_on = self.age_check.isChecked()
        age_val = float(self.age_edit.value())
        self._last_age_filter = (age_on, age_val)
        age_h = age_val if age_on else None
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

    @Slot(list, str, int)
    def _on_search_finished(self, offers, error: str, stale_hint: int):
        self._search_running = False
        self.search_btn.setEnabled(True)
        if error:
            self._set_error("Поиск завершился ошибкой: %s" % error)
            return
        ranked = rank_offers(offers)
        if self._sort_col is not None:
            # пользователь уже сортировал таблицу — применить его колонку
            # к новому результату (иначе стрелка и порядок разойдутся)
            ranked = sorted(ranked, key=_sort_key(self._sort_col),
                            reverse=(self._sort_order == Qt.DescendingOrder))
        self._offers = ranked
        self._last_stale_hint = stale_hint
        self._populate_results(ranked)
        self.new_offers_found.emit(ranked)
        log.info("Поиск: %d контрактов (ранжирование по CR/час)", len(ranked))

    def _on_header_clicked(self, col: int):
        """U14/D2: клик по заголовку колонки — сортировка по ней; повторный
        клик той же колонки меняет направление."""
        if col == self._sort_col:
            order = (Qt.AscendingOrder if self._sort_order == Qt.DescendingOrder
                     else Qt.DescendingOrder)
        else:
            order = (Qt.AscendingOrder if col in (0, 1)
                     else Qt.DescendingOrder)
        self._sort_col, self._sort_order = col, order
        self._offers = sorted(self._offers, key=_sort_key(col),
                              reverse=(order == Qt.DescendingOrder))
        self._refresh_sort_headers()
        self._populate_results(self._offers)

    def _refresh_sort_headers(self):
        """D16: текстовая стрелка сортировки на заголовке активной
        колонки; дефолт (колонка ещё не выбрана) — CR/час desc."""
        col = 6 if self._sort_col is None else self._sort_col
        order = (Qt.DescendingOrder if self._sort_col is None
                 else self._sort_order)
        for i, name in enumerate(RESULT_COLUMNS):
            arrow = ""
            if i == col:
                arrow = " ▼" if order == Qt.DescendingOrder else " ▲"
            item = QTableWidgetItem(name + arrow)
            item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            if i in HEADER_HINTS:
                item.setToolTip(HEADER_HINTS[i])
            self.results_table.setHorizontalHeaderItem(i, item)

    def _populate_results(self, offers):
        self.results_table.setRowCount(len(offers))
        for row, o in enumerate(offers):
            # U1/D12: полный текст маршрута («Daedalus → Abraham Lincoln →
            # Daedalus») без усечения станций + тултип с полным значением;
            # одинаковые по числам сделки РАЗНЫХ станций различимы шириной
            # колонки «Маршрут» (не дедуплицируются — станции легитимны).
            route = "%s → %s" % (o.buy_station_name, o.sell_station_name)
            if o.legs == 2:
                route += " → %s (петля)" % o.buy_station_name
            age_txt = age_flag_label(o.data_age_h, o.age_flag)
            values = (route,
                      "%s (%s)" % (o.commodity_name, o.category),
                      "{:,}".format(o.unit_margin_cr).replace(",", " "),
                      "%.1f" % o.margin_pct,
                      str(o.volume_t),
                      "{:,}".format(o.profit_cr).replace(",", " "),
                      "{:,.0f}".format(o.cr_per_h).replace(",", " "),
                      _hops_text(o),
                      "%.1f" % o.distance_ly if o.distance_ly is not None
                      else "—",
                      age_txt)
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                if col == 0:
                    # D8: маршрут — нейтральный цвет (зелёный оставлен за
                    # статусами свежести); U1: тултип полного значения.
                    item.setToolTip(route)
                elif col == 1:
                    item.setToolTip(text)
                elif col == 7:
                    item.setToolTip("v1: только петли внутри одной системы "
                                    "(0 переходов)")
                elif col == 9:
                    item.setForeground(QColor(AGE_COLORS.get(o.age_flag,
                                                              "#000000")))
                    item.setToolTip(text)
                self.results_table.setItem(row, col, item)
        if offers:
            self._refresh_sort_headers()
            self.states.setCurrentWidget(self._results_page)
        else:
            self._show_empty_state()

    def _show_empty_state(self):
        """U8: пустой результат — сколько систем синхронизировано, явная
        причина (если возраст) и действия кнопками под текстом."""
        n = 0
        if self._data is not None:
            try:
                n = len(self._data.get_systems())
            except Exception:  # noqa: BLE001
                n = 0
        lines = ["Контракты не найдены.",
                 "Синхронизировано систем: %s." % plural(n, "система",
                                                         "системы", "систем")]
        age_on, age_val = self._last_age_filter
        if age_on:
            if self._last_stale_hint:
                lines.append(
                    "Возможно, причина — фильтр возраста данных (≤ %g ч): "
                    "без фильтра нашлось бы %s — данные старше %g ч не "
                    "скрываются, а помечаются «возможно устарело»."
                    % (age_val,
                       plural(self._last_stale_hint, "контракт", "контракта",
                              "контрактов"), age_val))
            else:
                lines.append(
                    "Фильтр возраста данных включён (≤ %g ч) — попробуйте "
                    "выключить." % age_val)
            lines.append("Если нужных систем нет — синхронизируйте экономику "
                         "и добавьте системы в список синхронизации.")
        self._empty_label.setText("\n".join(lines))
        self._empty_age_btn.setVisible(age_on)
        self.states.setCurrentWidget(self._empty_page)

    def _set_error(self, message: str):
        self._error_label.setText("Ошибка.\n%s" % message)
        self.states.setCurrentWidget(self._error_page)

    def _on_results_context_menu(self, pos):
        """U7: контекстное меню строки — «Детали расчёта…»."""
        index = self.results_table.indexAt(pos)
        if not index.isValid() or index.row() >= len(self._offers):
            return
        row = index.row()
        menu = QMenu(self)
        act = menu.addAction("Детали расчёта…")
        chosen = menu.exec(self.results_table.viewport().mapToGlobal(pos))
        if chosen is act:
            self._open_details(row)

    def eventFilter(self, obj, event):
        """U7: Enter на выбранной строке — то же, что двойной клик."""
        if obj is self.results_table and event.type() == QEvent.Type.KeyPress \
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            row = self.results_table.currentRow()
            if 0 <= row < len(self._offers):
                self._open_details(row)
                return True
        return super().eventFilter(obj, event)

    def _open_details(self, row: int):
        if row < 0 or row >= len(self._offers):
            return
        o = self._offers[row]
        dlg = QDialog(self)
        dlg.setWindowTitle("Детали контракта")
        layout = QVBoxLayout(dlg)
        text = QTextEdit(dlg)
        text.setReadOnly(True)
        text.setFont(QFont("Consolas"))
        text.setPlainText(self._offer_details_text(o))
        # D3: рамка блока и фокус — в палитре приложения (серый + зелёный
        # акцент), а не системный акцентный цвет
        text.setStyleSheet("QTextEdit { background-color: #2b2e33; "
                           "border: 1px solid #565c63; }")
        text.setMinimumWidth(640)
        # D10/D15/U15: высота — по содержимому С учётом переносов строк
        # (детерминированный расчёт по ширине блока; document().size() до
        # лейаута ненадёжен): последняя строка не обрезается
        text.document().setDocumentMargin(6)
        fm = text.fontMetrics()
        per_line = max(20, int(620 / max(1, fm.averageCharWidth())))
        n_visual = 0
        for ln in text.toPlainText().split("\n"):
            n_visual += max(1, -(-len(ln) // per_line))
        text.setFixedHeight(n_visual * fm.height() + 20)
        layout.addWidget(text)
        close_btn = QPushButton("Закрыть")
        close_btn.setStyleSheet(
            "QPushButton { border: 1px solid #565c63; padding: 4px 18px; }"
            " QPushButton:focus { border: 1px solid #4caf50; }")
        close_btn.clicked.connect(dlg.accept)
        layout.addWidget(close_btn, 0, Qt.AlignRight)
        dlg.adjustSize()
        dlg.exec()

    @staticmethod
    def _offer_details_text(o) -> str:
        """Формула расчёта с подстановкой чисел + источник данных (D9/U10:
        без жаргона «Provenance»/«hop'ов»/sell_B/buy_A)."""
        dist_txt = ("%.1f ly" % o.distance_ly if o.distance_ly is not None
                    else "— (маршрут внутри одной системы)")
        lines = [
            "Маршрут: %s → %s%s" % (
                o.buy_station_name, o.sell_station_name,
                " → %s (петля A→B→A)" % o.buy_station_name if o.legs == 2 else ""),
            "Товар: %s (%s, символ %s)" % (o.commodity_name, o.category, o.symbol),
            "",
            "Формула расчёта (подстановка чисел):",
            # D14: метки выровнены по ширине — в моноширинном шрифте знаки
            # «=» встают в одну колонку
            # D19/U18: неразрывный пробел между числом и единицей — значение
            # не разрывается переносом строки
            "  маржа/т  = цена продажи на станции B − цена покупки на станции "
            "A = %d\u00A0CR" % o.unit_margin_cr,
            "  маржа, %% = %.1f\u00A0%% (спред к цене покупки)" % o.margin_pct,
            "  объём    = минимум из: трюм, капитал/цена, предложение A, "
            "спрос B = %d\u00A0т" % o.volume_t,
            "  прибыль  = объём × маржа/т = %d × %d = %d\u00A0CR"
            % (o.volume_t, o.unit_margin_cr, o.profit_cr),
            "  время    = %.1f\u00A0мин (ног: %d, [ОЦЕНКА] время перелёта и "
            "посадки — см. «Настройки»)" % (o.time_min, o.legs),
            "  CR/час   = %d\u00A0CR / %.1f\u00A0мин × 60 = %s\u00A0CR/час"
            % (o.profit_cr, o.time_min,
               "{:,.0f}".format(o.cr_per_h).replace(",", " ")),
            "",
            "Источник данных:",
            "  источник: %s" % o.source,
            "  дата данных: %s" % fmt_data_date(o.data_date),
            "  возраст данных: %.1f ч (%s)" % (o.data_age_h,
                                               AGE_LABELS.get(o.age_flag, o.age_flag)),
            "  переходов: %d; дистанция: %s" % (o.hops, dist_txt),
        ]
        return "\n".join(lines)

    # ------------------------------------------------------------------- sync

    def _build_sync_tab(self):
        page = QWidget()
        root = QVBoxLayout(page)
        self.sync_table = QTableWidget(0, 4)
        _set_left_headers(self.sync_table,
                          ("Модуль", "Статус", "Последняя синхронизация",
                           "Детали"))
        hdr = self.sync_table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        # D1/U13: «Модуль» ~200 px, «Последняя синхронизация» ~180 px,
        # «Детали» — stretch; заголовки по левому краю (D5).
        self.sync_table.setColumnWidth(0, 200)
        self.sync_table.setColumnWidth(2, 180)
        hdr.setStretchLastSection(True)
        self.sync_table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers)
        # D5/U13: высота таблицы — по содержимому (без пустоты), кнопки —
        # панелью сразу под таблицей.
        root.addWidget(self.sync_table)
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
        self.economy_age_label = QLabel("")
        self.economy_age_label.setWordWrap(True)
        root.addWidget(self.economy_age_label)
        self.bg_status_label = QLabel("")
        self.bg_status_label.setWordWrap(True)
        self.bg_status_label.setStyleSheet("color: #b0b8bf;")
        root.addWidget(self.bg_status_label)
        root.addStretch(1)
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
            # U10/U13: «Детали» — человеческий список («49 кораблей»,
            # «96 модулей», «1 система»), без сырого ISO и «систем ok».
            detail_parts = []
            if key == "spansh_economy":
                if entry.get("data_date"):
                    detail_parts.append("данные от %s"
                                        % fmt_data_date(entry["data_date"]))
                if entry.get("systems_ok") is not None:
                    detail_parts.append(plural(entry["systems_ok"], "система",
                                               "системы", "систем"))
                failed = entry.get("systems_failed") or []
                if failed:
                    detail_parts.append(plural(len(failed), "система",
                                               "системы", "систем")
                                        + " с ошибкой")
            elif key == "ed_commons_ships" and entry.get("ships") is not None:
                detail_parts.append(plural(entry["ships"], "корабль",
                                           "корабля", "кораблей"))
            elif key == "coriolis_modules" and entry.get("modules") is not None:
                detail_parts.append(plural(entry["modules"], "модуль",
                                           "модуля", "модулей"))
            elif key == "fdevids_csv" and entry.get("rows") is not None:
                detail_parts.append(plural(entry["rows"], "запись", "записи",
                                           "записей"))
            elif key == "system_coords" and entry.get("systems_ok") is not None:
                detail_parts.append(plural(entry["systems_ok"], "система",
                                           "системы", "систем"))
            elif key == "ed_db" and entry.get("rows"):
                detail_parts.append(plural(len(entry["rows"]), "таблица",
                                           "таблицы", "таблиц"))
            rows.append((key, label, status,
                         fmt_hours(age_h) if last else "никогда",
                         "; ".join(detail_parts)))
        self._update_disclaimer()
        self.sync_table.setRowCount(len(rows))
        for r, (key, label, status, age_txt, detail) in enumerate(rows):
            # U10: статусы — «готово / частично / ошибка» (внутренние
            # ok/partial/error остаются в кодах и логах)
            for col, text in enumerate((label, sync_status_label(status),
                                        age_txt, detail)):
                item = QTableWidgetItem(text)
                # D1/U13: тултип на обрезанные значения; U16: источник
                # модуля — в тултипе имени (имя без внутреннего жаргона)
                item.setToolTip(
                    "Источник: %s" % MODULE_SOURCES.get(key, key)
                    if col == 0 else text)
                if col == 1:
                    item.setForeground(QColor(SYNC_STATUS_COLORS.get(
                        status, "#607080")))
                self.sync_table.setItem(r, col, item)
        # D5: высота таблицы — по содержимому (строки статусов без пустоты)
        row_h = max(self.sync_table.verticalHeader().defaultSectionSize(),
                    self.sync_table.fontMetrics().height() + 8)
        hdr_h = self.sync_table.horizontalHeader().sizeHint().height() or row_h
        self.sync_table.setFixedHeight(hdr_h + row_h * len(rows) + 4)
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
                color, note = "#4caf50", "свежие"  # D8: зелёный осветлён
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
        # D6/U4: без ссылок на внутренние документы; пользовательская суть
        due_txt = "требуется: скоро начнётся (интервал ~12 ч)" if info["due"] \
            else "не требуется: следующая через <12 ч"
        running = " — синхронизация выполняется сейчас" \
            if info.get("running") else ""
        self.bg_status_label.setText(
            "Фоновая синхронизация экономики %s%s." % (due_txt, running))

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
        root = QVBoxLayout(page)
        # D13: поля сгруппированы секциями с подзаголовками
        grp_player = QGroupBox("Игрок")
        form_player = QFormLayout(grp_player)
        self.set_system_edit = QLineEdit()
        self.set_system_edit.textEdited.connect(
            lambda _t: self._refresh_station_combo(None))
        # U5: станция игрока — дропдаун станций синхронизированной системы
        # (раньше — ручной ввод внутреннего ID, которого у игрока нет)
        self.set_station_combo = QComboBox()
        self.set_station_hint = QLabel("")
        self.set_station_hint.setWordWrap(True)
        self.set_station_hint.setStyleSheet("color: #b0b8bf;")
        form_player.addRow("Система игрока", self.set_system_edit)
        form_player.addRow("Станция игрока", self.set_station_combo)
        form_player.addRow(self.set_station_hint)
        root.addWidget(grp_player)

        grp_ship = QGroupBox("Корабль и капитал")
        form_ship = QFormLayout(grp_ship)
        self.set_ship_edit = QLineEdit()
        self.set_capital_edit = QLineEdit()
        self.set_capital_edit.setValidator(QIntValidator(0, 2_000_000_000))  # CR-16/и
        form_ship.addRow("Корабль", self.set_ship_edit)
        form_ship.addRow("Капитал, CR", self.set_capital_edit)
        root.addWidget(grp_ship)

        grp_time = QGroupBox("Временные модели [ОЦЕНКА]")
        form_time = QFormLayout(grp_time)
        # U10: подписи человеческие, без внутренних имён t_intra/t_dock
        self.set_t_intra = QDoubleSpinBox()
        self.set_t_intra.setRange(0.0, 600.0)
        self.set_t_intra.setSingleStep(0.5)
        self.set_t_intra.setSuffix(" мин")
        self.set_t_dock = QDoubleSpinBox()
        self.set_t_dock.setRange(0.0, 600.0)
        self.set_t_dock.setSingleStep(0.5)
        self.set_t_dock.setSuffix(" мин")
        form_time.addRow("Время на перелёт между станциями [оценка]",
                         self.set_t_intra)
        form_time.addRow("Время на посадку и торговлю [оценка]",
                         self.set_t_dock)
        root.addWidget(grp_time)

        grp_notify = QGroupBox("Уведомления")
        form_notify = QFormLayout(grp_notify)
        self.set_notify = QLineEdit()
        self.set_notify.setPlaceholderText("пусто = уведомления выключены")
        form_notify.addRow("Порог уведомления, CR/час", self.set_notify)
        root.addWidget(grp_notify)

        grp_forbidden = QGroupBox("Запрещённые товары")
        form_forbidden = QFormLayout(grp_forbidden)
        # M3-пробел: запрещённые товары есть в TradeConfig.forbidden_symbols и
        # settings.json, но UI-контрола не было — добавляем (данные не парсятся).
        self.set_forbidden_edit = QLineEdit()
        self.set_forbidden_edit.setPlaceholderText(
            "символы через запятую, напр. Silver, Gold")
        form_forbidden.addRow(self.set_forbidden_edit)
        root.addWidget(grp_forbidden)

        # U9: «Мин. прибыль» — только на вкладке поиска (здесь дубля нет)
        self.save_btn = QPushButton("Сохранить")
        self.save_btn.clicked.connect(self._save_settings)
        self.settings_status = QLabel("")
        root.addWidget(self.save_btn, 0, Qt.AlignLeft)
        root.addWidget(self.settings_status)
        # D7/U4: без ссылок на внутренние документы
        note = QLabel("Временные параметры — оценки; изменение пересчитывает "
                      "CR/час.")
        note.setWordWrap(True)
        note.setStyleSheet("color: #b0b8bf;")
        root.addWidget(note)
        root.addStretch(1)
        self.settings_tab = page
        self.tabs.addTab(page, "Настройки")

    def _refresh_station_combo(self, select_id):
        """U5: дропдаун «Станция игрока» — станции системы игрока (econ_markets
        в ed.db). select_id — какую станцию выбрать (None — «не задана»).
        Система не синхронизирована — дропдаун пуст + пояснение."""
        combo = self.set_station_combo
        combo.clear()
        self.set_station_hint.setText("")
        sys_name = self.set_system_edit.text().strip()
        if self._data is None:
            self.set_station_hint.setText(
                "Данные недоступны — выполните синхронизацию "
                "(вкладка «Синхронизация»).")
            return
        try:
            systems = self._data.get_systems()
        except DataLayerError:
            systems = []
        sys_id = None
        if sys_name:
            sys_id = next((s.id64 for s in systems
                           if s.name.lower() == sys_name.lower()), None)
        if sys_id is None:
            self.set_station_hint.setText(
                "Укажите систему игрока." if not sys_name else
                "Система «%s» не синхронизирована — список станций "
                "недоступен." % sys_name)
            return
        try:
            stations = self._data.get_stations(sys_id)
        except DataLayerError:
            stations = []
        combo.addItem("не задана", None)
        for st in stations:
            combo.addItem(st.station_name, st.station_id)
        if not stations:
            self.set_station_hint.setText(
                "В базе нет станций для системы «%s»." % sys_name)
            return
        idx = combo.findData(select_id)
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        if select_id is not None and idx < 0:
            self.set_station_hint.setText(
                "Прежняя станция не найдена в этой системе — выберите из "
                "списка.")

    def _load_settings_tab(self):
        s = self._settings
        self.set_system_edit.setText(s.player_system or "")
        self.set_ship_edit.setText(s.ship_name or "")
        self.set_capital_edit.setText(str(s.capital_cr))
        self.set_forbidden_edit.setText(", ".join(s.forbidden_commodities))
        self.set_t_intra.setValue(s.t_intra_min)
        self.set_t_dock.setValue(s.t_dock_min)
        self.set_notify.setText(
            "" if s.notify_threshold_cr_per_h is None
            else str(s.notify_threshold_cr_per_h))
        self._refresh_station_combo(s.player_station_id)

    @Slot()
    def _save_settings(self):
        s = self._settings
        s.player_system = self.set_system_edit.text().strip() or s.player_system
        # U5: станция — из дропдауна (currentData: station_id или None)
        s.player_station_id = self.set_station_combo.currentData()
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