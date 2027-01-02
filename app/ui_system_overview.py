# -*- coding: utf-8 -*-
"""Пассивный виджет «Текущая система» (задача W4-J3, пачка 4B).

`SystemOverviewWidget(QWidget)` — две внутренние вкладки: «Обзор системы
(по журналу)» и «Отслеживание модулей (Watchlist)». Виджет отображает
ТОЛЬКО переданные вызывающим данные (структуры `system_scan.summarize_system`
и `module_watch.check_system_watchlist`) и действия отдаёт наружу
`Signal`-сигналами: сам не читает файлы журнала, не обращается к EDDN/Spansh,
не читает БД кэша и не запускает модальные окна `exec()`. Сохранение
watchlist в профиль делает вызывающий (ГЧ) по сигналу `watchlist_changed` —
виджет файлы watchlist не пишет.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app import tooltip_utils

#: Подписи режимов комбобокса пресета (itemData — ключ режима).
PRESET_MODE_LABELS = (
    ("custom", "Мой список модулей (Watchlist)"),
    ("merc_coins", "Модули за Merc Coins"),
    ("powerplay", "Powerplay-модули"),
    ("preeng_cg", "Преинженерные CG (по наградам)"),
)

#: Подсказки по режимам: текст пресета выбирается по режиму из этого
#: словаря внутри модуля виджета. Для powerplay/preeng_cg — специфические
#: предупреждения о неполноте публикаций EDDN (тексты пресетов модуля).
PRESET_MODE_HINTS = {
    "custom": (
        "Проверяются только символы вашего списка модулей. Цена находится "
        "в своей валюте, двойное условие по валюте не применяется."
    ),
    "merc_coins": (
        "Пресет: все Merc-модули каталога. Хит засчитывается только при "
        "цене в Merc Coins — обычный кредитный модуль с тем же символом "
        "ложным сигналом не считается."
    ),
    "powerplay": (
        "Часть модулей Powerplay и tech broker отбрасывается публикациями "
        "EDDN из-за правила sku — отсутствие модуля в результатах НЕ "
        "доказывает, что его нет у станции в игре"
    ),
    "preeng_cg": (
        "Преинженерные модули за Community Goal обычно выдавались только как "
        "награды за кампании и в постоянной витрине магазинов не продаются — "
        "сигнал по ним почти всегда пустой, и пустой результат не означает "
        "поломку поиска"
    ),
}

SYSTEM_UNDETERMINED = "текущая система не определена по журналу"
NO_STATIONS_PASSED = "данные списка станций не переданы"
NO_MISSIONS_PASSED = "список заданий недоступен/не передан"
STOP_PREFIX = "Проверка остановлена пользователем: "

# m1-UX (2027-01-02): таблица результатов Watchlist — заголовки целиком
# помещаются в usual-width окна «Текущей системы»: ширины колонок
# подбираются ПОД ТЕКУЩИЙ ШРИФТ в рантайме (fontMetrics + запас), режим
# Interactive + тултипы заголовков (образец проекта — window.py
# _set_left_headers/COL_WIDTHS). При узком окне Qt сам обрезает заголовок
# многоточием, полный текст даёт тултип.
WATCH_HEADERS = ("Модуль", "Станция / система", "Цена", "Данные репорта",
                 "Новое")
WATCH_COL_MIN_WIDTH = 64
WATCH_COL_EXTRA = 16
WATCH_HEADER_HINTS = (
    "Модуль: название из репорта EDDN (или symbol; пометка «название из "
    "репорта» — названия нет в каталоге).",
    "Станция и система, где найден репорт наличия.",
    "Цена в своей валюте (Merc Coins или CR) — дословно из модели, виджет "
    "её не пересчитывает.",
    "Возраст репорта EDDN (данные подтверждения наличия); точное время — в "
    "тултипе ячейки.",
    "«новое» — хит ещё не подтверждён (ключ позиции не в наборе "
    "подтверждённых); без набора подтверждений все хиты «новое».",
)


def _status_style(warning: bool) -> str:
    return "color: #c62828;" if warning else ""


def _fit_columns_to_headers(table, headers, *, minimum, extra) -> None:
    """Ширины колонок под полный текст заголовков ПО ТЕКУЩЕМУ шрифту
    (m1-UX, 2027-01-02). При узком окне Qt обрезает заголовок многоточием,
    полный текст даёт тултип заголовка (деградация честная, с намёком)."""
    fm = table.horizontalHeader().fontMetrics()
    for col, text in enumerate(headers):
        table.setColumnWidth(
            col, max(minimum, fm.horizontalAdvance(text) + extra))


class SystemOverviewWidget(QWidget):
    """Пассивный виджет «Текущая система»: обзор по журналу + Watchlist."""

    refresh_overview_requested = Signal()
    import_outfitting_requested = Signal()
    watch_check_requested = Signal(object)
    watch_stop_requested = Signal()
    watchlist_changed = Signal(object)
    add_from_loadout_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._last_overview: dict = {}
        self._overview_groups: list = []
        self.group_checkboxes: dict = {}

        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs)
        self.tabs.addTab(self._build_overview_tab(),
                         "Обзор системы (по журналу)")
        self.tabs.addTab(self._build_watch_tab(),
                         "Отслеживание модулей (Watchlist)")
        self.set_busy(False)

    # ------------------------------------------------------------------
    # Вкладка «Обзор системы (по журналу)»
    # ------------------------------------------------------------------
    def _build_overview_tab(self) -> QWidget:
        tab = QWidget()
        root = QVBoxLayout(tab)

        head = QGridLayout()
        head.setHorizontalSpacing(8)
        self.system_label = QLabel(SYSTEM_UNDETERMINED)
        self.system_label.setStyleSheet("font-weight: bold;")
        self.fss_label = QLabel("")
        self.fss_label.setWordWrap(True)
        self.source_label = QLabel("")
        self.source_label.setWordWrap(True)
        head.addWidget(self.system_label, 0, 0)
        head.addWidget(self.fss_label, 1, 0, 1, 2)
        head.addWidget(self.source_label, 2, 0, 1, 2)
        root.addLayout(head)

        ctrl_row = QHBoxLayout()
        self.refresh_btn = QPushButton("Обновить обзор из журнала")
        tooltip_utils.set_widget_tooltip(
            self.refresh_btn,
            "Перечитать состояние системы из файлов журнала игры и показать "
            "обновлённый обзор (виджет файлы сам не читает).",
        )
        self.refresh_btn.clicked.connect(self._on_refresh_clicked)
        ctrl_row.addWidget(self.refresh_btn)
        ctrl_row.addStretch(1)
        root.addLayout(ctrl_row)

        self.group_checks_box = QHBoxLayout()
        self.group_checks_box.addWidget(QLabel("Фильтр групп сигналов:"))
        root.addLayout(self.group_checks_box)

        self.signals_table = QTableWidget(0, 3)
        self.signals_table.setHorizontalHeaderLabels(
            ("Сигнал / место", "Тип", "Данные журнала от / возраст"))
        self.signals_table.setSortingEnabled(False)
        self.signals_table.verticalHeader().setVisible(False)
        tooltip_utils.set_widget_tooltip(
            self.signals_table,
            "Сигналы системы по журналу. Снятие галочки группы фильтрует "
            "таблицу локально, без перечитывания файлов журнала.",
        )
        root.addWidget(self.signals_table, 1)

        self.notes_label = QLabel("")
        self.notes_label.setWordWrap(True)
        self.notes_label.setVisible(False)
        root.addWidget(self.notes_label)

        self.bodies_label = QLabel("")
        self.bodies_label.setWordWrap(True)
        self.bodies_label.setVisible(False)
        root.addWidget(self.bodies_label)

        stations_head = QLabel("Станции и принятые задания в этой системе")
        stations_head.setStyleSheet("font-weight: bold;")
        root.addWidget(stations_head)
        panels = QHBoxLayout()
        self.stations_panel = QPlainTextEdit()
        self.stations_panel.setReadOnly(True)
        self.stations_panel.setMaximumHeight(96)
        self.stations_panel.setPlainText(NO_STATIONS_PASSED)
        self.missions_panel = QPlainTextEdit()
        self.missions_panel.setReadOnly(True)
        self.missions_panel.setMaximumHeight(96)
        self.missions_panel.setPlainText(NO_MISSIONS_PASSED)
        panels.addWidget(self.stations_panel)
        panels.addWidget(self.missions_panel)
        root.addLayout(panels)

        import_row = QHBoxLayout()
        self.import_btn = QPushButton(
            "Импортировать ассортимент текущей станции из Outfitting.json")
        tooltip_utils.set_widget_tooltip(
            self.import_btn,
            "Отправить запрос на импорт ассортимента станции из файла "
            "Outfitting.json журнала игры. Виджет файл сам не читает — "
            "результат придёт внешним обработчиком в строку статуса.",
        )
        self.import_btn.clicked.connect(self._on_import_clicked)
        import_row.addWidget(self.import_btn)
        import_row.addStretch(1)
        root.addLayout(import_row)

        self.overview_status_label = QLabel("")
        self.overview_status_label.setWordWrap(True)
        root.addWidget(self.overview_status_label)
        return tab

    def _build_watch_tab(self) -> QWidget:
        tab = QWidget()
        root = QVBoxLayout(tab)

        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Правило отслеживания:"))
        self.preset_combo = QComboBox()
        for key, label in PRESET_MODE_LABELS:
            self.preset_combo.addItem(label, key)
        tooltip_utils.set_widget_tooltip(
            self.preset_combo,
            "Режим выбора модулей для проверки: ваш список, все Merc-модули, "
            "Powerplay-модули или преинженерные CG-модули.",
        )
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        preset_row.addWidget(self.preset_combo)
        preset_row.addStretch(1)
        root.addLayout(preset_row)

        self.preset_hint_label = QLabel(PRESET_MODE_HINTS["custom"])
        self.preset_hint_label.setWordWrap(True)
        tooltip_utils.set_widget_tooltip(
            self.preset_hint_label,
            "Пояснение выбранного режима проверки и его ограничений.",
        )
        root.addWidget(self.preset_hint_label)

        mid = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(QLabel("Мой список модулей (Watchlist):"))
        self.watch_list = QListWidget()
        tooltip_utils.set_widget_tooltip(
            self.watch_list,
            "Символы модулей вашего списка отслеживания. Порядок сохраняется.",
        )
        left.addWidget(self.watch_list, 1)
        mid.addLayout(left, 1)

        right = QVBoxLayout()
        self.symbol_input = QLineEdit()
        self.symbol_input.setPlaceholderText(
            "символ модуля, напр. Int_... или Hpt_...")
        tooltip_utils.set_widget_tooltip(
            self.symbol_input,
            "Введите точный символ модуля (регистр не важен при сравнении "
            "дублей) и нажмите «Добавить».",
        )
        right.addWidget(self.symbol_input)
        btn_row = QHBoxLayout()
        self.add_btn = QPushButton("Добавить")
        tooltip_utils.set_widget_tooltip(
            self.add_btn,
            "Добавить введённый символ в список Watchlist (без дублей, "
            "сравнение без учёта регистра).",
        )
        self.add_btn.clicked.connect(self._on_add_symbol)
        self.remove_btn = QPushButton("Удалить выбранный")
        tooltip_utils.set_widget_tooltip(
            self.remove_btn,
            "Удалить выбранный символ из списка Watchlist.",
        )
        self.remove_btn.clicked.connect(self._on_remove_symbol)
        btn_row.addWidget(self.add_btn)
        btn_row.addWidget(self.remove_btn)
        right.addLayout(btn_row)
        self.add_from_loadout_btn = QPushButton(
            "Добавить в Watchlist модули моего текущего корабля")
        tooltip_utils.set_widget_tooltip(
            self.add_from_loadout_btn,
            "Запросить добавление символов модулей текущего корабля игрока "
            "(читает Loadout внешний обработчик; виджет сам файлы не читает).",
        )
        self.add_from_loadout_btn.clicked.connect(
            self.add_from_loadout_requested)
        right.addWidget(self.add_from_loadout_btn)
        right.addStretch(1)
        mid.addLayout(right, 1)
        root.addLayout(mid)

        params_row = QHBoxLayout()
        params_row.addWidget(QLabel("Максимум станций за один проход:"))
        self.max_stations_spin = QSpinBox()
        self.max_stations_spin.setRange(1, 30)
        self.max_stations_spin.setValue(12)
        tooltip_utils.set_widget_tooltip(
            self.max_stations_spin,
            "Сколько станций системы охватывать одной проверкой наличия "
            "модулей (1–30).",
        )
        params_row.addWidget(self.max_stations_spin)
        params_row.addStretch(1)
        self.check_btn = QPushButton(
            "Проверить наличие в текущей системе сейчас")
        tooltip_utils.set_widget_tooltip(
            self.check_btn,
            "Запросить проверку наличия модулей по репортам EDDN в текущей "
            "системе. Сетевой запрос выполняет внешний обработчик — виджет "
            "сеть сам не вызывает.",
        )
        self.check_btn.clicked.connect(self._on_check_clicked)
        self.stop_btn = QPushButton("Остановить проверку")
        tooltip_utils.set_widget_tooltip(
            self.stop_btn,
            "Остановить текущую проверку списка станций (кнопка активна "
            "во время проверки).",
        )
        self.stop_btn.clicked.connect(self.watch_stop_requested)
        params_row.addWidget(self.check_btn)
        params_row.addWidget(self.stop_btn)
        root.addLayout(params_row)

        self.results_table = QTableWidget(0, 5)
        self.results_table.setHorizontalHeaderLabels(list(WATCH_HEADERS))
        # m1-UX (2027-01-02): явные ширины под полные заголовки + тултипы
        # (см. WATCH_HEADERS/WATCH_COL_WIDTHS/WATCH_HEADER_HINTS).
        whdr = self.results_table.horizontalHeader()
        whdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        whdr.setStretchLastSection(False)
        for col in range(len(WATCH_HEADERS)):
            tooltip_utils.set_item_tooltip(
                self.results_table.horizontalHeaderItem(col),
                WATCH_HEADER_HINTS[col])
        _fit_columns_to_headers(self.results_table, WATCH_HEADERS,
                                minimum=WATCH_COL_MIN_WIDTH,
                                extra=WATCH_COL_EXTRA)
        self.results_table.setSortingEnabled(False)
        self.results_table.verticalHeader().setVisible(False)
        tooltip_utils.set_widget_tooltip(
            self.results_table,
            "Найденные репорты наличия модулей. Цена выводится дословно из "
            "модели (Merc Coins или CR) — виджет её не пересчитывает.",
        )
        root.addWidget(self.results_table, 1)

        self.watch_status_label = QLabel("")
        self.watch_status_label.setWordWrap(True)
        root.addWidget(self.watch_status_label)

        self.disclaimer_label = QLabel("")
        self.disclaimer_label.setWordWrap(True)
        self.disclaimer_label.setVisible(False)
        root.addWidget(self.disclaimer_label)
        return tab    # ------------------------------------------------------------------
    # Слоты кнопок и контролов (только эмит сигналов, без файлов/сети/БД)
    # ------------------------------------------------------------------
    def _on_refresh_clicked(self) -> None:
        self.refresh_overview_requested.emit()

    def _on_import_clicked(self) -> None:
        self.import_outfitting_requested.emit()

    def _on_preset_changed(self, _index: int) -> None:
        mode = self.preset_combo.currentData()
        self.preset_hint_label.setText(PRESET_MODE_HINTS.get(mode, ""))

    def _on_add_symbol(self) -> None:
        sym = self.symbol_input.text().strip()
        if not sym:
            self.set_watch_status("Введите символ модуля для добавления",
                                  warning=True)
            return
        if any(s.lower() == sym.lower() for s in self.watchlist_symbols()):
            self.set_watch_status("этот символ уже в списке", warning=True)
            return
        self.add_symbols([sym])
        self.symbol_input.clear()

    def _on_remove_symbol(self) -> None:
        row = self.watch_list.currentRow()
        if row < 0:
            return
        self.watch_list.takeItem(row)
        self.watchlist_changed.emit(self.watchlist_symbols())

    def _on_check_clicked(self) -> None:
        params = {
            "mode": self.preset_combo.currentData(),
            "custom_symbols": self.watchlist_symbols(),
            "max_stations": self.max_stations_spin.value(),
            "online_requested": True,
        }
        self.watch_check_requested.emit(params)

    # ------------------------------------------------------------------
    # Публичные методы: данные обзора
    # ------------------------------------------------------------------
    def set_overview_data(self, data) -> None:
        """Показать переданный обзор системы (структура summarize_system)."""
        data = data if isinstance(data, dict) else {}
        self._last_overview = data
        name = data.get("system_name")
        self.system_label.setText(
            str(name).strip() if str(name or "").strip() else SYSTEM_UNDETERMINED)
        fss = data.get("fss_summary")
        fss = fss if isinstance(fss, dict) else {}
        self.fss_label.setText(str(fss.get("status_ru") or ""))

        read_note = data.get("read_note")
        files = data.get("files_read") or []
        if read_note:
            self.source_label.setText(str(read_note))
        elif files:
            self.source_label.setText(
                "прочитано файлов журнала: %d" % len(files))
        else:
            self.source_label.setText("")

        groups = data.get("signals_by_group")
        if not isinstance(groups, list):
            groups = data.get("groups")
        self._overview_groups = [
            g for g in (groups or []) if isinstance(g, dict)]
        self._rebuild_group_checkboxes()
        self._rebuild_signal_table()
        self._render_bodies(data)
        self._render_stations(data)
        self._render_missions(data)

    def set_overview_status(self, text: str, warning: bool = False) -> None:
        """Строка статуса обзора для сообщений внешнего обработчика."""
        self.overview_status_label.setText(str(text or ""))
        self.overview_status_label.setStyleSheet(_status_style(warning))

    def _rebuild_group_checkboxes(self) -> None:
        while self.group_checks_box.count():
            item = self.group_checks_box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self.group_checkboxes = {}
        for group in self._overview_groups:
            key = str(group.get("key") or "")
            title = str(group.get("title_ru") or key)
            cb = QCheckBox(title)
            cb.setChecked(True)
            cb.setProperty("group_key", key)
            tip = "Фильтр группы сигналов: %s" % title
            caveat = group.get("caveat")
            if caveat:
                tip += ". %s" % caveat
            tooltip_utils.set_widget_tooltip(cb, tip)
            cb.toggled.connect(self._rebuild_signal_table)
            self.group_checks_box.addWidget(cb)
            self.group_checkboxes[key] = cb

    def _rebuild_signal_table(self) -> None:
        """Локальная перерисовка таблицы сигналов (без сигнала наружу)."""
        rows = []
        for group in self._overview_groups:
            key = str(group.get("key") or "")
            cb = self.group_checkboxes.get(key)
            if cb is not None and not cb.isChecked():
                continue
            for item in group.get("items") or []:
                if isinstance(item, dict):
                    rows.append(item)
        table = self.signals_table
        table.setSortingEnabled(False)
        table.setRowCount(0)
        for item in rows:
            r = table.rowCount()
            table.insertRow(r)
            label = str(item.get("label") or "")
            sname = str(item.get("signal_name") or "")
            display = label
            if sname and sname != label:
                display = "%s (%s)" % (label, sname) if label else sname
            first = QTableWidgetItem(display or "—")
            first.setData(Qt.UserRole, item)
            table.setItem(r, 0, first)
            table.setItem(r, 1, QTableWidgetItem(
                str(item.get("signal_type") or "—")))
            age = item.get("age_text") or item.get("timestamp") or "—"
            age_item = QTableWidgetItem(str(age))
            ts = item.get("timestamp")
            if ts:
                tooltip_utils.set_item_tooltip(
                    age_item, "Данные журнала от: %s" % ts)
            table.setItem(r, 2, age_item)

        notes = [str(n) for n in (self._last_overview.get("notes") or []) if n]
        caveats = []
        for group in self._overview_groups:
            cb = self.group_checkboxes.get(str(group.get("key") or ""))
            if (cb is None or cb.isChecked()) and group.get("caveat"):
                caveats.append(str(group["caveat"]))
        text = "\n".join(notes + caveats)
        self.notes_label.setText(text)
        self.notes_label.setVisible(bool(text))

    def _render_bodies(self, data: dict) -> None:
        scanned = [str(b) for b in (data.get("scanned_bodies") or [])]
        dss = [str(b) for b in (data.get("dss_completed_bodies") or [])]
        parts = []
        if scanned:
            parts.append("Тела с записью FSS-скана вами: " + ", ".join(scanned))
        if dss:
            parts.append("DSS-сканированные: " + ", ".join(dss))
        self.bodies_label.setText("\n".join(parts))
        self.bodies_label.setVisible(bool(parts))

    def _render_stations(self, data: dict) -> None:
        lines = data.get("station_lines")
        if isinstance(lines, list) and lines:
            text = "\n".join(str(s) for s in lines)
        elif data.get("known_stations") is None:
            text = NO_STATIONS_PASSED
        else:
            names = []
            for s in data.get("known_stations") or []:
                if isinstance(s, dict):
                    names.append(str(
                        s.get("name") or s.get("station_name")
                        or s.get("StarSystem") or ""))
                else:
                    names.append(str(s))
            text = ", ".join(n for n in names if n) or NO_STATIONS_PASSED
        note = data.get("stations_source_note")
        if note:
            text = (text + "\n" + str(note)) if text else str(note)
        self.stations_panel.setPlainText(text)

    def _render_missions(self, data: dict) -> None:
        lines = data.get("mission_lines")
        if isinstance(lines, list) and lines:
            self.missions_panel.setPlainText("\n".join(str(s) for s in lines))
            return
        missions = data.get("missions")
        if missions is None:
            self.missions_panel.setPlainText(NO_MISSIONS_PASSED)
            return
        rows = []
        for m in missions or []:
            if isinstance(m, dict):
                parts = []
                for key in ("name", "mission_name", "localised_name"):
                    v = m.get(key)
                    if v and str(v) not in parts:
                        parts.append(str(v))
                target = (m.get("target_station_name") or m.get("target")
                          or m.get("station_name"))
                if target:
                    parts.append("→ %s" % target)
                rows.append(" — ".join(parts) if parts else str(m))
            else:
                rows.append(str(m))
        self.missions_panel.setPlainText(
            "\n".join(rows) if rows else NO_MISSIONS_PASSED)

    # ------------------------------------------------------------------
    # Публичные методы: Watchlist
    # ------------------------------------------------------------------
    def set_watchlist_entries(self, entries) -> None:
        """Начальный список: строки символов ИЛИ пары (symbol, label)."""
        self.watch_list.clear()
        for entry in entries or []:
            if isinstance(entry, (tuple, list)) and len(entry) == 2:
                symbol, label = str(entry[0]), str(entry[1])
            else:
                symbol = label = str(entry).strip()
            if not symbol:
                continue
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, symbol)
            self.watch_list.addItem(item)

    def watchlist_symbols(self) -> list:
        """Только символы списка (из userData пунктов QListWidget)."""
        return [
            self.watch_list.item(i).data(Qt.UserRole)
            for i in range(self.watch_list.count())
            if self.watch_list.item(i) is not None
        ]

    def add_symbols(self, symbols) -> list:
        """Публичное добавление извне: дедуп по lower(), один сигнал."""
        existing = {s.lower() for s in self.watchlist_symbols()}
        added = []
        for sym in symbols or []:
            sym = str(sym).strip()
            if not sym or sym.lower() in existing:
                continue
            existing.add(sym.lower())
            item = QListWidgetItem(sym)
            item.setData(Qt.UserRole, sym)
            self.watch_list.addItem(item)
            added.append(sym)
        if added:
            self.watchlist_changed.emit(self.watchlist_symbols())
        return added

    def set_busy(self, busy: bool) -> None:
        self.check_btn.setEnabled(not busy)
        self.stop_btn.setEnabled(bool(busy))

    def set_watch_status(self, text: str, warning: bool = False) -> None:
        """Строка статуса вкладки Watchlist (таблица результатов не чистится)."""
        self.watch_status_label.setText(str(text or ""))
        self.watch_status_label.setStyleSheet(_status_style(warning))

    def set_watch_results(self, result) -> None:
        """Показать результат check_system_watchlist (цены — дословно)."""
        result = result if isinstance(result, dict) else {}
        hits = [h for h in (result.get("hits") or []) if isinstance(h, dict)]
        table = self.results_table
        table.setSortingEnabled(False)
        table.setRowCount(0)
        for hit in hits:
            r = table.rowCount()
            table.insertRow(r)
            name = str(hit.get("name") or hit.get("symbol") or "—")
            if hit.get("unmatched_catalog"):
                name += " (название из репорта)"
            first = QTableWidgetItem(name)
            first.setData(Qt.UserRole, hit)
            table.setItem(r, 0, first)
            station = str(hit.get("station_name") or "—")
            system = hit.get("system_name")
            if system:
                station += " / %s" % system
            table.setItem(r, 1, QTableWidgetItem(station))
            table.setItem(r, 2, QTableWidgetItem(
                str(hit.get("price_text") or "—")))
            age = hit.get("report_age_text") or "—"
            age_item = QTableWidgetItem(str(age))
            rt = hit.get("report_timestamp")
            if rt:
                tooltip_utils.set_item_tooltip(
                    age_item, "репорт от %s" % rt)
            table.setItem(r, 3, age_item)
            table.setItem(r, 4, QTableWidgetItem(
                "новое" if hit.get("is_new") else "—"))

        meta = result.get("meta")
        meta = meta if isinstance(meta, dict) else {}
        parts = []
        checked = meta.get("stations_checked")
        planned = meta.get("stations_planned")
        if checked is not None and planned is not None:
            parts.append("проверено станций %s из %s" % (checked, planned))
        parts.append("найдено хитов: %d" % len(hits))
        status = "; ".join(parts)
        if result.get("stopped"):
            status = STOP_PREFIX + status
        self.set_watch_status(status)

        note_ru = str(result.get("note_ru") or "")
        if hits or note_ru:
            self.disclaimer_label.setText(note_ru)
            self.disclaimer_label.setVisible(True)
        else:
            self.disclaimer_label.setText("")
            self.disclaimer_label.setVisible(False)