# -*- coding: utf-8 -*-
"""Виджет подвкладки «Тиры по цели» (задача W2-J6, волна 2).

`FitTiersWidget(QWidget)` — виджет отображения ГОТОВЫХ данных ступеней тиров:
в конструкторе НЕ строит тиры, НЕ читает `ed.db` и НЕ делает сетевых запросов —
данные приходят вызывающим (главным окном) через `set_comparison_data`, а
действия пользователя уходят наружу `Signal`-сигналами (PySide6; в DOD
именованы «pyqtSignal» — в проекте везде используется PySide6 `Signal`):
(`recalc_requested`, `apply_tier_requested`, `shopping_requested`,
`compare_stats_requested`). Никаких модальных `exec()`/`QMessageBox.exec()`
внутри виджета: статусные подсказки пишутся в немодалый `QLabel` со wordWrap.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app import fit_merc_compare, fit_shopping_planner, module_access, tooltip_utils

# W5-J2: фон подсветки «выгодной» ступени (минимум CR за Δметрики).
BEST_TIER_BG = QColor(255, 246, 196)

# Ключи текстовых ячеек строки и заголовки колонок таблицы (порядок
# фиксирован). m1-UX бейдж (2027-01-02): колонка «Merc» вставлена между
# «Цена» и «Примечания» — бейдж валюты стоит рядом с ценой.
COLUMNS: tuple[tuple[str, str], ...] = (
    ("step_display", "Ступень"),
    ("metric_display", "Характеристики"),
    ("metric_delta_display", "Δ к текущему"),
    ("energy_mass_display", "Энергия / масса"),
    ("price", "Цена"),
    ("merc_badge", "Merc"),
    ("notes", "Примечания"),
)
PRICE_COLUMN = 4  # индекс колонки «Цена» в COLUMNS
MERC_COLUMN = 5   # индекс колонки «Merc» (бейдж преинж-модулей) в COLUMNS
NOTES_COLUMN = 6  # индекс колонки «Примечания» в COLUMNS

# Бейдж Merc/Pre-Engineered (2027-01-02, UX-followup U1-B): признак берётся
# ТОЛЬКО из фактических данных позиции — module_access.classify_module по
# каталожному dict модуля (extra.preEngineered.availability=MercCoin /
# mercCoin из ed.db, тот же источник, что fit_merc_compare.merc_slot_note).
MERC_BADGE_TEXT = "Merc"
MERC_BADGE_TOOLTIP = (
    "Merc Coin — валюта Operations, не ARX; см. справку «Merc Coins…» "
    "(кнопка «Справка… (Merc Coins)» на панели параметров). В этой ступени "
    "Merc-модули: "
)

STATUS_NO_TIER = (
    'Выберите строку тира (не строку «Ваш корабль сейчас (Loadout)»).'
)


class FitTiersWidget(QWidget):
    """Виджет подвкладки «Тиры по цели»: готовое сравнение ступеней + действия."""

    recalc_requested = Signal(object)
    apply_tier_requested = Signal(object)
    shopping_requested = Signal(object)
    compare_stats_requested = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: list[dict] = []
        self._best_tier_idx: int | None = None

        root = QVBoxLayout(self)

        # --- компактная панель параметров (QGridLayout, 3 строки) ---
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)

        self.preset_combo = QComboBox()
        tooltip_utils.set_widget_tooltip(
            self.preset_combo,
            "Пресет параметров корабля: корпус, модули и инженерия текущего фит-профиля.",
        )
        self.spin_budget = QSpinBox()
        self.spin_budget.setRange(0, 2_000_000_000)
        self.spin_budget.setSingleStep(1_000_000)
        self.spin_budget.setValue(100_000_000)
        self.spin_budget.setToolTip("Бюджет покупки в кредитах (CR), до 2 млрд.")
        self.chk_no_limit = QCheckBox("Без лимита CR")
        self.chk_no_limit.toggled.connect(self.spin_budget.setEnabled)
        tooltip_utils.set_widget_tooltip(
            self.chk_no_limit,
            "Снять бюджетное ограничение: ступени считаются без потолка цены.",
        )

        self.mount_combo = QComboBox()
        for label, key in (
            ("Любой монтаж", None),
            ("Фиксированный (F)", "F"),
            ("Подвесной (G)", "G"),
            ("Турельный (T)", "T"),
        ):
            self.mount_combo.addItem(label, key)
        tooltip_utils.set_widget_tooltip(
            self.mount_combo,
            "Тип монтажа ортодоксальных модулей для расчёта ступеней.",
        )

        self.price_mode_combo = QComboBox()
        self.price_mode_combo.addItem("Цена с нуля", "zero")
        self.price_mode_combo.addItem("Докупка к моему кораблю", "topup")
        tooltip_utils.set_widget_tooltip(
            self.price_mode_combo,
            "Режим цены в таблице: полная стоимость с нуля или докупка к текущему кораблю.",
        )

        self.target_combo = QComboBox()
        tooltip_utils.set_widget_tooltip(
            self.target_combo,
            "Профиль защиты и твёрдость выбранного корпуса цели — сток [МОДЕЛЬ]",
        )

        self.chk_special = QCheckBox(
            "Разрешить модули за Merc Coins / особый доступ"
        )
        self.chk_special.setChecked(False)
        tooltip_utils.set_widget_tooltip(
            self.chk_special,
            "По умолчанию тиры собираются только из модулей за кредиты (CR). "
            "При включении суммы в Merc Coins показываются отдельно и не "
            "складываются с кредитами.",
        )

        # W5-J1: справка Merc Coins — немодалый диалог со справкой
        # (механика Operations + сравнение Merc-модулей фита с
        # CR-альтернативами); строится локально, без сети.
        self._merc_help_dialog = None
        self._merc_help_edit = None
        self.btn_merc_help = QPushButton("Справка… (Merc Coins)")
        tooltip_utils.set_widget_tooltip(
            self.btn_merc_help,
            "Сравнение Merc-модулей текущего фита с CR-альтернативами и "
            "механика Merc Coins (Operations). Открывается локально, без "
            "сети.",
        )
        self.btn_merc_help.clicked.connect(self._on_merc_help_clicked)

        self.btn_recalc = QPushButton("Рассчитать ступени")
        tooltip_utils.set_widget_tooltip(
            self.btn_recalc,
            "Пересчитать лестницу ступеней тиров по текущим параметрам.",
        )
        self.btn_recalc.clicked.connect(self._on_recalc_clicked)

        grid.addWidget(QLabel("Пресет:"), 0, 0)
        grid.addWidget(self.preset_combo, 0, 1)
        grid.addWidget(QLabel("Бюджет, CR:"), 0, 2)
        grid.addWidget(self.spin_budget, 0, 3)
        grid.addWidget(self.chk_no_limit, 0, 4)
        grid.addWidget(QLabel("Монтаж:"), 1, 0)
        grid.addWidget(self.mount_combo, 1, 1)
        grid.addWidget(QLabel("Режим цены:"), 1, 2)
        grid.addWidget(self.price_mode_combo, 1, 3)
        grid.addWidget(QLabel("Цель:"), 1, 4)
        grid.addWidget(self.target_combo, 1, 5)
        grid.addWidget(self.chk_special, 2, 0, 1, 3)
        grid.addWidget(self.btn_merc_help, 2, 3)
        grid.addWidget(self.btn_recalc, 2, 4, 1, 2)
        root.addLayout(grid)

        # --- строка статуса (немодалая, с переносом слов) ---
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        # --- таблица ступеней ---
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(
            [title for _key, title in COLUMNS]
        )
        # m1-UX бейдж (2027-01-02): тултип заголовка колонки «Merc».
        tooltip_utils.set_item_tooltip(
            self.table.horizontalHeaderItem(MERC_COLUMN),
            "Merc — модули, покупаемые за Merc Coins (Pre-Engineered; валюта "
            "Operations, не ARX). Бейдж ставится только при фактическом "
            "признаке Merc в данных модуля (каталог ed.db).")
        self.table.setSortingEnabled(False)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.itemSelectionChanged.connect(self._update_action_buttons)
        self.price_mode_combo.currentIndexChanged.connect(
            self._on_price_mode_changed
        )
        # W5-J1: Merc-примечания в колонке «Примечания» появляются/исчезают
        # только при переключении галочки особого доступа (без пересчёта).
        self.chk_special.toggled.connect(self._refresh_notes_column)
        root.addWidget(self.table, stretch=1)

        # --- кнопки действий под таблицей ---
        actions = QHBoxLayout()
        self.btn_apply = QPushButton("Применить тир в фит")
        tooltip_utils.set_widget_tooltip(
            self.btn_apply,
            "Заменить текущий фит выбранным тиром (кроме строки «Ваш корабль сейчас»).",
        )
        self.btn_apply.clicked.connect(self._on_apply_clicked)

        self.btn_shopping = QPushButton("План закупки / Где купить")
        tooltip_utils.set_widget_tooltip(
            self.btn_shopping,
            "Открыть план закупки/докупки модулей выбранной ступени.",
        )
        self.btn_shopping.clicked.connect(self._on_shopping_clicked)

        self.btn_compare = QPushButton("Характеристики и урон…")
        tooltip_utils.set_widget_tooltip(
            self.btn_compare,
            "Сравнить характеристики корабля и урон по выбранной цели для ступени.",
        )
        self.btn_compare.clicked.connect(self._on_compare_clicked)

        actions.addWidget(self.btn_apply)
        actions.addWidget(self.btn_shopping)
        actions.addWidget(self.btn_compare)
        root.addLayout(actions)

        self._update_action_buttons()    # --- публичные данные и параметры ---

    def set_presets(self, items: list[tuple[str, str]]) -> None:
        """Заполняет комбобокс пресетов: пары `(key, русское_название)`."""
        self.preset_combo.clear()
        for key, label in items:
            self.preset_combo.addItem(label, key)

    def set_target_ships(self, items: list[tuple[str, str]]) -> None:
        """Заполняет комбобокс целей: пары `(ship_id, название)` из БД ships."""
        self.target_combo.clear()
        for ship_id, name in items:
            self.target_combo.addItem(name, ship_id)

    def set_comparison_data(self, payload: dict) -> None:
        """Заполняет таблицу готовыми строками сравнения (без пересчёта).

        Ожидает `payload["rows"]` — список словарей строк в порядке показа.
        Первой может идти строка `{is_current_loadout: True, ...}`
        («Ваш корабль сейчас (Loadout)»).

        Фиксированный список ключей колонок строки:
          `tier` (str), `positions` (list), `metrics` (dict),
          `cell_zero_cr` (str), `cell_topup_cr` (str) — готовые текстовые
          ячейки цены (при отсутствии цены вызывающий уже кладёт «—» /
          «недоступно»; виджет None в "0 CR" НЕ превращает),
          `step_display` (str), `metric_display` (str),
          `metric_delta_display` (str), `energy_mass_display` (str),
          `notes` (str), `shopping_positions` (list покупок),
          `is_current_loadout` (bool, только у строки Loadout),
          `topup_shopping_positions` (list, необязательный — отдельный план
          докупки для режима цены 'topup').

        Колонка «Merc» (бейдж преинж-модулей) вычисляется виджетом сама из
        `positions` через module_access.classify_module — строка этот ключ
        не передаёт (m1-UX, 2027-01-02).

        Правило списка покупок (`shopping_requested`): в режиме цены
        'topup', если в строке передан непустой `topup_shopping_positions`,
        берётся ОН; иначе — `shopping_positions` (в любом режиме).

        Исходный словарь строки сохраняется в `Qt.ItemDataRole.UserRole`
        первого элемента строки; сортировка таблицы отключена
        (`setSortingEnabled(False)`), порядок лестницы T0→T3b сохраняется.
        """
        rows = list(payload.get("rows") or [])
        self._rows = rows
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            self._fill_row(i, row)
        self._apply_best_tier_highlight()
        self._update_action_buttons()

    def current_params(self) -> dict:
        """Текущие параметры панели: пресет, бюджет, монтаж, режимы, цель."""
        budget_cr = None
        if not self.chk_no_limit.isChecked():
            budget_cr = int(self.spin_budget.value())
        return {
            "preset_key": self.preset_combo.currentData(),
            "budget_cr": budget_cr,
            "preferred_mount": self.mount_combo.currentData(),
            "allow_special_currency": self.chk_special.isChecked(),
            "price_mode": self.price_mode(),
            "target_ship_id": self.target_combo.currentData(),
        }

    def selected_tier(self) -> dict | None:
        """Словарь выбранной ступени через UserRole; None для строки Loadout
        и для строк без непустого `tier`."""
        row = self._selected_row()
        if row is None or row.get("is_current_loadout"):
            return None
        if not row.get("tier"):
            return None
        return row

    def price_mode(self) -> str:
        return self.price_mode_combo.currentData() or "zero"

    def best_tier_row_index(self) -> int | None:
        """W5-J2 DOD п.2: индекс подсвеченной «выгодной» ступени (минимум
        CR за Δметрики, fit_shopping_planner.best_tier_index) или None.
        Считается при set_comparison_data; None если ступени без данных
        для ранжирования."""
        return self._best_tier_idx

    # --- внутренняя логика ---

    def _apply_best_tier_highlight(self) -> None:
        # W5-J2: подсветка «выгодной» ступени — только фон строки, поведение
        # ячеек/сигналов не меняется; без числовых данных подсветки нет.
        self._best_tier_idx = fit_shopping_planner.best_tier_index(self._rows)
        highlight = QBrush(BEST_TIER_BG)
        plain = QBrush()
        for i in range(self.table.rowCount()):
            brush = highlight if i == self._best_tier_idx else plain
            for j in range(self.table.columnCount()):
                item = self.table.item(i, j)
                if item is not None:
                    item.setBackground(brush)

    def _selected_row(self) -> dict | None:
        idx = self.table.currentRow()
        if idx < 0:
            return None
        item = self.table.item(idx, 0)
        if item is None:
            return None
        data = item.data(Qt.ItemDataRole.UserRole)
        return data if isinstance(data, dict) else None

    def _price_cell_text(self, row: dict) -> str:
        key = (
            "cell_topup_cr" if self.price_mode() == "topup" else "cell_zero_cr"
        )
        val = row.get(key)
        return val if isinstance(val, str) else "—"

    def _cell_text(self, val) -> str:
        return "" if val is None else str(val)

    def _merc_note_lines(self, row: dict) -> list:
        """W5-J1: примечания Merc-позиций строки (до 3 строк + остаток).
        Пустой список при выключенной галочке особого доступа — старое
        поведение колонки «Примечания» не меняется (DOD п.5)."""
        if not self.chk_special.isChecked():
            return []
        lines = []
        for p in row.get("positions") or []:
            if not isinstance(p, dict) or not p.get("fitted"):
                continue
            info = fit_merc_compare.merc_slot_note(p)
            if info.get("is_merc") and info.get("note_text"):
                lines.append(info["note_text"])
        if len(lines) > 3:
            lines = lines[:3] + ["…и ещё %d" % (len(lines) - 3)]
        return lines

    def _row_notes_text(self, row: dict) -> str:
        base = self._cell_text(row.get("notes"))
        merc = self._merc_note_lines(row)
        if not merc:
            return base
        extra = "; ".join(merc)
        return (base + "; " + extra) if base else extra

    @staticmethod
    def _merc_badge_names(row: dict) -> list:
        """Имена Merc-модулей, установленных в строке тира (m1-UX бейдж,
        2027-01-02). Признак — ТОЛЬКО фактические данные позиции:
        module_access.classify_module по каталожному dict модуля позиции
        (extra.preEngineered.availability=MercCoin / mercCoin из ed.db —
        тот же источник истины, что у fit_merc_compare.merc_slot_note).
        Без выдумок: нет признака в данных — бейджа нет."""
        out = []
        for p in row.get("positions") or []:
            if not isinstance(p, dict) or not p.get("fitted"):
                continue
            mod = p.get("module")
            if not isinstance(mod, dict) or not mod:
                mod = {"name": p.get("name"), "grp": p.get("grp"),
                       "symbol": p.get("symbol")}
            try:
                cls = module_access.classify_module(mod)
            except Exception:  # noqa: BLE001 — бейдж не должен ронять таблицу
                continue
            if cls.get("kind") == module_access.KIND_MERCOIN:
                out.append(str(mod.get("name") or p.get("symbol") or "модуль"))
        return out

    @staticmethod
    def _merc_badge_text(names: list) -> str:
        if not names:
            return ""
        if len(names) == 1:
            return MERC_BADGE_TEXT
        return "%s ×%d" % (MERC_BADGE_TEXT, len(names))

    def _fill_row(self, i: int, row: dict) -> None:
        merc_names = self._merc_badge_names(row)
        values = [
            self._cell_text(row.get("step_display")),
            self._cell_text(row.get("metric_display")),
            self._cell_text(row.get("metric_delta_display")),
            self._cell_text(row.get("energy_mass_display")),
            self._price_cell_text(row),
            self._merc_badge_text(merc_names),
            self._row_notes_text(row),
        ]
        for col, text in enumerate(values):
            item = QTableWidgetItem(text)
            if col == 0:
                item.setData(Qt.ItemDataRole.UserRole, row)
            if col == MERC_COLUMN and merc_names:
                tooltip_utils.set_item_tooltip(
                    item, MERC_BADGE_TOOLTIP + ", ".join(merc_names) + ".")
            self.table.setItem(i, col, item)

    def _refresh_price_column(self) -> None:
        for i, row in enumerate(self._rows):
            self.table.setItem(
                i, PRICE_COLUMN, QTableWidgetItem(self._price_cell_text(row))
            )

    def _refresh_notes_column(self) -> None:
        # W5-J1: переключение галочки обновляет ТОЛЬКО колонку
        # «Примечания» локально — без пересчёта и recalc_requested.
        for i, row in enumerate(self._rows):
            self.table.setItem(
                i, NOTES_COLUMN, QTableWidgetItem(self._row_notes_text(row))
            )

    def _on_price_mode_changed(self, _index: int) -> None:
        # Переключение режима цены меняет ТОЛЬКО колонку цены локально из
        # уже загруженных данных строк — без пересчёта и без recalc_requested.
        if self._rows:
            self._refresh_price_column()

    def _update_action_buttons(self) -> None:
        has_rows = self.table.rowCount() > 0
        self.btn_apply.setEnabled(has_rows)
        self.btn_shopping.setEnabled(has_rows)
        self.btn_compare.setEnabled(has_rows)
        if has_rows:
            row = self._selected_row()
            if row is not None and row.get("is_current_loadout"):
                self.btn_apply.setEnabled(False)

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def _on_recalc_clicked(self) -> None:
        self.recalc_requested.emit(self.current_params())

    def _on_apply_clicked(self) -> None:
        tier = self.selected_tier()
        if tier is None:
            self._set_status(STATUS_NO_TIER)
            return
        self.apply_tier_requested.emit(tier)

    def _shopping_list(self, row: dict) -> list:
        if self.price_mode() == "topup":
            topup = row.get("topup_shopping_positions")
            if isinstance(topup, list) and topup:
                return topup
        return list(row.get("shopping_positions") or [])

    def _on_shopping_clicked(self) -> None:
        tier = self.selected_tier()
        if tier is None:
            self._set_status(STATUS_NO_TIER)
            return
        self.shopping_requested.emit(self._shopping_list(tier))

    def _on_compare_clicked(self) -> None:
        tier = self.selected_tier()
        if tier is None:
            self._set_status(STATUS_NO_TIER)
            return
        self.compare_stats_requested.emit(tier)

    def _on_merc_help_clicked(self) -> None:
        """W5-J1 DOD п.3: немодалый диалог справки Merc Coins — текст
        механики Operations + сравнение Merc-модулей фита с
        CR-альтернативами (fit_merc_compare.merc_help_report, без сети).
        Источники позиций: строка Loadout («Ваш корабль сейчас»), иначе —
        позиции всех строк таблицы."""
        positions = []
        loadout = next((r for r in self._rows
                        if isinstance(r, dict) and r.get("is_current_loadout")),
                       None)
        if loadout is not None:
            positions = [p for p in (loadout.get("positions") or [])
                         if isinstance(p, dict)]
        else:
            for r in self._rows:
                if isinstance(r, dict):
                    positions.extend(p for p in (r.get("positions") or [])
                                     if isinstance(p, dict))
        text = fit_merc_compare.merc_help_report(positions)
        dlg = self._merc_help_dialog
        if dlg is None:
            dlg = QDialog(self)
            dlg.setWindowTitle("Справка: Merc Coins / преинженерные модули")
            lay = QVBoxLayout(dlg)
            self._merc_help_edit = QPlainTextEdit(dlg)
            self._merc_help_edit.setReadOnly(True)
            lay.addWidget(self._merc_help_edit)
            dlg.resize(680, 480)
            self._merc_help_dialog = dlg
        self._merc_help_edit.setPlainText(text)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()